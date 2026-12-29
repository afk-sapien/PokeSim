"""What a finished Gen II run does once the Pokédex work runs out: better-DV hunts, training, marathons and
a shiny search."""
from copy import copy

from pokecore.gen2.ram import calculated_stats, experience_at

from ..investment import GOOD_TAIL, MIN_UPGRADE, SEARCH_BUDGET
from ..planning import arbiter, values
from ..planning.arbiter import Candidate, Tier
from ..planning.queue import HOUR
from ..planning.values import quality_catch
from ..policies.collection import HUNT_TIER
from .standdown import (DECISIONS_PER_BATTLE, forget, hunt_key, kind_key, longest_down, monitor, search_expected,
                        stand_down, standing_down, train_key)
from .standdown import bound as standdown_bound
from . import kinds
from .ledger import HUNT_BALLS, ball_affordable, hunt_balls
from .requests import unasked

SHINY_ODDS = 8192
# The most play clock frames of one species' turn of the shiny hunt.
SHINY_TURN = HOUR
# A copy below this level with an ordinary DV draw waits for its better-DV hunts before training.
HUNT_FIRST_BELOW = 80
# The stand-downs of this module's activities, by the part of their key before the colon.
SEARCHES = frozenset({'hunt', 'shiny', 'kind', 'train'})


def state(policy):
    data = policy.collection.get('postgame')
    if data is None or 'shiny_turns' not in data:
        data = policy.collection['postgame'] = migrate(data or {'activity': None})
    return data


def migrate(data):
    """A new record in today's shape, which leaves ``data`` as it was."""
    # Older saves kept only the recent activities, so ``finished`` starts from those.
    data = {'searches': {}, 'shiny_turns': {}, 'finished': len(data.get('recent', ())), **data}
    for old in ('recent', 'shiny_break', 'shiny_maps'):
        data.pop(old, None)
    # A shiny session of an older save hunts no species, so the next one starts anew.
    if (data['activity'] or {}).get('kind') == 'shiny' and 'species' not in data['activity']:
        data['activity'] = None
    return data


def own(policy):
    """The record as the build's own copy, which it may write.

    A build never edits a value the state held before it, so tables and lists inside the copy are replaced,
    not changed. Take it once, as the build starts. Taking it again would leave the step's record stale.
    """
    data = state(policy)
    data = policy.collection['postgame'] = {**data, 'activity': copy(data['activity'])}
    return data


def potential(data, mon):
    """Stat total at level 100 with full stat experience."""
    return sum(calculated_stats(data.species[mon.species]['stats'], 100, mon.dvs, (65535,) * 5))


def tail(data, mon):
    """The share of DV draws at least as good as the copy's (release.rarity), or 1 when unreadable."""
    from .release import rarity
    odds = rarity(data)(mon.species, tuple(mon.dvs))
    return 1.0 if odds is None else odds


def catch_value(odds):
    return quality_catch(odds)


# The value per decision a better-DV catch has to earn. A species met in every wild battle is worth
# hunting until its best copy reaches GOOD_TAIL, and a rarer one stops sooner.
WORTH = catch_value(GOOD_TAIL) / DECISIONS_PER_BATTLE


def catch_rate(odds, row, effort=(0, 0)):
    """Value per decision of the next catch from ``row``, after ``effort`` (decisions, catches) on site.

    The encounter table's rate counts as one catch already seen, so a hunt that catches less than the table
    says stops paying.
    """
    decisions, catches = effort
    return catch_value(odds) * (1 + catches) / (search_expected(row.get('chance', 10)) + decisions)


def worth_hunting(odds, rows, effort=(0, 0)):
    return any(catch_rate(odds, row, effort) >= WORTH for row in rows)


def effort(policy, species, activity=None):
    """(decisions on site, copies caught) in better-DV hunts for ``species``, ``activity`` included."""
    decisions, catches = state(policy).get('effort', {}).get(str(species), (0, 0))
    if activity is not None:
        on_site = search_expected(activity['row'].get('chance', 10))
        travel = (activity.get('expected') or on_site) - on_site
        decisions += max(0, policy.decisions - activity.get('started', policy.decisions) - travel)
        catches += activity['caught']
    return decisions, catches


def best_tail(data, snapshot, species):
    return min((tail(data, mon) for mon in held(snapshot) if mon.species == species), default=1.0)


def perfect(mon):
    return tuple(mon.dvs) == (15,) * 5


def ident(mon):
    return [mon.trainer_id, list(mon.dvs)]


def held(snapshot):
    return [mon for mon in snapshot.party + snapshot.stored if not mon.egg]


def searching(policy):
    activity = (policy.collection.get('postgame') or {}).get('activity')
    return kinds.activity(activity).search_row(activity) if activity else None


def running_search(policy):
    """(encounter row the run searches, its request or postgame activity or None).

    The Pokédex hunt can keep its target while another search runs, so a running search comes first.
    """
    rules, record = kinds.running(policy.collection)
    if isinstance(rules, kinds.Activity) and (row := rules.search_row(record)):
        return row, record
    return policy.collection.get('target'), None


def quality_species(policy):
    _, activity = running_search(policy)
    return activity['species'] if activity and activity['kind'] == 'quality' else None


def hunt_project(policy, shiny=None):
    """The hunt the catch lines name (policies.catch_watch.hunt_label), or None. A shiny session's row names no
    species, so ``shiny`` gives the species of a shiny foe met."""
    row, activity = running_search(policy)
    if not row:
        return None
    kind = activity and activity['kind']
    species = activity['species'] if kind == 'quality' else shiny if kind == 'shiny' else row.get('species')
    return {'species': species, 'method': row.get('method'), 'dv_hunt': kind == 'quality',
            'shiny': kind == 'shiny'}


def shiny_session(policy, snapshot):
    """Whether a shiny session is walking its map, where its wild battles count as encounters."""
    row, activity = running_search(policy)
    return bool(activity and activity['kind'] == 'shiny' and snapshot.map == row['map'])


def observe(policy, snapshot):
    """Called on every step, so a race clock runs on while other work suspends the activity."""
    activity = (policy.collection.get('postgame') or {}).get('activity')
    if activity:
        kinds.activity(activity).observe(policy, snapshot, activity)


def stall_key(policy):
    activity = (policy.collection.get('postgame') or {}).get('activity')
    return kinds.activity(activity).stall_key(activity) if activity else None


def stalled_kind(policy, keys):
    """The kind of the search a stall caught running, when its objectives ``keys`` name it, or None. A suspended
    search was not what stalled."""
    rules, record = kinds.running(policy.collection)
    if isinstance(rules, kinds.Activity) and rules.stall_key(record) in keys:
        return record['kind']
    return None


def drop(policy):
    """End the search in progress after it stalled or its map could not be reached."""
    key = stall_key(policy)
    if key:
        stand_down(policy, key)
    finish(policy)


def finish(policy):
    data = state(policy)
    activity = data['activity']
    if activity:
        kinds.activity(activity).finish(policy, data, activity)
    from .collection import LOADING
    forget(policy, LOADING)
    data['activity'] = None


def journey(policy, snapshot, mem, Goal, current_time):
    own(policy)
    # A finished activity hands over to the next one in the same step.
    for _ in range(3):
        goal = step(policy, snapshot, mem, Goal, current_time)
        if goal is not False:
            return goal
    return None


def step(policy, snapshot, mem, Goal, current_time):
    """The goal of the current activity, None when nothing is left, or False when an activity just ended."""
    data = state(policy)
    activity = data['activity']
    if activity and (done(policy, snapshot, activity, current_time) or outranked(policy, snapshot, activity, current_time)):
        finish(policy)
        activity = None
    if activity is None:
        activity = choose(policy, snapshot, mem, current_time)
        if activity is None:
            return None
        activity = data['activity'] = kinds.start(kinds.activity(activity), activity)
    goal = kinds.activity(activity).step(policy, snapshot, mem, Goal, data, activity)
    # policy.story suspends the activity at the start of each decision. Only its own step may resume it, so
    # kinds.running never names an activity other work holds.
    if data['activity'] is activity:
        activity['suspended'] = not goal
    return goal


def done(policy, snapshot, activity, current_time):
    return kinds.activity(activity).done(policy, snapshot, activity, current_time)


def hunting(policy, snapshot):
    """Whether a hunt may start now."""
    return not policy.no_room(snapshot) and snapshot.can_catch and hunt_balls(policy, snapshot) >= HUNT_BALLS


def hunt_coming(policy, snapshot):
    """Whether a hunt starts now or once a box change or a ball errand has run."""
    data = policy.data
    return not policy.no_room(snapshot) and (hunt_balls(policy, snapshot) >= HUNT_BALLS or ball_affordable(data, snapshot))


def offers(policy, snapshot, current_time, shiny_search=True):
    """What each postgame activity would start now, by kind. Asking changes no saved state."""
    found = {}
    if hunting(policy, snapshot):
        found['quality'] = quality(policy, snapshot, current_time)
    found['train'] = trainee(policy, snapshot, current_time)
    from . import marathon
    if marathon.eligible(policy, snapshot, state(policy)['finished']):
        found['marathon'] = marathon.candidate(snapshot)
    if shiny_search and hunting(policy, snapshot):
        found['shiny'] = shiny(policy, snapshot, current_time)
    return {kind: activity for kind, activity in found.items()
            if activity and not standing_down(policy, kind_key(kind))}


def available(policy, snapshot, current_time):
    """What ``offers`` says. With nothing on offer the searches and trainings that stand down come back one by one,
    the one that stood longest first, and a marathon comes before its turn after them."""
    found = offers(policy, snapshot, current_time)
    for key in () if found else longest_down(policy, SEARCHES):
        monitor(policy).lift(key, policy.clock)
        found = offers(policy, snapshot, current_time)
        if found:
            break
    from . import marathon
    if not found and marathon.eligible(policy, snapshot, state(policy)['finished'], early=True):
        found = {'marathon': marathon.candidate(snapshot)}
    return found


def choose(policy, snapshot, mem, current_time):
    found = available(policy, snapshot, current_time)
    ranked = arbiter.rank([candidate(policy, snapshot, activity) for activity in found.values()])
    policy.postgame_ranking = [found[option.key] for option in ranked]
    if not ranked:
        return None
    pick = ranked[0]
    activity = found[pick.key]
    if pick.key == 'quality':
        chance, full = quality_chance(policy, snapshot, activity)
        activity.update(hunt_chance=chance, hunt_F=full)
    kinds.activity(activity).picked(policy, activity)
    return activity


def outranked(policy, snapshot, activity, current_time):
    return kinds.activity(activity).outranked(policy, snapshot, activity, current_time)


# Decisions for ten levels of training.
TRAIN_DECISIONS = 3400


def quality_tries(activity, per_catch):
    """The catches a better-DV hunt makes before it stands down, at ``per_catch`` decisions each."""
    return standdown_bound(activity.get('expected') or search_expected(activity['row'].get('chance', 10))) / per_catch


def quality_chance(policy, snapshot, activity):
    """(chance a met copy is kept, chance F that one turns up before the hunt stands down)."""
    from .collection import hunt_share
    species = activity['species']
    chance = hunt_share(policy, snapshot, species)
    decisions, catches = effort(policy, species)
    per_catch = (search_expected(activity['row'].get('chance', 10)) + decisions) / (1 + catches)
    return chance, values.full_chance(chance, quality_tries(activity, per_catch))


def candidate(policy, snapshot, activity, walk=True):
    """The arbiter's candidate for a postgame activity, in decisions and not frames.

    ``walk`` is False when the caller adds the walk to the map itself (collection.Rungs.travel).
    """
    kind = activity['kind']
    if kind == 'quality':
        species = activity['species']
        chance, _ = quality_chance(policy, snapshot, activity)
        decisions, catches = effort(policy, species)
        per_catch = (search_expected(activity['row'].get('chance', 10)) + decisions) / (1 + catches)
        on_site = search_expected(activity['row'].get('chance', 10))
        travel = max(0, (activity.get('expected') or on_site) - on_site) if walk else 0
        value = values.hunt_catch(best_tail(policy.data, snapshot, species), chance, quality_tries(activity, per_catch))
        return Candidate('quality', HUNT_TIER, value, travel + per_catch / max(chance, 1e-6), goal='postgame quality')
    if kind == 'train':
        from .training import find
        trainee = find(held(snapshot), activity['identity'], activity.get('species'))
        level = 0 if trainee is None else trainee.level
        steps = max(1, activity['level_goal'] - level)
        return Candidate('train', Tier.UPGRADE, values.level_step(level, activity['level_goal']),
                         TRAIN_DECISIONS * steps / 10, goal='postgame train')
    if kind == 'marathon':
        from ..planning.cost import FRAMES_PER_BATTLE
        from ..policies.marathon import BUDGET
        return Candidate('marathon', Tier.RACE, values.SMALL, BUDGET // (FRAMES_PER_BATTLE // DECISIONS_PER_BATTLE),
                         goal='postgame marathon')
    on_site = search_expected(100, odds=1 / SHINY_ODDS)
    return Candidate('shiny', Tier.FILLER, values.SMALL, (activity.get('expected') if walk else None) or on_site,
                     goal='postgame shiny')


def huntable(policy, snapshot, current_time=None):
    """Encounter rows the party can search now, as {species: [rows]}."""
    from .collection import matching_time, usable
    items = dict(snapshot.items)
    result = {}
    for row in policy.data.encounters:
        if current_time is not None and not matching_time(row['time'], current_time):
            continue
        if usable(policy, snapshot, row, items):
            result.setdefault(row['species'], []).append(row)
    return result


def reachable(policy, snapshot, rows):
    """The row with a route that is expected to take the fewest decisions, travel included, or None."""
    from .collection import encounter_points
    groups = {}
    for row in rows:
        key = (row['map'], row['method'], row['time'] == 'rare trees')
        groups.setdefault(key, {**row, 'chance': 0})['chance'] += row['chance']
    ranked = []
    for key, row in groups.items():
        route = policy.nav.walk(snapshot, key[0])
        if route is not None:
            ranked.append((search_expected(row['chance'], len(route)), key, row))
    for _, (mid, method, rare), row in sorted(ranked, key=lambda entry: entry[0])[:4]:
        points = encounter_points(policy, snapshot, mid, method, rare=rare)
        # An empty route is a patch in the region the player stands in.
        if points and policy.nav.regions.route(snapshot, mid, [point[:2] for point in points], cut=True, surf=True) is not None:
            return row
    return None


def actionable(policy, snapshot, current_time):
    """The better-DV hunts that can start at ``current_time``, as (species, row), best first."""
    if standing_down(policy, kind_key('quality')):
        return
    from .collection import wanted
    from .release import keeps_another
    searches = state(policy)['searches']
    rows = huntable(policy, snapshot, current_time)
    best = {}
    for mon in held(snapshot):
        if mon.species in rows:
            best[mon.species] = min(best.get(mon.species, 1.0), tail(policy.data, mon))
    candidates = []
    for species, odds in best.items():
        spent = effort(policy, species)
        if (not worth_hunting(odds, rows[species], spent) or searches.get(str(species), 0) >= SEARCH_BUDGET
                or standing_down(policy, hunt_key(species)) or wanted(policy, snapshot, species)
                or not keeps_another(policy, snapshot, species, dvs=(15,) * 5)):
            continue
        rate = max(catch_rate(odds, row, spent) for row in rows[species])
        candidates.append((-rate, species, odds, spent))
    for _, species, odds, spent in sorted(candidates)[:6]:
        row = reachable(policy, snapshot, rows[species])
        if row and worth_hunting(odds, [row], spent):
            yield species, row


def quality(policy, snapshot, current_time):
    for species, row in actionable(policy, snapshot, current_time):
        seen = [ident(mon) for mon in held(snapshot) if mon.species == species]
        nav = getattr(policy, 'nav', None)
        route = nav.walk(snapshot, row['map']) if nav is not None else None
        expected = search_expected(row.get('chance', 10), len(route) if route is not None else 0)
        return {'kind': 'quality', 'species': species, 'row': dict(row, started=policy.decisions),
                'started': policy.decisions, 'seen': seen, 'caught': 0, 'expected': expected,
                'tail': best_tail(policy.data, snapshot, species)}
    return None


def shiny(policy, snapshot, current_time):
    """A turn of the hunt for a shiny of a species held without one, or None. The species with the fewest turns goes
    first, then the one met most often."""
    from .places import blocked
    turns, kept = state(policy)['shiny_turns'], held(snapshot)
    plain = {mon.species for mon in kept} - {mon.species for mon in kept if mon.shiny}
    ranked = []
    for species, found in huntable(policy, snapshot, current_time).items():
        rows = [row for row in found if not standing_down(policy, f'shiny:{row["map"]}')]
        if species in plain and rows and 'shiny' not in blocked(policy, species):
            ranked.append((turns.get(str(species), 0), -max(row['chance'] for row in rows), species, rows))
    for _, _, species, rows in sorted(ranked, key=lambda entry: entry[:3])[:6]:
        row = reachable(policy, snapshot, rows)
        if row:
            maps = len(policy.nav.walk(snapshot, row['map']))
            # The row names no species, since a shiny of any other one is caught as well.
            return {'kind': 'shiny', 'species': species, 'row': {**row, 'species': None, 'started': policy.decisions},
                    'started': policy.decisions, 'since': policy.clock, 'maps': maps,
                    'expected': search_expected(row['chance'], maps, odds=1 / SHINY_ODDS),
                    'encounters': 0, 'in_battle': False, 'shinies': sum(mon.shiny for mon in kept)}
    return None


def pick_trainee(copies, power, sealed, stood_down):
    """The copy of one held species to train next, or None when none of them should train.

    ``sealed`` means a full party with nowhere to put a catch. tools/quality_hunt_watch.py uses this too.
    """
    best = max(copies, key=lambda mon: (power(mon), mon.level))
    party = [mon for mon in copies if mon.box is None and mon.level < 100]
    if best.box is not None and party:
        # A party copy within MIN_UPGRADE of the best keeps training, so a boxed copy only a little better
        # costs no PC trip.
        near = max(party, key=lambda mon: (power(mon), mon.level))
        if power(near) * (1 + MIN_UPGRADE) >= power(best):
            best = near
    if best.level >= 100 or stood_down(best) or best.box is not None and sealed:
        return None
    top = max((power(mon) for mon in copies if mon.level >= 100), default=None)
    if top is not None and not perfect(best) and power(best) <= top * (1 + MIN_UPGRADE):
        return None
    return best


def resting(policy, mon):
    """Whether training ``mon`` stood down or is up to a person's request."""
    return standing_down(policy, train_key(ident(mon))) or not unasked(policy, [mon])


def trainee(policy, snapshot, current_time):
    """Train the best copy of a species to its next multiple of ten levels.

    A copy below HUNT_FIRST_BELOW waits while a better-DV hunt for its species can start, so the training
    goes to the copy worth keeping.
    """
    data = policy.data
    coming, hunts = hunt_coming(policy, snapshot), None
    sealed = len(snapshot.party) >= 6 and bool(policy.no_room(snapshot))
    groups = {}
    for mon in held(snapshot):
        groups.setdefault(mon.species, []).append(mon)
    choices = []
    for species, copies in groups.items():
        best = pick_trainee(copies, lambda mon: potential(data, mon), sealed,
                            lambda mon: resting(policy, mon))
        if best is None:
            continue
        if best.level < HUNT_FIRST_BELOW and coming:
            if hunts is None:
                hunts = {hunted for hunted, _ in actionable(policy, snapshot, current_time)}
            if species in hunts:
                continue
        goal = min(100, (best.level // 10 + 1) * 10)
        cost = experience_at(goal, data.species[species]['growth']) - best.experience
        choices.append((best.box is not None, cost, species, ident(best), goal))
    if not choices:
        return None
    _, _, species, identity, goal = min(choices)
    return {'kind': 'train', 'identity': identity, 'species': species, 'level_goal': goal}


def train(policy, snapshot, mem, Goal, activity):
    from . import training
    project = policy.collection.get('training')
    fresh = not project or not project.get('postgame')
    if fresh:
        training.begin(policy, kinds.start(kinds.TERMINAL, {
            'identity': activity['identity'], 'target': activity['species'], 'item': None, 'species': activity['species'],
            'terminal': True, 'level_goal': activity['level_goal'], 'postgame': True}), snapshot)
    goal = training.journey(policy, snapshot, mem, Goal, terminal=True)
    if goal is None and fresh:
        stand_down(policy, train_key(activity['identity']))
    return goal
