"""The bot's own jobs in Red, Blue and Yellow, read from the collection's projects."""
from __future__ import annotations

from ..planning import jobs as record
from ..trade.preferences import answers
from . import collection as c

CAUGHT = frozenset(c.CATCH_MODES + ('gift', 'trade', 'fossil', 'prize'))


def job(project, owned):
    """The job ``project`` is, or None for work that only serves others."""
    method = project['method']
    if method == 'marathon':
        return record.marathon()
    if method in ('train', 'day_care'):
        parent = project['parent']
        return record.train(c.name(parent), c.dex(parent), project.get('target_level', 100), project.get('trainee_key'))
    if method not in CAUGHT and method != 'evolve':
        return None
    who, species = c.name(project['species']), c.dex(project['species'])
    if method == 'evolve':
        return record.evolve(c.name(project['parent']), who, species, species in owned)
    if project.get('dv_hunt'):
        return record.better(who, species)
    return record.catch(who, species, species in owned)


def now(policy, snapshot):
    """What the bot does now (planning/jobs.py Now)."""
    project, goal = policy.collection.project, policy.goal
    if policy.requests is not None and policy.requests.active is not None:
        return record.Now()
    if snapshot.map in c.LEAGUE or project and project['method'] == 'rematch':
        return record.Now(why=record.AFTER_LEAGUE)
    title = None if goal is None else goal.title
    found = job(project, snapshot.owned) if project else None
    if found is None:
        return record.Now(why=record.after(title) if title else None)
    offer = policy.goal_offer
    serves = offer is not None and offer.goal is goal and offer.kind != 'collection'
    return record.Now(found, title if serves else None)


def ranked(policy, snapshot):
    """The jobs the collection would start, best first, or None while it cannot rank them."""
    collection = policy.collection
    rows = collection._named(snapshot, policy.nav, policy.rng)
    if isinstance(rows, str):
        return None
    paused = (collection.paused or {}).get('project')
    projects = ([paused] if paused else []) + [project for _, project, _, failure, _, _ in rows if failure is None]
    return record.distinct(job(project, snapshot.owned) for project in projects)


def met(snapshot, wanted):
    """Whether the goal of ``wanted`` is reached already."""
    if wanted.kind == record.TRAIN and wanted.key:
        party = [{'trainer_id': mon.trainer_id, 'dvs': mon.dvs, 'species': mon.species, 'level': mon.level}
                 for mon in snapshot.party]
        return any(mon['level'] >= wanted.level and answers(mon, wanted.key)
                   for mon in party + list(snapshot.storage_entries()))
    return wanted.entry and wanted.species in snapshot.owned


def story(policy, snapshot):
    if policy.collection.completed_champion:
        return None
    return {'title': record.CHAMPION, 'note': f'{snapshot.badges.bit_count()} of 8 badges'}
