"""The Cycling Road gates turn back a player without a Bicycle, and Route 17 pulls a player who presses nothing
downhill, so navigation rides it one way."""
from pokesim.policies.gates import CYCLING_ROAD
from pokesim.policies.navigation import Navigator
from pokesim.strategy_data import ITEMS, MAPS
from test_events import snap

GATE = MAPS['ROUTE_18_GATE_1F']


def test_without_a_bicycle_the_guards_close_the_cycling_road_gates():
    """The guard walks a player without a Bicycle back from each of these tiles."""
    nav = Navigator()
    nav.update_story(snap(map=GATE, badges=255))
    for name, coords in CYCLING_ROAD:
        assert all((MAPS[name], x, y) in nav.story_blocks for x, y in coords)
    assert all(target != (GATE, 4, 4) for _, target in nav.neighbors((GATE, 5, 4), 0))


def test_with_a_bicycle_cycling_road_is_ridden_downhill_only():
    """A short northbound press on Route 17 is undone by the downhill pull before the next one."""
    nav = Navigator()
    nav.update_story(snap(map=GATE, badges=255, items=((ITEMS['BICYCLE'], 1),)))
    for name, coords in CYCLING_ROAD:
        assert not any((MAPS[name], x, y) in nav.story_blocks for x, y in coords)
    road, top, bottom = MAPS['ROUTE_17'], (MAPS['ROUTE_17'], 3, 10), (MAPS['ROUTE_17'], 3, 100)
    assert nav.distance_lookup(top, 0)([bottom]) is not None
    assert nav.distance_lookup(bottom, 0)([top]) is None
    # Each step across also rolls down the hill, so the way across comes first.
    assert [direction for direction, _ in nav.neighbors(top, 0)] == ['left', 'right', 'down']
    # A rider near the top is in line before the hill begins.
    nav.route((MAPS['ROUTE_16'], 17, 10), [(road, 4, 17)], 0)
    assert {pos[1] for pos, _, _ in nav.path if pos[0] == road} == {4}
    # A step up the bot once saw itself take is no way either.
    nav.edges = {bottom: {'up': (road, 3, 99)}}
    assert all(direction != 'up' for direction, _ in nav.neighbors(bottom, 0))


def test_no_way_on_cycling_road_crosses_the_water():
    """The game refuses Surf there, and the way back up from the shore of Route 17 is closed."""
    nav = Navigator()
    nav.update_story(snap(map=GATE, badges=255, items=((ITEMS['BICYCLE'], 1),)))
    nav.can_surf = True
    road, center = MAPS['ROUTE_17'], (MAPS['FUCHSIA_POKECENTER'], 3, 4)
    assert nav.route((road, 18, 75), [center], 0)
    assert (road, 18, 123) not in {pos for pos, _, _ in nav.path}
    for shore in ((MAPS['ROUTE_16'], 15, 15), (road, 18, 123), (MAPS['ROUTE_18'], 13, 9)):
        assert all(direction != 'down' for direction, _ in nav.neighbors(shore, 0))


def test_a_player_in_a_dead_end_of_route_17_rides_up_and_around_to_the_gate():
    """A held press climbs, and Up is the only way out of the two squares above the water."""
    nav = Navigator()
    nav.update_story(snap(map=GATE, badges=255, items=((ITEMS['BICYCLE'], 1),)))
    road = MAPS['ROUTE_17']
    for x in (1, 18):
        assert nav.route((road, x, 123), [(MAPS['FUCHSIA_POKECENTER'], 3, 4)], 0) == 'up'
        assert GATE in {pos[0] for pos, _, _ in nav.path}
        assert [pos for pos, way, _ in nav.path if pos[0] == road and way == 'up'] == [(road, x, 123)]
