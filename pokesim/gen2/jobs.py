"""The bot's own jobs in Gold, Silver and Crystal, read from the rungs and postgame activities that take a turn."""
from __future__ import annotations

from pokecore.identity import family_key

from ..planning import jobs as record
from . import presents

KANTO = 'Beat Red'


def name(policy, species):
    return policy.data.species[species]['name']


def key_of(identity, species):
    return family_key(*identity, species)


def training(policy, snapshot, project):
    species, target = project['species'], project['target']
    if not project.get('terminal') and target != species:
        return record.evolve(name(policy, species), name(policy, target), target, target in snapshot.owned)
    return record.train(name(policy, species), species, project.get('level_goal') or 100,
                        key_of(project['identity'], species))


def activity(policy, row):
    """The job a postgame activity is."""
    kind = row['kind']
    if kind == 'quality':
        return record.better(name(policy, row['species']), row['species'])
    if kind == 'train':
        return record.train(name(policy, row['species']), row['species'], row['level_goal'],
                            key_of(row['identity'], row['species']))
    if kind == 'marathon':
        return record.marathon()
    if kind == 'shiny' and 'species' in row:
        return record.shiny(name(policy, row['species']), row['species'])
    return None


def hunt(policy, snapshot, species):
    from .collection import held_again, hunt_repeats
    if hunt_repeats(policy, snapshot, species):
        return record.better(name(policy, species), species)
    purpose = (None if held_again(policy, snapshot, species) else record.TRADE if policy.demand.get(species) else
               record.PARTNER if species in policy.collection.get('prerequisites', ()) else record.ITEM)
    return record.catch(name(policy, species), species, species in snapshot.owned, purpose)


def breed(policy, snapshot, species):
    return record.breed(name(policy, species), species, species in snapshot.owned)


def of(policy, snapshot, rung, goal):
    """The job a turn of ``rung`` with ``goal`` is, or None. It reads the record the rung just wrote."""
    state = policy.collection
    if rung == 'explore':
        return record.explore()
    if rung == 'postgame':
        return activity(policy, state['postgame']['activity'])
    if rung == 'training':
        return training(policy, snapshot, state['training']) if state.get('training') else None
    if rung == 'breed':
        # Its parents may be home again while the egg still has to hatch.
        species = (state.get('breeding') or {}).get('target') or next((mon.species for mon in snapshot.party if mon.egg), None)
        return species and breed(policy, snapshot, species)
    species = (getattr(goal, 'trip', None) or goal).species
    if species is None:
        return None
    if rung == 'hunt':
        # A present for a linked game is an errand, so the queue shows none.
        return None if species == presents.hunted(policy) else hunt(policy, snapshot, species)
    return record.catch(name(policy, species), species, species in snapshot.owned)


def now(policy, snapshot):
    """What the bot does now (planning/jobs.py Now). A visit is no job, so the turn it cut into stays."""
    if policy.requests is not None and policy.requests.active is not None or 'champion' not in policy.completed:
        return record.Now()
    if 'red' not in policy.completed:
        return record.Now(record.Job(record.STORY, KANTO), f'{(snapshot.badges >> 8).bit_count()} of 8 Kanto badges')
    funding = policy.collection.get('funding')
    if funding is not None:
        run, species = policy.collection.get('funding_pair') or (None, None)
        return record.Now(breed(policy, snapshot, species) if run == funding else None, note=record.EARNING)
    if policy.in_league(snapshot) or policy.collection.get('tower'):
        return record.Now()
    return record.Now(policy.turns.job)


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
