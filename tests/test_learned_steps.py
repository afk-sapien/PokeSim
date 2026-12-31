"""A press that leads back or aside is no way the map has, so it never shuts a door for good (Navigator.observe)."""
import pytest

from pokesim.policies.navigation import SHUT, Navigator
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.strategy_data import EVENTS, MAPS
from test_collection import state

TOWN, INSIDE = MAPS['CINNABAR_ISLAND'], MAPS['POKEMON_MANSION_1F']
DOOR = TOWN, 6, 4


def ways(nav, pos, frame=0):
    return dict(nav.neighbors(pos, frame))


def pushed(nav, frame, source=DOOR, direction='up', back=(TOWN, 6, 5)):
    nav.observe(source, frame)
    nav.issued(source, direction, frame)
    nav.observe(back, frame + 24)


def test_a_push_back_at_a_door_is_tried_again_and_shuts_it_for_an_hour_when_it_repeats():
    nav = Navigator()
    assert ways(nav, DOOR)['up'][0] == INSIDE
    # The game was still walking the player out of the door when the press went in.
    pushed(nav, 0)
    assert ways(nav, DOOR, 24)['up'][0] == INSIDE and not nav.edges
    pushed(nav, 100)
    assert 'up' not in ways(nav, DOOR, 200) and 'up' not in ways(nav, DOOR, 100 + SHUT)
    assert ways(nav, DOOR, 200 + SHUT)['up'][0] == INSIDE


def test_a_step_that_led_on_is_learned_and_ends_the_count():
    nav = Navigator()
    pushed(nav, 0)
    pushed(nav, 100, back=(INSIDE, 5, 27))
    assert nav.edges[DOOR]['up'] == (INSIDE, 5, 27)
    pushed(nav, 200)
    assert not nav.blocked


def test_a_ledge_and_the_slope_of_cycling_road_are_still_learned():
    nav = Navigator()
    road, hill = MAPS['ROUTE_2'], MAPS['ROUTE_17']
    pushed(nav, 0, (road, 4, 46), 'down', (road, 4, 48))
    pushed(nav, 100, (hill, 10, 50), 'up', (hill, 10, 51))
    assert nav.edges == {(road, 4, 46): {'down': (road, 4, 48)}, (hill, 10, 50): {'up': (hill, 10, 51)}}


def test_a_save_drops_the_pushes_back_it_learned_before():
    nav = Navigator()
    hill = MAPS['ROUTE_17']
    nav.load_state_dict({'visits': [], 'edges': [
        [list(DOOR), 'up', [TOWN, 6, 5]], [list(DOOR), 'down', [TOWN, 6, 5]], [[hill, 10, 50], 'up', [hill, 10, 51]]]})
    assert nav.edges == {DOOR: {'down': (TOWN, 6, 5)}, (hill, 10, 50): {'up': (hill, 10, 51)}}
    assert ways(nav, DOOR)['up'][0] == INSIDE


def test_a_trip_for_a_tm_with_no_way_to_it_gives_way_at_once():
    policy = StrategicPolicy(1)
    policy.tm_plan = {'item': 243, 'target': 0, 'signature': (), 'before': 1, 'after': 2,
                      'ground': (MAPS['VICTORY_ROAD_1F'], 5, 'TEXT_VICTORYROAD1F_TM_SKY_ATTACK')}
    trip = Goal('fetch_tm', 'Collect a TM', 'No way leads there', ((MAPS['VICTORY_ROAD_1F'], 11, 1),))
    policy._no_route(state(map=TOWN, x=6, y=5), trip)
    monitor = policy.collection.director.monitor
    assert policy.tm_plan is None and monitor.standing_down('tm:243', policy.clock)


@pytest.mark.parametrize('left', [False, True])
def test_the_dock_is_shut_once_the_ship_has_left(left):
    flags = bytearray(320)
    if left:
        flags[EVENTS['EVENT_SS_ANNE_LEFT'] // 8] |= 1 << EVENTS['EVENT_SS_ANNE_LEFT'] % 8
    nav = Navigator()
    nav.update_story(state(event_flags=bytes(flags)))
    assert ('down' in ways(nav, (MAPS['VERMILION_CITY'], 18, 30))) is not left
