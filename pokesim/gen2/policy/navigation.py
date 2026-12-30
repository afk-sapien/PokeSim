"""Walk the Generation II policy toward its goal and handle missing routes."""
from __future__ import annotations

from dataclasses import replace

from pokecore.gen2.maps import HILL, ICE
from pokecore.gen2.state import sliding

from ...runtime.policy import Action, Hold
from ..menus import Register, registered
from ..navigation import DIRS, HeldWalk, can_cut, can_surf
from .reads import Reads
from .state import STUCK_WAITS, Goal


class NavigationPart:
    STRANDED_LIMIT = 60
    WATER = (0x21, 0x29)

    def unloaded(self, snapshot):
        """Whether the cartridge is at its main menu. The menu reads the save's party and place, so the run looks
        started, but no map is loaded until Continue and every loaded map has a width."""
        return snapshot.started and not snapshot.in_battle and snapshot.map_width == 0

    def battle_starting(self, snapshot):
        """Whether the wild battle script has begun while the battle itself has not. The transition draws over the
        map blocks the plan reads, so a plan made then sees no encounter tiles."""
        return bool(snapshot.script_running and snapshot.wild_pending)

    # Goals that wait on purpose for game time to pass.
    WAIT_GOALS = frozenset(('collection_idle', 'collection_phone_wait'))

    def idle(self, snapshot):
        """Whether the run stands on its wait tile. The emulator must not reload such a wait, since a reload
        rewinds the phone's call timer. A text open there is no wait, and one that never closes is a stall."""
        goal = self.goal
        return (self.waiting(snapshot) and not snapshot.in_battle and not getattr(snapshot, 'script_running', False)
                and (goal.x, goal.y) == (snapshot.x, snapshot.y))

    def waiting(self, snapshot):
        """Whether the run waits on its goal's map on purpose. The emulator does not reload it for lack of
        progress, but the stuck and frozen screen checks still apply away from the wait tile."""
        goal = self.goal
        return (goal is not None and goal.key in self.WAIT_GOALS and self.menu is None
                and self.data.map_ids.get(goal.map_name) == snapshot.map)

    def _sides(self, entry, grid, x, y, surf=False):
        """(x, y, facing) of each tile someone at (x, y) can be talked to from, over a counter too."""
        for face, (dx, dy) in DIRS.items():
            for distance in (1, 2):
                px, py = x - dx * distance, y - dy * distance
                if not (0 <= px < entry['width'] and 0 <= py < entry['height']):
                    continue
                if distance == 2 and grid[(y - dy) * entry['width'] + x - dx] not in (0x90, 0x98):
                    continue
                if self.nav.passable(grid[py * entry['width'] + px], surf=surf):
                    yield px, py, face

    def _approaches(self, entry, grid, x, y):
        """The sides of someone at (x, y) to talk from. A swimmer has only water around."""
        sides = list(self._sides(entry, grid, x, y)) or list(self._sides(entry, grid, x, y, surf=True))
        if entry.get('constant') == HILL:
            # A rider rolls on from beside a trainer. From above their body stops the Bicycle, and the one with water
            # above looks down and sees who passes.
            sides = [side for side in sides if side[2] == 'down'] or [side for side in sides if side[2] == 'up']
        return sides

    def person(self, snapshot, key, label, map_name, script):
        mid = self.data.map_ids[map_name]
        entry = self.data.maps[mid]
        matches = [(i, obj) for i, obj in enumerate(entry['objects'], 1) if obj['script'] == script]
        seen = {i: (x, y) for i, x, y in snapshot.objects} if snapshot.map == mid else {}
        # Mom has a place for each time of day, and only the one on screen tells which is in use.
        index, obj = next(((i, obj) for i, obj in matches if i in seen), None) or next(
            ((i, obj) for i, obj in matches
             if obj['event'] not in self.data.events or not snapshot.event(obj['event'])), matches[0])
        x, y = seen.get(index, (obj['x'], obj['y']))
        grid = self.nav.collision(replace(snapshot, map=mid), self.memory if snapshot.map == mid else None)
        # People out of view keep their tiles, or the side chosen flips each time one comes into view.
        taken = {spot for i, spot in self.nav.objects.get(mid, {}).items() if i != index}
        approaches = self._approaches(entry, grid, x, y)
        choices = [(len(path), px, py, face) for px, py, face in approaches if (px, py) not in taken
                   and (path := self.reachable_path(snapshot, mid, (px, py))) is not None]
        if not choices:
            # Every approach is blocked for now. One the map regions join only waits on the people in the way.
            cut, surf = bool(snapshot.badges & 2), bool(snapshot.badges & 8)
            x, y, face = next(((px, py, face) for px, py, face in approaches
                               if self.nav.regions.route(snapshot, mid, [(px, py)], cut=cut, surf=surf) is not None),
                              (x, y + 1, 'up'))
            return Goal(key, label, map_name, x, y, face)
        _, x, y, face = min(choices)
        return Goal(key, label, map_name, x, y, face)

    def reachable_path(self, snapshot, mid, point):
        """Path to a tile, or None when it cannot be reached right now. On the current map regions.route answers []
        for "same region, use local nav", which must not be read as "already there"."""
        same_map = snapshot.map == mid
        surf = can_surf(snapshot)
        path = self.nav.local(snapshot, [point], self.memory, surf=surf) if same_map else None
        if path is not None:
            return path
        route = self.nav.regions.route(snapshot, mid, [point], cut=can_cut(snapshot), surf=surf)
        if same_map and route == []:
            return None
        return route

    def detour(self, snapshot, mem, memory, target, surf):
        """A path for a goal with no walking route, and whether it only leads to a waypoint."""
        from ..flight import outside
        # Fly only works outside and within one region.
        exit_point = outside(self, snapshot, mem, target)
        if exit_point is not None:
            path = self.nav.toward(snapshot, exit_point[0], [exit_point[1]], memory, surf=surf)
            if path is not None:
                return path, True
        if (self.goal.key != 'sudowoodo' and snapshot.event('EVENT_FOUGHT_SUDOWOODO')
                and not snapshot.event('EVENT_ROUTE_36_SUDOWOODO')):
            # A returned Sudowoodo walls off Route 36. With no other way round, battle it even without a ball.
            tree = self.nav.toward(snapshot, self.data.map_ids['ROUTE_36'], [(35, 10)], memory, surf=surf)
            if tree is not None:
                goal = Goal('sudowoodo', 'Clear the moving tree off Route 36', 'ROUTE_36', 35, 10, 'up')
                ballot = getattr(self, 'ballot', None)
                self.goal = goal if ballot is None else ballot.errand(goal, 'sudowoodo')
                return tree, False
        if snapshot.map == self.data.map_ids.get('SLOWPOKE_WELL_B1F'):
            # The Slowpoke Well boulder can shut the player in on the ladder side.
            from ..quests import well_boulder
            walk = self.nav.walk(snapshot, target)
            push = well_boulder(self, snapshot, Goal, walk[0][2][0]) if walk else None
            stand = None if push is None else self.nav.toward(snapshot, snapshot.map, [(push.x, push.y)], memory, surf=surf)
            if stand is not None:
                ballot = getattr(self, 'ballot', None)
                self.goal = push if ballot is None else ballot.errand(push, 'well_boulder')
                return stand, False
        return None, False

    def follow(self, snapshot, memory, path, waypoint, surf):
        """Walk the path, or handle having none. None once the goal itself is reached."""
        if path is not None:
            self.unreachable_waits = 0
        if path:
            # A walk to a waypoint must not restart the count, or a stranded walk is never reported.
            if not waypoint:
                self.stranded = 0
            return self.walk(snapshot, memory, path)
        if path is None or waypoint:
            # Standing on a waypoint Fly did not leave from is no better than having no route.
            return self.stranded_action(snapshot, memory, surf)
        return None

    def stranded_action(self, snapshot, memory, surf):
        """Record that no route to the goal exists. When the map's regions still join it, only a person or a
        screen is in the way, so the walk looks around for a while first."""
        self.stranded += 1
        if self.stranded >= self.STRANDED_LIMIT or not self.joined(snapshot, surf):
            self.stranded = 0
            return self.no_route(snapshot)
        path = self.nav.explore(snapshot, memory, surf=surf)
        if path:
            self.mode = 'finding another approach'
            return self.walk(snapshot, memory, path)
        self.unreachable_waits += 1
        if self.unreachable_waits >= STUCK_WAITS:
            self.mode = f'Stuck: cannot reach {self.goal.label}'
        return Action(None, 0, 24)

    def joined(self, snapshot, surf):
        """Whether the map regions join the player to the goal's tile, people and screens aside.

        A player in no region counts as joined. In a ledge jump the coordinates read the wall tile jumped
        over until the player lands.
        """
        cut = can_cut(snapshot)
        regions = self.nav.regions
        if not regions.memberships(snapshot.map, (snapshot.x, snapshot.y), cut, surf, arrive=True):
            return True
        return regions.route(snapshot, self.data.map_ids[self.goal.map_name], [(self.goal.x, self.goal.y)],
                             cut=cut, surf=surf) is not None

    def unreachable(self):
        from ...planning.unreachable import FRAMES, NoRoute
        return NoRoute(self.monitor_tables, FRAMES)

    def no_route_waiting(self, goal):
        """Whether ``goal`` found no route lately and waits before it is walked again."""
        return goal is not None and self.unreachable().waiting(goal.key, goal.map_name, [(goal.x, goal.y)], self.clock)

    def no_route(self, snapshot):
        goal = self.goal
        self.unreachable().record(goal.key, goal.map_name, [(goal.x, goal.y)], self.clock, snapshot.map_name,
                                  len(self.completed))
        self.unreachable_waits = 0
        self.mode = f'No route to {goal.label}'
        return Action(None, 0, 24)

    def step_off(self, snapshot, memory, surf):
        """Step off the tile the player stands on, or None when every side is blocked."""
        # Standing on stairs does not take them. A cancelled trade can leave the player on the Pokémon Center 2F stairs.
        step = next((direction for direction, (dx, dy) in DIRS.items()
                     if self.nav.local(snapshot, [(snapshot.x + dx, snapshot.y + dy)], memory, surf=surf) == [direction]),
                    None)
        return self.walk(snapshot, memory, [step]) if step else None

    def walk(self, snapshot, memory, path):
        entry = self.data.maps[snapshot.map]
        grid = self.nav.collision(snapshot, memory)
        # The game holds the d-pad to a slide's direction until the player stops (CheckStandingOnIce), so a
        # press mid-slide would only outlast the stop and walk on from there.
        if grid[snapshot.y * entry['width'] + snapshot.x] in ICE and sliding(memory, self.data.game):
            return Action(None, 0, 8)
        # A Tower preparation walks outside a decision, with memory of its own.
        reads = getattr(self, 'reads', None)
        if reads is None or reads.memory is not memory:
            reads = Reads(memory, self.data.game)
        surf = can_surf(snapshot)
        dx, dy = DIRS[path[0]]
        nx, ny = snapshot.x + dx, snapshot.y + dy
        cut_tree = (0 <= nx < entry['width'] and 0 <= ny < entry['height']
                    and grid[ny * entry['width'] + nx] in (0x12, 0x1A))
        # The screen state is a costly read, so it comes last.
        water = (surf and 0 <= nx < entry['width'] and 0 <= ny < entry['height']
                 and grid[ny * entry['width'] + nx] in self.WATER
                 and reads.ui.movement_state not in (4, 8))
        obstacle = (surf and 0 <= nx < entry['width'] and 0 <= ny < entry['height']
                    and grid[ny * entry['width'] + nx] in ((0x24, 0x2C, 0x33) if path[0] == 'up' else (0x24, 0x2C)))
        if cut_tree or water or obstacle or (nx, ny) in {(x, y) for _, x, y in snapshot.objects}:
            key = (snapshot.map, snapshot.x + dx, snapshot.y + dy)
            if self.interaction == key and reads.ui.facing == path[0]:
                return Action('a', 8, 36)
            self.interaction = key
            return Action(path[0], 8, 16)
        self.interaction = None
        owned = self.data.items.get('BICYCLE') in dict(snapshot.items)
        state = reads.ui.movement_state if owned else 0
        ride = self.mount(snapshot, memory, path) if owned and state == 0 else None
        if ride:
            return ride
        self.nav.issued(snapshot, path[0])
        return self._press(snapshot, memory, path, reads, state)

    def _press(self, snapshot, memory, path, reads, state):
        """The press that walks or rides the first tiles of ``path``. ``state`` is 1 on the Bicycle."""
        # On the hill a rider rolls back between two presses, so one follows the other at once.
        hill = self.data.maps[snapshot.map].get('constant') == HILL
        gap = 0 if hill else 16
        tiles = self.held_tiles(snapshot, memory, path, reads)
        if tiles:
            stop = HeldWalk(self.nav, memory, self.data.game, snapshot.frame, path[0], tiles)
            return Hold(path[0], 16 * tiles + 32, gap, stop=stop)
        # The Bicycle covers a tile in 8 frames, so a 16-frame press would start a second step. A press in a
        # new direction turns the rider first, and an 8-frame press ends in that turn. A climb is as slow as a walk.
        if state == 1 and (path[0] != 'up' if hill else reads.ui.facing == path[0]):
            return Action(path[0], 8, min(gap, 8))
        return Action(path[0], 16, gap)

    # The map environments the game lets the Bicycle out in (BikeFunction).
    BIKE_ENVIRONMENTS = frozenset(('ROUTE', 'TOWN', 'CAVE', 'GATE'))
    # Getting on costs about what the Bicycle saves over this many steps, so a shorter walk goes on foot.
    MOUNT_STEPS = 20

    def mount(self, snapshot, memory, path):
        """The press that gets on an owned Bicycle, or None to walk.

        The game refuses the Bicycle on grass. Puzzle maps are planned one walking step at a time. Registered
        to SELECT, each later mount is one press. A press that fails is not repeated on the same tile.
        """
        from ..errands import puzzle_maps
        bike = self.data.items.get('BICYCLE')
        entry = self.data.maps[snapshot.map]
        if (len(path) < self.MOUNT_STEPS or bike not in dict(snapshot.items)
                or entry.get('environment') not in self.BIKE_ENVIRONMENTS or snapshot.map in puzzle_maps(self.data)):
            return None
        grid = self.nav.collision(snapshot, memory)
        width, height = entry['width'], entry['height']
        x, y = snapshot.x, snapshot.y
        if grid[y * width + x] & 0x0F:
            return None
        for button in path[:self.MOUNT_STEPS]:
            dx, dy = DIRS[button]
            x, y = x + dx, y + dy
            if not (0 <= x < width and 0 <= y < height) or grid[y * width + x] in self.WATER:
                return None
        if registered(memory, self.data) == bike:
            spot = (snapshot.map, snapshot.x, snapshot.y)
            if getattr(self, 'select_spot', None) == spot:
                return None
            self.select_spot = spot
            return Action('select', 8, 24)
        task = Register(bike)
        if not self.allowed(task, snapshot):
            return None
        self.menu = task
        return Action(None, 0, 24)

    # The shortest and longest straight run, in tiles, walked with one held press.
    HELD_MIN, HELD_TILES = 3, 8
    # Floor and both grasses.
    PLAIN = frozenset((0x00, 0x14, 0x18))

    def held_tiles(self, snapshot, memory, path, reads):
        """How many of the path's first tiles one held press walks, or 0 where each tile is its own press.

        A press can come up a tile late, so the tile past each one must be free of warps, people and ledges too.
        """
        from ..errands import puzzle_maps
        entry = self.data.maps[snapshot.map]
        run = 0
        while run < min(len(path), self.HELD_TILES) and path[run] == path[0]:
            run += 1
        if (run < self.HELD_MIN or entry.get('environment') in ('INDOOR', 'GATE')
                or snapshot.map in puzzle_maps(self.data) or reads.ui.movement_state not in (0, 1)):
            return 0
        dx, dy = DIRS[path[0]]
        width, height = entry['width'], entry['height']
        grid = self.nav.collision(snapshot, memory)
        warps = {(warp['x'], warp['y']) for warp in entry['warps']}
        people = {(x, y) for _, x, y in snapshot.objects}
        tiles = 0
        for k in range(1, run + 1):
            x, y = snapshot.x + dx * k, snapshot.y + dy * k
            past = (x + dx, y + dy)
            if (not (0 <= x < width and 0 <= y < height and 0 <= past[0] < width and 0 <= past[1] < height)
                    or grid[y * width + x] not in self.PLAIN or (x, y) in warps or (x, y) in people
                    or (snapshot.map, x, y) in self.nav.blocked or past in warps or past in people
                    or 0xA0 <= grid[past[1] * width + past[0]] <= 0xAF):
                break
            tiles = k
        return tiles if tiles >= self.HELD_MIN else 0
