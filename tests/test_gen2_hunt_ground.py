"""A hunt on the player's own map aims only at tiles the regions join to where the player stands.

On Dec 25 a Gold hunt that entered Victory Road stood on the cave's door at (13, 5) and aimed at (13, 4), the
floor outside the cave's wall. The step search leaves a door on any side, so it took that floor for one step
away. The walk itself goes by the regions, found no route and gave the hunt a failed attempt.
"""
from types import SimpleNamespace

import pytest
from pokecore.gen2.maps import ice_solids

from pokesim.gen2 import collection
from pokesim.gen2.navigation import Navigator
from pokesim.gen2.policy import Goal
from pokesim.gen2.routes import reachable
from test_gen2_postgame import expedition, lead, row, snapshot


@pytest.fixture
def hunting(data):
    """The tile a search picks from where the player stands, with ``method`` on ``place``."""
    def aim(place, at, method='grass', nav=None):
        policy = expedition(data)
        policy.nav = nav or Navigator(data)
        view = snapshot([lead()])
        view.map, (view.x, view.y), view.objects = data.map_ids[place], at, ()
        goal = collection.hunt(policy, view, Goal, target=row(view.map, method=method), label='Search')
        assert goal.key == 'collection_hunt'
        return goal.x, goal.y
    return aim


def test_a_hunt_on_a_cave_door_aims_inside_the_cave(hunting, data):
    x, y = hunting('VICTORY_ROAD', (13, 5))
    regions = Navigator(data).regions
    mid = data.map_ids['VICTORY_ROAD']
    inside = regions.memberships(mid, (13, 5), True, True, arrive=True)
    assert (x, y) != (13, 4) and regions.memberships(mid, (x, y), True, True) == inside


def places(data, method):
    """Every map with ``method`` tiles, with a standing tile of each kind: each warp and one tile of each region
    a player can get to."""
    nav = Navigator(data)
    walked = reachable(data, nav.regions)
    policy = SimpleNamespace(data=data, nav=nav, memory=None)
    for mid, entry in data.maps.items():
        view = SimpleNamespace(map=mid)
        points = collection._encounter_points(policy, mid, method, False, nav.collision(view), frozenset(), 0)
        if not points:
            continue
        ground = {}
        for point, region in nav.regions.regions(mid, True, True).items():
            if (mid, region) in walked:
                ground.setdefault(region, point)
        for at in [(warp['x'], warp['y']) for warp in entry['warps']] + list(ground.values()):
            yield nav, mid, at, points


@pytest.mark.parametrize('method', ['grass', 'surf'])
def test_every_tile_the_steps_reach_stays_but_those_behind_a_door(data, method):
    """From water, from ground behind a Cut tree and from a warp, the regions drop a tile only from a door."""
    dropped = set()
    for nav, mid, at, points in places(data, method):
        view = snapshot([lead()])
        view.map, (view.x, view.y), view.event = mid, at, lambda name: False
        view.objects = [(index, obj['x'], obj['y']) for index, obj in enumerate(data.maps[mid]['objects'], 1)
                        if obj['sprite'] == 'SPRITE_BOULDER']
        if mid in nav.regions.ice_maps:
            nav.regions.observe_solids(mid, ice_solids(data, view, mid))
        warps = {(warp['x'], warp['y']) for warp in data.maps[mid]['warps']}
        for region in {frozenset(nav.regions.memberships(mid, point[:2], True, True)) for point in points}:
            point = next(point for point in points
                         if frozenset(nav.regions.memberships(mid, point[:2], True, True)) == region)
            if nav.local(view, [point[:2]], None, surf=True) is None:
                continue
            if not collection.joined(nav.regions, view, mid, [point]):
                dropped.add((data.maps[mid]['constant'], at, at in warps))
                assert collection.joined(nav.regions, view, mid, points), (data.maps[mid]['constant'], at)
    assert all(on_warp for _, _, on_warp in dropped), sorted(dropped)
