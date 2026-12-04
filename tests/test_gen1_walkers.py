"""A Gen I route treats a person walking on the loaded map as a wall where the person stands now.

The route index kept only people who stand still, so a walker in a corridor was routed through and
the walk bumped into it, on the learned steps and the drawn ones, ordinary and open routes alike.
"""
from types import SimpleNamespace

import pytest

from pokesim.policies import navigation
from test_events import snap

HALL, YARD = 10101, 10102
START, END = (HALL, 0, 1), (HALL, 4, 1)


@pytest.fixture
def hall(monkeypatch):
    def world(symbol):
        # One row of floor between two walls, with an alcove below the middle square.
        tiles = [[9] * 5, [0] * 5, [9, 9, 0, 9, 9]]
        return {'symbol': symbol, 'width': 5, 'height': 3, 'tileset': 'MART', 'tiles': tiles,
                'passable': [0], 'warps': [], 'connections': [], 'objects': [], 'inactive_warps': []}
    worlds = {HALL: world('TEST_HALL'), YARD: world('TEST_YARD')}
    worlds[HALL]['objects'] = [[3, 2, 'SPRITE_NPC', 'WALK', 'TEST_WALKER']]
    monkeypatch.setattr(navigation, 'WORLD', worlds)
    monkeypatch.setattr(navigation, 'MAPS', {**navigation.MAPS, 'TEST_HALL': HALL, 'TEST_YARD': YARD})
    monkeypatch.setattr(navigation, 'DATA', {**navigation.DATA, 'toggle_objects': [[HALL, 0]]})
    return worlds


def routes(nav, hidden=b''):
    """The first step of the ordinary route and of the open route from the hall's west end to its east end."""
    state = snap(map=HALL, x=START[1], y=START[2], frame=100, hidden_objects=hidden)
    nav.update_story(state)
    ordinary = nav.route(START, {END}, state.frame)
    nav.path.clear()
    nav.target = None
    return ordinary, nav.open_route(state, (END,))


def at(nav, *spots):
    nav.live_map = HALL
    nav.live_positions = list(spots)
    return nav


def test_a_walker_in_the_only_corridor_blocks_both_routes_until_it_moves(hall):
    nav = at(navigation.Navigator(), (2, 1))
    assert routes(nav) == (None, None)
    # It moved into the alcove, so the corridor is open again.
    assert routes(at(nav, (2, 2))) == ('right', 'right')


def test_a_walker_blocks_a_learned_step_too(hall):
    nav = at(navigation.Navigator(), (2, 1))
    nav.edges[(HALL, 1, 1)] = {'right': (HALL, 2, 1)}
    nav.edges[(HALL, 2, 1)] = {'right': (HALL, 3, 1)}
    assert routes(nav) == (None, None)
    assert routes(at(nav, (2, 2))) == ('right', 'right')


def test_a_walker_closes_the_corridor_only_for_now(hall):
    """A walk with no way past a walker keeps its goal, since the walker moves aside (Navigator.closed_for_now)."""
    nav = at(navigation.Navigator(), (2, 1))
    assert routes(nav) == (None, None)
    assert nav.closed_for_now(START, {END}, 100)
    # The check leaves the walker a wall where it stands.
    assert routes(nav) == (None, None)
    hall[HALL]['objects'][0][3] = 'STAY'
    still = at(navigation.Navigator(), (2, 1))
    assert routes(still) == (None, None) and not still.closed_for_now(START, {END}, 100)


@pytest.mark.parametrize('move', ['WALK', 'STAY'])
def test_a_project_stands_down_only_when_more_than_a_walker_closes_its_way(hall, move):
    # The whole no-route turn (StrategicPolicy._no_route): a walker in the corridor leaves the project to
    # its short wait, and a person who stands there for good stands the project down as before.
    from pokesim.policies.progression import Goal
    from pokesim.policies.strategic import StrategicPolicy
    hall[HALL]['objects'][0][3] = move
    policy = StrategicPolicy(42)
    policy.nav = at(navigation.Navigator(), (2, 1))
    assert routes(policy.nav) == (None, None)
    abandoned = []
    # A project under way, with the director's record the failed attempt goes to.
    policy.collection = SimpleNamespace(director=policy.collection.director, project=True, abandon=abandoned.append)
    goal = Goal('collect_dex', 'Catch a Pokémon', 'Reach the grass', (END,))
    policy._no_route(snap(map=HALL, x=START[1], y=START[2], frame=100), goal)
    assert policy.mode == 'no route' and policy.no_route_waiting(goal)
    assert abandoned == ([] if move == 'WALK' else ['No route to Catch a Pokémon']), abandoned


def test_a_still_person_in_the_corridor_blocks_as_before(hall):
    hall[HALL]['objects'][0][3] = 'STAY'
    assert routes(at(navigation.Navigator(), (2, 1))) == (None, None)


def test_a_hidden_walker_is_no_wall(hall):
    # The game hid the walker's slot, so its stale position must not shut the corridor.
    assert routes(at(navigation.Navigator(), (2, 1)), hidden=b'\x01') == ('right', 'right')


def test_a_walker_with_no_live_position_is_no_wall(hall):
    # On another map, or past the slots read, where the walker is now is unknown.
    nav = at(navigation.Navigator(), (2, 1))
    nav.live_map = YARD
    assert routes(nav) == ('right', 'right')
    assert routes(at(navigation.Navigator())) == ('right', 'right')
