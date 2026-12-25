"""Route between connected map regions, including revisits through other entrances."""
from collections import deque

from pokecore.gen2 import maps as ice
from pokecore.gen2.mapfacts import CARPETS
from pokecore.gen2.maps import DIRS as DIRECTIONS, OPPOSITE, WALLS, side_blocked as side_wall

# CARPETS holds the warp carpets and the direction that warps from them. The game warps only when the player
# already stands on one and walks that way, so walking onto a carpet or along a row of them is ordinary ground.
EDGE_BUTTONS = {'north': 'up', 'south': 'down', 'west': 'left', 'east': 'right'}


class Search:
    """A breadth-first search that keeps its progress, so later questions from the same start reuse it.

    The policy asks for routes to many destinations from one place on every step. Each answer is the
    one a fresh search would give: the goal discovered first, in the same order, with the same path.
    The owner must drop a search whenever anything its edges depend on changes.
    """
    def __init__(self, starts, expand):
        self.expand = expand
        self.paths = {start: [] for start in starts}
        self.nodes = list(self.paths)
        self.order = {start: index for index, start in enumerate(self.nodes)}
        self.queue = deque(self.nodes)

    def find(self, goals):
        found = [self.order[goal] for goal in goals if goal in self.order]
        while not found and self.queue:
            node = self.queue.popleft()
            for destination, step in self.expand(node):
                if destination in self.paths:
                    continue
                self.paths[destination] = self.paths[node] + [step]
                self.order[destination] = len(self.nodes)
                self.nodes.append(destination)
                self.queue.append(destination)
                if destination in goals:
                    found.append(self.order[destination])
        if not found:
            return None
        # A fresh list per answer, so a caller cannot change what later answers return.
        return list(self.paths[self.nodes[min(found)]])


class Regions:
    def __init__(self, data):
        self.data = data
        self.cache = {}
        self.live = {}
        # How often a grid changed, and what the unloaded maps were last drawn from (world.update).
        self.changes = 0
        self.drawn_from = None
        self.cleared_rocks = {}
        self.solids = {}
        self.slides = {}
        self.searches = {}
        # Edges out of a region, kept per map until that map or a neighbour it leads into changes.
        self.edge_cache = {}
        self._dependents = None
        self.ice_maps = frozenset(mid for mid, entry in data.maps.items() if ice.has_ice(entry['collision']))

    def forget_edges(self, mid):
        """Drop the edges of every map whose warps or connections read the map that changed."""
        if not self.edge_cache:
            return
        if self._dependents is None:
            dependents = {}
            for source, entry in self.data.maps.items():
                for target in [warp['map'] for warp in entry['warps']] + [row['map'] for row in entry['connections']]:
                    dependents.setdefault(target, set()).add(source)
            self._dependents = dependents
        self.edge_cache.pop(mid, None)
        for source in self._dependents.get(mid, ()):
            self.edge_cache.pop(source, None)

    def observe_solids(self, mid, points):
        """Remember which tiles of an ice map hold objects, since those end or block slides."""
        points = frozenset(points)
        if self.solids.get(mid, frozenset()) != points:
            self.cache = {key: value for key, value in self.cache.items() if key[0] != mid}
            self.slides = {key: value for key, value in self.slides.items() if key[0] != mid}
            self.searches = {}
            self.forget_edges(mid)
            self.solids[mid] = points

    def observe_rocks(self, mid, cleared):
        if self.cleared_rocks.get(mid, set()) != cleared:
            self.cache = {key: value for key, value in self.cache.items() if key[0] != mid}
            self.searches = {}
            self.forget_edges(mid)
            self.cleared_rocks[mid] = set(cleared)

    def observe(self, mid, grid):
        previous = self.live.get(mid, self.data.maps[mid]['collision'])
        if previous != grid:
            self.changes += 1
            self.cache = {key: value for key, value in self.cache.items() if key[0] != mid}
            self.searches = {}
            self.forget_edges(mid)
        self.live[mid] = grid

    def walkable(self, tile, cut, surf):
        return (self.data.permissions[tile] & 15) == 0 or cut and tile in (0x12, 0x1A) or surf and (self.data.permissions[tile] & 15) == 1

    def regions(self, mid, cut, surf):
        key = (mid, cut, surf)
        if key in self.cache:
            return self.cache[key]
        entry = self.data.maps[mid]
        grid = list(self.live.get(mid, entry['collision']))
        for index, obj in enumerate(entry['objects'], 1):
            if (obj['sprite'] == 'SPRITE_ROCK' and index not in self.cleared_rocks.get(mid, set())) or (obj['sprite'] == 'SPRITE_BOULDER'
                    and entry.get('constant', '').startswith('MOUNT_MORTAR_')):
                grid[obj['y'] * entry['width'] + obj['x']] = 7
        width, height = entry['width'], entry['height']
        labels = {}
        terminals = {(warp['x'], warp['y']) for warp in entry['warps']
                     if 0x60 <= grid[warp['y'] * width + warp['x']] <= 0x7F}
        if mid in self.ice_maps:
            labels = self.ice_regions(mid, key, grid, entry, terminals, cut, surf)
            self.cache[key] = labels
            return labels
        # A carpet joins the ground on either side of it. In a gate the officer's corner behind the
        # counter opens only onto the carpet row, so leaving it out cut that corner off from the exits.
        terminals = {point for point in terminals if grid[point[1] * width + point[0]] not in CARPETS}
        # A carpet tile with no warp on it, such as Olivine Port's gangway, is plain ground.
        doors = {(warp['x'], warp['y']) for warp in entry['warps']}
        index = 0
        for y in range(height):
            for x in range(width):
                if (x, y) in labels or (x, y) in terminals or not self.walkable(grid[y * width + x], cut, surf):
                    continue
                index += 1
                labels[x, y] = index
                queue = deque([(x, y)])
                while queue:
                    px, py = queue.popleft()
                    for button, (dx, dy) in DIRECTIONS.items():
                        nx, ny = px + dx, py + dy
                        if (nx, ny) in labels or (nx, ny) in terminals or not 0 <= nx < width or not 0 <= ny < height:
                            continue
                        if (side_wall(grid[py * width + px], button)
                                or (px, py) in doors and CARPETS.get(grid[py * width + px]) == button
                                or side_wall(grid[ny * width + nx], OPPOSITE[button])
                                or not self.walkable(grid[ny * width + nx], cut, surf)):
                            continue
                        labels[nx, ny] = index
                        queue.append((nx, ny))
        self.cache[key] = labels
        return labels

    def ice_regions(self, mid, key, grid, entry, terminals, cut, surf):
        """Label the places a player can slide between and return from, as one region each.

        A slide cannot be undone, so two tiles share a region only when each can be reached
        from the other. The one way slides between regions are kept as edges of their own.
        """
        width, height = entry['width'], entry['height']
        enter = lambda tile: self.walkable(tile, cut, surf)
        solid = frozenset(self.solids.get(mid, ()))
        stops = frozenset(terminals)
        nodes = [(x, y) for y in range(height) for x in range(width)
                 if (x, y) not in terminals and (x, y) not in solid and enter(grid[y * width + x])]
        graph = {point: set() for point in nodes}
        doors = {}
        for point in nodes:
            for button in ice.DIRS:
                end = ice.move(grid, width, height, point, button, enter, solid, stops)
                if end is None or end == point:
                    continue
                if end in terminals:
                    doors.setdefault(end, set()).add(point)
                else:
                    graph[point].add(end)
        arrivals = {end for ends in graph.values() for end in ends}
        # Tiles nothing slides onto are only crossed or arrived on. They stay out of the regions.
        members = [point for point in nodes if point in arrivals]
        components = self.components({point: list(graph[point]) for point in members})
        labels = {point: label for label, group in enumerate(components, 1) for point in group}
        slides = {}
        for point in members:
            for end in graph[point]:
                if end in labels and labels[end] != labels[point]:
                    slides.setdefault((labels[point], labels[end]), set()).add(end)
        self.slides[key] = {
            'slides': {edge: sorted(points) for edge, points in slides.items()},
            'doors': {door: {labels[point] for point in sources if point in labels} for door, sources in doors.items()},
            'probe': lambda point: {labels[end] for button in ice.DIRS
                                    if (end := ice.move(grid, width, height, point, button, enter, solid, stops)) in labels},
        }
        return labels

    @staticmethod
    def components(graph):
        """Strongly connected components of a directed graph, without recursion."""
        index, low, on_stack, stack, result = {}, {}, set(), [], []
        for root in graph:
            if root in index:
                continue
            work = [(root, iter(graph[root]))]
            index[root] = low[root] = len(index)
            stack.append(root)
            on_stack.add(root)
            while work:
                node, children = work[-1]
                for child in children:
                    if child not in index:
                        index[child] = low[child] = len(index)
                        stack.append(child)
                        on_stack.add(child)
                        work.append((child, iter(graph[child])))
                        break
                    if child in on_stack:
                        low[node] = min(low[node], index[child])
                else:
                    work.pop()
                    if work:
                        low[work[-1][0]] = min(low[work[-1][0]], low[node])
                    if low[node] == index[node]:
                        group = []
                        while True:
                            member = stack.pop()
                            on_stack.discard(member)
                            group.append(member)
                            if member == node:
                                break
                        result.append(group)
        return result

    def memberships(self, mid, point, cut, surf, arrive=False):
        labels = self.regions(mid, cut, surf)
        if point in labels:
            return {labels[point]}
        if mid in self.ice_maps:
            info = self.slides[(mid, cut, surf)]
            if point in info['doors'] and not arrive:
                return set(info['doors'][point])
            return info['probe'](point)
        entry = self.data.maps[mid]
        grid = self.live.get(mid, entry['collision'])
        x, y = point
        if not 0 <= x < entry['width'] or not 0 <= y < entry['height']:
            return set()
        tile = grid[y * entry['width'] + x]
        if not 0x60 <= tile <= 0x7F:
            return set()
        # Doors and caves step down on arrival. Edge carpets face the interior.
        exits = {0x70: (0, -1), 0x71: (0, 1), 0x76: (1, 0), 0x78: (0, 1),
                 0x79: (0, 1), 0x7A: (0, 1), 0x7B: (0, 1), 0x7E: (-1, 0)}
        directions = [exits[tile]] if tile in exits else DIRECTIONS.values()
        return {labels[neighbor] for dx, dy in directions
                if (neighbor := (x + dx, y + dy)) in labels}

    def between(self, snapshot, cut, surf):
        """Whether the player stands in no region, so no route can be judged from where they are.

        In a ledge jump the coordinates read the wall tile jumped over until the player lands.
        """
        return not self.memberships(snapshot.map, (snapshot.x, snapshot.y), cut, surf, arrive=True)

    def edges(self, node, cut, surf):
        mid, region = node
        cached = self.edge_cache.setdefault(mid, {})
        key = (region, cut, surf)
        if key not in cached:
            cached[key] = tuple(self._edges(node, cut, surf))
        # Callers own their point lists, as they did when every call built new ones.
        for destination, points, kind in cached[key]:
            yield destination, list(points), kind

    def _edges(self, node, cut, surf):
        mid, region = node
        entry = self.data.maps[mid]
        labels = self.regions(mid, cut, surf)
        grid = self.live.get(mid, entry['collision'])
        for warp in entry['warps']:
            x, y = warp['x'], warp['y']
            if region not in self.memberships(mid, (x, y), cut, surf) or not 0x60 <= grid[y * entry['width'] + x] <= 0x7F:
                continue
            destination = self.data.maps[warp['map']]
            if entry.get('constant', '').endswith('MAGNET_TRAIN_STATION') and destination['constant'].endswith('MAGNET_TRAIN_STATION'):
                continue
            if not 1 <= warp['warp'] <= len(destination['warps']):
                continue
            landing = destination['warps'][warp['warp'] - 1]
            for target_region in self.memberships(warp['map'], (landing['x'], landing['y']), cut, surf, arrive=True):
                yield (warp['map'], target_region), [(x, y)], 'warp'
        if mid in self.ice_maps:
            for (source, target), points in self.slides[(mid, cut, surf)]['slides'].items():
                if source == region:
                    yield (mid, target), points, 'slide'
        for (x, y), label in labels.items():
            tile = grid[y * entry['width'] + x]
            if label != region or tile & 0xF0 != 0xA0:
                continue
            for direction in WALLS[tile & 7]:
                dx, dy = DIRECTIONS[direction]
                landing = labels.get((x + 2 * dx, y + 2 * dy))
                if landing is not None and landing != region:
                    yield (mid, landing), [(x, y)], direction
        for connection in entry['connections']:
            target = self.data.maps[connection['map']]
            other_labels = self.regions(connection['map'], cut, surf)
            offset = connection['offset'] * 2
            direction = connection['direction']
            groups = {}
            horizontal = direction in ('north', 'south')
            for index in range(entry['width'] if horizontal else entry['height']):
                other = index - offset
                if not 0 <= other < (target['width'] if horizontal else target['height']):
                    continue
                if horizontal:
                    point = (index, 0 if direction == 'north' else entry['height'] - 1)
                    landing = (other, target['height'] - 1 if direction == 'north' else 0)
                    exit_point = (index, -1 if direction == 'north' else entry['height'])
                else:
                    point = (0 if direction == 'west' else entry['width'] - 1, index)
                    landing = (target['width'] - 1 if direction == 'west' else 0, other)
                    exit_point = (-1 if direction == 'west' else entry['width'], index)
                target_region = other_labels.get(landing)
                if CARPETS.get(grid[point[1] * entry['width'] + point[0]]) == EDGE_BUTTONS[direction]:
                    # Walking off this edge from a carpet warps instead of crossing the connection.
                    continue
                if labels.get(point) == region and target_region is not None:
                    groups.setdefault(target_region, []).append(exit_point)
            for target_region, points in groups.items():
                yield (connection['map'], target_region), points, direction

    def route(self, snapshot, target_map, targets, *, cut=False, surf=False, excluded=()):
        starts = [(snapshot.map, region)
                  for region in self.memberships(snapshot.map, (snapshot.x, snapshot.y), cut, surf, arrive=True)]
        goals = {(target_map, region) for point in targets for region in self.memberships(target_map, point, cut, surf)}
        excluded = frozenset(excluded)
        key = (tuple(starts), cut, surf, excluded)
        search = self.searches.get(key)
        if search is None:
            def expand(node):
                for destination, points, kind in self.edges(node, cut, surf):
                    if (node, destination) not in excluded:
                        yield destination, (node, destination, points, kind)
            if len(self.searches) > 512:
                self.searches = {}
            search = self.searches[key] = Search(starts, expand)
        return search.find(goals)


# The map links a walk crosses and the field moves its crossings need, kept per game data as
# {id: (data, links, crossings)}.
_WALK_FACTS = {}
WALKED = ('ground', 'room')
# The field moves the regions model, as each set a player can have.
FIELD_MOVES = tuple(frozenset(moves) for moves in ((), ('cut',), ('surf',), ('cut', 'surf')))


def reachable(data, regions):
    """Every region a player can reach from a warp, with Cut and Surf.

    Most maps have a walkable ring of tree tops around the edge that no warp opens onto, and the
    rings of two maps often meet across a link. Those rings are left out.
    """
    seeds = {(mid, region) for mid, entry in data.maps.items() for warp in entry['warps']
             for region in regions.memberships(mid, (warp['x'], warp['y']), True, True, arrive=True)}
    seen, queue = set(seeds), deque(seeds)
    while queue:
        for target, _, _ in regions.edges(queue.popleft(), True, True):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return seen


def link_walks(data, regions):
    """How a walk crosses each map link of the map files, as {(map, direction, other map): kind}.

    The kind is 'ground' where ground a player reaches meets across the link, and 'room' where one
    room has doors into both maps, as a gate room does. It is 'pocket' where only ground no warp
    reaches meets across it, and 'no crossing' where no ground meets at all.
    """
    reached = reachable(data, regions)
    crossings, rings, joined = set(), set(), set()
    for mid in data.maps:
        for region in set(regions.regions(mid, True, True).values()):
            node, doors = (mid, region), set()
            for target, _, kind in regions.edges(node, True, True):
                if kind in EDGE_BUTTONS and target[0] != mid:
                    (crossings if node in reached else rings).add((mid, kind, target[0]))
                elif kind == 'warp' and node in reached:
                    doors.add(target[0])
            joined.update((one, other) for one in doors for other in doors if one != other and mid not in (one, other))
    kinds = {}
    for mid, entry in data.maps.items():
        for link in entry['connections']:
            key = (mid, link['direction'], link['map'])
            if key in crossings:
                kinds[key] = 'ground'
            elif (mid, link['map']) in joined:
                kinds[key] = 'room'
            else:
                kinds[key] = 'pocket' if key in rings else 'no crossing'
    return kinds


def sides(data, regions, cut, surf, rooms=()):
    """Where each step between two maps lands and leaves, as (landing, leaving) {(map, other map): roots}.

    A root names the ground of one map that its regions join into across ledges, slides and the
    like. A step from map to other map leaves from ground with a root in leaving, and lands on
    ground with a root in landing. A walk takes a room link, one of rooms, through the room
    between its two maps, so that step leaves and lands at the room's doors.
    """
    parent = {}

    def find(node):
        while parent.setdefault(node, node) != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    steps, doors = [], []
    for mid in data.maps:
        for region in set(regions.regions(mid, cut, surf).values()):
            node, out = (mid, region), {}
            find(node)
            for target, _, kind in regions.edges(node, cut, surf):
                if target[0] == mid:
                    parent[find(node)] = find(target)
                else:
                    steps.append((node, target))
                    if kind == 'warp':
                        out.setdefault(target[0], set()).add(target)
            doors.append(out)
    for out in doors:
        for one, other in rooms:
            if one in out and other in out:
                steps.extend((leave, land) for leave in out[one] for land in out[other])
    landing, leaving = {}, {}
    for node, target in steps:
        leaving.setdefault((node[0], target[0]), set()).add(find(node))
        landing.setdefault((node[0], target[0]), set()).add(find(target))
    return landing, leaving


def crossings(data, regions, rooms=()):
    """The field moves a walk needs to cross a map, as {(previous map, map, next map): alternatives}.

    A walk that comes into a map from the previous map lands on some ground, and it goes on to the
    next map only from ground joined to that. Each alternative is a smallest set of FIELD_MOVES
    that joins them, so crossing Ilex Forest between its two gates needs Cut. A crossing joined
    with no field move is left out. So is one joined by none of the sets, since it needs a move
    the regions do not model, such as Strength. A room link in rooms lands at its room's doors, so
    the walk from Ecruteak City over Route 42 to Mahogany Town needs Surf.
    """
    tables = {moves: sides(data, regions, 'cut' in moves, 'surf' in moves, rooms) for moves in FIELD_MOVES}
    landing, leaving = tables[FIELD_MOVES[-1]]
    into = {}
    for previous, mid in landing:
        into.setdefault(mid, []).append(previous)
    needs = {}
    for mid, following in leaving:
        for previous in into.get(mid, ()):
            joined = [moves for moves in FIELD_MOVES
                      if tables[moves][0].get((previous, mid), set()) & tables[moves][1].get((mid, following), set())]
            if joined and joined[0] and joined[-1] == FIELD_MOVES[-1]:
                needs[(previous, mid, following)] = tuple(
                    moves for moves in joined if not any(other < moves for other in joined))
    return needs


def walk_facts(data):
    """The map links a walk crosses and the field moves its crossings need, for one game data."""
    entry = _WALK_FACTS.get(id(data))
    if entry is None or entry[0] is not data:
        # One Regions serves both, since the regions with Cut and Surf take most of the time.
        regions = Regions(data)
        kinds = link_walks(data, regions)
        links = frozenset(key for key, kind in kinds.items() if kind in WALKED)
        rooms = {(mid, other) for (mid, _, other), kind in kinds.items() if kind == 'room'}
        entry = _WALK_FACTS[id(data)] = (data, links, crossings(data, regions, rooms))
    return entry


def walk_links(data):
    """The map links a walk crosses, as a frozenset of (map, direction, other map), read from the map files.

    Some links join only a ring of tree tops no warp reaches, or no ground at all. Route 44 and
    Blackthorn City meet that way, and the walk between them is Ice Path. tools/map_audit.py checks
    that the walk router counts no such link.
    """
    return walk_facts(data)[1]


def walk_crossings(data):
    """The crossings a walk takes only with a field move, as crossings lists them, read from the map files.

    tools/map_audit.py checks that a walk takes none of them without the move.
    """
    return walk_facts(data)[2]
