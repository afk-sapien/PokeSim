"""What a finished Gold, Silver or Crystal run does once the Pokédex work runs out.

Red, Blue and Yellow keep playing after the collection is done: they hunt better-DV copies of owned
species and train the best copy of each species ten levels at a time. This module is the same work
for Gen II, plus a shiny search. The utility arbiter (planning/arbiter.py) picks among them:

1. A due Johto Marathon, in Tier.RACE, outranks every upgrade. Its six hour cooldown keeps it rare.
2. Training is Tier.UPGRADE and goes ahead of better-DV hunts, as in Red, Blue and Yellow.
3. Better-DV hunts sit in HUNT_TIER, the same constant Gen I uses. A shiny search shares that tier
   at a value so small that it runs only once no hunt, training or race is offered.
4. A League run is the fallback once the arbiter has nothing, so a finished run never goes quiet.

A better-DV hunt ends at its first better copy, so the arbiter weighs the next one afresh. A shiny
search runs until it meets a shiny or stalls, and the arbiter is asked again after each of its wild
battles, so a race that comes due or any other offer takes over. A wild shiny met at any time is
still always caught. An ongoing battle finishes before switching activities.

Collection work always comes first: the plan is rebuilt every step and only reaches this module when
no Pokédex, trade, breeding or clock-gated work is left.
"""
from copy import copy

from pokecore.gen2.ram import calculated_stats, experience_at

from ..investment import GOOD_TAIL, MIN_UPGRADE, SEARCH_BUDGET
from ..planning import arbiter, values
from ..planning.arbiter import Candidate, Tier
from ..planning.values import QUALITY, quality_catch
from ..policies.collection import HUNT_TIER
from .standdown import (DECISIONS_PER_BATTLE, forget, hunt_key, kind_key, search_expected, stand_down, standing_down,
                        train_key)
from .standdown import bound as standdown_bound
from . import kinds
from .ledger import HUNT_BALLS, ball_affordable, hunt_balls

# What a better copy is worth, per unit of drop in the species' best DV tail (planner design S3).
QUALITY_WEIGHT = QUALITY
# One wild Pokémon in this many is shiny.
SHINY_ODDS = 8192
# A copy below this level with an ordinary DV draw waits for its better-DV hunts before training.
HUNT_FIRST_BELOW = 80


def state(policy):
    data = policy.collection.get('postgame')
    if data is None or 'finished' not in data:
        data = policy.collection['postgame'] = migrate(data or {'activity': None, 'searches': {}, 'shiny_maps': []})
    return data


def migrate(data):
    """A new record of ``data`` in today's shape, which leaves ``data`` as it was."""
    # Activities finished, which a marathon waits on. Older saves only kept the recent ones, so they
    # count those. The rotation's recent list and shiny break are gone with the rotation.
    data = {**data, 'finished': len(data.get('recent', ()))}
    data.pop('recent', None)
    data.pop('shiny_break', None)
    data.setdefault('searches', {})
    data.setdefault('shiny_maps', [])
    return data


def own(policy):
    """The record as the build's own copy, which it may write.

    A build replaces what it changes and never edits a value the state held before it, so the build takes
    this copy of the record and its activity once, as it starts, and the activities replace the tables and
    lists inside them. Taking it again mid-build would leave the step's record stale.
    """
    data = state(policy)
    data = policy.collection['postgame'] = {**data, 'activity': copy(data['activity'])}
    return data


def potential(data, mon):
    """Stat total at level 100 with full stat experience, which compares copies of one species."""
    return sum(calculated_stats(data.species[mon.species]['stats'], 100, mon.dvs, (65535,) * 5))


def tail(data, mon):
    """The copy's rarity as the PC values it (release.rarity), or 1 when the DVs are unreadable."""
    from .release import rarity
    odds = rarity(data)(mon.species, tuple(mon.dvs))
    return 1.0 if odds is None else odds


def wild_dvs(raw):
    """The five DVs of a wild Pokémon from its two DV bytes, HP derived from the other four."""
    attack, defense, speed, special = raw[0] >> 4, raw[0] & 15, raw[1] >> 4, raw[1] & 15
    hp = (attack & 1) << 3 | (defense & 1) << 2 | (speed & 1) << 1 | special & 1
    return (hp, attack, defense, speed, special)


def catch_value(odds):
    """What the next catch is worth to a species whose best copy has DV tail ``odds``, as the arbiter values it."""
    return quality_catch(odds)


# The value per decision a better-DV catch has to earn. A species met in every wild battle is worth
# hunting until its best copy reaches GOOD_TAIL, as before. A rarer one stops much sooner: a 5% Larvitar
# hunt ends once its best copy is in the top 22%, where the next catch takes about 1500 decisions and
# rarely gains anything. Early postgame training earns about this much too: a Silver Charmander took
# about 3400 decisions per ten levels, a tenth of its level 100 credit of 0.5.
WORTH = catch_value(GOOD_TAIL) / DECISIONS_PER_BATTLE


def catch_rate(odds, row, effort=(0, 0)):
    """Value per decision of the next catch from ``row``, after ``effort`` (decisions, catches) on site.

    The encounter table's rate counts as one catch already seen. A dry run then stretches the expected
    decisions per catch, so a hunt that meets or catches less than the table says stops paying.
    """
    decisions, catches = effort
    return catch_value(odds) * (1 + catches) / (search_expected(row.get('chance', 10)) + decisions)


def worth_hunting(odds, rows, effort=(0, 0)):
    """Whether a better-DV catch from the best of ``rows`` still earns WORTH per decision."""
    return any(catch_rate(odds, row, effort) >= WORTH for row in rows)


def effort(policy, species, activity=None):
    """Decisions spent on site and copies caught in better-DV hunts for ``species``, ``activity`` included.

    Decisions on the way to the map are left out, as the plan's own map count.
    """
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
    """The encounter row a better-DV or shiny search walks, or None."""
    activity = (policy.collection.get('postgame') or {}).get('activity')
    return kinds.activity(activity).search_row(activity) if activity else None


def running_search(policy):
    """The encounter row the run searches and the postgame activity it belongs to, as (row, activity).

    The running goal (kinds.running, the one the goal watch takes) when it is a better-DV or shiny search.
    The Pokédex hunt keeps its target meanwhile, as when a manager's pin asks the postgame rung though the
    hunt rung is a tier ahead (collection.Rungs), so a running search comes first. Else the kept target,
    with no activity, or (None, None).
    """
    rules, record = kinds.running(policy.collection)
    if isinstance(rules, kinds.Activity) and (row := rules.search_row(record)):
        return row, record
    return policy.collection.get('target'), None


def quality_species(policy):
    """The species a better-DV hunt catches, or None."""
    _, activity = running_search(policy)
    return activity['species'] if activity and activity['kind'] == 'quality' else None


def hunt_project(policy, shiny=None):
    """The hunt the catch lines name (policies.catch_watch.hunt_label): the running search's or the hunt
    target's species and method, and whether it is a better-DV or a shiny hunt. A shiny session's row names
    no species, since any shiny on its map is its target, so ``shiny`` is the species of a shiny foe met, or
    None. None when nothing is searched."""
    row, activity = running_search(policy)
    if not row:
        return None
    kind = activity and activity['kind']
    species = activity['species'] if kind == 'quality' else shiny if kind == 'shiny' else row.get('species')
    return {'species': species, 'method': row.get('method'), 'dv_hunt': kind == 'quality',
            'shiny': kind == 'shiny'}


def hunt_catch(policy, snapshot, species, raw):
    """Whether a better-DV hunt catches the wild ``species`` with DV bytes ``raw``: only a copy of its
    species the PC would keep (release.keeps_another), so the next PC visit never releases it."""
    if species != quality_species(policy):
        return False
    from .release import keeps_another
    return keeps_another(policy, snapshot, species, dvs=wild_dvs(raw))


def shiny_session(policy, snapshot):
    """Whether a shiny session is walking its map, where its wild battles count as encounters.

    Running from the plain ones is the battle stance's work, since the session walks a hunt goal.
    """
    row, activity = running_search(policy)
    return bool(activity and activity['kind'] == 'shiny' and snapshot.map == row['map'])


def observe(policy, snapshot):
    """Count each wild battle once, including across a checkpoint restored during that battle.

    A marathon is observed on every step too, so its race clock runs on while other work suspends it.
    """
    activity = (policy.collection.get('postgame') or {}).get('activity')
    if activity:
        kinds.activity(activity).observe(policy, snapshot, activity)


def stall_key(policy):
    """The stand-down key of the search in progress, or None."""
    activity = (policy.collection.get('postgame') or {}).get('activity')
    return kinds.activity(activity).stall_key(activity) if activity else None


def stalled_kind(policy, keys):
    """The kind of the search a stall caught running, when the stall's objectives ``keys`` name it, or None.

    A search suspended while other work held the plan was not what stalled, so it never counts: only the
    running goal (kinds.running) does.
    """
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
    # A finished activity hands over to the next one in the same step, so the run never idles between them.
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
    # The one place any activity resumes: policy.story suspends it at the start of each decision, and only its
    # own step with a goal takes it up again, so kinds.running never names an activity other work holds.
    if data['activity'] is activity:
        activity['suspended'] = not goal
    return goal


def done(policy, snapshot, activity, current_time):
    """Whether the activity in progress has ended."""
    return kinds.activity(activity).done(policy, snapshot, activity, current_time)


def hunting(policy, snapshot):
    """Whether a hunt may start: room for a catch, a ball pocket that can catch and HUNT_BALLS balls."""
    return not policy.no_room(snapshot) and snapshot.can_catch and hunt_balls(policy.data, snapshot) >= HUNT_BALLS


def hunt_coming(policy, snapshot):
    """Whether a hunt starts now or once an errand the planner offers has run: a box change at the PC for
    room, or the shop's ball errand, which buys only with money past the reservations. Without either,
    a copy that waited for its hunt waited on nothing."""
    data = policy.data
    return not policy.no_room(snapshot) and (hunt_balls(data, snapshot) >= HUNT_BALLS or ball_affordable(data, snapshot))


def offers(policy, snapshot, current_time, shiny_search=True):
    """What each postgame activity would start now, by kind. Asking changes no saved state.

    A kind that stands down, after the guard loaded one save twice while it ran (standdown.kind_key), offers
    nothing until its stand-down runs out.
    """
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


def choose(policy, snapshot, mem, current_time):
    """The activity the arbiter picks, or a League run once it has nothing."""
    found = offers(policy, snapshot, current_time)
    options = [candidate(policy, snapshot, activity) for activity in found.values()]
    pick = arbiter.choose(options, snapshot)
    shadow = getattr(policy, 'shadow', None)
    if shadow is not None and pick is not None:
        # The arbiter decides here, so this point always agrees, as Gen I's collection point does.
        shadow.compare('postgame', lambda: options, pick.key)
    if pick is not None:
        activity = found[pick.key]
        if pick.key == 'quality':
            # The picked hunt keeps the chance a met copy is better and F, the chance one turns up.
            chance, full = quality_chance(policy, snapshot, activity)
            activity.update(hunt_chance=chance, hunt_F=full)
        kinds.activity(activity).picked(policy, activity)
        return activity
    # A League run is the fallback once nothing else is left. In the old rotation it took about one
    # turn in eleven but ran far longer than a hunt, so Gold spent 28% of its frames on rematches.
    from .collection import postgame_league
    if not any(mon.egg for mon in snapshot.party) and postgame_league(policy, snapshot, mem, current_time):
        return {'kind': 'league'}
    return None


def outranked(policy, snapshot, activity, current_time):
    """Whether another offer takes the turn from the activity in progress (a shiny search's rule)."""
    return kinds.activity(activity).outranked(policy, snapshot, activity, current_time)


# Estimates in decisions, the unit of the postgame's own search costs: ten levels of training, from a
# Silver Charmander that took about 3400 decisions per ten levels.
TRAIN_DECISIONS = 3400


def quality_tries(activity, per_catch):
    """The catches a better-DV hunt makes before it stands down (standdown.bound), at ``per_catch``
    decisions each."""
    return standdown_bound(activity.get('expected') or search_expected(activity['row'].get('chance', 10))) / per_catch


def quality_chance(policy, snapshot, activity):
    """A better-DV hunt's chance a met copy is better, its best DV tail, and F, the chance one turns up
    before it stands down."""
    species = activity['species']
    odds = best_tail(policy.data, snapshot, species)
    decisions, catches = effort(policy, species)
    per_catch = (search_expected(activity['row'].get('chance', 10)) + decisions) / (1 + catches)
    return odds, values.full_chance(odds, quality_tries(activity, per_catch))


def candidate(policy, snapshot, activity, walk=True):
    """The arbiter's candidate for a postgame activity, in decisions.

    A better-DV hunt is worth its catch times the chance a better copy turns up before it stands down
    (values.hunt_catch), where a met copy is better with the best DV tail's odds. Its frames are the
    catches it takes to find one better copy, priced from the rate on site after the effort spent there.
    Training is worth its share of the level 100 credit. A race and a shiny search are worth SMALL, and
    their tiers rank them.

    A hunt and a shiny search count the walk to their map from its map count at the start, unless ``walk`` is
    False: the collection rungs add the walk to a goal's map themselves (collection.Rungs.travel).
    """
    kind = activity['kind']
    if kind == 'quality':
        species = activity['species']
        odds = best_tail(policy.data, snapshot, species)
        needed = 1 / max(odds, 1e-6)
        decisions, catches = effort(policy, species)
        per_catch = (search_expected(activity['row'].get('chance', 10)) + decisions) / (1 + catches)
        on_site = search_expected(activity['row'].get('chance', 10))
        travel = max(0, (activity.get('expected') or on_site) - on_site) if walk else 0
        return Candidate('quality', HUNT_TIER, values.hunt_catch(odds, odds, quality_tries(activity, per_catch)),
                         travel + per_catch * needed, goal='postgame quality')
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
    """Encounter rows the party can search now, grouped as {species: [rows]}."""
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
    """The searchable row with a route there that is expected to take the fewest decisions, travel
    included, as a target, or None."""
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
    """The better-DV hunts that can start at ``current_time``, as (species, row), best first.

    A held species qualifies when an encounter row lists it at this time of day, its next catch earns
    at least WORTH, searches for it remain, it is not standing down and not wanted, and a row is
    reachable. Only the six that earn the most per decision are tried. ``quality`` offers the first,
    and ``trainee`` holds a copy back only for one of them. While the quality kind stands down (offers),
    none can start, so the list is empty and no copy waits on a hunt that is not offered.
    """
    if standing_down(policy, kind_key('quality')):
        return
    from .collection import wanted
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
                or standing_down(policy, hunt_key(species)) or wanted(policy, snapshot, species)):
            continue
        rate = max(catch_rate(odds, row, spent) for row in rows[species])
        candidates.append((-rate, species, odds, spent))
    for _, species, odds, spent in sorted(candidates)[:6]:
        row = reachable(policy, snapshot, rows[species])
        if row and worth_hunting(odds, [row], spent):
            yield species, row


def quality(policy, snapshot, current_time):
    """A better-DV hunt for the owned species whose next catch earns the most per decision (actionable)."""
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
    """A shiny session on a grass map with many species, away from the maps searched lately."""
    from .collection import encounter_points
    data = state(policy)
    maps = {}
    for rows in huntable(policy, snapshot, current_time).values():
        for row in rows:
            if row['method'] == 'grass':
                maps.setdefault(row['map'], set()).add(row['species'])
    ranked = []
    for mid, species in maps.items():
        if standing_down(policy, f'shiny:{mid}'):
            continue
        route = policy.nav.walk(snapshot, mid)
        if route is not None:
            ranked.append((mid in data['shiny_maps'], -len(species), len(route), mid))
    for _, _, maps, mid in sorted(ranked)[:4]:
        points = encounter_points(policy, snapshot, mid, 'grass')
        if points and policy.nav.regions.route(snapshot, mid, [point[:2] for point in points], cut=True, surf=True) is not None:
            # Asking changes no saved state. The map counts as searched once the arbiter picks it.
            row = {'map': mid, 'method': 'grass', 'time': 'any', 'species': None,
                   'chance': 100, 'started': policy.decisions}
            return {'kind': 'shiny', 'row': row, 'started': policy.decisions, 'maps': maps,
                    'expected': search_expected(100, maps, odds=1 / SHINY_ODDS),
                    'encounters': 0, 'in_battle': False,
                    'shinies': sum(mon.shiny for mon in held(snapshot))}
    return None


def pick_trainee(copies, power, sealed, stood_down):
    """The copy of one held species to train next, or None when none of them should train.

    Each copy has `level`, `box` and `dvs`. `power` rates a copy, `stood_down` says whether its
    training is standing down, and `sealed` means a full party with nowhere to put a catch.
    tools/quality_hunt_watch.py counts the trainees left with this same rule.
    """
    best = max(copies, key=lambda mon: (power(mon), mon.level))
    party = [mon for mon in copies if mon.box is None and mon.level < 100]
    if best.box is not None and party:
        # A party copy within MIN_UPGRADE of the best keeps training, so a boxed copy only a little
        # better costs no PC trip. Silver hatched Cyndaquils one after another and trained each to a
        # level 20 Quilava, since a boxed Quilava 0.3% stronger kept the party one from training and
        # a boxed Cyndaquil's step was the cheapest, so each save made 4 to 6 PC withdrawals.
        near = max(party, key=lambda mon: (power(mon), mon.level))
        if power(near) * (1 + MIN_UPGRADE) >= power(best):
            best = near
    if best.level >= 100 or stood_down(best) or best.box is not None and sealed:
        return None
    top = max((power(mon) for mon in copies if mon.level >= 100), default=None)
    if top is not None and not perfect(best) and power(best) <= top * (1 + MIN_UPGRADE):
        return None
    return best


def trainee(policy, snapshot, current_time):
    """Train the best copy of a species to its next multiple of ten levels, as Gen I does.

    A species is skipped when a level 100 copy is already about as strong. A copy below HUNT_FIRST_BELOW
    waits while a better-DV hunt for its species can start at ``current_time`` (actionable), now or once
    an errand the planner offers has run (hunt_coming), so the training goes to the copy worth keeping.
    A hunt listed only at another time of day, out of reach, standing down or wanted holds no copy back.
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
                            lambda mon: standing_down(policy, train_key(ident(mon))))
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
        # The trainee could not even start, so it waits before it is picked again.
        stand_down(policy, train_key(activity['identity']))
    return goal
