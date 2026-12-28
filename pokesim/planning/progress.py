"""Progress events read from two snapshots in a row."""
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
    """The party Pokémon in both snapshots, as (before, after) pairs of row lists. They match by trainer, DVs
    and species, since a deposit or a lead swap changes slots. Copies alike in all three are one group."""
    before, after = {}, {}
    for rows, party in ((before, previous.party), (after, snapshot.party)):
        for mon in party:
            rows.setdefault(_individual(mon), []).append(mon)
    return [(rows, after[key]) for key, rows in before.items() if len(after.get(key, ())) == len(rows)]


def encounters(counted, met):
    """The progress of a search for any wild Pokémon, such as a shiny search: each battle met counts."""
    return [ProgressEvent('encounter', met - counted)] if met > counted else []


def events(previous, snapshot):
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
        # A Pokémon let go frees a slot the next catch needs.
        found.append(ProgressEvent('room', before - held))
    bag = dict(previous.items)
    gained = [item for item, count in snapshot.items if count > bag.get(item, 0)]
    # Giving an item to hold leaves the bag no richer, yet it is the whole of its goal. Gen I holds nothing.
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
