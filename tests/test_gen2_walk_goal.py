"""A walk goes on under the goal the plan gave it until something the plan reads changes (kept_walk.py)."""
import json
from dataclasses import fields, replace
from types import SimpleNamespace

import pytest

from pokecore.gen2.ram import Snapshot
from pokesim.gen2.policy import Goal, kept_walk
from pokesim.planning.errand import Trip
from pokesim.planning.monitor import SPENT
from pokesim.runtime.policy import Action, PolicyContext
from pokesim.runtime.requests import Requests
from tests.test_gen2_battle_start import Cartridge, policy_on_route

PLACE = Goal('collection_hunt', 'Hunt', 'SILVER_CAVE_ROOM_2', 30, 7)
OTHER = Goal('collection_wait', 'Wait', 'SILVER_CAVE_ROOM_2', 2, 7)
SHOP = Goal('buy_supplies', 'Buy capture supplies', 'VIOLET_MART', 1, 3, 'left')


class Walk:
    """A policy on a long straight walk, and how often it asked the plan."""

    def __init__(self, data, monkeypatch):
        self.data = data
        self.policy, self.snapshot, _, _ = policy_on_route(data, monkeypatch)
        policy, snapshot = self.policy, self.snapshot
        vars(snapshot).update(stored=(), pockets={}, coins=0, owned=frozenset(), seen=frozenset(), egg_ready=False,
                              event=lambda name: False, badges=0, map_name='Silver Cave', trainer_class=0,
                              enemy_species=1, enemy_level=5)
        self.plan, self.asks, self.time, self.day = PLACE, 0, 0, 0
        self.path = ['right']

        def journey(snapshot, mem):
            self.asks += 1
            return self.plan
        policy.journey = journey
        policy.errand_allowed = lambda snapshot, mem: True
        policy.heal.offer = lambda policy, snapshot: (None, None)
        policy.shop.offer = lambda policy, snapshot, **kwargs: (None, None)
        policy.level_lead = lambda snapshot: None
        policy.in_league = lambda snapshot: False
        policy.field_cure = lambda snapshot: False
        policy.detour = lambda *args: (None, False)
        policy.nav.toward = lambda *args, **kwargs: self.path
        policy.nav.explore = lambda *args, **kwargs: None
        policy.walk = lambda snapshot, memory, path: Action(path[0], 16, 16)
        # The first answer is asked for once more, then the walk goes on.
        self.step()
        self.step()
        assert self.asks == 2
        self.asks = 0

    def step(self, moves=1, frames=16):
        self.snapshot.x += moves
        self.policy.clock += frames
        memory = Cartridge(self.data, wMapWidth=40, wTimeOfDay=self.time, wCurDay=self.day)
        return self.policy.step(PolicyContext(self.snapshot, self.policy.clock, memory))[0]


@pytest.fixture
def walk(data, monkeypatch):
    return Walk(data, monkeypatch)


def test_a_walk_does_not_ask_the_plan_again(walk):
    for _ in range(10):
        assert walk.step().button == 'right'
        assert walk.policy.goal is PLACE and walk.policy.picked[1] == PLACE.key
    assert walk.asks == 0


def ask(policy):
    """Put a person's request in the policy's queue."""
    policy.requests = Requests()
    policy.requests.edit({'op': 'add', 'request': {'id': 'a', 'kind': 'hunt', 'hours': 2, 'target': {
        'species': 25, 'success': 'any', 'rating': None, 'place': None, 'method': 'wild'}}})


CHANGES = {
    'party': lambda walk: setattr(walk.snapshot, 'party', (SimpleNamespace(
        egg=False, species=1, level=5, moves=(), held_item=0, hp=9, max_hp=9, status=0, pp=()),)),
    'pc': lambda walk: setattr(walk.snapshot, 'stored', (SimpleNamespace(egg=False, species=1, box=0),)),
    'items': lambda walk: setattr(walk.snapshot, 'items', ((1, 1),)),
    'pockets': lambda walk: setattr(walk.snapshot, 'pockets', {'balls': ((4, 1),)}),
    'money': lambda walk: setattr(walk.snapshot, 'money', 500),
    'coins': lambda walk: setattr(walk.snapshot, 'coins', 50),
    'events': lambda walk: setattr(walk.snapshot, 'event_flags', b'\1' + bytes(255)),
    'map': lambda walk: setattr(walk.snapshot, 'map', walk.data.map_ids['ROUTE_36']),
    'owned': lambda walk: setattr(walk.snapshot, 'owned', frozenset({3})),
    'seen': lambda walk: setattr(walk.snapshot, 'seen', frozenset({3})),
    'egg ready': lambda walk: setattr(walk.snapshot, 'egg_ready', True),
    'roaming beast back': lambda walk: setattr(walk.snapshot, 'roamers', (
        {'species': 244, 'level': 40, 'map': walk.data.map_ids['ROUTE_37'], 'hp': 1},)),
    'day': lambda walk: setattr(walk, 'day', 5),
    'story step': lambda walk: walk.policy.completed.update(ice_path=1),
    'stand-down': lambda walk: walk.policy.monitor_tables.setdefault('stood_down', {}).update(hunt=1),
    'missing route': lambda walk: walk.policy.unreachable().record('heal', 'ROUTE_36', [(1, 1)], 0),
    'time of day': lambda walk: setattr(walk, 'time', 2),
    'trade request': lambda walk: setattr(walk.policy, 'demand', {25: 1}),
    'request queue': lambda walk: ask(walk.policy),
    'claim returned': lambda walk: setattr(walk.policy, 'returned', {150}),
    'peer supply': lambda walk: setattr(walk.policy, 'peer_supply', {150}),
    'peers': lambda walk: setattr(walk.policy, 'peers', 2),
}


@pytest.mark.parametrize('change', CHANGES)
def test_a_change_the_plan_reads_asks_it_at_the_next_step(walk, change):
    walk.step()
    CHANGES[change](walk)
    walk.plan = OTHER
    walk.step()
    assert walk.asks == 1 and walk.policy.goal is OTHER


def test_the_changes_name_every_part_of_the_snapshot(walk):
    assert set(kept_walk.SNAPSHOT) <= {field.name for field in fields(Snapshot)}


def test_a_searchs_spent_budget_does_not_ask(walk):
    walk.policy.monitor_tables.setdefault(SPENT, {})['hunt'] = 5
    walk.step()
    walk.policy.monitor_tables[SPENT]['hunt'] = 21
    walk.step()
    assert walk.asks == 0


def test_the_place_reached_asks(walk):
    walk.snapshot.x = PLACE.x - 2
    walk.step()
    assert walk.asks == 0
    walk.step()
    assert walk.asks == 1


def test_a_second_step_that_did_not_move_asks(walk):
    walk.step(moves=0)
    assert walk.asks == 0
    walk.step(moves=0)
    assert walk.asks == 1


def test_a_missing_route_asks(walk):
    walk.path = None
    walk.step()
    assert walk.asks == 0
    walk.step()
    assert walk.asks == 1


def test_a_walk_asks_after_its_longest_time(walk):
    walk.step(frames=kept_walk.LONGEST - 17)
    assert walk.asks == 0
    walk.step(frames=17)
    assert walk.asks == 1


def test_an_answer_that_changed_is_asked_for_once_more(walk):
    walk.snapshot.money, walk.plan = 500, OTHER
    walk.snapshot.x = 10
    for _ in range(4):
        walk.step()
    assert walk.asks == 2


def test_a_reason_with_a_running_clock_is_the_same_answer(walk):
    def journey(snapshot, mem):
        walk.asks += 1
        return replace(PLACE, reason=f'{walk.asks} min')
    walk.policy.journey = journey
    walk.snapshot.money = 500
    for _ in range(4):
        walk.step()
    assert walk.asks == 1


def test_an_errand_that_starts_or_ends_asks(walk):
    walk.policy.shop.offer = lambda policy, snapshot, **kwargs: (SHOP, None)
    walk.step()
    assert walk.asks == 0 and walk.policy.goal is SHOP
    walk.step()
    assert walk.asks == 1
    walk.step()
    assert walk.asks == 1 and walk.policy.goal is SHOP
    walk.policy.shop.offer = lambda policy, snapshot, **kwargs: (None, None)
    walk.step()
    walk.step()
    assert walk.asks == 2 and walk.policy.goal is PLACE


def test_the_step_after_a_menu_a_talk_or_a_battle_asks(walk):
    policy, snapshot = walk.policy, walk.snapshot
    policy.menu, policy.menu_step = object(), lambda snapshot, mem: 'a'
    walk.step(moves=0)
    policy.menu = None
    walk.step()
    assert walk.asks == 1
    tiles, snapshot.tiles = snapshot.tiles, [*snapshot.tiles[:12], '┌' + '─' * 18 + '┐', *snapshot.tiles[13:]]
    policy.unknown_yes_no = lambda snapshot: None
    walk.step(moves=0)
    snapshot.tiles = tiles
    walk.step()
    assert walk.asks == 2
    snapshot.in_battle, policy.battle = 1, lambda snapshot, mem: Action('a', 8, 8)
    for _ in range(3):
        walk.step(moves=0)
    snapshot.in_battle = 0
    walk.step()
    assert walk.asks == 3


def test_a_load_and_a_goal_set_aside_ask(walk):
    walk.policy.on_restore()
    walk.policy.nav.observe = lambda snapshot, interrupted=False: None
    walk.policy.nav.toward = lambda *args, **kwargs: walk.path
    walk.step()
    assert walk.asks == 1
    walk.step()
    # What the emulator does when it parks a goal that stalled.
    walk.policy.pick = walk.policy.pick_offer = None
    walk.step()
    assert walk.asks == 2


@pytest.mark.parametrize('give_up', [False, True])
def test_a_hunt_the_stuck_guard_sets_aside_on_a_kept_walk_is_the_hunts(walk, monkeypatch, give_up):
    from pokesim.gen2.emulator import Emulator
    from tests.test_gen2_kept_goal import hunting_rung
    from tests.test_gen2_park import ZUBAT, hunting
    policy = walk.policy
    hunting_rung(policy, PLACE)
    policy.ladder_rung = policy.ladder_record = 'hunt'
    walk.snapshot.money = 1
    for _ in range(4):
        walk.step()
        assert policy.picked == ('hunt', PLACE.key)
        assert (policy.goal_record()['kind'], policy.goal_record()['tier']) == ('hunt', 'progress')
    assert policy.kept_walk.settled
    policy.collection['target'] = {'species': ZUBAT}
    emu, loaded, _ = hunting(policy=policy)
    policy.idle = policy.waiting = policy.hopeless_battle = lambda snapshot: False
    if give_up:
        monkeypatch.setattr('pokesim.gen2.emulator.capture.keep', lambda *args: None)
        assert Emulator._give_up(emu, 'stuck')
        assert policy.ladder_rung is None
    else:
        Emulator._check_guards(emu)
    assert not loaded and policy.goal is None
    asked = []
    policy.journey = lambda snapshot, mem: asked.append(1) or OTHER
    walk.step()
    assert asked == [1] and policy.goal is OTHER


def test_a_save_a_stall_report_and_a_request_on_a_kept_walk_name_the_goal_it_runs(walk):
    from pokesim.gen2.policy import Policy
    from pokesim.runtime import capture
    from tests.test_gen2_kept_goal import hunting_rung
    policy = walk.policy
    hunting_rung(policy, PLACE)
    asked, offer = [], policy.journey

    def journey(snapshot, mem):
        # The collection stamps its pick as it answers.
        asked.append(1)
        goal = offer(snapshot, mem)
        policy.ladder_rung = policy.ladder_record = 'hunt'
        policy.ladder_pick = goal.key
        return goal
    policy.journey = journey
    walk.snapshot.money = 1
    walk.step()
    assert asked == [1]
    for _ in range(4):
        walk.step()
        assert policy.goal is PLACE and policy.picked == ('hunt', PLACE.key)
        assert (policy.goal_record()['kind'], policy.goal_record()['tier']) == ('hunt', 'progress')
    assert asked == [1]
    host = SimpleNamespace(policy=policy, snapshot=walk.snapshot, frame=policy.clock)
    ladder = capture.reload_detail(host, 'stuck', None)['ladder']
    assert (ladder['record'], ladder['rung'], ladder['pick']) == ('hunt', 'hunt', PLACE.key)
    saved = json.loads(json.dumps(policy.state_dict()))
    other = Policy(walk.data, seed=2, starter='cyndaquil')
    other.load_state_dict(saved)
    assert other.ladder_record == 'hunt' and other.goal is None
    policy.load_state_dict(saved)
    policy.nav.observe = lambda snapshot, interrupted=False: None
    policy.nav.toward = lambda *args, **kwargs: walk.path
    walk.step()
    assert asked == [1, 1] and policy.picked == ('hunt', PLACE.key)
    walk.step()
    asked.clear()
    walk.step()
    assert not asked
    ask(policy)
    walk.step()
    assert asked == [1]


@pytest.mark.parametrize('after', [((4, 30, 7),), ((4, 30, 9),), ((4, 31, 8),), ((4, 31, 7), (5, 30, 6)), ()])
def test_a_person_who_moves_at_the_goals_place_asks(walk, after):
    # The goal's tile and side come from where the person it walks to stands.
    walk.snapshot.objects = ((4, 31, 7),)
    walk.step()
    walk.step()
    walk.asks = 0
    walk.step()
    assert walk.asks == 0
    walk.snapshot.objects = after
    walk.step()
    assert walk.asks == 1


def test_a_person_who_comes_into_view_away_from_home_asks(walk):
    # Out of view, a goal's tile comes from the person's place in the map data.
    town = walk.data.maps[walk.data.map_ids['VIOLET_CITY']]
    index, home = next((i, obj) for i, obj in enumerate(town['objects'], 1) if obj['x'] > 14)
    walk.plan = Goal('story', 'Talk', 'VIOLET_CITY', home['x'] - 1, home['y'], 'right')
    vars(walk.snapshot).update(map=walk.data.map_ids['VIOLET_CITY'], x=1, y=home['y'])
    walk.step()
    walk.step()
    walk.asks = 0
    walk.step()
    assert walk.asks == 0
    walk.snapshot.objects = ((index, home['x'] - 6, home['y'] - 3),)
    walk.step()
    assert walk.asks == 1


def test_a_person_who_moves_elsewhere_does_not_ask(walk):
    for x in range(10, 16):
        walk.snapshot.objects = ((4, x, 3),)
        walk.step()
    assert walk.asks == 0


def test_a_lapras_that_swims_onto_the_kept_place_is_met_where_it_is(walk, monkeypatch):
    from pokesim.gen2 import collection
    policy, snapshot, data = walk.policy, walk.snapshot, walk.data
    cave = data.maps[data.map_ids['UNION_CAVE_B2F']]
    index = next(i for i, obj in enumerate(cave['objects'], 1) if obj['script'] == 'UnionCaveLapras')
    monkeypatch.setattr(collection, 'wanted', lambda *args: True)
    vars(snapshot).update(map=data.map_ids['UNION_CAVE_B2F'], x=6, y=31, badges=65535, can_catch=True,
                          pockets={'balls': ((data.items['ULTRA_BALL'], 20),)}, objects=((index, 11, 31),),
                          event=lambda name: name == 'EVENT_GOT_HM03_SURF',
                          party=(SimpleNamespace(egg=False, species=131, level=50, moves=(57,), held_item=0, hp=99,
                                                 max_hp=99, status=0, pp=()),))
    policy.nav.collision = lambda *args: cave['collision']
    policy.nav.local = lambda snapshot, targets, *args, **kwargs: (
        None if targets[0] in {(x, y) for _, x, y in snapshot.objects}
        else ['right'] * (abs(targets[0][0] - snapshot.x) + abs(targets[0][1] - snapshot.y)))
    friday = SimpleNamespace(byte=lambda name: 5 if name == 'wCurDay' else 0)
    policy.journey = lambda snapshot, mem: collection.lapras(policy, snapshot, friday, Goal)
    walk.step()
    walk.step()
    assert (policy.goal.x, policy.goal.y, policy.goal.face) == (10, 31, 'right')
    snapshot.objects = ((index, 10, 31),)
    walk.step()
    assert (policy.goal.x, policy.goal.y, policy.goal.face) == (snapshot.x, 31, 'right') == (9, 31, 'right')


def test_the_story_site_reads_no_ask_from_an_earlier_step(walk):
    # Only the asking itself names a goal the collection's, so a kept step cannot read the last one's answer.
    policy = walk.policy
    policy.collection_decision, policy.collection_goal, policy.ladder_hold = policy.decisions, PLACE, None
    assert policy.story_site(PLACE) == 'rung'
    walk.step()
    assert walk.asks == 0 and policy.story_site(PLACE) == 'story'


TRIPS = [Goal(key, key, 'SILVER_CAVE_ROOM_2', 30, 7) for key in ('collection_fetch_tm', 'collection_breed_pc')]


@pytest.mark.parametrize('trip', TRIPS, ids=lambda goal: goal.key)
def test_one_step_that_turns_slides_or_waits_does_not_end_a_trips_walk(walk, trip):
    walk.plan, walk.snapshot.money = trip, 1
    walk.step()
    walk.step()
    walk.asks = 0
    walk.policy.unknown_yes_no = lambda snapshot: None
    # On ice no path starts, though the map's regions still join the place.
    walk.policy.joined = lambda snapshot, surf: True
    for _ in range(3):
        walk.step(moves=0)
        walk.step()
        walk.path = None
        walk.step()
        walk.path = ['right']
        walk.step()
        walk.snapshot.script_running = 255
        walk.step(moves=0)
        walk.snapshot.script_running = 0
        walk.step()
    assert walk.asks == 0 and walk.policy.goal is trip
    # A change on such a step asks at once.
    walk.path = None
    walk.step()
    walk.path, walk.snapshot.pockets = ['right'], {'items': ((1, 1),)}
    walk.step()
    assert walk.asks == 1


RELEASE = Goal('collection_release', 'Make room in storage', 'SILVER_CAVE_ROOM_2', 30, 7)


def test_a_walk_to_the_pc_for_a_release_asks_only_once_its_reason_is_gone(walk):
    offers = [RELEASE]
    walk.policy.release_goal = lambda snapshot, mem, releasing=False: offers[0]
    for _ in range(6):
        walk.step()
        assert walk.policy.goal is RELEASE
    # The first step with the errand is the walk under the old goal.
    assert walk.asks == 0
    # The owner keeps the last spare.
    offers[0] = None
    walk.step()
    assert walk.asks == 1 and walk.policy.goal is PLACE


@pytest.mark.parametrize('change', ['party', 'pockets', 'request queue', 'trade request'])
def test_a_change_the_plan_reads_asks_nothing_during_a_walk_for_a_release_which_goes_first(walk, change):
    walk.policy.release_goal = lambda snapshot, mem, releasing=False: RELEASE
    walk.step()
    walk.step()
    assert walk.asks == 0
    CHANGES[change](walk)
    walk.step()
    assert walk.asks == 0 and walk.policy.goal is RELEASE


def test_an_errand_wins_over_a_kept_goal_as_over_a_new_one(walk):
    walk.policy.heal.offer = lambda policy, snapshot: (SHOP, None)
    walk.step()
    assert walk.asks == 0 and walk.policy.goal is SHOP and walk.policy.pick is PLACE
    assert isinstance(walk.policy.trip, Trip) and walk.policy.trip.goal is SHOP
