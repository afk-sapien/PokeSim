from dataclasses import replace

import pytest

from pokesim.policies.navigation import DIRS, Navigator
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.strategy_data import MAPS, WORLD
from test_events import snap
from test_screen import fake_mem
from test_strategy import flags, mon
from test_travel import prepare_navigation, trainer


def head_out(s, goal=None, boulder=None, strength=False):
    """The policy and its first action from ``s`` once the collection picks ``goal``, a Zapdos hunt by
    default. ``boulder`` moves one live object, (index, square), and ``strength`` has Strength on."""
    policy = StrategicPolicy(0)
    prepare_navigation(policy, s)
    if boulder:
        index, square = boulder
        policy.nav.live_positions[index] = square
    if goal is None:
        goal = Goal('collect_static', 'Collect Zapdos', '', ((MAPS['POWER_PLANT'], 4, 10),))
        policy.collection.project = {'method': 'static', 'species': 75}
    # The collection pick runs after the Champion falls, so the goal it is handed is the plan placeholder.
    policy.goal = Goal('collect_plan', 'Plan', 'Plan')
    policy.collection.pick = lambda *args: (goal, None, None)
    policy.pickups.pick = lambda *args: None
    memory = fake_mem({})
    if strength:
        memory[0xD728] = 1
    return policy, policy._overworld(s, memory)[0]


def test_remembered_steps_cannot_cross_a_reset_switch_gate():
    m = MAPS['VICTORY_ROAD_2F']
    source, gate, beyond = (m, 22, 14), (m, 23, 14), (m, 24, 14)
    nav = Navigator()
    nav.load_state_dict({'edges': [[list(source), 'right', list(gate)],
                                   [list(gate), 'right', list(beyond)]]})
    closed = snap(map=m, party=(mon(moves=(70, 0, 0, 0)),))
    nav.update_story(closed)
    assert ('right', gate) not in nav.neighbors(source, 0)
    assert nav.route(source, [beyond], 0) is None

    opened = replace(closed, event_flags=flags('EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH2'))
    nav.update_story(opened)
    assert ('right', gate) in nav.neighbors(source, 0)
    assert nav.route(source, [beyond], 0) == 'right'

    nav.update_story(closed)
    assert nav.route(source, [beyond], 0) is None


def test_healing_from_middle_floor_can_reach_the_upper_puzzle():
    s = trainer(x=14, y=9, frame=100,
                party=(mon(hp=30, max_hp=100, moves=(70, 0, 0, 0), pp=(0, 0, 0, 0)),))
    policy = StrategicPolicy(7)
    policy.nav.update_story(s)
    policy.nav.live_map = s.map
    policy.nav.live_positions = [(o[0], o[1]) for o in WORLD[s.map]['objects']]
    action = policy._overworld(s, bytearray(65536))[0]
    assert policy.mode == 'following objective'
    assert action.button in ('up', 'down', 'left', 'right')
    assert policy.nav.target == frozenset({(MAPS['VICTORY_ROAD_3F'], 23, 7)})


def test_legendary_expedition_leaves_closed_east_pocket_by_accessible_ladder():
    policy, action = head_out(trainer(x=24, y=13))
    assert action.button in ('down', 'right')
    assert policy.nav._open_navigation is not None
    assert policy.nav._open_navigation.path[-1][2] == (MAPS['VICTORY_ROAD_3F'], 27, 15)


def test_return_corridor_drops_accessible_boulder_before_unreachable_upper_switch():
    s = trainer(map=MAPS['VICTORY_ROAD_3F'], x=23, y=10)
    policy, action = head_out(s, boulder=(-2, (22, 10)), strength=True)
    assert action.button == 'down'
    assert policy.mode == 'moving a boulder onto the switch'
    assert policy.boulders.task == (s.map, ('BOULDER4', (23, 15)))


def test_after_lower_return_switch_climb_to_upper_puzzle_not_back_to_east_pocket():
    s = trainer(x=22, y=16, event_flags=flags('EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH2',
                                            'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2'))
    policy, _ = head_out(s, boulder=(-1, (9, 16)))
    assert policy.nav._open_navigation.path[-1][2] == (MAPS['VICTORY_ROAD_3F'], 23, 7)


def test_open_upper_switch_continues_to_western_ladder_for_southern_expedition():
    s = trainer(map=MAPS['VICTORY_ROAD_3F'], x=23, y=7,
                event_flags=flags('EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH1',
                                  'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2',
                                  'EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH2'))
    policy, _ = head_out(s, boulder=(-4, (3, 5)))
    assert policy.nav._open_navigation.path[-1][2] == (MAPS['VICTORY_ROAD_2F'], 1, 1)


@pytest.mark.parametrize('key', ['collect_static', 'buy_tm'])
def test_a_trip_south_from_the_plateau_takes_the_western_ladder_whatever_its_goal(key):
    # A Blue run with every switch set came back down from the Plateau to buy a TM in Celadon.
    # The purchase trip dropped through the hole instead and found no way on from the second floor.
    from pokesim.tm_shop import COUNTER
    s = trainer(map=MAPS['VICTORY_ROAD_3F'], x=27, y=7,
                event_flags=flags('EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH1', 'EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH2',
                                  'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH1', 'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2'))
    policy, _ = head_out(s, Goal(key, 'Head south', '', (COUNTER,)))
    assert policy.goal.key == key
    assert policy.nav._open_navigation.path[-1][2] == (MAPS['VICTORY_ROAD_2F'], 1, 1)


def test_open_middle_switch_continues_to_first_floor_for_southern_expedition():
    s = trainer(x=2, y=11, event_flags=flags('EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH1'))
    policy, _ = head_out(s, boulder=(-3, (1, 16)))
    assert policy.nav._open_navigation.path[-1][2] == (MAPS['VICTORY_ROAD_1F'], 1, 1)


def test_western_return_ladder_pushes_its_own_boulder_onto_the_entrance_switch():
    s = trainer(x=1, y=1)
    policy, _ = head_out(s, strength=True)
    # The boulder below the ladder reaches the switch itself, so no clearing push comes first.
    assert policy.mode == 'moving a boulder onto the switch'
    assert policy.boulders.task == (s.map, ('BOULDER2', (1, 16)))


def test_first_floor_return_clears_corridor_before_reopening_exit():
    s = trainer(map=MAPS['VICTORY_ROAD_1F'], x=1, y=1)
    policy, _ = head_out(s, strength=True)
    assert policy.boulders.task == (s.map, ('BOULDER3', frozenset({(17, 13)}), True))
    # After the last clearing push a boulder can reach the entrance switch.
    (_, _, x, y), direction = policy.boulders.path[-1]
    dx, dy = DIRS[direction]
    policy.nav.live_positions[-1] = (x + dx, y + dy)
    after = replace(s, x=x, y=y)
    task, direction = policy.boulders.switch_push(after, policy.nav)
    assert direction is not None and task[1] == (17, 13)


def test_open_switches_and_loose_boulders_follow_the_flags_and_the_floor():
    from pokesim.policies.puzzles import loose_boulders, open_switches
    s = trainer()
    policy = StrategicPolicy(0)
    prepare_navigation(policy, s)
    assert open_switches(s) == ((1, 16), (9, 16))
    # The dropped boulder is hidden until the third floor's hole switch is set.
    assert loose_boulders(s, policy.nav) == ('BOULDER1', 'BOULDER2')
    solved = trainer(event_flags=flags('EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH1',
                                       'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2'))
    prepare_navigation(policy, solved)
    policy.nav.live_positions[-1] = (1, 16)
    assert open_switches(solved) == ((9, 16),)
    # A boulder resting on a switch stays there, whichever boulder it is.
    assert loose_boulders(solved, policy.nav) == ('BOULDER1', 'BOULDER2')


def test_east_corridor_pushes_its_boulder_aside_toward_a_ladder_that_leads_south():
    s = trainer(map=MAPS['VICTORY_ROAD_3F'], x=27, y=14,
                event_flags=flags('EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH1',
                                  'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2'))
    goal = Goal('collect_passage', 'Return to Kanto', '', ((MAPS['ROUTE_23'], 8, 138),))
    policy, action = head_out(s, goal, strength=True)
    assert action.button == 'up'
    assert policy.mode == 'moving a boulder onto the switch'
    name, squares, fresh = policy.boulders.task[1]
    # The east ladder leads only back to the shut pocket of the second floor, so it is not an exit.
    assert name == 'BOULDER3' and not fresh and (27, 15) not in squares and (23, 15) in squares
