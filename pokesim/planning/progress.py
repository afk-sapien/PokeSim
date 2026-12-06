"""Progress events read from two snapshots in a row, for both generations.

Gen I and Gen II snapshots share the fields read here: the Pokédex, the bag, the party, the box counts,
the badges, the League count and the event flags. A goal-specific event, such as reaching a target map
or meeting a target species, is added by the goal that knows its target.
"""
from __future__ import annotations

from collections import Counter

from .monitor import ProgressEvent


def _held(snapshot):
    boxes = getattr(snapshot, 'box_counts', ()) or ()
    if boxes:
        return len(snapshot.party) + sum(boxes)
    stored = getattr(snapshot, 'stored', None)
    if stored is None:
        stored = getattr(snapshot, 'stored_pokemon', ()) or getattr(snapshot, 'boxed_pokemon', ())
    return len(snapshot.party) + len(stored)


def _flags_set(before, after):
    return sum(bin(~a & b & 255).count('1') for a, b in zip(before, after))


def _individual(mon):
    return getattr(mon, 'trainer_id', None), tuple(getattr(mon, 'dvs', ()) or ()), mon.species


def _kept(previous, snapshot):
    """The party Pokémon in both snapshots, as (before, after) pairs of row lists, each Pokémon by trainer, DVs
    and species. A deposit that closes the party's gap or a lead swap moves a Pokémon to another slot, and it is
    still compared with itself. Copies alike in all three are one group, kept while the party holds as many."""
    before, after = {}, {}
    for rows, party in ((before, previous.party), (after, snapshot.party)):
        for mon in party:
            rows.setdefault(_individual(mon), []).append(mon)
    return [(rows, after[key]) for key, rows in before.items() if len(after.get(key, ())) == len(rows)]


def encounters(counted, met):
    """The target event of a search for any wild Pokémon, such as a shiny search: the battles met
    since ``counted``. Meeting one is the search's progress, whatever it turns out to be."""
    return [ProgressEvent('encounter', met - counted)] if met > counted else []


def events(previous, snapshot):
    """What ``snapshot`` gained over ``previous``. A missing or unreadable snapshot gains nothing."""
    if previous is None or snapshot is None or not getattr(snapshot, 'valid', True) \
            or not getattr(previous, 'valid', True):
        return []
    found = []
    new = snapshot.owned - previous.owned
    if new:
        found.append(ProgressEvent('dex', len(new)))
    held, before = _held(snapshot), _held(previous)
    if held > before:
        found.append(ProgressEvent('catch'))
    elif held < before:
        # A Pokémon let go frees a slot the next catch needs, which a visit to the PC is for.
        found.append(ProgressEvent('room', before - held))
    bag = dict(previous.items)
    gained = [item for item, count in snapshot.items if count > bag.get(item, 0)]
    # A give leaves the bag no richer, yet the held item is the whole of its goal. Only a Pokémon in both
    # snapshots that holds an item it did not hold before gained one. Red, Blue and Yellow hold nothing.
    kept = _kept(previous, snapshot)
    for rows, now in kept:
        held = Counter(getattr(mon, 'held_item', None) for mon in now)
        held.subtract(getattr(mon, 'held_item', None) for mon in rows)
        gained.extend(item for item, count in held.items() if item and count > 0 and item not in gained)
    if gained:
        found.append(ProgressEvent('item', tuple(gained)))
    levels = sum(max(0, sum(mon.level for mon in now) - sum(mon.level for mon in rows)) for rows, now in kept)
    if levels:
        found.append(ProgressEvent('level', levels))
    if snapshot.badges & ~previous.badges:
        found.append(ProgressEvent('badge'))
    if getattr(snapshot, 'hall_of_fame_count', 0) > getattr(previous, 'hall_of_fame_count', 0):
        found.append(ProgressEvent('league'))
    flags = _flags_set(getattr(previous, 'event_flags', b''), getattr(snapshot, 'event_flags', b''))
    if flags:
        found.append(ProgressEvent('event', flags))
    return found
