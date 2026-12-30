"""Gold, Silver and Crystal map collision, ice sliding and the map changes event flags make.

Collision grids are one byte per walking tile, row by row. ``data.maps`` entries hold
``collision``, ``block_collision``, ``width`` and ``height``.
"""
from __future__ import annotations

from .mapfacts import SWAPS
from .ram import Memory

ICE = frozenset((0x23, 0x2B))
WALLS = ({'right'}, {'left'}, {'up'}, {'down'}, {'down', 'right'}, {'down', 'left'},
         {'up', 'right'}, {'up', 'left'})
DIRS = {'up': (0, -1), 'down': (0, 1), 'left': (-1, 0), 'right': (1, 0)}
OPPOSITE = {'up': 'down', 'down': 'up', 'left': 'right', 'right': 'left'}

# The map environments Fly can be used from.
OUTSIDE = frozenset({'TOWN', 'ROUTE'})

# On this part of Cycling Road a rider who holds no direction rolls down.
HILL = 'ROUTE_17'
CYCLING_ROAD = ('ROUTE_16_GATE', HILL, 'ROUTE_17_ROUTE_18_GATE')
TRAVEL_MAPS = (*CYCLING_ROAD, 'VERMILION_CITY', 'ROUTE_19', 'ROUTE_36', 'VICTORY_ROAD_GATE')


def has_ice(grid):
    return not ICE.isdisjoint(grid)


def side_blocked(tile, direction):
    return tile & 0xF0 in (0xB0, 0xC0) and direction in WALLS[tile & 7]


blocked_side = side_blocked


def slide(grid, width, height, point, button, enter, solid=frozenset(), stop=frozenset()):
    """Where a player who just stepped onto ``point`` while moving ``button`` comes to rest.

    A slide goes on until the next tile is blocked or is not ice. ``enter`` says whether a tile
    can be walked on. ``solid`` holds tiles occupied by objects. A tile in ``stop`` ends the
    slide when entered, as warps do.
    """
    x, y = point
    while grid[y * width + x] in ICE and (x, y) not in stop:
        ahead = _next_tile(grid, width, height, (x, y), button, enter, solid)
        if ahead is None:
            break
        x, y = ahead
    return x, y


def move(grid, width, height, point, button, enter, solid=frozenset(), stop=frozenset()):
    """Where one step from ``point`` ends, or None when the first tile cannot be entered."""
    ahead = _next_tile(grid, width, height, point, button, enter, solid)
    return None if ahead is None else slide(grid, width, height, ahead, button, enter, solid, stop)


def _next_tile(grid, width, height, point, button, enter, solid):
    """The tile next to ``point`` in the direction of ``button``, or None when it cannot be entered."""
    dx, dy = DIRS[button]
    x, y = point
    nx, ny = x + dx, y + dy
    if (not 0 <= nx < width or not 0 <= ny < height or (nx, ny) in solid
            or side_blocked(grid[y * width + x], button)
            or side_blocked(grid[ny * width + nx], OPPOSITE[button])
            or not enter(grid[ny * width + nx])):
        return None
    return nx, ny


def decode_blocks(blocks, width, height, table):
    """The collision grid of loaded map blocks, which carry a three-block border on every side.

    A block number past ``table`` (the map's ``block_collision``) reads as a wall (7).
    """
    stride = width // 2 + 6
    return [table[block][(y % 2) * 2 + x % 2] if (block := blocks[(y // 2 + 3) * stride + x // 2 + 3]) < len(table)
            else 7 for y in range(height) for x in range(width)]


def collision(memory, data, snapshot):
    """The live grid of the loaded map, with the game's block swaps and :func:`travel_collision`."""
    entry = data.maps[snapshot.map]
    width, height = entry['width'], entry['height']
    blocks = Memory(memory, data).read('wOverworldMapBlocks', (width // 2 + 6) * (height // 2 + 6))
    grid = decode_blocks(blocks, width, height, entry['block_collision'])
    return list(travel_collision(data, snapshot, snapshot.map, grid))


def passable(data, collision, surf=False):
    permission = data.permissions[collision] & 15
    return permission == 0 or permission == 1 and surf


def _cycling_road(name, width, grid, bicycle):
    """The gates let only a Bicycle pass. The game lets no rider off it on the hill, so nobody surfs there."""
    if name == HILL:
        return [7 if tile == 0x29 else tile for tile in grid]
    closed = () if bicycle else (4 * width + 5, 5 * width + 5)
    return [7 if place in closed else tile for place, tile in enumerate(grid)]


def travel_collision(data, snapshot, mid, grid):
    """``grid`` with the walls the game raises until story flags or items clear them.

    Returns ``grid`` itself when nothing applies, otherwise a changed copy.
    """
    entry = data.maps[mid]
    name, width = entry['constant'], entry['width']
    if name == 'VICTORY_ROAD_GATE':
        grid = list(grid)
        for event, x in [('EVENT_OPENED_MT_SILVER', 7), ('EVENT_FOUGHT_SNORLAX', 12)]:
            if not snapshot.event(event):
                grid[5 * width + x] = 7
    if name == 'ROUTE_36' and not snapshot.event('EVENT_ROUTE_36_SUDOWOODO'):
        grid = list(grid)
        grid[9 * width + 35] = 7
    if name == 'ROUTE_19' and not snapshot.event('EVENT_CINNABAR_ROCKS_CLEARED'):
        grid = list(grid)
        for x, y in ((6, 6), (8, 6), (10, 6), (12, 8), (4, 8), (10, 10)):
            for dy in range(2):
                for dx in range(2):
                    grid[(y + dy) * width + x + dx] = entry['block_collision'][0x7A][dy * 2 + dx]
    if name in CYCLING_ROAD:
        grid = _cycling_road(name, width, grid, data.items.get('BICYCLE') in dict(snapshot.items))
    if name == 'VERMILION_CITY' and not snapshot.event('EVENT_VERMILION_CITY_SNORLAX'):
        grid = list(grid)
        for y in (8, 9):
            for x in (34, 35):
                grid[y * width + x] = 7
    return grid


def event_changes(data, snapshot, live=None):
    """Collision grids of maps other than the loaded one, as their event flags leave them.

    Returns {map id: grid} for every map in :data:`pokecore.gen2.mapfacts.SWAPS` and
    :data:`TRAVEL_MAPS`. ``live`` maps a map id to the last grid seen there, the base for flag
    edits. Events missing from ``data.events`` are skipped.
    """
    live = live or {}
    edits = {}
    for name, x, y, event, once, until in SWAPS:
        if event not in data.events:
            continue
        mid = data.map_ids[name]
        if mid == snapshot.map:
            continue
        entry = data.maps[mid]
        grid = edits.get(mid)
        if grid is None:
            grid = edits[mid] = list(live.get(mid, entry['collision']))
        block = once if snapshot.event(event) else until
        for dy in range(2):
            for dx in range(2):
                offset = (y + dy) * entry['width'] + x + dx
                grid[offset] = (entry['collision'][offset] if block is None
                                else entry['block_collision'][block][dy * 2 + dx])
    for name in TRAVEL_MAPS:
        mid = data.map_ids[name]
        edits[mid] = list(travel_collision(data, snapshot, mid, data.maps[mid]['collision']))
    return edits


def ice_solids(data, snapshot, mid):
    """Tiles of map ``mid`` held by objects no event flag hides. Boulders of the loaded map use live positions."""
    live = {index: (x, y) for index, x, y in snapshot.objects} if snapshot.map == mid else {}
    points = set()
    for index, obj in enumerate(data.maps[mid]['objects'], 1):
        if obj['event'] in data.events and snapshot.event(obj['event']):
            continue
        points.add(live.get(index, (obj['x'], obj['y'])) if obj['sprite'] == 'SPRITE_BOULDER' else (obj['x'], obj['y']))
    return points


def flyer(snapshot):
    """The party slot that can use Fly, which needs the Storm Badge, or None."""
    if not snapshot.badges & 32:
        return None
    return next((i for i, mon in enumerate(snapshot.party) if not mon.egg and 19 in mon.moves), None)
