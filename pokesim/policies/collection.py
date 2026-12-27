"""Bounded collecting expeditions and evolution projects for a continuing adventure."""
import logging
import math
import random
from collections import Counter
from dataclasses import asdict, replace
from ..duplicates import quality
from pokecore.identity import legacy, same
from ..pokemon import experience_at_level
from ..investment import (automatic_trade_protected, training_investment, potential_power, rarity, rating_problem,
                          SEARCH_BUDGET)
from ..pcvalue import RARITY_STEP
from ..stalls import FRAMES_PER_GAME_MINUTE, GATE_QUIET
from functools import cache, lru_cache, partial
from ..game_data import current_variant, load

from .progression import GRASS_TILES, Goal

YELLOW = current_variant() == 'yellow'
# Yellow's Pikachu refuses the Thunder Stone, and the game treats every Pikachu
# the player caught as its partner, so Raichu only arrives through a link trade.
REFUSES_EVOLUTION = {25} if YELLOW else set()
from .battle import leaves_wild
from .navigation import DIRS
from .director import AdventureDirector, category, new_entry
from ..planning import values
from ..planning.values import pass_chance as pass_chance
from ..planning import arbiter, catalogue, decide, pin, throws
from ..planning.arbiter import Candidate, Tier
from ..planning import cost
from ..planning.cost import FRAMES_PER_TILE
from ..planning.conditions import Can, Count, Item, Requirements, feasible
from ..planning.ledger import MONEY, Need
from ..planning.monitor import ProgressEvent
from ..planning.goals import Abandon, GoalRun
from . import kinds, training, marathon, league_rotation
from .. import progress_events
from ..shiny import is_shiny
from ..milestones import is_perfect, level_credit
from ..strategy_data import ITEMS, MAPS, MOVES, SPECIES, WORLD, EVENTS, event_set, object_hidden
from ..ram import MAP_NAMES

log = logging.getLogger(__name__)

DATA = load('collection.json')
EVOS = {int(sid): rows for sid, rows in DATA['evolutions'].items()}
# Frames out of battle a project other than training may go without an encounter, a training gain,
# a new map or another sign of progress before it stands down. Two minutes of play.
IDLE_BUDGET = 7200
# Frames after a support trip started, battles included, from which its frames count again
# (Collection.support_trip). A Red hunt on Cerulean Cave B1F took 34,087 for a heal and a box change with
# the walk back, its longest honest trip. Restocks that never finished ran 72,060 frames and more. Ten
# minutes of play.
TRIP_CEILING = 5 * IDLE_BUDGET
# Frames a project that meets no wild Pokémon is expected to take once there, by kind. A catch is
# priced from the cartridge's encounter odds in planning/cost.py instead. A project stands down once
# it spent three times its expected frames, travel included, without progress. Training keeps its own
# clock and a marathon its race clock. A League lap took a median 64,320 frames from one lap draw to the
# next on a finished Red save, and the draw priced its walk at a median 7,408, so a lap is 57,000 once there.
EXPECTED_FRAMES = {'rematch': 57000, 'special': 60000, 'evolve': 60000, 'other': 12000}
# Frames a training step is expected to take per point of experience, heals included. A flat price per
# level made a level 50 Dragonair's step look as cheap as a level 25 partner's, though it needs four
# times the experience, and Red's heal share rose from 1% to 9% while it trained on Route 23. Postgame
# training on three Red and three Yellow saves took about 36000 frames for a level near 50.
FRAMES_PER_EXPERIENCE = 5
# The tier of a hunt for another copy of a registered species, a quality or a plain repeat, so a family
# still short of its level 100 credit trains first. At the approved weights a quality catch earns about
# ten times what a training step earns per frame, and Red's training share fell from 57% to 2% while its
# hunts walked to marts and PCs. The trade-off is set out in docs/history/planner-systems.md.
HUNT_TIER = Tier.FILLER
# The least the Day Care asks to give a copy back (pokecore.formulas.day_care_fee), so a copy goes in only
# when the purse already covers that over tm_shop.RESERVE.
DAY_CARE_FEE = 100
# Fewest uses a trainee's attacking moves must hold between heals. A Red Chansey whose only attack was
# Double Slap, 10 uses, trained for 600000 frames and walked to the Pokémon Center a hundred times.
TRAINING_PP = 20


def budgeted(project):
    """Whether the monitor keeps ``project``'s budget, as for every kind without its own clock."""
    return not kinds.rules(project['method']).own_clock


def kind_frames(project, wild=None):
    """What a project is expected to take once there. ``wild`` is the cartridge's WildOdds, or None to
    price a catch with the unpriced estimate."""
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
    """The frames expected to ``project``'s first catch or its end, travel included, kept when it was
    chosen. A project from an older save, chosen before they were kept, is priced again without the walk."""
    if project.get('expected_frames') is not None:
        return project['expected_frames']
    return kind_frames({**project, 'catch_goal': 1})


def pick_frames(project, travel, wild=None):
    """The frames a pick keeps as ``project``'s expected_frames: the walk of ``travel`` tiles and its first
    catch. A catch is progress that gives the budget back, so a hunt's budget covers its first catch."""
    return (travel or 0) * FRAMES_PER_TILE + kind_frames({**project, 'catch_goal': 1}, wild)


def hunt_bound(project, travel, wild=None):
    """The budget a pick of the DV hunt ``project``, ``travel`` tiles away, would give it."""
    return project_budget({**project, 'expected_frames': pick_frames(project, travel, wild)})


def per_target(project, wild=None):
    """The frames a hunt for ``project`` takes per target met once there: its price for one catch without
    the catch."""
    return kind_frames({**project, 'catch_goal': 1}, wild) - cost.FRAMES_PER_CATCH


def passing_frames(project, chance, tries, wild=None):
    """What a hunt for ``project`` takes once there when a met target passes with ``chance`` and its bound
    holds ``tries`` targets: the targets met until one passes or the bound ends, and a catch
    (values.hunt_frames)."""
    return values.hunt_frames(per_target(project, wild), chance, tries)


def hunt_terms(project, travel, tails, bars=None, wild=None, bound=None):
    """The DV hunt ``project``'s value, its frames once there, the chance a met copy passes and F, the chance
    one that passes turns up inside ``bound``, hunt_bound unless given.

    A met copy passes with hunt_chance from ``tails`` and ``bars``. The bound, less the walk of ``travel``
    tiles and a catch, holds the targets the hunt may meet, per_target frames each. The hunt is worth
    values.hunt_catch and takes passing_frames. A species with no tail has no copy held, so any copy the
    PC keeps passes and lowers a tail of 1: chance 1, or the release bar when the catch's PC visit would
    release a copy (hunt_chance). A partner hunt (offers) has no best to beat either, since its copy is the
    trade's give. A hunt the PC would keep no copy from never gets here (offers leaves it out with KEEPS_NONE).
    """
    sid = project['species']
    if tails.get(sid) is None or project.get('partner'):
        odds, chance = 1.0, (bars or {}).get(sid, 1.0)
    else:
        odds, chance = tails[sid] / 100, hunt_chance(tails, sid, bars)
    if bound is None:
        bound = hunt_bound(project, travel, wild)
    each = per_target(project, wild)
    room = bound - (travel or 0) * FRAMES_PER_TILE - cost.FRAMES_PER_CATCH
    tries = room / each if room > 0 and each > 0 else 0
    return (values.hunt_catch(odds, chance, tries), passing_frames(project, chance, tries, wild), chance,
            values.full_chance(chance, tries))


def project_kind(project):
    """The kind of a project as an offer, which decides what may replace it while it is under way (planning/decide.py)."""
    kind = category(project)
    if kind == 'collection':
        return 'collection quality' if project.get('dv_hunt') else 'collection repeat' if (
            project.get('repeat') and not project.get('needed_capture')) else 'collection new entry'
    return kind


def improves(s, species, dvs, rated=None, watch=None):
    """True when the PC would keep a wild ``species`` with ``dvs`` (pcvalue.worth): a new entry, a
    shiny, a copy its evolution family or a plan needs, or a copy at least RARITY_STEP times rarer than
    every copy held, which the PC visit it brings would not release, nor a rarer copy for it. A held
    copy without DV data, as in a compact snapshot, is not counted. ``rated`` rates the PC with extra
    rows as the next release does (the policy's pc_rated). Without it the PC is rated without trade
    settings or plans. A copy kept for an improve reason is noted on ``watch``, the goal watch, so
    its catch writes an ``improve`` row. Before the Champion a copy only its family would keep is not
    caught (pcvalue.worth's story).

    This is the Gen I catch rule for an owned species. Every path that throws a ball at one asks it:
    an incidental catch, the Safari Zone, a DV hunt, a repeat project and a returned legendary. A
    missing entry, a shiny and a field-move carrier keep their own rules, and a missing entry is a
    keep here anyway."""
    return catch_worth(s, species, dvs, rated, watch).keep


def catch_worth(s, species, dvs, rated=None, watch=None, partner=False):
    """improves' pcvalue.worth, whose reason says why a refused copy is left. ``partner`` rates the copy
    as a ready trade's give, caught because no held copy may go (Collection.partners_wanted)."""
    from .. import pcvalue
    from .team import storage_headroom
    boxes = hasattr(s, 'box_counts')
    found = pcvalue.worth(_with_new(s, species, dvs, rated, partner), missing=dex(species) not in s.owned,
                          headroom=storage_headroom(s) if boxes else None,
                          active_box=getattr(s, 'active_box', None), room=catch_room(s) if boxes else None,
                          story=not champion(s))
    if watch is not None:
        watch.expect(dex(species), dvs, found)
    return found


def catch_room(s):
    """Free slots a catch may fill, across the party and every box (pcvalue.reserve_allows)."""
    from .team import storage_headroom
    return storage_headroom(s) + max(6 - len(s.party), 0)


def reserve_allows(s, species, dvs, rated=None):
    """Whether a catch with its own rule, as a missing entry, a field-move carrier or a shiny is, may
    take a slot from the reserve (pcvalue.reserve_allows). ``rated`` is as in improves."""
    from .. import pcvalue
    if not hasattr(s, 'box_counts') or catch_room(s) > pcvalue.UPGRADE_RESERVE:
        return True
    return pcvalue.reserve_allows(_with_new(s, species, dvs, rated), catch_room(s), missing=True)


def _with_new(s, species, dvs, rated=None, partner=False):
    """The PC rated as the next release rates it, with a wild ``species`` holding ``dvs`` last. A
    ``partner`` copy holds the plan role a trade's give holds, so the plainest one met is kept: the held
    copies are each too strong, rare or trained to give, so a new one is only ever a spare by rarity."""
    from .. import pcvalue
    from .team import release_rated
    number = dex(species)
    # Rated with the origin release_rated reads once it is held. A gift species is never wild
    # (gift_species), so a wild copy is a legendary or a catch.
    candidate = pcvalue.incoming(number, SPECIES.get(species, {}).get('name', '?'), 5, dvs=dvs,
                                 record={'species': species, 'dvs': dvs})
    if partner:
        candidate = replace(candidate, role=True)
    return rated(extra=(candidate,)) if rated else release_rated(s, extra=(candidate,))


def hunt_rating(s, species, rated=None, partner=False):
    """For a DV hunt's ``species``, rated once with a perfect wild copy: whether the PC would keep that copy
    (improves), so that a met copy can pass at all, and the release bar a kept copy must not be above
    (pcvalue.release_bar), or None for no bar. ``rated`` is as in improves and ``partner`` as in
    catch_worth."""
    from .. import pcvalue
    from .team import storage_headroom
    rows = _with_new(s, species, PERFECT_WILD, rated, partner)
    keep = improves(s, species, PERFECT_WILD, lambda extra: rows)
    if not keep or not hasattr(s, 'box_counts'):
        return keep, None
    needed = pcvalue.catch_visit(storage_headroom(s), len(pcvalue.requested(rows)))
    return keep, pcvalue.release_bar(rows, needed, getattr(s, 'active_box', None))


def attacking_pp(moves):
    """The uses between heals that ``moves``' attacking moves hold."""
    return sum(MOVES.get(move, {}).get('pp', 0) for move in moves if MOVES.get(move, {}).get('power'))


def can_train(mon):
    """True unless ``mon``'s attacking moves hold fewer than TRAINING_PP uses between heals. A row
    without its moves, from an older snapshot, is not judged."""
    moves = mon.get('moves')
    if moves is None:
        return True
    return attacking_pp(moves) >= TRAINING_PP


def training_frames(project):
    """The frames ``project``'s training step is expected to take, from the experience its trainee's
    growth rate needs between the two levels."""
    growth = SPECIES.get(project.get('parent'), {}).get('growth')
    needed = (experience_at_level(project['target_level'], growth)
              - experience_at_level(project['initial_level'], growth))
    return max(0, needed) * FRAMES_PER_EXPERIENCE


def level_after(level, growth, gain):
    """The level, with its fraction, that ``gain`` experience takes a Pokémon at the start of ``level`` to."""
    total = experience_at_level(level, growth) + gain
    while level < 100 and experience_at_level(level + 1, growth) <= total:
        level += 1
    if level >= 100:
        return 100
    start = experience_at_level(level, growth)
    return level + (total - start) / max(1, experience_at_level(level + 1, growth) - start)


def attacks(mon):
    """Whether ``mon``, a party member, holds a move with power, so it can take part in a battle."""
    return any(MOVES.get(move, {}).get('power') for move in mon.moves)


def candidate(project, travel, tails, short, owned, wild=None, bars=None, bound=None):
    """The arbiter's candidate for a project.

    Values come from planning/values.py. Expected frames are the walk to the project at the shared
    tile estimate in planning/cost.py, plus a catch priced from ``wild``, the cartridge's own encounter
    odds, or the per-kind EXPECTED_FRAMES, the training step at FRAMES_PER_EXPERIENCE or the race clock. A
    DV hunt is priced for one copy that passes inside its bound, ``bound`` frames or hunt_bound, each met
    copy passing with hunt_chance (``bars`` are the release bars by species): it pays the targets met until
    one passes or the bound ends and is worth the drop in the species' best DV tail that a passing copy
    brings, times the chance F that one turns up (hunt_terms). A species with no tail has no best to beat,
    so any met copy passes and it is worth 0.25, a passing catch at odds 1. A hunt for another copy of a
    registered species sits in HUNT_TIER, below training for a credit. A partner hunt, the catch a ready
    trade asks for, shares that tier with training whose credit is held and League laps, and offers holds it
    while one of them is drawn.
    A legendary or event return waiting delivered is priced by values.delivered_return, for both
    generations. A due marathon sits in Tier.RACE, after new entries and before training. It is only offered once due.
    """
    method, sid = project['method'], project.get('species')
    hunt = (hunt_terms(project, travel, tails, bars, wild, bound) if project.get('dv_hunt')
            and method in REPEATABLE and project.get('map') is not None else None)
    tier = Tier.PROGRESS
    if method == 'rematch':
        tier = Tier.UPKEEP if short else Tier.FILLER
        value = values.rematch(short, project.get('league_gain', values.SMALL))
    elif method == 'marathon':
        tier, value = Tier.RACE, values.SMALL
    elif method in ('explore', 'trainer'):
        tier, value = Tier.FILLER, values.SMALL
    elif method == 'train' and project.get('mastery_needed'):
        tier, value = Tier.UPGRADE, values.level_step(project['initial_level'], project['target_level'])
    elif method == 'train':
        # A family with its level 100 credit gains nothing the Pokédex counts, so its training is filler.
        tier, value = Tier.FILLER, values.SMALL
    elif method == 'day_care':
        # The Day Care walks its copy to 100, so an errand for a family short of its credit counts as training.
        tier, value = (Tier.UPGRADE, values.LEVEL_100) if project.get('mastery_needed') else (Tier.FILLER, values.SMALL)
    elif project.get('legendary_return') or project.get('event_return') and method != 'return_fossil':
        # A walking return waiting in the cartridge, priced by the rule Gold, Silver and Crystal share. A
        # project a goal saved before it carried ``held`` reads the Pokédex, as it was priced then.
        tier, value = values.delivered_return(bool(project.get('held', dex(sid) in owned)),
                                              tails.get(sid, 100) / 100, project.get('return_days', 0))
    elif legendary_project(project):
        # A returned legendary the Pokédex already has is a repeat, not an entry.
        tier, value = (Tier.PROGRESS, values.NEW_ENTRY) if dex(sid) not in owned else (Tier.UPGRADE, values.SMALL)
    elif new_entry(project) or project.get('needed_capture') or method in ('rod', 'amber', 'return_fossil'):
        # A rod or the Old Amber opens new entries, and a needed repeat is another adventure's entry.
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


def boxed_trainee(project):
    return project['method'] == 'train' and project.get('box') is not None


def party_first(options, projects, stale=frozenset()):
    """``options`` without the boxed trainees that a party trainee matches or beats on tier.

    A trainee in the party keeps training before a boxed one comes out. After step 5 a boxed low level
    partner's step looked cheap by experience, so Red and Yellow withdrew a new one every few minutes, and
    each swap took a PC trip of about 10000 frames that the walk price did not show. A boxed trainee in a
    higher tier, such as one still short of a level 100 credit while the party trainee is not, still comes
    out. ``projects`` maps each option's key to its project.

    A party trainee blocks only while it makes progress. One whose ``trainee_key`` is in ``stale`` has gone
    the pick_repeat limit of picks without a new best level, so it blocks nothing
    (docs/design/finished-adventures.md section 2.c).
    """
    party = [option.tier for option in options
             if projects[option.key]['method'] == 'train' and not boxed_trainee(projects[option.key])
             and projects[option.key].get('trainee_key') not in stale]
    if not party:
        return options
    return [option for option in options if not (boxed_trainee(projects[option.key]) and option.tier >= min(party))]


def stale_keys(repeats, trainees):
    """The trainee keys that went the pick_repeat limit of picks without a new best level, so they no longer
    keep boxed trainees out (party_first). ``trainees`` pairs each party member's trainee_key with the
    (dex, identity) its level rows carry, and ``repeats`` is invariants.Repeats."""
    from ..invariants import REPEAT_LIMIT
    return {key for key, mon in trainees if key and repeats.since_best(mon) >= REPEAT_LIMIT}


# Whether this process has said that its postgame draws run with no pick_repeat count. Said once.
_UNVERIFIED = []


def unverified_cooldown():
    """Say once that a postgame draw has no pick_repeat count attached (Collection.repeats), as on a
    headless run or validate-progress, so it plays without the filler cooldown and the party_first expiry
    that the live worker applies."""
    if not _UNVERIFIED:
        _UNVERIFIED.append(True)
        log.warning('cooldown: unverified. This run attaches no pick_repeat count, so its postgame draws '
                    'skip the filler cooldown and the party_first expiry that the live worker applies')


def cooled(options, dry, clock):
    """``options`` without the filler whose last pick made no progress less than a marathon INTERVAL
    before ``clock``. ``dry`` maps each such key to the clock at that pick (invariants.Repeats.dry).

    A filler candidate is an estimate, and the rematch at the money cap won every draw for hundreds of
    picks with nothing to show. So a filler key whose pick yielded nothing sits out as the marathon does
    after a race. When every filler is cooling, they all stay, and the planner picks as it would without
    the cooldown (docs/design/finished-adventures.md section 2.b).
    """
    filler = [option for option in options if option.tier == Tier.FILLER]
    cooling = {option.key for option in filler if clock < dry.get(option.key, -math.inf) + marathon.INTERVAL}
    if not cooling or len(cooling) == len(filler):
        return options
    return [option for option in options if option.key not in cooling]


# A DV hunt, a comeback included, is offered only while its chance of a copy that passes inside its bound is
# above this. The price already weighs that chance (hunt_terms), so this is a backstop: a hunt it refuses
# that the price ranked above the decision's pick is logged and counted (Collection.floor_check).
PASS_FLOOR = 0.10
# A wild copy with perfect DVs, the best a hunt can meet. A DV hunt is offered only while the PC would
# keep one (improves), since otherwise no met copy can pass.
PERFECT_WILD = (15, 15, 15, 15, 15)
# Why a hunt for a linked adventure's copy ends once its battle runs from the target (Collection.keeps_worst_copy).
PEER_COPY_UNKEPT = 'The PC no longer keeps every copy this hunt may meet'


def hunt_chance(tails, species, bars=None):
    """The chance a wild ``species`` met on a DV hunt is kept: a copy RARITY_STEP times rarer than the held
    best, whose DV tail ``tails`` gives in percent by species, and at least as rare as the rarest copy its
    PC visit would release, the release bar ``bars`` gives by species (hunt_rating), when there is one."""
    chance = tails[species] / 100 / RARITY_STEP
    bar = (bars or {}).get(species)
    return chance if bar is None else min(chance, bar)


def comeback_bound(lap, walk_out):
    """The frames a comeback hunt may run from its pick: the smaller of ``lap``, the League lap's priced
    frames, and the replay gate's quiet window less ``walk_out``, the lap's walk as the same draw prices
    it. A catch is a sign of life, so the window bounds the dry case and no catch comes off it."""
    return min(lap, GATE_QUIET * FRAMES_PER_GAME_MINUTE - walk_out)


def comeback_turn(options, projects, dry, clock, after_dry, pinned=None):
    """The draw's options with the comeback hunts only where they take the League lap's turn.

    The options without comebacks are cooled as before (cooled). When their pick, with the manager's
    ``pinned`` key, would be the FILLER lap, the comebacks are the draw, less those whose last run was
    dry under a marathon INTERVAL before ``clock``. Right after a dry comeback (``after_dry``) the lap
    or training keeps the turn. ``dry`` is invariants.Repeats.dry, or None for a run with no pick_repeat
    count, and ``projects`` maps each option's key to its project. A draw this leaves empty goes to
    Collection.last_resort.
    """
    rest = [option for option in options if not projects[option.key].get('comeback')]
    back = [option for option in options if projects[option.key].get('comeback')]
    if dry is not None:
        rest = cooled(rest, dry, clock)
        back = [option for option in back if clock >= dry.get(option.key, -math.inf) + marathon.INTERVAL]
    top = arbiter.choose(rest, pinned=pinned)
    if after_dry or top is None or top.tier != Tier.FILLER or projects[top.key]['method'] != 'rematch':
        return rest
    return back or rest


def project_budget(project):
    return kinds.rules(project['method']).budget(project)


def budget_key(project):
    """The monitor key of a project's budget, apart from its idle count under the project key."""
    return 'budget:' + project.get('key', project['method'])


def made_progress(project):
    """Whether a project gained in its visit: experience, catches, or the coins a prize visit bought. Both
    ends that do not finish it, an abandon and a budget end, read this, so they cannot disagree."""
    gains = project.get('gains', {})
    return bool(gains.get('experience', 0) or gains.get('catches', 0) or gains.get('coins', 0))


# Why a project's clock leaves frames uncounted: its support trips and the walk back from them
# (Collection.support_trip), another goal's visit that sets a budgeted project aside, and frames past the
# 120 one read counts (Collection.observe).
UNCOUNTED = ('support', 'walk', 'suspended', 'gap')


def tally(project, reason, frames):
    """Add ``frames`` the project's clock left uncounted for ``reason``. Progress clears them."""
    if frames > 0:
        counts = project.setdefault('budget_frames', {})
        counts[reason] = counts.get(reason, 0) + frames


def budget_line(project, outcome, counted):
    """The log line of a budgeted project whose budget resets or ends: its key, its budget, the ``counted``
    frames and those left uncounted since its last progress, by why."""
    counts = project.get('budget_frames', {})
    skipped = ', '.join(f'{reason} {counts.get(reason, 0)}' for reason in UNCOUNTED)
    return (f'{budget_key(project)} {outcome}: budget {round(project_budget(project))}, counted {counted}, '
            f'not counted {sum(counts.values())} ({skipped})')


def project_label(project):
    """A project's name in the plan history."""
    return name(project['species']) if project.get('species') else project['method'].title()


CENTERS = tuple((m, 13, 4) for m, w in WORLD.items() if 'Pokecenter' in w['name'] and w['width'] == 14)
CENTERS += ((MAPS['INDIGO_PLATEAU_LOBBY'], 15, 8),)
LEAGUE = {MAPS[n] for n in ('LORELEIS_ROOM','BRUNOS_ROOM','AGATHAS_ROOM','LANCES_ROOM','CHAMPIONS_ROOM','HALL_OF_FAME')}
REPEATABLE = {'grass', 'surf', 'fish', 'safari'}


def throw_signature(s):
    """What can change a throw's odds: the party's species and moves and the kinds of ball held."""
    party = sorted((mon.species, tuple(sorted(move for move in mon.moves if move))) for mon in s.party)
    balls = {ITEMS[name] for name in ('POKE_BALL', 'GREAT_BALL', 'ULTRA_BALL')}
    return repr((party, sorted(item for item, count in s.items if count and item in balls)))
# Goals the adventure runs for a project while the project stays chosen: a heal after its battles,
# supplies for its catches, a box with room for them, or a reserve swapped in at the Center on the way.
SUPPORT_TRIPS = ('heal', 'restock', 'party_box', 'party_upgrade')


def place(map_id):
    """The map as the player reads it, e.g. Seafoam Islands B3F, not SeafoamIslandsB3F."""
    return MAP_NAMES.get(map_id) or WORLD[map_id]['name']


def held_count(snapshot, species):
    stored = snapshot.stored_pokemon
    boxed = [(sid, level) for box, sid, level, nick in stored] if stored else snapshot.boxed_pokemon
    return sum(mon.species == species for mon in snapshot.party) + sum(sid == species for sid, level in boxed)


def returned(snapshot, species, at):
    """What a walking return of ``species`` delivered at wall-clock time ``at`` carries into its price
    (values.delivered_return): whether a copy is held in the party, the boxes or the Day Care, and the
    whole days it has waited. The days, not the time, so the project a goal saves stays the same."""
    daycare = getattr(snapshot, 'daycare', None)
    return {'held': held_count(snapshot, species) > 0 or daycare is not None and daycare.species == species,
            'return_days': values.days_since(at)}


GIFT_METHODS = {'gift', 'fossil'}


@lru_cache(maxsize=None)
def gift_species(version):
    """Species this version gives only as a gift or fossil, with the forms they evolve into.

    A species with no source of its own counts by the first of its ancestors that has one, so
    Eevee's evolutions and the fossil lines count with Eevee and the fossils.
    """
    from ..milestones import ancestors
    rows = {int(k): v for k, v in DATA['versions'].get(version, {}).items()}

    def origin(sid):
        if rows.get(sid):
            return sid
        return next((parent for parent in sorted(ancestors(sid) - {sid}) if rows.get(parent)), None)

    return frozenset(sid for sid in SPECIES if (root := origin(sid)) is not None
                     and {source['method'] for source in rows[root]} <= GIFT_METHODS)


# Porygon's Game Corner price. Blue sells it cheaper, Red and Yellow ask 9999 coins.
PORYGON_COINS = {'red': 9999, 'blue': 6500, 'yellow': 9999}
# The Celadon Game Corner clerk sells 50 coins for 1000 a time.
COINS_PRICE = 1000
SNORLAX = next(sid for sid, row in SPECIES.items() if row['dex'] == 143)
# The Route 12 Snorlax, woken with the Poké Flute. Walking reopens it after the first battle.
SNORLAX_SOURCE = {'map': MAPS['ROUTE_12'], 'method': 'static', 'fragment': 'SNORLAX',
                  'flag': 'EVENT_BEAT_ROUTE12_SNORLAX'}


def snorlax_project(project):
    return bool(project and project.get('method') == 'static' and project.get('fragment') == 'SNORLAX')


def legendary_project(project):
    return bool(project and project.get('method') == 'static'
                and (SPECIES.get(project.get('species'), {}).get('dex') in (144, 145, 146, 150)
                     or project.get('fragment') in ('ARTICUNO', 'ZAPDOS', 'MOLTRES', 'MEWTWO')))


RODS = {'OLD_ROD': 'VERMILION_OLD_ROD_HOUSE', 'GOOD_ROD': 'FUCHSIA_GOOD_ROD_HOUSE', 'SUPER_ROD': 'ROUTE_12_SUPER_ROD_HOUSE'}
TRADE_NPCS = {'ROUTE_2_TRADE_HOUSE':'GAMEBOY_KID', 'VERMILION_TRADE_HOUSE':'LITTLE_GIRL',
              'ROUTE_18_GATE_2F':'YOUNGSTER', 'CERULEAN_TRADE_HOUSE':'GAMBLER'}


# Grass tile per tileset, from data/tilesets/tileset_headers.asm. A tileset with no grass tile
# (CAVERN and the interiors, -1 upstream) has encounters on any walkable floor tile instead, which
# is the fallback in tiles(). Leaving PLATEAU out of this meant Route 23 offered 981 encounter
# tiles instead of its 44, so the run walked to a tile that could never produce a battle.


def name(sid):
    return SPECIES.get(sid, {}).get('name', 'Unknown').replace('_', ' ').title()


def hunt_method(project):
    """The encounter method ``project`` hunts by, a fish project's by its rod as Gold, Silver and Crystal name
    theirs (good rod), for its pick and end lines (values.PICK_LINE, progress_events.END_LINE), or None."""
    project = project or {}
    method, rod = project.get('method'), project.get('rod')
    return rod.lower().replace('_', ' ') if method == 'fish' and rod else method


def dex(sid):
    return SPECIES.get(sid, {}).get('dex', 0)


def picker_group(project, title, owned):
    """The group and label a manager picks ``project`` under: one thing they want, whatever the place.

    Every route, water and Safari zone a species is found in serves one want, so they share a group. The
    planner keeps its own key for each place and the picker runs the best ranked of them.
    """
    method, sid = project['method'], project.get('species')
    if method == 'train':
        level = project['target_level']
        return ('train', project['parent'], level), f'Train {name(project["parent"])} to {level}'
    if sid is None or method not in CATCH_MODES + ('gift', 'trade', 'fossil', 'prize', 'evolve'):
        return ('title', title), title
    who = name(sid)
    if legendary_project(project):
        return ('get', sid), f'Get {who}'
    if method == 'evolve':
        if project.get('upgrade_evolution'):
            return ('evolve_better', sid), f'Better {who} (evolve {name(project["parent"])})'
        return ('evolve', sid), f'Evolve {name(project["parent"])} into {who}'
    if project.get('partner'):
        return ('needed', sid), f'Catch another {who} (partner needed)'
    if project.get('dv_hunt'):
        return ('better', sid), f'Better {who} (DV hunt)'
    if dex(sid) not in owned:
        verb = 'Catch' if method in CATCH_MODES else 'Trade for' if method == 'trade' else 'Get'
        return ('missing', sid), f'{verb} {who} (missing entry)'
    if project.get('needed_capture'):
        return ('needed', sid), f'Catch another {who} (partner needed)'
    return ('another', sid), f'Get another {who}'


def storage_exchange_possible(s):
    """Taking a Pokemon out needs a free party slot, or somewhere to deposit a reserve first."""
    return len(s.party) < 6 or not s.box_full or s.next_free_box is not None


CATCH_MODES = ('grass', 'surf', 'fish', 'safari', 'static')
BALL_ITEMS = tuple(ITEMS[n] for n in ('POKE_BALL', 'GREAT_BALL', 'ULTRA_BALL', 'MASTER_BALL'))
# A ball the battle would throw, by the spare ball rule both generations share (planning/throws.py). Red,
# Blue and Yellow keep no last balls, so any ball in the bag is a spare one. The battle keeps the Master Ball
# for a legendary (battle.master_allowed), so it counts for no other catch. A Champion with nothing else
# woke Snorlax, could throw nothing at it and lost it until its next return.
# The story wakes Snorlax with or without a ball, since the road past it must open.
SPARE_BALL = Can('throw')
LEGENDARY_BALL = Can('throw at a legendary')
# A repeat hunt for an owned species throws more than one ball, and the Master Ball is never one of them.
HUNT_BALLS = Count(tuple(ITEMS[n] for n in ('POKE_BALL', 'GREAT_BALL', 'ULTRA_BALL')), 5)
SAFARI_ENTRY = Need(money=800)
# Plain words for each condition source_requires asks, for the goal catalogue's why_not.
NEED_WORDS = {Can('catch'): 'room to keep a catch', SPARE_BALL: throws.spare_words(1),
              LEGENDARY_BALL: throws.spare_words(1), Can('surf'): 'a Pokémon that can use Surf',
              Can('take'): 'room to take it', HUNT_BALLS: 'five Poké Balls',
              **{Item(ITEMS[rod]): 'the ' + rod.replace('_', ' ').title() for rod in RODS}}
# Why the catalogue lists a source the offers draw left out, beside the failures in planning/decide.py.
NO_STEP = decide.Failure(decide.NOT_NOW, 'it cannot start from here yet')
NO_PARTNER = decide.Failure(decide.NOT_NOW, 'no Pokémon to trade for it yet')
TOO_STRONG = decide.Failure(decide.NOT_NOW, 'the wild Pokémon there are too strong for the party')
DEFERRED = decide.Failure(decide.NOT_NOW, 'it waits for a new move, party member or ball to catch it')
NO_BETTER = decide.Failure(decide.NOT_NOW, 'not even a perfect wild copy would be kept over the copies held')
KEEPS_NONE = decide.Failure(decide.NOT_NOW, 'the PC would keep no copy this hunt could meet')
TRAINS_FIRST = decide.Failure(decide.NOT_NOW, 'a Pokémon in the party trains first')
COOLING = decide.Failure(decide.NOT_NOW, 'its last run gained nothing, so other filler goes first for a while')
LAP_ONLY = decide.Failure(decide.NOT_NOW, 'it comes back only where a League lap would be the pick')
BELOW_LAP = decide.Failure(decide.NOT_NOW, 'it would not beat a League lap in its place')
# A partner hunt shares HUNT_TIER with training whose credit is held, League laps and Day Care errands, and
# waits for them (offers), so the catch a ready trade asks for cannot starve them. A deep Red rung hunted a
# partner where it had trained, since the hunt's value beat theirs, and its waste rose 3.7 points.
PARTNER_WAITS = decide.Failure(decide.NOT_NOW, 'a partner catch waits while training, a League lap or a Day '
                                               'Care errand is offered')
WAITED_FOR = frozenset({'rematch', 'train', 'day_care'})
UNLIKELY = decide.Failure(decide.NOT_NOW, 'a copy that would be kept is unlikely to turn up inside its budget')
UNRATED = decide.Failure(decide.NOT_NOW, 'the copies held cannot be rated, so a better copy has no price')
# Why a draw came to a hunt it otherwise leaves out (Collection.last_resort), as the pick logs it.
ALONE = 'nothing else was on offer'
UNDER_FLOOR = 'nothing else was on offer, not even a hunt likely to find a better copy'


def needs(found):
    """The Failure that names what a source's ``found`` Feasibility is missing."""
    words = [NEED_WORDS.get(condition, 'something it needs') for condition in found.missing]
    if found.shortfall is not None:
        words.append('more money')
    return decide.Failure(decide.NEEDS, 'needs ' + ' and '.join(words))


class CollectionWorld:
    """What a collection source asks of a Red, Blue or Yellow snapshot and the route planner."""

    def __init__(self, snapshot, nav):
        self.snapshot = snapshot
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
            return self.snapshot.can_catch
        if action in ('throw', 'throw at a legendary'):
            return throws.spare_throw(1, sum(self.item_count(item) for item in BALL_ITEMS
                                             if action != 'throw' or item != ITEMS['MASTER_BALL']))
        if action == 'surf':
            return self.nav.can_surf
        if action == 'take':
            return storage_exchange_possible(self.snapshot)
        raise ValueError(f'unknown action {action}')


def source_requires(source, owned):
    """What a collection source needs before it is a candidate: room and a ball to catch, Surf for the
    water, the rod for fishing, the Safari fee, room to take a gift or fossil, and five balls for a
    repeat hunt of a species already owned."""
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
    """A stored partner joins a full party only when some reserve may be deposited for it.

    Field-move holders, Yellow's Pikachu and the strongest battler stay. Without that check a full
    party of them reopened the PC to withdraw a partner it could never make room for.
    """
    from .team import reserve_to_deposit
    return storage_exchange_possible(s) and (len(s.party) < 6 or reserve_to_deposit(s) is not None)


def copy_order(mon, index):
    """Where a copy of one Pokémon comes in the trainee pick: the most experience first, then the party before the
    boxes, then its party slot (``index`` among the party rows), or its box and its slot in that box."""
    box = mon.get('box')
    return (-(mon.get('experience') or 0), box is not None, index if box is None else box, mon.get('position') or 0)


def champion(s):
    return s.hall_of_fame_count > 0 or event_set(s.event_flags, 'EVENT_BEAT_CHAMPION_RIVAL') or s.map == MAPS['HALL_OF_FAME']


# Each map's encounter tiles by method, kept with the map they were read from. A draw prices a hunt at
# every place a species is found, and each walked its map's whole grid again on every draw. A map
# swapped for another, as tests do, is read afresh.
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
    # Keep the original destination order, including its routing tie breaks.
    return tuple(set(target for map_id in maps for target in _training_tiles(map_id)))


@lru_cache(maxsize=256)
def _training_tiles(map_id):
    return tuple(target[:3] for target in tiles({'map': map_id, 'method': 'grass'}))


@lru_cache(maxsize=200)
def _training_map_targets(maps):
    # Levels often choose the same maps. Share both their tuple and tile coordinates.
    return tuple(sorted({target for map_id in maps for target in _training_tiles(map_id)}))



def training_family(sid):
    family = {sid}
    for _ in range(2):
        family.update(evo['species'] for parent in tuple(family) for evo in EVOS.get(parent, [])
                      if evo['method'] == 'level')
    return sorted(family)


def level_stages(sid):
    """The Pokédex numbers of every species levels may still turn ``sid`` into, the last stage last, or its own
    when none is left or it refuses to evolve."""
    later = [] if dex(sid) in REFUSES_EVOLUTION else [other for other in training_family(sid) if other != sid]
    # The family is in internal id order. A later stage has fewer stages ahead.
    later.sort(key=lambda other: -len(training_family(other)))
    return [dex(other) for other in later] or [dex(sid)]


def enters_day_care(mon):
    """Whether ``mon``, a party or storage row, may walk to 100 at the Day Care: below 100, holding no HM
    move, with no level evolution left, and knowing every move its learnset still teaches. The Day Care
    neither evolves a Pokémon nor asks it to learn a move."""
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
    """What one draw of the next project has found so far (Collection.offers), shared by the methods that each
    add one kind of project."""

    def __init__(self, s, nav, skipped, rated):
        self.s, self.nav, self.skipped = s, nav, skipped
        # The PC as the next release rates it, rated once a draw.
        self.rated = rated
        self.bag = dict(s.items)
        self.individuals = [dict(asdict(mon), box=None) for mon in s.party] + s.storage_entries()
        self.distance_to = nav.distance_lookup((s.map, s.x, s.y), s.frame)
        self.candidates, self.travel, self.labels = [], {}, {}
        # Each DV hunt species' hunt_rating, and each requested species' keeps_worst_copy, by species.
        self.hunted, self.kept = {}, {}
        self.leaves = {}
        # A quality hunt is valued by the species' best copy as the PC rates it (investment.rarity).
        self.best_tails = {}
        for mon in self.individuals:
            tail = rarity(mon)
            if tail is not None:
                self.best_tails[mon['species']] = min(self.best_tails.get(mon['species'], 100), tail * 100)

    @property
    def bars(self):
        return {sid: bar for sid, (_, bar) in self.hunted.items() if bar is not None}

    def skip(self, project, failure):
        if self.skipped is not None:
            self.skipped.setdefault(kinds.rules(project['method']).key(project), (project, failure, None))

    def catch_rated(self, extra):
        """The PC with a wild copy's row, rated as the battle's catch rule rates it (improves): only what the
        copy changes (Rating.adding)."""
        return self.rated().adding(extra)

    def hopeless(self, sid, source):
        key = (sid, source['level'], source['map'] == MAPS['POWER_PLANT'])
        if key not in self.leaves:
            self.leaves[key] = leaves_wild(self.s.party, self.s.items, sid, source['level'], source['map'])
        return self.leaves[key]


class Collection:
    # trade_gives' inputs and answer.
    _gives = (None, frozenset())

    def __init__(self):
        self.version = 'red'
        # The project under way, a GoalRun (planning/goals.py), or None.
        self.project = None
        self.remaining = 0
        # What the last read charged to the project's budget, which a healthy hunt counts as no quiet
        # (invariants.spare): the frames, the project's key and its pace at the read
        # (encounter_frames), or None.
        self.charged = None
        # The return the walk between expeditions goes on for, with its steps left, or None (wait_for).
        self.walk = None
        # Why the last repeat_target refused its target (pcvalue.worth's reason), or None, and the refused copy's
        # DV rarity, the roll the refusal line gives (policies/catch_watch.py).
        self.refusal = None
        self.refusal_roll = None
        self.last_frame = None
        # The cartridge's encounter odds, which the host attaches once per adventure. None prices
        # every catch with the unpriced estimate.
        self.wild = None
        # The cartridge's TM moves and the TMs each species learns (tm_shop.cartridge_data), which the
        # host attaches once per adventure through the policy. Empty, no TM is taught.
        self.tm_moves = {}
        self.tm_compatible = {}
        # What the game looked like when the last plan found nothing to do. The plan is not drawn
        # again until something in it changes, or until the frame the first move blocked at that draw is free.
        self.idle_token = None
        self.idle_until = math.inf
        self.report = {}
        self.report_key = None
        self.eevee_choice = 134
        self.dojo_choice = 106
        self.trade_preferences = lambda: {}
        # The release requests by identity, which the policy hands. A copy with one never goes to the Day Care.
        self.release_requests = lambda: {}
        # The Day Care project under way until its last move, so a manager or a stand-down that sets it aside
        # never leaves the party a seat short (day_care_move).
        self.day_care_errand = None
        # The PC as the next release rates it. The policy hands its own pc_rated, the battle's rating.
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
        self.quality_searches = {}
        # Whether the last comeback hunt ended with no better copy, so the next pick is not another one.
        self.dry_comeback = False
        # Species left for a new move, member or ball, by throw_signature (planning.throws).
        self.deferred_catches = {}
        # The partners other adventures ask for, from the coordinator's last note (set_demand). Never saved.
        self.peer_demand = {}
        # The policy context clock at the last step, in game frames that never rewind. Never saved.
        # The director's stand-downs, the marathon's turn and the pickups' waits count on it, so a
        # reload neither restarts nor stretches them.
        self.clock = 0
        self.next_marathon = 0
        self.marathon_records = {}
        self.activity_events = []
        self.marathon_previous = None
        # The key of the project the pick last started, its arbiter candidate and the candidates it was
        # weighed with, by key, which the overworld decision weighs the project under way by. Never saved.
        self.weighed = None
        # Counts a floor refusal by floor name (floor_check). The store attaches its kv counter, and the
        # Pokémon policy passes it on. Never saved.
        self.floor_refused = lambda floor: None
        # The floor refusals already logged, by key, value and frames, so a draw repeated with nothing
        # changed logs and counts one. Never saved.
        self.floor_logged = set()
        # The next activity a manager set (planning/pin.py). Never saved.
        self.pin = None
        # The project a pin set aside, with what it had done, which resumes when the pin's run ends.
        self.paused = None
        # The pick's weighing of the paused project, given back with it. Never saved.
        self.paused_weighed = None
        # The live worker's pick_repeat count (invariants.Repeats), which the host attaches. The cooldown
        # and the party_first expiry read it. None, as under a test or a headless run, turns both off, and
        # the first postgame draw says so (unverified_cooldown). Never saved.
        self.repeats = None
        # Whether the last draw found the adventure finished (finished_test). Never saved.
        self.finished = False
        # Whether every option of the last draw was FILLER, the finished state seen from the draw. Never saved.
        self.only_filler = False

    def demand(self):
        return self.peer_demand

    def credit_short(self, family, s=None):
        """Whether a member of ``family`` would still earn a level 100 credit the adventure lacks. Given the
        snapshot ``s``, the credit of a copy walking at the Day Care counts as held, as it will be."""
        held = set(self.milestones.get('level_100', ()))
        if getattr(s, 'daycare', None) is not None:
            held |= level_credit(s.daycare.species)
        return any(level_credit(relative) - held for relative in family)

    def teach_plan(self, s, mon):
        """For a copy ``mon``, a party or storage row whose attacks hold too few uses to train: the
        machine and move slot that let it train (tm_shop.teach_first), 'wait' while the purse cannot
        cover that TM, or None, as when its family holds every level 100 credit it can earn
        (docs/design/finished-adventures.md section 3.1)."""
        from ..battle_power import battler
        from ..tm_shop import teach_first
        if not self.credit_short(training_family(mon['species']), s):
            return None
        partner = battler(mon)
        return None if partner is None else teach_first(partner, s, self.tm_moves, self.tm_compatible)

    def league_gain(self, s, floor=values.SMALL):
        """What one League run's experience buys the party at the money cap, in values' units
        (docs/design/finished-adventures.md section 2.a).

        The run's experience (cost.WildOdds.league_experience) is priced as an even share over the members
        that can attack, those at 100 included. In Gen I only a member that enters a battle takes
        experience, and a run sends no trainee in (strategic.py battle hook), so a member that rides along
        gains nothing. Each member below 100 whose family is short of a level 100 credit is worth its share
        as values.level_step values a training step, and the rest are filler, as their training is. 0 when
        no member below 100 can attack, and otherwise at least ``floor``. With ``floor`` 0 it is the
        measured gain a comeback hunt must beat (passing_hunts).
        """
        fighters = [mon for mon in s.party if attacks(mon)]
        below = [mon for mon in fighters if mon.level < 100]
        if not below:
            return 0
        paid = self.wild.league_experience if self.wild is not None else None
        if paid is None:
            return floor
        share = paid / len(fighters)
        steps = [values.level_step(mon.level, level_after(mon.level, SPECIES.get(mon.species, {}).get('growth'), share))
                 for mon in below if self.credit_short(training_family(mon.species), s)]
        return max(floor, sum(steps))

    def passing_hunts(self, priced, projects, travel, tails, gain, bars=None, refused=None):
        """``priced`` less the DV hunts unlikely to meet a copy that passes and the comebacks that would not
        beat the League lap in its place. Each one left out goes in ``refused``, when given, by key with why.

        A met copy passes with hunt_chance from ``tails`` and ``bars``, and a DV hunt stays only while F, its
        chance of a passing copy inside its bound (hunt_terms), is above PASS_FLOOR. A DV hunt's bound is the
        budget its pick would give it, and a comeback's is comeback_bound, kept as its ``comeback_budget``. A
        comeback is priced again at that bound, so a kept one is the option returned. Each DV hunt's
        project keeps its pass chance and F as ``hunt_chance`` and ``hunt_F``, which a pick logs. A species
        with no tail, as when the rating tables cannot be read or no copy is held, keeps the price candidate
        gives it, and its comeback is left out (hunt_refusal).

        A comeback also stays only while its value per frame is above ``gain``, the lap's measured gain
        (league_gain with no floor), per the lap's frames. With no lap in the draw none is kept, and a draw left
        with nothing at all judges them on their own (last_resort). ``projects`` and ``travel`` are the draw's,
        by key.
        """
        lap = next((option for option in priced if projects[option.key]['method'] == 'rematch'), None)
        if lap is not None:
            bar = gain / max(lap.expected_frames, 1)
            lap_bound = comeback_bound(lap.expected_frames, (travel.get(lap.key) or 0) * FRAMES_PER_TILE)
        kept = []
        for option in priced:
            project = projects[option.key]
            why = None
            if project.get('dv_hunt'):
                walk = travel.get(option.key)
                comeback = project.get('comeback')
                bound = lap_bound if comeback and lap is not None else hunt_bound(project, walk, self.wild)
                terms = hunt_terms(project, walk, tails, bars, self.wild, bound)
                project['hunt_chance'], project['hunt_F'] = terms[2], terms[3]
                if comeback and lap is not None and tails.get(project['species']) is not None:
                    option = replace(option, value=terms[0], expected_frames=terms[1] + (walk or 0) * FRAMES_PER_TILE)
                if comeback:
                    why = BELOW_LAP if lap is None or option.score <= bar else None
                why = why or self.hunt_refusal(project, walk, tails, bars, bound, terms)
                if why is None and comeback:
                    project['comeback_budget'] = bound
            if why is None:
                kept.append(option)
            elif refused is not None:
                refused[option.key] = why
        return kept

    def hunt_refusal(self, project, travel, tails, bars, bound, terms=None):
        """Why the DV hunt ``project``, ``travel`` tiles away, is left out for its chance, or None. A met copy
        passes with hunt_chance from ``tails`` and ``bars``, and the hunt stays only while F, its chance of a
        passing copy inside ``bound`` frames less the walk and a catch, is above PASS_FLOOR (hunt_terms, or
        ``terms`` when the caller has them). A species with no tail has no chance to price, so its DV hunt
        stays and its comeback does not. A partner hunt is priced by its release bar alone (hunt_terms)."""
        if tails.get(project['species']) is None and not project.get('partner'):
            return UNRATED if project.get('comeback') else None
        terms = terms or hunt_terms(project, travel, tails, bars, self.wild, bound)
        return UNLIKELY if terms[3] <= PASS_FLOOR else None

    def last_resort(self, s, priced, candidates, projects, travel, tails, bars, dry, refused):
        """What an empty draw offers in place of nothing: the comebacks of ``priced`` judged on their own, with
        the budget and the price of a DV hunt instead of a League lap's.

        The ones above PASS_FLOOR are all offered. With none, the hunt at or under the floor with the best F is
        offered alone, an ordinary DV hunt included. A hunt whose last run was dry sits out a marathon INTERVAL,
        so the hunts rotate. A species with no tail is hunted only when no copy is held and the rating tables can
        be read, since its first copy is then sure to be a better one. ``refused`` ends with why each hunt was
        left out, and each project offered keeps why the draw came to it as ``last_resort``, which its pick logs.

        Two of ``candidates``, the projects ``priced`` was made from, can share a key, as two rods on one map
        do. Each is judged by its own odds, and ``projects`` gets the one offered.
        """
        kept, low = [], []
        for option, project in zip(priced, candidates, strict=True):
            comeback = project.get('comeback')
            if not comeback and refused.get(option.key) is not UNLIKELY:
                continue
            if dry is not None and self.clock < dry.get(option.key, -math.inf) + marathon.INTERVAL:
                refused[option.key] = COOLING
                continue
            species, walk = project['species'], travel.get(option.key)
            if comeback and tails.get(species) is None and (rating_problem() or returned(s, species, None)['held']):
                refused[option.key] = UNRATED
                continue
            bound = hunt_bound(project, walk, self.wild)
            value, frames, chance, full = hunt_terms(project, walk, tails, bars, self.wild, bound)
            project.update(hunt_chance=chance, hunt_F=full)
            if comeback:
                project['comeback_budget'] = bound
                option = replace(option, value=value, expected_frames=frames + (walk or 0) * FRAMES_PER_TILE)
            (kept if full > PASS_FLOOR else low).append((option, project))
            refused[option.key] = UNLIKELY
        why = ALONE
        if not kept:
            why = UNDER_FLOOR
            kept = [pair for pair in low if pair[1]['hunt_F'] > 0]
            kept = [max(kept, key=lambda pair: pair[1]['hunt_F'])] if kept else []
        offered = {}
        for option, project in sorted(kept, key=lambda pair: pair[0].score, reverse=True):
            if option.key not in offered:
                offered[option.key], projects[option.key] = option, project
                project['last_resort'] = why
                refused.pop(option.key, None)
        return list(offered.values())

    def day_care_offer(self, s, preferences):
        """The Day Care errand the draw offers after the Champion, or None.

        A copy at the Day Care comes back at 100 once the purse covers its fee over tm_shop.RESERVE.
        With the Day Care empty, a boxed copy that enters_day_care goes in: first one no machine lets
        train, then the slowest to 100 by battle frames, then one whose family is short of its credit. A
        copy the trainer means to release, offer or keep, one the PC would let go once raised (raised_kept),
        the project's trainee and the reserve the next League run brings out stay. A full party lends the
        seat of a level 100 member, which the errand boxes first and gives back last (day_care_move), so the
        party is never left a seat short.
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
            if s.daycare.level < 100 or s.daycare_fee > s.money - RESERVE or not identity(inside):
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
            if (not key or not enters_day_care(mon) or any(other and same(key, other) for other in kept)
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

    @staticmethod
    def day_care_move(s, p):
        """The next move of the Day Care errand ``p``: ('give', party index) or ('take', None) at the Day
        Care, ('deposit', party index) or ('withdraw', storage row) at a PC, None once it is done, or an
        Abandon when its copy or its seat went elsewhere.

        The copy goes in from a box and comes back to one. An errand that lent a seat boxes that member
        first and withdraws the same member last, so no other rule moves either of them. A seat taken while
        the errand was set aside, as by a catch on the way, is made room for by the team's own deposit rule
        (reserve_to_deposit) before the same member comes back. The errand's return leg (``return_leg``, pick)
        makes only those last moves.
        """
        from ..trade.preferences import identity

        def seat_back():
            return Collection.seat_home(s, p)

        def seat_out():
            seats = Collection.partner_matches(s, seat_reference(p)) if p.get('seat_key') is not None else []
            index = seats[0].get('party_index') if len(seats) == 1 else None
            return ('deposit', index) if index is not None else Abandon('The member that lends its seat is gone')

        if p.get('return_leg'):
            return seat_back()
        inside = (s.daycare is not None and s.daycare.species in p['family']
                  and same(identity(asdict(s.daycare)), p['trainee_key']))
        if inside:
            if s.daycare.level < 100:
                return seat_back()
            return ('take', None) if len(s.party) < 6 else seat_out()
        copies = Collection.partner_matches(s, p)
        if len(copies) != 1:
            return seat_back() or Abandon('The copy for the Day Care is gone' if not copies
                                          else 'More than one copy matches the Day Care errand')
        copy = copies[0]
        index = copy.get('party_index')
        if copy['level'] >= 100:
            return ('deposit', index) if index is not None else seat_back()
        if s.daycare is not None:
            return seat_back() or Abandon('Another Pokémon is at the Day Care')
        if index is not None:
            return 'give', index
        return ('withdraw', copy) if len(s.party) < 6 else seat_out()

    @staticmethod
    def seat_home(s, p):
        """The next move that brings home the seat the Day Care errand ``p`` lent: ('withdraw', storage row),
        or ('deposit', party index) to make room by the team's own deposit rule, None unless the seat is in a
        box now, or an Abandon when no one can make room. A seat in a box is a lent seat (offers)."""
        from .team import reserve_to_deposit
        seats = Collection.partner_matches(s, seat_reference(p)) if p.get('seat_key') is not None else []
        if len(seats) != 1 or seats[0].get('party_index') is not None:
            return None
        if len(s.party) < 6:
            return 'withdraw', seats[0]
        room = reserve_to_deposit(s)
        return ('deposit', room) if room is not None else Abandon('No one in the party can make room for the lent seat')

    def demand_rated(self, s, extra=()):
        """The PC rated with the peers' demand and no plans or trade settings, for a Collection with no
        policy. ``extra`` adds rows, as a wild copy's (improves)."""
        from .team import release_rated
        return release_rated(s, demand=self.demand(), extra=extra)

    def raised_kept(self, s, rated):
        """Whether the PC, ``rated``, would keep a held copy after its levels (pcvalue.worth_levels), asked by the
        copy's place in the party and then the boxes. The copy a wanted trade would hand over keeps its role. A
        copy with an unregistered species ahead always passes: the better copy on the way may never evolve, as
        one offered for trade does not."""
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

    def set_demand(self, requests):
        """Keep the partners other adventures ask for until the coordinator's next note replaces them.

        The coordinator sends a note at each pass it gets through, and an empty one withdraws every
        request at once. Game frames cannot say how long it has been since a note, as adventures play
        at different speeds, so only the host's wall clock withdraws a request a silent coordinator
        left standing (runtime/participant.py, COORDINATOR_SILENCE_SECONDS)."""
        self.peer_demand = dict(requests)

    def keeps_worst_copy(self, s, species, rated=None):
        """Whether the battle's catch rule (catch_worth, on pcvalue.worth) keeps the worst wild ``species`` a hunt
        may meet (pcvalue.WORST_WILD), with the PC rated as the next release rates it. A hunt for a copy a
        linked adventure lacks opens only while it does, so its battles keep every copy they meet, and it ends
        once a refused target shows it no longer does (repeat_target). The offer and the battle ask the same
        test, so they cannot part. A room test the offer asked before let a hunt open with six in the party
        and one free box slot, where the battle keeps only an upgrade. Gen II's release.hunt_keeps is
        the same test. ``rated`` is as in improves."""
        from ..pcvalue import WORST_WILD
        return catch_worth(s, species, WORST_WILD, rated or (lambda extra: self.pc_rated(s, extra=extra))).keep

    def repeat_target(self, species, map_id=None, snapshot=None, dvs=None, rated=None, watch=None):
        """The species a wild battle should catch as a repeat, or None.

        A returned legendary, a DV hunt's species on its map and a repeat project's species are
        targets. Given the wild ``dvs`` and the ``snapshot``, a target is only taken as a catch the PC
        would keep (improves, with ``rated`` as there). Otherwise Yellow's Tauros hunt caught every
        owned Nidoran, Cubone and Exeggcute in the Safari Zone and released them at the next PC.
        """
        project = self.project or {}
        if dex(species) in getattr(self, 'returned_legendaries', ()):
            target = species
        elif project.get('dv_hunt') and map_id == project.get('map'):
            target = species
        else:
            target = project.get('species') if project.get('repeat') else None
        self.refusal = self.refusal_roll = None
        # A partner catch's target is rated as the ready trade's give (catch_worth).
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
                # A hunt for a linked adventure's copy whose battle runs from its target ends once out of the
                # battle (observe), with its frames booked, rather than at its budget.
                project['unkept'] = True
            if wild and dex(species) in getattr(self, 'returned_legendaries', ()):
                # Close the return so neither the plan nor the retry timers bring back a refused legendary.
                self.declined_returns = getattr(self, 'declined_returns', set()) | {dex(species)}
                self.returned_legendaries = set(self.returned_legendaries) - {dex(species)}
            return None
        return target

    def state_dict(self):
        return {**{k:getattr(self,k) for k in ('project','remaining','eevee_choice','dojo_choice','history','completed_champion','league_appearances','project_maps','project_flags','quality_searches','dry_comeback','deferred_catches','next_marathon','marathon_records','activity_events','paused','day_care_errand')},
                'director': self.director.state_dict(self.clock)}

    def defer(self, s, species):
        """Leave ``species`` uncaught until the party or the balls held change (planning.throws)."""
        self.deferred_catches[str(species)] = throw_signature(s)

    def deferred(self, s, species):
        """Whether a catch of ``species`` waits for a new move, member or ball, so no hunt goes for it."""
        return self.deferred_catches.get(str(species)) == throw_signature(s)

    @property
    def project(self):
        return self._project

    @project.setter
    def project(self, record):
        """Run ``record``, a GoalRun, or a project dict from a save or a test, which becomes one."""
        if record and not isinstance(record, GoalRun):
            record = GoalRun.from_dict(record, kinds.rules(record['method']))
        self._project = record

    @property
    def project_key(self):
        return self.project.get('key', self.project['method']) if self.project else None

    def wait_for(self, found):
        """Take the return the walk between expeditions goes on for (step_events.next_return), or None while a
        project or another goal runs."""
        self.walk = found

    def plan_goal(self):
        """The goal while no project runs: the walk that brings the next return round, or the plan's
        placeholder. The key never changes, since seeds and goal time follow it."""
        if not self.walk:
            return Goal('collect_plan', 'Plan the next adventure project',
                        'Choose a collecting, evolution, training, or exploration objective')
        steps = self.walk['steps']
        return Goal('collect_plan', f'Walk until the next {self.walk["name"]}, {steps:,} step{"s" * (steps > 1)} to go',
                    'Nothing else can be done now, and walking brings the next return', steps=steps)

    def hunt_runs(self):
        """The goal runs a search read may have charged, as they stand now (invariants.live)."""
        return (self.project,)

    def hunt(self):
        """The project's target species, map, kind and what it looks for, for the encounter counters and the
        Stats page, or None.

        Only a project that catches wild Pokémon over and over is a hunt. A project with no map param
        counts its targets on any map (progress_events.GoalWatch). A DV hunt looks for a 'better' copy, but one
        for an in-game trade's give takes the first copy it meets, a 'catch' like any other.
        """
        project = self.project or {}
        species = project.get('species')
        if not kinds.rules(project.get('method')).wild or not species:
            return None
        aim = 'better' if project.get('dv_hunt') and not project.get('partner') else 'catch'
        # The health clock tells hunts apart by the kind alone, and every DV hunt's ends in '.quality'.
        return dex(species), project.get('map'), project.get('method') + ('.quality' if project.get('dv_hunt') else ''), aim

    def encounter_frames(self):
        """The frames the running hunt expects from one wild battle of any species on its map to the next,
        its pace (cost.encounter_frames), or None when it is no hunt priced by its place
        (progress_events.GoalWatch.healthy)."""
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
        """How far a save's marathon and pickup times move to count on the PlayClock.

        A save from before they moved timed them on the collection's own frames, which it kept as
        ``elapsed`` and a reload rewound. Each wait keeps what it had left. A newer save needs no move.
        """
        if 'elapsed' not in data:
            return 0
        return self.director.progress.now(data['elapsed']) - data['elapsed']

    def load(self, data):
        self.pin = None
        self.paused = data.get('paused')
        self.paused_weighed = None
        self.next_marathon = data.get('next_marathon', 0)
        self.marathon_records = data.get('marathon_records', {})
        self.activity_events = data.get('activity_events', [])
        self.deferred_catches = data.get('deferred_catches', {})
        self.day_care_errand = data.get('day_care_errand')
        for key in self.state_dict():
            if key in data and key not in ('director', 'remaining'):
                setattr(self,key,data[key])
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
        """Leave the running project. ``stand_down`` False leaves it free to start again at once, for a
        project a manager set aside rather than one that failed. ``failure`` is the kind of failure
        (planning/decide.py) its stand-down records."""
        if not self.project:
            return False
        project = self.project
        self.log_budget_end(project, reason)
        self.end_pin(self.project_key, failure)
        self.record_quality_search()
        self.finish_marathon(False)
        label = project_label(project)
        progressed = made_progress(project)
        if stand_down:
            self.director.finish(project, self.clock, False, reason, progressed, failure=failure)
        self.dry_comeback = self.dry_comeback or bool(project.get('comeback'))
        self.history = (self.history + [f'Changed plan: {label}. {reason}'])[-6:]
        self.project = None
        self.remaining = 0
        self.idle_token = None
        self.project_maps = []
        self.project_flags = []
        self.progress_token = None
        return True

    def pause(self):
        """Set the running project aside for a pin. Its idle count and any budget it spends on the
        monitor stay there under its own keys, so it resumes with the frames it had left."""
        project = self.project
        self.paused = {'project': project, 'remaining': self._remaining,
                       'project_maps': self.project_maps, 'project_flags': self.project_flags}
        self.paused_weighed = self.weighed
        self.history = (self.history + [f'Set aside: {project_label(project)}. A manager set the next activity'])[-6:]
        self.project = None
        self.remaining = 0
        self.idle_token = None
        self.project_maps = []
        self.project_flags = []
        self.progress_token = None
        self.weighed = None

    def resume(self):
        """Give back the project a pin set aside, with what it had done."""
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
        """The project's progress events since the last frame: a new Pokédex entry, a catch, trainee
        experience or a new event flag."""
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
        """Count ``delta`` frames against the project's budget.

        Any progress event gives the project its whole budget again, and logs the budget line of the frames
        before it. The count is kept with the save, so a restart or a project that idled out and comes
        back later does not start over.
        """
        key, budget = budget_key(project), project_budget(project)
        monitor = self.director.monitor
        monitor.start(key, budget=budget)
        if events:
            outcome = 'reset by ' + ', '.join(event.kind for event in events)
            log.info(budget_line(project, outcome, monitor.spent(key) + delta))
        monitor.observe(key, delta, events)

    def log_budget_end(self, project, reason):
        """Log the budget line of a budgeted ``project`` that ends for ``reason``."""
        if budgeted(project):
            spent = self.director.monitor.spent(budget_key(project))
            log.info(budget_line(project, f'ended ({reason})', spent))

    def record_quality_search(self):
        """Count an ending DV hunt against its species' searches. A partner hunt is not a search for a
        better copy, so it counts none."""
        project = self.project or {}
        if project.get('species') and project.get('dv_hunt') and not project.get('partner'):
            key = str(project['species'])
            self.quality_searches[key] = min(SEARCH_BUDGET, self.quality_searches.get(key, 0) + 1)

    @staticmethod
    def support_trip(project, s, support, delta):
        """Whether this frame is part of a support trip the project started, or of the walk back from one.

        A heal after the project's battles, supplies for its catches and a box with room for them are
        the project's own errands, so they are not time it idled. The walk back ends on the map the
        trip left from, or on the project's own map. A walk back longer than the trip, or than two
        minutes when the trip was shorter, counts again from there. A restock in Saffron for a hunt in
        Mt. Moon walked back for over two minutes, and the hunt stood down on Route 4 before it reached
        the cave. A hunt on Seafoam Islands 1F healed first from B1F, and its search on 1F never ended
        the walk back.

        TRIP_CEILING frames after the trip started, its frames count again until the project is back on
        either map, and no new trip starts before then. A heal on the walk back stays part of the trip it
        interrupts. Each heal on the way back to Seafoam Islands 1F did, so without the ceiling the hunt
        counted nothing for six game hours.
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
            # A catch receipt (CatchWatch.receipt) counts even on a suspended step, so a release of an older
            # copy at the PC visit that follows leaves the catch counted (Kind.caught).
            self.project['receipts'] = self.project.get('receipts', 0) + 1
        raw = s.frame - self.last_frame if self.last_frame is not None else 0
        delta = max(0, min(progress_events.READ_FRAMES, raw))
        self.last_frame = s.frame
        # The walk between expeditions has no budget, so only its steps judge it (progress_events.GoalWatch.walking).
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
        key = (s.owned, s.items, s.stored_pokemon, tuple((p.species,p.level) for p in s.party), s.event_flags, s.hidden_objects, self.completed_champion, self.version)
        if key != self.report_key:
            self.report_key = key
            self.report = self.describe(s)

    def _read_dojo_choice(self, s):
        for chosen, flag in ((106, 'EVENT_GOT_HITMONLEE'), (107, 'EVENT_GOT_HITMONCHAN')):
            if event_set(s.event_flags, flag):
                self.dojo_choice = chosen

    def _note_read(self, s, gap, suspended):
        """What a read tells the running project whether or not it is judged: a blackout, and the frames that
        count against nothing, past the 120 one read counts or in a visit that sets the project aside."""
        if s.all_fainted:
            # A blackout sends the party back to where it last healed, and the game has undone switches on
            # the way, such as Victory Road's boulders. The walk back starts the project's route over, so
            # its maps and flags are new again. A Red rematch that lost to Agatha walked back from Pallet
            # Town and pushed every boulder again, but it had seen each map and flag before Agatha, so it
            # was given up in Victory Road with no new route in two minutes.
            self.project_maps = [s.map]
            self.project_flags = list(s.event_flags)
        if budgeted(self.project):
            tally(self.project, 'gap', gap)
            if suspended:
                tally(self.project, 'suspended', suspended)

    def _observe_project(self, s, delta, suspended, training_ready, training_active, overworld, support, settling):
        """Count one read for the running project, and end it when it is done, failed or out of time."""
        project = self.project
        # Frames that count against the project's idle time and budget. A support trip's frames do
        # not. A Yellow hunt on Route 21 ran out of its expedition budget after three box changes.
        away = self.support_trip(project, s, support, delta)
        spent = 0 if away else delta
        marathon_finished = project['method'] == 'marathon' and self._observe_marathon(project, s, delta, overworld)
        new_flags = self._new_flags(s)
        if project['method'] == 'train':
            trainee = self.trainee(s, project) if training_ready else None
            reason = self._observe_training(project, s, trainee, spent, training_active and not suspended)
        else:
            trainee = self._observe_evolving(project, s) if project['method'] == 'evolve' else None
            reason = self._observe_expedition(project, s, 0 if suspended else spent, new_flags, away)
        # A shortcut moves Pokémon between the party and the boxes, and pret writes a Pokémon's new
        # place before it clears the old one, so for a frame the game holds it twice and that read is
        # whole. A repeat of its species counted the second copy as a catch and finished. So no
        # project is judged while a shortcut runs (``settling``). Every Core machine ends at its own
        # step budget, so judging always comes back.
        finished = (not settling
                    and project.rules.finished(kinds.View(self, s, trainee, marathon_finished), project))
        ending = self._early_end(project, s, finished, reason)
        self._charge(project, s, spent, new_flags, ending)
        if ending is not None:
            self.abandon(ending)
        elif finished or self._out_of_time(project, s):
            self._end_project(project, bool(finished))

    def _observe_marathon(self, project, s, delta, overworld):
        """Whether the marathon is run to its end."""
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
        """Why the training ends, or None."""
        gained = arrived = False
        if trainee is not None:
            mon = s.party[trainee]
            project['parent'] = mon.species
            # Reaching the party is a one-time preparation milestone. Keep it
            # in the project so menu transitions and reloads cannot repeat it.
            arrived = 'initial_experience' not in project
            gains, gained = self._count_experience(project, mon)
            gains['levels'] = max(gains.get('levels', 0), mon.level - project['initial_level'])
        active = active and trainee is not None
        self.remaining, reason = training.observe(project, spent, self.remaining, active, gained, arrived)
        clock = project['training_session']
        self.idle_frames = clock['active_idle'] if active else clock['preparation_idle']
        return reason

    def _observe_evolving(self, project, s):
        """The member that evolves. Experience toward a level evolution is progress. Without it a Dragonair that
        gained levels all turn was deferred as a failure, and each failure doubled its wait."""
        trainee = self.trainee(s, project)
        if trainee is not None:
            self._count_experience(project, s.party[trainee])
        return trainee

    def _observe_expedition(self, project, s, spent, new_flags, away):
        """Why the expedition ends, or None: the monitor's answer on its idle time.

        First visits and completed battles count toward an expedition. Walking between familiar maps,
        rearranging menus, and taking damage do not extend its deadline. A map first reached on a support
        trip is not a new route for the project either.
        """
        token = (s.owned, s.badges, s.items, s.coins,
                 tuple(sorted((p.species, p.level, p.experience) for p in s.party)))
        moved = (self.progress_token is not None and token != self.progress_token
                 or new_flags or s.map not in self.project_maps and not away
                 or project.rules.battle_progress(project) and self.was_in_battle and not s.in_battle)
        self.director.monitor.start(self.project_key, budget=IDLE_BUDGET)
        # Time spent in a battle is not time lost wandering. A rematch that crossed Diglett's
        # Cave without Repels met a wild Pokémon every few steps, and those battles alone used up
        # the two minutes, so the League loop was given up before it left the cave.
        idle = self.director.monitor.observe(self.project_key, 0 if s.in_battle else spent,
                                             (ProgressEvent('project'),) if moved else ())
        if s.map not in self.project_maps:
            self.project_maps.append(s.map)
        self.progress_token = token
        self.was_in_battle = bool(s.in_battle)
        return 'No encounter, training gain, or new route in two minutes' if idle.stand_down else None

    def _early_end(self, project, s, finished, reason):
        """Why the project is given up in this read, or None."""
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
        """Count the read against the project's budget. The read a project ends on counts like any other, so its
        end line and the search it books include it."""
        events = () if ending is not None else self.progress(project, s, new_flags)
        if budgeted(project):
            self.spend_budget(project, spent, events)
            if ending is None:
                # Progress clears the count, so it charges nothing (planning.monitor.Monitor.observe). The
                # charge keeps this project's key, pace and record, which a project that ends in this read
                # loses, and invariants.allowance numbers the record and marks it capped.
                self.charged = (None if events or not spent
                                else (spent, self.project_key, self.encounter_frames(), project))
        if events:
            # Progress clears the frames the project's clock left uncounted, so the next budget line
            # counts them from here (budget_line).
            project.pop('budget_frames', None)

    def _out_of_time(self, project, s):
        # A hunt that spared its cap (invariants.allowance) ends as one out of budget.
        out = self.remaining <= 0 or bool(project.get('capped'))
        if not project.get('comeback'):
            return out and (project['method'] != 'train' or not s.in_battle)
        # A save taken up on a clock behind the one the comeback started on, as a replay on the
        # save's frames, counts its bound from this read.
        start = min(project.get('comeback_start', self.clock), self.clock)
        if 'comeback_start' in project:
            project['comeback_start'] = start
        # A comeback also ends once the frames since its start reach its bound (comeback_bound),
        # but never inside a battle, since that battle's catch is its point.
        return not s.in_battle and (out or self.clock - start >= project.get('comeback_budget', math.inf))

    def _end_project(self, project, finished):
        reason = 'Target reached' if finished else 'Expedition time budget reached'
        self.log_budget_end(project, reason)
        # A project done or out of budget starts its next turn with the whole budget.
        self.director.monitor.set_spent(budget_key(project), 0)
        self.record_quality_search()
        self.finish_marathon(finished)
        if project.get('comeback') and not finished:
            self.dry_comeback = True
            if self.repeats is not None and self.repeats.run is None:
                # The draw that started it ran before a restart, so the next one cannot cool it
                # (Repeats.ended).
                self.repeats.dry[self.project_key] = self.clock
        done = 'Completed' if finished else 'Will revisit'
        self.history = (self.history + [f'{done}: {project.rules.label(project)}'])[-6:]
        self.director.finish(project, self.clock, finished, reason, made_progress(project))
        self.end_pin(self.project_key)
        self.project = None

    def gift_species(self):
        return gift_species(self.version)

    def sources(self):
        rows = {int(k):v for k,v in DATA['versions'].get(self.version, {}).items()}
        rows[SNORLAX] = [*rows.get(SNORLAX, ()), SNORLAX_SOURCE]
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
            if index is not None:
                try:
                    if object_hidden(s,source['map'],index):
                        return False
                except ValueError:
                    pass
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
        return s.saffron_open and nav.can_cut and sum(self.director.completed.values()) >= 4

    def plan_token(self, s):
        """What the plan reads that can turn up a new project: the Pokédex, the bag, the boxes, the
        party, the event flags, the map, the projects still standing down, the marathon's turn, the
        purse as the rematches and the stone counter read it, and the other adventures' requests."""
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
        """The arbiter candidate of the project under way, as the pick weighed it, or None."""
        key = (self.project or {}).get('key')
        if key is None or self.weighed is None:
            return None
        started, inner, built = self.weighed
        return inner if started == key else built.get(key)

    def pick(self, s, nav, rng, main):
        """The collection's pick against ``main``, the goal it is handed, as ``(goal, inner, start)``, or
        None.

        A new project is weighed here but not started: ``inner`` is its arbiter candidate, and ``start``
        writes the project and what it reads, which the overworld decision runs only when the step ends
        with the project's goal running (decide pipeline rule A). The abandon before the Champion, the idle
        plan, the offers draw and the pin's check are observations, so they are written here. A pin the
        draw left out waits with why, and is checked again at the next draw. A
        project under way and the passage out of Victory Road have nothing to start. A new project with
        no first goal starts at once, so it ends on the next check as before.
        """
        # The Bicycle and HM02 fetches after the League go before any new project, so the draw is not weighed
        # against them. Drawn at every decision of the fetch, it cost about half a second each on red post_game.
        if s.map in LEAGUE or not s.party or not s.owned or not event_set(s.event_flags,'EVENT_GOT_POKEDEX') or main.key.startswith(('heal','party_','teach_','restock','bike_voucher','bicycle','fly','bag_room')):
            return None
        if not self.completed_champion:
            # The story comes first until the Champion is beaten. Seed 37 after Brock spent 244 of 300
            # game minutes training partners toward evolutions and 16 more hunting grass beside Mt. Moon,
            # and never reached Misty. Catches and training the story needs come from story_goal: an HM
            # partner through teaching_goal and gym or League preparation through boss_training. Wild
            # battles on the way still catch missing species.
            self.abandon('The story comes before side projects until the Champion is beaten')
            return None
        if self.project is None and self.paused is not None and self.pin is None:
            # The pin's run ended, or the pin was cancelled or dropped, so the project it set aside
            # comes back. This observes the pin, as its drop below does.
            self.resume()
        if self.project:
            goal = self.goal(s)
            return None if goal is None else (goal, None, None)
        if self.day_care_errand is not None:
            # A Day Care errand set aside before its last move takes the turn back, so a lent seat comes
            # home before anything else is drawn. One that stood down waits it out, and meanwhile only its
            # return leg runs, which brings a seat in a box home and then ends. The leg stands down under its
            # own key, so one that cannot bring the seat home waits too. Live deep Red's errand stood down
            # with the copy inside and the seat boxed, and its draw held back training and the League for
            # the whole wait, so the plan's placeholder ran.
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
        if self.repeats is not None:
            self.repeats.ended(s.money, self.clock)
        else:
            unverified_cooldown()
        # The draw's left-out projects are kept for the pin's check and the floors' (floor_check).
        skipped = {}
        offered = self.offers(s, nav, rng, skipped)
        if isinstance(offered, Goal):
            return offered, None, None
        options, projects, travel, _ = offered
        pinned = None
        if self.pin is not None:
            # The pin is checked at each draw. One the draw ranks runs, one it left out waits with why,
            # and one it no longer knows cannot run now.
            if any(option.key == self.pin.key for option in options):
                pinned, self.pin.parked = self.pin.key, None
            elif self.pin.key in skipped:
                self.pin.parked = skipped[self.pin.key][1]
            else:
                self.activity_events.append(pin.gave_up(self.drop_pin(), pin.UNAVAILABLE))
            if pinned is None and self.paused is not None:
                self.resume()
                goal = self.goal(s)
                return None if goal is None else (goal, None, None)
        if pinned is None:
            project = self.director.select(options, projects)
        else:
            project = self.director.select(options, projects, pinned=pinned)
        if project is None or 'last_resort' not in project:
            # The floor held nothing back from a last resort, which the draw offers for want of anything else.
            self.floor_check(options, skipped, pinned)
        if project is None:
            # Nothing to do until the game changes, so the plan is not drawn again until then. A blocked move
            # cuts every route through it until the block ends, so a draw made while one stood is drawn again
            # when the first ends. A block made later only cuts routes, so it cannot turn up a project. A hunt
            # that sits out its cooldown can run again when the cooldown ends. ``skipped`` keeps one reason for
            # each key, so the waits come from the cooldowns themselves.
            waits = [until for until in nav.blocked.values() if until > s.frame]
            waits += [s.frame + since + marathon.INTERVAL - self.clock
                      for since in (() if self.repeats is None else self.repeats.dry.values())
                      if since + marathon.INTERVAL > self.clock]
            self.idle_token, self.idle_until = token, min(waits, default=math.inf)
            return None
        # The offers draw builds a new dict for each project, so these fields are written on it only.
        project['expected_frames'] = pick_frames(project, travel.get(project['key']), self.wild)
        appearances =(self.league_rotation(s, project, self.league_appearances)
                       if project['method'] == 'rematch' else None)
        project['initial_owned'] = list(s.owned)
        goal = self.goal(s, project, appearances)
        inner = arbiter.choose(options, pinned=pinned)
        start = partial(self._start, s, nav, project, appearances,
                        (project['key'], inner, {c.key: c for c in options}))
        if goal is None:
            # The goal is read again after the start, as a prize the purse cannot pay for ends its budget.
            start()
            goal = self.goal(s)
            return None if goal is None else (goal, None, None)
        return goal, inner, start

    def floor_check(self, options, skipped, pinned=None):
        """Log and count each DV hunt PASS_FLOOR refused that the price ranks above the draw's pick.

        The price weighs F, the chance a copy that passes turns up (hunt_terms), so the floor is a backstop.
        A hunt it refused (UNLIKELY) is still priced, and one the arbiter would order ahead of the pick
        among ``options``, with the manager's ``pinned`` key, writes values.FLOOR_LINE and adds one to the
        floor's count. With no pick, any value counts. A pinned pick goes first, so it is never outranked.
        Comebacks are weighed at the price the draw gave them, at their DV hunt bound. A refusal repeated
        by a draw with nothing changed is logged once."""
        refused = [(project, option) for project, why, option in skipped.values()
                   if why is UNLIKELY and option is not None]
        if not refused:
            return
        inner = arbiter.choose(options, pinned=pinned)
        for project, option in refused:
            if not (option.value > 0 if inner is None else arbiter.rank([inner, option], pinned)[0] is option):
                continue
            seen = (option.key, round(option.value, 9), round(option.expected_frames))
            if seen in self.floor_logged:
                continue
            self.floor_logged.add(seen)
            log.info(values.FLOOR_LINE.format(floor='PASS_FLOOR', species=name(project['species']),
                                              p=project.get('hunt_chance', 0), F=project.get('hunt_F', 0),
                                              v=option.value, f=option.expected_frames))
            self.floor_refused('PASS_FLOOR')

    def _start(self, s, nav, project, appearances, weighed):
        """Start ``project``, the pick's new project, with the League ``appearances`` it counted. A DV hunt
        logs its pass chance and F (values.PICK_LINE)."""
        self.project = GoalRun.start(project, kinds.rules(project['method']))
        if project.get('dv_hunt') and 'hunt_chance' in project:
            log.info(values.PICK_LINE.format(kind='comeback' if project.get('comeback') else 'dv_hunt',
                                             species=name(project['species']), method=hunt_method(project),
                                             p=project['hunt_chance'], F=project['hunt_F']))
        if 'last_resort' in project:
            log.info('The hunt was picked because %s', project['last_resort'])
        if project.get('comeback'):
            # The walk in counts against a comeback's bound, so its clock starts with the project.
            self.project['comeback_start'] = self.clock
        else:
            # A dry comeback gives the next draw to the lap, and only a project that really starts, not
            # one picked while another goal takes the turn, uses that draw up.
            self.dry_comeback = False
        if self.repeats is not None:
            self.repeats.began(project['key'], s.money)
        if appearances is not None:
            self.league_appearances = appearances
        if self.pin and project['key'] == self.pin.key:
            self.pin.started = True
        if project['method'] == 'marathon':
            self.next_marathon = self.clock + marathon.INTERVAL
            self.marathon_previous = None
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

    def offers(self, s, nav, rng, skipped=None):
        """The projects the plan can start now, as the arbiter's options, the projects by key, the travel
        to each and a label for each. A Goal instead when the plan must first reopen Victory Road.

        ``skipped``, a dict, gets each project the draw leaves out for now, by key, as ``(project, Failure,
        Candidate or None)``. The candidate is there when the draw priced the project before it left it
        out. The goal catalogue passes one and a decision passes none. A source the game will not offer
        again, or one the dojo choice closed, is left out of it too.
        """
        draw = Draw(s, nav, skipped, cache(partial(self.pc_rated, s)))
        if (s.map in PLATEAU_MAPS
                and any(70 in mon.moves for mon in s.party)
                and draw.distance_to(((MAPS['ROUTE_23'], 8, 138),)) is None):
            # At a project boundary, reopen the route instead of endlessly selecting
            # only the few species reachable from the League side of Victory Road. The policy plans
            # the pushes inside, including the one out of the east corridor, so the goal is the exit.
            return Goal('collect_passage', 'Return to Kanto for more hunting grounds',
                        'Open the Victory Road passage before selecting another expedition',
                        ((MAPS['ROUTE_23'], 8, 138),))
        # A Day Care errand not yet done whose seat is in a box now, so the party is a member short (pick).
        lent = self.day_care_errand is not None and self.seat_home(s, self.day_care_errand) is not None
        self._draw_sources(draw)
        self._draw_evolutions(draw)
        waiting = self._draw_training(draw, lent)
        from .ledger import funds_short
        short = funds_short(s) or waiting
        self._draw_errands(draw, lent, short)
        self._draw_items(draw)
        self._draw_places(draw, rng)
        return self._weigh(draw, short)

    def _add(self, draw, project):
        """Put ``project`` in the draw when it is due and a walk reaches it."""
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

    def _draw_sources(self, draw):
        """Every catch, gift, fossil, legend and in-game trade that is open now."""
        s, sources = draw.s, self.sources()
        world = CollectionWorld(s, draw.nav)
        from .ledger import ledger
        books = ledger()
        books.snapshot(s, kinds=(MONEY,))

        def reach(sid, source):
            return feasible(source_requires(source, dex(sid) in s.owned), world, books, key='collection')

        partners = self.partners_wanted(s, sources, lambda sid, source: bool(reach(sid, source)))
        searched = set()
        for sid, source in self._open_sources(s, sources):
            search_key = (sid, source['map'], source['method'], source.get('rod'))
            refusal = self._source_refusal(draw, sid, source, reach(sid, source))
            if refusal is not None:
                draw.skip(dict(source, species=sid), refusal)
            elif search_key not in searched:
                searched.add(search_key)
                project = self._source_project(s, sid, source)
                refusal = self._rate_repeat(draw, project, sid in partners) or self._target_refusal(draw, project)
                if refusal is not None:
                    draw.skip(project, refusal)
                else:
                    self._add(draw, project)

    def _open_sources(self, s, sources):
        """(species, source) for each source the game still offers and the run has a use for."""
        returned_legendaries = getattr(self, 'returned_legendaries', ())
        dojo = getattr(self, 'returned_events', {}).get('dojo', {}).get('dex', self.dojo_choice)
        for sid, rows in sources.items():
            number = dex(sid)
            for source in rows:
                mode = source['method']
                again = (mode in REPEATABLE or mode == 'fossil' or self.returned_event(sid, source)
                         or legendary_project(source) and number in returned_legendaries
                         or mode == 'gift' and number in (106, 107) and number == self.dojo_choice)
                if ((again or number not in s.owned) and self.available(s, source)
                        and not (mode == 'gift' and number in (106, 107) and number != dojo)):
                    yield sid, source

    def _source_refusal(self, draw, sid, source, found):
        """Why ``source`` waits, or None. ``found`` says whether its needs are met."""
        s, mode = draw.s, source['method']
        if not found:
            return needs(found)
        if mode == 'trade' and self.trade_candidate(s, source) is None:
            return NO_PARTNER
        if mode == 'grass' and source.get('level', 100) > max(p.level for p in s.party) + 3:
            return TOO_STRONG
        # A catch the battle would only run from waits too, judged before the trip
        # (planning.throws), as Gold, Silver and Crystal do.
        if mode in ('grass', 'surf', 'fish') and (self.deferred(s, sid) or draw.hopeless(sid, source)):
            return DEFERRED
        return None

    def _source_project(self, s, sid, source):
        project, number, mode = dict(source, species=sid), dex(sid), source['method']
        again = dict(repeat=True, initial_count=held_count(s, sid), catch_goal=1)
        event_key = self.returned_event(sid, source)
        if event_key:
            project.update(again, event_return=event_key, needed_capture=number not in s.owned,
                           **returned(s, sid, self.returned_events[event_key].get('delivered_at')))
        elif mode == 'fossil' and number in s.owned:
            project.update(again)
        elif mode == 'trade':
            from ..trade.preferences import identity
            offered = self.trade_candidate(s, source)
            project.update(parent=source['give'], box=offered.get('box'), give_key=identity(offered))
        if legendary_project(project):
            project['legendary'] = True
            if number in getattr(self, 'returned_legendaries', ()):
                project.update(again, legendary_return=True, needed_capture=number not in s.owned,
                               **returned(s, sid, getattr(self, 'returned_at', {}).get(number)))
        return project

    def _rate_repeat(self, draw, project, partner):
        """Say what a hunt that can be repeated is for, and return why it waits, or None."""
        if project['method'] not in REPEATABLE:
            return None
        s, sid = draw.s, project['species']
        project['needed_capture'] = dex(sid) not in s.owned
        if project['needed_capture']:
            return None
        # A copy a linked adventure lacks is hunted only while the battle would keep the worst copy
        # the hunt may meet (keeps_worst_copy), so it keeps every copy it meets. Counting the demand
        # alone opened it with the adventure's own copy and the peer's both held, and the battle
        # then ran from each copy no rarer than the held ones.
        if self.demand().get(dex(sid)):
            if sid not in draw.kept:
                draw.kept[sid] = self.keeps_worst_copy(s, sid, draw.catch_rated)
            project['needed_capture'] = draw.kept[sid]
        # A DV hunt ends at its first copy that passes, as Gen II's search does, since a second
        # copy must pass that one's tail and the next draw prices it so (candidate).
        project.update(repeat=True, initial_count=held_count(s, sid), catch_goal=1,
                       dv_hunt=not project['needed_capture'])
        if not project['dv_hunt']:
            return None
        # A hunt no met copy can pass has no chance to price, so it is left out. Read at
        # each draw, it comes back once the held best leaves or loses its rank. With no
        # copy held there is no best to beat, so the PC keeps none at all, as when every
        # box is full, and the hunt says so.
        if sid not in draw.hunted:
            draw.hunted[sid] = hunt_rating(s, sid, draw.catch_rated, partner)
        if partner:
            # The species a ready trade asks for while no held copy may go (partners_wanted). Its
            # battles keep a copy as the trade's give (catch_worth), with no held best to beat,
            # and it is never a comeback, so the trade never waits for a League lap.
            project['partner'] = True
        elif self.quality_searches.get(str(sid), 0) >= SEARCH_BUDGET:
            # A species gets SEARCH_BUDGET searches for a better copy in all, wherever it is found, as in
            # Gen II (gen2/postgame.py). Each place keeps its own budget and stand-down, so without this a hunt
            # whose hooked copies never beat the held ones moved from one Safari Zone area to the next with no
            # catch, and Blue stopped making progress. Past it the species comes back, and only in a League
            # lap's turn (passing_hunts, comeback_turn).
            project['comeback'] = True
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
        """The evolutions the best copy of each species can still make."""
        from ..trade.preferences import identity
        s, preferences = draw.s, self.trade_preferences()
        for sid in dict.fromkeys(mon['species'] for mon in draw.individuals):
            copies = [mon for mon in draw.individuals if mon['species'] == sid
                      and preferences.get(identity(mon), {}).get('state') != 'offered']
            if (not copies or dex(sid) in REFUSES_EVOLUTION
                    or held_count(s, sid) <= self.demand().get(dex(sid), 0)):
                continue
            mon = max(copies, key=quality)
            if mon.get('box') is not None and not partner_exchange_possible(s):
                continue
            for evo in filter(partial(self._can_evolve, draw, mon), EVOS.get(sid, [])):
                project = {'species': evo['species'], 'parent': sid, 'method': 'evolve',
                           'evolution': evo, 'box': mon.get('box'), 'trainee_key': identity(mon),
                           'family': [sid, evo['species']], 'trainee_nick': mon.get('nick', ''),
                           'scoped_partner': True, 'upgrade_evolution': dex(evo['species']) in s.owned,
                           'perfect_partner': is_perfect(mon)}
                if not project['trainee_key'] or len(self.partner_matches(s, project)) == 1:
                    self._add(draw, project)

    def _can_evolve(self, draw, mon, evo):
        """Whether ``mon`` can make the evolution ``evo`` now, and the run gains an entry or a better copy."""
        from ..trade.preferences import identity
        s, evolved = draw.s, dict(mon, species=evo['species'])
        if evo['method'] == 'trade' or evo['method'] == 'level' and mon['level'] >= 100:
            return False
        # The counter sells no Moon Stone, and another stone only to a purse and bag it accepts.
        if (evo['method'] == 'item' and not draw.bag.get(ITEMS[evo['requirement']])
                and (evo['requirement'] == 'MOON_STONE' or not kinds.stone_sold(s))):
            return False
        if (dex(mon['species']) == 133 and self.eevee_choice not in s.owned
                and dex(evo['species']) != self.eevee_choice):
            return False
        if dex(evo['species']) not in s.owned:
            return True
        best = max((potential_power(other) or -1 for other in draw.individuals if other['species'] == evo['species']),
                   default=-1)
        return bool(identity(mon) and (potential_power(evolved) or -1) > best
                    and training_investment(evolved, draw.individuals))

    def _draw_training(self, draw, lent):
        """The members and stored partners worth training. True when one waits for the purse to cover its TM,
        which keeps the rematch's prize worth winning, since the purse grows only from prizes."""
        s = draw.s
        # A copy waits for a better one only while a hunt for one is offered (training_investment), so a hunt
        # the floor leaves out counts as none. A comeback comes only past the search budget, where nothing
        # waits for it, and a partner hunt's copy is the trade's give.
        huntable = {p['species'] for p in draw.candidates
                    if p.get('dv_hunt') and not p.get('comeback') and not p.get('partner')
                    and self.hunt_refusal(p, draw.travel.get(p['key']), draw.best_tails, draw.bars,
                                          hunt_bound(p, draw.travel.get(p['key']), self.wild)) is None}
        waiting = False
        for mon, plan, reference in self._trainable(draw):
            sid, level, family = mon['species'], mon['level'], reference['family']
            if not training_investment(mon, draw.individuals, hunt_available=sid in huntable,
                                       searches=self.quality_searches.get(str(sid), 0)):
                continue
            if plan == 'wait':
                waiting = True
                continue
            # A family whose credit a copy walks to at the Day Care trains nothing for it meanwhile, and
            # nobody trains while a Day Care errand has a seat out (pick).
            if lent or self.credit_short(family) and not self.credit_short(family, s):
                continue
            # Aim for the next ten rather than the whole climb. Training to 100 in one project
            # held a partner for hundreds of game hours while trades and unregistered species
            # waited; a ten level step finishes, hands the turn back, and resumes later.
            self._add(draw, {**reference, 'method': 'train', 'parent': sid, 'box': mon.get('box'),
                             'initial_level': level, 'target_level': min(100, level - level % 10 + 10),
                             'perfect_partner': is_perfect(mon), 'mastery_needed': self.credit_short(family, s)})
        return waiting

    def _trainable(self, draw):
        """(copy, its teach_plan or True, how the project names it) for the best copy of each species that can
        train here and has no evolution left to make."""
        from ..trade.preferences import identity
        s, individuals, preferences = draw.s, draw.individuals, self.trade_preferences()
        counts = Counter(mon['species'] for mon in individuals)
        ready = self._ready(draw)
        best, leading = {}, {}
        for i in sorted(ready, key=lambda i: copy_order(individuals[i], i)):
            sid = individuals[i]['species']
            best[sid] = max(best.get(sid, -1), potential_power(individuals[i]) or -1)
            # Copies of one Pokémon (one trainer, DVs and family) tie on potential, and each took turns training.
            # Only the first by copy_order trains, so the pick never moves between them.
            leading.setdefault(identity(individuals[i]), i)
        for i, plan in ready.items():
            mon = individuals[i]
            sid, key = mon['species'], identity(mon)
            leads = not key or leading[key] == i
            spare = (counts[sid] > self.demand().get(dex(sid), 0)
                     and preferences.get(key, {}).get('state') != 'offered')
            if (mon['level'] < 100 and (potential_power(mon) or -1) >= best[sid] and leads and spare
                    and not self._evolves_first(s, sid)):
                family = training_family(sid)
                reference = {'trainee_key': key, 'family': family, 'trainee_nick': mon.get('nick', ''),
                             'scoped_partner': True}
                if (len(self.partner_matches(s, reference)) if key else sum(counts[other] for other in family)) == 1:
                    yield mon, plan, reference

    def _ready(self, draw):
        """The teach_plan, or True, of each copy that could train, by its place in ``draw.individuals``. A copy
        left out must not keep a weaker one of its species from training: one no withdrawal reaches, one no
        machine can help (teach_plan), and one the PC would let go once raised. One waiting for the purse does."""
        exchange = partner_exchange_possible(draw.s)
        raised = self.raised_kept(draw.s, draw.rated())
        ready = {}
        for i, mon in enumerate(draw.individuals):
            plan = True if can_train(mon) else self.teach_plan(draw.s, mon)
            if plan is not None and (mon['level'] >= 100 or raised(i)) and (exchange or mon['box'] is None):
                ready[i] = plan
        return ready

    @staticmethod
    def _evolves_first(s, sid):
        """Prefer missing evolutions before a general level milestone for this partner. A stone counts too: a
        Weepinbell was being trained to level 100 with Victreebel unregistered. A Pokémon that refuses to evolve
        counts as fully evolved: Yellow's Pikachu stayed at level 44 while Raichu was unregistered, since no
        evolve goal takes it either."""
        return dex(sid) not in REFUSES_EVOLUTION and any(
            evo['method'] != 'trade' and dex(evo['species']) not in s.owned for evo in EVOS.get(sid, []))

    def _draw_errands(self, draw, lent, short):
        """The Day Care, the marathon and a League lap."""
        s = draw.s
        if self.day_care_errand is None:
            errand = self.day_care_offer(s, self.trade_preferences())
            if errand is not None:
                self._add(draw, errand)
        if self.marathon_due(s, draw.nav):
            self._add(draw, marathon.candidate())
        rematch = {'method': 'rematch', 'hof_count': s.hall_of_fame_count}
        if not short:
            # At the cap the prize funds nothing, so the rematch is worth only the experience it pays, and
            # a party with nobody to take it gains nothing from one.
            rematch['league_gain'] = self.league_gain(s)
        if not lent and (short or rematch['league_gain']):
            self._add(draw, rematch)

    def _draw_items(self, draw):
        """Porygon, the rods, the amber and a returned fossil."""
        s, bag = draw.s, draw.bag
        if 137 not in s.owned and (s.money >= 20000 or s.coins >= PORYGON_COINS.get(self.version, 9999)):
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
        """The trainers left on this map and one map the run has never seen."""
        s = draw.s
        for trainer in DATA.get('trainers', []):
            if trainer['map'] == s.map and s.map not in LEAGUE and not event_set(s.event_flags, trainer['flag']):
                self._add(draw, dict(trainer, method='trainer'))
        seen = {m for m, x, y in draw.nav.visits} | LEAGUE | {s.map}
        unseen = [(m, (m, w['warps'][0][0], max(0, w['warps'][0][1] - 1)))
                  for m, w in WORLD.items() if m not in seen and w['warps']]
        rng.shuffle(unseen)
        for m, target in unseen[:8]:
            if draw.distance_to((target,)) is not None:
                self._add(draw, {'method': 'explore', 'map': m, 'target': target})
                break

    def _weigh(self, draw, short):
        """What ``offers`` returns: the drawn projects priced, with the ones left out that wait their turn."""
        s, candidates, travel, best_tails, bars = draw.s, draw.candidates, draw.travel, draw.best_tails, draw.bars
        projects = {project['key']: project for project in candidates}
        priced = [candidate(project, travel.get(project['key']), best_tails, short, s.owned, self.wild, bars)
                  for project in candidates]
        refused = {}
        offered = self._worth_hunting(draw, priced, projects, refused)
        repeats = self.repeats
        options = party_first(offered, projects, () if repeats is None else self.stale_trainees(s, repeats))
        unblocked = {option.key for option in options}
        dry = None if repeats is None else repeats.dry
        waits = self._partners_waiting(options, projects, dry)
        options = comeback_turn([option for option in options if option.key not in waits], projects, dry, self.clock,
                                self.dry_comeback, None if self.pin is None else self.pin.key)
        options = options or self.last_resort(s, priced, candidates, projects, travel, best_tails, bars, dry, refused)
        if not options and self.marathon_open(s, draw.nav):
            options = self._early_marathon(draw, projects, dry, short)
        # A comeback was spent before it came back, and a refused hunt is never drawn, so the finished test
        # reads the draw without them.
        self.finished = self.finished_test(s, [option for option in offered if not projects[option.key].get('comeback')],
                                           projects)
        self.only_filler = bool(options) and all(option.tier == Tier.FILLER for option in options)
        if draw.skipped is not None:
            drawn = {option.key for option in options}
            for option in priced:
                if option.key not in drawn:
                    why = refused.get(option.key) or self._why_left_out(projects[option.key], unblocked, waits)
                    draw.skipped.setdefault(option.key, (projects[option.key], why, option))
        return options, projects, travel, draw.labels

    def _worth_hunting(self, draw, priced, projects, refused):
        """``priced`` through passing_hunts when a DV hunt is among them."""
        if not any(project.get('dv_hunt') for project in draw.candidates):
            return priced
        gain = self.league_gain(draw.s, floor=0) if any(p.get('comeback') for p in draw.candidates) else 0
        return self.passing_hunts(priced, projects, draw.travel, draw.best_tails, gain, draw.bars, refused)

    @staticmethod
    def _why_left_out(project, unblocked, waits):
        if project['key'] not in unblocked:
            return TRAINS_FIRST
        if project['key'] in waits:
            return PARTNER_WAITS
        return LAP_ONLY if project.get('comeback') else COOLING

    def _early_marathon(self, draw, projects, dry, short):
        """With no hunt left either, the marathon comes before its turn, unless its last run was dry."""
        drawn = len(draw.candidates)
        self._add(draw, marathon.candidate())
        for project in draw.candidates[drawn:]:
            key = project['key']
            if dry is None or self.clock >= dry.get(key, -math.inf) + marathon.INTERVAL:
                projects[key] = project
                return [candidate(project, draw.travel.get(key), draw.best_tails, short, draw.s.owned, self.wild, draw.bars)]
        return []

    def _partners_waiting(self, options, projects, dry):
        """A partner hunt waits while the draw keeps training, a League lap or a Day Care errand in its tier,
        where its value would beat them (PARTNER_WAITS), unless the cooldown sets them aside (cooled). It
        waits before the comebacks are judged, so a waiting catch cannot take a League lap's turn from them."""
        rest = [option for option in options if not projects[option.key].get('comeback')]
        due = rest if dry is None else cooled(rest, dry, self.clock)
        if not any(projects[option.key]['method'] in WAITED_FOR and option.tier == HUNT_TIER for option in due):
            return set()
        return {option.key for option in options if projects[option.key].get('partner')}

    def stale_trainees(self, s, repeats):
        """stale_keys for the party in ``s``."""
        from ..trade.preferences import identity
        pairs = []
        for mon in s.party:
            number = dex(mon.species)
            pairs.append((identity(dict(asdict(mon), box=None)),
                          (number, progress_events.mon_identity(mon.trainer_id, mon.dvs, number))))
        return stale_keys(repeats, pairs)

    def finished_test(self, s, options, projects):
        """Whether the adventure is finished (docs/design/finished-adventures.md section 2.e): all 151
        owned, every level 100 credit held, nothing a peer asks for, and no hunt or training worth more
        than SMALL. A rematch while the purse is short funds something and is left out, since a purse rise
        is progress. ``options`` are the draw's priced options, before party_first and the cooldown, and
        ``projects`` maps their keys to their projects. Until the owner rules on case e it only turns a
        pick_repeat trip into a report (invariants.Invariants.look_repeats)."""
        if len(s.owned) < 151 or set(range(1, 152)) - set(self.milestones.get('level_100', ())) or self.demand():
            return False
        return not any(option.value > values.SMALL for option in options if projects[option.key]['method'] != 'rematch')

    def closed(self, s):
        """Why a manager cannot pick a collection goal now, or None when they can."""
        if not self.completed_champion:
            return 'The story comes first until the Champion is beaten'
        if s.map in LEAGUE or not s.party or not s.owned or not event_set(s.event_flags, 'EVENT_GOT_POKEDEX'):
            return 'Not available now'
        return None

    def _drawn(self, s, nav, rng, skipped=None):
        """The offers draw on a copy of ``rng``, so reading it never changes what the run does."""
        copy = random.Random()
        copy.setstate(rng.getstate())
        return self.offers(s, nav, copy, skipped)

    def _named(self, s, nav, rng):
        """The collection goals a manager can name, best first, or why there are none.

        Each goal is ``(key, project, rules, failure, option, group, title)``. The goals the draw ranks
        come first in rank order with ``failure`` None. The goals it left out follow, each with why, and
        with the candidate that priced it or None. ``group`` and ``title`` are the goal's picker_group.
        Reading it draws on a copy of ``rng`` and writes no state.
        """
        reason = self.closed(s)
        if reason:
            return reason
        skipped = {}
        offered = self._drawn(s, nav, rng, skipped)
        if isinstance(offered, Goal):
            return offered.reason
        options, projects, _, labels = offered
        listed = [(projects[option.key], None, option) for option in arbiter.rank(options)]
        listed += [entry for key, entry in skipped.items() if key not in projects or entry[2] is not None]
        named = []
        for project, failure, option in listed:
            rules = kinds.rules(project['method'])
            key = option.key if option else rules.key(project)
            group, title = picker_group(project, labels.get(key) or rules.label(project), s.owned)
            named.append((key, project, rules, failure, option, group, title))
        return named

    def catalogue(self, s, nav, rng):
        """The collection goals for the goal catalogue (planning/catalogue.py), best first, and why there
        are none.

        The goals the draw ranks come first in rank order, with the cost and worth their candidates
        priced. The goals it left out follow, each with why. Reading it draws on a copy of ``rng`` and
        writes no state.
        """
        named = self._named(s, nav, rng)
        if isinstance(named, str):
            return [], named
        # A species found in several places is one row for each, so a shared title names its place.
        shared = Counter(row[-1] for row in named)
        rows = []
        for key, project, rules, failure, option, _, title in named:
            if shared[title] > 1 and project.get('map') is not None:
                title = f'{title}, {place(project["map"])}'
            if option is None:
                rows.append(catalogue.goal(key, project['method'], rules.values(project), title, failure=failure))
            else:
                rows.append(catalogue.goal(key, project['method'], rules.values(project), title, option.tier, failure,
                                           option.expected_frames, option.value))
        return rows, (None if rows else 'Nothing to do until the game changes')

    def goal_list(self, s, nav, rng, query=None, limit=pin.LIMIT):
        """The goals a manager can set as the next activity, best first, then the goals that wait, and why
        the list is empty.

        Each goal is one group of projects (picker_group) under its best project's key, so a species is
        listed once for all the places it is found. ``query`` and ``limit`` are as in pin.grouped. The plan
        is drawn on a copy of ``rng``, so listing the goals never changes what the run does.
        """
        named = self._named(s, nav, rng)
        if isinstance(named, str):
            return [], named
        rows = [(key, group, title, option.tier if option else None, failure)
                for key, _, _, failure, option, group, title in named]
        goals = pin.grouped(rows, query, limit)
        if goals:
            return goals, None
        if query and rows:
            return [], 'No goal matches that name'
        return [], 'Nothing to do until the game changes'

    def set_pin(self, s, nav, rng, key):
        """Set ``key``, a catalogue goal's key, as the next activity. A goal that cannot run now waits with
        why in ``Pin.parked``. A ValueError says why ``key`` cannot be set."""
        named = self._named(s, nav, rng)
        if isinstance(named, str):
            raise ValueError(named)
        match = next((row for row in named if row[0] == key), None)
        if match is None:
            raise ValueError(pin.CHOOSE)
        failure, title = match[3], match[-1]
        if failure is None:
            if self.project and self.project_key != key:
                # The pin runs next and the project resumes after it. One project waits at a time, so a
                # second pin set during the first one's run ends that run instead.
                if self.paused is None:
                    self.pause()
                else:
                    self.abandon('A manager set the next activity', stand_down=False)
            if self.paused is not None and self.paused['project'].get('key') == key:
                # The manager pinned the project set aside, so it comes back with what it had done.
                self.resume()
        self.pin = pin.Pin(key, title, started=failure is None and self.project_key == key, parked=failure)
        self.idle_token = None
        return self.pin

    def pinned(self, inner=None):
        """Whether the collection offers the pinned goal: ``inner``, the candidate of a new project, or
        else the project under way. A pin that waits is not offered."""
        if self.pin is None or self.pin.parked is not None:
            return False
        return (inner.key if inner is not None else self.project_key) == self.pin.key

    def clear_pin(self):
        self.pin = None

    def drop_pin(self):
        """Drop the pin. Returns the label dropped, or None with no pin."""
        if self.pin is None:
            return None
        label, self.pin = self.pin.label, None
        return label

    def end_pin(self, key, failure=None):
        """The pinned project ended, done or not, so the pin has had its one run. A run that ended on the
        kind of ``failure`` is journaled with it."""
        if self.pin is not None and self.pin.started and self.pin.key == key:
            if failure is not None:
                self.activity_events.append(pin.gave_up(self.pin.label, decide.FAILURES.get(failure, failure)))
            self.pin = None

    # The PC last sorted by partners_stored, and its rows by signature.
    _partners = (None, {})

    @staticmethod
    def partners_stored(s):
        """The key and row of each stored Pokémon that has a key, by the signature its key starts with.

        Several planners ask for partners on each step, so the PC is sorted once until it changes.
        """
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
        """Every held copy of the project's trainee, in rows of the caller's own."""
        from ..trade.preferences import identity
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

    def partners_wanted(self, s, sources, reachable):
        """The species each wanted in-game trade asks for while no held copy may go (trade_candidate): a
        trade for a missing entry or one walked back, ``reachable`` as offers judges it. A held copy may be
        too strong, rare or trained to give, so this asks the trade's own test, not whether a copy is
        held. A Red save with every fighter at level 100 once drew nothing beside three ready trades,
        since each partner catch was a spent DV hunt waiting for a League lap that was never offered. A
        boxed copy that waits only for a free slot or a deposit still may go (room=False), since a caught copy
        would wait the same way."""
        return {source['give'] for sid, rows in sources.items() for source in rows
                if source['method'] == 'trade' and (dex(sid) not in s.owned or self.returned_event(sid, source))
                and self.available(s, source) and reachable(sid, source)
                and self.trade_candidate(s, source, room=False) is None}

    def trade_gives(self, s):
        """The trade keys of the held copies the wanted in-game trades would hand over (trade_candidate). Each
        holds a plan role in the PC until its trade is taken (storage.plan_inputs), so a room-making release
        never lets go of a partner caught for its trade (partners_wanted). A Red replay caught a partner, let
        it go at the next release and drew the same catch again. A copy counts with or without room to bring
        it out (room=False), since a release on a full PC makes that room. Kept until the party, the boxes, the
        Pokédex, the returned trades or the trade settings change, as a release asks on every step."""
        from ..trade.preferences import identity
        key = (tuple(s.party), getattr(s, 'stored_details', None), getattr(s, 'stored_pokemon', None),
               getattr(s, 'boxed_pokemon', None), tuple(s.box_counts or ()), getattr(s, 'active_box', None),
               frozenset(s.owned), tuple(sorted(getattr(self, 'returned_events', {}))),
               tuple(sorted((k, (v or {}).get('state')) for k, v in self.trade_preferences().items())))
        if self._gives[0] != key:
            gives = {identity(mon) for sid, rows in self.sources().items() for source in rows
                     if source['method'] == 'trade' and (dex(sid) not in s.owned or self.returned_event(sid, source))
                     and self.available(s, source)
                     for mon in [self.trade_candidate(s, source, room=False)] if mon and mon.get('trainer_id') is not None}
            self._gives = (key, frozenset(gives))
        return self._gives[1]

    def trade_candidate(self, s, project, room=True):
        """Choose a safe NPC exchange partner, including a reserve still in the PC. With ``room`` False a
        boxed copy counts even when no free slot or deposit would bring it out now, so this asks only whether
        a copy may go."""
        from ..trade.preferences import identity
        preferences = self.trade_preferences()
        party = [dict(asdict(mon), party_index=i) for i, mon in enumerate(s.party)]
        rows = party + s.storage_entries()
        identities = Counter(identity(mon) for mon in rows)
        candidates = []
        for mon in rows:
            key = identity(mon)
            if (mon['species'] != project['give'] or is_perfect(mon) or is_shiny(mon)
                    or automatic_trade_protected(mon, rows)):
                continue
            if project.get('give_key') and not same(key, project['give_key']):
                continue
            if preferences.get(key, {}).get('state') in ('locked', 'offered'):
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
        """The League appearance counts of the held Pokémon, carried over from ``appearances``. The reserve
        the rematch ``project`` brings out is written on the project."""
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
            if key:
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
        """The goal that brings the rematch ``project``'s reserve out, or None. ``appearances`` is the count
        it adds to, the collection's own unless given."""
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
            for mon in s.party:
                key = identity(asdict(mon))
                if key:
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
        """The goal of ``project``, the one under way unless given. ``appearances`` is the League count a
        rematch adds to, the collection's own unless given. Each kind's rules give it (policies/kinds.py)."""
        p = self.project if project is None else project
        if not p:
            return None
        return kinds.rules(p['method']).step(kinds.View(self, s, appearances=appearances), p)
