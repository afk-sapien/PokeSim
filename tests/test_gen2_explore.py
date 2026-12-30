"""A Gold, Silver or Crystal run also battles trainers it passed by and picks berries (gen2/explore.py)."""
import copy
from types import SimpleNamespace

import pytest

from pokesim.gen2 import explore
from pokesim.gen2.policy import Goal
from pokesim.runtime.supervision import Tables
from test_gen2_less_waiting import expedition, lead, snapshot

HOUR = 60 * 3600
TRAINERS = {'NEAR': 0x4000, 'FAR': 0x4010, 'GONE': 0x4020}


class Rom:
    """The first bytes of each script, and the trees picked today."""

    def __init__(self, picked=0):
        self.picked = picked
        self.scripts = {0x4000: b'\x01\x00', 0x4010: b'\x02\x00', 0x4020: b'\x03\x00', 0x4030: bytes([explore.TREE, 10])}

    def __getitem__(self, place):
        return self.scripts[place[1].start]


@pytest.fixture
def world(monkeypatch):
    def person(script, kind='OBJECTTYPE_TRAINER', event='-1'):
        return {'script': script, 'kind': kind, 'event': event}
    maps = {1: {'constant': 'HERE', 'objects': [person('NearFruitTree', 'OBJECTTYPE_SCRIPT')]},
            2: {'constant': 'THERE', 'objects': [person('NEAR'), person('GONE', event='HIDDEN')]},
            3: {'constant': 'AWAY', 'objects': [person('FAR')]},
            4: {'constant': 'FAST_SHIP_B1F', 'objects': [person('NEAR')]}}
    data = SimpleNamespace(maps=maps, events={'BEAT_NEAR': 1, 'BEAT_FAR': 2, 'BEAT_GONE': 3, 'HIDDEN': 4},
                           map_ids={entry['constant']: mid for mid, entry in maps.items()},
                           symbols={**{name: (3, place) for name, place in TRAINERS.items()}, 'NearFruitTree': (3, 0x4030)})
    policy, state = expedition(data), snapshot([lead()])
    run = SimpleNamespace(policy=policy, state=state, set={'HIDDEN'}, blocked=set())
    state.event, state.pockets = run.set.__contains__, {'items': []}
    policy.nav = SimpleNamespace(walk=lambda snapshot, mid: None if mid in run.blocked else [0] * mid)
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 1, 1)
    policy.reachable_path = lambda *args: []
    run.today = 16
    run.mem = SimpleNamespace(memory=Rom(), byte=lambda name, place=0: (
        run.today if name == 'wDailyFlags1' else run.mem.memory.picked.to_bytes(4, 'little')[place]))
    run.go = lambda: explore.journey(policy, state, run.mem, Goal)
    return run


def test_the_nearest_berry_or_trainer_comes_first_and_stays_the_goal_until_it_is_done(world):
    assert world.go().map_name == 'HERE'
    world.mem.memory.picked = 1 << 9
    assert world.go().map_name == 'THERE'
    # Another one got nearer.
    world.mem.memory.picked = 0
    assert world.go().map_name == 'THERE'
    world.set.add('BEAT_NEAR')
    assert world.go().map_name == 'HERE'


def test_a_beaten_a_hidden_and_a_sailing_trainer_are_left_out(world):
    world.mem.memory.picked = 1 << 9
    world.set.update({'BEAT_NEAR', 'BEAT_FAR'})
    assert world.go() is None


def test_every_tree_is_ripe_again_the_next_day(world):
    world.mem.memory.picked = 1 << 9
    assert world.go().map_name == 'THERE'
    world.policy.collection['explore'], world.today = None, 0
    assert world.go().map_name == 'HERE'


def test_berries_leave_room_in_the_bag(world):
    world.state.pockets['items'] = [(item, 1) for item in range(explore.POCKET - explore.SPARE + 1)]
    assert world.go().map_name == 'THERE'


def test_a_place_with_no_way_there_is_passed_over(world):
    world.blocked.update({1, 2})
    assert world.go().map_name == 'AWAY'


def test_one_that_never_ends_stands_down_after_a_turn_of_game_time_and_for_about_a_day(world):
    policy = world.policy
    policy.monitor_tables, policy.clock = Tables(), 5000
    began, goal = policy.clock, world.go()
    while goal.map_name == 'HERE' and policy.clock < 2 * explore.TURN:
        policy.clock += 600
        goal = world.go()
    assert goal.map_name == 'THERE' and explore.TURN <= policy.clock - began <= explore.TURN + 1200
    policy.collection['explore'] = None
    policy.clock += 23 * HOUR
    assert world.go().map_name == 'THERE'
    policy.collection['explore'] = None
    policy.clock += HOUR
    assert world.go().map_name == 'HERE'


def test_a_reload_keeps_the_time_one_trainer_took(world):
    policy = world.policy
    policy.monitor_tables, policy.clock = Tables(), 5000
    world.go()
    saved = copy.deepcopy(policy.collection)
    for _ in range(30 * 6):
        policy.clock += 600
        assert world.go().map_name == 'HERE'
    # The store keeps the monitor's tables and the clock, and the save takes the rest back.
    policy.collection, began = saved, policy.clock
    while world.go().map_name == 'HERE' and policy.clock - began < explore.TURN:
        policy.clock += 600
    assert policy.clock - began <= 8 * 3600
