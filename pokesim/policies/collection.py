"""Bounded collecting expeditions and evolution projects for a continuing adventure."""
import logging
import math
import random
from collections import Counter
from dataclasses import asdict, replace
from ..duplicates import quality
from pokecore.identity import legacy, same
from ..pokemon import experience_at_level
from ..investment import automatic_trade_protected, families, potential_power, rarity, rating_problem, upgrades
from ..pcvalue import BETTER, RARITY_STEP, group_key, needed_for_trades, shiny, spares, to_beat, unfinished
from functools import cache, lru_cache, partial
from ..game_data import current_variant, load

from .progression import GRASS_TILES, Goal, power

YELLOW = current_variant() == 'yellow'
# Yellow's Pikachu refuses the Thunder Stone, and the game treats every Pikachu
# the player caught as its partner, so Raichu only arrives through a link trade.
REFUSES_EVOLUTION = {25} if YELLOW else set()
from .battle import leaves_wild
from .navigation import DIRS
from .director import AdventureDirector, category, new_entry
from ..planning import values
from ..planning.values import pass_chance as pass_chance
from ..planning import catalogue, decide, jobs, league, queue, rotation, throws
from ..planning.arbiter import Candidate, Tier
from ..planning import cost
from ..planning.cost import FRAMES_PER_TILE
from ..planning.conditions import Can, Count, Item, Requirements, feasible
from ..planning.ledger import MONEY, Need, box_wanted
from ..planning.monitor import ProgressEvent
from ..planning.goals import Abandon, GoalRun
from ..planning import sights as places
from . import kinds, training, marathon, league_rotation, presents, requests, sights
from .. import fair_dvs, progress_events
from ..shiny import is_shiny
from ..milestones import is_perfect, level_credit
from ..pcvalue import TRADE_HOLD, better_full, comes_home, full, last_place, lodges, may_go, shiny_full, takes_reserve, trade_hold
from ..strategy_data import ITEMS, MAPS, MOVES, PRICES, SPECIES, WORLD, EVENTS, event_set, object_hidden
from ..ram import BOX_CAPACITY, MAP_NAMES

log = logging.getLogger(__name__)

DATA = load('collection.json')
EVOS = {int(sid): rows for sid, rows in DATA['evolutions'].items()}
# Frames out of battle a project other than training may go without a sign of progress. Two minutes of play.
IDLE_BUDGET = 7200
# Frames after a support trip started, battles included, from which its frames count again. The longest
# honest trip measured took 34,087. Ten minutes of play.
TRIP_CEILING = 5 * IDLE_BUDGET
# Frames a project that meets no wild Pokémon is expected to take once there, travel excluded.
EXPECTED_FRAMES = {'rematch': 57000, 'special': 60000, 'evolve': 60000, 'other': 12000}
# Heals included, measured on postgame training.
FRAMES_PER_EXPERIENCE = 5
# Below training for a level 100 credit, since a quality catch earns about ten times as much per frame and
# would starve it. docs/history/planner-systems.md sets out the trade-off.
HUNT_TIER = Tier.FILLER
# The budget of a hunt that would never end by itself. Its turn (rotation.TURN) ends first.
HUNT_LIMIT = queue.HOUR
# Game frames between two looks for a short visit while a longer turn runs.
VISIT_LOOK = 5 * 3600
# The coming turns the Queue page shows. Nothing takes the Pokémon one of them raises.
NEXT_TURNS = 3
# The least the Day Care asks to give a copy back.
DAY_CARE_FEE = 100
# Fewest uses a trainee's attacking moves must hold between heals.
TRAINING_PP = 20


def budgeted(project):
    return not kinds.rules(project['method']).own_clock


def kind_frames(project, wild=None):
    """Frames once there. ``wild`` is the cartridge's WildOdds, or None for the unpriced estimate."""
    method = project['method']
    if method in REPEATABLE and project.get('map') is not None:
        return cost.catch_frames(wild, method, project['map'], project['species'],
                                 needed=project.get('catch_goal', 1), rod=project.get('rod'))
    if method == 'rematch':
        return EXPECTED_FRAMES['rematch']
    if legendary_project(project) or project.get('event_return') or method in ('trade', 'fossil'):
        return EXPECTED_FRAMES['special']
    if method == 'evolve':
        return EXPECTED_FRAMES['evolve']
    return EXPECTED_FRAMES['other']


def expected_frames(project):
    """Travel included, except for a project from an older save that kept no price."""
    if project.get('expected_frames') is not None:
        return project['expected_frames']
    return kind_frames({**project, 'catch_goal': 1})


def pick_frames(project, travel, wild=None):
    """The walk of ``travel`` tiles and the first catch only, since a catch gives the budget back."""
    return (travel or 0) * FRAMES_PER_TILE + kind_frames({**project, 'catch_goal': 1}, wild)


def hunt_bound(project, travel, wild=None):
    return project_budget({**project, 'expected_frames': pick_frames(project, travel, wild)})


def per_target(project, wild=None):
    """Frames per target met, without the catch."""
    return kind_frames({**project, 'catch_goal': 1}, wild) - cost.FRAMES_PER_CATCH


def passing_frames(project, chance, tries, wild=None):
    return values.hunt_frames(per_target(project, wild), chance, tries)


def hunt_terms(project, travel, tails, bars=None, wild=None):
    """(value, frames once there, chance a met copy passes, chance one that passes turns up inside its budget).

    A species with no tail has no copy held, and a partner hunt's copy is the trade's give, so neither has
    a best to beat and only the release bar can refuse a copy.
    """
    sid = project['species']
    if tails.get(sid) is None or project.get('partner'):
        odds, chance = 1.0, (bars or {}).get(sid, 1.0)
    else:
        odds, chance = tails[sid] / 100, hunt_chance(tails, sid, bars)
    each = per_target(project, wild)
    room = hunt_bound(project, travel, wild) - (travel or 0) * FRAMES_PER_TILE - cost.FRAMES_PER_CATCH
    tries = room / each if room > 0 and each > 0 else 0
    return (values.hunt_catch(odds, chance, tries), passing_frames(project, chance, tries, wild), chance,
            values.full_chance(chance, tries))


def shiny_terms(project, wild=None):
    """(value, frames once there) of a turn of a shiny hunt."""
    chance = requests.SHINY_CHANCE
    tries = project['limit'] / per_target(project, wild)
    return values.SHINY * values.full_chance(chance, tries), passing_frames(project, chance, tries, wild)


def project_kind(project):
    """The kind that decides what may replace a project under way (planning/decide.py)."""
    kind = category(project)
    if kind == 'collection':
        return 'collection quality' if project.get('dv_hunt') or project.get('shiny') else 'collection repeat' if (
            project.get('repeat') and not project.get('needed_capture')) else 'collection new entry'
    return kind


def improves(s, species, dvs, rated=None, watch=None):
    """The Gen I catch rule for an owned species: whether the PC would keep a wild copy with ``dvs``.

    ``rated`` rates the PC with extra rows as the next release does. Without it the PC is rated without
    trade settings or plans. ``watch`` is the goal watch, whose catch then writes an ``improve`` row."""
    return catch_worth(s, species, dvs, rated, watch).keep


def catch_worth(s, species, dvs, rated=None, watch=None, partner=False):
    """``partner`` rates the copy as a ready trade's give, caught because no held copy may go."""
    from .. import pcvalue
    from .team import storage_headroom
    boxes = hasattr(s, 'box_counts')
    found = pcvalue.worth(_with_new(s, species, dvs, rated, partner), missing=dex(species) not in s.owned,
                          headroom=storage_headroom(s) if boxes else None,
                          active_box=getattr(s, 'active_box', None), room=catch_room(s),
                          story=not champion(s))
    if watch is not None:
        watch.expect(dex(species), dvs, found)
    return found


def catch_room(s):
    """Free slots a catch may fill, across the party and every box, less the one of the Pokémon at the Day Care, which
    comes home. None when the snapshot does not show the boxes."""
    from .team import storage_headroom
    if not getattr(s, 'box_counts', ()):
        return None
    return storage_headroom(s) + max(6 - len(s.party), 0) - (getattr(s, 'daycare', None) is not None)


def reserve_allows(s, species, dvs, rated=None):
    return takes_reserve(catch_room(s), lambda: _with_new(s, species, dvs, rated), dex(species) not in s.owned)


def _with_new(s, species, dvs, rated=None, partner=False):
    """The rated PC with the wild copy last. A ``partner`` copy holds the plan role of a trade's give, so
    the plainest one met is kept."""
    from .. import pcvalue
    from .team import release_rated
    number = dex(species)
    candidate = pcvalue.incoming(number, SPECIES.get(species, {}).get('name', '?'), 5, dvs=dvs,
                                 record={'species': species, 'dvs': dvs})
    if partner:
        candidate = replace(candidate, role=True)
    return rated(extra=(candidate,)) if rated else release_rated(s, extra=(candidate,))


def hunt_rating(s, species, rated=None, partner=False):
    """(whether the PC would keep a perfect wild copy, the release bar a kept copy must not be above or None)."""
    from .. import pcvalue
    from .team import storage_headroom
    rows = _with_new(s, species, PERFECT_WILD, rated, partner)
    keep = improves(s, species, PERFECT_WILD, lambda extra: rows)
    if not keep or not hasattr(s, 'box_counts'):
        return keep, None
    active = getattr(s, 'active_box', None)
    return keep, pcvalue.release_bar(rows, pcvalue.visit_takes(rows, storage_headroom(s), active), active)


def attacking_pp(moves):
    return sum(MOVES.get(move, {}).get('pp', 0) for move in moves if MOVES.get(move, {}).get('power'))


def can_train(mon):
    """A row without its moves, from an older snapshot, is not judged."""
    moves = mon.get('moves')
    if moves is None:
        return True
    return attacking_pp(moves) >= TRAINING_PP


def training_frames(project):
    growth = SPECIES.get(project.get('parent'), {}).get('growth')
    needed = (experience_at_level(project['target_level'], growth)
              - experience_at_level(project['initial_level'], growth))
    return max(0, needed) * FRAMES_PER_EXPERIENCE


def candidate(project, travel, tails, owned, wild=None, bars=None):
    """The arbiter's candidate for a project, for what other sources offer and what the catalogue lists. Among the
    collection's own projects the rotation decides (planning/rotation.py).

    ``travel`` is in tiles, ``tails`` are the best held DV tails in percent by species and ``bars`` the release
    bars by species.
    """
    method, sid = project['method'], project.get('species')
    hunt = None
    if project.get('shiny'):
        hunt = shiny_terms(project, wild)
    elif project.get('dv_hunt') and method in REPEATABLE and project.get('map') is not None:
        hunt = hunt_terms(project, travel, tails, bars, wild)
    tier = Tier.PROGRESS
    if method == 'rematch':
        # Offered only while a goal waits for its prize money.
        tier, value = Tier.UPKEEP, values.NEW_ENTRY
    elif visits(project):
        value = values.NEW_ENTRY
    elif method == 'marathon':
        tier, value = Tier.RACE, values.SMALL
    elif method in ('explore', 'trainer', 'safari_visit'):
        tier, value = Tier.FILLER, values.SMALL
    elif method == 'train' and project.get('mastery_needed'):
        tier, value = Tier.UPGRADE, values.level_step(project['initial_level'], project['target_level'])
    elif method == 'train':
        # A family with its level 100 credit gains nothing the Pokédex counts, so its training is filler.
        tier, value = Tier.FILLER, values.SMALL
    elif legendary_project(project):
        tier, value = (Tier.PROGRESS, values.NEW_ENTRY) if dex(sid) not in owned else (Tier.UPGRADE, values.SMALL)
    elif new_entry(project) or project.get('needed_capture'):
        # A needed repeat is another adventure's entry.
        value = values.NEW_ENTRY
    elif hunt is not None:
        tier, value = HUNT_TIER, hunt[0]
    else:
        tier, value = (HUNT_TIER if project.get('repeat') else Tier.UPGRADE), values.SMALL
    if method == 'train':
        frames = training_frames(project)
    elif method == 'marathon':
        frames = marathon.BUDGET
    elif hunt is not None:
        frames = hunt[1]
    else:
        frames = kind_frames(project, wild)
    frames += (travel or 0) * FRAMES_PER_TILE
    return Candidate(project.get('key', method), tier, value, frames, goal=project_kind(project))


VISIT_METHODS = frozenset(('gift', 'fossil', 'trade', 'day_care', 'amber', 'rod', 'return_fossil', 'sight'))


def visits(project):
    """Whether ``project`` is a short visit, which goes before a turn of the rotation and may interrupt one."""
    return (project['method'] in VISIT_METHODS
            or bool(project.get('event_return') or project.get('legendary_return') or project.get('present')))


def leaves_for_visit(project):
    """Whether a visit may interrupt ``project``. A marathon, a legendary and a League run would lose what they did,
    and the Safari Zone its entry."""
    return not (visits(project) or project['method'] in ('marathon', 'rematch') or legendary_project(project)
                or project.get('entered'))


# The most one entry to the Safari Zone catches. No PC is inside, so a visit opens the box with that room, or the most.
VISIT_ROOM = 5
# About a dozen battles of the 502 steps.
LAST_STEPS = 100


def open_room(s):
    """The catches that fit without a PC: into the party and the open box."""
    return 6 - len(s.party) + BOX_CAPACITY - len(s.boxed_pokemon)


def next_box_room(s):
    box = s.next_free_box
    return BOX_CAPACITY - s.box_counts[box] if box is not None else 0


def visit_room(s):
    """Whether the boxes take a visit's first catch without a release. Without a place inside, the rest is left."""
    from .. import pcvalue
    from .team import storage_headroom
    return not pcvalue.catch_visit(storage_headroom(s))


def plain_caught(project, s):
    """Whether the visit ``project`` has caught the one it threw at without a use for it (takes_plain)."""
    species, before = project.get('plain') or (None, 0)
    return species is not None and held_count(s, species) > before


# What a Pokémon that stands on the map and battles like a trainer looks like.
STANDING = frozenset({'SPRITE_BIRD', 'SPRITE_MONSTER', 'SPRITE_POKE_BALL'})


@cache
def people():
    """(map, flag, number on the map, object) of each trainer outside the League."""
    found = []
    for trainer in DATA.get('trainers', []):
        number, person = next((n, obj) for n, obj in enumerate(WORLD[trainer['map']]['objects'])
                              if obj[4] == trainer['fragment'])
        if trainer['map'] not in LEAGUE and person[2] not in STANDING:
            found.append((trainer['map'], trainer['flag'], number, person))
    return tuple(found)


def unbeaten(s):
    """{map: (flag, object) of its trainers never beaten}, without those who left, such as the Rockets of Silph Co."""
    left = {}
    for m, flag, number, person in people():
        if not event_set(s.event_flags, flag) and not object_hidden(s, m, number):
            left.setdefault(m, []).append((flag, person))
    return left


def takes_turn(project):
    """Whether ``project`` is a turn of the rotation, and not a visit, a request's or a League run for money."""
    return not (visits(project) or project['method'] == 'rematch' or project.get('request'))


KINDS = {'train': jobs.TRAIN, 'evolve': jobs.EVOLVE, 'marathon': jobs.MARATHON,
         'explore': rotation.EXPLORE, 'trainer': rotation.EXPLORE, 'safari_visit': jobs.SAFARI}


def turn_kind(project):
    """The rotation's kind of ``project``."""
    if project.get('shiny'):
        return jobs.SHINY
    if project.get('dv_hunt') and not project.get('partner'):
        return jobs.BETTER
    return KINDS.get(project['method'], jobs.CATCH)


def turn(project, option=None):
    """``project`` as the rotation sees it (rotation.Work), with its candidate."""
    first = {jobs.CATCH: not project.get('partner'), jobs.TRAIN: bool(project.get('mastery_needed')),
             jobs.EVOLVE: not project.get('upgrade_evolution') or project.get('spare') == 'rare',
             jobs.SAFARI: bool(project.get('needed_capture'))}
    kind = turn_kind(project)
    # What Collection._hunt_refusal kept of the hunt's price.
    odds = {'odds': project.get('hunt_F', 1.0), 'rare': project.get('hunt_chance', 1) < rotation.RARE} if kind == jobs.BETTER else {}
    return rotation.Work(kind, project.get('parent') if kind == jobs.TRAIN else project.get('species'), project.get('map'),
                         first.get(kind, False), option.expected_frames if option else 0.0, (option, project),
                         legend=legendary_project(project), **odds)


PERFECT_WILD = (15, 15, 15, 15, 15)
PEER_COPY_UNKEPT = 'The PC no longer keeps every copy this hunt may meet'


def hunt_chance(tails, species, bars=None):
    """The chance a met copy is kept. ``tails`` are percents by species, ``bars`` chances by species."""
    chance = tails[species] / 100 / RARITY_STEP
    bar = (bars or {}).get(species)
    return chance if bar is None else min(chance, bar)


# What a League run keeps of the goal its prize money is for.
SERVED = ('method', 'species', 'parent', 'target_level', 'trainee_key', 'dv_hunt', 'shiny', 'partner', 'needed_capture')


def costs_money(project):
    """Whether ``project`` pays for balls or coins."""
    return kinds.rules(project['method']).own_balls or project['method'] == 'prize' or legendary_project(project)


def project_budget(project):
    return kinds.rules(project['method']).budget(project)


def budget_key(project):
    """The monitor key of a project's budget, apart from its idle count under the project key."""
    return 'budget:' + project.get('key', project['method'])


def made_progress(project):
    gains = project.get('gains', {})
    return bool(gains.get('experience', 0) or gains.get('catches', 0) or gains.get('coins', 0))


def trains_on(project, ending):
    """Whether a session that ended for ``ending`` starts again at once. A request trains until its level is met,
    so one that only used up its time does."""
    return bool(project.get('request')) and ending in training.RAN_OUT and made_progress(project)


# Why a project's clock leaves frames uncounted: support trips, the walk back from them, another goal's
# visit, and frames past the 120 one read counts.
UNCOUNTED = ('support', 'walk', 'suspended', 'gap')


def tally(project, reason, frames):
    """Add ``frames`` the project's clock left uncounted for ``reason``. Progress clears them."""
    if frames > 0:
        counts = project.setdefault('budget_frames', {})
        counts[reason] = counts.get(reason, 0) + frames


def budget_line(project, outcome, counted):
    counts = project.get('budget_frames', {})
    skipped = ', '.join(f'{reason} {counts.get(reason, 0)}' for reason in UNCOUNTED)
    return (f'{budget_key(project)} {outcome}: budget {round(project_budget(project))}, counted {counted}, '
            f'not counted {sum(counts.values())} ({skipped})')


def project_label(project):
    return kinds.rules(project['method']).label(project)


CENTERS = tuple((m, 13, 4) for m, w in WORLD.items() if 'Pokecenter' in w['name'] and w['width'] == 14)
CENTERS += ((MAPS['INDIGO_PLATEAU_LOBBY'], 15, 8),)
LEAGUE = {MAPS[n] for n in ('LORELEIS_ROOM','BRUNOS_ROOM','AGATHAS_ROOM','LANCES_ROOM','CHAMPIONS_ROOM','HALL_OF_FAME')}
REPEATABLE = {'grass', 'surf', 'fish', 'safari'}


def throw_signature(s):
    """What can change a throw's odds: the party's species and moves and the kinds of ball held."""
    party = sorted((mon.species, tuple(sorted(move for move in mon.moves if move))) for mon in s.party)
    balls = {ITEMS[name] for name in ('POKE_BALL', 'GREAT_BALL', 'ULTRA_BALL')}
    return repr((party, sorted(item for item, count in s.items if count and item in balls)))
# Goals the adventure runs for a project while the project stays chosen.
SUPPORT_TRIPS = ('heal', 'restock', 'party_box', 'party_upgrade')


def place(map_id):
    """The map as the player reads it, e.g. Seafoam Islands B3F, not SeafoamIslandsB3F."""
    return MAP_NAMES.get(map_id) or WORLD[map_id]['name']


def held_count(snapshot, species):
    stored = snapshot.stored_pokemon
    boxed = [(sid, level) for box, sid, level, nick in stored] if stored else snapshot.boxed_pokemon
    return sum(mon.species == species for mon in snapshot.party) + sum(sid == species for sid, level in boxed)


GIFT_METHODS = {'gift', 'fossil'}


@lru_cache(maxsize=None)
def gift_species(version):
    """Species this version gives only as a gift or fossil, with the forms they evolve into."""
    from ..milestones import ancestors
    rows = {int(k): v for k, v in DATA['versions'].get(version, {}).items()}

    def origin(sid):
        if rows.get(sid):
            return sid
        return next((parent for parent in sorted(ancestors(sid) - {sid}) if rows.get(parent)), None)

    return frozenset(sid for sid in SPECIES if (root := origin(sid)) is not None
                     and {source['method'] for source in rows[root]} <= GIFT_METHODS)


PORYGON_COINS = {'red': 9999, 'blue': 6500, 'yellow': 9999}
# The Celadon Game Corner clerk sells 50 coins for 1000 a time.
COINS_PRICE = 1000
SNORLAX = next(sid for sid, row in SPECIES.items() if row['dex'] == 143)
# The Route 12 Snorlax, woken with the Poké Flute. Walking reopens it after the first battle.
SNORLAX_SOURCE = {'map': MAPS['ROUTE_12'], 'method': 'static', 'fragment': 'SNORLAX',
                  'flag': 'EVENT_BEAT_ROUTE12_SNORLAX'}
# The story walks around the other one, which sleeps at the top of Cycling Road.
SECOND_SNORLAX = dict(SNORLAX_SOURCE, map=MAPS['ROUTE_16'], flag='EVENT_BEAT_ROUTE16_SNORLAX')


def snorlax_project(project):
    return bool(project and project.get('method') == 'static' and project.get('fragment') == 'SNORLAX')


# The balls in the bag to wake Snorlax with: the shop's full stock, five more than the reserve of ten.
WAKE_BALLS = 15


def wake_balls_short(s):
    """The balls to buy before Snorlax is woken. The battle keeps the Master Ball for a legendary."""
    return max(0, WAKE_BALLS - sum(qty for item, qty in s.items if item in BALL_ITEMS and item != ITEMS['MASTER_BALL']))


def can_wake(s):
    """Whether Snorlax may be woken, since a game has no other: with room for the catch and balls to throw."""
    return s.can_catch and not wake_balls_short(s)


def legendary_project(project):
    return bool(project and project.get('method') == 'static'
                and (SPECIES.get(project.get('species'), {}).get('dex') in (144, 145, 146, 150)
                     or project.get('fragment') in ('ARTICUNO', 'ZAPDOS', 'MOLTRES', 'MEWTWO')))


RODS = {'OLD_ROD': 'VERMILION_OLD_ROD_HOUSE', 'GOOD_ROD': 'FUCHSIA_GOOD_ROD_HOUSE', 'SUPER_ROD': 'ROUTE_12_SUPER_ROD_HOUSE'}
TRADE_NPCS = {'ROUTE_2_TRADE_HOUSE':'GAMEBOY_KID', 'VERMILION_TRADE_HOUSE':'LITTLE_GIRL',
              'ROUTE_18_GATE_2F':'YOUNGSTER', 'CERULEAN_TRADE_HOUSE':'GAMBLER'}


def name(sid):
    return SPECIES.get(sid, {}).get('name', 'Unknown').replace('_', ' ').title()


def hunt_method(project):
    """The encounter method for the log lines, a fish project's by its rod (good rod), or None."""
    project = project or {}
    method, rod = project.get('method'), project.get('rod')
    return rod.lower().replace('_', ' ') if method == 'fish' and rod else method


def dex(sid):
    return SPECIES.get(sid, {}).get('dex', 0)


def catalogue_title(project, title, owned):
    """What the goal catalogue calls ``project``, whatever the place. ``title`` serves a kind with no target."""
    method, sid = project['method'], project.get('species')
    if method == 'train':
        return f'Train {name(project["parent"])} to {project["target_level"]}'
    if sid is None or method not in CATCH_MODES + ('gift', 'trade', 'fossil', 'prize', 'evolve'):
        return title
    who = name(sid)
    if legendary_project(project):
        return f'Get {who}'
    if method == 'evolve':
        if project.get('upgrade_evolution') and not project.get('spare'):
            return f'Better {who} (evolve {name(project["parent"])})'
        return f'Evolve {name(project["parent"])} into {who}'
    if project.get('present'):
        return f'Catch {who} to give to a linked game'
    if project.get('partner'):
        return f'Catch another {who} (partner needed)'
    if project.get('shiny'):
        return f'Hunt a shiny {who}'
    if project.get('dv_hunt'):
        return f'Better {who} (DV hunt)'
    if dex(sid) not in owned:
        return f'{MISSING_VERBS.get(method, "Get")} {who} (missing entry)'
    if project.get('needed_capture'):
        return f'Catch another {who} (partner needed)'
    return f'Get another {who}'


def storage_exchange_possible(s):
    """Taking a Pokemon out needs a free party slot, or somewhere to deposit a reserve first."""
    return len(s.party) < 6 or not s.box_full or s.next_free_box is not None


CATCH_MODES = ('grass', 'surf', 'fish', 'safari', 'static')
MISSING_VERBS = {**dict.fromkeys(CATCH_MODES, 'Catch'), 'trade': 'Trade for'}
BALL_ITEMS = tuple(ITEMS[n] for n in ('POKE_BALL', 'GREAT_BALL', 'ULTRA_BALL', 'MASTER_BALL'))
# The battle keeps the Master Ball for a legendary, so it counts for no other catch.
SPARE_BALL = Can('throw')
LEGENDARY_BALL = Can('throw at a legendary')
HUNT_BALLS = Count(tuple(ITEMS[n] for n in ('POKE_BALL', 'GREAT_BALL', 'ULTRA_BALL')), 5)
SAFARI_ENTRY = Need(money=800)
NEED_WORDS = {Can('catch'): 'room to keep a catch', SPARE_BALL: throws.spare_words(1),
              LEGENDARY_BALL: throws.spare_words(1), Can('surf'): 'a Pokémon that can use Surf',
              Can('take'): 'room to take it', HUNT_BALLS: 'five Poké Balls',
              **{Item(ITEMS[rod]): 'the ' + rod.replace('_', ' ').title() for rod in RODS}}
NO_STEP = decide.Failure(decide.NOT_NOW, 'it cannot start from here yet')
NO_PARTNER = decide.Failure(decide.NOT_NOW, 'no Pokémon to trade for it yet')
# The stand-down of a returned trade's hunt for the species it asks for.
PARTNER_KEY = 'partner:%d'
TOO_STRONG = decide.Failure(decide.NOT_NOW, 'the wild Pokémon there are too strong for the party')
DEFERRED = decide.Failure(decide.NOT_NOW, 'it waits for a new move, party member or ball to catch it')
NO_WAKE_BALLS = decide.Failure(decide.NOT_NOW, f'it needs {WAKE_BALLS} Poké Balls, or the money for them')
NO_BETTER = decide.Failure(decide.NOT_NOW, 'not even a perfect wild copy would be kept over the copies held')
KEEPS_NONE = decide.Failure(decide.NOT_NOW, 'the PC would keep no copy this hunt could meet')
OTHER_PLACE = decide.Failure(decide.NOT_NOW, 'another place for it comes first')
UNRATED = decide.Failure(decide.NOT_NOW, 'the copies held cannot be rated, so a better copy has no price')


def needs(found):
    words = [NEED_WORDS.get(condition, 'something it needs') for condition in found.missing]
    if found.shortfall is not None:
        words.append('more money')
    return decide.Failure(decide.NEEDS, 'needs ' + ' and '.join(words))


class CollectionWorld:
    """What a collection source asks of a Red, Blue or Yellow snapshot and the route planner. ``full`` says no catch
    has a place (full)."""

    def __init__(self, snapshot, nav, full=False):
        self.snapshot = snapshot
        self.full = full
        self.nav = nav
        self.counts = dict(snapshot.items)

    def has_item(self, item):
        return bool(self.counts.get(item))

    def item_count(self, item):
        return self.counts.get(item, 0)

    def has_badge(self, badge):
        return bool(self.snapshot.badges & badge)

    def event(self, flag):
        return event_set(self.snapshot.event_flags, flag)

    def reachable(self, place):
        return True

    def can(self, action):
        if action == 'catch':
            return self.snapshot.can_catch and not self.full
        if action in ('throw', 'throw at a legendary'):
            return throws.spare_throw(1, sum(self.item_count(item) for item in BALL_ITEMS
                                             if action != 'throw' or item != ITEMS['MASTER_BALL']))
        if action == 'surf':
            return self.nav.can_surf
        if action == 'take':
            return storage_exchange_possible(self.snapshot) and not last_place(catch_room(self.snapshot))
        raise ValueError(f'unknown action {action}')


def source_requires(source, owned):
    mode = source['method']
    conditions = ()
    if mode in CATCH_MODES:
        # The Safari Zone gives its own balls, so any ball in the bag still opens it.
        conditions += (Can('catch'), LEGENDARY_BALL if legendary_project(source) or mode == 'safari' else SPARE_BALL)
    if mode == 'surf':
        conditions += (Can('surf'),)
    if mode == 'fish':
        conditions += (Item(ITEMS[source['rod']]),)
    if mode in ('gift', 'fossil'):
        conditions += (Can('take'),)
    if mode in REPEATABLE and mode != 'safari' and owned:
        conditions += (HUNT_BALLS,)
    return Requirements(conditions, SAFARI_ENTRY if mode == 'safari' else Need())


def partner_exchange_possible(s):
    """A stored partner joins a full party only when some reserve may be deposited for it. Field-move
    holders, Yellow's Pikachu and the strongest battler stay."""
    from .team import reserve_to_deposit
    return storage_exchange_possible(s) and (len(s.party) < 6 or reserve_to_deposit(s) is not None)


def copy_order(mon, index):
    """Trainee pick sort key. ``index`` is the slot among the party rows."""
    box = mon.get('box')
    return (-(mon.get('experience') or 0), box is not None, index if box is None else box, mon.get('position') or 0)


def champion(s):
    return s.hall_of_fame_count > 0 or event_set(s.event_flags, 'EVENT_BEAT_CHAMPION_RIVAL') or s.map == MAPS['HALL_OF_FAME']


# Encounter tiles by (map, method), kept with the map they were read from so a swapped map is read afresh.
_TILES = {}


def tiles(source):
    w = WORLD[source['map']]
    key = source['map'], source['method']
    held = _TILES.get(key)
    if held is None or held[0] is not w:
        held = _TILES[key] = w, _walk(source['map'], w, source['method'])
    return held[1]


def _walk(map_id, w, mode):
    if mode == 'fish':
        points = []
        for y, row in enumerate(w['tiles']):
            for x, tile in enumerate(row):
                if tile not in w['passable'] or tile in (0x14,0x32,0x48):
                    continue
                for direction, (dx,dy) in DIRS.items():
                    if 0 <= y+dy < w['height'] and 0 <= x+dx < w['width'] and w['tiles'][y+dy][x+dx] in (0x14,0x32,0x48):
                        points.append((map_id, x, y, direction))
        return tuple(points)
    water = (0x14,0x32,0x48)
    grass = GRASS_TILES.get(w['tileset'])
    return tuple((map_id,x,y,None) for y,row in enumerate(w['tiles']) for x,tile in enumerate(row)
                 if (tile in water if mode == 'surf'
                     else tile == grass if grass is not None
                     else tile in w['passable'] and tile not in water)
                 and not any(warp[:2] == [x,y] for warp in w['warps']))


@lru_cache(maxsize=200)
def training_targets(version, level):
    sources = [source for rows in DATA['versions'].get(version, {}).values() for source in rows
               if source['method'] == 'grass' and source['level'] <= max(3, level - 3)
               and not WORLD[source['map']]['symbol'].startswith('CERULEAN_CAVE')]
    best = max((source['level'] for source in sources), default=0)
    maps = tuple(sorted({source['map'] for source in sources if source['level'] >= max(2, best - 8)}))
    return _training_map_targets(maps)


@lru_cache(maxsize=200)
def evolution_training_targets(version, level):
    maps = tuple(source['map'] for rows in DATA['versions'].get(version, {}).values()
                 for source in rows if source['method'] == 'grass'
                 and max(2, level - 12) <= source['level'] <= max(3, level - 3)
                 and not WORLD[source['map']]['symbol'].startswith('CERULEAN_CAVE'))
    return _evolution_training_map_targets(maps)


@lru_cache(maxsize=200)
def _evolution_training_map_targets(maps):
    # The set's order decides routing tie breaks, so it stays unsorted.
    return tuple(set(target for map_id in maps for target in _training_tiles(map_id)))


@lru_cache(maxsize=256)
def _training_tiles(map_id):
    return tuple(target[:3] for target in tiles({'map': map_id, 'method': 'grass'}))


@lru_cache(maxsize=200)
def _training_map_targets(maps):
    return tuple(sorted({target for map_id in maps for target in _training_tiles(map_id)}))



def training_family(sid):
    family = {sid}
    for _ in range(2):
        family.update(evo['species'] for parent in tuple(family) for evo in EVOS.get(parent, [])
                      if evo['method'] == 'level')
    return sorted(family)


def level_stages(sid):
    """Pokédex numbers of the later level stages, the last stage last, or its own when none is left."""
    later = [] if dex(sid) in REFUSES_EVOLUTION else [other for other in training_family(sid) if other != sid]
    # The family is in internal id order. A later stage has fewer stages ahead.
    later.sort(key=lambda other: -len(training_family(other)))
    return [dex(other) for other in later] or [dex(sid)]


def enters_day_care(mon):
    """Whether ``mon`` may walk to 100 at the Day Care, which neither evolves a Pokémon nor asks it to
    learn a move."""
    from .battle import HM_MOVES
    sid, level, moves = mon['species'], mon['level'], mon['moves']
    return (level < 100 and not HM_MOVES & set(moves)
            and not any(evo['method'] == 'level' for evo in EVOS.get(sid, []))
            and not any(learned > level and move not in moves for learned, move in SPECIES[sid]['learnset']))


def seat_reference(project):
    """The partner reference of the member a Day Care errand lends its seat from."""
    return {'trainee_key': project['seat_key'], 'family': project['seat_family'],
            'trainee_nick': project['seat_nick'], 'scoped_partner': True}



PLATEAU_MAPS = frozenset(MAPS[name] for name in ('INDIGO_PLATEAU', 'INDIGO_PLATEAU_LOBBY', 'ROUTE_23',
                                                 'VICTORY_ROAD_1F', 'VICTORY_ROAD_2F', 'VICTORY_ROAD_3F'))


class Draw:
    def __init__(self, s, nav, skipped, rated, let_go=None):
        self.s, self.nav, self.skipped = s, nav, skipped
        self.rated = rated
        self.bag = dict(s.items)
        self.individuals = [dict(asdict(mon), box=None) for mon in s.party] + s.storage_entries()
        self.counts = Counter(mon['species'] for mon in self.individuals)
        self.distance_to = nav.distance_lookup((s.map, s.x, s.y), s.frame)
        self.candidates, self.travel, self.labels = [], {}, {}
        # hunt_rating, keeps_worst_copy and keeps_better, by species.
        self.hunted, self.kept, self.swaps = {}, {}, {}
        self.leaves = {}
        # The sources that lack only money or the balls it buys.
        self.unfunded = []
        # The levels of the best copies that can train toward 100 beside one that is there, by species.
        self.leads = {}
        # Percent, by species.
        self.best_tails = {}
        for mon in self.individuals:
            tail = rarity(mon)
            if tail is not None:
                self.best_tails[mon['species']] = min(self.best_tails.get(mon['species'], 1), tail)
        for sid, best in self.best_tails.items():
            self.best_tails[sid] = to_beat(best, (let_go or {}).get(group_key((dex(sid), 0)))) * 100

    @property
    def bars(self):
        return {sid: bar for sid, (_, bar) in self.hunted.items() if bar is not None}

    def skip(self, project, failure):
        if self.skipped is not None:
            self.skipped.setdefault(kinds.rules(project['method']).key(project), (project, failure, None))

    def catch_rated(self, extra):
        return self.rated().adding(extra)

    def keeps_better(self, sid):
        """Whether the battle keeps a wild copy only just better than the best one held."""
        if sid not in self.best_tails:
            return False
        if sid not in self.swaps:
            dvs = families().roll_within(sid, self.best_tails[sid] / 100 / RARITY_STEP)
            self.swaps[sid] = improves(self.s, sid, dvs, self.catch_rated)
        return self.swaps[sid]

    def hopeless(self, sid, source):
        key = (sid, source['level'], source['map'] == MAPS['POWER_PLANT'])
        if key not in self.leaves:
            self.leaves[key] = leaves_wild(self.s.party, self.s.items, sid, source['level'], source['map'],
                                           missing=dex(sid) not in self.s.owned)
        return self.leaves[key]


class Collection:
    # trade_gives' (inputs, answer).
    _gives = (None, frozenset())

    def __init__(self):
        self.version = 'red'
        # A GoalRun or None.
        self.project = None
        self.remaining = 0
        # What the last read charged to the budget: (frames, project key, encounter_frames, project), or None.
        self.charged = None
        # The return the walk between expeditions goes on for, with its steps left, or None.
        self.walk = None
        # Why the last repeat_target refused its target, or None, and the refused copy's DV rarity.
        self.refusal = None
        self.refusal_roll = None
        self.last_frame = None
        # The host attaches the encounter odds and TM data once per adventure. Without the odds every catch
        # takes the unpriced estimate, and without the TM data no TM is taught.
        self.wild = None
        self.tm_moves = {}
        self.tm_compatible = {}
        # What the game looked like when the last plan found nothing to do. The plan is not drawn
        # again until something in it changes, or until the first blocked move is free.
        self.idle_token = None
        self.idle_until = math.inf
        self.report = {}
        self.report_key = None
        self.eevee_choice = 134
        self.dojo_choice = 106
        # The spare last begun, by identity. It stays in the party between its turns.
        self.begun_spare = None
        # pcvalue.Inputs.let_go. Replaced, never edited.
        self.let_go = {}
        # By event key, the copy caught for each returned trade still open (pcvalue.TRADE_HOLD). A row outlasts its hold,
        # so no trade hunts twice. Replaced, never edited.
        self.trade_holds = {}
        # The last trade with a linked adventure and the present for the next one (trade/presents.watched).
        self.present = None
        self.trade_preferences = lambda: {}
        # By identity. A copy with one never goes to the Day Care.
        self.release_requests = lambda: {}
        # Kept until the errand's last move, so setting the project aside never leaves the party a seat short.
        self.day_care_errand = None
        self.pc_rated = self.demand_rated
        self.history = []
        self.completed_champion = False
        self.league_appearances = {}
        self.project_maps = []
        self.project_flags = []
        self.progress_token = None
        self.was_in_battle = False
        self.director = AdventureDirector()
        self.milestones = {}
        # Whose turn it is among the bot's own work after the story.
        self.rotation = rotation.Rotation()
        # The clock each visit on offer was first seen at, by key, and the clock of the next look for one.
        self.visits_since, self.look_again = {}, 0
        # (The clock of the last visit, how many counted) of each place seen for fun, by its key in the table
        # (policies/sights.py), and the clock of the next look for one.
        self.sights, self.look_for_sight = {}, 0
        # The species of the last visit's plain catch (takes_plain).
        self.last_plain = None
        # Species left for a new move, member or ball, by throw_signature.
        self.deferred_catches = {}
        # The partners other adventures ask for, how many of those there are, and the extra shinies they would take
        # (pcvalue.Inputs.wanted). Never saved.
        self.peer_demand, self.peers, self.wanted_shinies = {}, 0, frozenset()
        # The policy context clock at the last step, in game frames that never rewind, so a reload neither
        # restarts nor stretches the waits counted on it. Never saved.
        self.clock = 0
        self.next_marathon = 0
        self.marathon_records = {}
        self.activity_events = []
        self.marathon_previous = None
        # (key, candidate, candidates it was weighed with by key) of the last project started. Never saved.
        self.weighed = None
        # The projects of the last draw that started one, best first, or None before the first. Never saved.
        self.ranking = None
        # The person's request queue (runtime/requests.py), or None in a run that takes no requests.
        self.requests = lambda: None
        # The queue version and project the requests were last weighed with, and the clock they are weighed
        # again at. Never saved.
        self.weighed_requests, self.weigh_again = None, 0
        # The queue version its Pokémon's levels were last read at, and the clock they are read again.
        self.levels_noted, self.note_again = None, 0
        # Whether the wild Pokémon of the battle under way is what the running hunt request asks for, None
        # before one was met. Never saved.
        self.met = None
        self.fair_dvs = fair_dvs.enabled
        # The bot's own project a request or a visit set aside, which resumes when neither can run.
        self.paused = None
        # The pick's weighing of the paused project, given back with it. Never saved.
        self.paused_weighed = None
        # Both describe the last draw. Never saved.
        self.finished = False
        self.only_filler = False

    def demand(self):
        return self.peer_demand

    def credit_short(self, family, s=None):
        """Whether ``family`` could still earn a level 100 credit the adventure lacks. Given ``s``, the credit
        of a copy walking at the Day Care counts as held."""
        held = set(self.milestones.get('level_100', ()))
        if getattr(s, 'daycare', None) is not None:
            held |= level_credit(s.daycare.species)
        return any(level_credit(relative) - held for relative in family)

    def teach_plan(self, s, mon):
        """The (machine, move slot) that lets a copy with too few attack uses train, 'wait' while the purse
        cannot cover that TM, or None (docs/design/finished-adventures.md section 3.1)."""
        from ..battle_power import battler
        from ..tm_shop import teach_first
        if not self.credit_short(training_family(mon['species']), s):
            return None
        partner = battler(mon)
        return None if partner is None else teach_first(partner, s, self.tm_moves, self.tm_compatible)

    def _hunt_refusal(self, draw, project, option):
        """Why a hunt for a better copy cannot be judged, or None. Its project keeps ``hunt_chance`` and ``hunt_F``
        for the log."""
        if not project.get('dv_hunt'):
            return None
        *_, project['hunt_chance'], project['hunt_F'] = hunt_terms(
            project, draw.travel.get(project['key']), draw.best_tails, draw.bars, self.wild)
        if project.get('partner'):
            return None
        species, inside = project['species'], getattr(draw.s, 'daycare', None)
        held = held_count(draw.s, species) or inside is not None and inside.species == species
        rated = draw.best_tails.get(species) is not None or not (rating_problem() or held)
        return None if rated and option.value > 0 else UNRATED

    def _shiny_hunts(self, draw):
        """A shiny hunt for each species held without one, at every place where one can appear."""
        if shiny_full(catch_room(draw.s), draw.rated):
            return
        s, reach, fair = draw.s, self._reach(draw, shiny_full), self.fair_dvs()
        have = {mon['species'] for mon in draw.individuals if is_shiny(mon)}
        for sid, source in self._open_sources(s, self.sources()):
            method = source['method']
            if (method in REPEATABLE and dex(sid) in s.owned and sid not in have
                    and queue.SHINY not in requests.unfair(fair, method)
                    # The battle leaves no shiny, so long odds are no reason against this hunt.
                    and self._source_refusal(draw, sid, source, reach(sid, source)) in (None, DEFERRED)):
                yield dict(source, species=sid, repeat=True, initial_count=held_count(s, sid), catch_goal=1,
                           shiny=True, aim='shiny', limit=HUNT_LIMIT)

    def _league_run(self, draw, works, unpaid):
        """A League run for the prize money the job whose turn is next needs, or []. The jobs of ``unpaid`` cannot
        start before it, so one whose run cannot start either leaves ``works``. Its experience is never worth a run,
        since training pays more (docs/design/finished-adventures.md section 1)."""
        from .ledger import funds_short
        while works:
            _, goal = works[0].item
            waits = any(goal is project for project in unpaid)
            if not waits and not (costs_money(goal) and funds_short(draw.s)):
                return []
            run = self._late(draw, {'method': 'rematch', 'hof_count': draw.s.hall_of_fame_count,
                                    'serves': {key: goal[key] for key in SERVED if key in goal}})
            if run or not waits:
                return run
            works.pop(0)
        return []

    def _pastime(self, draw):
        """What ``offers`` returns when no work and no trade is left, so the game never walks about to wait: a visit and
        a race in turn before their rest is over, and a League run when it trains a member (planning/league.trains)."""
        fun = [places.offer(row, self.clock) for row in places.due(sights.ROWS, self.sights, math.inf) if sights.ready(draw.s, row)]
        if self.marathon_open(draw.s, draw.nav):
            first = places.latest(self.sights) >= self.next_marathon - marathon.INTERVAL
            fun.insert(0 if first else len(fun), marathon.candidate())
        if league.trains(draw.s.party, power, self.director.monitor, self.clock):
            fun.insert(0, {'method': 'rematch', 'hof_count': draw.s.hall_of_fame_count})
        order = [found for project in fun for found in self._late(draw, project)]
        self.only_filler = bool(order)
        return [option for option, _ in order], {option.key: project for option, project in order}, draw.travel, draw.labels

    def day_care_offer(self, s, preferences):
        """The Day Care errand the draw offers after the Champion, or None.

        A full party lends the seat of a level 100 member, which the errand boxes first and gives back last,
        so the party is never left a seat short.
        """
        from ..battle_power import battler
        from ..tm_shop import RESERVE, teach_first
        from ..trade.preferences import identity
        from .team import reserve_to_deposit
        if not self.completed_champion or not partner_exchange_possible(s) or s.box_full and s.next_free_box is None:
            return None
        seat = {'seat_key': None}
        if len(s.party) >= 6:
            index = reserve_to_deposit(s, prefer_completed=True)
            lent = s.party[index] if index is not None else None
            if lent is None or lent.level < 100 or not identity(asdict(lent)):
                return None
            seat = {'seat_key': identity(asdict(lent)), 'seat_family': [lent.species], 'seat_nick': lent.nick}
            if len(self.partner_matches(s, seat_reference(seat))) != 1:
                return None

        def errand(mon, **fields):
            return {'method': 'day_care', 'trainee_key': identity(mon), 'parent': mon['species'],
                    'family': [mon['species']], 'trainee_nick': mon.get('nick', ''), 'scoped_partner': True,
                    **seat, **fields}
        if s.daycare is not None:
            inside = asdict(s.daycare)
            if s.daycare.level < 100 or not comes_home(catch_room(s)) or s.daycare_fee > s.money - RESERVE or not identity(inside):
                return None
            return errand(inside, mastery_needed=self.credit_short(training_family(s.daycare.species)))
        if s.money - RESERVE < DAY_CARE_FEE:
            return None
        reserve = league_rotation.select_reserve(s, preferences, self.league_appearances)
        kept = [identity(reserve)] if reserve is not None else []
        kept += [p.get('trainee_key') for p in (self.project, (self.paused or {}).get('project')) if p]
        kept += list(self.release_requests())
        raised = self.raised_kept(s, self.pc_rated(s))
        choices = []
        for index, mon in enumerate(s.storage_entries(), len(s.party)):
            key = identity(mon)
            if (not key or self.asked_for(mon) or not enters_day_care(mon) or any(other and same(key, other) for other in kept)
                    or preferences.get(key, {}).get('state') in ('offered', 'locked') or not raised(index)):
                continue
            project = errand(mon, mastery_needed=self.credit_short(training_family(mon['species']), s))
            if len(self.partner_matches(s, project)) != 1:
                continue
            partner = battler(mon)
            no_machine = not can_train(mon) and (
                partner is None or teach_first(partner, s, self.tm_moves, self.tm_compatible) is None)
            growth = SPECIES[mon['species']]['growth']
            left = experience_at_level(100, growth) - max(mon['experience'], experience_at_level(mon['level'], growth))
            choices.append(((not no_machine, -left * FRAMES_PER_EXPERIENCE, not project['mastery_needed']), project))
        return min(choices, key=lambda choice: choice[0])[1] if choices else None

    def lodger(self, s):
        """The errand that leaves a level 100 party member at the Day Care while everything is full and nothing may
        go, or None (pcvalue.lodges). day_care_offer takes it back once its place leaves the last one free."""
        from ..trade.preferences import identity
        from .team import reserves
        if not self.completed_champion or s.daycare is not None or storage_exchange_possible(s):
            return None
        rated = self.pc_rated(s)
        if any(map(may_go, rated)):
            return None
        for index in reserves(s, prefer_completed=True):
            mon = asdict(s.party[index])
            errand = {'method': 'day_care', 'lodger': True, 'trainee_key': identity(mon), 'parent': mon['species'],
                      'family': [mon['species']], 'trainee_nick': mon['nick'], 'scoped_partner': True, 'seat_key': None}
            if (lodges(rated[index]) and errand['trainee_key'] and not self.asked_for(mon)
                    and len(self.partner_matches(s, errand)) == 1):
                return errand
        return None

    @staticmethod
    def in_care(s, p):
        """Whether the copy of the errand ``p`` is at the Day Care."""
        from ..trade.preferences import identity
        return (s.daycare is not None and s.daycare.species in p['family']
                and same(identity(asdict(s.daycare)), p['trainee_key']))

    @staticmethod
    def goes_home(level, p):
        """Whether the errand ``p`` ends with its copy at home. A lodger's ends once it is at the Day Care, and a
        later errand brings it home."""
        return level >= 100 and not p.get('lodger')

    @staticmethod
    def day_care_move(s, p):
        """The next move of the Day Care errand ``p``: ('give', party index) or ('take', None) at the Day
        Care, ('deposit', party index) or ('withdraw', storage row) at a PC, None once it is done, or an
        Abandon when its copy or its seat went elsewhere. A ``return_leg`` only brings the lent seat home.
        """
        def seat_back():
            return Collection.seat_home(s, p)

        def seat_out():
            seats = Collection.partner_matches(s, seat_reference(p)) if p.get('seat_key') is not None else []
            index = seats[0].get('party_index') if len(seats) == 1 else None
            return ('deposit', index) if index is not None else Abandon('The member that lends its seat is gone')

        if p.get('return_leg'):
            return seat_back()
        if Collection.in_care(s, p):
            if not Collection.goes_home(s.daycare.level, p):
                return seat_back()
            return ('take', None) if len(s.party) < 6 else seat_out()
        copies = Collection.partner_matches(s, p)
        if len(copies) != 1:
            return seat_back() or Abandon('The copy for the Day Care is gone' if not copies
                                          else 'More than one copy matches the Day Care errand')
        copy = copies[0]
        index = copy.get('party_index')
        if Collection.goes_home(copy['level'], p):
            return ('deposit', index) if index is not None else seat_back()
        if s.daycare is not None:
            return seat_back() or Abandon('Another Pokémon is at the Day Care')
        if index is not None:
            return 'give', index
        return ('withdraw', copy) if len(s.party) < 6 else seat_out()

    @staticmethod
    def seat_home(s, p):
        """As day_care_move, the next move that brings home the lent seat, None unless it is in a box now."""
        from .team import reserve_to_deposit
        seats = Collection.partner_matches(s, seat_reference(p)) if p.get('seat_key') is not None else []
        if len(seats) != 1 or seats[0].get('party_index') is not None:
            return None
        if len(s.party) < 6:
            return 'withdraw', seats[0]
        room = reserve_to_deposit(s)
        return ('deposit', room) if room is not None else Abandon('No one in the party can make room for the lent seat')

    def demand_rated(self, s, extra=()):
        """The PC rated without plans or trade settings, for a Collection with no policy."""
        from .team import release_rated
        return release_rated(s, demand=self.demand(), extra=extra, let_go=self.let_go)

    def raised_kept(self, s, rated):
        """A test, by place in the party and then the boxes, of whether the PC would keep a copy after its
        levels. A copy with an unregistered species ahead always passes, since a better copy may never evolve."""
        from ..pcvalue import worth_levels
        from ..trade.preferences import identity
        given = self.trade_gives(s)

        def kept(index):
            entry = rated[index].entry
            sid = entry.record['species']
            stages = level_stages(sid)
            return (not s.owned.issuperset(stages)
                    or worth_levels(rated, entry, stages, identity(entry.record) in given,
                                    experience_at_level(100, SPECIES[sid]['growth'])))
        return kept

    def set_demand(self, requests, peers=0, shinies=frozenset()):
        """Replace the partners the ``peers`` other adventures ask for and the extra ``shinies`` they would take. An
        empty note withdraws every request.

        Adventures play at different speeds, so only the host's wall clock can withdraw the requests of a
        silent coordinator (runtime/participant.py, COORDINATOR_SILENCE_SECONDS)."""
        self.peer_demand, self.peers, self.wanted_shinies = dict(requests), peers, shinies

    def keeps_worst_copy(self, s, species, rated=None):
        """Whether the catch rule keeps even the worst wild copy, as a hunt for a linked adventure needs. The
        offer and the battle must ask the same test. Gen II's twin is release.hunt_keeps."""
        from ..pcvalue import WORST_WILD
        return catch_worth(s, species, WORST_WILD, rated or (lambda extra: self.pc_rated(s, extra=extra))).keep

    def repeat_target(self, species, map_id=None, snapshot=None, dvs=None, rated=None, watch=None):
        """The species a wild battle should catch as a repeat, or None. Given ``snapshot`` and the wild
        ``dvs``, only a copy the PC would keep."""
        project = self.project or {}
        met = self.meet(snapshot, species, dvs)
        if met is not None:
            self.refusal = self.refusal_roll = None
            return species if met else None
        target = self._sought(project, species, map_id)
        self.refusal = self.refusal_roll = None
        if self._any_copy(project, species, map_id, snapshot):
            return species
        partner = bool(project.get('partner')) and target == project.get('species')
        found = (target == species and snapshot is not None and dvs is not None
                 and catch_worth(snapshot, species, dvs, rated, watch, partner))
        if found and not found.keep:
            self.refusal, self.refusal_roll = found.reason, found.rarity
            # A trainer's copy is neither a hunt's target nor a return, so only a wild battle's refusal
            # ends a hunt or closes a return.
            wild = snapshot.in_battle == 1
            if (wild and project.get('needed_capture') and project.get('repeat') and target == project.get('species')
                    and dex(species) in snapshot.owned and not self.keeps_worst_copy(snapshot, species)):
                # Read by _early_end once out of the battle, so the hunt's frames are booked.
                project['unkept'] = True
            if wild and dex(species) in getattr(self, 'returned_legendaries', ()):
                # Close the return so neither the plan nor the retry timers bring back a refused legendary.
                self.declined_returns = getattr(self, 'declined_returns', set()) | {dex(species)}
                self.returned_legendaries = set(self.returned_legendaries) - {dex(species)}
            return None
        return target

    def _any_copy(self, project, species, map_id, snapshot):
        """Whether ``species`` is caught here whatever the PC would keep."""
        return self.woke(species, map_id) or presents.sought(self, project, species, snapshot)

    def woke(self, species, map_id):
        """Whether ``species`` is the Snorlax this project woke. A game has no other, so it is caught whatever the
        PC thinks of a second copy."""
        project = self.project or {}
        return snorlax_project(project) and (species, map_id) == (project.get('species'), project['map'])

    def lacks_spare(self, s, species):
        """Whether a second copy of ``species`` is wanted to trade, and the boxes take it without a release."""
        from .. import pcvalue
        from .team import storage_headroom
        return (dex(species) in s.owned and held_count(s, species) < pcvalue.ROLE_COPIES
                and not pcvalue.catch_visit(storage_headroom(s)))

    def takes_plain(self, s, species, steps):
        """Whether a visit to the Safari Zone catches ``species`` though the PC would let it go again: one Pokémon a
        visit, not of the last one's species. An entry can use up its 30 balls, so while something is missing there
        they wait for it. A visit with no place left ends, so the last one waits for the end of its ``steps``."""
        project = self.project or {}
        if (project.get('method') != 'safari_visit' or project.get('needed_capture') or species == self.last_plain
                or plain_caught(project, s) or not visit_room(s) or open_room(s) < 2 and steps > LAST_STEPS):
            return False
        project['plain'] = [species, held_count(s, species)]
        return True

    def _keep_plain(self, project, s):
        """Note the plain catch of a visit that ends."""
        if plain_caught(project, s):
            self.last_plain = project['plain'][0]

    def visit_waits_for_box(self, s):
        """Whether the visit under way changes the box before it pays."""
        project = self.project or {}
        return (project.get('method') == 'safari_visit' and not project.get('entered')
                and open_room(s) < min(VISIT_ROOM, next_box_room(s)))

    def _sought(self, project, species, map_id):
        """The species a battle with ``species`` on ``map_id`` may catch again, or None."""
        if (dex(species) in getattr(self, 'returned_legendaries', ()) or project.get('method') == 'safari_visit'
                or project.get('dv_hunt') and map_id == project.get('map')):
            return species
        return project.get('species') if project.get('repeat') else None

    def meet(self, s, species, dvs):
        """Whether the running hunt request asks for the wild ``species`` with ``dvs``, or None when it asks for no
        such species. The first decision of a battle settles it, since a Transform changes both."""
        request = getattr(self.requests(), 'active', None)
        if (request is None or request.kind != queue.HUNT or s is None or dvs is None or s.in_battle != 1
                or (self.project or {}).get('request') != request.id or dex(species) != request.target['species']):
            return None
        if self.met is None:
            self.requests().saw()
            self.met = requests.matches(request.target, dvs)
            if self.met:
                self.project['met'] = {'species': species, 'dvs': list(dvs),
                                       'held': len(requests.copies(s, species, dvs) or ())}
        return self.met

    def asked_for(self, mon):
        """Whether a request names the held Pokémon ``mon``, so nothing may give it away."""
        asked = self.requests()
        return bool(asked) and asked.protects(mon)

    def asked_keys(self):
        """The trade keys of the held Pokémon the requests name, without a twin's tag."""
        return frozenset(requests.base(key) for key in getattr(self.requests(), 'keys', ()))

    def asks(self, inner=None):
        """Whether ``inner``, a new project's candidate, or else the project under way is a request's."""
        key = inner.key if inner is not None else self.project_key
        return bool(key) and requests.MARK in key

    def follow_requests(self, s, overworld):
        """Before each plan: note which request runs, end one whose catch is in, and drop a project whose
        request left the queue or whose catch would have no room, and the bot's own work with a queued Pokémon."""
        asked = self.requests()
        if not s.in_battle:
            self.met = None
        if overworld:
            self._note_levels(s, asked)
        if not self.completed_champion:
            for request in asked or ():
                asked.wait(request.id, queue.AFTER_CHAMPION)
            return
        if not s.in_battle:
            self._leave_queued(s)
        wanted = (self.project or {}).get('request')
        if wanted is None:
            return
        request = next((row for row in asked or () if row.id == wanted and row.rests is None), None)
        if request is not None and asked.running != wanted:
            asked.run(wanted)
        if not s.in_battle:
            self._follow(s, overworld, asked, request)

    def _follow(self, s, overworld, asked, request):
        """``follow_requests`` out of battle for the project under way, whose request may be gone."""
        if request is None:
            self.abandon('The request left the queue', stand_down=False)
        elif overworld and self.project.get('met'):
            self._caught(s, asked, request)
        elif (request.kind == queue.HUNT and not self.project.get('met')
              and full(catch_room(s), partial(self.pc_rated, s),
                       self.project.get('shiny') or dex(self.project['species']) not in s.owned)):
            self.abandon(requests.FULL_PC, stand_down=False)

    def _leave_queued(self, s):
        """End the bot's own work with a Pokémon a request asks for, whether it runs, is set aside or came with a
        save. It would change the Pokémon while the request waits. A lent Day Care seat still comes home."""
        if self._works_on_queued(s, self.project):
            self.abandon('Its Pokémon is in the request queue', stand_down=False)
        if self.paused and self._works_on_queued(s, self.paused['project']):
            self.paused = self.paused_weighed = None
        if self._works_on_queued(s, self.day_care_errand):
            leg = {**self.day_care_errand, 'return_leg': True}
            self.day_care_errand = {**leg, 'key': kinds.rules('day_care').key(leg)}

    def _works_on_queued(self, s, project):
        """Whether ``project`` is the bot's own work with a queued Pokémon. One inside the Day Care does not
        count, since its request waits for it to come out."""
        if (not project or project['method'] not in ('train', 'evolve', 'day_care') or project.get('request')
                or project.get('return_leg') or not getattr(self.requests(), 'keys', ())):
            return False
        return any(map(self.asked_for, self.partner_matches(s, project)))

    def _note_levels(self, s, asked):
        """Tell the queue the level of each Pokémon it asks for, again after an edit and once in a while."""
        if not asked or self.levels_noted == asked.queue.version and self.clock < self.note_again:
            return
        self.levels_noted, self.note_again = asked.queue.version, self.clock + requests.LOOK_AGAIN
        for request in tuple(asked):
            if key := request.key:
                found = self.partner_matches(s, {'trainee_key': requests.base(key), 'twin': key})
                if len(found) == 1:
                    asked.reached(request.id, found[0]['level'])

    def _note_level(self, project, mon):
        """Tell the queue the level of ``mon``, which its request's ``project`` works on."""
        asked = self.requests()
        if any(request.id == project.get('request') for request in asked or ()):
            asked.reached(project['request'], mon.level)

    def _caught(self, s, asked, request):
        """End the hunt ``request`` when the wanted copy its last battle met is held now."""
        met = self.project['met']
        found = requests.copies(s, met['species'], met['dvs'])
        if found is None:
            return
        self.project.pop('met')
        if len(found) > met['held']:
            self._end_project(self.project, True)
            asked.finish(request.id, requests.trade_key(s, found[-1]))

    def request_options(self, s, nav, kind, target):
        return requests.options(self, s, nav, kind, target)

    def _requests_now(self):
        """The requests that may start now. A paid entry of the Safari Zone is played to its end first."""
        return () if (self.project or {}).get('entered') else self.requests()

    def pick_request(self, s, nav):
        """The pick (``pick``) for the first request that can run, or None when the project under way goes on or
        none can. Each one before it waits with why."""
        asked = self._requests_now()
        if not asked:
            return None
        running = (self.project or {}).get('request')
        now = asked.queue.version, self.project_key
        if now == self.weighed_requests and self.clock < self.weigh_again:
            return None
        for request in tuple(asked):
            if request.id == running:
                asked.run(running)
                break
            found = queue.RESTS if request.rests is not None else self._weigh_request(s, nav, request)
            if found is requests.DONE:
                asked.finish(request.id)
            elif isinstance(found, str):
                asked.wait(request.id, found)
            else:
                return found
        else:
            asked.run(None)
        self.weighed_requests, self.weigh_again = now, self.clock + requests.LOOK_AGAIN
        return None

    def _weigh_request(self, s, nav, request):
        """The pick for ``request``, why it waits, or DONE."""
        passage = self.passage(s, nav.distance_lookup((s.map, s.x, s.y), s.frame))
        if passage is not None:
            return passage, None, partial(self._walk_out, request)
        found = requests.offer(self, s, nav, request)
        if not isinstance(found, tuple):
            return found
        project, travel = found
        goal = self.goal(s, project)
        if goal is None:
            return requests.NOT_NOW
        inner = requests.candidate(self, project, travel)
        return goal, inner, partial(self._take_up, s, nav, project, inner)

    def _walk_out(self, request):
        self._set_aside()
        self.requests().run(request.id)

    def _set_aside(self, why='A request goes first'):
        """Make room for a request or a visit. A request's own project before it ends, since only the bot's resumes."""
        if (self.project or {}).get('request'):
            self.abandon(why, stand_down=False)
        elif self.project:
            self.pause(why)

    def _take_up(self, s, nav, project, inner):
        self._set_aside()
        self._start(s, nav, project, None, (project['key'], inner, {inner.key: inner}))
        asked = self.requests()
        asked.run(project['request'])
        self.weighed_requests = asked.queue.version, self.project_key
        self.weigh_again = self.clock + requests.LOOK_AGAIN

    def state_dict(self):
        return {**{k:getattr(self,k) for k in ('project','remaining','eevee_choice','dojo_choice','history','completed_champion','league_appearances','project_maps','project_flags','visits_since','deferred_catches','next_marathon','marathon_records','activity_events','paused','day_care_errand','begun_spare','let_go','sights','last_plain','trade_holds','present')},
                'rotation': self.rotation.to_dict(),
                'director': self.director.state_dict(self.clock)}

    def defer(self, s, species):
        """Leave ``species`` uncaught until the party or the balls held change."""
        self.deferred_catches[str(species)] = throw_signature(s)

    def deferred(self, s, species):
        return self.deferred_catches.get(str(species)) == throw_signature(s)

    @property
    def project(self):
        return self._project

    @project.setter
    def project(self, record):
        if record and not isinstance(record, GoalRun):
            record = GoalRun.from_dict(record, kinds.rules(record['method']))
        self._project = record

    @property
    def project_key(self):
        return self.project.get('key', self.project['method']) if self.project else None

    def wait_for(self, found):
        """``found`` is step_events.next_return, or None while a project or another goal runs."""
        self.walk = found

    def plan_goal(self):
        """The goal while no project runs. The key never changes, since seeds and goal time follow it."""
        if not self.walk:
            return Goal('collect_plan', 'Plan the next adventure project',
                        'Choose between catching, evolving, training and exploring')
        steps = self.walk['steps']
        return Goal('collect_plan', f'Walk until the next {self.walk["name"]}, {steps:,} step{"s" * (steps > 1)} to go',
                    'Nothing else can be done now, and walking brings the next return', steps=steps)

    def hunt_runs(self):
        """The goal runs a search read may have charged, as they stand now (invariants.live)."""
        return (self.project,)

    def hunt(self):
        """(target dex, map or None for any, kind, 'better', 'shiny' or 'catch') of a project that catches wild
        Pokémon over and over, or None."""
        project = self.project or {}
        species = project.get('species')
        if not kinds.rules(project.get('method')).wild or not species:
            return None
        aim = project.get('aim') or ('better' if project.get('dv_hunt') and not project.get('partner') else 'catch')
        # The health clock tells hunts apart by the kind alone, and every DV hunt's ends in '.quality'.
        return dex(species), project.get('map'), project.get('method') + ('.quality' if project.get('dv_hunt') else ''), aim

    def encounter_frames(self):
        """The frames the running hunt expects from one wild battle of any species to the next, or None."""
        project = self.project or {}
        if project.get('method') not in REPEATABLE or project.get('map') is None or not project.get('species'):
            return None
        return cost.encounter_frames(self.wild, project['method'], project['map'], project.get('rod'))

    @property
    def remaining(self):
        """Frames left in the project's budget. Training and a marathon keep their own clock here."""
        project = self.project
        if project and budgeted(project):
            return project_budget(project) - self.director.monitor.spent(budget_key(project))
        return self._remaining

    @remaining.setter
    def remaining(self, frames):
        project = self.project
        if not (project and budgeted(project)):
            self._remaining = frames
            return
        self.director.monitor.set_spent(budget_key(project), project_budget(project) - frames)

    @property
    def idle_frames(self):
        """Frames the current project has gone without progress, as the director's monitor counts them."""
        key = self.project_key
        return self.director.monitor.spent(key) if key is not None else 0

    @idle_frames.setter
    def idle_frames(self, frames):
        key = self.project_key
        if key is not None:
            self.director.monitor.set_spent(key, frames)

    def clock_shift(self, data):
        """How far a save's marathon and pickup times move to count on the PlayClock. Only an older save, which
        timed them on its own ``elapsed`` frames, needs a move."""
        if 'elapsed' not in data:
            return 0
        return self.director.progress.now(data['elapsed']) - data['elapsed']

    def load(self, data):
        self.met = self.weighed_requests = self.levels_noted = None
        self.paused = data.get('paused')
        self.begun_spare = data.get('begun_spare')
        self.let_go = data.get('let_go', {})
        self.trade_holds = data.get('trade_holds', {})
        self.present = data.get('present')
        self.paused_weighed = None
        self.next_marathon = data.get('next_marathon', 0)
        self.marathon_records = data.get('marathon_records', {})
        self.activity_events = data.get('activity_events', [])
        self.deferred_catches = data.get('deferred_catches', {})
        self.day_care_errand = data.get('day_care_errand')
        for key in self.state_dict():
            if key in data and key not in ('director', 'remaining', 'rotation'):
                setattr(self,key,data[key])
        self.rotation = rotation.Rotation(data.get('rotation'))
        self.look_again = self.look_for_sight = 0
        self.sights = data.get('sights', {})
        self.next_marathon += self.clock_shift(data)
        # A reload keeps the frames each project spent, so the save's budget and idle count are taken
        # only when the director had no tables yet. Older saves kept the retry times beside it.
        fresh = self.director.load(data.get('director', {}), data.get('elapsed', 0), data.get('attempts'))
        if fresh and 'idle_frames' in data and 'progress' not in data.get('director', {}):
            self.idle_frames = data['idle_frames']
        if 'remaining' in data and (fresh or not (self.project and budgeted(self.project))):
            self.remaining = data['remaining']
        self.marathon_previous = None
        if self.eevee_choice not in (134, 135, 136):
            self.eevee_choice = 134
        if self.dojo_choice not in (106, 107):
            self.dojo_choice = 106
        if 'dojo_choice' not in data and self.project and self.project.get('method') == 'gift':
            chosen = dex(self.project.get('species'))
            if chosen in (106, 107):
                self.dojo_choice = chosen
        if self.project and self.project['method'] == 'train' and 'training_session' not in self.project:
            self.remaining = max(self.remaining, training.TRAINING_BUDGET)
            training.session(self.project)
        self.last_frame = None
        self.report_key = None
        self.progress_token = None
        self.was_in_battle = False
        self.idle_token = None

    def abandon(self, reason, stand_down=True, failure=None):
        """``stand_down`` False leaves the project free to start again at once.
        ``failure`` is the kind (planning/decide.py) its stand-down records."""
        if not self.project:
            return False
        project = self.project
        self.log_budget_end(project, reason)
        self.finish_marathon(False)
        label = project_label(project)
        progressed = made_progress(project)
        if stand_down:
            self.director.finish(project, self.clock, False, reason, progressed, failure=failure)
        self.history = (self.history + [f'Changed plan: {label}. {reason}'])[-6:]
        self.project = None
        self.remaining = 0
        self.idle_token = None
        self.project_maps = []
        self.project_flags = []
        self.progress_token = None
        return True

    def pause(self, why):
        """Set the running project aside for a request or a visit. Its counts stay on the monitor under its own keys, so it
        resumes with the frames it had left."""
        project = self.project
        project.pop('arrived', None)
        self.paused = {'project': project, 'remaining': self._remaining,
                       'project_maps': self.project_maps, 'project_flags': self.project_flags}
        self.paused_weighed = self.weighed
        self.history = (self.history + [f'Set aside: {project_label(project)}. {why}'])[-6:]
        self.project = None
        self.remaining = 0
        self.idle_token = None
        self.project_maps = []
        self.project_flags = []
        self.progress_token = None
        self.weighed = None

    def resume(self):
        paused, self.paused = self.paused, None
        self.project = paused['project']
        if not budgeted(self.project):
            self.remaining = paused['remaining']
        self.project_maps = list(paused['project_maps'])
        self.project_flags = list(paused['project_flags'])
        self.progress_token = None
        self.idle_token = None
        self.weighed, self.paused_weighed = self.paused_weighed, None
        self.history = (self.history + [f'Resumed: {project_label(self.project)}'])[-6:]

    def finish_marathon(self, finished):
        project = self.project
        if not project or project['method'] != 'marathon':
            return
        self.activity_events.append(marathon.finish(self.marathon_records, project, finished))
        self.next_marathon = self.clock + marathon.INTERVAL
        self.marathon_previous = None

    def take_activity_events(self):
        """Journal entries as events, and queued progress rows as they are, for the emulator to write."""
        from ..events import Event
        events = [row if 'progress' in row else Event(**row) for row in self.activity_events]
        self.activity_events = []
        return events

    @staticmethod
    def progress(project, s, new_flags):
        gains = project.get('gains', {})
        mark = [len(s.owned), gains.get('catches', 0), gains.get('experience', 0)]
        seen = project.setdefault('progress_mark', mark)
        events = tuple(ProgressEvent(kind) for kind, now, before in zip(('dex', 'catch', 'experience'), mark, seen)
                       if now > before)
        if new_flags:
            events += (ProgressEvent('flag'),)
        project['progress_mark'] = mark
        return events

    def spend_budget(self, project, delta, events):
        """Count ``delta`` frames against the project's budget, which any progress event gives back whole."""
        key, budget = budget_key(project), project_budget(project)
        monitor = self.director.monitor
        monitor.start(key, budget=budget)
        if events:
            outcome = 'reset by ' + ', '.join(event.kind for event in events)
            log.info(budget_line(project, outcome, monitor.spent(key) + delta))
        monitor.observe(key, delta, events)

    def log_budget_end(self, project, reason):
        if budgeted(project):
            spent = self.director.monitor.spent(budget_key(project))
            log.info(budget_line(project, f'ended ({reason})', spent))

    @staticmethod
    def support_trip(project, s, support, delta):
        """Whether this frame is part of a support trip the project started, or of the walk back from one.

        Those frames are not idle time. The walk back ends on the map the trip left from or the project's own
        map, or once it is longer than the trip and IDLE_BUDGET. A heal on the walk back extends the trip, so
        TRIP_CEILING cuts it: its frames then count, and no new trip starts, until the project is back.
        """
        trip = project.get('support_trip')
        if trip is not None and trip.get('cut'):
            if not support and s.map in (trip['map'], project.get('map')):
                project.pop('support_trip')
            return False
        if support:
            if trip is None:
                trip = project['support_trip'] = {'map': s.map, 'start': s.frame, 'frames': 0, 'return': 0}
            trip['frames'] += trip['return'] + delta
            trip['return'] = 0
        elif trip is None:
            return False
        elif s.map in (trip['map'], project.get('map')) or trip['return'] >= max(IDLE_BUDGET, trip['frames']):
            project.pop('support_trip')
            return False
        else:
            trip['return'] += 0 if s.in_battle else delta
        # A trip saved before it kept its start starts now.
        if s.frame - trip.setdefault('start', s.frame) >= TRIP_CEILING:
            trip['cut'] = True
            return False
        tally(project, 'support' if support else 'walk', delta)
        return True

    def observe(self,s, suspended=False, training_ready=True, training_active=None, overworld=True, support=False,
                settling=False, caught=None):
        if self.project and self.project.get('repeat') and caught is not None and caught == self.project.get('species'):
            # Counted even on a suspended step, since the PC visit that follows may release an older copy.
            self.project['receipts'] = self.project.get('receipts', 0) + 1
        raw = s.frame - self.last_frame if self.last_frame is not None else 0
        delta = max(0, min(progress_events.READ_FRAMES, raw))
        self.last_frame = s.frame
        # The walk between expeditions has no budget, so only its steps judge it.
        self.charged = (delta, None, None, None) if self.walk and not self.project else None
        self.completed_champion |= champion(s)
        self._read_dojo_choice(s)
        self.director.forget_expired(self.clock)
        if self.project:
            self._note_read(s, raw - delta, delta if suspended else 0)
            if not suspended or self.project.rules.own_clock:
                self._observe_project(s, delta, suspended, training_ready,
                                      training_ready if training_active is None else training_active,
                                      overworld, support, settling)
        self._settle_holds(s, settling)
        key = (s.owned, s.items, s.stored_pokemon, tuple((p.species,p.level) for p in s.party), s.event_flags, s.hidden_objects, self.completed_champion, self.version)
        if key != self.report_key:
            self.report_key = key
            self.report = self.describe(s)
            presents.watch(self, s)

    def _read_dojo_choice(self, s):
        for chosen, flag in ((106, 'EVENT_GOT_HITMONLEE'), (107, 'EVENT_GOT_HITMONCHAN')):
            if event_set(s.event_flags, flag):
                self.dojo_choice = chosen

    def _note_read(self, s, gap, suspended):
        """What a read tells the running project whether or not it is judged."""
        if s.all_fainted:
            # A blackout sends the party back to where it last healed and undoes switches on the way, such as
            # Victory Road's boulders, so the project's maps and flags count as new again.
            self.project_maps = [s.map]
            self.project_flags = list(s.event_flags)
        if budgeted(self.project):
            tally(self.project, 'gap', gap)
            if suspended:
                tally(self.project, 'suspended', suspended)
                self.project.pop('arrived', None)

    def _observe_project(self, s, delta, suspended, training_ready, training_active, overworld, support, settling):
        project = self.project
        away = self.support_trip(project, s, support, delta)
        spent = 0 if away else delta
        marathon_finished = project['method'] == 'marathon' and self._observe_marathon(project, s, delta, overworld)
        new_flags = self._new_flags(s)
        if project['method'] == 'train':
            trainee = self.trainee(s, project) if training_ready else None
            reason = self._observe_training(project, s, trainee, spent, training_active and not suspended)
        else:
            trainee = self._observe_evolving(project, s) if project['method'] == 'evolve' else None
            idle = self._idle(project, s, 0 if suspended else spent, away)
            reason = self._observe_expedition(project, s, idle, new_flags, away)
        # A shortcut that moves a Pokémon between the party and the boxes writes its new place before it
        # clears the old one, so for a frame the game holds it twice and the copy would count as a catch.
        # So no project is judged while a shortcut runs (``settling``).
        finished = (not settling
                    and project.rules.finished(kinds.View(self, s, trainee, marathon_finished), project))
        ending = self._early_end(project, s, finished, reason)
        self._charge(project, s, spent, new_flags, ending)
        if ending is not None:
            self.abandon(ending, stand_down=not trains_on(project, ending))
        elif finished or self._out_of_time(project, s):
            self._keep_plain(project, s)
            self._end_project(project, bool(finished))
        elif takes_turn(project) and not suspended:
            self.rotation.charge(delta)

    def _observe_marathon(self, project, s, delta, overworld):
        before = project['checkpoint']
        progressed, finished = marathon.observe(project, s, delta, self.marathon_previous, overworld)
        self.marathon_previous = s if s.valid else None
        if progressed:
            self.idle_frames = 0
        if before == 0 and project['checkpoint'] == 1:
            self.activity_events.append(marathon.start_event(project=project))
        self.activity_events += progress_events.checkpoints(before, project['checkpoint'], self.project_key,
                                                            project.get('race'))
        self.remaining -= delta
        return finished

    def _new_flags(self, s):
        """Whether the game set an event flag the project has not seen yet."""
        if len(self.project_flags) != len(s.event_flags):
            self.project_flags = list(s.event_flags)
        new = bool(int.from_bytes(s.event_flags) & ~int.from_bytes(self.project_flags))
        if new:
            self.project_flags = [now | before for now, before in zip(s.event_flags, self.project_flags)]
        return new

    @staticmethod
    def _count_experience(project, mon):
        """Book what ``mon`` gained since the project first saw it, and return the gains and whether they rose."""
        gains = project.setdefault('gains', {})
        before = gains.get('experience', 0)
        gains['experience'] = max(before, mon.experience - project.setdefault('initial_experience', mon.experience))
        return gains, gains['experience'] > before

    def _observe_training(self, project, s, trainee, spent, active):
        gained = arrived = False
        if trainee is not None:
            mon = s.party[trainee]
            project['parent'] = mon.species
            # Kept in the project so menu transitions and reloads cannot repeat the arrival.
            arrived = 'initial_experience' not in project
            gains, gained = self._count_experience(project, mon)
            gains['levels'] = max(gains.get('levels', 0), mon.level - project['initial_level'])
            self._note_level(project, mon)
        active = active and trainee is not None
        self.remaining, reason = training.observe(project, spent, self.remaining, active, gained, arrived)
        clock = project['training_session']
        self.idle_frames = clock['active_idle'] if active else clock['preparation_idle']
        return reason

    def _observe_evolving(self, project, s):
        """The member that evolves. Experience toward a level evolution counts as progress."""
        trainee = self.trainee(s, project)
        if trainee is not None:
            self._count_experience(project, s.party[trainee])
            self._note_level(project, s.party[trainee])
        return trainee

    @staticmethod
    def _idle(project, s, spent, led_away):
        """``spent``, or 0 while a hunt still walks to where it can meet something, at first or after it was
        ``led_away``. Its turn or its budget ends a walk that never arrives. A person's request has neither."""
        if not project.rules.wild or project.get('request'):
            return spent
        if led_away or s.map != project.get('map'):
            project.pop('arrived', None)
        elif s.in_battle or project.get('arrived') or any(spot[:3] == (s.map, s.x, s.y) for spot in tiles(project)):
            project['arrived'] = True
        return spent if project.get('arrived') else 0

    def _observe_expedition(self, project, s, spent, new_flags, away):
        """Why the expedition ends, or None. A map first reached on a support trip (``away``) is no new route."""
        token = (s.owned, s.badges, s.items, s.coins,
                 tuple(sorted((p.species, p.level, p.experience) for p in s.party)))
        moved = (self.progress_token is not None and token != self.progress_token
                 or new_flags or s.map not in self.project_maps and not away
                 or project.rules.battle_progress(project) and self.was_in_battle and not s.in_battle)
        self.director.monitor.start(self.project_key, budget=IDLE_BUDGET)
        # Time spent in a battle is not time lost wandering.
        idle = self.director.monitor.observe(self.project_key, 0 if s.in_battle else spent,
                                             (ProgressEvent('project'),) if moved else ())
        if s.map not in self.project_maps:
            self.project_maps.append(s.map)
        self.progress_token = token
        self.was_in_battle = bool(s.in_battle)
        return 'No encounter, training gain, or new route in two minutes' if idle.stand_down else None

    def _early_end(self, project, s, finished, reason):
        if isinstance(finished, Abandon):
            return finished.reason
        if s.in_battle or finished:
            return None
        if reason:
            return reason
        if project.get('unkept'):
            if not self.keeps_worst_copy(s, project['species']):
                return PEER_COPY_UNKEPT
            # A slot freed or the demand rose since the battle, so a battle would keep the copy
            # again and the hunt goes on.
            project.pop('unkept')
        return None

    def _charge(self, project, s, spent, new_flags, ending):
        """The read a project ends on counts like any other."""
        events = () if ending is not None else self.progress(project, s, new_flags)
        if budgeted(project):
            self.spend_budget(project, spent, events)
            if ending is None:
                # Progress clears the count, so it charges nothing. invariants.allowance marks the record capped.
                self.charged = (None if events or not spent
                                else (spent, self.project_key, self.encounter_frames(), project))
        if events:
            project.pop('budget_frames', None)

    def _out_of_time(self, project, s):
        if project.get('request') and project['method'] != 'marathon':
            # The request's own limit ends it.
            return False
        # A hunt never ends inside a battle, since that battle's catch is its point.
        waits = s.in_battle and (project['method'] == 'train' or project.rules.wild)
        return not waits and (self.remaining <= 0 or bool(project.get('capped')))

    def _end_turn(self, project):
        """Leave ``project`` to its next turn, with what it counted. Only a hunt with no end of its own gets a new
        budget."""
        if project.get('limit'):
            self.director.monitor.set_spent(budget_key(project), 0)
        self.finish_marathon(False)
        self.history = (self.history + [f'Its turn is over: {project.rules.label(project)}'])[-6:]
        self.project = None

    def _hold_partner(self, project):
        """Open the hold for the returned trade, or the present, that a partner hunt caught for. The hunt ends in the
        battle, before the copy is in the party or a box."""
        give = project['species']
        key = presents.KEY if project.get('present') else next((key for sid, rows in self.sources().items() for source in rows
                    if source['method'] == 'trade' and source['give'] == give
                    and (key := self.returned_event(sid, source))), None)
        if key:
            self.trade_holds = {**self.trade_holds, key: {'copy': None, 'since': self.clock, 'give': give,
                                                          'before': project['initial_count']}}

    def _settle_holds(self, s, settling):
        """Name the copy of each hold whose catch has come in, the spare it left."""
        from ..trade.preferences import identity
        for key, hold in self.trade_holds.items():
            if settling or hold['copy'] or held_count(s, hold['give']) <= hold['before']:
                continue
            if key == presents.KEY:
                presents.settle(self, s, hold)
                continue
            spare = trade_hold(self.pc_rated(s), dex(hold['give']), getattr(s, 'active_box', None))
            if spare:
                self.trade_holds = {**self.trade_holds, key: {**hold, 'copy': identity(spare)}}
            else:
                # Its trade waits on, and the next catch may be no spare either.
                self.trade_holds = {other: row for other, row in self.trade_holds.items() if other != key}
                self.director.monitor.stand_down(PARTNER_KEY % hold['give'], self.clock, progressed=True)

    def held_partners(self):
        """{event key: trade key} of the copies held for a returned trade, None for one not in yet."""
        return {key: hold['copy'] for key, hold in self.trade_holds.items()
                if key in getattr(self, 'returned_events', {}) and self.clock - hold['since'] < TRADE_HOLD}

    def _end_project(self, project, finished):
        reason = 'Target reached' if finished else 'Expedition time budget reached'
        self.log_budget_end(project, reason)
        # A project done or out of budget starts its next turn with the whole budget.
        self.director.monitor.set_spent(budget_key(project), 0)
        self.finish_marathon(finished)
        done = 'Completed' if finished else 'Will revisit'
        self.history = (self.history + [f'{done}: {project.rules.label(project)}'])[-6:]
        self.director.finish(project, self.clock, finished, reason, made_progress(project))
        self.project = None
        if finished and project.get('partner'):
            self._hold_partner(project)
        if finished and project['method'] == 'sight':
            self.sights = places.note(self.sights, sights.BY_KEY[project['sight']], self.clock, counted=True)
        if finished and project['method'] == 'marathon' and project.get('request'):
            self.requests().finish(project['request'])
        # A stone takes a minute, and one turn could use up every spare.
        if finished and project.get('spare'):
            self.rotation.stopped, self.begun_spare = True, None

    def gift_species(self):
        return gift_species(self.version)

    def sources(self):
        rows = {int(k):v for k,v in DATA['versions'].get(self.version, {}).items()}
        rows[SNORLAX] = [*rows.get(SNORLAX, ()), SNORLAX_SOURCE, SECOND_SNORLAX]
        return rows

    def returned_event(self, sid, source):
        for key, event in getattr(self, 'returned_events', {}).items():
            if key != 'fossil' and event['dex'] == dex(sid) and event['room'] == source['map']:
                return key
        return None

    def available(self,s,source):
        legendary = {'ARTICUNO': 144, 'ZAPDOS': 145, 'MOLTRES': 146, 'MEWTWO': 150}
        if legendary.get(source.get('fragment')) in getattr(self, 'closed_legendaries', ()):
            return False
        mode = source['method']
        bag = dict(s.items)
        if source.get('fragment') == 'ARTICUNO' and not any(70 in p.moves for p in s.party):
            return False
        if source.get('flag') in EVENTS and event_set(s.event_flags, source['flag']):
            return False
        if snorlax_project(source) and not (self.completed_champion and dict(s.items).get(ITEMS['POKE_FLUTE'])):
            # Before the League the story wakes Snorlax. Without the flute it cannot wake.
            return False
        if mode in ('gift','static'):
            objects = WORLD[source['map']]['objects']
            index = next((i for i,o in enumerate(objects) if source.get('fragment','') in o[4]),None)
            if index is not None and object_hidden(s, source['map'], index):
                return False
        # Yellow gives Bulbasaur to a trainer whose Pikachu is happy, and Squirtle after the Thunder Badge.
        if YELLOW and source.get('fragment') == 'MELANIE' and getattr(s, 'pikachu_happiness', 0) < 147:
            return False
        if YELLOW and source.get('fragment') == 'OFFICER_JENNY' and not s.badges & 4:
            return False
        if source['map'] in {MAPS['CERULEAN_CAVE_1F'], MAPS['CERULEAN_CAVE_2F'], MAPS['CERULEAN_CAVE_B1F']} and not self.completed_champion:
            return False
        if source.get('fragment') in ('HITMONLEE','HITMONCHAN'):
            return not any(event_set(s.event_flags,f) for f in ('EVENT_GOT_HITMONLEE','EVENT_GOT_HITMONCHAN'))
        if mode == 'fossil':
            return bool(bag.get(ITEMS[source['item']]) or event_set(s.event_flags,'EVENT_GAVE_FOSSIL_TO_LAB'))
        return True

    def describe(self,s):
        sources = self.sources()
        held = {p.species for p in s.party} | {sid for box,sid,level,nick in s.stored_pokemon}
        reachable = {sid for sid,rows in sources.items() if any(self.available(s,r) and r['method'] not in ('trade',) for r in rows)} | held
        # The unavailable starter families have no wild source in Red or Blue.
        for _ in range(4):
            for sid in tuple(reachable):
                if dex(sid) in REFUSES_EVOLUTION:
                    continue
                reachable.update(e['species'] for e in EVOS.get(sid,[]) if e['method'] != 'trade')
            for sid,rows in sources.items():
                if any(r['method']=='trade' and r['give'] in reachable for r in rows):
                    reachable.add(sid)
        entries = []
        for sid,mon in sorted(SPECIES.items(),key=lambda pair:pair[1]['dex']):
            d = mon['dex']
            parents = [(p,e) for p,rows in EVOS.items() for e in rows if e['species']==sid]
            if d in s.owned:
                status,reason = 'caught','Registered in the Pokédex'
            elif any(e['method']=='trade' for p,e in parents) and sid not in sources:
                status,reason = 'external','Requires a link trade'
            elif sid in reachable:
                status,reason = 'available','Available through encounters, gifts, trades, or evolution'
                if parents and not sources.get(sid):
                    reason = 'Evolve ' + name(parents[0][0])
            else:
                status,reason = 'unavailable','Requires another version, an unchosen gift, or a different acquisition method'
            if d == 151 and d not in s.owned:
                status,reason = 'external','Event Pokémon, not a normal encounter'
            if d == 137 and d not in s.owned:
                status,reason = 'available','Save coins for the Game Corner prize'
            if d in (134,135,136) and d not in s.owned and not any(dex(p)==133 for p in held) and any(i in s.owned for i in (134,135,136)):
                status,reason = 'unavailable','Requires another Eevee after the evolution choice'
            if status != 'caught' and d == 26 and YELLOW:
                status,reason = 'external','Pikachu refuses to evolve in Yellow. Raichu requires a link trade'
            if status != 'caught' and d in range(1,10) and not YELLOW:
                family = (d-1)//3
                if not any(i in s.owned for i in range(family*3+1,family*3+4)):
                    status,reason = 'external','Requires another starter through trading'
            rows = sources.get(sid,[])
            if status == 'unavailable' and any(r['method']=='static' for r in rows):
                reason = 'Encounter already resolved, or area not unlocked yet'
                if d in (144, 145, 146, 150) and any(
                        r.get('flag') and event_set(s.event_flags, r['flag']) for r in rows):
                    reason = 'Missed legendary encounter. Leave the area and prepare for its return'
                if d == 143 and event_set(s.event_flags, SNORLAX_SOURCE['flag']):
                    reason = 'Snorlax woke up and left. Walking brings it back to Route 12'
            entries.append({'dex':d,'name':name(sid),'species':sid,'status':status,'reason':reason,
                            'methods':sorted({r['method'] for r in rows})})
        evos = []
        for p in s.party:
            for e in EVOS.get(p.species,[]):
                if dex(e['species']) not in s.owned and dex(p.species) not in REFUSES_EVOLUTION:
                    evos.append({'from':p.nick or name(p.species),'to':name(e['species']), 'method':e['method'],
                                 'requirement':e['requirement'],'level':p.level})
        return {'phase':'Pokédex expeditions' if self.completed_champion else 'Adventure in progress',
                'caught':len(s.owned),'available':sum(e['status']=='available' for e in entries),
                'entries':entries,'evolutions':evos[:6], 'version':self.version}

    def details(self):
        return {**self.report,'hunt':self.project,'remaining_seconds':max(0,self.remaining//60),
                'history':self.history, 'director': self.director.summary(),
                'peer_requests': self.demand(),
                'training': training.details(self.project, self.remaining),
                'marathon': marathon.details(self.marathon_records, self.project),
                'reason':'Collect, evolve, train, and explore in bounded projects. Repeated failures wait longer before retrying.'}

    def marathon_due(self, s, nav):
        return self.clock >= self.next_marathon and self.marathon_open(s, nav)

    def marathon_open(self, s, nav):
        return marathon.closed(s, nav) is None and sum(self.director.completed.values()) >= 4

    def plan_token(self, s):
        """What the plan reads that can turn up a new project."""
        from .ledger import funds_short
        stood = self.director.monitor.stood_down()
        return (s.owned, s.items, s.stored_pokemon, tuple((p.species, p.level) for p in s.party), s.event_flags,
                s.map, frozenset(key for key in stood if self.director.waiting(key, self.clock)),
                self.clock >= self.next_marathon, funds_short(s), kinds.stone_sold(s),
                tuple(sorted(self.demand().items())))

    def choose(self, s, nav, rng, main):
        """The collection's goal against ``main``, starting a new project at once."""
        picked = self.pick(s, nav, rng, main)
        if picked is None:
            return None
        goal, _, start = picked
        if start is not None:
            start()
        return goal

    def candidate(self):
        key = (self.project or {}).get('key')
        if key is None or self.weighed is None:
            return None
        started, inner, built = self.weighed
        return inner if started == key else built.get(key)

    def pick(self, s, nav, rng, main):
        """The collection's pick against ``main`` as ``(goal, inner, start)``, or None.

        A new project is weighed here but not started. ``inner`` is its arbiter candidate, and the overworld
        decision runs ``start`` only when the step ends with the project's goal running. A project under
        way has nothing to start. A new project with no first goal starts at once.
        """
        # The draw costs about half a second, so it is skipped for the goals that go before any new project.
        if s.map in LEAGUE or not s.party or not s.owned or not event_set(s.event_flags,'EVENT_GOT_POKEDEX') or main.key.startswith(('heal','party_','teach_','restock','bike_voucher','bicycle','fly','bag_room')):
            return None
        if not self.completed_champion:
            # Catches and training the story needs come from story_goal.
            self.abandon('The story comes before side projects until the Champion is beaten')
            return None
        # Not in ``observe``, which sees an angler only in the middle of a cast.
        if self.project and self.rotation.over and takes_turn(self.project) and not s.in_battle:
            self._end_turn(self.project)
        asked = self._pick_visit(s, nav) or self._pick_between(s, nav)
        if asked is not None:
            return asked
        if self.project is None and self.paused is not None:
            self.resume()
        if self.project:
            goal = self.goal(s)
            return None if goal is None else (goal, None, None)
        if self.day_care_errand is not None:
            # A Day Care errand set aside before its last move takes the turn back, so a lent seat comes
            # home before anything else is drawn. While it stands down only its return leg runs, which
            # stands down under its own key.
            errand = self.day_care_errand
            rules = kinds.rules('day_care')
            move = self.day_care_move(s, errand)
            if move is None or isinstance(move, Abandon):
                self.day_care_errand = None
            else:
                run = errand
                if self.director.waiting(rules.key(errand), self.clock):
                    run = {**errand, 'return_leg': True}
                    run['key'] = rules.key(run)
                    if not isinstance(self.seat_home(s, run), tuple) or self.director.waiting(run['key'], self.clock):
                        run = None
                if run is not None:
                    self._start(s, nav, dict(run), None, None)
                    goal = self.goal(s)
                    return None if goal is None else (goal, None, None)
        token = self.plan_token(s)
        if token == self.idle_token and s.frame < self.idle_until:
            return None
        offered = self.offers(s, nav, rng)
        if isinstance(offered, Goal):
            return offered, None, None
        options, projects, travel, _ = offered
        if not options:
            # The plan is not drawn again until the game changes or the first blocked move is free. A block made
            # later only cuts routes, so it cannot turn up a project.
            waits = [until for until in nav.blocked.values() if until > s.frame]
            self.idle_token, self.idle_until = token, min(waits, default=math.inf)
            return None
        inner = options[0]
        project = projects[inner.key]
        project['expected_frames'] = pick_frames(project, travel.get(project['key']), self.wild)
        appearances =(self.league_rotation(s, project, self.league_appearances)
                       if project['method'] == 'rematch' else None)
        project['initial_owned'] = list(s.owned)
        goal = self.goal(s, project, appearances)
        start = partial(self._start, s, nav, project, appearances,
                        (project['key'], inner, {c.key: c for c in options}), [projects[c.key] for c in options])
        if goal is None:
            # The goal is read again after the start, as a prize the purse cannot pay for ends its budget.
            start()
            goal = self.goal(s)
            return None if goal is None else (goal, None, None)
        return goal, inner, start

    def _start(self, s, nav, project, appearances, weighed, ranking=None):
        self.ranking = ranking or self.ranking
        self.project = GoalRun.start(project, kinds.rules(project['method']))
        if project.get('dv_hunt') and 'hunt_chance' in project:
            log.info(values.PICK_LINE.format(kind='dv_hunt', species=name(project['species']), method=hunt_method(project),
                                             p=project['hunt_chance'], F=project['hunt_F']))
        if takes_turn(project):
            self.rotation.begin(turn(project))
        if project.get('spare'):
            self.begun_spare = project['trainee_key']
        if appearances is not None:
            self.league_appearances = appearances
        if project['method'] == 'marathon':
            self.next_marathon = self.clock + marathon.INTERVAL
            self.marathon_previous = None
        if project['method'] == 'rematch' and 'serves' not in project:
            self.director.monitor.rows(league.TRAINED)['last'] = self.clock
        if project['method'] == 'sight':
            self.sights = places.note(self.sights, sights.BY_KEY[project['sight']], self.clock)
        if project.get('present'):
            self.present = {**self.present, 'tried': self.clock}
        if project['method'] == 'day_care' and not project.get('return_leg'):
            self.day_care_errand = dict(project)
        self.idle_frames = 0
        self.project_maps = [s.map]
        self.project_flags = list(s.event_flags)
        self.progress_token = None
        # Any other project's budget lives on the monitor and keeps what it spent before.
        if self.project.rules.own_clock:
            self.remaining = self.project.rules.clock
        nav.path.clear()
        self.weighed = weighed

    @staticmethod
    def passage(s, distance_to):
        """The way back to Kanto through Victory Road when it is still shut, or None. Only a few species are
        reachable from its League side."""
        if (s.map not in PLATEAU_MAPS or not any(70 in mon.moves for mon in s.party)
                or distance_to(((MAPS['ROUTE_23'], 8, 138),)) is not None):
            return None
        return Goal('collect_passage', 'Return to Kanto for more hunting grounds',
                    'Open the way through Victory Road',
                    ((MAPS['ROUTE_23'], 8, 138),))

    def offers(self, s, nav, rng, skipped=None):
        """(options, projects by key, travel by key, labels by key) of the projects the plan can start now, in the
        order they come, or a Goal when the plan must first reopen Victory Road.

        ``skipped``, a dict, gets each project left out for now, by key, as ``(project, Failure, Candidate or
        None)``. A source the game will not offer again is left out of it too.
        """
        draw = Draw(s, nav, skipped, cache(partial(self.pc_rated, s)), self.let_go)
        passage = self.passage(s, draw.distance_to)
        if passage is not None:
            return passage
        lent = self.day_care_errand is not None and self.seat_home(s, self.day_care_errand) is not None
        self._draw_sources(draw)
        self._draw_evolutions(draw)
        self._draw_spares(draw)
        waiting = self._draw_training(draw, lent)
        self._draw_errands(draw)
        self._draw_items(draw)
        self._draw_places(draw, rng)
        for project in self._shiny_hunts(draw):
            self._add(draw, project)
        if (present := presents.project(self, draw)) is not None:
            self._add(draw, present)
        offered = self._weigh(draw, lent, waiting)
        return offered if offered[0] else self._pastime(draw)

    def _pick_visit(self, s, nav):
        """The pick for a short visit that is ready while a longer turn runs, or None. Its start sets the turn
        aside. A request that runs is dropped and taken up again, which keeps what it counted."""
        if (self.project is None or not leaves_for_visit(self.project) or s.in_battle or self.clock < self.look_again
                or self.day_care_errand is not None or self.project.get('request') and self.requests().last_level):
            return None
        self.look_again = self.clock + VISIT_LOOK
        draw = Draw(s, nav, None, cache(partial(self.pc_rated, s)), self.let_go)
        if self.passage(s, draw.distance_to) is not None:
            return None
        self._draw_sources(draw, short=True)
        self._draw_errands(draw)
        self._draw_items(draw)
        for option, project in self._visits_ready(draw):
            project['expected_frames'] = pick_frames(project, draw.travel.get(project['key']), self.wild)
            project['initial_owned'] = list(s.owned)
            goal = self.goal(s, project)
            if goal is not None:
                return goal, option, partial(self._interrupt, s, nav, project, option)
        return None

    def _pick_between(self, s, nav):
        """The pick for a request, or else for a place to visit. Neither ends a visit under way."""
        if self.project and visits(self.project):
            return None
        return self.pick_request(s, nav) or self._pick_sight(s, nav)

    def _pick_sight(self, s, nav):
        """The pick for a place to visit for fun (planning/sights.py), or None. No request waits for one."""
        if (s.in_battle or self.clock < self.look_for_sight or self.day_care_errand is not None
                or self.project is not None and (self.project.get('request') or not leaves_for_visit(self.project))):
            return None
        self.look_for_sight = self.clock + VISIT_LOOK
        distance_to = nav.distance_lookup((s.map, s.x, s.y), s.frame)
        for row in places.due(sights.ROWS, self.sights, self.clock):
            project = places.offer(row, self.clock)
            goal = self.goal(s, project)
            travel = distance_to(goal.targets) if sights.ready(s, row) else None
            if travel is not None:
                option = candidate(project, travel, {}, s.owned)
                return goal, option, partial(self._interrupt, s, nav, project, option)
        return None

    def _interrupt(self, s, nav, project, option):
        self._set_aside('A short visit goes first')
        self._start(s, nav, project, None, (project['key'], option, {option.key: option}))

    def _add(self, draw, project):
        key = kinds.rules(project['method']).key(project)
        if self.director.waiting(key, self.clock):
            draw.skip(project, decide.FAILURES.get(self.director.monitor.failure(key, self.clock), decide.STOOD_DOWN))
            return
        goal = self.goal(draw.s, project)
        if not goal or not goal.targets:
            draw.skip(project, NO_STEP)
            return
        distance = draw.distance_to(goal.targets)
        if distance is not None and project['method'] == 'train':
            preparation = distance + 80 if project.get('box') is not None else 0
            distance = draw.distance_to(training_targets(self.version, project['initial_level']))
            if distance is not None:
                distance = project['travel_distance'] = distance + preparation
        if distance is None:
            draw.skip(project, decide.NO_ROUTE)
            return
        draw.travel[key] = project.get('travel_distance', distance)
        draw.labels[key] = goal.title
        draw.candidates.append({**project, 'key': key})

    @staticmethod
    def _reach(draw, no_place=full):
        """What a species' source still needs, as a function. ``no_place`` says when one held already has no place. By
        default a wild one may then still be a better copy (better_full), but no ``partner`` for an in-game trade."""
        from .ledger import ledger
        room = catch_room(draw.s)
        held, missing = (CollectionWorld(draw.s, draw.nav, shut)
                         for shut in (no_place(room, draw.rated), full(room, draw.rated, True)))
        books = ledger()
        books.snapshot(draw.s, kinds=(MONEY,))

        better = CollectionWorld(draw.s, draw.nav)

        def needs_of(sid, source, partner=False):
            owned = dex(sid) in draw.s.owned
            swaps = (owned and held.full and no_place is full and source['method'] in REPEATABLE and not partner
                     and not better_full(room, draw.rated, partial(draw.keeps_better, sid)))
            return feasible(source_requires(source, owned), better if swaps else held if owned else missing, books,
                            key='collection')
        return needs_of

    def _draw_sources(self, draw, short=False):
        """``short`` draws only the visits."""
        s, sources, reach = draw.s, self.sources(), self._reach(draw)
        partners = () if short else self.partners_wanted(draw, sources, lambda sid, source: bool(reach(sid, source)))
        # The areas of the Safari Zone worth an entry, with whether a missing or asked for species lives there.
        searched, areas = set(), {}
        for sid, source in self._open_sources(s, sources):
            if short and not self._visit_source(sid, source):
                continue
            search_key = (sid, source['map'], source['method'], source.get('rod'))
            refusal = self._source_refusal(draw, sid, source, reach(sid, source, sid in partners))
            if refusal is not None:
                draw.skip(dict(source, species=sid), refusal)
            elif search_key not in searched:
                searched.add(search_key)
                project = self._source_project(draw, sid, source)
                refusal = self._rate_repeat(draw, project, sid in partners) or self._target_refusal(draw, project)
                self._draw_source(draw, project, refusal, areas)
        for area, needed in areas.items() if visit_room(s) else ():
            self._add(draw, {'method': 'safari_visit', 'map': area, 'needed_capture': needed})

    def _draw_source(self, draw, project, refusal, areas):
        """Offers one hunt, or notes in ``areas`` that a visit to the Safari Zone may bring its species."""
        safari = project['method'] == 'safari'
        # A better copy alone starts no visit. One that comes by is caught.
        if safari and (project['needed_capture'] and refusal is None or self.lacks_spare(draw.s, project['species'])):
            areas[project['map']] = areas.get(project['map'], False) or project['needed_capture']
        if refusal is not None:
            draw.skip(project, refusal)
        elif not safari or project['needed_capture'] or project.get('partner') or not visit_room(draw.s):
            self._add(draw, project)

    def _visit_source(self, sid, source):
        """Whether the project ``source`` becomes is a visit (visits)."""
        return bool(source['method'] in VISIT_METHODS or self.returned_event(sid, source)
                    or legendary_project({**source, 'species': sid}) and dex(sid) in getattr(self, 'returned_legendaries', ()))

    def _open_sources(self, s, sources):
        """(species, source) for each source the game still offers and the run has a use for."""
        returned_legendaries = getattr(self, 'returned_legendaries', ())
        dojo = getattr(self, 'returned_events', {}).get('dojo', {}).get('dex', self.dojo_choice)
        for sid, rows in sources.items():
            number = dex(sid)
            for source in rows:
                mode = source['method']
                again = (mode in REPEATABLE or mode == 'fossil' or source is SECOND_SNORLAX
                         or self.returned_event(sid, source)
                         or legendary_project(source) and number in returned_legendaries
                         or mode == 'gift' and number in (106, 107) and number == self.dojo_choice)
                if ((again or number not in s.owned) and self.available(s, source)
                        and not (mode == 'gift' and number in (106, 107) and number != dojo)):
                    yield sid, source

    def _source_refusal(self, draw, sid, source, found):
        from .ledger import cash_reserve
        s, mode = draw.s, source['method']
        if not found:
            if found.shortfall is not None or set(found.missing) == {HUNT_BALLS}:
                draw.unfunded.append(dict(source, species=sid))
            return needs(found)
        if mode == 'trade' and self._trade_give(draw, sid, source) is None:
            return NO_PARTNER
        short = wake_balls_short(s) if snorlax_project(source) else 0
        if short and s.money - cash_reserve(s) < short * PRICES[ITEMS['ULTRA_BALL']]:
            return NO_WAKE_BALLS
        if mode == 'grass' and source.get('level', 100) > max(p.level for p in s.party) + 3:
            return TOO_STRONG
        # A catch the battle would only run from waits too.
        if mode in ('grass', 'surf', 'fish') and (self.deferred(s, sid) or draw.hopeless(sid, source)):
            return DEFERRED
        return None

    def _trade_give(self, draw, sid, source, room=True):
        """The copy the in-game trade ``source`` takes now, or None. For a species already owned it is the first a
        release would let go (pcvalue.spares), and the trade waits without one. With ``room`` False a copy that waits
        for the boxes to fill or for a place to come out counts too."""
        s, give = draw.s, source['give']
        if dex(sid) not in s.owned:
            return self.trade_candidate(s, source, room)
        if draw.counts[give] < 2:
            return None
        from ..trade.preferences import identity
        from .team import storage_headroom
        if held := self.held_partners().get(self.returned_event(sid, source)):
            return self.trade_candidate(s, dict(source, give_key=held), room)
        found = (self.trade_candidate(s, dict(source, give_key=identity(mon)), room)
                 for mon in spares(draw.rated(), dex(give), storage_headroom(s) if room else 0, s.active_box))
        return next(filter(None, found), None)

    def _source_project(self, draw, sid, source):
        s, project, number, mode = draw.s, dict(source, species=sid), dex(sid), source['method']
        again = dict(repeat=True, initial_count=held_count(s, sid), catch_goal=1)
        event_key = self.returned_event(sid, source)
        if mode == 'trade':
            from ..trade.preferences import identity
            offered = self._trade_give(draw, sid, source)
            project.update(parent=source['give'], box=offered.get('box'), give_key=identity(offered))
        if event_key:
            project.update(again, event_return=event_key, needed_capture=number not in s.owned)
        elif (mode == 'fossil' or source is SECOND_SNORLAX) and number in s.owned:
            project.update(again)
        if legendary_project(project):
            project['legendary'] = True
            if number in getattr(self, 'returned_legendaries', ()):
                project.update(again, legendary_return=True, needed_capture=number not in s.owned)
        return project

    def _rate_repeat(self, draw, project, partner):
        """Say what a hunt that can be repeated is for, and return why it waits, or None."""
        if project['method'] not in REPEATABLE:
            return None
        s, sid = draw.s, project['species']
        project['needed_capture'] = dex(sid) not in s.owned
        if project['needed_capture']:
            return None
        # A copy a linked adventure lacks is hunted only while the battle would keep every copy it meets.
        if self.demand().get(dex(sid)):
            if sid not in draw.kept:
                draw.kept[sid] = self.keeps_worst_copy(s, sid, draw.catch_rated)
            project['needed_capture'] = draw.kept[sid]
        # A DV hunt ends at its first copy that passes, since a second must beat that one's tail.
        project.update(repeat=True, initial_count=held_count(s, sid), catch_goal=1,
                       dv_hunt=not project['needed_capture'])
        if not project['dv_hunt']:
            return None
        if sid not in draw.hunted:
            draw.hunted[sid] = hunt_rating(s, sid, draw.catch_rated, partner)
        if partner:
            project['partner'] = True
        else:
            project['limit'] = HUNT_LIMIT
        if draw.hunted[sid][0]:
            return None
        return KEEPS_NONE if draw.best_tails.get(sid) is None else NO_BETTER

    def _target_refusal(self, draw, project):
        """Why no walk leads to the source itself, whatever comes before it, or None."""
        goal = kinds.rules(project['method']).target(kinds.View(self, draw.s), project)
        if not goal or not goal.targets:
            return NO_STEP
        return decide.NO_ROUTE if draw.distance_to(goal.targets) is None else None

    def _draw_evolutions(self, draw):
        from ..trade.preferences import identity
        s, preferences = draw.s, self.trade_preferences()
        for sid in dict.fromkeys(mon['species'] for mon in draw.individuals):
            copies = [mon for mon in draw.individuals if mon['species'] == sid and not self.asked_for(mon)
                      and preferences.get(identity(mon), {}).get('state') != 'offered']
            if (not copies or dex(sid) in REFUSES_EVOLUTION
                    or held_count(s, sid) <= self.demand().get(dex(sid), 0)):
                continue
            mon = max(copies, key=quality)
            if mon.get('box') is not None and not partner_exchange_possible(s):
                continue
            for evo in filter(partial(self._can_evolve, draw, mon), EVOS.get(sid, [])):
                self._add_evolution(draw, mon, evo)

    def _add_evolution(self, draw, mon, evo, **more):
        from ..trade.preferences import identity
        project = {'species': evo['species'], 'parent': mon['species'], 'method': 'evolve',
                   'evolution': evo, 'box': mon.get('box'), 'trainee_key': identity(mon),
                   'family': [mon['species'], evo['species']], 'trainee_nick': mon.get('nick', ''),
                   'scoped_partner': True, 'upgrade_evolution': dex(evo['species']) in draw.s.owned,
                   'perfect_partner': is_perfect(mon), **more}
        if not project['trainee_key'] or len(self.partner_matches(draw.s, project)) == 1:
            self._add(draw, project)

    def _draw_spares(self, draw):
        """The evolution with nothing to gain but the sight of it, or none while an evolution brings an entry. A form
        with fewer than two copies goes first, then the copy with the fewest levels to go, but one begun is finished
        before either."""
        if any(project['method'] == 'evolve' and not project['upgrade_evolution'] for project in draw.candidates):
            return
        drawn = len(draw.candidates)
        for _, common, _, _, mon, evo in sorted(self._spare_evolutions(draw), key=lambda row: row[:4]):
            self._add_evolution(draw, mon, evo, spare='common' if common else 'rare')
            # One that stands down lets the next one go.
            if len(draw.candidates) > drawn:
                return

    def _spare_evolutions(self, draw):
        """(whether it is a new one, whether two copies of the form are held, levels to go, quality, the copy,
        evolution) of each it can pay."""
        from ..trade.preferences import identity
        from .ledger import funds_needed
        s = draw.s
        # What a stone costs must leave the purse that no League run has to fill.
        rich = s.money - PRICES[ITEMS['FIRE_STONE']] >= funds_needed(s)
        for mon in self._spares(draw):
            for evo in filter(partial(self._evolves, draw, mon), EVOS[mon['species']]):
                stone = evo['method'] == 'item'
                if dex(evo['species']) in s.owned and (rich or not stone or draw.bag.get(ITEMS[evo['requirement']])):
                    levels = 0 if stone else max(1, evo['requirement'] - mon['level'])
                    yield (identity(mon) != self.begun_spare, held_count(s, evo['species']) >= 2, levels, quality(mon),
                           mon, evo)

    def _spares(self, draw):
        """The boxed copies that may evolve with nothing to gain, and the one begun: the best and the rarest copy of
        the species stay, and neither a person, a plan, a linked game nor one of the next turns counts on this one. None
        at the last free place while a release can win one back (Gen II's twin is training.spares)."""
        from ..trade.preferences import identity
        rated, demand = draw.rated(), self.demand()
        if not partner_exchange_possible(draw.s) or last_place(catch_room(draw.s)) and any(map(may_go, rated)):
            return []
        # Its own levels can make the one begun the best copy, so only a claim stops it.
        begun = lambda mon: identity(mon) == self.begun_spare is not None
        ours, stock = {(mon['box'], mon.get('position')) for mon in draw.individuals if begun(mon)}, needed_for_trades(rated)
        free = {row.entry.slot for row in rated if row.entry.slot is not None and not demand.get(row.entry.dex)
                and (row.entry.slot in ours or row.reason not in BETTER and row not in stock)
                and not (row.entry.locked or row.entry.role or row.entry.requested or row.entry.friend
                         or shiny(row.entry))}
        coming = [self.project, (self.paused or {}).get('project'), *(self.ranking or ())[:NEXT_TURNS]]
        raised = {project.get('trainee_key') for project in coming if project and project['method'] in ('train', 'rematch')}
        return [mon for mon in draw.individuals
                if ((mon['box'], mon.get('position')) in free
                    or mon['box'] is None and begun(mon) and not demand.get(dex(mon['species'])))
                and EVOS.get(mon['species'])
                and mon['level'] < 100 and dex(mon['species']) not in REFUSES_EVOLUTION
                and held_count(draw.s, mon['species']) > 1
                and self._unclaimed(mon, identity(mon), raised)]

    def _unclaimed(self, mon, key, raised):
        return bool(key) and not (key in raised or self.league_appearances.get(key) or is_perfect(mon) or self.asked_for(mon)
                                  or self.trade_preferences().get(key, {}).get('state') in ('locked', 'offered', 'friend'))

    def _can_evolve(self, draw, mon, evo):
        """Whether ``mon`` can make the evolution ``evo`` now, and the run gains an entry or a better copy."""
        from ..trade.preferences import identity
        if not self._evolves(draw, mon, evo):
            return False
        if dex(evo['species']) not in draw.s.owned:
            return True
        evolved = dict(mon, species=evo['species'])
        best = max((potential_power(other) or -1 for other in draw.individuals if other['species'] == evo['species']),
                   default=-1)
        return bool(identity(mon) and (potential_power(evolved) or -1) > best
                    and upgrades(evolved, draw.individuals))

    def _evolves(self, draw, mon, evo):
        """Whether ``mon`` can make the evolution ``evo`` now."""
        s = draw.s
        if evo['method'] == 'trade' or evo['method'] == 'level' and mon['level'] >= 100:
            return False
        if evo['method'] == 'item':
            stone = ITEMS[evo['requirement']]
            held = draw.bag.get(stone, 0)
            # The counter sells no Moon Stone, and the stones the queue needs stay for it.
            if (held <= queue.stones(self.requests())[stone] if held
                    else evo['requirement'] == 'MOON_STONE' or not kinds.stone_sold(s)):
                return False
        return (dex(mon['species']) != 133 or self.eevee_choice in s.owned
                or dex(evo['species']) == self.eevee_choice)

    def _draw_training(self, draw, lent):
        """Draw the training, and return the first that waits for the purse to cover its TM, or None."""
        s, waiting = draw.s, None
        for mon, plan, reference in self._trainable(draw):
            sid, level, family = mon['species'], mon['level'], reference['family']
            # The turn ends long before the climb does (rotation.TURN), and the next one goes on from there.
            project = {**reference, 'method': 'train', 'parent': sid, 'box': mon.get('box'),
                       'initial_level': level, 'target_level': 100,
                       'perfect_partner': is_perfect(mon), 'mastery_needed': self.credit_short(family, s)}
            if plan == 'wait':
                waiting = waiting or project
            # Nobody trains while a Day Care errand has a seat out, nor for a credit a copy walks to there.
            elif not lent and (self.credit_short(family, s) or not self.credit_short(family)):
                self._add(draw, project)
        return waiting

    def _trainable(self, draw):
        """(copy, its teach_plan or True, how the project names it) for the best copy of each species that can
        train here and has no evolution left to make."""
        from ..trade.preferences import identity
        individuals, ready = draw.individuals, self._ready(draw)
        best, leading = {}, {}
        for i in sorted(ready, key=lambda i: copy_order(individuals[i], i)):
            sid = individuals[i]['species']
            best[sid] = max(best.get(sid, -1), potential_power(individuals[i]) or -1)
            # Copies with one identity tie on potential, so only the first trains and the pick never alternates.
            leading.setdefault(identity(individuals[i]), i)
        leads = self._unfinished(draw, ready)
        for i, plan in ready.items():
            mon = individuals[i]
            sid, key = mon['species'], identity(mon)
            first = (potential_power(mon) or -1) >= best[sid] and (not key or leading[key] == i)
            if (leads[sid] == i if sid in leads else first) and (reference := self._reference(draw, mon)):
                yield mon, plan, reference

    def _unfinished(self, draw, ready):
        """{species: the place in ``draw.individuals`` of its best copy} for each that can train now beside a copy at
        level 100."""
        waiting = {id(row) for row in unfinished(draw.rated())}
        leads = {mon['species']: i for i, (mon, row) in enumerate(zip(draw.individuals, draw.rated()))
                 if id(row) in waiting and ready.get(i, 'wait') != 'wait' and self._reference(draw, mon)}
        draw.leads = {sid: draw.individuals[i]['level'] for sid, i in leads.items()}
        return leads

    def _reference(self, draw, mon):
        """How a training project names ``mon``, or None when that one may not train."""
        from ..trade.preferences import identity
        sid, key, counts = mon['species'], identity(mon), draw.counts
        if (counts[sid] <= self.demand().get(dex(sid), 0) or self.trade_preferences().get(key, {}).get('state') == 'offered'
                or self._evolves_first(draw.s, sid) or self.asked_for(mon)):
            return None
        family = training_family(sid)
        reference = {'trainee_key': key, 'family': family, 'trainee_nick': mon.get('nick', ''), 'scoped_partner': True}
        alike = len(self.partner_matches(draw.s, reference)) if key else sum(counts[other] for other in family)
        return reference if alike == 1 else None

    def _ready(self, draw):
        """The teach_plan, or True, of each copy that could train, by its place in ``draw.individuals``."""
        exchange, ready = partner_exchange_possible(draw.s), {}
        for i, mon in enumerate(draw.individuals):
            if mon['level'] < 100 and (exchange or mon['box'] is None):
                plan = True if can_train(mon) else self.teach_plan(draw.s, mon)
                if plan is not None:
                    ready[i] = plan
        return ready

    @staticmethod
    def _evolves_first(s, sid):
        return dex(sid) not in REFUSES_EVOLUTION and any(
            evo['method'] != 'trade' and dex(evo['species']) not in s.owned for evo in EVOS.get(sid, []))

    def _draw_errands(self, draw):
        if self.day_care_errand is None:
            errand = self.lodger(draw.s) or self.day_care_offer(draw.s, self.trade_preferences())
            if errand is not None:
                self._add(draw, errand)
        if self.marathon_due(draw.s, draw.nav):
            self._add(draw, marathon.candidate())

    def _draw_items(self, draw):
        s, bag = draw.s, draw.bag
        if 137 not in s.owned and not last_place(catch_room(s)) and (s.money >= 20000 or s.coins >= PORYGON_COINS.get(self.version, 9999)):
            porygon = next(sid for sid, mon in SPECIES.items() if mon['dex'] == 137)
            self._add(draw, {'method': 'prize', 'species': porygon, 'map': MAPS['GAME_CORNER_PRIZE_ROOM']})
        for rod, room in RODS.items():
            if not bag.get(ITEMS[rod]):
                self._add(draw, {'method': 'rod', 'item': rod, 'map': MAPS[room], 'room': room})
        if (not bag.get(ITEMS['OLD_AMBER']) and 142 not in s.owned
                and not event_set(s.event_flags, 'EVENT_GOT_OLD_AMBER')):
            self._add(draw, {'method': 'amber', 'item': 'OLD_AMBER', 'map': MAPS['MUSEUM_1F']})
        fossil = getattr(self, 'returned_events', {}).get('fossil')
        if fossil and not bag.get(ITEMS[fossil['item']]):
            self._add(draw, {'method': 'return_fossil', 'map': fossil['room'], 'item': fossil['item'],
                             'event_return': 'fossil'})

    def _draw_places(self, draw, rng):
        """Each map in reach with trainers left, and one map the run has never seen."""
        s = draw.s
        for m, left in unbeaten(s).items():
            # Version 0.7.20 and older read one trainer from a trip, so a save can go back to them.
            flag, person = left[0]
            trip = {'method': 'trainer', 'map': m, 'fragment': person[4], 'flag': flag}
            if draw.distance_to(self.goal(s, trip).targets) is not None:
                self._add(draw, trip)
        seen = {m for m, x, y in draw.nav.visits} | LEAGUE | {s.map}
        unseen = [(m, (m, w['warps'][0][0], max(0, w['warps'][0][1] - 1)))
                  for m, w in WORLD.items() if m not in seen and w['warps']]
        rng.shuffle(unseen)
        for m, target in unseen[:8]:
            if draw.distance_to((target,)) is not None:
                self._add(draw, {'method': 'explore', 'map': m, 'target': target})
                break

    def _weigh(self, draw, lent, waiting):
        """What ``offers`` returns: the visits, the League run the next job needs and the turns of the rotation."""
        from .ledger import funds_short
        s = draw.s
        short, works, refused = self._visits_ready(draw), [], {}
        for option, project in self._priced(draw, draw.candidates):
            why = self._hunt_refusal(draw, project, option)
            if why is not None:
                refused[option.key] = why
            elif not visits(project):
                works.append(turn(project, option))
        unpaid = [waiting] if waiting is not None else []
        if funds_short(s):
            unpaid += [{**project, 'dv_hunt': dex(project['species']) in s.owned} for project in draw.unfunded]
        unpaid = [{**project, 'key': kinds.rules(project['method']).key(project)} for project in unpaid]
        works += [turn(project, option) for option, project in self._priced(draw, unpaid)]
        works = self.rotation.order(rotation.for_last_place(self._ranked(draw, works), full(catch_room(s), draw.rated)))
        # A hunt with no end of its own and spare training do not keep the adventure unfinished.
        owed = bool(short) or any(work.first > bool(work.item[1].get('spare')) for work in works)
        self.finished = not owed and self.nothing_missing(s)
        run = [] if short or lent else self._league_run(draw, works, unpaid)
        order = short + run + [work.item for work in works if not any(work.item[1] is project for project in unpaid)]
        self.only_filler = bool(order) and not owed
        projects = {}
        for option, project in order:
            projects.setdefault(option.key, project)
        if draw.skipped is not None:
            for option, project in self._priced(draw, draw.candidates):
                if option.key not in projects:
                    draw.skipped.setdefault(option.key, (project, refused.get(option.key, OTHER_PLACE), option))
        return [option for option, _ in order], projects, draw.travel, draw.labels

    @staticmethod
    def _ranked(draw, works):
        """``works`` with the rank of each species whose best copy has training on offer (rotation.finish_rank)."""
        from .team import storage_headroom
        short = bool(hasattr(draw.s, 'box_counts') and box_wanted(storage_headroom(draw.s), False))
        training = {work.subject for work in works if work.kind == jobs.TRAIN}
        return [replace(work, rank=rotation.finish_rank(work.kind, draw.leads.get(work.subject), short))
                if work.subject in training else work for work in works]

    def _visits_ready(self, draw):
        """The visits ``draw`` found, each with its candidate, the one that waited longest first."""
        found = [(option, project) for option, project in self._priced(draw, draw.candidates) if visits(project)]
        self.visits_since = {option.key: self.visits_since.get(option.key, self.clock) for option, _ in found}
        return sorted(found, key=lambda pair: (self.visits_since[pair[0].key], pair[0].expected_frames, pair[0].key))

    def _priced(self, draw, found):
        bars = draw.bars
        return [(candidate(project, draw.travel.get(project.get('key')), draw.best_tails, draw.s.owned, self.wild, bars),
                 project) for project in found]

    def _late(self, draw, project):
        """``project`` with its candidate, drawn after the others were weighed, or [] when it cannot start."""
        drawn = len(draw.candidates)
        self._add(draw, project)
        return self._priced(draw, draw.candidates[drawn:])

    def nothing_missing(self, s):
        """Whether the Pokédex, every level 100 credit and what linked adventures ask for are done. Without other
        work that earns one the adventure is finished (docs/design/finished-adventures.md section 2.e), which only
        turns a pick_repeat trip into a report (invariants.Invariants.look_repeats)."""
        return not (len(s.owned) < 151 or set(range(1, 152)) - set(self.milestones.get('level_100', ())) or self.demand())

    def closed(self, s):
        if not self.completed_champion:
            return 'The story comes first until the Champion is beaten'
        if s.map in LEAGUE or not s.party or not s.owned or not event_set(s.event_flags, 'EVENT_GOT_POKEDEX'):
            return 'Not available now'
        return None

    def _drawn(self, s, nav, rng, skipped=None):
        """The offers draw on a copy of ``rng``, so reading it never changes what the run does."""
        copy, kept = random.Random(), (self.visits_since, self.finished, self.only_filler)
        copy.setstate(rng.getstate())
        try:
            return self.offers(s, nav, copy, skipped)
        finally:
            self.visits_since, self.finished, self.only_filler = kept

    def _named(self, s, nav, rng):
        """The collection's goals by name, best first, or why there are none.

        Each goal is ``(key, project, rules, failure, option, title)``. ``failure`` is None for the goals the
        draw ranks, and ``option`` may be None for the ones it left out, which follow.
        """
        reason = self.closed(s)
        if reason:
            return reason
        skipped = {}
        offered = self._drawn(s, nav, rng, skipped)
        if isinstance(offered, Goal):
            return offered.reason
        options, projects, _, labels = offered
        listed = [(projects[option.key], None, option) for option in options]
        listed += [entry for key, entry in skipped.items() if key not in projects or entry[2] is not None]
        named = []
        for project, failure, option in listed:
            rules = kinds.rules(project['method'])
            key = option.key if option else rules.key(project)
            title = catalogue_title(project, labels.get(key) or rules.label(project), s.owned)
            named.append((key, project, rules, failure, option, title))
        return named

    def catalogue(self, s, nav, rng):
        """(rows for planning/catalogue.py, best first, why there are none)."""
        named = self._named(s, nav, rng)
        if isinstance(named, str):
            return [], named
        # A species found in several places is one row for each, so a shared title names its place.
        shared = Counter(row[-1] for row in named)
        rows = []
        for key, project, rules, failure, option, title in named:
            if shared[title] > 1 and project.get('map') is not None:
                title = f'{title}, {place(project["map"])}'
            if option is None:
                rows.append(catalogue.goal(key, project['method'], rules.values(project), title, failure=failure))
            else:
                rows.append(catalogue.goal(key, project['method'], rules.values(project), title, option.tier, failure,
                                           option.expected_frames, option.value))
        return rows, (None if rows else 'Nothing to do until the game changes')

    # The PC last sorted by partners_stored, and its rows by signature.
    _partners = (None, {})

    @staticmethod
    def partners_stored(s):
        """(key, row) of each stored Pokémon that has a key, by the signature its key starts with. Kept until
        the PC changes."""
        pc = getattr(s, 'stored_details', None), getattr(s, 'stored_pokemon', None)
        kept, rows = Collection._partners
        if None in pc or kept != pc:
            rows = Collection._sort_partners(s)
            try:
                hash(pc)
            except TypeError:
                return rows
            Collection._partners = pc, rows
        return rows

    @staticmethod
    def _sort_partners(s):
        from ..trade.preferences import identity
        rows = {}
        for mon in s.storage_entries():
            key = identity(mon)
            if key:
                rows.setdefault(legacy(key), []).append((key, mon))
        return rows

    @staticmethod
    def partner_matches(s, project):
        """Every held copy of the project's trainee, in fresh rows the caller may change."""
        from ..trade.preferences import answers, identity
        key = project.get('trainee_key')
        rows = [dict(asdict(mon), party_index=i) for i, mon in enumerate(s.party) if same(identity(
            {'trainer_id': mon.trainer_id, 'dvs': mon.dvs, 'species': mon.species}), key)]
        rows += [dict(mon) for held, mon in Collection.partners_stored(s).get(legacy(key), ()) if same(held, key)]
        if project.get('scoped_partner'):
            rows = [mon for mon in rows if mon['species'] in project['family']]
            nick = project.get('trainee_nick')
            default_names = {SPECIES[sid]['name'].upper() for sid in project['family']}
            if nick and nick.upper() not in default_names:
                rows = [mon for mon in rows if mon.get('nick') == nick]
        if project.get('twin'):
            rows = [mon for mon in rows if answers(mon, project['twin'])]
        return rows

    @staticmethod
    def trainee(s, project):
        if project.get('trainee_key'):
            matches = Collection.partner_matches(s, project)
            return matches[0].get('party_index') if len(matches) == 1 else None
        family = project.get('family', [project.get('parent')])
        return next((i for i, mon in enumerate(s.party) if mon.species in family), None)

    def trade_deposit_target(self, s, project):
        """Keep battle strength, field moves, and reserved partners while making space."""
        from .team import potential, stays_in_party
        from ..trade.preferences import identity
        choices = self.trade_preferences()
        strongest = max(range(len(s.party)), key=lambda i: s.party[i].level, default=None)
        candidates = [i for i, mon in enumerate(s.party)
                      if i != strongest and mon.species != project['give'] and not stays_in_party(s, mon)
                      and choices.get(identity(asdict(mon)), {}).get('state') not in ('locked', 'offered')
                      and not any(move in (15, 19, 57, 70)
                                  and not any(move in other.moves for j, other in enumerate(s.party) if j != i)
                                  for move in mon.moves)]
        return min(candidates, key=lambda i: s.party[i].level * 10 + potential(s.party[i].species)) if candidates else None

    def partners_wanted(self, draw, sources, reachable):
        """The species each wanted in-game trade asks for while no held copy may go. A held copy may be too strong,
        rare or trained to give, so this asks the trade's own test, not whether a copy is held. A returned trade asks
        for one catch until it is done."""
        returned = getattr(self, 'returned_events', {})
        self.trade_holds = {key: hold for key, hold in self.trade_holds.items() if key in returned or key == presents.KEY}
        return {source['give'] for sid, rows in sources.items() for source in rows
                if source['method'] == 'trade' and self.available(draw.s, source) and reachable(sid, source)
                and (dex(sid) not in draw.s.owned or (key := self.returned_event(sid, source)) and key not in self.trade_holds
                     and not self.director.waiting(PARTNER_KEY % source['give'], self.clock))
                and self._trade_give(draw, sid, source, room=False) is None}

    def trade_gives(self, s):
        """The trade keys of the held copies the in-game trades for a missing entry would hand over, and of those held
        for a returned trade. Each holds a plan role in the PC, so a room-making release never lets go of a partner
        caught for its trade. A copy counts without room to bring it out, since a release on a full PC makes that
        room."""
        from ..trade.preferences import identity
        key = (tuple(s.party), getattr(s, 'stored_details', None), getattr(s, 'stored_pokemon', None),
               getattr(s, 'boxed_pokemon', None), tuple(s.box_counts or ()), getattr(s, 'active_box', None),
               frozenset(s.owned), self.asked_keys(),
               tuple(sorted((k, (v or {}).get('state')) for k, v in self.trade_preferences().items())))
        if self._gives[0] != key:
            gives = {identity(mon) for sid, rows in self.sources().items() for source in rows
                     if source['method'] == 'trade' and dex(sid) not in s.owned and self.available(s, source)
                     for mon in [self.trade_candidate(s, source, room=False)] if mon and mon.get('trainer_id') is not None}
            self._gives = (key, frozenset(gives))
        return self._gives[1].union(filter(None, (*self.held_partners().values(), (self.present or {}).get('copy'))))

    def trade_candidate(self, s, project, room=True):
        """Choose a safe NPC exchange partner. With ``room`` False a boxed copy counts even when nothing would
        bring it out now."""
        from ..trade.preferences import identity
        preferences = self.trade_preferences()
        party = [dict(asdict(mon), party_index=i) for i, mon in enumerate(s.party)]
        rows = party + s.storage_entries()
        identities = Counter(identity(mon) for mon in rows)
        candidates = []
        for mon in rows:
            key = identity(mon)
            if (mon['species'] != project['give'] or is_perfect(mon) or is_shiny(mon)
                    or self.asked_for(mon) or automatic_trade_protected(mon, rows)):
                continue
            if project.get('give_key') and not same(key, project['give_key']):
                continue
            if preferences.get(key, {}).get('state') in ('locked', 'offered', 'friend'):
                continue
            if key and identities[key] != 1:
                continue
            index = mon.get('party_index')
            if mon['level'] >= max((p.level for p in s.party), default=0):
                continue
            if any(move in (15, 19, 57, 70)
                   and not any(move in p.moves for i, p in enumerate(s.party) if i != index)
                   for move in mon.get('moves', ())):
                continue
            if room and index is None and (not storage_exchange_possible(s)
                                           or len(s.party) >= 6 and self.trade_deposit_target(s, project) is None):
                continue
            candidates.append(mon)
        return min(candidates, key=quality) if candidates else None

    def league_rotation(self, s, project, appearances):
        """The League appearance counts of the held Pokémon. Writes the reserve to bring out on ``project``."""
        from ..trade.preferences import identity
        held = [asdict(mon) for mon in s.party] + s.storage_entries()
        keys = {identity(mon) for mon in held} - {None}
        counts = {}
        for key, count in appearances.items():
            if key not in keys:
                # A count saved before trade keys named the evolution family follows its Pokémon
                # when exactly one held Pokémon has that trainer and those stats.
                matches = [held_key for held_key in keys if same(held_key, key)]
                key = matches[0] if len(matches) == 1 else None
            if key:
                counts[key] = max(count, counts.get(key, 0))
        for mon in s.party:
            key = identity(asdict(mon))
            if key not in (None, self.begun_spare):
                counts.setdefault(key, 1)
        if not storage_exchange_possible(s):
            return counts
        reserve = league_rotation.select_reserve(s, self.trade_preferences(), counts)
        if reserve:
            project.update(parent=reserve['species'], trainee_key=identity(reserve),
                           trainee_nick=reserve['nick'], family=[reserve['species']],
                           scoped_partner=True, box=reserve['box'], league_rotation=True)
        return counts

    def league_rotation_goal(self, s, project, appearances=None):
        from ..trade.preferences import identity
        if appearances is None:
            appearances = self.league_appearances
        if not project.get('league_rotation') or project.get('rotation_ready'):
            return None
        matches = self.partner_matches(s, project)
        if len(matches) != 1 or self.trade_preferences().get(project['trainee_key'], {}).get('state') in ('locked', 'offered'):
            project['rotation_ready'] = True
            return None
        partner = matches[0]
        if 'party_index' in partner:
            project['rotation_ready'] = True
            # A spare begun waits in the party between its turns and only rides along.
            left_out = {None, self.begun_spare} - {project['trainee_key']}
            for mon in s.party:
                key = identity(asdict(mon))
                if key not in left_out:
                    appearances[key] = appearances.get(key, 0) + 1
            return None
        if (not storage_exchange_possible(s) or len(s.party) >= 6
                and league_rotation.deposit_target(s, self.trade_preferences(), appearances) is None):
            project['rotation_ready'] = True
            return None
        project['box'] = partner['box']
        return Goal('party_league', 'Rotate the League team',
                    'Bring ' + (partner.get('nick') or name(partner['species'])) + ' out for the next rematch',
                    CENTERS, 'up', True)

    def goal(self, s, project=None, appearances=None):
        p = self.project if project is None else project
        if not p:
            return None
        return kinds.rules(p['method']).step(kinds.View(self, s, appearances=appearances), p)
