"""Gold, Silver and Crystal map collision, ice sliding and the map changes event flags make.

Collision grids are one byte per walking tile, row by row, as the consumer's ``data.maps``
entries hold them (``collision``, ``block_collision``, ``width``, ``height``). ``data`` is the
consumer's game tables, as for :func:`pokecore.gen2.read_snapshot`. Route planning stays
with the consumer: these helpers only say what the game itself would let the player do.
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

# Maps whose collision travel_collision changes, whether or not they are loaded.
TRAVEL_MAPS = ('ROUTE_16_GATE', 'ROUTE_17_ROUTE_18_GATE', 'VERMILION_CITY', 'ROUTE_19', 'ROUTE_36',
               'VICTORY_ROAD_GATE')


def has_ice(grid):
    return not ICE.isdisjoint(grid)


def side_blocked(tile, direction):
    """Whether a one-sided wall on ``tile`` stops movement in ``direction``."""
    return tile & 0xF0 in (0xB0, 0xC0) and direction in WALLS[tile & 7]


blocked_side = side_blocked


def slide(grid, width, height, point, button, enter, solid=frozenset(), stop=frozenset()):
    """Where a player who just stepped onto ``point`` while moving ``button`` comes to rest.

    Stepping onto an ice tile commits the player to that direction until the next tile is
    blocked or is not ice. ``enter`` says whether a tile can be walked on. ``solid`` holds tiles
    occupied by objects. A tile in ``stop`` ends the slide as soon as it is entered, as warps do.
    """
    dx, dy = DIRS[button]
    x, y = point
    while grid[y * width + x] in ICE and (x, y) not in stop:
        nx, ny = x + dx, y + dy
        if (not 0 <= nx < width or not 0 <= ny < height or (nx, ny) in solid
                or side_blocked(grid[y * width + x], button)
                or side_blocked(grid[ny * width + nx], OPPOSITE[button])
                or not enter(grid[ny * width + nx])):
            break
        x, y = nx, ny
    return x, y


def move(grid, width, height, point, button, enter, solid=frozenset(), stop=frozenset()):
    """Where one step from ``point`` ends, or None when the first tile cannot be entered."""
    dx, dy = DIRS[button]
    x, y = point
    nx, ny = x + dx, y + dy
    if (not 0 <= nx < width or not 0 <= ny < height or (nx, ny) in solid
            or side_blocked(grid[y * width + x], button)
            or side_blocked(grid[ny * width + nx], OPPOSITE[button])
            or not enter(grid[ny * width + nx])):
        return None
    return slide(grid, width, height, (nx, ny), button, enter, solid, stop)


def decode_blocks(blocks, width, height, table):
    """The collision grid of loaded map blocks, which carry a three-block border on every side.

    A block number past ``table`` (the map's ``block_collision``) reads as a wall (7).
    """
    stride = width // 2 + 6
    return [table[block][(y % 2) * 2 + x % 2] if (block := blocks[(y // 2 + 3) * stride + x // 2 + 3]) < len(table)
            else 7 for y in range(height) for x in range(width)]


def collision(memory, data, snapshot):
    """The live collision grid of the loaded map, from ``wOverworldMapBlocks``.

    It follows block swaps the game has made (opened doors, moved boulders) and then applies
    :func:`travel_collision`. Each call decodes again and returns a fresh list.
    """
    entry = data.maps[snapshot.map]
    width, height = entry['width'], entry['height']
    blocks = Memory(memory, data).read('wOverworldMapBlocks', (width // 2 + 6) * (height // 2 + 6))
    grid = decode_blocks(blocks, width, height, entry['block_collision'])
    return list(travel_collision(data, snapshot, snapshot.map, grid))


def passable(data, collision, surf=False):
    """Whether a collision byte can be walked on, or surfed on when ``surf`` is set."""
    permission = data.permissions[collision] & 15
    return permission == 0 or permission == 1 and surf


def travel_collision(data, snapshot, mid, grid):
    """``grid`` with the walls the game raises until story flags or items clear them.

    The Sudowoodo on Route 36, the Snorlax by Vermilion City, the Cinnabar rocks on Route 19,
    the Victory Road gate guards and the Cycling Road gates on Routes 16 and 17. Returns ``grid``
    itself when nothing applies, otherwise a changed copy.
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
    if name in {'ROUTE_16_GATE', 'ROUTE_17_ROUTE_18_GATE'}:
        # Closed with a Bicycle too. Route 17 pulls a player who presses nothing downhill, so a route
        # north up it in short presses was undone between them, and travel has no direction to allow south only.
        grid = list(grid)
        for y in (4, 5):
            grid[y * width + 5] = 7
    if name == 'VERMILION_CITY' and not snapshot.event('EVENT_VERMILION_CITY_SNORLAX'):
        grid = list(grid)
        for y in (8, 9):
            for x in (34, 35):
                grid[y * width + x] = 7
    return grid


def event_changes(data, snapshot, live=None):
    """Collision grids of maps other than the loaded one, as their event flags leave them.

    Returns {map id: grid} for every map in :data:`pokecore.gen2.mapfacts.SWAPS` and
    :data:`TRAVEL_MAPS`. ``live`` maps a map id to the last grid seen there, used as the base for
    flag edits. Each swapped block is drawn as its map callback draws it for the flag, or from the
    map file where the callback draws nothing. The loaded map is skipped by flag edits, since its
    live grid from :func:`collision` already shows them. Events missing from ``data.events`` are skipped.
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
    """Tiles of map ``mid`` held by objects the game is currently showing.

    Objects an event flag has hidden are skipped. Boulders use the position the game reports
    while their map is loaded, since the player can push them. Everything else stays where the map puts it.
    """
    live = {index: (x, y) for index, x, y in snapshot.objects} if snapshot.map == mid else {}
    points = set()
    for index, obj in enumerate(data.maps[mid]['objects'], 1):
        if obj['event'] in data.events and snapshot.event(obj['event']):
            continue
        points.add(live.get(index, (obj['x'], obj['y'])) if obj['sprite'] == 'SPRITE_BOULDER' else (obj['x'], obj['y']))
    return points


def flyer(snapshot):
    """The party slot that can use Fly, or None without the Storm Badge or a Pokémon that knows it."""
    if not snapshot.badges & 32:
        return None
    return next((i for i, mon in enumerate(snapshot.party) if not mon.egg and 19 in mon.moves), None)
