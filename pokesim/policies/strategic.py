"""An objective-driven policy that observes the game after every action."""
import random
from collections import Counter
from dataclasses import asdict, replace
from functools import partial

from pokecore.shortcuts import (BuyItem, ChangeBox, ChooseMove, DayCare, DepositItem, DepositPokemon, FieldMove, LearnMove,
                                    ReleasePokemon, ReorderParty, RunAway, SellItem, SwitchPokemon, UseItem, WithdrawPokemon,
                                    item_kind)

from ..ground_items import goal_ball
from ..runtime.policy import Action, Policy
from ..runtime.requests import releases
from ..planning.ledger import box_wanted, visit_due
from ..planning.throws import after_refusal
from pokecore.textmatch import ScreenText
from .battle import (BALLS, LEGENDARIES, W_BATTLE_MON, W_ENEMY_MON, Decision, choose_battle,
                     enemy_dvs, field_cure, healing_item, hurts, needs_healing, ranked_moves, read_battler, replacement_slot,
                     story_ghost, useful_capture)
from .navigation import CYCLING_HILL, DIRS, FACING, PAIR_COLLISIONS, WATER_TILES, WATER_TILESETS, Navigator
from .naming import NamingController
from .pickups import Pickups, bag_takes
from .puzzles import MANSION_MAPS, VICTORY_MAPS, BoulderPlanner, MansionPlanner, open_switches, seafoam_current_task
from .move_development import hm_upgrade, move_name
from .progression import (BOSS_TABLE, FLASH, GAME_STARTERS, STARTERS, YELLOW, Goal, bag_full_step, bicycle_goal,
                          boss_training, flash_learner, fly_goal, fly_learner, followed, healing_goal, journey, milestones,
                          object_goal, power, rest_first, story_goal)
from ..planning.jobs import Teller
from ..planning.losses import Losses, ace_slot, lead_slot
from . import flight
from . import jobs
from . import presents
from . import sights
from . import still
from . import training
from .requests import keeps_form, moon_stone_plan
from ..runtime.battle_still import BattleStill
from .menus import select, tap
from .errands import EXPLORATION_CHANCE, Detour, Heal
from ..planning.errand import Trip
from .shopping import LEAGUE_TRIP, ShoppingController, no_ball_for_partner
from .catch_watch import CatchWatch, gen1_name, hunt_label, hunt_name
from .storage import StorageController
from .collection import (CENTERS, EXPECTED_FRAMES, Collection, LEAGUE, SUPPORT_TRIPS, can_train, improves, visits,
                         can_wake, evolves_next, legendary_project, reserve_allows, snorlax_project)
from . import kinds
from ..planning import values
from ..planning import boss
from ..planning import decide
from ..planning import league
from ..planning import catalogue
from ..planning.monitor import hold_key
from .pipeline import ERRAND_FRAMES, ERRANDS, Ballot
from .ledger import LEAD_PP, fighters, league_treatment
from ..planning.arbiter import Candidate, Tier
from ..planning.stance import FLEE_TRIES, STORY
from .awareness import ActionWatch
from .team import (held_requests, next_opponent, potential, readiness, release_note, requested_slots,
                   reserve_to_deposit, storage_headroom, team_keys)
from ..pcvalue import VisitTeam, may_use_up
from ..screen import Screen, W_PLAYER_MON_NUMBER
from ..ram import W_TILEMAP
from pokecore.gen1 import (BIT_SPINNING, BIT_STRENGTH_ACTIVE, JOY_DPAD, W_FACING, W_JOY_IGNORE, W_MOVE_NUM,
                           W_MOVEMENT_FLAGS, W_PLAYER_SELECTED_MOVE, W_SAFARI_STEPS, W_STATUS_FLAGS1,
                           W_WALK_BIKE_SURF_STATE, W_WALK_COUNTER, W_WHICH_POKEMON, movement_ignored)
from ..strategy_data import ITEMS, MAPS, MOVES, SPECIES, WORLD, event_set
from ..pc_list import guarded
from ..shortcuts import ShortcutRunner, gen1_ui
from .. import config

# Expected frames of a trip to buy a TM or Champion shop supplies, dropped at three times that.
TM_TRIP_FRAMES = 20000
TEACH_FRAMES = 1250
# Surf and Strength.
HM_TEACH_ITEMS = frozenset((ITEMS['HM03'], ITEMS['HM04']))

W_REPEL_STEPS = W_MOVE_NUM - 5  # wRepelRemainingSteps precedes the four-byte wMoves array
HM_ITEM_MOVES = {ITEMS[f'HM0{number}']: move for number, move in zip(range(1, 6), (15, 19, 57, 70, 148))}
# The game lets the Bicycle out on Route 23, Indigo Plateau and maps of these tilesets (IsBikeRidingAllowed),
# and makes the player walk on entering any other map.
BIKE_TILESETS = frozenset(('OVERWORLD', 'FOREST', 'UNDERGROUND', 'SHIP_PORT', 'CAVERN'))
BIKE_MAPS = frozenset((MAPS['ROUTE_23'], MAPS['INDIGO_PLATEAU']))
# Getting on costs about what the Bicycle saves over this many steps, so a shorter walk goes on foot.
MOUNT_STEPS = 20
# Victory Road's southern entrance, on Route 23.
VICTORY_SOUTH = ((MAPS['ROUTE_23'], 8, 138),)
VITAMINS = frozenset(ITEMS[name] for name in ('RARE_CANDY', 'HP_UP', 'PROTEIN', 'IRON', 'CARBOS', 'CALCIUM'))
LIFTS = (MAPS['ROCKET_HIDEOUT_ELEVATOR'], MAPS['CELADON_MART_ELEVATOR'], MAPS['SILPH_CO_ELEVATOR'])
# Goals that accept nothing a text offers.
NOTHING_TO_ACCEPT = ('collect_plan', 'collect_explore', 'collect_trainer')
LEAGUE_ROOMS = frozenset(MAPS[name] for name in ('LORELEIS_ROOM', 'BRUNOS_ROOM', 'AGATHAS_ROOM', 'LANCES_ROOM',
                                                 'CHAMPIONS_ROOM'))


def rideable(m):
    return m in BIKE_MAPS or WORLD.get(m, {}).get('tileset') in BIKE_TILESETS


def ride_ahead(path):
    """How many steps of ``path``, up to MOUNT_STEPS, stay on land the Bicycle may ride."""
    steps = 0
    for _, _, (m, x, y) in path:
        world = WORLD.get(m)
        if (steps >= MOUNT_STEPS or not world or not rideable(m)
                or (world.get('tileset') in WATER_TILESETS and Navigator._tile(world, x, y) in WATER_TILES)):
            break
        steps += 1
    return steps


def ready_to_climb(snapshot):
    """True once Victory Road 2F's own boulder is on its switch and 3F's is not. Before that 3F cannot be
    reached from the entrance pocket."""
    return (event_set(snapshot.event_flags, "EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH1")
            and not event_set(snapshot.event_flags, "EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2"))


def ready_to_drop(snapshot):
    """True once Victory Road 3F's own boulder sits on its switch and 2F's still does not. Checking only 2F's
    would send the run up and down the ladder forever."""
    return (event_set(snapshot.event_flags, "EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2")
            and not event_set(snapshot.event_flags, "EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH2"))


def victory_ladders(snapshot, goal):
    """The ladders and holes of this Victory Road floor that a trip south or a collection trip tries in turn."""
    north_maps = LEAGUE | {MAPS['INDIGO_PLATEAU'], MAPS['INDIGO_PLATEAU_LOBBY']}
    southbound = goal.key == 'collect_passage' or bool(goal.targets) and all(
        m not in VICTORY_MAPS | north_maps and (m != MAPS['ROUTE_23'] or y >= 40)
        for m, x, y in goal.targets)
    if not southbound and not goal.key.startswith('collect_'):
        return ()
    # The ladder a puzzle is reached from, since the optimistic route runs through another floor's closed gate.
    onward, ladders = {
        MAPS['VICTORY_ROAD_2F']: ((MAPS['VICTORY_ROAD_1F'], 1, 1),
                                  ((MAPS['VICTORY_ROAD_3F'], 23, 7), (MAPS['VICTORY_ROAD_3F'], 27, 15))),
        MAPS['VICTORY_ROAD_3F']: ((MAPS['VICTORY_ROAD_2F'], 1, 1), ((MAPS['VICTORY_ROAD_2F'], 22, 16),)),
    }.get(snapshot.map, (None, ()))
    return (onward, *ladders) if southbound and onward else ladders


def riding_press(m):
    """(hold, gap) of one step on the Bicycle. It covers a tile in 8 frames, half a walking step, so a shorter press
    keeps pace with it. On Cycling Road the hill takes over between two presses, so the button stays down."""
    return (11, 1) if m == CYCLING_HILL else (4, 8)


def wait():
    return [Action(None, 0, 12)]


def individual(mon):
    """Enough to tell two party members of one species apart for the length of a menu."""
    return mon.species, mon.level, mon.nick, mon.max_hp, tuple(mon.moves)


CENTER_MAPS = frozenset(center[0] for center in CENTERS)
# (key prefix, kind). The first match wins.
GOAL_KINDS = (('heal', 'heal'), ('party_collection', 'collection'), ('party_league', 'collection'),
              ('party_', 'party'), ('teach_', 'moves'), ('buy_tm', 'moves'), ('fetch_tm', 'moves'),
              ('restock', 'supplies'),
              ('collect_plan', 'plan'), ('collect_pickup', 'pickup'), ('collect_passage', 'passage'),
              ('hideout_elevator', 'passage'), ('collect_', 'collection'), ('catch_', 'catch'))
# An item ball the goal picks up this many steps away comes before a heal, so the trip does not return for it.
BALL_STEPS = 4
# The storage visits that make room for catches or a wanted item, which a stall sets aside under their own key.
ROOM_GOALS = frozenset(('party_release', 'party_box', 'bag_room'))


def goal_kind(key):
    return next((kind for prefix, kind in GOAL_KINDS if key.startswith(prefix)), 'story')


def goal_candidate(goal, collection, kind=None, inner=None):
    """The arbiter's candidate for ``goal``. ``inner`` is the candidate of a collection goal's project, the
    one the collection kept unless given."""
    key = goal.key
    kind = kind or goal_kind(key)
    if kind == 'collection':
        inner = inner or collection.candidate()
        if inner:
            return Candidate(key, inner.tier, inner.value, inner.expected_frames, goal=kind)
        return Candidate(key, Tier.PROGRESS, values.SMALL, EXPECTED_FRAMES['other'], goal=kind)
    if kind == 'plan':
        return Candidate(key, Tier.FILLER, 0.0, ERRAND_FRAMES, goal=kind)
    if kind in ERRANDS:
        return Candidate(key, Tier.UPKEEP, values.SMALL, ERRAND_FRAMES, goal=kind)
    tier = Tier.PROGRESS if collection.completed_champion else Tier.STORY
    return Candidate(key, tier, values.NEW_ENTRY, EXPECTED_FRAMES['other'], goal=kind)


def trip_key(plan):
    return 'fetch_tm' if plan.get('ground') else 'buy_tm'


def ball_at_hand(s, goal, nav):
    """Whether ``goal`` picks up an item ball on this map at most ``BALL_STEPS`` steps away."""
    world = WORLD.get(s.map)
    if world is None or goal is None or not goal.interact:
        return False
    balls = {(o[0], o[1]) for o in world['objects'] if o[2] == 'SPRITE_POKE_BALL'}
    tiles = [(m, x, y) for m, x, y, facing in goal.approaches
             if m == s.map and (x + DIRS[facing][0], y + DIRS[facing][1]) in balls]
    steps = nav.distance_lookup((s.map, s.x, s.y), s.frame)(tiles) if tiles else None
    return steps is not None and steps <= BALL_STEPS


class StrategicPolicy(Teller, Policy):
    name = "strategic"
    job_rules = jobs
    # The emulator's progress_events.GoalWatch.
    goal_watch = None
    # The last pc_rated answer. The next one rates again only the species that changed. Never saved.
    last_rated = None

    def __init__(self, seed=None, starter=None):
        self.seed = seed
        self.rng = random.Random(seed)
        self.naming = NamingController(seed)
        self.nav = Navigator()
        self.mode = "boot"
        self.goal = Goal("boot", "Start the adventure", "Wait for the game to become ready")
        self.reason = self.goal.reason
        self.completed = {}
        self.recoveries = 0
        # B presses that backed out of a screen, and the (screen kind, cause, goal) of the last one.
        self.backouts, self.backed_out = 0, None
        self.decisions = 0
        self.journey = []
        self.interactions = {}
        self.interaction_count = 0
        self.collection = Collection()
        self.collection.requests = lambda: self.requests
        # The best fighter level that lost to each boss. Store.attach keeps it in the adventure's store.
        self.losses = Losses()
        self.collection.trade_preferences = lambda: self.trade_preferences() if hasattr(self, 'trade_preferences') else {}
        self.collection.release_requests = lambda: releases(self)
        self.collection.league_wins = lambda: self.league_wins() if hasattr(self, 'league_wins') else frozenset()
        self.collection.pc_rated = lambda snapshot, extra=(): self.pc_rated(snapshot, extra=extra)
        # A string seed, so a run with no seed still replays the same choices.
        choices = random.Random(f'{seed}:adventure-choices')
        self.fossil = choices.choice(('HELIX_FOSSIL', 'DOME_FOSSIL'))
        self.collection.eevee_choice = choices.choice((134, 135, 136))
        self.collection.dojo_choice = choices.choice((106, 107))
        self.pickups = Pickups()
        # The bag each item ball in the way was last pressed with. Never saved.
        self.ball_presses = {}
        self.personality = self.rng.choice(('Sociable', 'Collector', 'Explorer'))
        self.starter_setting = starter if starter is not None else config.STARTER
        if self.starter_setting not in (*GAME_STARTERS, 'random'):
            raise ValueError('Unknown starter choice')
        # A separate draw, so the starter setting does not shift the naming and navigation sequences.
        self.starter = random.Random(seed).choice(STARTERS) if self.starter_setting == 'random' else self.starter_setting
        if YELLOW:
            self.starter = GAME_STARTERS[0]
        self.starter_confirmed = False
        self.history = []
        self.failures = {}
        self.readiness = {}
        self.next_goal = None
        # The goal a held development excursion label stands over on this step, else None.
        self.held_pick = None
        self.shop_offers = set()
        self.map_view = None
        self.escape_attempted = False
        self.shortcut = ShortcutRunner()
        # Never saved.
        self.battle_still = BattleStill()
        # Run attempts of the battle stance, which the replay audit reads.
        self.flees = Counter()
        self.catch_watch = CatchWatch(hunt=lambda: hunt_name(self.collection.project, gen1_name))
        # The PlayClock frame of the latest decision, never saved. It never rewinds, so a reload neither
        # restarts nor stretches the detour's waits.
        self.clock = 0
        self.detour = Detour()
        # The TM trip under way, which a save keeps, and the frame of its last step.
        self.tm_plan = None
        self.tm_frame = None
        self.on_restore()

    def reset(self):
        moves, compatible, tables = self.tm_moves, self.tm_compatible, self.monitor_tables
        # The emulator reads these from the cartridge only once, so a new game keeps them.
        version, wild, world = self.collection.version, self.collection.wild, self.nav.use_world
        store = self.losses.store
        self.__init__(self.seed, self.starter_setting)
        self.losses = Losses(store)
        self.tm_moves, self.tm_compatible = moves, compatible
        self.collection.version, self.collection.wild, self.nav.use_world = version, wild, world
        # The same object, since the store holds it too.
        tables.clear()
        self.monitor_tables = tables

    @property
    def tm_moves(self):
        return self.collection.tm_moves

    @tm_moves.setter
    def tm_moves(self, moves):
        self.collection.tm_moves = moves

    @property
    def tm_compatible(self):
        return self.collection.tm_compatible

    @tm_compatible.setter
    def tm_compatible(self, compatible):
        self.collection.tm_compatible = compatible

    def hunt_casts(self, menu):
        """Whether ``menu``, a shortcut's machine, is the running fish hunt's own rod."""
        project = self.collection.project
        return bool(getattr(self.goal, 'key', None) == 'collect_hunt' and project and project['method'] == 'fish'
                    and getattr(menu, 'item', None) == ITEMS[project['rod']])

    @property
    def monitor_tables(self):
        return self.collection.director.progress

    @monitor_tables.setter
    def monitor_tables(self, tables):
        self.collection.director.attach(tables)

    def hopeless_battle(self, snapshot):
        """The battle under way cannot end, so waiting out the battle timeout gains nothing."""
        return bool(self.intent and self.intent.hopeless)

    def on_restore(self):
        self.collection.last_frame = None
        self.nav.restore()
        self.mansion = MansionPlanner()
        self.boulders = BoulderPlanner()
        self.intent = None
        self.intent_since = 0
        # Until then an open text is closed whatever the goal is, since the run stood still in it (recover_stall).
        self.closing_until = 0
        self.catch_watch.reset()
        self.shortcut.cancel()
        self.mem = None
        self.sp = None
        self.last_kind = None
        self.last_signature = None
        self.unchanged_since = None
        self.confirming = None
        self.used_status = set()
        self.battle_key = None
        self.turns = 0
        self.last_switch_turn = -5
        self.catch_attempts = 0
        self.battle_since, self.throw_blocks = 0, set()
        # Failed stance runs in this battle, and whether one is under way.
        self.flee_tries, self.fleeing = 0, False
        # Every run chosen so far, and whether the reserve refused this battle's catch.
        self.runs, self.reserve_refused = 0, False
        # What the last catch ratings read, and their answers (catch_rating). Never saved.
        self.caught_rated = None
        # What kept_forms last read, and the slots whose species needs them as they are. Never saved.
        self.needed = None
        self.heal = Heal()
        self.shop = ShoppingController()
        self.detour.reset()
        self.trip = Trip()
        self.boss_gate = boss.Gate()
        # The map where the last search found no way to a Pokémon Center.
        self.no_nurse = None
        # The same ranking as the planner's, so the two never disagree.
        self.pc = StorageController(ranker=self._release_target)
        self.visit_team = VisitTeam()
        # The spare the run lets go next as (box, position). Trading never offers it.
        self.release_spare = None
        # Its (species, PC value text, rated row) for the journal, and whether the PC is full with nothing that may go.
        self.release_note, self.pc_deadlock = None, False
        # The story step that waits on bag room while the team trains in its place, for the journal.
        self.story_waits = None
        # A missing entry was left uncaught because the PC was full.
        self.boxes_full = False
        self.released_note = None
        self.pending_trade_key = None
        self.observed_map = None
        self.settle_until = 0
        self.recovery_until = 0
        self.progress_frame = None
        self.progress_goal = None
        self.progress_targets = None
        self.goal_distance = None
        self.elevator_exit = False
        self.elevator_floor = "B1F"
        self.trash_checked = set()
        self.trash_pending = None
        self.trash_first = None
        self.watch = ActionWatch()
        self.last_action = None
        self.assessment_token = None
        self.menu_context = None
        self.supply_attempts = set()
        # The dark map Flash was last offered in, so it is offered once per map entered. Never saved.
        self.flash_map = None
        # Flights landed and the town of the last, for the scenario watch. Never saved.
        self.flights, self.flown = 0, None
        # Each option last scored, and the token of what it was scored for.
        self.hm_token = None
        self.hm_option = None
        self.tm_token = None
        self.tm_options = None
        # The step's ballot, and the one whose running offer writes when the step ends.
        self.choice = None
        self.committing = None
        # The step's pick before any errand, and whether this step reached the overworld decision.
        self.pick = None
        self.decided = False
        # For the trace only.
        self.pipeline_pick = None
        # The offer the goal ran under when a ballot last chose it.
        self.goal_offer = None

    def describe(self):
        return f"strategic ({self.mode})"

    def request_options(self, snapshot, kind, target):
        if snapshot is None or not snapshot.valid:
            raise ValueError('Not available now')
        return self.collection.request_options(snapshot, self.nav, kind, target)

    @property
    def judging_catch(self):
        return bool((self.collection.project or {}).get('met'))

    def kept_forms(self, s):
        """The party slots whose Pokémon must not evolve: a request trains it with Don't evolve, or its species needs it
        as it is. Rating the PC is slow, so the second is asked only of one about to evolve, and its answer is kept."""
        asked = {i for i, mon in enumerate(s.party) if self.requests and keeps_form(self.requests, asdict(mon))}
        due = [i for i, mon in enumerate(s.party)
               if i not in asked and evolves_next(mon) and self.collection.gains_nothing(s, asdict(mon))]
        if not due:
            return frozenset(asked)
        held = (due, tuple((mon.species, mon.level, mon.dvs, mon.trainer_id) for mon in s.party), s.stored_details, s.owned,
                self.collection.project_key, {key: value.get('state') for key, value in self._preferences().items()},
                set(releases(self)))
        if self.needed is None or self.needed[0] != held:
            rated = self.pc_rated(s)
            self.needed = held, {i for i in due if not may_use_up(rated, rated[i])}
        return frozenset(asked | self.needed[1])

    def _stop_evolution(self, s, scr, mem):
        """B while a Pokémon that must not evolve does, or None. wWhichPokemon names the one that evolves. The
        game polls B every few frames of the animation."""
        if 'EVOLVING' not in ScreenText(scr.text.upper()):
            return None
        if mem[W_WHICH_POKEMON] not in self.kept_forms(s):
            return None
        self.shortcut.cancel()
        self.confirming = self.intent = None
        self.mode = 'stopping an evolution'
        self.reason = 'This Pokémon stays as it is'
        return tap('b', 12, 4)

    def catalogue(self, snapshot, query=None, limit=catalogue.LIMIT):
        """The goal catalogue. Serving it must write no state and draw on a copy of the RNG."""
        kinds_list = [catalogue.kind(name, rules.about, rules.params) for name, rules in kinds.RULES.items()]
        if snapshot is None or not snapshot.valid:
            rows, reason = [], 'Not available now'
        else:
            rows, reason = self.collection.catalogue(snapshot, self.nav, self.rng)
        return catalogue.body(1, kinds_list, rows, reason, query, limit)

    def bot_jobs(self, snapshot):
        return jobs.ranked(self, snapshot)

    def bot_pick(self):
        return self.collection.ranking

    def rotation_of(self):
        return self.collection.rotation

    def goal_record(self):
        """The goal that runs now in the shape both generations share (docs/design/typed-goals.md section 4).
        The offer's kind and tier count only while the goal is still the one its ballot chose."""
        goal = self.goal
        if goal is None:
            return None
        offer = self.goal_offer if self.goal_offer is not None and self.goal_offer.goal is goal else None
        project = self.collection.project
        if offer is not None and offer.kind == 'collection' and project:
            key, kind = self.collection.project_key, project['method']
        else:
            key, kind = goal.key, None if offer is None else offer.kind
        return {"key": key, "kind": kind, "title": goal.title,
                "tier": None if offer is None else catalogue.tier_name(offer.candidate.tier),
                "done": False, "stop": None, "parked": None if offer is None else catalogue.why(offer.parked)}

    def details(self):
        return {"collection": self.collection.details(), "objective": self.goal.to_dict(), "goal": self.goal_record(),
                "action": self.mode, "reason": self.reason,
                "milestones": self.completed.copy(), "recoveries": self.recoveries,
                "decisions": self.decisions, "visited_tiles": len(self.nav.visits),
                "journey": self.journey,
                "interactions": self.interaction_count,
                "personality": self.personality, "next": self.next_goal,
                "starter": self.starter, "starter_confirmed": self.starter_confirmed,
                "fossil": self.fossil,
                "pickups": self.pickups.state_dict(),
                "readiness": self.readiness, "history": self.history[-8:],
                "expectation": self.watch.expected['label'] if self.watch.expected else None,
                "map": self.map_view,
                "route": [list(target) for _, _, target in list(self.nav.path)[:24]]}

    def state_dict(self):
        return {"version": 1, "collection": self.collection.state_dict(), "navigation": self.nav.state_dict(), "rng": self.rng.getstate(),
                "recoveries": self.recoveries, "decisions": self.decisions,
                "naming": self.naming.state_dict(),
                "interactions": list(self.interactions), "interaction_count": self.interaction_count,
                "personality": self.personality, "history": self.history[-8:], "failures": self.failures,
                "starter": self.starter, "starter_confirmed": self.starter_confirmed,
                "fossil": self.fossil,
                "pickups": self.pickups.state_dict(), "escape_attempted": self.escape_attempted,
                "tm_plan": self.tm_plan}

    def load_state_dict(self, data):
        self.tm_plan, self.tm_frame = None, None
        if data.get("version") != 1:
            self.on_restore()
            return
        self.collection.load(data.get("collection", {}))
        self.fossil = data.get('fossil', self.fossil)
        self.escape_attempted = bool(data.get('escape_attempted', False))
        if self.fossil not in ('HELIX_FOSSIL', 'DOME_FOSSIL'):
            self.fossil = 'HELIX_FOSSIL'
        self.pickups.load(data.get('pickups', {}), self.collection.clock_shift(data.get('collection', {})))
        self.nav.load_state_dict(data.get("navigation", {}))
        self.naming.load_state_dict(data.get("naming", {}))
        self.interactions = {key: True for key in data.get("interactions", [])}
        self.interaction_count = data.get("interaction_count", len(self.interactions))
        self.personality = data.get('personality', self.personality)
        # A save with no starter always chose the first one.
        self.starter = data.get('starter', GAME_STARTERS[0])
        if self.starter not in GAME_STARTERS:
            self.starter = GAME_STARTERS[0]
        self.starter_confirmed = bool(data.get('starter_confirmed', False))
        self.history = data.get('history', [])[-8:]
        self.failures = dict(list(data.get('failures', {}).items())[-128:])
        def tuples(value):
            return tuple(tuples(v) for v in value) if isinstance(value, (list, tuple)) else value
        if "rng" in data:
            self.rng.setstate(tuples(data["rng"]))
        # JSON turned the tuples into lists.
        plan = data.get('tm_plan')
        if plan:
            self.tm_plan = {**plan, **{key: tuples(plan[key]) for key in ('signature', 'ground') if plan.get(key)}}
        self.recoveries = data.get("recoveries", 0)
        self.decisions = data.get("decisions", 0)
        self.on_restore()

    def _select(self, scr, target, one_based=False, scroll=False):
        return select(scr, target, one_based, scroll)

    def step(self, ctx):
        self.pick, self.decided, self.pipeline_pick, self.committing = None, False, None, None
        held, self.detour.ran = self.detour.ran, None
        held_pick, self.held_pick = self.held_pick, None
        actions = self._step(ctx)
        if ctx.snapshot.in_battle:
            actions = still.watch(self, ctx, actions)
        else:
            self.battle_still.left()
        ballot, self.committing = self.committing, None
        if (self.detour.ran is None and not self.decided and self.detour.excursion
                and (self.pick is None or self.goal is self.pick)):
            # The detour the last decision walked stays the goal on the walking, text, menu and battle steps
            # until the next decision ends it.
            self.detour.ran = held
            if held is not None:
                # The ladder gate reseeds on this goal, so the hold alone moves no random numbers
                # (replay/rung.py run_one).
                self.held_pick = self.goal if self.pick is not None else (held_pick or self.goal)
        if self.detour.ran is not None:
            self.goal, self.next_goal = self.detour.ran
        if ballot is not None and self.trip.goal is not None and not self.decided and self.goal is self.pick:
            # An errand under way stays the goal until the next overworld decision ends it. The step has
            # already decided under the pick behind it.
            self.goal = self.trip.resume(ballot)
        if ballot is not None:
            # Only the offer the step ends with writes, so an offer a later site overrides leaves nothing.
            self.goal_offer = ballot.running
            ballot.commit()
        return actions

    def _step(self, ctx):
        s, mem = ctx.snapshot, ctx.mem
        self.clock = self.collection.clock = ctx.clock
        scr = Screen(mem)
        kind = scr.kind(s)
        pos = (s.map, s.x, s.y)
        self.decisions += 1
        # The journal speaks only for a story wait this decision finds.
        self.story_waits = None
        self._observe(s, kind, mem)
        actions = self._before_planning(s, scr, kind, ctx)
        if actions:
            return actions
        self._know_world(s, kind, mem)
        choice = self._plan(s, kind)
        self.choice = self.committing = choice
        self._describe(s, kind)
        signature = (pos, kind, scr.text, scr.menu_index, scr.scroll, s.in_battle,
                     tuple((p.hp, p.status, p.pp) for p in s.party), s.items, s.event_flags)
        actions = self._wait_out(s, scr, kind, mem, signature) or self._recover_stuck(s, kind)
        if actions:
            return actions
        actions = self._dispatch(s, scr, kind, mem)
        self.last_action = (pos, actions[0].button)
        if self.shortcut.active:
            # The shortcut verifies its own effect, so no menu watch or confirmation applies.
            self.last_kind = 'shortcut'
            return actions
        if actions[0].button == "a" and kind not in ("dialogue", "overworld", "naming"):
            if not s.in_battle and self.watch.expected is None:
                self.watch.begin('menu', 'Open the selected menu or advance its choice', s, kind)
            self.confirming = (signature, s.frame)
        self.last_kind = kind
        return actions

    def _observe(self, s, kind, mem):
        pos = (s.map, s.x, s.y)
        self.pc.team = self.visit_team.observe(s.map, team_keys(s.party))
        # PC transfers briefly combine a new partner with the old slot's level, so training gains count only
        # in battle or back in the overworld.
        self.collection.observe(s, caught=self.catch_watch.receipt(s), overworld=kind == 'overworld',
                                settling=self.shortcut.active,
                                suspended=self.pickups.active is not None or self.tm_plan is not None
                                or self.goal.key == 'party_release',
                                support=self.goal.key in SUPPORT_TRIPS,
                                training_ready=bool(s.in_battle) or kind == 'overworld',
                                training_active=(self.goal.key == 'collect_train' and not self.heal.latched
                                                 and not needs_healing(s.party)
                                                 and (bool(s.in_battle) or kind == 'overworld' and pos in self.goal.targets)))
        worked = self.collection.project
        self.collection.follow_requests(s, kind == 'overworld')
        if worked and not self.collection.project:
            # A stone or a Day Care talk of the dropped project must not go through.
            self.shortcut.cancel()
        self.pickups.observe(s, self.clock)
        self.catch_watch.observe(s, mem)
        if s.in_battle and s.party and not any(p.hp for p in s.party):
            self.note_boss_loss(s)

    def _before_planning(self, s, scr, kind, ctx):
        """The actions of a step that needs no goal: a ceremony, a name, a shortcut under way or a map change."""
        mem, pos = ctx.mem, (s.map, s.x, s.y)
        if self.collection.completed_champion and s.map == MAPS['HALL_OF_FAME']:
            ceremony = Goal('collect_ceremony','Celebrate the Champion victory','Finish the ceremony and continue the saved adventure')
            self.goal = Ballot(ceremony, goal_candidate(ceremony, self.collection, 'ceremony'), site='ceremony').goal
            self.mode = 'Hall of Fame ceremony'
            self.reason = self.goal.reason
            return tap('a',6,24)
        self.detour.observe(self, s, kind)
        stopped = self._stop_evolution(s, scr, mem)
        if stopped is not None:
            return stopped
        naming_action = self.naming.step(scr, s, mem)
        if naming_action is not None:
            self.mode = "naming"
            self.reason = f"Enter {self.naming.target}" if self.naming.target else "Choose a random name"
            self.confirming = None
            self.intent = None
            self.shortcut.cancel()
            return [naming_action]
        self.mem, self.sp = mem, ctx.sp
        if self.release_changed(s):
            return tap('b')
        if self.shortcut.active:
            actions = self.shortcut.step(mem, self._ui(), self.clock)
            if actions:
                self.mode = f'shortcut: {self.shortcut.machine.kind}'
                self.reason = self.shortcut.purpose
                self.confirming = None
                self.last_kind = 'shortcut'
                self.last_action = (pos, actions[0].button)
                return actions
            if self.shortcut.last.completed:
                # Each of several releases in a row ends on the screen it began on.
                self.unchanged_since = s.frame
                # The turn that follows can run past the pending limit with knockouts, switches and level ups.
                self.intent_since = None if self.intent else self.intent_since
        return self._change_map(s, kind)

    def _change_map(self, s, kind):
        if s.map != self.observed_map:
            self.observed_map = s.map
            self.settle_until = s.frame + (8 if s.map == CYCLING_HILL else 60)
        world = WORLD.get(s.map)
        outside_map = (self.nav.use_world and world and not s.in_battle
                       and not (0 <= s.x < world["width"] and 0 <= s.y < world["height"]))
        if s.frame >= self.settle_until and not outside_map:
            return None
        # Poison can faint a partner between stepping over an edge and loading
        # the next map. Dismiss its text without recording temporary coordinates.
        if s.frame >= self.settle_until and kind == 'dialogue':
            self.mode = 'dialogue'
            self.reason = 'Close the message'
            return tap('b', 6, 24)
        self.mode = "waiting for map transition"
        return wait()

    def _know_world(self, s, kind, mem):
        self.completed = milestones(s)
        self.nav.update_story(s)
        if not s.in_battle and kind == "overworld":
            self.nav.update_live(s, mem)
        if s.party and not self.starter_confirmed and not YELLOW:
            families = {STARTERS[(d - 1) // 3] for d in s.owned if 1 <= d <= 9}
            if len(families) == 1:
                self.starter = families.pop()
            self.starter_confirmed = True

    def _plan(self, s, kind):
        """The ballot of this step, with ``goal`` set to its pick."""
        choice = self._first_offer(s)
        self._offer_under_way(s, choice)
        self.goal = self.pick = choice.goal
        self.next_goal = self.goal.to_dict()
        self._make_room(s, choice)
        in_league = s.map in LEAGUE_ROOMS
        if kind == 'overworld' and not s.in_battle:
            self._boss_check(s, self.pick, in_league)
            self.heal.update(self, s)
        heal, _ = self.heal.offer(self, s)
        if heal is not None and not in_league and not ball_at_hand(s, choice.goal, self.nav):
            # The heal under way is the goal of every step, not only the overworld ones.
            self.goal = choice.offer(heal, choice.errand_candidate('heal', 'heal'), site='heal_latch')
        return choice

    def _first_offer(self, s):
        """The story until the Champion is beaten and inside the League, the plan placeholder after."""
        room = not self._room_parked('bag_room')
        if self.collection.completed_champion and s.map not in LEAGUE:
            # Never against a project under way, or the errand and the project take turns at every decision.
            bike = None if self.collection.project else bicycle_goal(s, room) or fly_goal(s, room)
            if bike and self.north_of_victory_road(s):
                bike = None
            base = bike or self.collection.plan_goal()
            return Ballot(base, goal_candidate(base, self.collection), source='story' if bike else 'plan')
        base = story_goal(s, self.starter, self.fossil, room) if s.started else self.goal
        self._bag_full_wait(base)
        choice = Ballot(base, goal_candidate(base, self.collection), source='story' if s.started else 'current')
        trained = boss_training(s, base, self.losses, lambda: self._rest_in_reach(s, base.key))
        if trained:
            choice.offer(trained, goal_candidate(trained, self.collection), site='boss')
        return choice

    def _offer_under_way(self, s, choice):
        """The project, the pickup and the party swap that an earlier step started."""
        if self.collection.project and s.map not in LEAGUE:
            project_goal = self.collection.goal(s)
            if project_goal:
                choice.offer(project_goal, goal_candidate(project_goal, self.collection, 'collection'), site='project',
                             pinned=self.collection.asks())
        if self.pickups.active and s.map not in LEAGUE:
            choice.offer(self.pickups.goal(self.pickups.active), choice.errand_candidate('collect_pickup', 'pickup'),
                         site='pickup')
        if self.pc.species:
            if any(p.species == self.pc.species for p in s.party) or self.pc.destination is None:
                self.pc.species = None
                self.pc.destination = None
            else:
                choice.offer(Goal('party_upgrade', 'Bring a stronger reserve onto the team',
                                  'Swap an underused reserve for a useful Pokémon already in storage',
                                  ((self.pc.destination, 13, 4),), 'up', True),
                             choice.errand_candidate('party_upgrade', 'party'), site='swap')

    def _box_change_due(self, s):
        return s.next_free_box is not None and (s.box_full or s.switch_box is not None
                                                or self.collection.visit_waits_for_box(s))

    def _goes_first(self, s, goal):
        """Whether other work ends before a visit that makes room: a League run, and while a catch still has a place a
        paid entry of the Safari Zone, the trade a copy is held for or a short visit, whose walk would be lost. A
        release under way before the run or the visit finishes first."""
        project = self.collection.project or {}
        walks = bool(project) and visits(project) and self.release_spare is None
        if s.can_catch and (project.get('entered') or self.collection.held_partners() or walks):
            return True
        league_run = project.get('method') == 'rematch' or goal.key in LEAGUE_TRIP
        return s.map in LEAGUE_ROOMS or league_run and self.release_spare is None

    def _make_room(self, s, choice):
        """A PC visit that releases a spare or switches the box."""
        # The goal whose next PC move withdraws from a box owns the open box, so neither make-room rule runs.
        owned_box = self.pc.withdraw_box(s, self.goal.key, self.collection.project, self.collection) is not None
        self.pc_deadlock = False
        wanted = visit_due if self.release_spare is None else box_wanted
        release = self._release_target(s) if wanted(storage_headroom(s)) or self.release_pending(s) else None
        if release is None:
            self.release_spare = None
        if owned_box or self._goes_first(s, choice.goal):
            return
        if release and not self._room_parked('party_release'):
            self.goal = choice.offer(Goal('party_release', 'Make room in storage',
                                          'Let a spare Pokémon go, so there is room for new catches',
                                          CENTERS, 'up', True), choice.errand_candidate('party_release', 'party'),
                                     site='release', commit=partial(self._commit_release, release))
        elif self._box_change_due(s) and not self._room_parked('party_box'):
            self.goal = choice.offer(Goal('party_box', 'Make room for new catches',
                                          f'Box {s.active_box + 1} is '
                                          f'{"full" if s.box_full else "nearly full"}. Visit a PC and '
                                          f'switch to Box {s.next_free_box + 1}', CENTERS, 'up', True),
                                     choice.errand_candidate('party_box', 'party'), site='box',
                                     commit=self._end_swap)

    def _describe(self, s, kind):
        token = (next_opponent(s), tuple((p.species, p.level, p.hp, p.status, p.moves, p.pp) for p in s.party), s.items)
        if s.party and token != self.assessment_token:
            self.readiness = readiness(s)
            self.assessment_token = token
        world = WORLD.get(s.map)
        if world:
            self.map_view = {'id': s.map, 'name': s.map_name, 'width': world['width'], 'height': world['height'],
                             'player': [s.x, s.y], 'tiles': world['tiles'], 'passable': world['passable'],
                             'tileset': world['tileset'], 'warps': [w[:2] for w in world['warps']]}
        self.journey = journey(s, self.goal.key)
        self.mode = kind
        self.reason = self.goal.reason

    def _wait_out(self, s, scr, kind, mem, signature):
        """Wait while the last press or the game itself moves something, and note an action that failed."""
        frame, pos = s.frame, (s.map, s.x, s.y)
        if s.in_battle:
            self.progress_frame = frame
        if signature != self.last_signature:
            self.unchanged_since = frame
        self.last_signature = signature
        if self.confirming:
            expected, sent = self.confirming
            if expected == signature and frame - sent < 48:
                return wait()
            self.confirming = None
        if not s.in_battle and mem[W_MOVEMENT_FLAGS] & (1 << BIT_SPINNING):
            self.mode = "riding the arrow tiles"
            self.progress_frame = frame
            return wait()
        walking = bool(mem[W_WALK_COUNTER]) and not s.in_battle
        # A trainer who spots the player, a scene or a battle about to start holds the player still, so a step
        # tried then did not meet a wall. In Yellow, Pikachu's scene in Bill's house takes about 500 frames.
        held = movement_ignored(mem) is not None
        self.nav.observe(pos, frame, walking, interrupted=kind != "overworld" or bool(s.in_battle) or held)
        # The hill of Cycling Road keeps the player moving, so the bot steers on the way down.
        if walking and kind == "overworld" and s.map != CYCLING_HILL:
            return wait()
        walking_state = mem[W_WALK_BIKE_SURF_STATE] | ((mem[W_STATUS_FLAGS1] >> BIT_STRENGTH_ACTIVE & 1) << 2)
        failure = self.watch.observe(s, kind, scr.cursor, walking_state,
                                     self.goal.key.startswith(('train_', 'catch_', 'collect_hunt', 'collect_train')) or self.detour.developing,
                                     held=held)
        if not failure:
            return None
        self._remember_failure(s, failure)
        self.intent = None
        self.detour.excursion = None
        self.watch = ActionWatch()
        self.watch.last_failure = s.frame
        return self._recover(s) if kind == 'overworld' else self._back_out(kind, 'action failed')

    def _recover_stuck(self, s, kind):
        """Leave a decision that did not complete, or a screen that no longer changes."""
        frame = s.frame
        if self.intent and self.intent_since is not None and frame - self.intent_since > 900:
            self.intent = None
            self.recoveries += 1
            self.reason = "That did not work, so close the menu and try again"
            if kind == "overworld":
                return wait()
            return self._back_out(kind, 'action timed out')
        # In a battle runtime/battle_still.py owns a screen that does not change.
        if not s.in_battle and self.unchanged_since is not None and frame - self.unchanged_since > 1800:
            self.recoveries += 1
            self.intent = None
            self.unchanged_since = frame
            self.reason = "Nothing has moved for a while, so try again"
            if kind not in ("overworld", "dialogue", "naming"):
                return self._back_out(kind, 'screen unchanged')
        return None

    def _dispatch(self, s, scr, kind, mem):
        """Answer the screen that is open (SCREENS), or take a step when none is."""
        if kind in ('dialogue', 'yes_no') and self.goal is not None and self.goal.key == 'collect_day_care':
            actions = self._day_care(s, scr, kind)
            if actions is not None:
                return actions
        if not s.in_battle:
            self._forget_battle()
            self.battle_key = None
            self.turns = 0
            self.last_switch_turn = -5
        if self.goal.key == 'collect_sight':
            actions = sights.act(self, s, scr, kind, mem)
            if actions is not None:
                return actions
        if kind in SCREENS:
            return SCREENS[kind](self, s, scr, kind, mem)
        if s.in_battle:
            return wait()
        if not s.started or (s.playtime_seconds == 0 and not s.party):
            return tap("a", 6, 24)
        return self._overworld(s, mem)

    def _forget_battle(self):
        self.used_status.clear()
        self.catch_attempts = 0
        # When the battle began, and the refused throws in it.
        self.battle_since, self.throw_blocks = self.clock, set()
        self.flee_tries, self.fleeing = 0, False
        self.reserve_refused = False
        self.caught_rated = None

    def _on_yes_no(self, s, scr, kind, mem):
        text = ScreenText(scr.text.upper())
        decision = self.pc.confirmation(s, scr, text, self.goal.key, self.collection.project,
                                        self._preferences(), self.menu_context, self.collection)
        if decision is not None:
            return self._menu_decision(decision, s)
        if self.goal.key == 'collect_trade' and getattr(self, 'pending_trade_key', None):
            if self._preferences().get(self.pending_trade_key, {}).get('state') in ('locked', 'offered'):
                return self._select(scr, 1)
        if "CHANGE" in text and "MON" in text:
            return self._select(scr, 1)
        if "ABANDON" in text or "STOP LEARNING" in text:
            return self._select(scr, 0)
        if "DELETE" in text or "FORGET" in text or "LEARN" in text:
            slot = self._forgotten_slot(s, mem)
            return self._learn(s, slot) or self._select(scr, 0 if slot is not None else 1)
        return self._select(scr, 0)

    def _on_learn_move(self, s, scr, kind, mem):
        slot = self._forgotten_slot(s, mem)
        self.reason = "Choose which move to forget"
        return self._learn(s, slot) or (tap("b") if slot is None else self._select(scr, slot))

    @staticmethod
    def _forgotten_slot(s, mem):
        """The move the learner gives up for the new one, or None to keep its moves."""
        learner = min(mem[W_WHICH_POKEMON], max(0, len(s.party) - 1))
        return replacement_slot(s.party[learner], mem[W_MOVE_NUM]) if s.party else None

    def _on_prize(self, s, scr, kind, mem):
        return self._select(scr, 2) if self.goal.key == 'collect_prize' else tap('b')

    def _on_heal(self, s, scr, kind, mem):
        self.reason = "Restore the whole party at the Pokémon Center"
        return self._select(scr, 0)

    def _on_safari(self, s, scr, kind, mem):
        missing = SPECIES.get(s.enemy_species, {}).get('dex') not in s.owned
        targeted = self.collection.repeat_target(s.enemy_species, s.map, s, enemy_dvs(mem),
                                                 self.catch_rating(s), self.goal_watch) == s.enemy_species
        self.catch_watch.target_refused(s, hunt_label(self.collection.project, s.enemy_species),
                                        self.collection.refusal, self.collection.refusal_roll)
        if targeted and s.can_catch:
            self.catch_watch.target_kept(s)
        own_rule = s.enemy_shiny or missing
        if s.can_catch and (own_rule and self._reserve(s, s.enemy_species, mem)() or targeted
                            or useful_capture(s, s.enemy_species, s.enemy_level, keeps=self._keeps(s, s.enemy_species, mem))
                            or self.collection.takes_plain(s, s.enemy_species,
                                                           mem[W_SAFARI_STEPS] * 256 + mem[W_SAFARI_STEPS + 1])):
            self.reason = "Use Safari Balls in the Safari Zone"
            return tap("left") if scr.top_x != 1 else self._select(scr, 0)
        self.reason = ('Leave it, since the party and the open box are full' if not s.can_catch
                       else 'Leave it, since the PC is full and nothing in it may go' if own_rule
                       else 'Leave it, since the PC would not keep it')
        return tap('right') if scr.top_x != 13 else self._select(scr, 1)

    def _on_battle(self, s, scr, kind, mem):
        me, enemy = read_battler(mem, W_BATTLE_MON), read_battler(mem, W_ENEMY_MON)
        if s.in_battle == 1 and not s.enemy_shiny and SPECIES.get(enemy.species, {}).get('dex') in getattr(self.collection, 'closed_legendaries', ()):
            self.reason = 'This legendary return was already caught. Wait for the next walking milestone'
            return self._run(s) or self._fight(s, me, enemy)
        key = (s.enemy_species, s.enemy_level, enemy.max_hp)
        if key != self.battle_key:
            self._forget_battle()
            self.battle_key = key
        if self.last_kind not in ("battle", None):
            self.intent = None
            self.turns += 1
        if self.intent and self.intent.kind == "fight" and not me.pp[self.intent.index]:
            self.intent = None
        if self.intent is None:
            if self.fleeing:
                # The battle menu came back after a stance run, so the escape failed.
                self.fleeing = False
                self.flee_tries += 1
                self.flees['failures'] += 1
            self._choose_turn(s, me, enemy, mem)
        self.mode = f"battle: {self.intent.kind}"
        self.reason = self.intent.reason
        return self._battle_shortcut(s, me, enemy)

    def _choose_turn(self, s, me, enemy, mem):
        project = self.collection.project
        repeat = self.collection.repeat_target(enemy.species, s.map, s, enemy_dvs(mem),
                                               self.catch_rating(s), self.goal_watch)
        decide = partial(choose_battle, s, me, enemy, self._active(s, mem), self.used_status,
                         self.turns - self.last_switch_turn >= 3,
                         required_move={'catch_cut': 15, 'catch_surf': 57, 'catch_strength': 70}.get(self.goal.key),
                         collect_missing=True,
                         capture_species=project['species'] if legendary_project(project) else None,
                         repeat_species=repeat,
                         training_index=self.collection.trainee(s, project) if project and project['method'] == 'train' else None,
                         kind=getattr(self.goal, 'kind', STORY), flee_tries=self.flee_tries,
                         keeps=self._keeps(s, enemy.species, mem), reserve=self._reserve(s, enemy.species, mem),
                         pick=mem[W_PLAYER_SELECTED_MOVE],
                         prized=bool(self.collection.met) or self.collection.woke(enemy.species, s.map),
                         sought=bool(project) and project.get('species') == enemy.species
                         and kinds.rules(project['method']).own_balls)
        self.intent = decide(catch_attempts=self.catch_attempts)
        # The ball limit alone gave the catch up when the same battle with no ball thrown would still try.
        probe = decide(catch_attempts=0) if self.catch_attempts and not self.intent.catch else None
        limit = probe is not None and probe.catch and probe.kind != 'run'
        self.catch_watch.decided(s, self.intent, hunt_label(project, enemy.species),
                                 self.collection.refusal, kept=repeat == enemy.species, limit=limit,
                                 roll=self.collection.refusal_roll, species=enemy.species)
        self.intent_since = s.frame
        if self.intent.defer:
            self.collection.defer(s, enemy.species)
            if (project and project.get('species') == enemy.species and not project.get('request')
                    and kinds.rules(project['method']).own_balls):
                self.collection.abandon('Leave a catch nobody here can weaken for a new move, member or ball',
                                        stand_down=False)

    @staticmethod
    def _active(s, mem):
        return min(mem[W_PLAYER_MON_NUMBER], max(0, len(s.party) - 1))

    def _close_menu(self, s, scr, kind, mem):
        """Core shortcuts open these menus themselves, so one left open is only closed."""
        return tap("b")

    def _on_party(self, s, scr, kind, mem):
        if s.in_battle:
            return self._replace_fainted(s, scr, mem)
        project = self.collection.project
        if self.goal.key != 'collect_trade' or not project or s.map != project['map'] or self.intent is not None:
            return tap("b")
        from ..trade.preferences import identity
        partner = self.collection.trade_candidate(s, project)
        target = partner.get('party_index') if partner else None
        if target is None:
            return tap('b')
        actions = self._select(scr, target)
        if actions[0].button == 'a':
            self.pending_trade_key = identity(asdict(s.party[target]))
        return actions

    def _replace_fainted(self, s, scr, mem):
        foe, active = read_battler(mem, W_ENEMY_MON), self._active(s, mem)
        alive = [(hurts(p, foe), p.hp, i) for i, p in enumerate(s.party) if p.hp and i != active]
        if not alive and s.party and s.party[active].hp:
            # The last partner standing cannot switch to itself. The game answers
            # "is already out!" and reopens this menu, so close it and fight on.
            self.reason = "No other partner can battle, so keep fighting"
            self.intent = None
            return tap("b")
        target = max(alive)[2] if alive else active
        actions = self._start_shortcut(s, SwitchPokemon(target), ('switch', target, self.battle_key, self.turns),
                                       'Replace the fainted active Pokémon')
        if actions:
            self.last_switch_turn = self.turns
            return actions
        # The game cannot leave a forced switch with B, so pick the partner by hand when Core declines.
        return self._select(scr, target)

    def _on_party_action(self, s, scr, kind, mem):
        """Only the forced switch of _replace_fainted reaches this menu, where SWITCH is the first entry."""
        return self._select(scr, 0) if s.in_battle else tap("b")

    def _on_shop(self, s, scr, kind, mem):
        self.menu_context = 'shop'
        self.intent = None
        return self._menu_decision(self.shop.step(s, self.goal.key, self.collection.project), s)

    def _on_elevator(self, s, scr, kind, mem):
        target = {"B4F": 2, "B2F": 1}.get(self.elevator_floor, 0)
        if scr.menu_index + scr.scroll == target:
            self.elevator_exit = True
        return self._select(scr, target, scroll=True)

    def _on_vending(self, s, scr, kind, mem):
        return self._select(scr, 0) if self.goal.key == "guard_drink" else tap("b")

    def _on_reading(self, s, scr, kind, mem):
        """Nothing the run wants is in these pages. A random A press while recovering opens one."""
        self.reason = 'Close the notice'
        return tap('b')

    def _on_list(self, s, scr, kind, mem):
        if self.goal.key != 'collect_fossil' or self.menu_context == 'shop':
            return tap("b")
        fossils = [item for item in ('DOME_FOSSIL', 'HELIX_FOSSIL', 'OLD_AMBER') if dict(s.items).get(ITEMS[item])]
        desired = self.collection.project.get('item') if self.collection.project else None
        return self._select(scr, fossils.index(desired) if desired in fossils else 0, scroll=True)

    def _on_pc(self, s, scr, kind, mem):
        self.menu_context = 'pc'
        return self._menu_decision(self.pc.step(s, scr, kind, self.goal.key, self.collection.project,
                                                self._preferences(), self.collection), s)

    def _on_dialogue(self, s, scr, kind, mem):
        text = ScreenText(scr.text.upper())
        if self.intent and self.intent.kind == "fight" and ("DISABLED" in text or "NO PP" in text):
            self.intent = None
        if self.detour.chatting or s.frame < self.closing_until and not s.in_battle:
            self.reason = 'Finish the chat'
            # The A that closes a short text can open it again.
            return tap('b', 6, 24)
        wanted = self.goal.key.startswith('collect_') and self.goal.key not in NOTHING_TO_ACCEPT
        # A text says nothing a person does not see, so the reason of the step that opened it stays.
        if wanted or self.collection.completed_champion and s.map in LEAGUE:
            return tap('a', 6, 24)
        accepting = scr.shop or any(row.strip("? ") == "HEAL" for row in scr.rows)
        return tap("a" if accepting or self.shop.selling or self.intent or s.in_battle or s.playtime_seconds == 0 or "EVOLV" in text or "WHAT?" in text else "b", 6, 24)

    def note_boss_loss(self, s):
        """Remember the best fighter level that lost to the boss the goal names, which raises its bar.

        The first rival fight in Oak's Lab is no loss. The game lets the player lose it, with no black out,
        and the story carries on."""
        if s.map == MAPS['OAKS_LAB']:
            return
        league.note_loss(BOSS_TABLE, self.losses, getattr(self.goal, 'key', None), s.map, s, power)

    def _nurse_in_reach(self, s):
        """Searches the map, so ask only when the answer counts."""
        return self.nav.distance_lookup((s.map, s.x, s.y), s.frame)(healing_goal(s).targets) is not None

    def _rest_in_reach(self, s, key):
        """Whether a hurt party can still heal before the boss goal ``key`` instead of training for it. The
        search costs most when it finds no way, so that answer is kept until the map changes."""
        if self.boss_gate.healing:
            return True
        if self.boss_gate.spent(key) or self.no_nurse == s.map:
            return False
        self.no_nurse = None if self._nurse_in_reach(s) else s.map
        return self.no_nurse is None

    def _boss_check(self, s, goal, in_league):
        verdict, rows = league.check(
            BOSS_TABLE, self, goal, fighters(s.party), lambda: not in_league and self._nurse_in_reach(s),
            where=s.map, inside=in_league, champion=league.won(BOSS_TABLE.league_row, s), center=s.map in CENTER_MAPS,
            treatment=lambda: league_treatment(s.party, s.items) is not None,
            # A step on the way to a leader, like the doors in Blaine's gym, is written under the leader's name.
            title=lambda: goal.title if league.challenges(BOSS_TABLE, goal)
            else f'Challenge {BOSS_TABLE.row(goal.key).name}',
            names=lambda: [mon.nick or f'#{mon.species}' for mon in s.party],
            rest=rest_first(s, getattr(goal, 'key', None), self.losses))
        self.heal.before_boss = verdict == boss.HEAL
        self.collection.activity_events.extend(rows)
        return verdict

    def north_of_victory_road(self, s):
        """Whether the run is inside Victory Road, or on the plateau or Route 23 with no route to the road's
        southern entrance through the gates open now. Most of Kanto is out of reach from there."""
        return s.map in VICTORY_MAPS or (s.map in (MAPS['INDIGO_PLATEAU'], MAPS['ROUTE_23'])
                                         and self.nav.open_route(s, VICTORY_SOUTH) is None)

    def _overworld(self, s, mem):
        """One step outside battles and menus. A part returns the actions it takes, or nothing when the next
        one goes on."""
        if movement_ignored(mem) is not None:
            return self._held(s)
        self.menu_context = None
        self.intent = None
        self.shop.leave_menu()
        self.heal.update(self, s)
        in_league = s.map in LEAGUE_ROOMS
        choice = self.choice
        if choice is None or choice.goal is not self.goal:
            choice = Ballot(self.goal, goal_candidate(self.goal, self.collection),
                            pinned=self.collection.asks() and goal_kind(self.goal.key) == 'collection')
        self.choice, self.committing = None, choice
        actions = self._offer_goals(s, choice, in_league)
        if actions:
            return actions
        self._run_goal(s, choice)
        return self._pursue(s, mem, choice.goal, in_league)

    def _held(self, s):
        """The game ignores the D-pad, so a scene, a trainer or a battle about to start moves the player."""
        # A scene can park a guard on the target tile, so nothing is planned or recorded against the goal.
        self.mode = 'held by the game'
        self.reason = 'The game is moving the player, so wait until it hands control back'
        self.progress_frame = s.frame
        return wait()

    def _offer_goals(self, s, choice, in_league):
        """Put every source's goal on the ballot, in this order. Returns the actions of an item used at once."""
        heal, _ = self.heal.offer(self, s)
        if heal is not None and not in_league and not ball_at_hand(s, choice.goal, self.nav):
            choice.offer(heal, choice.errand_candidate('heal', 'heal'), site='heal')
        self._offer_upgrade(s, choice)
        actions = self._treat_where_it_stands(s, in_league) or self._flash(s) or self._spend_vitamins(s)
        if actions:
            return actions
        self._offer_supplies(s, choice, in_league)
        actions = self._treat_before_walk(s) or self._teach_hm(s, choice, in_league)
        if actions:
            return actions
        _, actions = self._tm_development(s, choice.goal, in_league, choice)
        if actions:
            return actions
        if choice.goal.key == "thunder" and not event_set(s.event_flags, "EVENT_2ND_LOCK_OPENED"):
            choice.offer(self._trash_goal(s), choice.errand_candidate('trash', 'trash'), site='trash')
        self._offer_collection(s, choice, in_league)
        self._offer_pickup(s, choice, in_league)
        self._offer_passage(s, choice)
        actions = self._ride_lift(s, choice)
        if actions:
            return actions
        if choice.goal.key == 'champion' and s.map == MAPS['CHAMPIONS_ROOM']:
            # The game walks the new Champion on to the Hall of Fame.
            from .progression import at
            ceremony = at('collect_ceremony', 'Enter the Hall of Fame', 'Finish the Champion ceremony', 'HALL_OF_FAME', 4, 6)
            choice.offer(ceremony, goal_candidate(ceremony, self.collection, 'ceremony'), site='ceremony')
        return None

    def _offer_upgrade(self, s, choice):
        swap = choice.errand_candidate('party_upgrade', 'party')
        # A box change waiting for this PC visit goes first, or the two trade places at the Center's door.
        if (not s.box_full and not self._box_change_due(s) and not self.heal.latched and not choice.owns_party
                and choice.wins(swap)
                and 'Pokecenter' in WORLD.get(s.map, {}).get('name', '') and WORLD[s.map]['width'] == 14):
            weakest = reserve_to_deposit(s)
            if weakest is not None:
                p = s.party[weakest]
                upgrades = [(potential(sid, s.party) + level * 10, sid) for sid, level in s.boxed_pokemon
                            if level >= max(mon.level for mon in s.party) * 0.5
                            and not any(mon.species == sid for mon in s.party)]
                if upgrades and max(upgrades)[0] > potential(p.species, [mon for i, mon in enumerate(s.party) if i != weakest]) + p.level * 10 + 80:
                    choice.offer(Goal('party_upgrade', 'Bring a stronger reserve onto the team',
                                      'Swap an underused reserve for a useful Pokémon already in storage',
                                      ((s.map, 13, 4),), 'up', True), swap, site='upgrade',
                                 commit=partial(self._start_swap, max(upgrades)[1], s.map))

    def _treat_where_it_stands(self, s, in_league):
        if in_league:
            found = league_treatment(s.party, s.items)
            if found is not None:
                target, item, move = found
                actions = self._use_item(s, item, target, move=move)
                if actions:
                    return actions
        for target, mon in enumerate(s.party):
            cure = field_cure(s.items, mon, league=in_league)
            actions = cure is not None and self._use_item(s, cure, target, "Cure a status in the field")
            if actions:
                return actions
        return None

    def _spend_vitamins(self, s):
        """The bag holds 20 kinds of item, so one near that cannot take new ones, Poké Balls included."""
        kept = self.kept_forms(s) if len(s.items) >= 18 else range(6)
        candidates = [i for i, p in enumerate(s.party) if p.level < 100 and i not in kept]
        if not candidates:
            return None
        parent = (self.collection.project or {}).get('parent')
        target = next((i for i in candidates if s.party[i].species == parent),
                      max(candidates, key=lambda i: s.party[i].level))
        for item, qty in s.items:
            signature = (item, qty, s.party[target].species, s.party[target].level)
            if item in VITAMINS and signature not in self.supply_attempts:
                self.supply_attempts.add(signature)
                actions = self._use_item(s, item, target)
                if actions:
                    return actions
        return None

    def _offer_supplies(self, s, choice, in_league):
        if sights.carries(self.collection.project):
            return
        goal = choice.goal
        supplies = self.shop.plan(s, goal, self.collection.project, requested_goal=self.goal.key,
                                  healing=self.heal.latched, in_league=in_league,
                                  has_pokedex=self.completed.get('pokedex', False),
                                  completed_champion=self.collection.completed_champion,
                                  reach=partial(self.nav.open_target, s))
        if supplies.goal is not goal:
            choice.offer(supplies.goal, choice.errand_candidate(supplies.goal.key, 'supplies'), site='supplies',
                         commit=partial(self._commit_supplies, supplies) if supplies.prepared or supplies.abandon
                         else None)
        else:
            # The supplies are ready, or a hunt cannot pay for its balls.
            self._commit_supplies(supplies)

    def _treat_before_walk(self, s):
        """Medicine is useful when no known route to a center can be followed."""
        if self.heal.latched:
            for target, mon in enumerate(s.party):
                index = healing_item(s.items, mon)
                if index is not None and (mon.status & 8 or mon.hp < mon.max_hp * 0.25):
                    actions = self._use_item(s, s.items[index][0], target, "Treat the party before walking farther")
                    if actions:
                        return actions
        return None

    def _teach_hm(self, s, choice, in_league):
        if not self.heal.latched and not in_league:
            upgrade = self._hm_option(s)
            if upgrade:
                _, target, item, move, _ = upgrade
                mon = s.party[target]
                attempt = ('hm', item, target, individual(mon))
                teach = Goal('teach_battle', f'Teach {move_name(move)}',
                             f'Improve {mon.nick or mon.name} using an owned HM')
                # Each teach is tried once for a party member and its moves.
                candidate = self.teach_candidate(choice, upgrade)
                if attempt not in self.supply_attempts and choice.wins(candidate):
                    self.supply_attempts.add(attempt)
                    actions = self._use_item(s, item, target, teach.reason)
                    if actions:
                        self.goal = choice.offer(teach, candidate, site='teach')
                        self.reason = teach.reason
                        return actions
        return None

    def _offer_collection(self, s, choice, in_league):
        goal = choice.goal
        if not self.heal.latched and not in_league and not choice.errand:
            # The pick already weighed its projects against the goal it is handed, so it is taken as it is.
            picked = self.collection.pick(s, self.nav, self.rng, goal)
            if picked:
                collection_goal, inner, start = picked
                collection_kind = goal_kind(collection_goal.key)
                candidate = (choice.errand_candidate(collection_goal.key, collection_kind) if collection_kind in ERRANDS
                             else goal_candidate(collection_goal, self.collection, 'collection', inner))
                behind = goal if choice.kind not in ('collection', 'plan') else None
                choice.offer(collection_goal, candidate, site='collection',
                             commit=partial(self._commit_pick, start, behind),
                             pinned=self.collection.asks(inner))

    def _offer_pickup(self, s, choice, in_league):
        goal = choice.goal
        # A legendary or a marathon under way loses its run when it leaves, so no pickup cuts into one.
        committed = legendary_project(self.collection.project) or (self.collection.project or {}).get('method') == 'marathon'
        pickup_errand = choice.errand_candidate('collect_pickup', 'pickup')
        if not self.heal.latched and not in_league and not committed and choice.wins(pickup_errand):
            picked = self.pickups.pick(s, self.nav, goal, self.clock)
            if picked:
                pickup, start = picked
                choice.offer(pickup, pickup_errand, site='pickup_new',
                             commit=partial(self._commit_pick, start, goal))

    def _offer_passage(self, s, choice):
        """A plan made north of Victory Road cannot reach most of Kanto, so the passage replaces it."""
        if choice.goal.key == 'collect_plan' and self.north_of_victory_road(s):
            choice.offer(Goal('collect_passage', 'Return to Kanto for another expedition',
                              'Solve the remaining passage puzzles and leave through the southern entrance',
                              VICTORY_SOUTH),
                         choice.errand_candidate('collect_passage', 'passage'), site='passage')

    def _ride_lift(self, s, choice):
        if s.map not in LIFTS:
            self.elevator_exit = False
            return None
        rocket_lift = s.map == MAPS["ROCKET_HIDEOUT_ELEVATOR"]
        if self.elevator_exit:
            self.mode = "leaving the elevator"
            door, way_out = (2, "up") if rocket_lift else (1, "down")
            return tap("left" if s.x > door else "right" if rocket_lift and s.x < door else way_out, 8, 12)
        self.elevator_floor = ("B4F" if choice.goal.key == "hideout_elevator"
                               else self.nav.hideout_lift_floor() if rocket_lift else "B1F")
        choice.offer(Goal("hideout_elevator", "Use the Rocket Hideout elevator",
                          f"Select {self.elevator_floor} and leave the lift",
                          ((s.map, 1, 2) if rocket_lift else (s.map, 3, 1),), "up", True),
                     choice.errand_candidate('hideout_elevator', 'passage'), site='elevator')
        return None

    def _run_goal(self, s, choice):
        goal = choice.goal
        self.goal = goal
        if choice.errand:
            self.trip.start(goal, choice.running)
        else:
            self.trip.end()
        self.goal_offer = choice.running
        self.decided = True
        choice.commit()
        self.committing = None
        self.pipeline_pick = choice.decision.record()
        if self.next_goal and self.next_goal['id'] == goal.key:
            ahead = next((row['title'] for row in self.journey if not row['done']), None)
            self.next_goal = ahead and {'id': 'milestone', 'title': ahead}
        self.reason = goal.reason
        if self.progress_goal != goal.key or self.progress_targets != frozenset(goal.targets):
            # A goal that keeps its key but moves its targets starts over too, as the Fighting Dojo gift does
            # after the Karate Master.
            self.progress_goal = goal.key
            self.progress_targets = frozenset(goal.targets)
            self.progress_frame = s.frame
            self.goal_distance = None

    def _pursue(self, s, mem, goal, in_league):
        pos = (s.map, s.x, s.y)
        if goal.key == 'collect_plan':
            return self._wander(s, pos)
        actions = self._after_champion(s, goal)
        if actions:
            return actions
        if s.frame < self.recovery_until:
            return self._recovery_step(s)
        project = self.collection.project
        actions = (self._follow_project(s, mem, goal, project, pos) or self._teach_field_move(s, goal)
                   or self._lead_fight(s, goal, in_league) or self._repel(s, mem, goal) or self._lead_training(s, goal)
                   or self._slow_current(s, mem, goal))
        if actions:
            return actions
        if s.map in VICTORY_MAPS:
            actions = self._victory_road(s, mem, goal, pos)
            if actions:
                return actions
            goal = self._victory_detour(s, goal, pos)
        goal = followed(goal, self.nav)
        if pos in goal.targets:
            return self._arrived(s, mem, goal, project, pos)
        return self._walk(s, mem, goal, pos)

    def _wander(self, s, pos):
        self.mode = 'exploring between expeditions'
        self.watch.expected = None
        options = [(dr, target) for dr, target in self.nav.neighbors(pos, s.frame)
                   if target[0] not in LEAGUE]
        if not options:
            return wait()
        direction = min(options, key=lambda option: self.nav.visits.get(option[1], 0))[0]
        return self.nav.press(pos, direction, s.frame, self.mem)

    def _after_champion(self, s, goal):
        if goal.key == 'collect_ceremony' and s.map == MAPS['CHAMPIONS_ROOM']:
            self.mode = "continuing after the Champion"
            self.reason = "Finish the Hall of Fame ceremony and continue the saved adventure"
            # The game walks the new Champion to the Hall of Fame. A walk with no route would stand the project
            # down.
            return tap('a', 6, 24)
        elif goal.key == "champion":
            self.mode = "continuing after the Champion"
            self.reason = "Finish the Hall of Fame ceremony and continue the saved adventure"
            if s.map in LEAGUE:
                return tap('a',6,24)
            else:
                self.reason = 'Look around until the next trip is ready'
                return self._recovery_step(s)
        return None

    def _follow_project(self, s, mem, goal, project, pos):
        if not project:
            return None
        if goal.key == 'collect_evolve':
            target = self.collection.trainee(s, project)
            if target is not None:
                return self._use_item(s, ITEMS[project['evolution']['requirement']], target) or tap('b')
        elif goal.key == 'collect_train':
            target = self.collection.trainee(s, project)
            if target and s.party[target].hp:
                return self._reorder(s, target, 'Train a partner toward level 100')
        elif goal.key == 'collect_hunt' and pos in goal.targets and project['method'] == 'fish':
            direction = goal.facing_at(pos)
            if mem[W_FACING] != FACING[direction]:
                return tap(direction, 4, 12)
            return self._use_item(s, ITEMS[project['rod']]) or tap('b')
        return None

    def _teach_field_move(self, s, goal):
        if goal.key in ("teach_cut", "teach_surf", "teach_strength"):
            hm, move = {"teach_cut": ("HM01", 15), "teach_surf": ("HM03", 57),
                        "teach_strength": ("HM04", 70)}[goal.key]
            candidates = [i for i, p in enumerate(s.party) if move in SPECIES.get(p.species, {}).get("hms", [])
                          and (0 in p.moves or replacement_slot(p, move) is not None)]
            if candidates:
                # The best fighter learns a field move only when no other member can.
                ace = ace_slot(s.party, lambda move: MOVES.get(move, {}).get('power'))
                target = max(candidates, key=lambda i: (i != ace, s.party[i].level))
                action = self._use_item(s, ITEMS[hm], target)
                if action:
                    return action
            self.reason = "Explore for a partner that can learn the required field move"
            return self._recover(s)
        if goal.key in ('teach_flash', 'teach_fly'):
            hm, target = (('HM05', flash_learner(s.party)) if goal.key == 'teach_flash'
                          else ('HM02', fly_learner(s.party)))
            action = target is not None and self._use_item(s, ITEMS[hm], target)
            if action:
                return action
            self.reason = f'Teach {MOVES[HM_ITEM_MOVES[ITEMS[hm]]]["name"].title()} once the HM can be used'
            return self._recover(s)
        return None

    def _lead_fight(self, s, goal, in_league):
        if (WORLD.get(s.map, {}).get('name', '').endswith('Gym') or in_league) and not goal.key.startswith(('heal', 'restock', 'collect_', 'train_', 'catch_', 'party_', 'teach_')):
            target = self.readiness.get('lead', 0)
            if target and target < len(s.party) and s.party[target].hp:
                return self._reorder(s, target, 'Lead with the best available matchup')
        elif legendary_project(self.collection.project) and goal.key == 'collect_static':
            target = lead_slot(s.party, power)
            if target:
                return self._reorder(s, target, 'Lead the legendary expedition with a strong partner')
        return None

    def _repel(self, s, mem, goal):
        if (legendary_project(self.collection.project) and goal.key == 'collect_static'
                and WORLD.get(s.map, {}).get('symbol', '').startswith('CERULEAN_CAVE')
                and not mem[W_REPEL_STEPS]):
            repel = next((ITEMS[name] for name in ('MAX_REPEL', 'SUPER_REPEL', 'REPEL')
                          if dict(s.items).get(ITEMS[name])), None)
            if repel is not None:
                action = self._use_item(s, repel)
                if action:
                    return action
        return None

    def _lead_training(self, s, goal):
        """Put the member first who is trained, or the best fighter where the goal asks for one."""
        if goal.best_leads:
            target = lead_slot(s.party, power, LEAD_PP)
            if target:
                return self._reorder(s, target, 'Lead with the best fighter while its level is trained')
        elif not goal.key.startswith(("collect_", "party_collection", "party_league")) and (goal.key == "train_league_partner" or self.detour.development_index is not None and self.detour.developing):
            target = league.partner(s.party, BOSS_TABLE.partner) if goal.key == 'train_league_partner' else self.detour.development_index
            if target:
                return self._reorder(s, target, "Give the partner the lead position while training")
        return None

    def _push_boulder(self, s, mem, direction, purpose, mode, reason):
        """Press one push of a boulder plan, with Strength first."""
        if not mem[W_STATUS_FLAGS1] & (1 << BIT_STRENGTH_ACTIVE):
            target = next((i for i, p in enumerate(s.party) if 70 in p.moves), None)
            actions = self._field(s, 'STRENGTH', target, purpose)
            if actions:
                return actions
        self.mode = mode
        self.reason = reason
        self.progress_frame = s.frame
        return self._push(s, mem, direction)

    def _slow_current(self, s, mem, goal):
        if goal.key == 'collect_seafoam_current' and s.map == MAPS['SEAFOAM_ISLANDS_B3F']:
            task = seafoam_current_task(s, self.nav)
            direction = self.boulders.route(s, self.nav, task) if task else None
            if direction:
                return self._push_boulder(s, mem, direction, 'Use Strength to slow the Seafoam current',
                                          'moving a boulder to slow the current',
                                          'Clear space and push the designated boulders into both holes')
        return None

    def _victory_road(self, s, mem, goal, pos):
        """A step through Victory Road's gates and boulders, or nothing when the walk goes on by itself."""
        # A route through gates open now goes before one that assumes another floor's puzzle gets solved.
        direction = self.nav.open_route(s, goal.targets)
        if direction is not None:
            return self._move(s, mem, direction)
        if pos in goal.targets:
            return None
        push = partial(self._push_boulder, s, mem, purpose='Use Strength to move the boulder',
                       mode="moving a boulder onto the switch",
                       reason="Push the boulder where there is still room to walk around it")
        # Any loose boulder can go on any open switch.
        _, direction = self.boulders.switch_push(s, self.nav)
        if direction:
            return push(direction)
        # In order, since the nearer east ladder undoes the lower switch detour.
        for target in victory_ladders(s, goal):
            direction = self.nav.open_route(s, (target,))
            if direction is not None:
                return self._move(s, mem, direction)
        if goal.targets:
            # In the third floor's east corridor, entered from the Plateau, a loose boulder walls off every
            # ladder that leads on.
            _, direction = self.boulders.exit_push(s, self.nav, goal.targets)
            if direction:
                return push(direction)
        return None

    def _victory_detour(self, s, goal, pos):
        """The goal, or the ladder or the hole that leads to the puzzle in its way."""
        if pos in goal.targets:
            return goal
        upper_ladder = ((MAPS["VICTORY_ROAD_3F"], 23, 7),)
        # Reentry can strand the party beyond the lower switch.
        upper_detour = (open_switches(s) and s.map == MAPS["VICTORY_ROAD_2F"]
                        and not event_set(s.event_flags, 'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2')
                        and self.nav.route(pos, goal.targets, s.frame) is None
                        and self.nav.route(pos, upper_ladder, s.frame) is not None)
        if s.map == MAPS["VICTORY_ROAD_2F"] and (ready_to_climb(s) or upper_detour):
            return Goal("victory_ascent", "Reach the upper boulder puzzle", "Climb to the third floor", upper_ladder)
        if s.map == MAPS["VICTORY_ROAD_3F"] and ready_to_drop(s):
            return Goal("victory_drop", "Follow the boulder downstairs", "Drop through the hole to reach the final switch", ((MAPS["VICTORY_ROAD_2F"], 22, 16),))
        return goal

    def _arrived(self, s, mem, goal, project, pos):
        if legendary_project(project) and goal.key == 'collect_static' and (
                not s.can_catch or not dict(s.items).get(ITEMS['MASTER_BALL'])
                and dict(s.items).get(ITEMS['ULTRA_BALL'], 0) < 5):
            self.collection.abandon('Prepare capture supplies and storage before starting the legendary battle')
            self.goal = Goal('collect_plan', 'Prepare another expedition', 'Make room and restock before returning')
            return wait()
        if goal.key == "snorlax" or goal.key == 'collect_static' and snorlax_project(project):
            action = self._play_flute(s, project)
            if action:
                return action
        if goal.interact:
            return self._interact(s, mem, goal, pos)
        if goal.key.startswith(("train_", "catch_", "collect_hunt", "collect_train")):
            self.mode = ("hunting a field-move partner with no ball and no way to buy one"
                         if no_ball_for_partner(s, goal) else "training")
            options = [(dr, q) for dr, q in self.nav.neighbors(pos, s.frame) if q in goal.targets]
            direction = (self.rng.choice(options)[0] if options
                         else self.nav.explore(pos, s.frame, self.rng, goal.targets))
            return self._move(s, mem, direction)
        return wait()

    def _play_flute(self, s, project):
        """Wake Snorlax, or wait for the project's end once it left. No project is judged while the flute plays."""
        if project and event_set(s.event_flags, project['flag']):
            return wait()
        if project and not can_wake(s):
            self.collection.abandon('Prepare balls and storage before Snorlax is woken')
            self.goal = Goal('collect_plan', 'Prepare another expedition', 'Make room and restock before returning')
            return wait()
        return self._use_item(s, ITEMS["POKE_FLUTE"])

    def _interact(self, s, mem, goal, pos):
        self.mode = "interacting"
        if s.frame - self.progress_frame > 1200:
            return self._recover(s)
        facing = goal.facing_at(pos)
        if mem[W_FACING] != FACING[facing]:
            return tap(facing, 4, 12)
        if goal.key == "surge_switches":
            self.trash_pending = self.trash_target
        return tap("a")

    def _walk(self, s, mem, goal, pos):
        actions = self._side_trip(s, mem, goal)
        if actions:
            return actions
        waiting = self.no_route_waiting(goal)
        direction, actions = (None, None) if waiting else self._route(s, mem, goal, pos)
        if actions:
            return actions
        self.mode = "following objective"
        self._note_progress(s, goal)
        if direction is None and goal.targets and not waiting and s.map not in MANSION_MAPS | VICTORY_MAPS:
            # The puzzle floors keep their own planners, which wait on switches a route search cannot see.
            return self._ball_in_the_way(s, mem, goal) or self._no_route(s, goal)
        if direction is None:
            self.mode = "exploring obstacle"
            self.reason = "The way is blocked, so look for another one"
            direction = self.nav.explore(pos, s.frame, self.rng, goal.targets)
            # The run flees every battle while it holds the heal goal, so without a route it could neither
            # heal nor black out, and a blackout is itself the way back to a Center.
        if s.frame - self.progress_frame > 2400:
            return self._recover(s)
        return self._move(s, mem, direction)

    def _hurried(self):
        """Whether the project under way keeps its own clock, so nothing slows its walk."""
        project = self.collection.project
        return kinds.rules((project or {}).get('method')).own_clock or legendary_project(project)

    def _side_trip(self, s, mem, goal):
        if goal.key in ("heal", "restock", "buy_tm", "fetch_tm"):
            return None
        social = None if goal.key.startswith(("collect_", "party_collection", "party_league")) else self.detour.act(self, s, mem, goal)
        if social:
            return social
        return None if goal.key in ('collect_pickup', 'collect_sight') or self._hurried() else self.detour.chat(self, s, mem)

    def _route(self, s, mem, goal, pos):
        """(The direction of the next step or None, the actions of a statue switch or a flight instead)."""
        if s.map in MANSION_MAPS:
            direction = self.mansion.route(s, goal.targets, self.nav)
            if direction == "switch":
                self.mode = "using the statue switch"
                return None, tap("up", 4, 12) if mem[W_FACING] != FACING["up"] else tap("a")
            return direction, None
        curiosity = 0 if goal.key in ("heal", "restock", "buy_tm", "fetch_tm", "collect_pickup", "collect_hunt",
                                      "collect_trainer") or self._hurried() else EXPLORATION_CHANCE
        # The route search assumes Victory Road's switches get solved on the way, while the run inside follows
        # only open gates, so from Route 23 a target past an unsolved switch would send it in and out forever.
        direction = (self.nav.open_route(s, goal.targets)
                     if s.map == MAPS['ROUTE_23'] and goal.targets else None)
        if direction is None:
            flight = self._fly(s, goal)
            if flight:
                return None, flight
            direction = self.nav.guided(pos, goal.targets, s.frame, self.rng, curiosity) if goal.targets else None
        return direction, None

    def _note_progress(self, s, goal):
        """Restart the progress clocks when the path to the goal is the shortest so far."""
        path = self.mansion.path if s.map in MANSION_MAPS else self.nav.path
        if not path:
            return
        project, remaining = self.collection.project, len(path)
        training.route_progress(project, goal.key, path[-1][2], remaining)
        if goal.key == 'heal':
            self.heal.center = path[-1][2]
        expedition = project and (legendary_project(project) or project.get('event_return')
                                  or project.get('method') == 'fossil')
        if expedition and goal.key.startswith('collect_') and remaining < project.get('closest_distance', float('inf')):
            project['closest_distance'] = remaining
            self.collection.idle_frames = 0
        if self.goal_distance is None or remaining < self.goal_distance:
            self.goal_distance = remaining
            self.progress_frame = s.frame

    def _move(self, s, mem, direction):
        pos = (s.map, s.x, s.y)
        dx, dy = DIRS[direction]
        world = WORLD.get(s.map, {})
        tree = self.nav._tile(world, s.x + dx, s.y + dy) if world else None
        live_tile = mem[W_TILEMAP + (9 + dy * 2) * 20 + 8 + dx * 2]
        if world.get("name", "").startswith("SilphCo") and live_tile in (0x18, 0x24, 0x5E):
            if any(item == ITEMS["CARD_KEY"] and qty for item, qty in s.items):
                self.mode = "unlocking a door"
                return tap(direction, 4, 12) if mem[W_FACING] != FACING[direction] else tap("a")
        if self.nav.can_surf and world.get("tileset") in WATER_TILESETS and tree in WATER_TILES and mem[W_WALK_BIKE_SURF_STATE] != 2:
            here = mem[W_TILEMAP + 9 * 20 + 8]
            ts = world["tileset"]
            if (live_tile not in WATER_TILES
                    or (ts, here, live_tile) in PAIR_COLLISIONS
                    or (ts, live_tile, here) in PAIR_COLLISIONS):
                self.nav.blocked[(pos, direction)] = s.frame + 600
                self.nav.path.clear()
                self.reason = "Look for a shore the water can be entered from"
                return wait()
            if mem[W_FACING] != FACING[direction]:
                return tap(direction, 4, 12)
            target = next(i for i, p in enumerate(s.party) if 57 in p.moves)
            return (self._field(s, 'SURF', target, 'Use Surf to cross the water', direction,
                                'Surf was rejected at this shoreline')
                    or self._avoid(s, direction, 'Find another shoreline after Surf was refused'))
        if self.nav.can_cut and ((world.get("tileset") == "OVERWORLD" and tree == 0x3D)
                                 or (world.get("tileset") == "GYM" and tree == 0x50)):
            # Read the visible tile so a tree removed on this visit is not cut repeatedly.
            live_tile = mem[W_TILEMAP + (9 + dy * 2) * 20 + 8 + dx * 2]
            if live_tile == tree:
                if mem[W_FACING] != FACING[direction]:
                    return tap(direction, 4, 12)
                target = next(i for i, p in enumerate(s.party) if 15 in p.moves)
                return (self._field(s, 'CUT', target, 'Use Cut to open the route', direction,
                                    'Cut did not clear the tree')
                        or self._avoid(s, direction, 'Find another way around the tree after Cut was refused'))
        state = mem[W_WALK_BIKE_SURF_STATE]
        if (state == 0 and any(item == ITEMS['BICYCLE'] and qty for item, qty in s.items)
                and rideable(s.map) and ride_ahead(self.nav.path) >= MOUNT_STEPS):
            actions = self._use_item(s, ITEMS['BICYCLE'], purpose='Ride the Bicycle for the walk ahead')
            if actions:
                return actions
        self.watch.begin('move', f'Move {direction} or cross into the next area', s, pos)
        return self.nav.press(pos, direction, s.frame, mem, *(riding_press(s.map) if state == 1 else ()))

    def _push(self, s, mem, direction):
        """Press one step of a boulder plan, on foot, since on the Bicycle this press covers two squares."""
        if mem[W_WALK_BIKE_SURF_STATE] == 1:
            actions = self._use_item(s, ITEMS['BICYCLE'], purpose='Get off the Bicycle to push the boulder')
            if actions:
                return actions
        return tap(direction, 16, 16)

    def _trash_goal(self, snapshot):
        opened = event_set(snapshot.event_flags, "EVENT_1ST_LOCK_OPENED")
        if self.trash_pending is not None:
            last = self.trash_pending
            self.trash_pending = None
            if opened:
                self.trash_first = last
            elif self.trash_first is not None:
                self.trash_first = None
                self.trash_checked.clear()
            else:
                self.trash_checked.add(last)
        cans = [(1 + 2 * (i // 3), 7 + 2 * (i % 3)) for i in range(15)]
        if opened and self.trash_first is not None:
            x, y = cans[self.trash_first]
            options = [i for i, (tx, ty) in enumerate(cans) if abs(tx - x) + abs(ty - y) == 2]
        else:
            options = [i for i in range(15) if i not in self.trash_checked]
        if not options:
            self.trash_checked.clear()
            options = list(range(15))
        if getattr(self, "trash_target", None) not in options:
            self.trash_target = self.rng.choice(options)
        x, y = cans[self.trash_target]
        approaches = tuple((MAPS["VERMILION_GYM"], x - dx, y - dy, dr) for dr, (dx, dy) in DIRS.items())
        return Goal("surge_switches", "Open the gym’s electric barriers",
                    "Search the trash cans, then try a neighboring can when the first switch opens",
                    tuple(p[:3] for p in approaches), "up", True, approaches=approaches)

    def _menu_decision(self, decision, s):
        if decision.reason is not None:
            self.reason = decision.reason
        if decision.supplies_prepared and self.collection.project:
            self.collection.project['supplies_prepared'] = True
        if decision.request:
            return self._request(s, decision.request, decision.reason or self.reason) or decision.actions
        return decision.actions

    def _request(self, s, request, purpose):
        """Run a mart or PC request from a menu controller as a Core shortcut."""
        operation, *args = request
        if operation == 'buy':
            machine, key = BuyItem(*args), ('buy', s.map, args[0])
        elif operation == 'sell':
            machine, key = SellItem(*args), ('sell', s.map, args[0])
        elif operation == 'deposit':
            machine, key = DepositPokemon(*args), ('deposit', individual(s.party[args[0]]))
        elif operation == 'deposit_item':
            machine, key = DepositItem(*args), ('deposit_item', *args)
        elif operation == 'withdraw':
            machine, key = WithdrawPokemon(*args), ('withdraw', s.active_box, *args, len(s.party))
        elif operation == 'change_box':
            machine, key = ChangeBox(*args), ('change_box', *args)
        elif operation == 'release':
            machine, key = ReleasePokemon(*args, allow_release=True), ('release', s.active_box, *args)
            self.release_start = (s.active_box, self._box_count(s))
            self.released_note = self.release_note if self._release_target(s) == (s.active_box, *args) else None
        else:
            raise ValueError(f'Unsupported menu request: {operation}')
        return self._start_shortcut(s, machine, key, purpose)

    def _preferences(self):
        return self.trade_preferences() if hasattr(self, 'trade_preferences') else {}

    def _release_target(self, snapshot):
        # A release that just failed waits for its retry time. Without the stack pointer a nickname can stop the
        # PC list short of a slot, so that slot waits too.
        self.pc.avoid = frozenset(key[1:] for key, until in self.shortcut.failures.items()
                                  if key[0] == 'release' and until > self.clock) | guarded(snapshot, self.sp)
        self.pc.partners = frozenset(self.trade_partners()) if hasattr(self, 'trade_partners') else frozenset()
        target = self.release_choice(snapshot, self.pc.avoid, self._preferences())
        self.release_note, self.pc_deadlock = release_note()
        return target

    def release_choice(self, snapshot, avoid, preferences):
        """The (box, position) of the Pokémon this game lets go next, outside the slots ``avoid``. It changes nothing
        here, so a trade that makes room asks it too (runtime.preparation)."""
        partners = frozenset(self.trade_partners()) if hasattr(self, 'trade_partners') else frozenset()
        return self.pc.release_target(snapshot, self.collection.project, preferences, self.collection, avoid,
                                      partners, *self.release_inputs(), team=self.pc.team, last=self.last_rated)

    def pc_rated(self, snapshot, marks=frozenset(), extra=()):
        """Every Pokémon scored as the next release scores it. Extra League reward ``marks`` rate a gift before
        it is delivered, and ``extra`` rows an incoming Pokémon."""
        partners = frozenset(self.trade_partners()) if hasattr(self, 'trade_partners') else frozenset()
        rewards, requested = self.release_inputs()
        self.last_rated = self.pc.rated(snapshot, self.collection.project, self._preferences(), self.collection, partners,
                                        frozenset(rewards) | marks, requested, extra, self.pc.team, self.last_rated)
        return self.last_rated

    def presents(self, rated):
        return presents.offered(self.collection, rated)

    def catch_rating(self, snapshot):
        """pc_rated for a wild copy. The turns of a battle share each answer, since they change nothing it reads."""
        party = tuple((mon.species, mon.level, mon.dvs, mon.trainer_id) for mon in snapshot.party)
        held = (party, snapshot.stored_pokemon, snapshot.stored_details, snapshot.owned, self.collection.project_key)

        def rated(extra):
            if self.caught_rated is None or self.caught_rated[0] != held:
                self.caught_rated = held, []
            kept = self.caught_rated[1]
            found = next((rows for asked, rows in kept if asked == extra), None)
            if found is None:
                found = self.pc_rated(snapshot, extra=extra)
                kept[:] = [*kept[-2:], (extra, found)]
            return found
        return rated

    def _keeps(self, snapshot, species, mem):
        """Rating the PC is slow, so a catch rule calls this only when it needs the answer."""
        return lambda: improves(snapshot, species, enemy_dvs(mem), self.catch_rating(snapshot), self.goal_watch)

    def _reserve(self, snapshot, species, mem):
        """As _keeps, for a catch with its own rule."""
        def allows():
            allowed = reserve_allows(snapshot, species, enemy_dvs(mem), self.catch_rating(snapshot))
            self.boxes_full = not allowed and SPECIES.get(species, {}).get('dex') not in snapshot.owned
            self.reserve_refused = not allowed
            return allowed
        return allows

    # A source writes only through these, when a step ends with its offer running, so an offer a later site
    # overrides leaves nothing behind (docs/design/decide-pipeline.md).

    def _commit_pick(self, start, behind):
        """``behind`` is the goal the pick cuts into, shown as the next goal."""
        if start is not None:
            start()
        if behind is not None:
            self.next_goal = behind.to_dict()

    def _start_swap(self, species, destination):
        self.pc.species, self.pc.destination = species, destination

    def _end_swap(self):
        self._start_swap(None, None)

    def _commit_release(self, spare):
        self.release_spare = spare
        self._end_swap()

    def _commit_supplies(self, supplies):
        if supplies.prepared and self.collection.project:
            self.collection.project['supplies_prepared'] = True
        if supplies.abandon:
            self.collection.abandon(supplies.abandon)

    def release_pending(self, snapshot):
        """Whether an owner's release request waits for the next PC visit. One that does not name exactly one
        held Pokémon, or names one in the request queue, is dropped."""
        asked = self.release_requests() if hasattr(self, 'release_requests') else {}
        if not asked:
            return False
        requests = releases(self)
        held = held_requests(snapshot, requests)
        if hasattr(self, 'prune_release_requests') and held is not None and not set(asked) <= held:
            requests = self.prune_release_requests(held)
        return bool(requested_slots(snapshot, requests, self._preferences(), self.pc.avoid))

    def release_inputs(self):
        """(League reward marks, the owner's release requests), from the emulator's hooks."""
        return self.league_marks() if hasattr(self, 'league_marks') else frozenset(), releases(self)

    def _tm_options(self, s, standing):
        """``(supplies, owned, purchase)``, scored again only when something they read changes."""
        from .. import tm_shop, champion_shop
        from .collection import champion
        project, kept = self.collection.project, self.kept_forms(s)
        token = (tuple((individual(p), p.hp > 0, p.status, tuple(p.max_pp)) for p in s.party), s.items, s.money,
                 frozenset(self.shop_offers), standing, self.tm_plan is None, champion(s),
                 project.get('key') if project else None, kept)
        if token != self.tm_token:
            bag = dict(s.items)
            supplies = [(item, target) for item in (ITEMS['PP_UP'], ITEMS['RARE_CANDY'])
                        if bag.get(item) and (target := champion_shop.recipient(s, item, kept)) is not None]
            # A trainee whose attacks hold too few uses learns the machine that lets it train first
            # (docs/design/finished-adventures.md section 3.1).
            first = self._teach_first(s, project)
            owned = (first if first and bag.get(first['item'])
                     else tm_shop.choose(s, self.tm_moves, self.tm_compatible, owned=True))
            purchase = None if self.tm_plan else next(
                (p for p in self._purchases(s, first, bag, standing) if p and p['item'] not in standing), None)
            self.tm_token, self.tm_options = token, (supplies, owned, purchase)
        return self.tm_options

    def _purchases(self, s, first, bag, standing):
        from .. import tm_shop, champion_shop
        yield moon_stone_plan(s, self.collection.project)
        if first and not bag.get(first['item']):
            yield first
        # A TM still on the ground is free, so it comes before one the counter sells.
        yield tm_shop.ground(s, self.tm_moves, self.tm_compatible, skip=standing)
        yield tm_shop.choose(s, self.tm_moves, self.tm_compatible, owned=False, skip=standing)
        yield champion_shop.choose(s, self.shop_offers, skip=standing, kept=self.kept_forms(s))

    def _teach_first(self, s, project):
        """The plan for the machine the trainee needs before it can train, with the move slot it replaces as
        ``forget``, or None."""
        from .. import tm_shop
        if not project or project.get('method') != 'train':
            return None
        index = Collection.trainee(s, project)
        if index is None or can_train(asdict(s.party[index])):
            return None
        taught = tm_shop.teach_first(s.party[index], s, self.tm_moves, self.tm_compatible)
        if taught in (None, 'wait'):
            return None
        item, slot = taught
        return {'item': item, 'target': index, 'signature': tm_shop.signature(s.party[index]), 'forget': slot,
                'teach_first': True}

    def purchase_candidate(self, plan, choice=None):
        """The trip counts twice when it leaves a project under way, for the walk back to it."""
        if choice is not None and (plan.get('teach_first') or plan.get('asked')):
            # A TM the trainee needs or a request's stone serves the project under way, so it takes the pick's
            # tier and value.
            return choice.errand_candidate(trip_key(plan), 'moves', TM_TRIP_FRAMES)
        interrupt = TM_TRIP_FRAMES if self.collection.project else 0.0
        if plan.get('supply'):
            return Candidate('buy_tm', Tier.FILLER, values.SMALL, TM_TRIP_FRAMES, interrupt_frames=interrupt,
                             goal='moves')
        return Candidate(trip_key(plan), Tier.UPGRADE, values.move_gain(plan['before'], plan['after']),
                         TM_TRIP_FRAMES, interrupt_frames=interrupt, goal='moves')

    def teach_candidate(self, choice, upgrade):
        """The teach of ``upgrade`` (hm_upgrade) serves the goal under way, so it takes the pick's tier."""
        gain, _, _, _, before = upgrade
        interrupt = TEACH_FRAMES if self.collection.project else 0.0
        return Candidate('teach_battle', choice.pick.tier, values.move_gain(before, before + gain), TEACH_FRAMES,
                         interrupt_frames=interrupt, goal='moves')

    def _hm_option(self, s):
        """The best HM teach for the party, scored again only when the party or its HMs change."""
        token = (tuple((p.species, p.level, p.moves, p.hp > 0, p.status) for p in s.party),
                 tuple(qty for item, qty in s.items if item in HM_TEACH_ITEMS))
        if token != self.hm_token:
            self.hm_token, self.hm_option = token, hm_upgrade(s)
        return self.hm_option

    def _buy_goal(self, s, plan):
        from .. import tm_shop, champion_shop
        item, target = plan['item'], plan['target']
        name = champion_shop.NAMES[item] if plan.get('supply') else tm_shop.label(item, self.tm_moves)
        quantity = plan.get('quantity', 1)
        price = champion_shop.PRICES[item] if plan.get('supply') else tm_shop.PRICES[item]
        if quantity > 1:
            name = f'{quantity} × {name}'
        purpose = ('Replenish useful supplies' if plan.get('supply')
                   else f'Improve {s.party[target].nick or s.party[target].name}')
        if plan.get('ground'):
            m, _, fragment = plan['ground']
            return object_goal('fetch_tm', f'Collect {name}', f'{purpose} with the TM a ball on the ground holds',
                               WORLD[m]['symbol'], fragment)
        return Goal('buy_tm', f'Buy {name}',
                    f'{purpose} at the Champion counter. '
                    f'Price ₽{price:,}, keeping ₽{tm_shop.RESERVE:,} for supplies',
                    (tm_shop.COUNTER,))

    def _tm_development(self, s, goal, in_league, choice=None):
        """(the goal that runs, the actions that start it or None) after offering what the bag and the
        Champion counter could give. With no ballot it weighs ``goal`` alone and writes what it picks."""
        if choice is not None:
            return self._tm_offers(s, goal, in_league, choice)
        choice = Ballot(goal, goal_candidate(goal, self.collection))
        result = self._tm_offers(s, goal, in_league, choice)
        choice.commit()
        return result

    def _tm_offers(self, s, goal, in_league, choice):
        from .. import tm_shop, champion_shop
        teach = choice.errand_candidate('teach_tm', 'moves')
        if (not self.tm_moves or self.heal.latched or in_league or not choice.wins(teach)
                or sights.carries(self.collection.project)):
            return goal, None
        monitor = self.collection.director.monitor
        now = self.clock
        if self.tm_plan and self.tm_frame is None and monitor.standing_down('tm:' + str(self.tm_plan['item']), now):
            # A load brought back a trip that stood down after its save. The retry table outlives the load.
            self.tm_plan = None
        if self.tm_plan:
            key = 'tm:' + str(self.tm_plan['item'])
            delta = max(0, min(120, s.frame - self.tm_frame)) if self.tm_frame is not None else 0
            self.tm_frame = s.frame
            monitor.start(key, expected_frames=TM_TRIP_FRAMES)
            if not tm_shop.valid_plan(s, self.tm_plan, self.tm_moves, self.tm_compatible, self.shop_offers):
                monitor.clear(key)
                self.tm_plan = None
            elif monitor.observe(key, delta, now=now).stand_down:
                self.tm_plan = None
        stood = monitor.stood_down()
        standing = frozenset(int(key[3:]) for key in stood if key.startswith('tm:') and monitor.standing_down(key, now))
        supplies, owned, purchase = self._tm_options(s, standing)
        bag = dict(s.items)
        for item, target in supplies:
            mon = s.party[target]
            attempt = (item, bag[item], champion_shop.signature(mon), mon.level, tuple(mon.max_pp))
            if attempt not in self.supply_attempts:
                self.supply_attempts.add(attempt)
                supply = Goal('teach_supply', f'Use {champion_shop.NAMES[item]}',
                              f'Improve {mon.nick or mon.name} using an owned item')
                actions = self._use_item(s, item, target, supply.reason)
                if not actions:
                    return choice.goal, None
                self.goal = choice.offer(supply, choice.errand_candidate('teach_supply', 'moves'), site='tm')
                return self.goal, actions
        if owned:
            item, target = owned['item'], owned['target']
            mon = s.party[target]
            attempt = ('tm', item, bag.get(item), owned['signature'], tuple(mon.moves))
            if attempt not in self.supply_attempts:
                self.supply_attempts.add(attempt)
                # The bag holds the TM, so the trip that bought it is over whether or not the teach starts.
                self.tm_plan = None
                # Only a trainee that needs a machine to train is taught an HM here.
                name = (tm_shop.label(item, self.tm_moves) if item in self.tm_moves
                        else move_name(HM_ITEM_MOVES[item]))
                taught = Goal('teach_tm', f'Teach {name}', f'Improve {mon.nick or mon.name} using an owned TM')
                actions = self._use_item(s, item, target, taught.reason, slot=owned.get('forget'))
                if not actions:
                    return choice.goal, None
                self.goal = choice.offer(taught, teach, site='tm')
                self.reason = self.goal.reason
                return self.goal, actions
        if self.tm_plan:
            if bag.get(self.tm_plan['item']):
                return choice.goal, None
            return choice.offer(self._buy_goal(s, self.tm_plan),
                                choice.errand_candidate(trip_key(self.tm_plan), 'moves'), site='tm_trip'), None
        if purchase:
            return choice.offer(self._buy_goal(s, purchase), self.purchase_candidate(purchase, choice), site='tm',
                                commit=partial(self._commit_purchase, purchase, s.frame)), None
        return choice.goal, None

    def _commit_purchase(self, purchase, frame):
        self.tm_plan, self.tm_frame = purchase, frame

    @staticmethod
    def _box_count(s):
        return sum(1 for p in s.stored_details if p.box == s.active_box)

    def release_changed(self, s):
        """Cancel a release whose spare moved or became protected. Core does not check who sits there."""
        machine = self.shortcut.machine
        if (machine is None or machine.kind != 'release_pokemon'
                or self._release_target(s) == (s.active_box, machine.position)):
            return False
        # Once the release is confirmed or the box has shrunk, it has landed. Let Core record it.
        start = getattr(self, 'release_start', None)
        if getattr(machine, 'committed', False) or (
                start and start[0] == s.active_box and self._box_count(s) < start[1]):
            return False
        self.shortcut.cancel()
        self.reason = 'The spare changed or became protected, so keep every Pokémon'
        return True

    def _ui(self):
        return gen1_ui(self.sp)

    def _day_care(self, s, scr, kind):
        """The talk with the Day Care gentleman. A prompt the errand has no move for is refused."""
        project = self.collection.project
        if s.map != MAPS['DAYCARE'] or not project or project.get('method') != 'day_care':
            return None
        move = Collection.day_care_move(s, project)
        if isinstance(move, tuple) and move[0] in ('give', 'take'):
            purpose = 'Leave a Pokémon at the Day Care' if move[0] == 'give' else 'Take a Pokémon back from the Day Care'
            actions = self._start_shortcut(s, DayCare(0, move[1]), ('day_care', move[1]), purpose)
            if actions:
                return actions
        return self._select(scr, 1) if kind == 'yes_no' else tap('b')

    def _start_shortcut(self, s, machine, key, purpose, on_done=None):
        """Begin a Core shortcut. None when it refuses, failed here recently, or memory is unavailable."""
        if self.mem is None or self.mem[W_JOY_IGNORE] & JOY_DPAD:
            # The game ignores the D-pad while it moves the player itself, as in a map reload, a fall, a ledge
            # hop or a scene, and no menu opens until it ends.
            return None

        def finished(result, finished_machine):
            if not result.completed and finished_machine.inputs:
                self.history.append({'time': ':'.join(f'{v:02d}' for v in s.playtime), 'place': s.map_name,
                                     'message': f'{purpose}: {result.outcome}',
                                     'response': 'Avoid this request for a while and replan'})
                self.history = self.history[-8:]
            if on_done is not None:
                on_done(result, finished_machine)

        actions = self.shortcut.start(machine, key, self.clock, self.mem, self._ui(), purpose, finished)
        if actions:
            self.mode = f'shortcut: {machine.kind}'
            self.reason = purpose
            self.watch.expected = None
        return actions

    def _learn(self, s, slot):
        """Replace ``slot``, or keep the moves when None."""
        forget = 'keep' if slot is None else slot
        return self._start_shortcut(s, LearnMove(forget), ('learn', forget),
                                    "Choose which move to forget")

    def _use_item(self, snapshot, item, target=0, purpose=None, move=None, slot=None, on_done=None):
        """Use ``item`` on party slot ``target``. ``move`` is the move slot for an Ether or PP Up, and ``slot``
        the one a TM or HM replaces. Both are picked when not given."""
        if not any(mid == item and qty for mid, qty in snapshot.items):
            return None
        kind = item_kind(item)
        party_target = kind.target in ('party', 'move')
        if party_target and target >= len(snapshot.party):
            return None
        forget = None
        if kind.target == 'move' and move is None:
            from ..champion_shop import pp_slot
            move = pp_slot(snapshot.party[target])
            if move is None:
                return None
        if kind.kind in ('tm', 'hm'):
            mon = snapshot.party[target]
            learned = HM_ITEM_MOVES.get(item) or self.tm_moves.get(item)
            if all(mon.moves):
                forget = slot if slot is not None else replacement_slot(mon, learned) if learned else None
                if forget is None:
                    return None
        machine = UseItem(item, target if party_target else None, move, forget_move=forget)
        return self._start_shortcut(snapshot, machine, ('item', item, target if party_target else None),
                                    purpose or self.goal.reason, on_done)

    def _throw(self, s, enemy, first, purpose):
        """Throw ``first`` at a wanted wild foe, else another ball the game takes, else wait. Never an attack. The ball
        counts against the battle's throw limit only once it leaves the bag."""
        def thrown(result, machine):
            if result.completed:
                self.catch_attempts += 1
        bag, blocks = [item for item, _ in s.items], []
        for ball in (first, *(ball for ball in reversed(BALLS) if ball in bag and ball != first)):
            actions = self._use_item(s, ball, 0, purpose, on_done=thrown)
            until = self.shortcut.failures.get(('item', ball, None), -1)
            if actions or until <= self.clock:
                self.intent = replace(self.intent, kind='item', index=bag.index(ball), reason=purpose)
                return actions or wait()
            blocks.append(until)
        once = (s.enemy_shiny or SPECIES.get(enemy.species, {}).get('dex') in LEGENDARIES
                or bool(self.collection.met) or self.collection.woke(enemy.species, s.map))
        frames = after_refusal(blocks, self.clock, self.battle_since, self.throw_blocks, once)
        return frames is None and self._run(s) or [Action(None, 0, frames or min(600, min(blocks) - self.clock))]

    def _reorder(self, s, target, purpose):
        def done(result, machine):
            if result.completed and self.detour.development_index is not None:
                self.detour.development_index = 0
        return self._start_shortcut(s, ReorderParty(target, 0), ('reorder', individual(s.party[target])),
                                    purpose, done)

    def _field(self, s, move, target, purpose, direction=None, failure=None):
        """Use a field move. A refused Surf or Cut blocks that step for a while."""
        pos = (s.map, s.x, s.y)

        def done(result, machine):
            if not result.completed and direction is not None:
                self.nav.blocked[(pos, direction)] = s.frame + 1200
                self.nav.path.clear()
                if failure:
                    self.reason = failure
        return self._start_shortcut(s, FieldMove(move, target), ('field', move, pos, direction), purpose, done)

    def _fly(self, s, goal):
        """Fly to a visited town when the walk on from its landing is shorter by more than the flight costs. A
        Kanto Marathon is run on foot."""
        project = self.collection.project or {}
        if project.get('method') == 'marathon' and project.get('checkpoint'):
            return None
        town = flight.destination(self.nav, s, goal.targets)
        if town is None:
            return None
        name = flight.TOWN_NAMES[town]

        def done(result, machine):
            if result.completed:
                self.flights += 1
                self.flown = name
                self.heal.center = None  # Another Center may be nearer the landing.
        return self._start_shortcut(s, FieldMove('FLY', flight.flyer(s), name), ('field', 'FLY', name, (s.map, s.x, s.y)),
                                    f'Fly to {name.replace("_", " ").title()}, nearer the goal', done)

    def _flash(self, s):
        """Light a dark Rock Tunnel with Flash so viewers can see it, once per map entered.

        The light carries to the next floor and goes out outdoors, so one use lights the cave.
        """
        if not s.dark:
            self.flash_map = None
            return None
        if self.flash_map == s.map or not s.badges & 1:
            return None
        slot = next((i for i, mon in enumerate(s.party) if FLASH in mon.moves), None)
        if slot is None:
            return None
        self.flash_map = s.map
        return self._field(s, 'FLASH', slot, 'Use Flash to light the cave')

    def _avoid(self, s, direction, reason):
        self.nav.blocked[((s.map, s.x, s.y), direction)] = s.frame + 1200
        self.nav.path.clear()
        self.reason = reason
        return wait()

    def _run(self, s):
        actions = self._start_shortcut(s, RunAway(), ('run', self.battle_key, self.turns), self.reason)
        if actions:
            self.runs += 1
        return actions

    def _battle_shortcut(self, s, me, enemy):
        """Carry out the battle decision with a Core shortcut, fighting when it cannot be done."""
        intent = self.intent
        if intent.kind == 'item' and intent.index < len(s.items):
            item = s.items[intent.index][0]
            if item_kind(item).kind == 'ball':
                if s.can_catch:
                    return self._throw(s, enemy, item, intent.reason)
            else:
                actions = self._use_item(s, item, intent.target, intent.reason)
                if actions:
                    return actions
        elif intent.kind == 'switch':
            actions = self._start_shortcut(s, SwitchPokemon(intent.index),
                                           ('switch', intent.index, self.battle_key, self.turns), intent.reason)
            if actions:
                self.last_switch_turn = self.turns
                return actions
        elif intent.kind == 'run':
            actions = self._run(s)
            if actions:
                if intent.stance and not self.fleeing:
                    self.fleeing = True
                    self.flees['attempts'] += 1
                return actions
        return self._fight(s, me, enemy)

    def _fight(self, s, me, enemy):
        intent = self.intent
        # A shiny is run from until the stance has failed FLEE_TRIES runs, then fought like any battle. The
        # story's ghost cannot be caught, shiny or not.
        protected = (s.in_battle == 1 and not story_ghost(s) and (s.enemy_shiny and self.flee_tries < FLEE_TRIES
                     or SPECIES.get(enemy.species, {}).get('dex') in (144, 145, 146, 150)
                     and SPECIES[enemy.species]['dex'] not in s.owned))
        if protected and (not intent or intent.kind != 'fight' or not intent.catch and MOVES.get(
                me.moves[intent.index], {}).get('effect') not in ('SLEEP_EFFECT', 'PARALYZE_EFFECT')):
            self.reason = 'Leave rather than risk knocking out the legendary'
            actions = self._run(s)
            if actions:
                return actions
        available = [k for _, k in ranked_moves(me, enemy, self.used_status)]
        preferred = intent.index if intent and intent.kind == 'fight' else None
        # With every move out of PP, the game uses Struggle from any choice.
        slots = ([preferred] if preferred in available else []) + available or [0]
        caught = s.in_battle == 1 and intent is not None and intent.kind == 'fight' and intent.catch
        if protected or caught:
            # Any other move could knock out the wanted foe.
            slots = [preferred] if preferred in available else []
        for slot in dict.fromkeys(slots):
            reason = f"Use {MOVES.get(me.moves[slot], {}).get('name', 'an available move')}"
            actions = self._start_shortcut(s, ChooseMove(slot), ('move', slot, self.battle_key, self.turns), reason)
            if actions:
                if not MOVES.get(me.moves[slot], {}).get('power'):
                    self.used_status.add(me.moves[slot])
                if intent is None:
                    self.intent = Decision('fight', slot, reason=reason)
                elif intent.kind == 'fight':
                    self.intent = replace(intent, index=slot, reason=reason)
                return actions
        best = next((ball for ball in reversed(BALLS) if dict(s.items).get(ball)), None)
        if caught and s.can_catch and best is not None:
            return self._throw(s, enemy, best, 'Throw the best ball')
        self.intent = None
        return self._run(s) or wait()

    def _recover(self, snapshot):
        if self.goal.key == 'collect_pickup':
            self.pickups.defer(self.clock, 'Pickup approach failed')
        self.recoveries += 1
        self.intent = None
        if (self.heal.latched and snapshot.map in VICTORY_MAPS and snapshot.valid
                and not snapshot.in_battle and not snapshot.textbox and not snapshot.start_menu
                and not self.escape_attempted):
            action = self._use_item(snapshot, ITEMS['ESCAPE_ROPE'])
            if action:
                # One attempt per healing episode, kept over checkpoints and trades, so a failure spends no more
                # ropes.
                self.escape_attempted = True
                # The rope lands by a Center of its own, so the walk to the first one ends here.
                self.heal.center = None
                self.nav.path.clear()
                self.mode = 'escaping to heal'
                self.reason = 'Use an Escape Rope to get to a Pokémon Center'
                return action
        blocked = self.nav.blocked.copy()
        self.nav.restore()
        self.nav.blocked.update(blocked)
        self.goal_distance = None
        self.progress_frame = snapshot.frame
        self.recovery_until = snapshot.frame + 180
        return self._recovery_step(snapshot)

    def unreachable(self):
        from ..planning.unreachable import FRAMES, NoRoute
        return NoRoute(self.collection.director.progress, FRAMES)

    @staticmethod
    def _place(goal):
        return '+'.join(sorted({str(target[0]) for target in goal.targets}))

    def no_route_waiting(self, goal):
        return self.unreachable().waiting(goal.key, self._place(goal), goal.targets, self.clock)

    def _ball_in_the_way(self, s, mem, goal):
        """The step toward a shown item ball that is the only way to ``goal``, or the press that picks it up,
        or None. A ball the bag refused is not pressed again until the bag changes."""
        bag = tuple(s.items)
        found = self.nav.ball_route((s.map, s.x, s.y), goal.targets, s.frame,
                                    lambda tile, obj: self.ball_presses.get(tile) != bag and bag_takes(s, obj))
        if found is None:
            return None
        direction, ball = found
        self.mode = 'picking up a ball in the way'
        self.reason = 'An item ball stands on the only way on, so pick it up'
        dx, dy = DIRS[direction]
        if ball != (s.map, s.x + dx, s.y + dy):
            return self._move(s, mem, direction)
        if mem[W_FACING] != FACING[direction]:
            return tap(direction, 4, 12)
        self.ball_presses[ball] = bag
        return tap('a')

    def _no_route(self, snapshot, goal):
        """End the turn of a walk with no route and record the failed attempt. A reload would only replay the
        same missing route.

        When only timed blocks close the way, the pickup and the project stay, and the attempt's own short
        wait covers the blocks.
        """
        opens = self.nav.opens_at((snapshot.map, snapshot.x, snapshot.y), goal.targets, snapshot.frame)
        lasting = opens is None
        self.unreachable().record(goal.key, self._place(goal), goal.targets, self.clock, snapshot.map,
                                  opens=None if lasting or goal.key != 'heal' else self.clock + opens - snapshot.frame)
        if lasting and goal.key == 'collect_pickup':
            self.pickups.defer(self.clock, 'No route to the pickup')
        elif lasting and goal.key.startswith('collect_') and self.collection.project:
            self.collection.abandon(f'No route to {goal.title}')
        elif lasting and goal.key == 'fetch_tm' and self.tm_plan:
            self.collection.director.monitor.stand_down('tm:' + str(self.tm_plan['item']), self.clock,
                                                        failure=decide.NO_ROUTE.kind)
            self.tm_plan = None
        self.nav.path.clear()
        self.mode = 'no route'
        self.reason = f'No route to {goal.title} from here, so another goal goes first'
        return wait()

    def recover_stall(self, snapshot):
        """Change the plan in the current world before considering a save rewind.

        Only the goal the last decision ran is set aside, never another. A story goal or another errand sets
        nothing aside and keeps the recovery walk.
        """
        offer = self.goal_offer if self.goal_offer is not None and self.goal_offer.goal is self.goal else None
        kind = None if offer is None else offer.kind
        if offer is not None and offer.goal.key in ROOM_GOALS:
            self.collection.director.monitor.stand_down(hold_key(offer.goal.key), self.collection.clock,
                                                        failure=decide.STUCK.kind)
            self.trip.end()
        elif self.pickups.active and kind in (None, 'pickup'):
            self.pickups.defer(self.clock, 'Pickup approach was stationary too long')
        elif kind in (None, 'collection'):
            self.collection.abandon('The run was stationary too long', failure=decide.STUCK.kind)
        self.collection.idle_token = None
        self._remember_failure(snapshot, 'Stationary objective abandoned without reloading')
        self.on_restore()
        self.recoveries += 1
        self.recovery_until = self.closing_until = snapshot.frame + 180
        self.mode = 'finding another approach'

    def _bag_full_wait(self, base):
        """Stand the story step down for a full bag while training stands in for it, and keep the step and the
        reason for the journal."""
        key = bag_full_step(base)
        if key is None:
            return
        self.story_waits = key, base.reason
        monitor, now = self.collection.director.monitor, self.collection.clock
        if not monitor.standing_down(key, now):
            monitor.stand_down(key, now, failure=decide.BAG_FULL.kind)

    def _room_parked(self, key):
        return self.collection.director.room_parked(key, self.collection.clock)

    def _recovery_step(self, snapshot):
        self.mode = "finding another approach"
        self.reason = "Try another way around"
        pos = (snapshot.map, snapshot.x, snapshot.y)
        # A press can talk a person out of the way. A sign or a starter, gift or disguised ball never moves.
        if self.rng.random() < 0.2 and not self._facing_no_way(snapshot):
            return tap("a")
        direction = self.nav.explore(pos, snapshot.frame, self.rng)
        return self.nav.press(pos, direction, snapshot.frame, self.mem)

    def _facing_no_way(self, snapshot):
        """Whether the player faces a sign or a ball that holds no supply."""
        step = None if self.mem is None else next((DIRS[d] for d, byte in FACING.items() if byte == self.mem[W_FACING]), None)
        if step is None:
            return False
        tile = (snapshot.x + step[0], snapshot.y + step[1])
        world = WORLD.get(snapshot.map, {})
        return (any((x, y) == tile for x, y, _ in world.get('backgrounds', ()))
                or any(tuple(o[:2]) == tile and goal_ball(o) for o in world.get('objects', ())))

    def _back_out(self, kind, cause):
        """Press B to leave a ``kind`` screen, noted for the invariant counters."""
        self.backouts += 1
        self.backed_out = (kind, cause, self.goal.key)
        return tap('b')

    def _remember_failure(self, s, message):
        self.history.append({'time': ':'.join(f'{v:02d}' for v in s.playtime), 'place': s.map_name,
                             'message': message, 'response': 'Close the menu or avoid the failed approach and replan'})
        self.history = self.history[-8:]
        if self.last_action:
            pos, button = self.last_action
            key = ':'.join(map(str, (*pos, button)))
            self.failures[key] = min(5, self.failures.get(key, 0) + 1)
            self.failures = dict(list(self.failures.items())[-128:])
            if button in DIRS:
                self.nav.blocked[(pos, button)] = s.frame + 600 * self.failures[key]
                self.nav.path.clear()
        self.reason = message


# By Screen.kind. No row means no screen is open.
SCREENS = {
    'yes_no': StrategicPolicy._on_yes_no, 'prize': StrategicPolicy._on_prize, 'heal': StrategicPolicy._on_heal,
    'learn_move': StrategicPolicy._on_learn_move, 'safari': StrategicPolicy._on_safari,
    'battle': StrategicPolicy._on_battle, 'party': StrategicPolicy._on_party,
    'party_action': StrategicPolicy._on_party_action, 'shop': StrategicPolicy._on_shop,
    'elevator': StrategicPolicy._on_elevator, 'vending': StrategicPolicy._on_vending,
    'reading': StrategicPolicy._on_reading, 'list': StrategicPolicy._on_list, 'dialogue': StrategicPolicy._on_dialogue,
    **dict.fromkeys(('pc_root', 'change_box', 'pc'), StrategicPolicy._on_pc),
    **dict.fromkeys(('moves', 'item_moves', 'pause', 'item_action', 'quantity'), StrategicPolicy._close_menu),
}
