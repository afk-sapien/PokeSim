"""Directed navigation with observed actions, static geometry, and temporary obstacles."""
from collections import deque
from copy import deepcopy
from dataclasses import replace
from itertools import count
import os

from pokecore.gen1 import H_JOY_HELD, JOY_BITS, sprite_tile

from ..ground_items import ground_item
from ..mapfacts.gen1 import SHUT, SWAPS
from ..mapfacts.gen1_hand import HAND
from ..planning.conditions import AnyOf, Badge, Event, Item
from ..runtime.policy import Hold
from ..strategy_data import DATA, EVENTS, ITEMS, MAPS, WORLD, event_set
from . import gates

DIRS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
# The facing byte (W_FACING) the player has after a step in each direction.
FACING = {"down": 0, "up": 4, "left": 8, "right": 12}
PAIR_COLLISIONS = {(ts, a, b) for ts, a, b in DATA["collision_pairs"]}
WATER_TILESETS = {"OVERWORLD", "PLATEAU", "FOREST", "CAVERN", "SHIP_PORT"}
WATER_TILES = (0x14, 0x32, 0x48)
# The frames of a Bicycle press and its gap, the shortest step pressed. A step the game took shows by then.
RIDING_PRESS = 12
OPTIONAL_LIFTS = {MAPS[row.map] for row in HAND if row.kind == 'lift'}
# Where a warp square whose own tile is not an arrival tile warps only while the player faces a carpet tile,
# at the end of a step with the direction still held or on a press into the carpet (pokered
# home/overworld.asm, ExtraWarpCheck and CheckWarpsNoCollision). Copied from
# data/tilesets/warp_tile_ids.asm and warp_carpet_tile_ids.asm.
FRONT_WARP_TILESETS = {"OVERWORLD", "SHIP", "SHIP_PORT", "PLATEAU"}
FRONT_WARP_MAPS = {MAPS[name] for name in ('ROCKET_HIDEOUT_B1F', 'ROCKET_HIDEOUT_B2F', 'ROCKET_HIDEOUT_B4F',
                                           'ROCK_TUNNEL_1F')}
ARRIVAL_WARP_TILES = {
    "OVERWORLD": {0x1B, 0x58}, "REDS_HOUSE_1": {0x1A, 0x1C}, "REDS_HOUSE_2": {0x1A, 0x1C}, "MART": {0x5E},
    "POKECENTER": {0x5E}, "FOREST": {0x3A, 0x5A, 0x5C}, "DOJO": {0x4A}, "GYM": {0x4A}, "HOUSE": {0x32, 0x54, 0x5C},
    "FOREST_GATE": {0x1A, 0x1C, 0x3B}, "MUSEUM": {0x1A, 0x1C, 0x3B}, "GATE": {0x1A, 0x1C, 0x3B}, "UNDERGROUND": {0x13},
    "SHIP": {0x1E, 0x37, 0x39, 0x4A}, "CEMETERY": {0x13, 0x1B}, "INTERIOR": {0x04, 0x15, 0x55},
    "CAVERN": {0x18, 0x1A, 0x22}, "LOBBY": {0x1A, 0x1C, 0x38}, "MANSION": {0x1A, 0x1C, 0x53}, "LAB": {0x34},
    "FACILITY": {0x13, 0x1B, 0x20, 0x43, 0x58}, "PLATEAU": {0x1B, 0x3B}}
WARP_CARPETS = {"down": {0x01, 0x04, 0x12, 0x17, 0x18, 0x33, 0x3D}, "up": {0x01, 0x5C},
                "left": {0x1A, 0x4B}, "right": {0x0F, 0x4E}}
# The S.S. Anne bow faces one tile instead, and its 3F checks only for the map edge.
BOW_CARPET = {0x15}


def _falls(mansion):
    """{square: landing square} of the falls in the Mansion, or of the falls outside it."""
    return {(MAPS[row.map], x, y): (MAPS[row.to[0]], *row.to[1:]) for row in HAND
            if row.effect == 'fall' and row.map.startswith('POKEMON_MANSION_') == mansion for x, y in row.tiles}


# The Mansion planner routes through the Mansion falls with the switch. Every other fall is a forced move.
FORCED = {(m, x, y): (m, tx, ty) for m, w in WORLD.items() for x, y, tx, ty in w.get("forced_moves", [])}
FORCED.update(_falls(False))
MANSION_FALLS = _falls(True)
LEDGES = {(dr, a, b) for dr, a, b in DATA["ledges"]}
SEAFOAM_HOLES = {(MAPS[row.map], x, y) for row in HAND if row.kind == 'hole' and row.effect == 'avoid'
                 for x, y in row.tiles}
# (flags, squares): routes keep off the squares until every flag is set.
CURRENTS = tuple((row.until, {(MAPS[row.map], x, y) for x, y in row.tiles}) for row in HAND if row.kind == 'current')


def _hideout_door():
    """The flag that opens the Rocket Hideout B1F door and the walk squares of its block, top left first."""
    name, bx, by, flag, _, _ = next(row for row in SWAPS if row[0] == 'ROCKET_HIDEOUT_B1F')
    return flag, tuple((MAPS[name], bx * 2 + dx, by * 2 + dy) for dy in range(2) for dx in range(2))


HIDEOUT_DOOR_FLAG, HIDEOUT_DOOR = _hideout_door()
# (flag, square, tile) for each square whose script draws another tile than its map file until the flag is set:
# a door the file draws open and the script shuts, or Lance's hallway, which the file draws shut and the script opens.
SHUT_TILES = tuple((flag, (MAPS[name], x, y), tile) for name, x, y, flag, tile in SHUT if MAPS.get(name) in WORLD)


def shut_tiles(event_flags):
    """The tiles the map scripts draw over the map files while their flags are unset."""
    return {square: tile for flag, square, tile in SHUT_TILES if not event_set(event_flags, flag)}

# Stands for the bit the Saffron guards set once they have had a drink, read from the snapshot.
SAFFRON_OPEN = 'saffron_open'


class StoryWorld:
    """What a gate condition asks of a Red, Blue or Yellow snapshot."""

    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.items = {item for item, qty in snapshot.items if qty}

    def has_item(self, item):
        return ITEMS[item] in self.items

    def has_badge(self, badge):
        return bool(self.snapshot.badges & badge)

    def event(self, flag):
        if flag == SAFFRON_OPEN:
            return bool(self.snapshot.saffron_open)
        return event_set(self.snapshot.event_flags, flag)

    def reachable(self, place):
        return True


CYCLING_HILL = MAPS['ROUTE_17']
CYCLING_ROAD = (MAPS['ROUTE_16'], CYCLING_HILL)
# The game keeps the player on the Bicycle beside all the water of these maps and refuses Surf there.
NO_SURF = (*CYCLING_ROAD, MAPS['ROUTE_18'])


def _guard_gates():
    """(condition, tiles) for each guard or door that turns the player back until its condition holds."""
    found = [(Item('BICYCLE'), frozenset((MAPS[name], x, y) for x, y in coords)) for name, coords in gates.CYCLING_ROAD]
    drink = AnyOf((Event(SAFFRON_OPEN),) + tuple(Item(name) for name in gates.DRINKS))
    found += [(drink, frozenset((MAPS[name], x, y) for x, y in coords)) for name, coords in gates.SAFFRON_GATES]
    route_23 = WORLD.get(MAPS['ROUTE_23'])
    if route_23:
        # The Earth Badge guard checks only the tiles west of the Victory Road exit.
        found += [(Badge(badge), frozenset((MAPS['ROUTE_23'], x, row) for x in range(
            route_23['width'] if last is None else last + 1))) for row, badge, last in gates.ROUTE_23_GUARDS]
    for m, world in WORLD.items():
        for x, y, flag in world.get("locked_doors", []):
            found.append((AnyOf((Item('CARD_KEY'), Event(flag))),
                          frozenset((m, x + dx, y + dy) for dx in range(2) for dy in range(2))))
    return tuple(found)


GUARD_GATES = _guard_gates()

# The map file draws the Cinnabar Gym doors open and the game closes each one on entry until its flag
# is set. A closed horizontal door walls its top row and a vertical door its right column.
CINNABAR_GYM_DOORS = tuple((Event(f'EVENT_CINNABAR_GYM_GATE{n}_UNLOCKED'), door)
                           for n, door in enumerate(gates.CINNABAR_GYM_DOORS, 1))
CLOSED_GATE_TILES = {False: (((0, 0), 24), ((1, 0), 24)), True: (((1, 0), 36), ((1, 1), 36))}


# The door of the S.S. Anne's dock, which a guard shuts once the ship has left.
DOCK_DOOR = {(MAPS['VERMILION_CITY'], 18, 31), (MAPS['VERMILION_CITY'], 19, 31)}
# The frames a way stays shut after two presses in a row led back, a game hour.
SHUT = 216000


def shut_doors(event_flags):
    """The doors the map draws open and the story shuts. The Rocket Hideout's opens once the Rocket behind it is
    beaten, so the elevator is reached through the B2F spin maze."""
    hideout = () if event_set(event_flags, HIDEOUT_DOOR_FLAG) else HIDEOUT_DOOR
    return {*hideout, *(DOCK_DOOR if event_set(event_flags, 'EVENT_SS_ANNE_LEFT') else ())}


def carried(source, target):
    """Whether a script moved the player farther over the map than one press can."""
    return target[0] == source[0] and abs(target[1] - source[1]) + abs(target[2] - source[2]) > 2


def pushed_back(source, direction, target):
    """Whether a press led back or aside on its own map. A guard does that, and so does a press while the game still
    walks the player over a ledge or out of a door. Slopes and spin tiles do it by the map."""
    m, dx, dy = source[0], *DIRS[direction]
    return (target[0] == m and (target[1] - source[1]) * dx + (target[2] - source[2]) * dy <= 0
            and m not in CYCLING_ROAD and not WORLD.get(m, {}).get('forced_moves'))


def cut_tree(tileset, tile):
    return (tileset == "OVERWORLD" and tile == 0x3D) or (tileset == "GYM" and tile == 0x50)


_STAMPS = count(1)


class _Directions(dict):
    """Observed directions from one square that stamp their map on every edit."""
    __slots__ = ('_owner', '_map')

    def __init__(self, owner, m, values=()):
        super().__init__(values)
        self._owner, self._map = owner, m

    def _touch(self):
        self._owner._touch(self._map)

    def __setitem__(self, key, value):
        # An unchanged edge gets no new stamp, which leaves searches valid.
        if key in self and self[key] == value:
            return
        super().__setitem__(key, value)
        self._touch()

    def __delitem__(self, key):
        super().__delitem__(key)
        self._touch()

    def pop(self, *args):
        self._touch()
        return super().pop(*args)

    def popitem(self):
        self._touch()
        return super().popitem()

    def clear(self):
        super().clear()
        self._touch()

    def update(self, *args, **kwargs):
        super().update(*args, **kwargs)
        self._touch()

    def setdefault(self, key, default=None):
        if key not in self:
            self._touch()
        return super().setdefault(key, default)

    def __ior__(self, other):
        self.update(other)
        return self

    def __copy__(self):
        return dict(self)

    def __deepcopy__(self, memo):
        return deepcopy(dict(self), memo)

    def __reduce__(self):
        return dict, (dict(self),)


class EdgeMap(dict):
    """Observed edges by square with a stamp per map that changes on every edit, so a search need not reread
    every edge."""

    def __init__(self, values=()):
        super().__init__()
        self.version = 0
        self.map_versions = {}
        for key, directions in dict(values).items():
            self[key] = directions

    def _touch(self, m):
        self.version = self.map_versions[m] = next(_STAMPS)

    def __setitem__(self, key, value):
        super().__setitem__(key, _Directions(self, key[0], value))
        self._touch(key[0])

    def __delitem__(self, key):
        super().__delitem__(key)
        self._touch(key[0])

    def pop(self, key, *default):
        if key in self:
            self._touch(key[0])
        return super().pop(key, *default)

    def popitem(self):
        key, value = super().popitem()
        self._touch(key[0])
        return key, value

    def clear(self):
        maps = {key[0] for key in self}
        super().clear()
        for m in maps:
            self._touch(m)

    def update(self, *args, **kwargs):
        for key, value in dict(*args, **kwargs).items():
            self[key] = value

    def setdefault(self, key, default=None):
        if key not in self:
            self[key] = {} if default is None else default
        return self[key]

    def __ior__(self, other):
        self.update(other)
        return self

    def __copy__(self):
        return EdgeMap(self)

    def __deepcopy__(self, memo):
        return EdgeMap({key: deepcopy(dict(value), memo) for key, value in self.items()})

    def __reduce__(self):
        return EdgeMap, ({key: dict(value) for key, value in self.items()},)


# The packaged world tables are never edited, so a search signs them once by identity.
# Substituted tables, as tests use, are still compared by content on every search.
_PACKAGED_WORLD = WORLD


class Navigator:
    def __init__(self):
        self.visits = {}
        self.edges = {}
        # The edges last listed for a save: (EdgeMap, its version then, the list).
        self._edge_cells = None, None, None
        self.blocked = {}
        self.failures = {}
        self.attempt = None
        # Whether the game read the attempt's press all the time it was held.
        self.heard = True
        self.last_pos = None
        self.path = deque()
        self.target = None
        self.use_world = True
        self.cleared_objects = set()
        self.tile_overrides = {}
        self.can_surf = False
        self.can_cut = False
        self.story_blocks = set()
        self.closed_passages = set()
        self.live_map = None
        self.live_positions = []
        self._world_indices = {}
        self._graph_signature = None
        self._story_squares = None
        self._map_signatures = {}
        # The map the player was on when the maps were last compared.
        self._live_seen = None
        self._edges_seen = None
        # Counts changes to the searched graph, so a failed search is not repeated on the same one.
        self._graph_generation = 0
        # The last failed search and the places it answers for.
        self._failed_route = None, ()
        self._neighbor_cache = {}
        self._compiled_graph = None
        self._open_navigation = None
        # The last question still_reaches searched for and its answer.
        self._reach_asked = None
        self._reach_answer = False
        self._story_key = None
        self._story_result = None
        self._cache_story = os.environ.get('POKESIM_EXPERIMENT_STORY_CACHE', '1') != '0'

    @property
    def edges(self):
        return self._edges

    @edges.setter
    def edges(self, value):
        self._edges = value if isinstance(value, EdgeMap) else EdgeMap(value)

    def update_live(self, snapshot, memory):
        self.live_map = snapshot.map
        self.live_positions = [sprite_tile(memory, i + 1)
                               for i in range(min(15, len(WORLD.get(snapshot.map, {}).get("objects", []))))]

    def update_story(self, snapshot, *, allow_remote_puzzles=True):
        # World tables are immutable for the lifetime of a navigator.
        key = (snapshot.map, snapshot.badges, snapshot.saffron_open, tuple(snapshot.items),
               tuple(tuple(mon.moves) for mon in snapshot.party), snapshot.event_flags if isinstance(snapshot.event_flags, bytes) else tuple(snapshot.event_flags),
               bytes(snapshot.hidden_objects), allow_remote_puzzles)
        if self._cache_story and key == self._story_key:
            tiles, closed, blocks, cleared, surf, cut = self._story_result
            # Fresh copies, because travel and puzzle policies can change them.
            self.tile_overrides = dict(tiles)
            self.closed_passages = set(closed)
            self.story_blocks = set(blocks)
            self.can_surf, self.can_cut = surf, cut
            if self.cleared_objects != cleared:
                self.cleared_objects = set(cleared)
                self.path.clear()
            return
        self._rebuild_story(snapshot, allow_remote_puzzles=allow_remote_puzzles)
        self._story_key = key
        self._story_result = (tuple(self.tile_overrides.items()), frozenset(self.closed_passages),
                              frozenset(self.story_blocks), frozenset(self.cleared_objects),
                              self.can_surf, self.can_cut)

    def _rebuild_story(self, snapshot, *, allow_remote_puzzles=True):
        can_strength = any(70 in p.moves for p in snapshot.party)
        # The Elite Four exits the map files draw open stay shut until the room's trainer is beaten, and Lance's
        # hallway, drawn shut, stays open until the door shuts behind the player.
        self.tile_overrides = shut_tiles(snapshot.event_flags)
        self.tile_overrides.update(((m, x, y), tile) for m, w in WORLD.items() for flag, x, y, tile in w.get("opened_tiles", [])
                                   if event_set(snapshot.event_flags, flag)
                                   or (allow_remote_puzzles and m != snapshot.map and can_strength))
        world = StoryWorld(snapshot)
        gym = MAPS.get('CINNABAR_GYM')
        if gym in WORLD:
            for door, (bx, by, vertical) in CINNABAR_GYM_DOORS:
                if not door.holds(world):
                    self.tile_overrides.update(((gym, bx * 2 + dx, by * 2 + dy), tile)
                                               for (dx, dy), tile in CLOSED_GATE_TILES[vertical])
        # Puzzle switches reset on reentry. Old successful steps cannot reopen a gate.
        self.closed_passages = {(m, x, y) for m, w in WORLD.items()
                                for _, x, y, _ in w.get("opened_tiles", [])
                                if self.active_tile(w, x, y) not in w["passable"]}
        self.can_surf = bool(snapshot.badges & 16 and any(57 in p.moves for p in snapshot.party))
        self.can_cut = bool(snapshot.badges & 2 and any(15 in p.moves for p in snapshot.party))
        # Routine routes use ladders to avoid scripted falls and downstream currents.
        self.story_blocks = SEAFOAM_HOLES | shut_doors(snapshot.event_flags)
        for flags, squares in CURRENTS:
            if not all(event_set(snapshot.event_flags, flag) for flag in flags):
                self.story_blocks.update(squares)
        for condition, tiles in GUARD_GATES:
            if not condition.holds(world):
                self.story_blocks.update(tiles)
        cleared = set()
        for index, (m, obj_id) in enumerate(DATA["toggle_objects"]):
            if m not in WORLD or obj_id >= len(WORLD[m]["objects"]):
                continue
            if index // 8 < len(snapshot.hidden_objects) and snapshot.hidden_objects[index // 8] & (1 << (index % 8)):
                obj = WORLD[m]["objects"][obj_id]
                cleared.add((m, obj[0], obj[1]))
        checks = (
            ("EVENT_GOT_DOME_FOSSIL", "MT_MOON_B2F", ("SUPER_NERD", "FOSSIL")),
            ("EVENT_GOT_HELIX_FOSSIL", "MT_MOON_B2F", ("SUPER_NERD", "FOSSIL")),
            ("EVENT_BEAT_ROUTE12_SNORLAX", "ROUTE_12", ("SNORLAX",)),
            ("EVENT_BEAT_ROUTE16_SNORLAX", "ROUTE_16", ("SNORLAX",)),
            ("EVENT_BEAT_CERULEAN_ROCKET_THIEF", "CERULEAN_CITY", ("ROCKET",)),
            ("EVENT_BEAT_ROCKET_HIDEOUT_GIOVANNI", "ROCKET_HIDEOUT_B4F", ("GIOVANNI",)),
            ("EVENT_BEAT_SILPH_CO_GIOVANNI", "SAFFRON_CITY", ("ROCKET",)),
        )
        for event, name, fragments in checks:
            if event_set(snapshot.event_flags, event):
                m = MAPS[name]
                cleared.update((m, o[0], o[1]) for o in WORLD[m]["objects"]
                               if any(fragment in o[4] for fragment in fragments))
        if cleared != self.cleared_objects:
            self.cleared_objects = cleared
            self.path.clear()

    def observe(self, pos, frame, walking=False, interrupted=False):
        if pos != self.last_pos:
            if self.attempt and self.attempt[0] == self.last_pos and pos[0] != self.last_pos[0]:
                # The game can walk the player off a warp's landing tile before the next sample, so the tile
                # the step aimed at counts as visited too.
                aimed = dict(self.neighbors(self.last_pos, frame)).get(self.attempt[1])
                if aimed is not None and aimed[0] == pos[0] and aimed != pos:
                    self.visits[aimed] = self.visits.get(aimed, 0) + 1
            self.visits[pos] = self.visits.get(pos, 0) + 1
            self.last_pos = pos
        if not self.attempt or walking:
            return
        source, direction, started = self.attempt
        if interrupted:
            # A trainer can stop the player right after the step. One tile the way it was pressed still shows
            # that the step is open. A script or a warp moves the player another way.
            dx, dy = DIRS[direction]
            if pos == (source[0], source[1] + dx, source[2] + dy):
                self.blocked.pop((source, direction), None)
                self.failures.pop((source, direction), None)
            self.attempt = None
            return
        if pos != source:
            if self.use_world:
                world = WORLD.get(pos[0])
                if world and not (0 <= pos[1] < world["width"] and 0 <= pos[2] < world["height"]):
                    return
            self.attempt = None
            if (carried(source, pos) or not self.connected_maps(source[0], pos[0])
                    or self.late_door(source, direction, pos)):
                return
            if pushed_back(source, direction, pos):
                self._missed((source, direction), frame, SHUT)
                return
            # Only record the observed direction. Ledges and warps are not reversible by assumption.
            self.edges.setdefault(source, {})[direction] = pos
            self.blocked.pop((source, direction), None)
            self.failures.pop((source, direction), None)
        elif frame - started >= RIDING_PRESS:
            if self.heard:
                self._missed((source, direction), frame)
            self.attempt = None

    def _missed(self, step, frame, frames=600):
        self.failures[step] = self.failures.get(step, 0) + 1
        if self.failures[step] >= 2:
            del self.failures[step]
            self.blocked[step] = frame + frames
            self.path.clear()

    def issued(self, pos, direction, frame):
        self.attempt = (pos, direction, frame)
        self.heard = True

    def press(self, pos, direction, frame, memory, hold=8, gap=12):
        """One step ``direction`` from ``pos``, watched while it is held. The game does not read the pad while a
        map's script redraws doors, after a warp or a battle, and a step it never read met no wall."""
        self.issued(pos, direction, frame)

        def watch(_held):
            self.heard = self.heard and bool(memory[H_JOY_HELD] & JOY_BITS[direction])
            return False
        return [Hold(direction, hold, gap, stop=watch)]

    def restore(self):
        self._story_key = None
        self.attempt = None
        self.last_pos = None
        self.path.clear()
        self.blocked.clear()
        self.failures.clear()

    def state_dict(self):
        # Flat integers, because one small list per tile is about 300,000 lists a save, which grows the
        # worker's memory for good.
        visits = [value for p, n in sorted(self.visits.items()) for value in (*p, n)]
        known, version, edges = self._edge_cells
        if known is not self.edges or version != self.edges.version:
            order = {dr: i for i, dr in enumerate(DIRS)}
            edges = [value for p, directions in sorted(self.edges.items())
                     for dr, q in sorted(directions.items()) for value in (*p, order[dr], *q)]
            self._edge_cells = self.edges, self.edges.version, edges
        # New keys, so an older release rolled back to starts a fresh map instead of failing.
        return {"visit_cells": visits, "edge_cells": edges}

    @staticmethod
    def _saved(data):
        """Visits and edges as tuples, from flat integers or the nested lists of older saves."""
        if "visit_cells" not in data and "edge_cells" not in data:
            return (((tuple(p), n) for p, n in data.get("visits", [])),
                    ((p, dr, q) for p, dr, q in data.get("edges", [])))
        visits, edges, names = data.get("visit_cells", []), data.get("edge_cells", []), tuple(DIRS)
        return ((tuple(visits[i:i + 3]), visits[i + 3]) for i in range(0, len(visits), 4)), \
            ((edges[i:i + 3], names[edges[i + 3]], edges[i + 4:i + 7]) for i in range(0, len(edges), 7))

    def load_state_dict(self, data):
        visits, edges = self._saved(data)
        self.visits = dict(visits)
        self.edges = {}
        for p, dr, q in edges:
            if WORLD.get(p[0], {}).get("forced_moves"):
                continue
            if not self.connected_maps(p[0], q[0]) or pushed_back(p, dr, q) or self.late_door(tuple(p), dr, q):
                continue
            self.edges.setdefault(tuple(p), {})[dr] = tuple(q)
        self.restore()

    def connected_maps(self, source, target):
        """Exclude distant scripted moves from the learned walking graph."""
        if not self.use_world or source == target or source not in WORLD or target not in WORLD:
            return True
        world = WORLD[source]
        if any(destination == target for _, destination, _ in world['connections']):
            return True
        if any(destination and destination[0] == target
               for destination in (self._warp(source, warp) for warp in world['warps'])):
            return True
        return any(pos[0] == source and destination[0] == target
                   for transitions in (FORCED, MANSION_FALLS)
                   for pos, destination in transitions.items())

    def open_route(self, snapshot, targets):
        """Find a route that needs no additional puzzle switches on any floor."""
        navigation = self._opened(snapshot)
        direction = navigation.route((snapshot.map, snapshot.x, snapshot.y), targets, snapshot.frame)
        if direction is not None:
            self.path = deque(navigation.path)
            self.target = navigation.target
        return direction

    def open_target(self, snapshot, targets):
        """The nearest of ``targets`` a walk reaches past the boulder gates the run can open, or None. Leaves
        this navigator's own path as it is.

        With Strength a gate counts as open once the walk reaches its switch. Each Victory Road puzzle is
        solved from the south, so from the Plateau no switch is in reach."""
        pos = (snapshot.map, snapshot.x, snapshot.y)
        if pos in targets:
            return pos
        strength = any(70 in mon.moves for mon in snapshot.party)
        while True:
            navigation = self._opened(snapshot)
            navigation.route(pos, targets, snapshot.frame)
            if navigation.path:
                return navigation.path[-1][2]
            nearest = navigation.distance_lookup(pos, snapshot.frame)
            reached = [flag for name, flag, x, y in gates.BOULDER_SWITCHES
                       if strength and not event_set(snapshot.event_flags, flag)
                       and nearest(((MAPS[name], x, y),)) is not None]
            if not reached:
                return None
            flags = bytearray(snapshot.event_flags)
            for flag in reached:
                flags[EVENTS[flag] // 8] |= 1 << (EVENTS[flag] % 8)
            snapshot = replace(snapshot, event_flags=bytes(flags))

    def still_reaches(self, snapshot, target):
        """Whether the gates open now lead to ``target``, or only timed blocks close the way for a moment.
        Leaves this navigator's own path as it is."""
        pos = (snapshot.map, snapshot.x, snapshot.y)
        step = next((step for step in self.path if step[0] == pos), None)
        if pos == target or (step and self.path[-1][2] == target
                             and (step[1], step[2]) in self.neighbors(pos, snapshot.frame)):
            return True
        navigation = self._opened(snapshot)

        def asked():
            # Brings the generation up to date with the gates, blocks and people at this frame.
            navigation._search_neighbors(snapshot.frame)
            return navigation._graph_generation, pos, target
        if self._reach_asked != asked():
            self._reach_answer = (navigation.route(pos, (target,), snapshot.frame) is not None
                                  or navigation.opens_at(pos, (target,), snapshot.frame) is not None)
            self._reach_asked = asked()
        return self._reach_answer

    def _opened(self, snapshot):
        """The navigator that counts no puzzle switch beyond those set, on this one's graph."""
        if self._open_navigation is None:
            self._open_navigation = Navigator()
        navigation = self._open_navigation
        previous_gates = navigation.closed_passages
        navigation.update_story(snapshot, allow_remote_puzzles=False)
        if (navigation.closed_passages != previous_gates
                or navigation.live_map != self.live_map
                or navigation.live_positions != self.live_positions):
            navigation.path.clear()
        navigation.use_world = self.use_world
        navigation.live_map = self.live_map
        navigation.live_positions = self.live_positions
        navigation.edges = self.edges
        navigation.blocked = self.blocked
        return navigation

    @staticmethod
    def _tile(world, x, y):
        if 0 <= y < world["height"] and 0 <= x < world["width"]:
            return world["tiles"][y][x]
        return None

    @staticmethod
    def _warp(source, warp):
        x, y, destination, index = warp
        if [x, y] in WORLD.get(source, {}).get("inactive_warps", []):
            return None
        if destination == -1 and source == MAPS['ROUTE_22_GATE']:
            # The cartridge selects the last map from the exit's side of the gate.
            destination = MAPS['ROUTE_23'] if y < 4 else MAPS['ROUTE_22']
        if destination == -1:
            parents = [m for m, w in WORLD.items() if index < len(w["warps"])
                       and w["warps"][index][2] == source]
            exterior = [m for m in parents if m < 37]
            parents = exterior or parents
            if len(parents) != 1:
                return None
            destination = parents[0]
        world = WORLD.get(destination)
        if world and 0 <= index < len(world["warps"]):
            wx, wy = world["warps"][index][:2]
            return destination, wx, wy
        return None

    def active_tile(self, world, x, y):
        return self.tile_overrides.get((MAPS[world["symbol"]], x, y), self._tile(world, x, y))

    def late_door(self, source, direction, target):
        """Whether the door ``source`` stands on led to another map before the press ``direction`` counted, which
        leads through neither that door nor one in front."""
        m, x, y = source
        if target[0] == m or m not in WORLD:
            return False
        dx, dy = DIRS[direction]
        warps = {tuple(warp[:2]): warp for warp in WORLD[m]['warps']}
        here, front = warps.get((x, y)), warps.get((x + dx, y + dy))
        return bool(here and not self._directed_warp(m, here, direction, pressed=True)
                    and not (front and self._directed_warp(m, front, direction)))

    def _directed_warp(self, source, warp, direction, pressed=False):
        """Where a step ``direction`` onto the square of ``warp`` leads, or with ``pressed`` a press into the wall
        beside that square, or None. A step onto a door or stairs always warps. Anything else warps only while the
        player faces off the map, or in FRONT_WARP maps a carpet."""
        world = WORLD[source]
        x, y = warp[:2]
        if pressed or self.active_tile(world, x, y) not in ARRIVAL_WARP_TILES.get(world["tileset"], ()):
            dx, dy = DIRS[direction]
            front = self.active_tile(world, x + dx, y + dy)
            carpets = ()
            if (world["tileset"] in FRONT_WARP_TILESETS or source in FRONT_WARP_MAPS) and source != MAPS['SS_ANNE_3F']:
                carpets = BOW_CARPET if source == MAPS['SS_ANNE_BOW'] else WARP_CARPETS[direction]
            if front is not None and front not in carpets:
                return None
        target = self._warp(source, warp)
        if target and source == MAPS['ROCKET_HIDEOUT_ELEVATOR'] and self.hideout_lift_floor() == 'B2F':
            # The lift stops at the same tiles on B1F and B2F, and the B1F stop is shut in until the door opens.
            return (MAPS['ROCKET_HIDEOUT_B2F'],) + target[1:]
        return target

    def hideout_lift_floor(self):
        """The floor the Rocket Hideout lift leaves for on the way out, B1F once its door is open."""
        return 'B2F' if HIDEOUT_DOOR[0] in self.story_blocks else 'B1F'

    @staticmethod
    def _world_signature(world):
        return (world['symbol'], world['width'], world['height'], world['tileset'],
                tuple(tuple(row) for row in world['tiles']), tuple(world['passable']),
                tuple(tuple(row) for row in world['objects']), tuple(tuple(row) for row in world['warps']),
                tuple(tuple(row) for row in world['connections']),
                tuple(tuple(row) for row in world.get('inactive_warps', [])))

    def _index_world(self, m, world):
        warps = {}
        for warp in world['warps']:
            warps.setdefault(tuple(warp[:2]), warp)
        return warps, self._standing(m, world), frozenset(world['passable'])

    def _standing(self, m, world):
        """The squares of map ``m`` that an object stands on. People who walk about are no wall."""
        positions = self.live_positions if self.live_map == m else []
        # Every shown object is a wall, item balls too, unless its own place is a door, as the S.S. Anne
        # rival's is, who walks down by script. A boulder pushed onto a ladder is a wall.
        stood = [((o[0], o[1]), positions[i] if i < len(positions) else (o[0], o[1]))
                 for i, o in enumerate(world['objects'])
                 if o[3] == 'STAY' and (m, o[0], o[1]) not in self.cleared_objects]
        doors = {tuple(warp[:2]) for warp in world['warps']}
        return frozenset(here for home, here in stood if here != home or home not in doors)

    def _search_neighbors(self, frame):
        # A subclass or test may replace the graph.
        if getattr(self.neighbors, '__func__', None) is not Navigator.neighbors:
            return lambda pos: self.neighbors(pos, frame)
        if WORLD is _PACKAGED_WORLD:
            worlds = id(WORLD)
        else:
            worlds = tuple((m, self._world_signature(w)) for m, w in WORLD.items())
        signature = (worlds, self.use_world, self.can_surf, self.can_cut,
                     frozenset(FORCED.items()), frozenset(OPTIONAL_LIFTS), frozenset(SEAFOAM_HOLES),
                     frozenset(PAIR_COLLISIONS), frozenset(LEDGES), frozenset(MAPS.items()),
                     frozenset(WATER_TILESETS), tuple(DIRS.items()))
        # What the story changes, square by square, so only maps that can step into a changed one are dropped.
        story = frozenset((*((s, 'cleared') for s in self.cleared_objects), *self.tile_overrides.items(),
                           *((s, 'block') for s in self.story_blocks), *((s, 'closed') for s in self.closed_passages)))
        touched = set()
        if signature != self._graph_signature:
            self._graph_generation += 1
            self._graph_signature = signature
            self._map_signatures.clear()
            self._neighbor_cache.clear()
            self._world_indices.clear()
            self._edges_seen = None
        elif story != self._story_squares:
            touched = {square[0] for square, _ in story ^ self._story_squares}
            self._graph_generation += 1
            for m in self._neighbor_cache.keys() | self._world_indices.keys():
                if any(self.connected_maps(m, t) for t in touched):
                    self._neighbor_cache.pop(m, None)
                    self._world_indices.pop(m, None)
        self._story_squares = story
        edges = self._edges
        seen = self._edges_seen
        if seen is None or seen[0] is not edges:
            changed = set(WORLD) | set(edges.map_versions) | set(self._map_signatures)
        elif seen[1] != edges.version:
            changed = {m for m, stamp in edges.map_versions.items() if seen[2].get(m) != stamp}
        else:
            changed = set()
        self._edges_seen = (edges, edges.version, dict(edges.map_versions))
        blocked = {}
        for (pos, dr), until in self.blocked.items():
            if until > frame:
                blocked.setdefault(pos[0], []).append((pos, dr))
        # Blocks expire with the frame and live objects move, so their maps are always compared. So are the map
        # the player left, where the objects count as back in place, and those with a cleared object.
        changed.update(blocked, touched)
        changed.update(m for m, key in self._map_signatures.items() if key[1])
        changed.update({self.live_map, self._live_seen} - {None})
        self._live_seen = self.live_map
        for m in changed:
            key = (edges.map_versions.get(m), tuple(blocked.get(m, ())),
                   self._standing(m, WORLD[m]) if m in WORLD else frozenset())
            if key != self._map_signatures.get(m):
                self._graph_generation += 1
                self._map_signatures[m] = key
                self._neighbor_cache.pop(m, None)
                self._world_indices.pop(m, None)
        # Each search owns its view even if another distance lookup is created later.
        caches = self._neighbor_cache.copy()
        indices = self._world_indices
        def neighbors(pos):
            m = pos[0]
            if m not in caches:
                caches[m] = self._neighbor_cache.setdefault(m, {})
            cache = caches[m]
            if pos not in cache:
                cache[pos] = tuple(self._neighbors(pos, frame, indices))
            return cache[pos]
        return neighbors

    def neighbors(self, pos, frame):
        return self._neighbors(pos, frame, {})

    def _neighbors(self, pos, frame, indices):
        ways = self._ways(pos, frame, indices)
        if pos[0] not in CYCLING_ROAD:
            return ways
        # Route 17 pushes a player who presses nothing down the hill. That undoes each short northbound press
        # and adds a tile or two to each step across, so those come first, best on the flat road above it. Up is
        # only for a dead end, where a held press climbs out.
        ways = sorted(ways, key=lambda way: way[0] == 'down')
        return iter([way for way in ways if way[0] != 'up' or pos[0] != CYCLING_HILL] or ways)

    def _walked(self, pos):
        """The steps seen from ``pos``. The guard of the Safari Zone walks the player in, out and back, so a step
        seen at its gate shows no way."""
        return self.edges.get(pos, {}) if pos[0] != MAPS['SAFARI_ZONE_GATE'] else {}

    def _surfs(self, m):
        return self.can_surf and m not in NO_SURF

    def _ways(self, pos, frame, indices):
        m, x, y = pos
        surf = self._surfs(m)
        observed = self._walked(pos)
        for dr, q in sorted(observed.items()):
            dx, dy = DIRS[dr]
            current_world = WORLD.get(m) if self.use_world else None
            if current_world:
                if m not in indices:
                    indices[m] = self._index_world(m, current_world)
                objects = indices[m][1]
                if (x + dx, y + dy) in objects or q[0] == m and q[1:] in objects:
                    continue
                here = self.active_tile(current_world, x, y)
                front = self.active_tile(current_world, x + dx, y + dy)
                ts = current_world["tileset"]
                if (ts, here, front) in PAIR_COLLISIONS or (ts, front, here) in PAIR_COLLISIONS:
                    continue
                # A step seen through a tree after Cut grows back with the map, so it needs Cut again.
                if not self.can_cut and cut_tree(ts, front):
                    continue
                # A step seen onto water needs Surf again. Vermilion Dock walks on a tile Surf also reads as
                # water, so a tile the land passes needs no Surf.
                landing = WORLD.get(q[0])
                tile = self.active_tile(landing, q[1], q[2]) if landing else None
                if (not surf and landing and landing["tileset"] in WATER_TILESETS
                        and tile in WATER_TILES and tile not in landing["passable"]):
                    continue
            if (m, x + dx, y + dy) in self.closed_passages or q in self.closed_passages:
                continue
            if (m, x + dx, y + dy) in SEAFOAM_HOLES:
                continue
            q = FORCED.get((m, x + dx, y + dy), q)
            if q[0] != m and current_world:
                # Older samples can pair the new map with the indoor coordinates.
                for warp in current_world.get("warps", []):
                    if warp[:2] in ([x, y], [x + dx, y + dy]):
                        destination = self._directed_warp(m, warp, dr)
                        if destination and destination[0] == q[0]:
                            q = destination
                            break
            # A step can be sampled on a doorway before its map transition finishes.
            if q[0] == m and q != pos:
                target_world = WORLD.get(m, {})
                warp = next((w for w in target_world.get("warps", []) if w[:2] == list(q[1:])), None)
                if warp:
                    q = self._directed_warp(m, warp, dr) or q
            if self.blocked.get((pos, dr), 0) <= frame and q not in self.story_blocks and q[0] not in OPTIONAL_LIFTS:
                yield dr, q
        world = WORLD.get(m) if self.use_world else None
        if not world:
            return
        here = self.active_tile(world, x, y)
        if m not in indices:
            indices[m] = self._index_world(m, world)
        warps, static_objects, passable = indices[m]
        for dr, (dx, dy) in DIRS.items():
            if dr in observed or self.blocked.get((pos, dr), 0) > frame:
                continue
            nx, ny = x + dx, y + dy
            if (m, nx, ny) in self.story_blocks:
                continue
            tile = self.active_tile(world, nx, ny)
            if tile is None:
                # Exit mats at an indoor map edge activate when walking outward.
                warp = warps.get((x, y))
                if warp:
                    target = self._directed_warp(m, warp, dr)
                    if target:
                        yield dr, target
                direction = {"up": "north", "down": "south", "left": "west", "right": "east"}[dr]
                for conn, dest, offset in world["connections"]:
                    if conn != direction or dest not in WORLD:
                        continue
                    other = WORLD[dest]
                    tx = x - offset * 2 if dx == 0 else other["width"] - 1 if dx < 0 else 0
                    ty = y - offset * 2 if dy == 0 else other["height"] - 1 if dy < 0 else 0
                    water = surf and other["tileset"] in WATER_TILESETS and self.active_tile(other, tx, ty) in WATER_TILES
                    if self.active_tile(other, tx, ty) in other["passable"] or water:
                        yield dr, (dest, tx, ty)
                continue
            if world["tileset"] == "OVERWORLD" and (dr, here, tile) in LEDGES:
                lx, ly = nx + dx, ny + dy
                if self.active_tile(world, lx, ly) in passable:
                    yield dr, (m, lx, ly)
                continue
            cuttable = self.can_cut and cut_tree(world["tileset"], tile)
            water = surf and world["tileset"] in WATER_TILESETS and tile in WATER_TILES
            if (tile not in passable and not cuttable and not water) or (nx, ny) in static_objects:
                # Some exits activate by pressing into the boundary from the warp square.
                warp = warps.get((x, y))
                target = self._directed_warp(m, warp, dr, pressed=True) if warp else None
                if target:
                    yield dr, target
                continue
            ts = world["tileset"]
            if (ts, here, tile) in PAIR_COLLISIONS or (ts, tile, here) in PAIR_COLLISIONS:
                continue
            warp = warps.get((nx, ny))
            target = self._directed_warp(m, warp, dr) if warp else None
            if target and target[0] in OPTIONAL_LIFTS:
                continue
            yield dr, target or FORCED.get((m, nx, ny), (m, nx, ny))

    def distance_lookup(self, pos, frame, limit=60000):
        """Share one bounded search across goals while navigation state stays unchanged."""
        neighbors = self._search_neighbors(frame)
        distances = {pos: 0}
        queue = deque([pos])
        expanded = 0

        def nearest(goals):
            nonlocal expanded
            goals = frozenset(goals)
            known = [distances[goal] for goal in goals if goal in distances]
            if known:
                return min(known)
            if not goals:
                return None
            while queue and expanded < limit:
                source = queue.popleft()
                depth = distances[source] + 1
                found = False
                for _, target in neighbors(source):
                    if target not in distances:
                        distances[target] = depth
                        queue.append(target)
                        found |= target in goals
                expanded += 1
                if found:
                    return depth
            return None

        return nearest

    def nearest_start(self, starts, goals, frame, limit=60000):
        """(steps, start) for the start nearest ``goals``, the first on a tie, or None."""
        goals = frozenset(goals)
        neighbors = self._search_neighbors(frame)
        origin = {}
        queue = deque()
        for start in starts:
            if start not in origin:
                origin[start] = (0, start)
                queue.append(start)
        while queue and len(origin) < limit:
            source = queue.popleft()
            if source in goals:
                return origin[source]
            depth, start = origin[source]
            for _, target in neighbors(source):
                if target not in origin:
                    origin[target] = (depth + 1, start)
                    queue.append(target)
        return None

    def opens_at(self, pos, goals, frame):
        """The frame a route from ``pos`` to ``goals`` exists again when only timed blocks close the way,
        or None when it stays closed once they all ran out."""
        ends = sorted({until for until in self.blocked.values() if until > frame})
        if not ends or self.nearest_start((pos,), goals, ends[-1]) is None:
            return None
        return next((end for end in ends[:-1] if self.nearest_start((pos,), goals, end) is not None), ends[-1])

    def route(self, pos, goals, frame, limit=60000):
        goals = frozenset(goals)
        if pos in goals:
            self.path.clear()
            return None
        if self.target == goals and self.path:
            while self.path and self.path[0][0] != pos:
                self.path.popleft()
            if self.path:
                source, dr, target = self.path[0]
                if (dr, target) in self.neighbors(pos, frame):
                    return dr
        self.target = goals
        self.path.clear()
        neighbors = self._search_neighbors(frame)
        failure = None
        if getattr(self.neighbors, '__func__', None) is Navigator.neighbors:
            # An unreachable goal would otherwise search the whole graph again on every step. No place the search
            # reached can reach the goal either.
            failure = (self._graph_generation, goals, limit)
            if failure == self._failed_route[0] and pos in self._failed_route[1]:
                return None
            from .navigation_numba import SearchGraph, disable, kernel
            run = kernel()
            if run is not None:
                try:
                    if self._compiled_graph is None or self._compiled_graph.signature is not self._graph_signature:
                        self._compiled_graph = SearchGraph(run, self._graph_signature, DIRS)
                    self.path.extend(self._compiled_graph.route(pos, goals, limit, neighbors, self._neighbor_cache))
                    if not self.path:
                        self._failed_route = failure, (pos,)
                    return self.path[0][1] if self.path else None
                except Exception as error:
                    disable(error)
                    self._compiled_graph = None
                    self.path.clear()
        reached = self._search(pos, goals, limit, neighbors)
        if not self.path and failure is not None:
            # A search cut off at the limit answers only for its start.
            self._failed_route = failure, reached if len(reached) < limit else (pos,)
        return self.path[0][1] if self.path else None

    def _search(self, pos, goals, limit, neighbors):
        """Put the shortest way from ``pos`` to one of ``goals`` in the path. Returns the places it reached."""
        prev = {pos: None}
        queue = deque([pos])
        found = None
        while queue and len(prev) < limit:
            p = queue.popleft()
            if p in goals:
                found = p
                break
            for dr, q in neighbors(p):
                if q not in prev:
                    prev[q] = (p, dr)
                    queue.append(q)
        while found is not None and prev[found] is not None:
            p, dr = prev[found]
            self.path.appendleft((p, dr, found))
            found = p
        return prev

    def ball_route(self, pos, goals, frame, opens, limit=60000):
        """(direction, ball) for a walk that reaches ``goals`` only once it picks up a shown item ball, or None.

        Each ball that ``opens(tile, obj)`` allows counts as a step. The route has the fewest balls, then the
        fewest steps, and one with no ball gives None. ``ball`` is the first ball on the route."""
        if not self.use_world:
            return None
        balls = {(m, o[0], o[1]) for m, world in WORLD.items() for o in world['objects']
                 if o[3] == 'STAY' and (m, o[0], o[1]) not in self.cleared_objects and ground_item(o)
                 and opens((m, o[0], o[1]), o)}
        if not balls:
            return None
        goals = frozenset(goals)
        neighbors = self._search_neighbors(frame)
        prev = {pos: None}
        # Every tile one more ball away waits in ``later`` until the nearer ones run out.
        queue, later = deque([pos]), deque()
        found = None
        while (queue or later) and len(prev) < limit:
            if not queue:
                queue, later = later, queue
            p = queue.popleft()
            if p in goals:
                found = p
                break
            for dr, q in neighbors(p):
                if q not in prev:
                    prev[q] = (p, dr)
                    queue.append(q)
            m, x, y = p
            world = WORLD.get(m)
            for dr, (dx, dy) in DIRS.items():
                ball = (m, x + dx, y + dy)
                if (ball in balls and ball not in prev and ball not in self.story_blocks
                        and self.blocked.get((p, dr), 0) <= frame
                        and self.active_tile(world, x + dx, y + dy) in world['passable']):
                    prev[ball] = (p, dr)
                    later.append(ball)
        route = []
        while found is not None and prev[found] is not None:
            p, dr = prev[found]
            route.append((dr, found))
            found = p
        route.reverse()
        ball = next((q for _, q in route if q in balls), None)
        return (route[0][0], ball) if ball else None

    def explore(self, pos, frame, rng, targets=()):
        """The direction of the least visited free neighbor, else an unblocked one. While a target is on this
        map, a step to another map is not a free step."""
        options = list(self.neighbors(pos, frame))
        leaving = set()
        if any(target[0] == pos[0] for target in targets):
            leaving = {dr for dr, q in options if q[0] != pos[0]}
            options = [(dr, q) for dr, q in options if dr not in leaving]
        if options:
            least = min(self.visits.get(q, 0) for _, q in options)
            return rng.choice([dr for dr, q in options if self.visits.get(q, 0) == least])
        free = [dr for dr in DIRS if dr not in leaving]
        return rng.choice([dr for dr in free if self.blocked.get((pos, dr), 0) <= frame] or free or list(DIRS))

    def guided(self, pos, goals, frame, rng, curiosity=0.12):
        """Follow the objective with occasional short, novelty-weighted detours."""
        behind = next((p for p, _, q in self.path if q == pos), None)
        forward = self.route(pos, goals, frame)
        if forward is None or curiosity <= 0 or rng.random() >= curiosity:
            return forward
        # A detour is one plain step on this map. A ledge jump lands two tiles away and cannot be walked back,
        # and steps back and forth read as a movement cycle, which blocks the way on for 1,800 frames.
        options = [(dr, q) for dr, q in self.neighbors(pos, frame)
                   if q[0] == pos[0] and dr != forward and q != behind and abs(q[1] - pos[1]) + abs(q[2] - pos[2]) == 1]
        if not options:
            return forward
        ahead = next((q for _, _, q in list(self.path)[6:12] if q[0] == pos[0]), None)
        if ahead is None:
            return forward
        distance = lambda q: abs(q[1] - ahead[1]) + abs(q[2] - ahead[2])
        weights = [(3 if distance(q) < distance(pos) else 1) / (1 + self.visits.get(q, 0))
                   for _, q in options]
        direction = rng.choices([dr for dr, _ in options], weights=weights, k=1)[0]
        self.path.clear()
        return direction
