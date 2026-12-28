"""Where a species lives in the wild, and what a hunt for it there is expected to cost.

Swarms, the Bug-Catching Contest and the roaming beasts are no places, since the encounter table leaves them out.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from pokecore.dvs import dv_probabilities

from ..planning.cost import FRAMES_PER_BATTLE, FRAMES_PER_CATCH, FRAMES_PER_TILE, GEN2_PACE
from .navigation import can_cut, can_surf

TIMES = {'morning': 'in the morning', 'day': 'by day', 'night': 'at night'}
RARE = 'rare trees'
WORDS = {'grass': 'grass', 'surf': 'surfing', 'old rod': 'Old Rod', 'good rod': 'Good Rod', 'super rod': 'Super Rod',
         'headbutt': 'Headbutt', 'rock smash': 'Rock Smash'}
NEEDS = {'old rod': 'Needs an Old Rod', 'good rod': 'Needs a Good Rod', 'super rod': 'Needs a Super Rod',
         'headbutt': 'Needs Headbutt', 'rock smash': 'Needs Rock Smash'}
NO_PUZZLE = 'Needs a solved Ruins of Alph puzzle'
NO_PLACE = 'It does not live at that place'
NOT_WILD = 'It has no place in the wild in this game'
STUCK = 'It got stuck and is tried again later'
# The lowest DV total of each star count (pokecore dv_rating), as DVs that add up to it.
STARS = {2: (0, 12, 12, 14, 0), 3: (10, 15, 10, 15, 10), 4: (15, 15, 15, 15, 15)}
# The share of wild copies each success takes.
ODDS = {'any': 1.0, 'shiny': 1 / 8192,
        **{f'dvs{stars}': dv_probabilities(dvs)['at_least_probability'] for stars, dvs in STARS.items()}}
UNOWN, LETTER_I, LETTER_V, LETTER_Z = 201, 9, 22, 26


@dataclass(frozen=True)
class Place:
    map: int
    method: str
    rare: bool
    level: int
    # The percent of encounters that meet the species, by time of day.
    chances: dict

    @property
    def key(self):
        return f'{self.method.replace(" ", "_")}{"_rare" if self.rare else ""}:{self.map}'

    @property
    def when(self):
        """The times of day it appears at, or None for all of them."""
        open_at = [words for time, words in TIMES.items() if self.chances.get(time)]
        return None if len(open_at) == len(TIMES) else ' and '.join(open_at)

    def chance(self, time=None):
        """The percent at ``time``, or else the mean over the times it appears at, since a wait costs no time."""
        if self.chances.get(time):
            return self.chances[time]
        found = [chance for chance in self.chances.values() if chance]
        return sum(found) / len(found)

    def row(self, species, time):
        return {'map': self.map, 'species': species, 'level': self.level, 'method': self.method,
                'time': RARE if self.rare else 'any', 'chance': self.chance(time)}


def success_key(target):
    return f'dvs{target["rating"]}' if target['success'] == 'dvs' else target['success']


def places(policy, species):
    """Every place ``species`` lives at, with its chances summed over the rows of each time of day."""
    from .collection import matching_time
    found, levels = defaultdict(lambda: dict.fromkeys(TIMES, 0)), {}
    for row in policy.data.encounters:
        if row['species'] == species and row['method'] in WORDS:
            spot = row['map'], row['method'], row['time'] == RARE
            levels.setdefault(spot, row['level'])
            for time in TIMES:
                if matching_time(row['time'], time):
                    found[spot][time] += row['chance']
    return [Place(*spot, levels[spot], chances) for spot, chances in found.items()]


def label(data, place):
    entry = data.maps[place.map]
    words = 'cave' if place.method == 'grass' and entry['environment'] in {'CAVE', 'DUNGEON'} else WORDS[place.method]
    return ', '.join(filter(None, (entry['name'], words, 'rare trees' if place.rare else None, place.when)))


def travel(policy, snapshot, place):
    """Frames of the walk to the place, or None when no walk leads there."""
    walk = policy.nav.walk(snapshot, place.map)
    # One map crossed is about thirty steps.
    return None if walk is None else len(walk) * 30 * FRAMES_PER_TILE


def frames(policy, snapshot, place, success='any', time=None):
    """The mean frames until the first wild copy that counts as ``success``."""
    battles = 100 / place.chance(time) / ODDS[success]
    search = battles * GEN2_PACE.get(place.method, FRAMES_PER_BATTLE)
    return (travel(policy, snapshot, place) or 0) + search + FRAMES_PER_CATCH


def closed(policy, snapshot, place):
    """Why the place cannot be searched whatever the time, in plain words, or None."""
    from .collection import encounter_points, usable
    if place.method == 'surf' and not can_surf(snapshot):
        return 'Needs Surf'
    if not usable(policy, snapshot, {'method': place.method}, dict(snapshot.items)):
        return NEEDS[place.method]
    if place.map == snapshot.map:
        # A map still loading shows nothing to search. collection.hunt waits for it, and ends one that stays empty.
        return None
    points = encounter_points(policy, snapshot, place.map, place.method, rare=place.rare)
    if not points:
        return 'Nothing to search there now'
    if travel(policy, snapshot, place) is None or policy.nav.regions.route(
            snapshot, place.map, [point[:2] for point in points], cut=can_cut(snapshot), surf=can_surf(snapshot)) is None:
        return 'It cannot be reached yet'
    return None


def blocked(policy, species):
    """{success key: why no wild copy can be one}. The letter of an Unown follows from its DVs."""
    if species != UNOWN:
        return {}
    from .collection import unown_letters
    letters = unown_letters(policy)
    if not letters:
        return dict.fromkeys(ODDS, NO_PUZZLE)
    why = {}
    if not letters & {LETTER_I, LETTER_V}:
        why['shiny'] = 'Only the letters I and V can be shiny, and their puzzles are not solved yet'
    if LETTER_Z not in letters:
        why['dvs4'] = 'Only the letter Z can have four stars, and its puzzle is not solved yet'
    return why


def best(policy, snapshot, target, time, chosen, stuck):
    """(the place to hunt at now, None), or (None, why it waits). ``target`` is the request's, ``chosen`` a place
    key or None for any place, and ``stuck`` says whether a place stood down."""
    found = [place for place in places(policy, target['species']) if chosen in (None, place.key)]
    found.sort(key=lambda place: (not place.chances[time],
                                  frames(policy, snapshot, place, success_key(target), time), place.key))
    waits = []
    for place in found:
        why = closed(policy, snapshot, place)
        if why:
            waits.append((2, why))
        elif not place.chances[time]:
            waits.append((1, f'It appears only {place.when}'))
        elif stuck(place):
            waits.append((0, STUCK))
        else:
            return place, None
    return None, min(waits, key=lambda row: row[0])[1] if waits else NO_PLACE if chosen else NOT_WILD
