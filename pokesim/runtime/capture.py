"""Keep a stall bundle at every trigger: the quiet check, a give-up, a loop, a ladder gate or a ladder stall.

``python -m pokesim.replay capture`` turns one into a scenario. Keeping one never stops the game: a failure
is logged.
"""
from __future__ import annotations

import logging
import time
from dataclasses import asdict, is_dataclass

from .. import config, stall_truth
from ..checkpoints import fresh_folder, write_bundle
from ..stalls import BEFORE_STALL_CHECKPOINT
from .trace import pin_state

log = logging.getLogger(__name__)
KINDS = ('quiet', 'give_up', 'loop', 'gate', 'ladder', 'repeat')


def before(store):
    """The save kept from before the stall, or None."""
    return store.state_path(BEFORE_STALL_CHECKPOINT)


def keep_before(host, path, snapshot):
    """Keep the first autosave since progress under its own name, since autosaves rotate out long before a
    stall is noticed. Never one inside a battle, since a reload would bring the battle back."""
    stall = getattr(host, 'stall', None)
    if not (stall and stall.fresh and config.KEEP_STALL_BUNDLES) or snapshot is not None and snapshot.in_battle:
        return
    try:
        host.store.keep_as(path, BEFORE_STALL_CHECKPOINT)
        stall.fresh = False
    except OSError:
        log.exception('cannot keep the save from before a stall')


def prune_trace(host):
    tracer = getattr(host, 'tracer', None)
    if tracer is not None:
        tracer.prune(host.store.autosaves(), hold=before(host.store))


def report(host, snapshot, kind, why='', now=None):
    stall, frame, policy = getattr(host, 'stall', None), getattr(host, 'frame', None), getattr(host, 'policy', None)
    details = policy.details() if hasattr(policy, 'details') else {}
    since = getattr(stall, 'since', None)
    real = None if since is None else int((time.time() if now is None else now) - since) // 60
    # The stall watch counts PlayClock frames. The emulator frame goes back with every reload.
    played = getattr(getattr(host, 'play_clock', None), 'frames', None)
    return {'kind': kind, 'why': why,
            'quiet_game_minutes': stall.game_minutes(played) if stall is not None else None,
            'quiet_real_minutes': real, 'frame': frame, 'map': snapshot.map_name,
            'position': [snapshot.x, snapshot.y], 'in_battle': bool(snapshot.in_battle),
            'objective': details.get('objective'), 'action': details.get('action'), 'reason': details.get('reason'),
            'recoveries': details.get('recoveries', getattr(policy, 'recoveries', 0)),
            'reloads': getattr(host, 'reloads', 0),
            'party': [[getattr(mon, 'name', None) or getattr(mon, 'nick', None), mon.level, mon.hp, mon.status]
                      for mon in snapshot.party]}


def _plain(value):
    return asdict(value) if is_dataclass(value) and not isinstance(value, type) else value


def reload_detail(host, why, target, pin):
    """What the worker holds as its stuck guard goes back to ``target``. Gen I keeps no tile map, so its screen
    is None. ``_unstick`` drops the pin before this row, so ``pin`` is the one ``_drop_pin`` returned."""
    snapshot, policy, frame = host.snapshot, getattr(host, 'policy', None), getattr(host, 'frame', None)
    found = report(host, snapshot, 'reload', why)
    del found['kind']
    tiles, shown = getattr(snapshot, 'tiles', None), getattr(host, 'screen_frame', None)

    def age(name):
        mark = getattr(host, name, None)
        return None if mark is None or frame is None else frame - mark
    menu = getattr(policy, 'menu', None)
    labels = getattr(policy, 'ladder_labels', None) or {}
    offers = [[getattr(offer, 'key', None), getattr(getattr(offer, 'tier', None), 'name', None),
               labels.get(getattr(offer, 'key', None))] for offer in getattr(policy, 'ladder_offers', None) or ()]
    collection = getattr(policy, 'collection', None)
    postgame = collection.get('postgame') if isinstance(collection, dict) else None
    tracer = getattr(host, 'tracer', None)
    return {'report': found, 'goal': policy.goal_record() if hasattr(policy, 'goal_record') else None,
            'screen': None if tiles is None or shown is None else {'tiles': list(tiles), 'unchanged_frames': age('screen_frame')},
            'menu': {'kind': type(menu).__name__, 'state': _plain(menu)} if menu else None,
            'ladder': {'record': getattr(policy, 'ladder_record', None), 'rung': getattr(policy, 'ladder_rung', None),
                       'pick': getattr(policy, 'ladder_pick', None), 'offers': offers},
            'activity': postgame.get('activity') if isinstance(postgame, dict) else None,
            'pin': pin, 'decisions': getattr(policy, 'decisions', None),
            'failure_streak': getattr(host, 'failure_streak', None),
            'last_battle': _plain(getattr(getattr(host, 'last_battle', None), 'battle', None)),
            'ages': {'progress': age('progress_frame'), 'stuck': age('stuck_frame'), 'battle': age('battle_frame')},
            'target': getattr(target, 'name', None),
            'recent': None if tracer is None else [list(step) for step in tracer.recent]}


def reload_row(host, why, target, pin):
    """Call before the load, which replaces what this reads. A failure is logged and never stops the reload."""
    try:
        detail = reload_detail(host, why, target, pin)
    except Exception:
        log.exception('cannot build the reload row')
        return
    stall_truth.write(host.store, 'reload', **detail)


def _segments(tracer, state, manifest, held, policy=None):
    """The closed segments a bundle links. Starting a new segment closes the open one, so the bundle's trace
    ends where its noticed state begins."""
    if tracer is None:
        return []
    if tracer.recording:
        tracer.begin(f'capture-{time.time_ns()}', state, manifest, pin=pin_state(policy))
    return tracer.closed(held)


def keep(host, kind, why='', now=None):
    """Returns the bundle's folder, or None when none was kept."""
    store, snapshot = getattr(host, 'store', None), getattr(host, 'snapshot', None)
    if not config.KEEP_STALL_BUNDLES or snapshot is None or not hasattr(store, 'write_stall_bundle'):
        return None
    try:
        found = report(host, snapshot, kind, why, now)
        state, manifest = host._state_bytes(), host._manifest()
        held = before(store)
        segments = _segments(getattr(host, 'tracer', None), state, manifest, held, getattr(host, 'policy', None))
        folder = store.write_stall_bundle(state, manifest, found, host._shot_png(), held, config.KEEP_STALL_BUNDLES,
                                          segments=segments)
    except Exception:
        log.exception('cannot keep the %s stall bundle', kind)
        return None
    log.warning('kept the %s stall, the save from before it and %d trace segments in %s', kind, len(segments), folder)
    return folder


def keep_run(run, folder, report, before=None, png=None, compress=False):
    """Keep a headless run's bundle in ``folder``, or ``folder-2`` and on when it exists. Returns the folder.
    ``before`` is the save from before the stall."""
    state, manifest = run.state(), run.manifest()
    segments = _segments(getattr(run, 'tracer', None), state, manifest, before, getattr(run, 'policy', None))
    return write_bundle(fresh_folder(folder), state, manifest, report, png, before, segments, compress=compress)
