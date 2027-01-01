"""What a finished Gen II run does once the Pokédex work runs out: better-DV hunts, training, marathons and
a shiny search."""
from copy import copy

from pokecore.gen2.ram import calculated_stats, experience_at
from pokecore.identity import family

from ..investment import MIN_UPGRADE
from ..pcvalue import RARITY_STEP, unfinished
from ..planning.jobs import BETTER, MARATHON, SHINY, TRAIN
from ..planning.ledger import box_wanted
from ..planning.rotation import RARE, finish_rank
from .standdown import (forget, hunt_key, kind_key, search_expected, stand_down, standing_down, train_key)
from . import kinds
from .ledger import HUNT_BALLS, hunt_balls
from .requests import unasked

SHINY_ODDS = 8192
# The share of DV draws at least as good as a perfect one (tail).
PERFECT = 1 / 65536
# The activity of each kind of turn this module runs.
ACTIVITY = {BETTER: 'quality', SHINY: 'shiny', TRAIN: 'train', MARATHON: 'marathon'}


def state(policy):
    data = policy.collection.get('postgame')
    if data is None or data.keys() != {'activity', 'finished'}:
        data = policy.collection['postgame'] = migrate(data or {'activity': None})
    return data


def migrate(data):
    """A new record in today's shape, which leaves ``data`` as it was."""
    # Older saves kept only the recent activities, so ``finished`` starts from those.
    data = {'finished': len(data.get('recent', ())), **data}
    for old in ('recent', 'shiny_break', 'shiny_maps', 'shiny_turns', 'effort', 'searches'):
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


def bars(policy, species, copies):
    """{group: what a better copy of it must beat (pcvalue.to_beat)} for the DVs of the ``copies`` of ``species`` held."""
    from ..pcvalue import group, group_key, to_beat
    from .release import rarity
    best, gone = {}, policy.collection.get('let_go') or {}
    for dvs in copies:
        odds, key = rarity(policy.data)(species, tuple(dvs)), group(species, dvs)
        best[key] = min(best.get(key, 1.0), 1.0 if odds is None else odds)
    return {key: to_beat(rarest, gone.get(group_key(key))) for key, rarest in best.items()}


def best_tail(policy, snapshot, species):
    """What a better copy must beat (bars), or 1 with none held. Any letter of Unown is met, each with its own bar, so
    there it is the one bar that would keep as many."""
    from ..pcvalue import UNOWN, unown_letter
    from .release import families
    found = bars(policy, species, [mon.dvs for mon in held(snapshot) if mon.species == species])
    if species != UNOWN or not found:
        return found.get((species, 0), 1.0)
    return RARITY_STEP * families(policy.data).chance_within(
        species, unown_letter, {letter: bar / RARITY_STEP for (_, letter), bar in found.items()})


def kept_chance(tail):
    """The chance that a wild copy is kept over ``tail`` (best_tail)."""
    return tail / RARITY_STEP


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


def journey(policy, snapshot, mem, Goal, current_time, kind, start=True):
    """The next step of the activity ``kind``, or None once it is over. With ``start`` a new one may begin."""
    own(policy)
    data = state(policy)
    activity = data['activity']
    if activity and activity['kind'] == kind and done(policy, snapshot, activity, current_time):
        finish(policy)
        activity = None
    elif activity and activity['kind'] != kind:
        activity = None
    if activity is None:
        activity = offer(policy, snapshot, current_time, kind) if start else None
        if activity is None:
            return None
        activity = data['activity'] = kinds.start(kinds.activity(activity), activity)
    goal = kinds.activity(activity).step(policy, snapshot, mem, Goal, data, activity)
    # policy.story suspends the activity at the start of each decision. Only its own step may resume it, so
    # kinds.running never names an activity other work holds.
    if data['activity'] is activity:
        activity['suspended'] = not goal
    return goal or None


def done(policy, snapshot, activity, current_time):
    return kinds.activity(activity).done(policy, snapshot, activity, current_time)


def hunting(policy, snapshot, kind='quality'):
    """Whether a hunt of ``kind`` may start now."""
    from .release import full, second_room, shiny_full
    return (not (shiny_full if kind == 'shiny' else full)(policy, snapshot, room=second_room) and snapshot.can_catch
            and hunt_balls(policy, snapshot) >= HUNT_BALLS)


def offer(policy, snapshot, current_time, kind):
    """The activity ``kind`` would start now, or None. Asking changes no saved state."""
    if standing_down(policy, kind_key(kind)):
        return None
    if kind == 'train':
        return trainee(policy, snapshot)
    if kind == 'marathon':
        from . import marathon
        return marathon.candidate(snapshot) if marathon.eligible(policy, snapshot, state(policy)['finished']) else None
    if not hunting(policy, snapshot, kind):
        return None
    return (quality if kind == 'quality' else shiny)(policy, snapshot, current_time)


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
    """The row with a route where the species swarms today, then whose map waited longest for a turn, then the one
    expected to take the fewest decisions, travel included, or None."""
    from .collection import encounter_points
    from .swarms import swarming
    place = policy.turns.rotation.place
    groups = {}
    for row in rows:
        key = (row['map'], row['method'], row['time'] == 'rare trees')
        groups.setdefault(key, {**row, 'chance': 0})['chance'] += row['chance']
    ranked = []
    for key, row in groups.items():
        route = policy.nav.walk(snapshot, key[0])
        if route is not None:
            ranked.append(((not swarming(policy, row), place(policy.data.maps[key[0]]['constant']),
                            search_expected(row['chance'], len(route))), key, row))
    for _, (mid, method, rare), row in sorted(ranked, key=lambda entry: entry[0])[:4]:
        points = encounter_points(policy, snapshot, mid, method, rare=rare)
        # An empty route is a patch in the region the player stands in.
        if points and policy.nav.regions.route(snapshot, mid, [point[:2] for point in points], cut=True, surf=True) is not None:
            return row
    return None


def nearest(policy, snapshot, kind, found):
    """(species, row) of the hunt in ``found``, {species: rows}, whose species is next for a turn of ``kind``
    (Rotation.wait), then the one met most often, or None."""
    from .swarms import left
    found = {species: rows for species, every in found.items() if (rows := left(policy, kind, every))}
    leads = unfinished_leads(policy, snapshot)
    met = {species: max(row['chance'] for row in rows) for species, rows in found.items()}

    def wait(species):
        lead = leads.get(species)
        kept = kept_chance(best_tail(policy, snapshot, species)) if kind == BETTER else None
        odds = {} if kept is None else {'odds': kept * met[species], 'rare': kept < RARE}
        return policy.turns.rotation.wait(kind, family(species), rank=finish_rank(kind, lead and lead.level, False), **odds)
    ranked = sorted(found, key=lambda species: (wait(species), -met[species], species))
    for species in ranked[:6]:
        row = reachable(policy, snapshot, found[species])
        if row:
            return species, row
    return None


def unfinished_leads(policy, snapshot):
    """{species: its best copy} for each that can train toward level 100 beside one that is there."""
    from .release import release_rated
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    leads = [row.entry.record for row in unfinished(rated)]
    return {mon.species: mon for mon in leads if not resting(policy, mon)}


def quality(policy, snapshot, current_time):
    """A hunt for a better copy of a species held, or None."""
    from .collection import filled_lately, wanted
    from .release import keeps_another
    rows = huntable(policy, snapshot, current_time)
    found = {species: rows[species] for species in {mon.species for mon in held(snapshot)} & rows.keys()
             if not filled_lately(policy, species) and best_tail(policy, snapshot, species) > PERFECT
             and not standing_down(policy, hunt_key(species)) and not wanted(policy, snapshot, species)
             and keeps_another(policy, snapshot, species, dvs=(15,) * 5)
             and not any(policy.leaves_wild(snapshot, species, level)
                         for level in {row['level'] for row in rows[species] if 'level' in row})}
    pick = nearest(policy, snapshot, BETTER, found)
    if pick is not None:
        species, row = pick
        seen = [ident(mon) for mon in held(snapshot) if mon.species == species]
        nav = getattr(policy, 'nav', None)
        route = nav.walk(snapshot, row['map']) if nav is not None else None
        expected = search_expected(row.get('chance', 10), len(route) if route is not None else 0)
        return {'kind': 'quality', 'species': species, 'row': dict(row, started=policy.decisions),
                'started': policy.decisions, 'seen': seen, 'caught': 0, 'expected': expected,
                'tail': best_tail(policy, snapshot, species)}
    return None


def shiny(policy, snapshot, current_time):
    """A hunt for a shiny of a species held without one, or None."""
    from .collection import filled_lately
    from .places import blocked
    kept, found = held(snapshot), {}
    plain = {mon.species for mon in kept if not filled_lately(policy, mon.species)} - {mon.species for mon in kept if mon.shiny}
    for species, open_rows in huntable(policy, snapshot, current_time).items():
        rows = [row for row in open_rows if not standing_down(policy, f'shiny:{row["map"]}')]
        if species in plain and rows and 'shiny' not in blocked(policy, species):
            found[species] = rows
    pick = nearest(policy, snapshot, SHINY, found)
    if pick is None:
        return None
    species, row = pick
    maps = len(policy.nav.walk(snapshot, row['map']))
    # The row names no species, since a shiny of any other one is caught as well.
    return {'kind': 'shiny', 'species': species, 'row': {**row, 'species': None, 'started': policy.decisions},
            'started': policy.decisions, 'maps': maps, 'expected': search_expected(row['chance'], maps, odds=1 / SHINY_ODDS),
            'encounters': 0, 'in_battle': False, 'shinies': sum(mon.shiny for mon in kept)}


def pick_trainee(copies, power, sealed, stood_down):
    """The copy of one held species to train next, or None when none of them can. ``sealed`` means a full party with
    nowhere to put a catch."""
    copies = [mon for mon in copies if mon.level < 100 and not stood_down(mon) and not (mon.box is not None and sealed)]
    if not copies:
        return None
    best = max(copies, key=lambda mon: (power(mon), mon.level))
    party = [mon for mon in copies if mon.box is None]
    if best.box is not None and party:
        # A party copy within MIN_UPGRADE of the best keeps training, so a boxed copy only a little better
        # costs no PC trip.
        near = max(party, key=lambda mon: (power(mon), mon.level))
        if power(near) * (1 + MIN_UPGRADE) >= power(best):
            return near
    return best


def resting(policy, mon):
    """Whether training ``mon`` stood down or is up to a person's request."""
    return standing_down(policy, train_key(ident(mon))) or not unasked(policy, [mon])


def sole_stage(data, inside, species):
    """Whether training evolves the only copy of ``species`` away while every stage it reaches is held already, by the
    Counter ``inside``."""
    grown = [evo['species'] for evo in data.species[species].get('evolutions', ()) if evo['method'] in {'level', 'happiness', 'stat'}]
    return inside[species] == 1 and bool(grown) and all(inside[stage] for stage in grown)


def trainee(policy, snapshot):
    """Train the best copy of a species toward level 100, for as long as its turn lasts. A species with no copy at
    level 100 goes first, but a sole_stage only in one turn of rotation.STAGE_TRAINING. Then the one that waited
    longest for a turn. While the PC is short of room the ones of unfinished_leads that free a place go before them in
    two turns of three (rotation.finish_rank)."""
    from .collection import present
    from .release import headroom, rating
    data, wait = policy.data, policy.turns.rotation.wait
    keeps, inside = policy.turns.rotation.keeps_stages, present(snapshot)
    sealed = len(snapshot.party) >= 6 and bool(policy.no_room(snapshot))
    leads = unfinished_leads(policy, snapshot)
    frees = rating(policy, snapshot).finishers if leads and box_wanted(headroom(snapshot), False) else ()

    def pick(copies):
        return pick_trainee(copies, lambda mon: potential(data, mon), sealed, lambda mon: resting(policy, mon))
    groups = {}
    for mon in held(snapshot):
        groups.setdefault(mon.species, []).append(mon)
    choices = []
    for species, copies in groups.items():
        lead = leads.get(species)
        best = pick([lead] if lead else []) or pick(copies)
        if best is None:
            continue
        level = best.level if best is lead else None
        cost = experience_at(100, data.species[species]['growth']) - best.experience
        first = all(mon.level < 100 for mon in copies) and not (keeps and sole_stage(data, inside, species))
        turn = wait(TRAIN, family(species), first, finish_rank(TRAIN, level, species in frees))
        choices.append((turn, best.box is not None, cost, species, ident(best)))
    if not choices:
        return None
    *_, species, identity = min(choices)
    return {'kind': 'train', 'identity': identity, 'species': species, 'level_goal': 100}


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
