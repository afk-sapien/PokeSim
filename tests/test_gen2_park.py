"""Parking: a stall sets the collection's goal aside in place of a reload.

Gold, Silver and Crystal park a hunt or an activity once and reload on the next stall before new
progress. A story goal, a battle, a glitch and the League always reload. Red, Blue and Yellow always park.
"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from pokesim import config
from pokesim.gen2 import standdown
from pokesim.gen2.emulator import Emulator
from pokesim.gen2.policy import Goal
from pokesim.planning import decide
from pokesim.planning.monitor import FAILURES, Backoff, Monitor
from pokesim.play_clock import PlayClock
from pokesim.runtime.supervision import PARK, RELOAD, Supervisor, Tables
from test_supervision import ladder, never

ZUBAT, GEODUDE = 41, 74
STUCK_FRAMES = config.STUCK_RELOAD_SECONDS * 60
HUNT = Goal('collection_hunt', 'Catch Zubat', 'Route 32', 5, 5, kind='hunt')
SAVE = Path('auto-v1-1.state')


def hunting(**extra):
    """A run hunting Zubat on Route 32 that has stopped moving."""
    loaded, events = [], []
    policy = SimpleNamespace(collection={'target': {'species': ZUBAT}}, goal=HUNT, menu=None, mode='hunting', picked=('hunt', HUNT.key),
                             monitor_tables=Tables(), clock=500000, data=SimpleNamespace(map_ids={}), recoveries=0,
                             decisions=0, in_league=lambda snapshot: False, take_failure=lambda: None,
                             idle=lambda snapshot: False, waiting=lambda snapshot: False, recover=lambda level: None,
                             hopeless_battle=lambda snapshot: False, details=lambda: {})
    store = SimpleNamespace(read=lambda key: None, autosaves=lambda: [SAVE], state_path=lambda name: None,
                            checkpoint_metadata=lambda path: {'frame': 1, 'settled': True})
    values = dict(paused=False, manual_mode=False, preparation=None, store=store, policy=policy,
                  snapshot=SimpleNamespace(valid=True, started=True, map_name='Route 32', x=5, y=6, in_battle=0, hall_of_fame_count=0),
                  frame=100000, last_reload_frame=0, failure_streak=0, invalid_frame=None, battle_frame=None,
                  stuck_frame=100000 - STUCK_FRAMES - 1, screen_frame=100000, progress_frame=100000,
                  supervisor=Supervisor(), play_clock=PlayClock(), progress_exempt=0, adventure_seed=7, reloads=0,
                  last_reload=0,
                  _behind_barrier=lambda metadata: False, _load_state_file=loaded.append, _tick=lambda frames: None,
                  _state_bytes=lambda: b'', _clock_reading=lambda: None,
                  _event=lambda event, snapshot: events.append(event), _check_stall=lambda: None)
    values.update(extra)
    emu = SimpleNamespace(**values)
    emu._unstick = lambda since, why: Emulator._unstick(emu, since, why)
    emu._reset_watch = lambda: Emulator._reset_watch(emu)
    return emu, loaded, events


def failure(policy, key):
    return standdown.monitor(policy).failure(key, policy.clock)


def stop_again(emu, species=GEODUDE):
    emu.policy.goal, emu.policy.picked = HUNT, ('hunt', HUNT.key)
    emu.policy.collection['target'] = {'species': species}
    emu.frame += STUCK_FRAMES + 1
    emu.stuck_frame = emu.frame - STUCK_FRAMES - 1


@pytest.mark.parametrize('extra, kind, body', [
    ({}, decide.STUCK, 'It stopped moving at Route 32'),
    ({'stuck_frame': 100000, 'progress_frame': 100000 - 3 * STUCK_FRAMES - 1}, decide.NO_PROGRESS,
     'It stopped making progress at Route 32'),
    ({'stuck_frame': 100000, 'failure_streak': 3}, decide.MENU_FAILED, 'A menu task for it kept failing at Route 32'),
])
def test_a_hunt_that_stalls_is_set_aside_with_no_reload(extra, kind, body, caplog):
    emu, loaded, events = hunting(**extra)
    Emulator._check_guards(emu)
    assert not loaded and emu.reloads == 0
    # The park takes the first rung of the ladder.
    assert emu.supervisor.reloads == 1
    policy = emu.policy
    assert policy.goal is None and policy.collection['target'] is None
    assert failure(policy, standdown.hunt_key(ZUBAT)) == kind.kind
    assert [event.title for event in events] == ['Set aside: Catch Zubat']
    assert events[0].body.startswith(body)
    assert 'at Route 32 5, 6, setting Catch Zubat aside, step hunting' in caplog.text
    assert emu.failure_streak == 0 and emu.last_reload_frame == emu.stuck_frame == emu.frame


def test_a_parked_hunt_comes_back_once_its_stand_down_on_the_play_clock_runs_out():
    emu, _, _ = hunting()
    Emulator._check_guards(emu)
    policy, key = emu.policy, standdown.hunt_key(ZUBAT)
    parked = policy.clock
    policy.clock = parked + standdown.STAND_DOWN - 1
    assert standdown.standing_down(policy, key)
    policy.clock = parked + standdown.STAND_DOWN
    assert not standdown.standing_down(policy, key)
    assert failure(policy, key) is None
    standdown.monitor(policy).expire(policy.clock)
    assert policy.monitor_tables[FAILURES] == {}


def test_a_second_stall_before_new_progress_reloads():
    emu, loaded, events = hunting()
    Emulator._check_guards(emu)
    stop_again(emu)
    Emulator._check_guards(emu)
    assert loaded == [SAVE] and emu.reloads == 1 and emu.supervisor.reloads == 2
    assert [event.title for event in events] == ['Set aside: Catch Zubat']
    assert standdown.standing_down(emu.policy, standdown.hunt_key(GEODUDE))


def test_new_progress_lets_the_next_stall_park_again():
    emu, loaded, _ = hunting()
    Emulator._check_guards(emu)
    emu.supervisor.reset()
    stop_again(emu)
    Emulator._check_guards(emu)
    assert not loaded and emu.supervisor.reloads == 1
    assert failure(emu.policy, standdown.hunt_key(GEODUDE)) == decide.STUCK.kind


def story(emu):
    goal = Goal('story_whitney', 'Beat Whitney', 'Goldenrod Gym', 5, 5)
    emu.policy.goal, emu.policy.picked = goal, ('story', goal.key)


def stale(emu):
    emu.policy.picked = ('hunt', 'collection_box')


def unpicked(emu):
    emu.policy.picked = None


def battling(emu):
    emu.snapshot.in_battle = 1


def league(emu):
    emu.policy.in_league = lambda snapshot: True


def nothing_to_stand_down(emu):
    emu.policy.collection = {}


def glitched(emu):
    emu.invalid_frame = emu.frame - 601


@pytest.mark.parametrize('setup', [story, stale, unpicked, battling, league, nothing_to_stand_down, glitched])
def test_a_stall_the_collection_cannot_park_reloads_as_before(setup):
    emu, loaded, events = hunting()
    setup(emu)
    Emulator._check_guards(emu)
    assert loaded == [SAVE] and emu.reloads == 1 and emu.supervisor.reloads == 1
    assert not [event for event in events if event.title.startswith('Set aside')]


BOX = Goal('collection_box', 'Make room for new catches', 'Azalea Pokémon Center', 5, 5)


def boxing():
    """A run walking to make room in the box that stopped moving, with a hunt target left from before."""
    emu, loaded, events = hunting()
    emu.policy.goal, emu.policy.picked = BOX, ('holds', BOX.key)
    return emu, loaded, events


def test_a_stalled_box_goal_is_set_aside_and_the_hunt_is_left_alone():
    emu, loaded, events = boxing()
    Emulator._check_guards(emu)
    assert not loaded and emu.reloads == 0
    policy = emu.policy
    assert failure(policy, standdown.hold_key(BOX.key)) == decide.STUCK.kind
    assert policy.collection['target'] == {'species': ZUBAT}
    assert not standdown.standing_down(policy, standdown.hunt_key(ZUBAT))
    assert [event.title for event in events] == ['Set aside: Make room for new catches']


def test_a_parked_box_goal_does_not_come_straight_back():
    from pokesim.gen2 import collection
    emu, _, _ = boxing()
    Emulator._check_guards(emu)
    policy = emu.policy
    snapshot = SimpleNamespace(can_catch=False, box_counts=[20, 3])
    policy.in_league = policy.no_route_waiting = lambda _: False
    policy.storage_goal = lambda snapshot: BOX
    assert collection.holds(policy, snapshot, None, Goal).key == BOX.key
    assert collection.held(policy, snapshot, None, Goal) is None
    policy.clock += standdown.STAND_DOWN
    assert collection.held(policy, snapshot, None, Goal).key == BOX.key


def room_trips(monkeypatch):
    """(a policy with a full box and a spare to let go, its snapshot, the asks for a box and a release trip)."""
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.release import BOX_CAPACITY
    policy = Policy.__new__(Policy)
    policy.monitor_tables, policy.clock, policy.collection, policy.completed = Tables(), 500000, {}, {}
    policy.data, policy.goal = SimpleNamespace(map_ids={'POKECENTER_2F': 2}), None
    policy.in_league = policy.in_transmitter_room = lambda snapshot: False
    policy.storage_target = lambda snapshot: SimpleNamespace(detail=SimpleNamespace(box=0, position=0))
    policy.pc_rated = lambda snapshot: ()
    policy.storage_goal = lambda snapshot: Goal('storage', 'PC', 'AZALEA_POKECENTER_1F', 5, 5)
    monkeypatch.setattr(collection, 'funding_run', lambda *args: None)
    snapshot = SimpleNamespace(can_catch=False, box_counts=[BOX_CAPACITY, BOX_CAPACITY - 3], party=[None] * 6, stored=[],
                               map=1, map_name='Route 32', bug_contest=False)
    return policy, snapshot, (lambda: collection.holds(policy, snapshot, None, Goal), lambda: policy.release_goal(snapshot, None))


def test_no_room_trip_starts_during_a_league_run(monkeypatch):
    policy, snapshot, trips = room_trips(monkeypatch)
    policy.collection['funding'] = 2
    assert [trip() for trip in trips] == [None, None]
    # A release under way before the run finishes first.
    policy.collection['unequip'] = 'spare'
    assert policy.release_goal(snapshot, None, releasing=True).key == 'collection_release'
    policy.collection.clear()
    assert all(trip() for trip in trips)
    policy.goal = Goal('league_will', 'Challenge Will', 'WILLS_ROOM', 5, 5)
    assert policy.release_goal(snapshot, None) is None


def test_a_returned_encounter_lets_a_league_run_close_before_it_asks_for_room(monkeypatch):
    """It comes before the step that closes a won run, and no release starts until that one ran."""
    policy, snapshot, _ = room_trips(monkeypatch)
    monkeypatch.setattr('pokesim.gen2.release.full', lambda *args: False)
    policy.collection['funding'] = 2
    assert policy.returned_encounter(snapshot, Goal, 'Sudowoodo') is None
    policy.collection.clear()
    assert policy.returned_encounter(snapshot, Goal, 'Sudowoodo').key == 'collection_box'


def test_a_room_trip_that_found_no_route_gives_way_until_its_wait_ends(monkeypatch):
    policy, snapshot, trips = room_trips(monkeypatch)
    assert [trip().key for trip in trips] == ['collection_box', 'collection_release']
    for trip in trips:
        policy.goal = trip()
        policy.no_route(snapshot)
        assert trip() is None
    policy.clock += 3600
    assert all(trip() for trip in trips)


@pytest.mark.parametrize('source', ['training', 'collection'])
def test_a_stall_under_another_rung_does_not_set_the_hunt_aside(source):
    emu, loaded, events = hunting()
    goal = Goal('collection_gift', 'Receive a gift Pokémon', 'Route 32', 5, 5)
    emu.policy.goal, emu.policy.picked = goal, (source, goal.key)
    Emulator._check_guards(emu)
    # The goal that stopped has nothing of its own to stand down, so the stall reloads.
    assert loaded == [SAVE] and not [event for event in events if event.title.startswith('Set aside')]


def test_a_park_takes_the_first_rung_of_the_ladder():
    parks = []

    def park():
        parks.append(True)
        return True

    supervisor = Supervisor()
    assert supervisor.climb('stuck', never, park=park).kind == PARK and supervisor.reloads == 1
    assert supervisor.climb('stuck', never, park=park).kind == RELOAD and parks == [True]
    supervisor = ladder(2)
    assert supervisor.climb('stuck', never, park=park, reload_after_park=False).kind == PARK
    assert supervisor.reloads == 3 and supervisor.stalled
    assert Supervisor().climb('stuck', never, park=lambda: False).kind == RELOAD


def test_a_failure_is_kept_only_while_its_key_stands_down():
    tables = {}
    monitor = Monitor(tables, Backoff(100))
    monitor.stand_down('a', 0)
    assert FAILURES not in tables
    monitor.stand_down('a', 0, failure='stuck')
    assert monitor.failure('a', 99) == 'stuck' and monitor.failure('a', 100) is None
    monitor.stand_down('a', 300)
    assert monitor.failure('a', 301) is None
    monitor.stand_down('b', 0, failure='menu_failed')
    monitor.stand_down('c', 0, failure='stuck')
    monitor.clear('c')
    assert tables[FAILURES] == {'b': 'menu_failed'}
    monitor.expire(10 ** 6)
    assert tables[FAILURES] == {}
    for key in 'xyz':
        monitor.stand_down(key, 0, failure='stuck')
    monitor.trim(2)
    assert list(tables[FAILURES]) == ['y', 'z']


@pytest.mark.slow
def test_a_box_goal_parked_from_a_real_checkpoint_stays_aside():
    """A private Gold checkpoint, a stuck scenario under the data folder, whose box goal stopped on Slowpoke Well B2F."""
    import os
    from pokesim.cartridges import rom_candidates
    from pokesim.scenarios import Scenario, find_rom, gen2_data_root, open_run
    from pokesim.scenarios import cartridge as checkpoint_cartridge
    root = Path(__file__).resolve().parents[1]
    folder = Path(os.environ.get('POKESIM_SCENARIOS') or Path(os.environ.get('DATA_DIR', root / 'data')) / 'scenarios')
    folder /= 'gold-slowpoke-well-boulder-20261111'
    if not os.environ.get('GEN2_CARTRIDGE_DIR'):
        pytest.skip('Set GEN2_CARTRIDGE_DIR to private extracted cartridges')
    if not (folder / 'scenario.json').is_file():
        pytest.skip(f'No private {folder.name} scenario')
    if not (gen2_data_root() / 'gen2').is_dir():
        pytest.skip('Set GEN2_DATA_DIR to generated Gen II game data')
    scenario = Scenario.load(folder)
    if find_rom(checkpoint_cartridge(scenario.checkpoint)[1], rom_candidates()) is None:
        pytest.skip('No Gold cartridge for the scenario')
    run, _ = open_run(scenario)
    try:
        policy, events = run.policy, []
        run.step(run.read())
        assert policy.picked == ('holds', BOX.key)
        emu = SimpleNamespace(policy=policy, snapshot=run.read(), failure_streak=0,
                              _event=lambda event, snapshot: events.append(event), _reset_watch=lambda: None)
        Emulator._parking(emu, 'stuck')()
        assert [event.title for event in events] == ['Set aside: Make room for new catches']
        assert failure(policy, standdown.hold_key(BOX.key)) == decide.STUCK.kind
        picks = set()
        for _ in range(300):
            run.step(run.read())
            picks.add(policy.picked)
        assert not [pick for pick in picks if pick and pick[1] == BOX.key], picks
        assert 'Slowpoke Well' not in run.read().map_name, picks
    finally:
        run.stop()


def test_red_sets_a_stationary_project_aside_with_its_failure():
    from pokesim.policies.strategic import StrategicPolicy
    from test_collection import sid, state
    p = StrategicPolicy(7)
    p.collection.project = {'method': 'grass', 'species': sid(132), 'key': 'ditto'}
    p.collection.clock = 10000
    p.recover_stall(state(frame=300))
    assert p.collection.director.monitor.failure('ditto', p.collection.clock) == decide.STUCK.kind


def test_red_sets_a_stalled_box_visit_aside_and_keeps_the_project():
    from dataclasses import replace
    from pokesim.planning.monitor import hold_key
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.runtime.policy import PolicyContext
    from pokesim.strategy_data import MAPS
    from test_box_capacity import full_box
    from test_collection import sid
    from test_strategy import menu
    p = StrategicPolicy(7)
    s = full_box(textbox=True)
    p.observed_map = s.map
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'}, (1, 1), top=(1, 1))
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key == 'party_box'
    p.collection.project = {'method': 'grass', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'key': 'hunt'}
    p.recover_stall(s)
    key = hold_key('party_box')
    monitor = p.collection.director.monitor
    assert monitor.failure(key, p.collection.clock) == decide.STUCK.kind
    assert p.collection.project['key'] == 'hunt'
    # The first step after the recovery waits for the map to settle, and the next one chooses a goal.
    for frame in (400, 500):
        p.step(PolicyContext(replace(s, frame=s.frame + frame), 0, memory))
    assert p.mode != 'waiting for map transition'
    assert p.goal.key != 'party_box'
    p.collection.clock = monitor.until(key)
    assert not p._room_parked('party_box')


def test_red_sets_a_stationary_project_aside_even_after_a_reload():
    from unittest.mock import Mock
    from pokesim.emulator import Emulator as RedEmulator
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.runtime.reload import FRAMES_PER_SECOND
    from test_events import snap
    emu = RedEmulator.__new__(RedEmulator)
    emu.policy = StrategicPolicy(7)
    emu.snapshot = snap(frame=1000)
    emu.supervisor = ladder(1)
    emu.frame = 10 ** 6
    emu.stuck_frame = emu.frame - (config.STUCK_RELOAD_SECONDS + 1) * FRAMES_PER_SECOND
    emu.play_clock = PlayClock()
    emu.input_epoch = 0
    emu._unstick = Mock()
    emu._check_guards()
    emu._unstick.assert_not_called()
    assert emu.policy.recoveries == 1
