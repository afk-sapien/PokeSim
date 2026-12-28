"""Transaction-scoped paired cartridge executor. Results are provisional until adopted."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import io
import json
import math
import os
from pathlib import Path
import re
import sys
import threading

from pokecore.emulator_state import checkpoint_metadata
from pokecore.identity import same

from .cable import CableError, CableSide, checked, sha256
from .cable_driver import CableDriver
from .cable_metadata import ADAPTER_ID, FILE_FAILURE
from .preview import publish_screen
from .verification import boxed_inventory, individual_key, party, verify_exchange, verify_restarts


@dataclass(frozen=True)
class CableParticipant:
    adventure_id: str
    rom_path: str
    checkpoint_path: str
    cartridge_save_path: str | None = None
    party_slot: int = 0
    checkpoint_sha256: str | None = None
    cartridge_sha256: str | None = None
    selected_key: str | None = None
    game_data_dir: str | None = None


@dataclass(frozen=True)
class CableSessionPlan:
    interaction_id: str
    attempt_id: str
    left: CableParticipant
    right: CableParticipant
    external_left: bool = False
    max_steps: int = 1800
    timeout_seconds: float = 900
    speed: float = 1

    @classmethod
    def from_dict(cls, value):
        value = dict(value)
        value['left'] = CableParticipant(**value['left'])
        value['right'] = CableParticipant(**value['right'])
        return cls(**value)

    def validate(self):
        for value in (self.interaction_id, self.attempt_id, self.left.adventure_id, self.right.adventure_id):
            checked(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', value)
                    and value not in ('.', '..'), 'Invalid interaction or participant identifier')
        checked(self.left.adventure_id != self.right.adventure_id, 'Cable requires two distinct adventures')
        checked(type(self.max_steps) is int and 1 <= self.max_steps <= 10000, 'Invalid step budget')
        checked(math.isfinite(self.timeout_seconds) and 0 < self.timeout_seconds <= 3600,
                'Invalid session deadline')
        checked(math.isfinite(self.speed) and 0 <= self.speed <= 120, 'Invalid session speed')
        for side in (self.left, self.right):
            checked(type(side.party_slot) is int and 0 <= side.party_slot < 6, 'Invalid party slot')


def _write(path, data):
    with path.open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def listed(side):
    """The party, then the boxed Pokémon of a Gen I side, as the collection page lists them."""
    from pokesim.ram import read_snapshot
    from pokesim.web.pokedex import live_status
    status = live_status(read_snapshot(side.pb.memory, 0).to_dict())
    return list(status['party']) + list((status.get('storage') or {}).get('pokemon') or ())


def write_side(out, prefix, side, selected_key, state, save, evidence):
    """Write one side's checkpoint and cartridge save. Returns its manifest entry."""
    state_path, save_path = out / f'{prefix}.state', out / f'{prefix}.sav'
    _write(state_path, state)
    _write(save_path, save)
    return {'adventure_id': side.spec.adventure_id, 'side': prefix, 'version': side.build['version'],
            'rom_sha1': side.rom_sha1, 'source': side.input_hashes, 'selected_key': selected_key,
            'state_path': str(state_path.resolve()), 'cartridge_save_path': str(save_path.resolve()),
            'checkpoint_sha256': sha256(state), 'cartridge_sha256': sha256(save), 'evidence': evidence}


def verified_manifest(plan, adapter_id, participants):
    canonical = json.dumps(asdict(plan), sort_keys=True, separators=(',', ':')).encode()
    return {'schema_version': 1, 'status': 'verified', 'adapter_id': adapter_id,
            'interaction_id': plan.interaction_id, 'attempt_id': plan.attempt_id,
            'plan_sha256': sha256(canonical), 'participants': participants,
            'return_method': 'cartridge_soft_reset_continue'}


def publish_manifest(out, text):
    _write(out / 'manifest.pending', text.encode())
    os.replace(out / 'manifest.pending', out / 'manifest.json')
    from pokesim.platform_io import sync_directory
    sync_directory(out)


def run_session(plan: CableSessionPlan, output_dir, progress=None, cancelled=None):
    """Trade on disposable copies. The caller must fence this attempt and stage both outputs before it commits."""
    plan.validate()
    if Path(output_dir).exists():
        raise FileExistsError(output_dir)
    from ..cartridges import identify
    cartridge = identify(Path(plan.left.rom_path).read_bytes())
    peer = identify(Path(plan.right.rom_path).read_bytes())
    if cartridge and peer and cartridge.generation != peer.generation:
        from ..gen2.timecapsule_worker import run_session as timecapsule_session
        return timecapsule_session(plan, output_dir, progress, cancelled)
    if cartridge is not None and cartridge.generation == 2:
        from ..gen2.link_worker import run_session as gen2_session
        return gen2_session(plan, output_dir, progress, cancelled)
    plan.validate()
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=False)
    sides = []
    try:
        checked(cancelled is None or not cancelled.is_set(), 'Cable session cancelled')
        for participant in (plan.left, plan.right):
            sides.append(CableSide(participant))
        left, right = sides
        left.peer, right.peer = right, left
        before = [party(side.pb.memory, side.sym) for side in sides]
        boxes = [boxed_inventory(side.pb.memory, side.sym) for side in sides]
        for index, side in enumerate(sides):
            checked(side.spec.party_slot < len(before[index]), 'Negotiated party slot no longer exists')
            selected = before[index][side.spec.party_slot]
            from pokesim.trade.preferences import base, sendable
            checked(side.spec.selected_key is None or same(individual_key(selected), base(side.spec.selected_key)),
                    'Negotiated individual no longer occupies selected slot')
            if side.spec.selected_key is not None:
                # The rows the collection lists, so twins are told apart the same way.
                checked(sendable(listed(side), side.spec.party_slot, side.spec.selected_key),
                        'Negotiated individual identity is ambiguous')
            side.attach(1 if (index == 0) == plan.external_left else 2)
        driver = CableDriver(sides, plan, progress, cancelled)
        def preview(phase, steps):
            states = {}
            for prefix, side in zip(('left', 'right'), sides):
                picture = publish_screen(out, prefix, side.pb)
                snap = driver.snapshot(side)
                states[side.spec.adventure_id] = {
                    'side': prefix, 'frame': side.frame,
                    'map': snap.map, 'x': snap.x, 'y': snap.y,
                    'preview_path': picture, 'transport': dict(side.counts)}
            if progress:
                progress({'phase': phase, 'steps': steps, 'sides': states})
        driver.preview = preview
        driver.enter()
        driver.exchange()
        driver.leave()
        driver.return_to_center()
        driver.report('verifying')
        results = {}
        for index, side in enumerate(sides):
            peer = sides[1 - index]
            expected, evidence = verify_exchange(side, before[index],
                before[1 - index][peer.spec.party_slot], side.spec.party_slot, boxes[index])
            state_stream = io.BytesIO()
            side.pb.save_state(state_stream)
            state = state_stream.getvalue()
            save_stream = io.BytesIO()
            side.pb.stop(ram_file=save_stream)
            side.stopped = True
            save = save_stream.getvalue()
            evidence.update(verify_restarts(side, state, save, expected))
            results[side.spec.adventure_id] = write_side(
                out, 'left' if index == 0 else 'right', side, individual_key(before[index][side.spec.party_slot]),
                state, save, evidence)
        manifest = {**checkpoint_metadata(), **verified_manifest(plan, ADAPTER_ID, results)}
        driver.report('verified')
        checked(cancelled is None or not cancelled.is_set(), 'Cable session cancelled before publication')
        publish_manifest(out, json.dumps(manifest, indent=2, sort_keys=True) + '\n')
        return manifest
    except BaseException as error:
        failure = {'status': 'failed', 'interaction_id': plan.interaction_id,
                   'attempt_id': plan.attempt_id, 'error': str(error),
                   'sides': {side.spec.adventure_id: dict(side.counts) for side in sides}}
        _write(out / 'failure.json', (json.dumps(failure, indent=2) + '\n').encode())
        raise
    finally:
        for side in sides:
            side.stop()


def main(argv=None):
    from pokesim.runtime.parent_watch import watch_parent
    from pokesim.runtime.worker import restore_worker_streams
    restore_worker_streams()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', default='-', help='JSON plan file, or - for standard input')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--watch-parent', action='store_true',
                        help='Cancel when the inherited stdin liveness pipe closes')
    args = parser.parse_args(argv)
    if args.watch_parent and args.plan == '-':
        parser.error('--watch-parent requires a plan file')
    cancelled, finished = threading.Event(), threading.Event()
    if args.watch_parent:
        watch_parent(sys.stdin, cancelled, finished)
    try:
        raw = sys.stdin.read() if args.plan == '-' else Path(args.plan).read_text(encoding='utf-8')
        plan = CableSessionPlan.from_dict(json.loads(raw))
        run_session(plan, args.out, lambda value: print(json.dumps(value), flush=True), cancelled)
    except OSError as error:
        # coordinator._generic_failure_reason matches this text.
        parser.exit(1, f'{FILE_FAILURE}: {error}\n')
    except (CableError, ValueError, TypeError) as error:
        parser.exit(1, f'Cable session failed: {error}\n')
    finally:
        finished.set()


if __name__ == '__main__':
    main()
