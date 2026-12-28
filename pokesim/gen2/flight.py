"""Use visited Fly destinations when they shorten the walking route, or when no walking route exists.

Fly only works outside, on town and route maps. Costs are region hops on the walking route.
"""
from collections import deque
from dataclasses import replace

from pokecore.gen2.maps import OUTSIDE, flyer

from ..policies.flight import pick
from .menus import Fly

MINIMUM_HOPS = 6
FLIGHT_HOPS = 4


def shortcut(policy, snapshot, mem, destination):
    data, nav = policy.data, policy.nav
    current = data.maps[snapshot.map]
    slot = flyer(snapshot)
    if current['environment'] not in OUTSIDE or slot is None:
        return None
    visited = int.from_bytes(mem.read('wVisitedSpawns', 4), 'little')
    targets = [(policy.goal.x, policy.goal.y)]
    cut = bool(snapshot.badges & 2) and any(15 in mon.moves for mon in snapshot.party)
    surf = bool(snapshot.badges & 8) and any(57 in mon.moves for mon in snapshot.party)
    nav.regions.observe(snapshot.map, nav.collision(snapshot, mem.memory))
    region = tuple(sorted(nav.regions.memberships(snapshot.map, (snapshot.x, snapshot.y), cut, surf)))
    if not region:
        # Halfway over a ledge the player is reported on the blocked tile it hops across, which no region holds.
        return None
    token = (snapshot.map, region, destination, tuple(targets), visited, hash(snapshot.event_flags), cut, surf)
    cache = getattr(nav, 'flight_cache', None)
    if cache and cache[0] == token:
        selected = cache[1]
    else:
        route = nav.regions.route(snapshot, destination, targets, cut=cut, surf=surf)

        def rests():
            for index, point in destinations(data, snapshot.map, visited):
                mid = point['map']
                if mid == snapshot.map:
                    continue
                landing = replace(snapshot, map=mid, x=point['x'], y=point['y'])
                remainder = nav.regions.route(landing, destination, targets, cut=cut, surf=surf)
                yield None if remainder is None else len(remainder), (index, mid)
        selected = pick(None if route is None else len(route), rests(), MINIMUM_HOPS, FLIGHT_HOPS)
        nav.flight_cache = token, selected
    return Fly(slot, selected[0], snapshot.map, selected[1]) if selected else None


def destinations(data, mid, visited):
    """The visited Fly points the cartridge's Fly map lists on map ``mid``, as (index, point) in data order.

    It lists only one region's points, so no flight crosses from Kanto to Johto or back.
    """
    region = shown(data, mid, visited)
    return [(index, point) for index, point in enumerate(data.fly_points)
            if data.maps[point['map']]['region'] == region and visited & 1 << point['spawn']]


def shown(data, mid, visited):
    """The region whose Fly map the cartridge shows on map ``mid``.

    The cartridge shows Johto's map in Kanto too until the last Fly point, Indigo Plateau, is visited.
    Route 26 and 27 are Kanto's on the town map.
    """
    region = data.maps[mid]['region']
    if not data.fly_points:
        return region
    first, last = data.fly_points[0], data.fly_points[-1]
    if not visited & 1 << last['spawn']:
        return data.maps[first['map']]['region']
    return region


def landings(policy, destination, targets, mid, visited, cut, surf, snapshot):
    """Whether some visited Fly point listed on map ``mid`` has a walking route to the destination."""
    data, nav = policy.data, policy.nav
    for _, point in destinations(data, mid, visited):
        landing = replace(snapshot, map=point['map'], x=point['x'], y=point['y'])
        if nav.regions.route(landing, destination, targets, cut=cut, surf=surf) is not None:
            return True
    return False


def outside(policy, snapshot, mem, destination):
    """(map, point) of the nearest reachable outside region from which Fly leads to the destination.

    None when walking works, Fly cannot be used or does not help. The place can lie in the other region.
    """
    data, nav = policy.data, policy.nav
    if flyer(snapshot) is None:
        return None
    visited = int.from_bytes(mem.read('wVisitedSpawns', 4), 'little')
    targets = [(policy.goal.x, policy.goal.y)]
    cut = bool(snapshot.badges & 2) and any(15 in mon.moves for mon in snapshot.party)
    surf = bool(snapshot.badges & 8) and any(57 in mon.moves for mon in snapshot.party)
    nav.regions.observe(snapshot.map, nav.collision(snapshot, mem.memory))
    starts = tuple((snapshot.map, region) for region in
                   sorted(nav.regions.memberships(snapshot.map, (snapshot.x, snapshot.y), cut, surf, arrive=True)))
    token = (starts, destination, tuple(targets), visited, hash(snapshot.event_flags), cut, surf)
    cache = getattr(nav, 'outside_cache', None)
    if cache and cache[0] == token:
        return cache[1]
    exit_point = None
    if nav.regions.route(snapshot, destination, targets, cut=cut, surf=surf) is None:
        helps = {}
        seen = set(starts)
        queue = deque(starts)
        while queue and exit_point is None:
            for node, _, _ in nav.regions.edges(queue.popleft(), cut, surf):
                if node in seen:
                    continue
                seen.add(node)
                entry = data.maps[node[0]]
                if entry['environment'] not in OUTSIDE:
                    queue.append(node)
                    continue
                if entry['region'] not in helps:
                    helps[entry['region']] = landings(policy, destination, targets, node[0],
                                                      visited, cut, surf, snapshot)
                if helps[entry['region']]:
                    labels = nav.regions.regions(node[0], cut, surf)
                    exit_point = node[0], min(point for point, label in labels.items() if label == node[1])
                    break
                # Fly does not help from here, but walking on outside might still reach a place it does.
                queue.append(node)
    nav.outside_cache = token, exit_point
    return exit_point
