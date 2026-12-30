"""The bot's own jobs in Red, Blue and Yellow, read from the collection's projects."""
from __future__ import annotations

from dataclasses import replace

from ..planning import jobs as record
from ..trade.preferences import answers
from . import collection as c

CAUGHT = frozenset(c.CATCH_MODES + ('gift', 'trade', 'fossil', 'prize'))


def job(project, owned):
    """The job ``project`` is, with the name of its turn, or None for work that only serves others."""
    found = _job(project, owned)
    return found and replace(found, turn=c.turn(project).name if c.takes_turn(project) else None)


def _job(project, owned):
    method = project['method']
    if method == 'marathon':
        return record.marathon()
    if method in ('explore', 'trainer'):
        return record.explore()
    if method == 'safari_visit':
        return record.safari()
    if method in ('train', 'day_care'):
        parent = project['parent']
        return record.train(c.name(parent), c.dex(parent), project.get('target_level', 100), project.get('trainee_key'))
    if method not in CAUGHT and method != 'evolve':
        return None
    who, species = c.name(project['species']), c.dex(project['species'])
    if method == 'evolve':
        return record.evolve(c.name(project['parent']), who, species, species in owned)
    if project.get('shiny'):
        return record.shiny(who, species)
    if project.get('dv_hunt'):
        return record.better(who, species)
    trade = project.get('partner') or project.get('needed_capture')
    return record.catch(who, species, species in owned, record.TRADE if trade else None)


def now(policy, snapshot):
    """What the bot does now (planning/jobs.py Now)."""
    project = policy.collection.project
    if project and c.visits(project):
        # A short visit is no job of the list. The turn it interrupts goes on after it.
        project = (policy.collection.paused or {}).get('project')
    if policy.requests is not None and policy.requests.active is not None or not project:
        return record.Now()
    if project.get('serves'):
        return record.Now(job(project['serves'], snapshot.owned), record.EARNING)
    if snapshot.map in c.LEAGUE:
        return record.Now()
    return record.Now(job(project, snapshot.owned))


def ranked(policy, snapshot):
    """The jobs of the draw the last pick was made from, best first, or None before the first pick."""
    collection = policy.collection
    if collection.ranking is None:
        return None
    paused = (collection.paused or {}).get('project')
    return record.distinct(job(project, snapshot.owned) for project in ([paused] if paused else []) + collection.ranking
                           if not c.visits(project))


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
