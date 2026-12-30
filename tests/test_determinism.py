"""The same checkpoint and seed play the same game, so a recorded trace replays.

A reload and a trade demand are the two things outside the policy that change where a run goes, so each has a
case. docs/design/replayable-bugs.md section 4.7.
"""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip('pyboy_rs')
from pokecore import trace as core  # noqa: E402

from pokesim.runtime.supervision import CANNOT_END  # noqa: E402

RED = Path(os.environ.get('ROM_PATH', 'roms/pokered.gb'))
CRYSTAL = Path(os.environ.get('GEN2_CARTRIDGE_DIR', 'roms')) / 'crystal.gbc'
FRAMES = 20000
EVENT_FRAME = 8000


def cartridge(generation):
    if generation == 1:
        if not RED.exists():
            pytest.skip('Set ROM_PATH to a Red cartridge')
        return RED
    if not CRYSTAL.exists() or not os.environ.get('GEN2_DATA_DIR'):
        pytest.skip('Set GEN2_CARTRIDGE_DIR and GEN2_DATA_DIR for a Crystal run')
    return CRYSTAL


def headless(generation, rom, checkpoint=None, trace=None):
    from pokesim.runtime.headless import HeadlessRun
    data_root = os.environ['GEN2_DATA_DIR'] if generation == 2 else None
    run = HeadlessRun(rom, checkpoint, seed=7, trace=trace, data_root=data_root)
    return run, run.read


def demand(generation, run):
    """A coordinator's collection request, delivered as the participant receives it."""
    if generation == 1:
        from pokesim.runtime.participant import Participant
        emu = SimpleNamespace(policy=run.policy, play_clock=SimpleNamespace(frames=run.frame), tracer=run.tracer)
        Participant.collection_demand(SimpleNamespace(emu=emu, store=None), {'requests': {'25': 2}})
    else:
        from pokesim.gen2.trading import Participant
        emu = SimpleNamespace(policy=run.policy, tracer=run.tracer)
        Participant.collection_demand(SimpleNamespace(emu=emu, store=None),
                                      {'requests': {'25': 2}, 'supply': [], 'peers': 1})


@pytest.fixture(scope='module', params=[1, 2], ids=['gen1', 'gen2'])
def start(request, tmp_path_factory):
    """A checkpoint a little way past power-on, written as a headless run saves one."""
    generation = request.param
    rom = cartridge(generation)
    run, read = headless(generation, rom)
    try:
        while run.frame < 2000:
            run.step(read())
        path = tmp_path_factory.mktemp(f'gen{generation}') / 'start.state'
        run.save(path)
    finally:
        run.stop()
    return generation, rom, path


def play(start, folder, event):
    generation, rom, checkpoint = start
    run, read = headless(generation, rom, checkpoint, trace=folder)
    try:
        assert run.tracer.recording
        done = False
        while run.frame < FRAMES:
            if not done and run.frame >= EVENT_FRAME:
                done = True
                if event == 'reload':
                    run.reload(checkpoint, CANNOT_END)
                elif event == 'demand':
                    demand(generation, run)
            run.step(read())
        return run.tracer.recorder.head
    finally:
        run.stop()


def test_a_red_run_keeps_its_own_store_and_removes_it_when_it_stops():
    from pokesim.legendary_returns import STEPS
    run, read = headless(1, cartridge(1))
    folder = Path(run.store_dir.name)
    try:
        while run.frame < 2000:
            run.step(read())
        assert run.store.get(STEPS)['available']
        assert 'legendary_recovery' in run.manifest()
    finally:
        run.stop()
    assert not folder.exists()


def test_a_crystal_run_keeps_its_own_store_and_removes_it_when_it_stops():
    run, read = headless(2, cartridge(2))
    folder = Path(run.store_dir.name)
    try:
        while run.frame < 2000:
            run.step(read())
        assert run.steps.store is run.store
        assert 'legendary_recovery' in run.manifest()
    finally:
        run.stop()
    assert not folder.exists()


def test_a_red_run_starts_with_the_rows_its_save_carries_and_keeps_its_own_on_a_reload(tmp_path):
    from pokesim.legendary_returns import STEPS
    from pokesim.state import claims
    run, read = headless(1, cartridge(1))
    checkpoint = tmp_path / 'start.state'
    try:
        while run.frame < 2000:
            run.step(read())
        run.store.set(STEPS, {'total': 4321, 'available': True})
        run.step_tracker.read()
        with run.store.transaction() as db:
            claims.put(db, 'legendary', '144', claims.DELIVERED, frame=run.frame, species=144)
        run.save(checkpoint)
    finally:
        run.stop()
    run, read = headless(1, cartridge(1), checkpoint)
    try:
        assert run.step_tracker.value['total'] == 4321
        with run.store.transaction() as db:
            assert claims.get(db, 'legendary', '144')['state'] == claims.DELIVERED
            claims.put(db, 'legendary', '144', claims.CONSUMED, frame=run.frame, species=144)
        run.reload(checkpoint, CANNOT_END)
        # An application reload keeps its adventure's rows, so the run's store keeps the spent claim.
        with run.store.reading() as db:
            assert claims.get(db, 'legendary', '144')['state'] == claims.CONSUMED
    finally:
        run.stop()


def test_a_crystal_run_starts_with_the_rows_its_save_carries_and_keeps_its_own_on_a_reload(tmp_path):
    from pokesim.gen2.steps import STEPS
    from pokesim.state import claims
    run, read = headless(2, cartridge(2))
    checkpoint = tmp_path / 'start.state'
    try:
        while run.frame < 2000:
            run.step(read())
        run.store.set(STEPS, {'total': 4321, 'available': True})
        run.steps.read()
        with run.store.transaction() as db:
            claims.put(db, 'legendary', '243', claims.DELIVERED, frame=run.frame, species=243)
        run.save(checkpoint)
    finally:
        run.stop()
    run, read = headless(2, cartridge(2), checkpoint)
    try:
        assert run.steps.value['total'] == 4321
        with run.store.transaction() as db:
            assert claims.get(db, 'legendary', '243')['state'] == claims.DELIVERED
            claims.put(db, 'legendary', '243', claims.CONSUMED, frame=run.frame, species=243)
        run.reload(checkpoint, CANNOT_END)
        # An application reload keeps its adventure's rows, so the run's store keeps the spent claim.
        with run.store.reading() as db:
            assert claims.get(db, 'legendary', '243')['state'] == claims.CONSUMED
    finally:
        run.stop()


def test_a_run_of_an_adventures_store_goes_on_from_its_play_clock(start, tmp_path):
    from pokesim.checkpoints import CheckpointStore
    from pokesim.planning.monitor import STOOD_DOWN
    from pokesim.runtime.headless import HeadlessRun
    from pokesim.runtime.supervision import MONITOR_KEY
    from pokesim.store import Store
    generation, rom, checkpoint = start
    ahead = {'frames': 9000000, 'initialized': True, 'exempt': 700, 'hunts': 3, 'spared': {'3': 40}}
    adventure = tmp_path / 'pokesim.sqlite'
    store = Store(tmp_path)
    store.set('play_clock', ahead)
    store.set(MONITOR_KEY, {STOOD_DOWN: {'hunt:1': 5000000}})
    store.close()
    saved = CheckpointStore(checkpoint.parent).checkpoint_metadata(checkpoint)['frame']
    data_root = os.environ['GEN2_DATA_DIR'] if generation == 2 else None
    for given, clock in ((None, (saved, 0, 0)), (adventure, (9000000, 700, 3))):
        run = HeadlessRun(rom, checkpoint, seed=7, data_root=data_root, store=given)
        try:
            assert (run.play_clock.frames, run.play_clock.exempt, run.play_clock.hunts) == clock
            assert run.store.clock() == clock[0]
            assert (run.policy.monitor_tables.get(STOOD_DOWN) or {}) == ({'hunt:1': 5000000} if given else {})
            # The run plays on a copy of its own.
            run.store.set('play_clock', {})
        finally:
            run.stop()
    store = Store(tmp_path)
    assert store.get('play_clock') == ahead
    store.close()


@pytest.mark.parametrize('event', ['none', 'reload', 'demand'])
def test_two_runs_of_one_checkpoint_and_seed_record_the_same_trace(start, tmp_path, event):
    heads = [play(start, tmp_path / name, event) for name in ('first', 'second')]
    assert heads[0] and heads[0] == heads[1]
    rom = start[1]
    segments = sorted(tmp_path.glob('*/*/segment.jsonl.gz'))
    assert len(segments) == 2
    for path in segments:
        assert core.main(['verify', str(path), '--rom', str(rom)]) == 0
        records = core.Trace.read(path).records
        assert not [record for record in records if record.get('unrecorded')]
        if event == 'reload':
            assert any(record['kind'] == 'load' and record.get('reason') == 'reload' for record in records)
        if event == 'demand':
            assert any(record['kind'] == 'input' and record.get('source') == 'trade_demand' for record in records)
