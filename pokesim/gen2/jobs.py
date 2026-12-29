"""The bot's own jobs in Gold, Silver and Crystal, read from the collection's rungs and the postgame activities."""
from __future__ import annotations

from pokecore.gen2.tables import npc_trades, prizes
from pokecore.identity import family_key

from ..planning import arbiter
from ..planning import jobs as record

GIFTS = {'gift_eevee': 133, 'gift_dratini': 147, 'gift_tyrogue': 236}
CATCHES = frozenset({'gifts', 'legends', 'returned', 'lapras', 'celebi', 'prizes', 'npc_trades', 'breed'})
KANTO = 'Beat Red'
AFTER_TOWER = 'Starts after this Battle Tower challenge'


def name(policy, species):
    return policy.data.species[species]['name']


def key_of(identity, species):
    return family_key(*identity, species)


def caught(policy, snapshot, rung, goal):
    """The species the catch ``goal`` of ``rung`` brings, or None."""
    trip = getattr(goal, 'trip', None) or goal
    if rung == 'gifts':
        return GIFTS.get(trip.key)
    if rung == 'prizes':
        return next((row[0] for row in prizes(policy.data.game) if row[0] not in snapshot.owned), None)
    if rung == 'npc_trades':
        return next((trade.give for trade in npc_trades(policy.data.game) if trade.map_name == trip.map_name), None)
    if rung == 'breed':
        from .breeding import pairings
        project = policy.collection.get('breeding')
        if project:
            return project['target']
        return min((row[0] for row in pairings(policy, snapshot)), default=None)
    return trip.species


def training(policy, snapshot, project):
    species, target = project['species'], project['target']
    if not project.get('terminal') and target != species:
        return record.evolve(name(policy, species), name(policy, target), target, target in snapshot.owned)
    return record.train(name(policy, species), species, project.get('level_goal') or 100,
                        key_of(project['identity'], species))


def activity(policy, row):
    """The job a postgame activity is. A League run is none."""
    kind = row['kind']
    if kind == 'quality':
        return record.better(name(policy, row['species']), row['species'])
    if kind == 'train':
        return record.train(name(policy, row['species']), row['species'], row['level_goal'],
                            key_of(row['identity'], row['species']))
    if kind == 'marathon':
        return record.marathon()
    if kind == 'shiny':
        # The session walks one map for any shiny, so it has a place and no species.
        return record.Job(record.SHINY, f'Hunt a shiny at {policy.data.maps[row["row"]["map"]]["name"]}')
    return None


def next_training(policy, snapshot, current_time):
    """The training project under way or the one the rung would begin, or None."""
    from .standdown import standing_down, train_key
    from .training import kept_projects, sealed
    project = policy.collection.get('training')
    if project and project.get('request') is None and not project.get('postgame'):
        return project
    closed = sealed(policy, snapshot)
    rows = [row for row in kept_projects(policy, snapshot, current_time)
            if not standing_down(policy, train_key(row[3])) and not (row[1] and closed)]
    if not rows:
        return None
    _, _, species, identity, target, _ = min(rows)
    return {'species': species, 'target': target, 'identity': identity}


def job(policy, snapshot, rung, goal, current_time):
    """The job rung ``rung`` works on with ``goal``, or None for work that only serves others."""
    if rung == 'hunt':
        species = (goal.trip or goal).species
        if species is None:
            return None
        from .collection import hunt_repeats
        if hunt_repeats(policy, snapshot, species):
            return record.better(name(policy, species), species)
        return record.catch(name(policy, species), species, species in snapshot.owned)
    if rung == 'training':
        project = next_training(policy, snapshot, current_time)
        return None if project is None else training(policy, snapshot, project)
    if rung not in CATCHES:
        return None
    species = caught(policy, snapshot, rung, goal)
    return None if species is None else record.catch(name(policy, species), species, species in snapshot.owned)


def picked(policy, snapshot, working, current_time):
    """The job of the rung the last decision picked, whose goal is ``working``, or None."""
    rung = getattr(policy, 'ladder_record', None)
    if rung == 'postgame':
        row = (policy.collection.get('postgame') or {}).get('activity')
        return activity(policy, row) if row else None
    return None if rung is None or working is None else job(policy, snapshot, rung, working, current_time)


def collecting(policy, snapshot, current_time):
    """What the bot does once Red is beaten."""
    if policy.in_league(snapshot) or policy.collection.get('funding') is not None:
        return record.Now(why=record.AFTER_LEAGUE)
    if policy.collection.get('tower'):
        return record.Now(why=AFTER_TOWER)
    goal, working = policy.goal, getattr(policy, 'collection_goal', None)
    label = None if goal is None else goal.label
    found = picked(policy, snapshot, working, current_time)
    if found is None:
        return record.Now(why=record.after(label) if label else None)
    serves = goal is not working or getattr(goal, 'trip', None) is not None
    return record.Now(found, label if serves else None)


def now(policy, snapshot, current_time):
    """What the bot does now (planning/jobs.py Now)."""
    if policy.requests is not None and policy.requests.active is not None or 'champion' not in policy.completed:
        return record.Now()
    if 'red' in policy.completed:
        return collecting(policy, snapshot, current_time)
    return record.Now(record.Job(record.STORY, KANTO), f'{(snapshot.badges >> 8).bit_count()} of 8 Kanto badges')


def ranked(policy, snapshot, mem, Goal, current_time):
    """The jobs the plan would start, best first, or None while it cannot rank them."""
    from . import postgame
    from .collection import journey, undone
    if 'red' not in policy.completed or policy.in_league(snapshot):
        return None
    with undone(policy):
        policy.ladder_survey, policy.ladder_skipped = True, []
        journey(policy, snapshot, mem, Goal)
        if policy.ladder_hold is not None or policy.collection_asked:
            return None
        goals = {offer.candidate.key: offer for offer in policy.collection_offers}
        found = []
        for candidate in arbiter.rank(policy.ladder_offers):
            offer = goals.get(candidate.key)
            if offer is not None and offer.source != 'postgame':
                found.append(job(policy, snapshot, offer.source, offer.goal, current_time))
        # The postgame rung offers one activity, so the ones behind it come from its own ranking.
        row = postgame.state(policy)['activity']
        found.append(activity(policy, row) if row else None)
        offers = postgame.offers(policy, snapshot, current_time)
        for candidate in arbiter.rank([postgame.candidate(policy, snapshot, each) for each in offers.values()]):
            found.append(activity(policy, offers[candidate.key]))
    return record.distinct(found)


def met(snapshot, wanted):
    """Whether the goal of ``wanted`` is reached already."""
    if wanted.kind == record.TRAIN:
        return any(mon.level >= wanted.level and family_key(mon.trainer_id, mon.dvs, mon.species) == wanted.key
                   for mon in snapshot.party + snapshot.stored if not mon.egg)
    return wanted.entry and wanted.species in snapshot.owned


def story(policy, snapshot):
    if 'champion' in policy.completed:
        return None
    return {'title': record.CHAMPION, 'note': f'{(snapshot.badges & 0xFF).bit_count()} of 8 badges'}
