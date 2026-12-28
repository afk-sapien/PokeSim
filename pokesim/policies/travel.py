"""Directed journeys reuse ordinary battle, menu, and field-move controls."""
from pokecore.gen1 import BIT_STRENGTH_ACTIVE, W_STATUS_FLAGS1

from .navigation import Navigator, shut_tiles
from .progression import Goal
from .puzzles import MANSION_MAPS, VICTORY_MAPS
from .strategic import FACING, W_FACING, StrategicPolicy, tap, wait
from ..planning.stance import TRAVEL
from ..strategy_data import MAPS, WORLD, event_set


class TravelNavigator(Navigator):
    def __init__(self):
        super().__init__()
        self.journey = Navigator()

    def update_story(self, snapshot):
        super().update_story(snapshot)
        self.tile_overrides = shut_tiles(snapshot.event_flags)
        self.tile_overrides.update(((m, x, y), tile) for m, world in WORLD.items()
                                   for flag, x, y, tile in world.get('opened_tiles', [])
                                   if event_set(snapshot.event_flags, flag))
        self.closed_passages = {(m, x, y) for m, world in WORLD.items()
                                for _, x, y, _ in world.get('opened_tiles', [])
                                if self.active_tile(world, x, y) not in world['passable']}

    def approach_next_map(self, snapshot, targets):
        """Approach a remote puzzle without pretending its gate is already open."""
        journey = self.journey
        journey.update_story(snapshot)
        journey.live_map = self.live_map
        journey.live_positions = self.live_positions
        journey.edges = self.edges
        journey.blocked = self.blocked
        pos = (snapshot.map, snapshot.x, snapshot.y)
        if journey.route(pos, targets, snapshot.frame) is None:
            return None
        entry = next((target for _, _, target in journey.path
                      if target[0] != snapshot.map), None)
        return self.route(pos, (entry,), snapshot.frame) if entry else None


class TravelPolicy(StrategicPolicy):
    """Stay on an external destination instead of choosing collecting projects.

    ``requests`` is the queue of the adventure's own policy. The traveller reads which Pokémon it keeps as they
    are, and its collection never sees the queue, so it works on no request."""

    def __init__(self, targets, seed=0, requests=None):
        super().__init__(seed)
        self.requests = requests
        self.collection.requests = lambda: None
        self.nav = TravelNavigator()
        self.targets = tuple(targets)

    def _overworld(self, s, mem):
        self.goal = Goal('cable_travel', 'Travel to the Cable Club',
                         'Reach the Pokémon Center for the agreed exchange', self.targets, kind=TRAVEL)
        self.reason = self.goal.reason
        self.intent = None
        pos = (s.map, s.x, s.y)
        if pos in self.targets:
            return wait()
        if s.map in MANSION_MAPS:
            direction = self.mansion.route(s, self.targets, self.nav)
            if direction == 'switch':
                return tap('up', 4, 12) if mem[W_FACING] != FACING['up'] else tap('a')
        else:
            direction = self.nav.route(pos, self.targets, s.frame)
        # A usable exit takes precedence over resetting a dungeon's puzzle switches.
        if direction is not None:
            return self._move(s, mem, direction)
        if s.map in VICTORY_MAPS:
            _, direction = self.boulders.switch_push(s, self.nav)
            if not direction:
                _, direction = self.boulders.exit_push(s, self.nav, self.targets)
            if direction:
                if not mem[W_STATUS_FLAGS1] & (1 << BIT_STRENGTH_ACTIVE):
                    partner = next((i for i, mon in enumerate(s.party) if 70 in mon.moves), None)
                    if partner is None:
                        raise ValueError('The route to the Cable Club needs a partner with Strength')
                    actions = self._field(s, 'STRENGTH', partner, 'Open the route to the Cable Club with Strength')
                    if actions:
                        return actions
                self.nav.issued(pos, direction, s.frame)
                return self._push(s, mem, direction)
            if s.map == MAPS['VICTORY_ROAD_2F']:
                targets = ((MAPS['VICTORY_ROAD_3F'], 27, 15),
                    (MAPS['VICTORY_ROAD_3F'], 23, 7),)
            elif s.map == MAPS['VICTORY_ROAD_3F']:
                targets = ((MAPS['VICTORY_ROAD_2F'], 22, 16),)
            else:
                targets = ()
            direction = self.nav.route(pos, targets, s.frame) if targets else None
            if direction:
                return self._move(s, mem, direction)
        direction = self.nav.approach_next_map(s, self.targets)
        if direction is not None:
            return self._move(s, mem, direction)
        if any(until > s.frame for (source, _), until in self.nav.blocked.items() if source[0] == s.map):
            self.reason = 'Wait for a temporary obstacle before retrying the route'
            return wait()
        raise ValueError('The route to the Cable Club is blocked by an unresolved obstacle')
