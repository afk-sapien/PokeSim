"""A stall keeps the moment it was noticed and the save from before it began."""
import json
import os
from contextlib import nullcontext
from pathlib import Path
from types import MethodType, SimpleNamespace

from pokesim import config
from pokesim.checkpoints import CheckpointStore
from pokesim.emulator import BEFORE_STALL_CHECKPOINT, Emulator
from pokesim.runtime.emulator import EmulatorBase
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE, StallWatch

MANIFEST = {'policy_state': {}, 'run_memory': {}, 'frame': 5}
HELD = 'Stuck: reloads did not help'


def test_a_kept_autosave_outlives_pruning_and_still_validates(tmp_path):
    store = CheckpointStore(tmp_path / 'states')
    first = store.write_checkpoint(b'before', MANIFEST)
    store.keep_as(first, BEFORE_STALL_CHECKPOINT)
    for index in range(3):
        store.write_checkpoint(b'later %d' % index, MANIFEST)
    store.prune_autosaves(2)
    kept = store.state_path(BEFORE_STALL_CHECKPOINT)
    assert not first.exists() and kept.read_bytes() == b'before'
    assert store.checkpoint_metadata(kept)['frame'] == 5
    # Keeping a newer save replaces the old one instead of failing on the existing name.
    store.keep_as(store.latest_state(), BEFORE_STALL_CHECKPOINT)
    assert kept.read_bytes() == b'later 2' and len(store.autosaves()) == 2


def test_equal_filesystem_timestamps_keep_the_newest_autosave(tmp_path, monkeypatch):
    store = CheckpointStore(tmp_path / 'states')
    stamps = iter((9, 10, 11))
    monkeypatch.setattr('pokesim.checkpoints.time.time_ns', lambda: next(stamps))
    saves = [store.write_checkpoint(str(index).encode(), MANIFEST) for index in range(3)]
    for path in saves:
        os.utime(path, ns=(1_000_000_000, 1_000_000_000))
    original_glob = Path.glob

    def reordered_glob(path, pattern):
        if path == store.states and pattern == 'auto-*.state':
            return iter((saves[2], saves[0], saves[1]))
        return original_glob(path, pattern)

    monkeypatch.setattr(Path, 'glob', reordered_glob)
    assert store.latest_state() == saves[2]
    store.prune_autosaves(2)
    assert not saves[0].exists()
    assert saves[1].exists() and saves[2].exists()


def test_a_stall_bundle_holds_both_saves_and_old_bundles_are_dropped(tmp_path, monkeypatch):
    store = CheckpointStore(tmp_path / 'states')
    store.keep_as(store.write_checkpoint(b'before', MANIFEST), BEFORE_STALL_CHECKPOINT)
    stamps = iter(f'2026092{n}T000000Z' for n in range(1, 5))
    monkeypatch.setattr('pokesim.checkpoints.time.strftime', lambda *a: next(stamps))
    for _ in range(3):
        folder = store.write_stall_bundle(b'noticed', MANIFEST, {'map': 'Seafoam Islands B4F'}, b'png',
                                          store.state_path(BEFORE_STALL_CHECKPOINT), keep=2)
    assert [path.name for path in sorted(store.stalls.iterdir())] == ['stall-20260922T000000Z', 'stall-20260923T000000Z']
    bundle = CheckpointStore(folder)
    assert (folder / 'before.state').read_bytes() == b'before' and (folder / 'noticed.png').read_bytes() == b'png'
    assert bundle.checkpoint_metadata(folder / 'before.state') and bundle.checkpoint_metadata(folder / 'noticed.state')
    assert json.loads((folder / 'report.json').read_text(encoding='utf-8')) == {'map': 'Seafoam Islands B4F', 'has_before': True}
    without = store.write_stall_bundle(b'noticed', MANIFEST, {}, None, None, keep=2)
    assert not (without / 'before.state').exists() and not json.loads(
        (without / 'report.json').read_text(encoding='utf-8'))['has_before']


def test_only_progress_marks_the_next_autosave_as_the_one_to_keep():
    watch = StallWatch(game_minutes=120, real_minutes=0)
    assert watch.fresh
    watch.fresh = False
    watch.quiet(10 * MINUTE, 20)
    # The play clock goes on through a reload, so the quiet stretch does too, and nothing is fresh.
    assert not watch.fresh and watch.quiet(12 * MINUTE, 80) == (2, 1)
    watch.progress(13 * MINUTE, 90)
    assert watch.fresh


def game(tmp_path, **extra):
    store = CheckpointStore(tmp_path / 'states')
    snapshot = SimpleNamespace(valid=True, started=True, in_battle=0, map_name='Seafoam Islands B4F', x=4, y=9,
                               party=(SimpleNamespace(name='Lapras', level=40, hp=0, status=0),))
    store.get = store.read = lambda key: None
    store.set = store.prune_events = store.prune_attachments = store.prune_reward_results = lambda *a: None
    store.prune_milestone_saves = store.prune_milestone_shots = lambda *a: None
    # The autosave writes the clock and the stretch in one store transaction.
    store.transaction = nullcontext
    playing = SimpleNamespace(store=store, snapshot=snapshot, stall=StallWatch(game_minutes=120, real_minutes=0),
                              play_clock=SimpleNamespace(state_dict=dict, frames=0), policy=SimpleNamespace(state_dict=dict, details=dict),
                              _state_bytes=lambda: b'state', _manifest=lambda: dict(MANIFEST), _shot_png=lambda: b'png',
                              reloads=3, frame=0, loads=[], **extra)
    # Each generation's _autosave ends in the base's write, which reads the fake's own fields.
    playing._write_autosave = MethodType(EmulatorBase._write_autosave, playing)
    playing._autosave = MethodType(Emulator._autosave, playing)
    playing._reload_in_place = MethodType(EmulatorBase._reload_in_place, playing)
    playing._load_before_stall = MethodType(EmulatorBase._load_before_stall, playing)
    playing._hold_stall = MethodType(EmulatorBase._hold_stall, playing)
    playing._behind_barrier = MethodType(EmulatorBase._behind_barrier, playing)
    playing._load_state_file = playing.loads.append
    return playing


def stalled(playing, minutes=130):
    playing.stall.progress(0, 0)
    playing.play_clock.frames = minutes * MINUTE
    return playing


def test_the_first_quiet_bundle_saves_the_game_and_loads_it_back_once_until_progress(tmp_path):
    seen = []
    playing = stalled(game(tmp_path, STALL_NOTE=Emulator.STALL_NOTE, _event=lambda event, snapshot: seen.append(event)))
    Emulator._check_stall(playing, 600)
    # The save of this moment, so the reload takes nothing back. It is never kept as the save from before the stall.
    loaded, = playing.loads
    assert loaded == playing.store.latest_state() and loaded.read_bytes() == b'state'
    assert playing.store.state_path(BEFORE_STALL_CHECKPOINT) is None
    # The bundle and the alert are as they were.
    assert len(list(playing.store.stalls.iterdir())) == 1 and [event.type for event in seen] == ['stall']
    # A reload is not progress, so the same quiet stretch goes on. With no save from before the stall it never loads
    # again, and the hold one more stall limit on asks for help once.
    for minutes in (131, 300, 3000, 3001):
        playing.play_clock.frames = minutes * MINUTE
        Emulator._check_stall(playing, 600 + minutes * 60)
    assert playing.loads == [loaded] and [event.title for event in seen].count(HELD) == 1
    playing.stall.progress(3000 * MINUTE, 10 ** 6)
    playing.play_clock.frames = 3130 * MINUTE
    Emulator._check_stall(playing, 2 * 10 ** 6)
    assert len(playing.loads) == 2 and playing.loads[1] != loaded


def test_a_stretch_the_reload_in_place_left_quiet_loads_its_first_save_and_then_holds(tmp_path):
    seen = []
    playing = game(tmp_path, STALL_NOTE='', _event=lambda event, snapshot: seen.append(event))
    playing._manifest = lambda: {**MANIFEST, 'play_clock': {'frames': playing.play_clock.frames}}
    playing.stall.progress(10 * MINUTE, 0)
    playing.play_clock.frames = 15 * MINUTE
    Emulator._autosave(playing)
    kept = playing.store.state_path(BEFORE_STALL_CHECKPOINT)
    for minutes in (130, 249, 250, 369):
        playing.play_clock.frames = minutes * MINUTE
        Emulator._check_stall(playing, 600 + minutes * 60)
    # The reload in place at the stall limit, then one limit later the first save of the stretch.
    in_place, before = playing.loads
    assert before == kept and in_place != kept and HELD not in [event.title for event in seen]
    playing.play_clock.frames = 370 * MINUTE
    Emulator._check_stall(playing, 600 + 370 * 60)
    assert len(playing.loads) == 2 and [event.title for event in seen].count(HELD) == 1
    # The kept save is from before the next stretch, so loading it would take back the progress that began it.
    playing.stall.progress(400 * MINUTE, 10 ** 5)
    for minutes in (520, 640, 760):
        playing.play_clock.frames = minutes * MINUTE
        Emulator._check_stall(playing, 10 ** 5 + minutes * 60)
    assert len(playing.loads) == 3 and playing.loads[2] != kept


def test_a_quiet_stretch_reloads_without_a_bundle_and_never_while_a_trade_holds_the_game(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'KEEP_STALL_BUNDLES', 0)
    playing = stalled(game(tmp_path, STALL_NOTE='', _event=lambda event, snapshot: None))
    Emulator._check_stall(playing, 600)
    assert len(playing.loads) == 1 and not playing.store.stalls.exists()
    held = stalled(game(tmp_path / 'held', STALL_NOTE='', _event=lambda event, snapshot: None))
    held.store.get = held.store.read = lambda key: {'id': 'trade'} if key == 'trade_hold' else None
    Emulator._check_stall(held, 600)
    assert held.loads == [] and held.store.latest_state() is None


def test_the_first_autosave_after_progress_is_kept_and_later_ones_leave_it_alone(tmp_path):
    playing = game(tmp_path)
    Emulator._autosave(playing)
    kept = playing.store.state_path(BEFORE_STALL_CHECKPOINT)
    first = kept.stat().st_mtime_ns
    assert not playing.stall.fresh
    playing._state_bytes = lambda: b'inside the stall'
    Emulator._autosave(playing)
    assert kept.read_bytes() == b'state' and kept.stat().st_mtime_ns == first
    playing.stall.progress(10, 10)
    Emulator._autosave(playing)
    assert playing.store.state_path(BEFORE_STALL_CHECKPOINT).read_bytes() == b'inside the stall'


def test_a_save_inside_a_battle_is_never_the_one_kept(tmp_path):
    playing = game(tmp_path)
    playing.snapshot.in_battle = 2
    Emulator._autosave(playing)
    assert playing.store.state_path(BEFORE_STALL_CHECKPOINT) is None and playing.stall.fresh


def test_a_reported_stall_leaves_a_bundle_and_the_setting_turns_it_off(tmp_path, monkeypatch):
    seen = []
    playing = game(tmp_path, STALL_NOTE=Emulator.STALL_NOTE, _event=lambda event, snapshot: seen.append(event))
    Emulator._autosave(playing)
    playing.stall.progress(0, 0)
    playing.play_clock.frames = 130 * MINUTE
    Emulator._check_stall(playing, 600)
    folder, = playing.store.stalls.iterdir()
    report = json.loads((folder / 'report.json').read_text(encoding='utf-8'))
    assert report['has_before'] and report['reloads'] == 3 and report['party'] == [['Lapras', 40, 0, 0]]
    assert (folder / 'before.state').read_bytes() == b'state' and len(seen) == 1
    monkeypatch.setattr(config, 'KEEP_STALL_BUNDLES', 0)
    playing.stall.progress(0, 0)
    Emulator._check_stall(playing, 700)
    assert len(list(playing.store.stalls.iterdir())) == 1 and len(seen) == 2
