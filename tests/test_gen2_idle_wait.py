"""A Gen II run waiting on the cartridge clock keeps busy, and filler work cannot repeat a failure forever."""
import os
from types import SimpleNamespace

import pytest


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    from pokesim.gen2.data import GameData
    return GameData.load(directory, request.param)


def guard(*, waiting, still=False, stuck_frame=None, spared=0, kept=0):
    """One pass of the Gen II guards at frame 1,000,000, with progress last at frame 0. ``spared`` is the
    PlayClock's exempt count now (invariants.spare) and ``kept`` the count when progress last came."""
    from pokesim.gen2.emulator import Emulator
    reloads, recoveries = [], []
    frame = 10 ** 6
    policy = SimpleNamespace(recoveries=0, backouts=0, take_failure=lambda: None, idle=lambda snapshot: still,
                             waiting=lambda snapshot: waiting, recover=lambda level: recoveries.append(level))
    emu = SimpleNamespace(paused=False, manual_mode=False, preparation=None, store=SimpleNamespace(get=lambda key: None),
                          snapshot=SimpleNamespace(valid=True, started=True), frame=frame, last_reload_frame=0,
                          policy=policy, failure_streak=0, invalid_frame=None, battle_frame=None,
                          stuck_frame=frame if stuck_frame is None else stuck_frame, screen_frame=frame,
                          progress_frame=0, progress_exempt=kept, play_clock=SimpleNamespace(exempt=spared),
                          stall=SimpleNamespace(frame=5), waiting=False)
    emu._unstick = lambda since, why: reloads.append((since, why))
    emu._check_stall = lambda: None
    Emulator._check_guards(emu)
    return emu, reloads, recoveries


def test_a_moving_clock_patrol_is_not_reloaded_for_lack_of_progress():
    emu, reloads, recoveries = guard(waiting=True, spared=5)
    assert not reloads and not recoveries and emu.waiting
    assert emu.progress_frame == emu.frame and emu.stall.frame is None
    # The progress clock restarts with the exempt count as it stands, so frames spared before count for nothing.
    assert emu.progress_exempt == 5


def test_a_clock_patrol_that_stops_moving_is_still_stuck():
    emu, reloads, _ = guard(waiting=True, stuck_frame=0)
    assert reloads == [(0, 'stuck')]


def test_without_a_patrol_lack_of_progress_still_reloads():
    emu, reloads, _ = guard(waiting=False)
    assert reloads == [(0, 'no progress')] and not emu.waiting


def test_frames_a_healthy_hunt_spared_are_no_quiet_for_the_no_progress_guard():
    """The frames a healthy hunt spared since progress last came (invariants.spare) count as no quiet, so
    the guard reloads only once the rest pass its limit. The reload still goes back from where progress last
    came, so it picks the save it always did (docs/design/trained-out-adventure.md section 1)."""
    from pokesim import config
    limit = 3 * config.STUCK_RELOAD_SECONDS * 60
    _, reloads, _ = guard(waiting=False, spared=10 ** 6 - limit)
    assert not reloads
    _, reloads, _ = guard(waiting=False, spared=10 ** 6 - limit - 1)
    assert reloads == [(0, 'no progress')]
    # Only the frames spared since progress last came count. Those spared before it are in the count it kept.
    _, reloads, _ = guard(waiting=False, spared=10 ** 6, kept=10 ** 6)
    assert reloads == [(0, 'no progress')]


def test_a_rewinding_reload_keeps_the_guards_watching_the_clock_wait():
    # A reload rewinds the frame counter. The guards must run again from the restored frame, or a
    # clock patrol after the reload is never seen as waiting and its progress clock never restarts.
    from pokesim.gen2.emulator import Emulator
    emu = SimpleNamespace(frame=369_120_000, guard_frame=369_120_060, stall=SimpleNamespace(frame=5), waiting=True,
                          play_clock=SimpleNamespace(exempt=7))
    emu.frame = 368_994_723
    Emulator._reset_watch(emu)
    assert emu.frame >= emu.guard_frame and not emu.waiting and emu.progress_exempt == 7
    # The patrol then counts as waiting at the first check, 60 frames after the reload grace ends.
    emu.frame += 3600
    policy = SimpleNamespace(recoveries=0, backouts=0, take_failure=lambda: None, idle=lambda snapshot: False,
                             waiting=lambda snapshot: True, recover=lambda level: None, goal=None, screen=lambda: None)
    reloads = []
    emu.__dict__.update(paused=False, manual_mode=False, preparation=None, store=SimpleNamespace(get=lambda key: None),
                        snapshot=SimpleNamespace(valid=True, started=True), policy=policy, failure_streak=0)
    emu._unstick = lambda since, why: reloads.append((since, why))
    emu._check_stall = lambda: None
    assert emu.frame >= emu.guard_frame
    Emulator._check_guards(emu)
    assert emu.waiting and emu.progress_frame == emu.frame and not reloads


def patrol_policy(data, visits=None, reachable=lambda point: True):
    return SimpleNamespace(data=data, memory=None,
                           nav=SimpleNamespace(visits=visits or {},
                                               local=lambda snapshot, targets, memory: [0] * 3 if reachable(targets[0]) else None))


def test_clock_patrol_walks_the_grass_instead_of_standing_still(data, monkeypatch):
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Goal
    route = data.map_ids['ROUTE_29']
    grass = [(10, 8, None), (11, 8, None), (13, 8, None), (40, 8, None)]
    monkeypatch.setattr(collection, 'encounter_points', lambda policy, snapshot, mid, method: grass)
    away = SimpleNamespace(map=data.map_ids['NEW_BARK_TOWN'], x=3, y=3)
    goal = collection.patrol(patrol_policy(data), away, Goal, 'Walk the grass while Lapras waits for Friday')
    assert (goal.key, goal.map_name, (goal.x, goal.y)) == ('collection_idle', 'ROUTE_29', collection.PATROL_HOME)
    assert goal.label == 'Walk the grass while Lapras waits for Friday'
    here = SimpleNamespace(map=route, x=11, y=8)
    goal = collection.patrol(patrol_policy(data, {(route, 10, 8): 3}), here, Goal, 'Waiting for night')
    assert (goal.x, goal.y) == (13, 8)
    goal = collection.patrol(patrol_policy(data, reachable=lambda point: point == (40, 8)), here, Goal, 'Waiting')
    assert (goal.x, goal.y) == (40, 8)


def test_the_patrol_counts_as_waiting_but_only_the_wait_tile_as_idle(data):
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    route = data.map_ids['ROUTE_29']
    policy.goal = Goal('collection_idle', 'Walk the grass while Hoothoot waits for night', 'ROUTE_29', 20, 9)
    walking = SimpleNamespace(map=route, x=19, y=9, in_battle=0)
    assert policy.waiting(walking) and not policy.idle(walking)
    assert policy.waiting(SimpleNamespace(map=route, x=19, y=9, in_battle=1))
    assert policy.idle(SimpleNamespace(map=route, x=20, y=9, in_battle=0))
    assert not policy.waiting(SimpleNamespace(map=data.map_ids['NEW_BARK_TOWN'], x=1, y=1, in_battle=0))
    policy.goal = Goal('collection_hunt', 'Hunting', 'ROUTE_29', 20, 9)
    assert not policy.waiting(walking)


def trainee(data, species, level, *, box=None, position=0, held_item=0, trainer_id=1):
    from pokesim.gen2.training import experience_at
    return SimpleNamespace(species=species, level=level, egg=False, box=box, position=position, trainer_id=trainer_id,
                           dvs=(level % 16,) * 5, held_item=held_item, friendship=0, stat_exp=(0,) * 5, name='MON',
                           experience=experience_at(level, data.species[species]['growth']))


def test_sealed_storage_trains_only_the_party_and_never_walks_to_the_pc(data, monkeypatch):
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.memory = None
    share = data.items['EXP_SHARE']
    party = (trainee(data, 154, 100),) + tuple(trainee(data, 18, 50 + slot, position=slot) for slot in range(1, 6))
    stored = (trainee(data, 61, 99, box=12, position=3, held_item=share),)
    snapshot = SimpleNamespace(party=party, stored=stored, items=(), owned={154, 18, 61, 62, 186}, box_counts=(20,) * 14,
                               map=data.map_ids['ROUTE_29'], x=1, y=1, badges=0)
    policy.collection.update(training=None, prerequisites=[])
    rows = [(cost, mon.box is not None, mon.species, training.identity(mon), mon.species, None)
            for cost, mon in ((1, stored[0]), (2, party[2]))]
    monkeypatch.setattr(training, 'projects', lambda *args, **kwargs: rows)
    monkeypatch.setattr(training, 'site', lambda policy, snapshot, project, mon: training.SITE)
    mem = SimpleNamespace(byte=lambda name: 1)
    policy.no_room = lambda snapshot: True
    # The Poliwhirl cheapest to train is boxed, and the Exp. Share it holds cannot come out either.
    assert training.journey(policy, snapshot, mem, Goal, terminal=True) is None
    assert policy.collection['training']['identity'] != training.identity(stored[0])
    assert not policy.monitor_tables.get('stood_down')
    policy.collection['training'] = None
    policy.no_room = lambda snapshot: False
    goal = training.journey(policy, snapshot, mem, Goal, terminal=True)
    assert goal.key == 'collection_train_pc'


def test_a_losing_tower_cap_backs_off_and_other_caps_are_tried():
    from pokesim.gen2 import tower
    from pokesim.gen2.standdown import DECISION_FRAMES
    policy = SimpleNamespace(decisions=1000, clock=1000, collection={}, monitor_tables={})
    tower.record_result(policy, 100, 0)
    assert tower.resting_caps(policy) == {100}
    until = tower.monitor(policy, tower.CAP_BACKOFF).until
    first = until('tower:100')
    assert first - 1000 == 100000 * DECISION_FRAMES and not hasattr(tower, 'RETRY_AFTER')
    tower.record_result(policy, 100, 3)
    assert until('tower:100') - 1000 == 2 * (first - 1000)
    policy.clock = until('tower:100')
    assert tower.resting_caps(policy) == set()
    tower.record_result(policy, 100, 7)
    assert until('tower:100') is None


def test_an_older_save_keeps_its_tower_and_team_back_off():
    from pokesim.gen2 import tower
    from pokesim.gen2.standdown import DECISION_FRAMES, migrate, standing_down, team_key
    from pokesim.runtime.supervision import Tables
    policy = SimpleNamespace(decisions=1000, clock=5000, collection={
        'tower_failed': {'50': {'streak': 2, 'until': 201000}},
        'activity_failed': {'team': ['a', 'b'], 'until': 40000}})
    policy.monitor_tables = Tables(clock=lambda: policy.clock)
    migrate(policy, 1000)
    assert 'tower_failed' not in policy.collection and 'activity_failed' not in policy.collection
    # The save stood at decision 1000, the moment the cap's second shortfall began its wait.
    assert tower.monitor(policy, tower.CAP_BACKOFF).until('tower:50') == 5000 + tower.CAP_BACKOFF.wait(2)
    assert tower.resting_caps(policy) == {50}
    # The team had 39000 decisions left to wait, which now run in frames from the PlayClock.
    policy.clock = 5000 + 39000 * DECISION_FRAMES - 1
    assert standing_down(policy, team_key(['a', 'b']))
    policy.clock += 1
    assert not standing_down(policy, team_key(['a', 'b']))

    def mon(species, level, strength):
        return SimpleNamespace(species=species, level=level, stats=(strength,) * 6, egg=False)
    snapshot = SimpleNamespace(party=(mon(25, 100, 400), mon(26, 100, 420), mon(81, 100, 380)),
                               stored=(mon(16, 50, 150), mon(17, 50, 160), mon(18, 50, 170)))
    assert tower.select_team(snapshot)[0] == 100
    cap, team = tower.select_team(snapshot, {100})
    assert cap == 50 and {m.species for m in team} == {16, 17, 18}
    assert tower.select_team(snapshot, set(range(10, 101, 10))) is None


def test_a_finished_tower_challenge_records_its_shortfall(data, monkeypatch):
    if data.game != 'crystal':
        pytest.skip('Only Crystal has the Battle Tower')
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.memory = None
    policy.collection['tower'] = {'entered': True, 'returning': False, 'cap': 100, 'original': []}
    values = {'sNrOfBeatenBattleTowerTrainers': 1, 'wBattleResult': 1}
    monkeypatch.setattr(tower, 'Memory', lambda *args: SimpleNamespace(byte=lambda name: values[name]))
    monkeypatch.setattr(tower, 'assemble', lambda *args: None)
    snapshot = SimpleNamespace(map=data.map_ids['BATTLE_TOWER_1F'], party=(), frame=100)
    assert tower.journey(policy, snapshot, Goal) is None
    assert policy.collection['tower_result'] == {'wins': 0, 'level': 100}
    assert tower.resting_caps(policy) == {100}
