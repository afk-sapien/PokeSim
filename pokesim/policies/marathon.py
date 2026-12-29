"""A bounded sightseeing race, measured from ordinary gameplay observations.

Kanto's course is here and Johto's in pokesim.gen2.marathon.
"""
import logging
from dataclasses import dataclass, replace
from typing import Callable

from ..state.schema import busy
from ..strategy_data import MAPS, WORLD
from .progression import Goal

log = logging.getLogger(__name__)

BUDGET = 180000
INTERVAL = 1296000
# Frames with no step and no checkpoint that end a race.
IDLE_LIMIT = 7200
# The store key, outside the save, with the last race number and the rows written of the newest KEPT_RACES
# races, so a reload to a save taken during a race writes none of its rows again.
MARKS = 'marathon-marks-v1'
KEPT_RACES = 8


@dataclass(frozen=True)
class Course:
    name: str
    points: tuple
    town: Callable[[int], str]
    center: Callable[[int], bool]
    body: str

    @property
    def checkpoints(self):
        return len(self.points) - 1

    @property
    def start(self):
        return self.town(self.points[0][0])


def kanto_town(map_id):
    return WORLD[map_id]['name'].replace('Town', ' Town').replace('City', ' City')


KANTO = Course(
    name='Kanto Marathon',
    points=tuple((MAPS[town], x, y) for town, x, y in (
        ('PALLET_TOWN', 9, 9),
        ('VIRIDIAN_CITY', 20, 18),
        ('PEWTER_CITY', 20, 18),
        ('VERMILION_CITY', 20, 18),
        ('LAVENDER_TOWN', 10, 9),
        ('SAFFRON_CITY', 20, 22),
        ('CELADON_CITY', 41, 10),
        ('SAFFRON_CITY', 20, 22),
        ('VERMILION_CITY', 20, 18),
        ('PEWTER_CITY', 20, 18),
        ('VIRIDIAN_CITY', 20, 18),
        ('PALLET_TOWN', 9, 9),
    )),
    town=kanto_town,
    center=lambda map_id: 'Pokecenter' in WORLD.get(map_id, {}).get('name', ''),
    body='Pallet Town to Celadon and back, with 11 checkpoints. '
         'Wild Pokémon have not agreed to stay off the course.')
COURSE = KANTO.points


def closed(snapshot, nav):
    """Why the Kanto course cannot be run now, or None."""
    if not snapshot.saffron_open:
        return 'The guards of Saffron City let no one through'
    return None if nav.can_cut else 'Needs a Pokémon that knows Cut'


def candidate():
    return {'method': 'marathon', 'checkpoint': 0, 'race_frames': 0,
            'gains': {'steps': 0, 'battles': 0, 'healing_stops': 0, 'checkpoints': 0}}


def duration(frames):
    seconds = frames // 60
    return f'{seconds // 60}:{seconds % 60:02d}'


def details(records, project, course=KANTO):
    current = None
    if project and project.get('method') == 'marathon':
        current = {'started': project['checkpoint'] > 0,
                   'frames': project['race_frames'],
                   'checkpoints': project['gains']['checkpoints']}
    return {**records, 'current': current, 'total_checkpoints': course.checkpoints, 'name': course.name}


def target(project, course=KANTO):
    return course.points[min(project['checkpoint'], course.checkpoints)]


def objective(project, course=KANTO):
    index = min(project['checkpoint'], course.checkpoints)
    if index == 0:
        return f'Head to {course.start}. The clock starts at the starting line'
    return (f'{course.town(course.points[index][0])} · Checkpoint {index} of {course.checkpoints} · '
            f'{duration(project["race_frames"])} · {project["gains"]["steps"]:,} recorded steps')


def goal(project):
    return Goal('collect_marathon', KANTO.name, objective(project), (target(project),))


def observe(project, snapshot, delta, previous, overworld, course=KANTO):
    """Count verified adjacent movement only. Warps and gaps never invent distance."""
    if not snapshot.valid:
        return False, False
    index = project['checkpoint']
    running = index > 0
    gains = project['gains']
    moved = False
    if running:
        project['race_frames'] += delta
        if previous and 0 < snapshot.frame - previous.frame <= 120:
            moved = (overworld and not previous.in_battle and not snapshot.in_battle
                     and previous.map == snapshot.map
                     and abs(previous.x - snapshot.x) + abs(previous.y - snapshot.y) == 1)
            gains['steps'] += int(moved)
            if not previous.in_battle and snapshot.in_battle:
                gains['battles'] += 1
            center = course.center(snapshot.map)
            if not center:
                project.pop('healed_here', None)
            if center and previous.map == snapshot.map and not snapshot.in_battle and not project.get('healed_here'):
                before = [(m.species, m.nick, m.trainer_id, m.dvs) for m in previous.party]
                after = [(m.species, m.nick, m.trainer_id, m.dvs) for m in snapshot.party]
                restored = any(b.hp > a.hp or a.status and not b.status or sum(b.pp) > sum(a.pp)
                               for a, b in zip(previous.party, snapshot.party))
                if before == after and restored:
                    gains['healing_stops'] += 1
                    project['healed_here'] = True
    reached = (overworld and not snapshot.in_battle and not getattr(snapshot, 'textbox', False)
               and not getattr(snapshot, 'start_menu', False)
               and index < len(course.points) and (snapshot.map, snapshot.x, snapshot.y) == course.points[index])
    if reached:
        project['checkpoint'] += 1
        gains['checkpoints'] = max(0, project['checkpoint'] - 1)
    return moved or reached, project['checkpoint'] == len(course.points)


def report(project, finished, course=KANTO):
    gains = project['gains']
    result = 'Finished' if finished else 'Stopped'
    return (f'{result} in {duration(project["race_frames"])} game time. '
            f'{gains["checkpoints"]}/{course.checkpoints} checkpoints, '
            f'{gains["steps"]:,} recorded steps, {gains["battles"]} battles, '
            f'{gains["healing_stops"]} healing stops. '
            + ('The prize is permission to sit down.' if finished else 'The finish line can wait.'))


def place(project, kind):
    """The mark of a ``kind`` row (start, checkpoint or finish): the race's number, None until its first row is
    written, the kind and the checkpoints reached, counting the starting line."""
    return [project.get('race'), kind, project['checkpoint']]


def start_event(course=KANTO, project=None):
    event = {'type': 'marathon', 'title': f'The {course.name} is on!', 'body': course.body,
             'priority': 2, 'tags': 'runner'}
    return {**event, 'race': place(project, 'start')} if project is not None else event


def finished_title(course=KANTO):
    """The journal title of a finished race, which the Stats page counts."""
    return f'{course.name} finished!'


def finish(records, project, finished, course=KANTO):
    """Record a race that ended in ``records`` and return its journal entry."""
    previous_best = records.get('best_frames')
    new_best = finished and (previous_best is None or project['race_frames'] < previous_best)
    records['last'] = {
        'finished': finished, 'frames': project['race_frames'], 'personal_best': new_best, **project['gains']}
    if finished:
        records['completed'] = records.get('completed', 0) + 1
        records['best_frames'] = min(records.get('best_frames', project['race_frames']), project['race_frames'])
    text = report(project, finished, course)
    if new_best:
        text += ' First personal best!' if previous_best is None else (
            f' New personal best, {duration(previous_best - project["race_frames"])} faster!')
    return {'type': 'marathon', 'title': finished_title(course) if finished else f'{course.name} called off',
            'body': text, 'priority': 2, 'tags': 'runner', 'race': place(project, 'finish')}


def written(store, rows, race=None):
    """``rows``, a host's queue of journal entries and progress rows, less the race rows already written.

    A race takes its number from ``store`` at its first row and keeps it in ``race``, so every save taken during
    the race holds it. A row whose mark the store already keeps was written before a reload and is dropped.
    ``on_write`` keeps the mark in the transaction that writes the row, so both land together or not at all.
    A row with no number, when no race runs or the store is busy, is written as it is.
    """
    marks, kept = None, []
    for row in rows:
        mark = row.get('race') if isinstance(row, dict) else getattr(row, 'race', None)
        if mark is None:
            kept.append(row)
            continue
        number, kind, point = mark
        marks = marks or store.get(MARKS) or {'last': 0, 'races': {}}
        if number is None and race is not None:
            number = race.get('race') or _number(store, marks, race)
        if number is None:
            kept.append(_unmarked(row))
        elif [kind, point] not in marks['races'].get(str(number), []):
            kept.append(_unmarked(row, lambda number=number, kind=kind, point=point: _keep(store, number, kind, point)))
    return kept


def _number(store, marks, race):
    """Give ``race`` the next number, or None when the store is busy, so its rows go out unmarked."""
    try:
        store.set(MARKS, {**marks, 'last': marks['last'] + 1})
    except Exception as error:
        if not busy(error):
            raise
        log.warning('Marathon rows written without a race number, the database was busy: %s', error)
        return None
    marks['last'] += 1
    race['race'] = marks['last']
    return race['race']


def _unmarked(row, on_write=None):
    if isinstance(row, dict):
        row = {key: value for key, value in row.items() if key != 'race'}
        return {**row, 'on_write': on_write} if on_write else row
    return replace(row, race=None, on_write=on_write or row.on_write)


def _keep(store, number, kind, point):
    """Runs inside the transaction that wrote the row."""
    marks = store.get(MARKS) or {'last': 0, 'races': {}}
    races = marks['races']
    races.setdefault(str(number), []).append([kind, point])
    store.set(MARKS, {'last': max(marks['last'], number),
                      'races': {key: races[key] for key in sorted(races, key=int)[-KEPT_RACES:]}})
