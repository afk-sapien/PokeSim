"""A worker restart keeps the quiet stretch (stalls.StallWatch) beside the PlayClock it counts on.

The watchdog keeps no window of its own and reads the quiet minutes from the worker's status, so a worker
that started its stretch again at every restart, more often than the alert line, never alerted. A Red,
Blue or Yellow worker also keeps its running hunt's rate (progress_events.GoalWatch), so a healthy hunt
stays healthy through a restart, and the frames it spent from its budget stay no quiet (PlayClock.exempt).
"""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokesim import progress_events
from pokesim.emulator import Emulator
from pokesim.play_clock import PlayClock
from pokesim.progress_events import GoalWatch
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE, KEY, StallWatch, worker_watch
from pokesim.store import Store


def quiet_stretch():
    """A stretch that began at game minute 90, with 30 game minutes a healthy hunt spent from its budget by
    then, alerted and captured at 300, holds a boss attempt's clocks and already kept its save from before
    the stall."""
    stall = StallWatch(exempt=lambda: 30 * MINUTE)
    stall.progress(90 * MINUTE, 1000.0)
    assert stall.check(300 * MINUTE, 5000.0) and stall.capture_due(300 * MINUTE)
    stall.fresh = False
    stall.attempt()
    return stall


def kept(stall):
    return {name: getattr(stall, name) for name in StallWatch.KEPT}


def test_a_restored_stall_watch_goes_on_with_the_stretch_it_kept():
    stall = quiet_stretch()
    back = StallWatch().restore(json.loads(json.dumps(stall.state_dict())))
    assert kept(back) == kept(stall) and back.held == stall.held
    # The stretch goes on: no second alert inside the repeat window, no second capture, the same quiet time.
    assert back.check(301 * MINUTE, 5060.0) is None and not back.capture_due(301 * MINUTE)
    assert back.game_minutes(301 * MINUTE) == 211
    # The exempt frames since the stretch began stay no quiet: 20 more game minutes a healthy hunt spent.
    later = StallWatch(exempt=lambda: 50 * MINUTE).restore(json.loads(json.dumps(stall.state_dict())))
    assert later.base == 30 * MINUTE and later.game_minutes(301 * MINUTE) == 191
    # A store with nothing kept, or something else, starts the stretch at the first check as before.
    for saved in (None, {}, 'x', []):
        assert kept(StallWatch().restore(saved)) == kept(StallWatch())


def test_a_kept_boss_hold_of_another_shape_is_dropped_so_a_loss_puts_back_nothing():
    """A boss attempt holds four clocks, and a loss unpacks all four (StallWatch.lost). A kept hold of any
    other shape, such as three clocks from before the exempt count joined them, raised on the first loss
    after a restart. Restore drops it, so the stretch goes on and the next attempt holds afresh."""
    saved = json.loads(json.dumps(quiet_stretch().state_dict()))
    for wrong in ([90 * MINUTE, 1000.0, None], [90 * MINUTE, 1000.0, None, 0, 0], 'abcd', 7, {}):
        back = StallWatch().restore({**saved, 'held': wrong})
        assert back.held is None
        back.lost()
        assert (back.frame, back.since, back.base) == (90 * MINUTE, 1000.0, 30 * MINUTE)
        assert back.attempt() and back.held == (90 * MINUTE, 1000.0, 5000.0, 30 * MINUTE)


def test_the_worker_watch_goes_on_with_the_kept_stretch_on_the_configured_lines(tmp_path):
    from pokesim import config
    with closing(Store(tmp_path)) as store:
        store.set(KEY, quiet_stretch().state_dict())
        store.exempt = lambda: 50 * MINUTE
        stall = worker_watch(store, store.get(KEY))
        assert kept(stall) == kept(quiet_stretch())
        # It reads the exempt frames from the store's PlayClock.
        assert stall.game_minutes(301 * MINUTE) == 191
        # A new game keeps no stretch.
        assert kept(worker_watch(store)) == kept(StallWatch())
        assert stall.game_frames == config.STALL_ALERT_GAME_MINUTES * MINUTE
        assert stall.real_seconds == config.STALL_ALERT_REAL_MINUTES * 60
        assert stall.repeat_seconds == config.STALL_ALERT_REPEAT_HOURS * 3600


def test_a_goal_watch_resumes_the_last_battle_of_the_goal_a_restart_left_only_for_that_goal(tmp_path):
    with closing(Store(tmp_path)) as store:
        store.clock = lambda: 500 * MINUTE
        watch = GoalWatch()
        watch.key, watch.last = 'hunt:surf', 80 * MINUTE
        saved = json.loads(json.dumps(watch.state_dict()))
        same = GoalWatch().restore(saved)
        same.observe(store, 'hunt:surf')
        assert (same.key, same.last) == ('hunt:surf', 80 * MINUTE)
        other = GoalWatch().restore(saved)
        other.observe(store, 'walk:x')
        other.observe(store, 'hunt:surf')
        assert other.last == 500 * MINUTE
        # A new game keeps nothing of the old one's battles.
        new = GoalWatch().restore(saved)
        new.restart()
        new.observe(store, 'hunt:surf')
        assert new.last == 500 * MINUTE
        for nothing in (None, {}, 'x'):
            fresh = GoalWatch().restore(nothing)
            fresh.observe(store, 'hunt:surf')
            assert fresh.last == 500 * MINUTE
        # A save from before the gap test holds the targets met and no battle, so its goal starts again.
        old = GoalWatch().restore({'key': 'hunt:surf', 'found': 3, 'began': 80 * MINUTE})
        old.observe(store, 'hunt:surf')
        assert old.last == 500 * MINUTE


def test_a_restart_that_stops_before_its_first_goal_keeps_the_hunts_last_battle_for_the_next(tmp_path):
    """A worker restarted and stopped again before its first decision had read no goal, so its autosave
    wrote an empty key and the next restart lost the hunt's last battle. It keeps it until a goal reads it."""
    with closing(Store(tmp_path)) as store:
        store.clock = lambda: 500 * MINUTE
        saved = {'key': 'hunt:surf', 'last': 80 * MINUTE}
        stopped = GoalWatch().restore(saved)
        again = GoalWatch().restore(json.loads(json.dumps(stopped.state_dict())))
        again.observe(store, 'hunt:surf')
        assert again.last == 80 * MINUTE
        # Once a goal has read it, the watch keeps its own goal's last battle.
        assert again.state_dict() == saved
        # A new game keeps nothing to hand on.
        stopped.restart()
        assert not stopped.state_dict()['key']


def red_shell(store):
    """The half of a Red worker that _autosave reads (tests/test_play_clock.py)."""
    from pokesim.audio import AudioFeed
    from pokesim.legendary import LegendaryRecovery
    from test_events import snap
    emu = Emulator.__new__(Emulator)
    emu.store, emu.snapshot, emu.audio, emu._audio_enabled = store, snap(), AudioFeed(), False
    emu.play_clock = PlayClock()
    emu.policy = Mock()
    emu.policy.state_dict.return_value = {}
    emu.mem = Mock()
    emu.mem.to_dict.return_value = {}
    emu.rom_sha1, emu.pb = 'test-rom', Mock(rom_sha256='booted-bytes')
    emu.frame = emu.executed_frames = 0
    emu.legendary_recovery = LegendaryRecovery()
    emu._state_bytes = lambda: b'save'
    return emu


def test_a_red_autosave_keeps_the_quiet_stretch_and_the_hunts_last_battle_beside_the_play_clock(tmp_path):
    with closing(Store(tmp_path)) as store:
        emu = red_shell(store)
        emu.stall = quiet_stretch()
        emu.goal_watch = GoalWatch()
        emu.goal_watch.key, emu.goal_watch.last = 'hunt:surf', 80 * MINUTE
        emu.play_clock.exempt = 40 * MINUTE
        emu._autosave()
    with closing(Store(tmp_path)) as store:
        assert store.get(KEY) == json.loads(json.dumps(emu.stall.state_dict()))
        assert store.get(progress_events.WATCH_KEY) == {'key': 'hunt:surf', 'last': 80 * MINUTE}
        assert PlayClock(store.get('play_clock')).exempt == 40 * MINUTE


def failing_on(store, key):
    """Make ``store`` raise a database error once it has written ``key``, as a full disk can between two
    writes."""
    write = store.set

    def set(name, value):
        write(name, value)
        if name == key:
            raise sqlite3.OperationalError('disk I/O error')
    store.set = set


@pytest.mark.parametrize('generation', [1, 2])
def test_an_autosave_keeps_the_clock_and_the_stretch_beside_it_together_or_not_at_all(tmp_path, generation):
    """The PlayClock carries the exempt frames, and the stretch the exempt count where it began. A crash
    between their writes kept one without the other, so a restart counted a healthy hunt's frames as quiet
    or took quiet frames away. The clock, the stretch and the hunt's rate commit in one transaction."""
    from pokesim.gen2.emulator import Emulator as Gen2
    with closing(Store(tmp_path)) as store:
        if generation == 1:
            emu, last = red_shell(store), progress_events.WATCH_KEY
            emu.goal_watch = GoalWatch()
        else:
            emu, last = Gen2.__new__(Gen2), KEY
            emu.store, emu.play_clock, emu.policy = store, PlayClock(), Mock()
            emu.snapshot = SimpleNamespace(valid=False)
        emu.stall = quiet_stretch()
        emu.play_clock.exempt = 40 * MINUTE
        failing_on(store, last)
        with pytest.raises(sqlite3.OperationalError):
            emu._autosave()
        assert store.get('play_clock') is None and store.get(KEY) is None
        assert store.get(progress_events.WATCH_KEY) is None


def test_a_red_restart_starts_the_new_game_with_no_quiet_stretch_or_hunt_battle(tmp_path):
    with closing(Store(tmp_path)) as store:
        emu = red_shell(store)
        emu._boot, emu.input_epoch = Mock(), 0
        emu._manifest = Mock(return_value={'policy_state': {}, 'run_memory': {}})
        emu.stall = quiet_stretch()
        store.set(KEY, emu.stall.state_dict())
        store.set(progress_events.WATCH_KEY, {'key': 'hunt:surf', 'last': 80 * MINUTE})
        emu._handle_command('restart', None)
        assert kept(emu.stall) == kept(StallWatch())
        assert not store.get(KEY) and not store.get(progress_events.WATCH_KEY)


def test_a_restart_forgets_the_old_games_hunt_and_writes_no_row_for_it(tmp_path):
    """The Stats page showed the old game's hunt until the new one decided, and that decision filed the end of the
    old goal in the new game's progress."""
    from pokesim import statistics
    with closing(Store(tmp_path)) as store:
        emu = red_shell(store)
        emu._boot, emu.input_epoch = Mock(), 0
        emu._manifest = Mock(return_value={'policy_state': {}, 'run_memory': {}})
        emu.goal_watch = store.goal_watch = progress_events.GoalWatch()
        readiness = emu.goal_watch.readiness = Mock()
        emu.goal_watch.observe(store, 'hunt:surf', 'DEX', hunt=(72, 12, 'surf', 'catch'), place=12, method='surf')
        emu._handle_command('restart', None)
        assert statistics.running_hunt(store, str, str) is None
        emu.goal_watch.observe(store, 'story', 'STORY')
        assert store.db.execute('SELECT COUNT(*) FROM progress_events').fetchone()[0] == 0
        assert emu.goal_watch.readiness is readiness


def test_the_quiet_rung_after_an_owner_restart_reads_the_exempt_count_as_at_boot(tmp_path):
    """The counters an owner restart built read no exempt count, so the Quiet rung counted a healthy hunt's
    frames as quiet until the worker was built again. Boot and restart build them in one helper."""
    with closing(Store(tmp_path)) as store:
        emu = red_shell(store)
        emu._boot, emu.input_epoch = Mock(), 0
        emu._manifest = Mock(return_value={'policy_state': {}, 'run_memory': {}})
        emu.stall = quiet_stretch()
        store.exempt = lambda: emu.play_clock.exempt
        emu._handle_command('restart', None)
        emu.play_clock.exempt = 40 * MINUTE
        assert emu.invariants.quiet.counted(100 * MINUTE) == 60 * MINUTE


def test_a_red_worker_built_again_on_its_store_goes_on_with_the_stretch_and_the_hunts_last_battle(tmp_path):
    rom = Path(os.environ.get('ROM_PATH', 'roms/pokered.gb'))
    if not rom.exists():
        pytest.skip('no ROM')
    with closing(Store(tmp_path)) as store:
        store.set(KEY, quiet_stretch().state_dict())
        store.set(progress_events.WATCH_KEY, {'key': 'hunt:surf', 'last': 80 * MINUTE})
        emu = Emulator(store)
        assert kept(emu.stall) == kept(quiet_stretch())
        store.clock = lambda: 500 * MINUTE
        emu.goal_watch.observe(store, 'hunt:surf')
        assert emu.goal_watch.last == 80 * MINUTE


def test_a_gold_silver_or_crystal_autosave_keeps_the_quiet_stretch_and_a_restart_drops_it(tmp_path):
    from pokesim.gen2.emulator import Emulator as Gen2
    from pokesim.state import domains
    with closing(Store(tmp_path)) as store:
        emu = Gen2.__new__(Gen2)
        emu.store, emu.play_clock, emu.policy = store, PlayClock(), Mock()
        # An unreadable screen keeps no checkpoint, but the clock and the stretch beside it are kept.
        emu.snapshot = SimpleNamespace(valid=False)
        emu.stall = quiet_stretch()
        emu._autosave()
        assert store.get(KEY) == json.loads(json.dumps(emu.stall.state_dict()))
    # The owner restart's transaction empties the stretch in both generations, and the rate in Gen I only.
    assert {KEY, progress_events.WATCH_KEY} <= {domain.key for domain in domains.restarted(1)}
    assert KEY in {domain.key for domain in domains.restarted(2)}
    assert progress_events.WATCH_KEY not in {domain.key for domain in domains.restarted(2)}


BATTLE_START = 2_034_258_000


def in_battle(**extra):
    """A wild battle the run has been in since BATTLE_START, read on a screen no checkpoint is taken of."""
    return SimpleNamespace(valid=False, started=True, in_battle=1, map=10, trainer_class=0, enemy_species=81,
                           enemy_level=16, hall_of_fame_count=1, **extra)


def two_reloads_landed(emu, battle, opponents):
    """Two stall reloads that each landed back in ``battle`` (runtime/same_battle.py), then play on in it."""
    from pokesim.runtime import same_battle
    same = same_battle.of(emu)
    for _ in range(2):
        same.loading()
        same.leave(battle, BATTLE_START, opponents, BATTLE_START + 60_000)
        assert same.land(battle, BATTLE_START + 5_000) == (BATTLE_START, set(opponents))
    emu.battle_frame, emu.battle_opponents = BATTLE_START, set(opponents)
    emu.frame = BATTLE_START + 60_000


def test_a_gold_silver_or_crystal_worker_restart_in_a_battle_keeps_its_start_and_its_reload_count(tmp_path, monkeypatch):
    """#920 kept a battle's start and the reloads that landed back in it through a reload, but a worker
    restart forgot both. The restart's first read then started the battle afresh at the save it loaded, so
    the autosave hold let saves from part way through the battle push out the ones from before it, and two
    more reloads had to land in it before the next went to a save from before it."""
    from pokesim.gen2.emulator import Emulator as Gen2
    from pokesim.runtime import same_battle
    battle, opponents = in_battle(), {(81, 16)}
    with closing(Store(tmp_path)) as store:
        emu = Gen2.__new__(Gen2)
        emu.store, emu.play_clock, emu.policy, emu.snapshot = store, PlayClock(), Mock(), battle
        two_reloads_landed(emu, battle, opponents)
        emu._autosave()
    with closing(Store(tmp_path)) as store:
        back = Gen2.__new__(Gen2)
        back.store, back.play_clock, back.throws, back.battle_opponents = store, PlayClock(), None, None
        monkeypatch.setattr(store, 'autosaves', lambda: [Path('auto-v1-0.state')])

        def load(path):
            # The newest autosave was taken 5,000 frames into the battle, and a load restarts the watch.
            back.frame, back.snapshot, back.battle_frame = BATTLE_START + 5_000, battle, None
            Gen2._reset_watch(back)
        back._load_state_file = load
        back._prepare_start()
        Gen2._time_battle(back, battle)
        assert back.battle_frame == BATTLE_START
        assert same_battle.of(back).spent(battle)


def test_a_red_blue_or_yellow_worker_restart_in_a_battle_keeps_its_start_and_its_reload_count(tmp_path, monkeypatch):
    from pokesim import league_history
    from pokesim.runtime import same_battle
    monkeypatch.setattr(league_history, 'recover', lambda store, rom: None)
    battle = in_battle()
    with closing(Store(tmp_path)) as store:
        emu = Emulator.__new__(Emulator)
        emu.store, emu.play_clock, emu.policy, emu.snapshot = store, PlayClock(), Mock(), battle
        two_reloads_landed(emu, battle, ())
        emu._autosave()
    with closing(Store(tmp_path)) as store:
        back = Emulator.__new__(Emulator)
        back.store, back.rom, back.isolated_ram, back.thread = store, None, False, Mock()
        back.mem, back.throws, back.battle_frame = SimpleNamespace(championships=0), None, None
        monkeypatch.setattr(store, 'autosaves', lambda: [Path('auto-v1-0.state')])

        def load(path):
            back.frame, back.snapshot = BATTLE_START + 5_000, battle
        back._load_state_file = load
        back.start()
        Emulator._time_battle(back, battle)
        assert back.battle_frame == BATTLE_START
        assert same_battle.of(back).spent(battle)
