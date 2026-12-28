"""One answer to "did the run achieve something" for every watch (docs/design/achievement-credit.md).

A reason is a new high the run never reached before. The first reading only sets each best, so a start,
a restart or a reload that replays a best counts nothing. Copies of one Pokémon share a key, which the
correlated wild DVs of Red, Blue and Yellow make common, so each key keeps a best for every copy held.
"""
from __future__ import annotations

from bisect import bisect_left
import logging

from .. import progress_events
from ..state.schema import busy
from .ledger import KEY as LEDGER_KEY, pokemon_key, trim

log = logging.getLogger(__name__)

BEST_KEY = 'supervisor-best-v1'
SCORE = ('badges', 'owned', 'areas', 'experience', 'wins')
# The order of the one 'score' list in an old store.
OLD_SCORE = ('badges', 'flags', 'owned', 'areas', 'experience', 'wins')
# ``trained`` and ``level`` are a Pokémon past its own best, and ``egg`` one cycle nearer hatching.
# ``held`` is more Pokémon held than ever, and ``rise`` more than at the last valid reading.
REASONS = ('badges', 'flags', 'owned', 'areas', 'experience', 'wins', 'trained', 'egg', 'hatch', 'level', 'held',
           'rise')
# Reasons that restart a stall clock but end no quiet stretch, and reasons that leave the reload ladder alone.
ACTIVITY = frozenset({'experience', 'trained', 'egg', 'rise'})
KEEPS_LADDER = frozenset({'held', 'rise'})
# A Gen I party fails validation while a PC transfer writes it. A rise compares two valid readings at most
# this many frames apart.
GAP = 120
# How copies of one Pokémon at one value sort. A boxed copy never changes, so a party copy that reaches it is
# the one that trained. A Day Care copy only walks, so one that reaches a party copy earns nothing.
BOX, PARTY, DAY_CARE = 0, 1, 2


def scored(snapshot):
    """Gen II workers read only valid snapshots of a started game, and theirs carry neither field."""
    return getattr(snapshot, 'valid', True) and getattr(snapshot, 'started', True)


def restarts_ladder(reasons):
    return any(reason not in KEEPS_LADDER for reason in reasons)


def mon_key(mon):
    """A key that a reload or a swap does not change. A level or experience in it would make a copy evolved
    again after a reload look new."""
    dvs = ','.join(str(dv) for dv in (getattr(mon, 'dvs', ()) or ()))
    return f"{getattr(mon, 'trainer_id', None)}/{dvs}/{getattr(mon, 'species', None)}"


def row(key, place):
    """The table row of ``key``'s best at ``place``, 0 the highest."""
    return f'{key}#{place}' if place else key


def refit(bests, values):
    """The bests kept when the number of copies held on a key changes. Each value, highest first, takes the lowest
    best not taken that is at least its value, or starts one at its value. The bests no copy takes go."""
    free, kept = sorted(bests), []
    for value in values:
        place = bisect_left(free, value)
        kept.append(free.pop(place) if place < len(free) else value)
    return sorted(kept, reverse=True)


def durable(reasons):
    return [reason for reason in reasons if reason not in ACTIVITY]


def upgraded(saved, store):
    """An old store's bests in the current shape. It holds one list in OLD_SCORE's order, and the levels and
    the most held under the progress ledger's key."""
    score = saved.get('score') or ()
    bests = {name: int(value) for name, value in zip(OLD_SCORE, score) if name in SCORE}
    ledger = store.get(LEDGER_KEY)
    ledger = ledger if isinstance(ledger, dict) else {}
    return dict(saved, bests=bests if len(score) == len(OLD_SCORE) else None, levels=ledger.get('levels'),
                held=ledger.get('held'))


class Achievements:
    """The bests of one run. Without a ``store`` they live in memory."""

    def __init__(self, store=None):
        self.store = store
        saved = (store.get(BEST_KEY) if store is not None else None) or {}
        old = 'score' in saved and 'bests' not in saved
        if old:
            saved = upgraded(saved, store)
        bests = saved.get('bests')
        self.bests = {str(name): int(value) for name, value in bests.items()} if isinstance(bests, dict) else None
        # Each Pokémon's most experience and best level, and each egg's fewest cycles left, or -1 once it hatched.
        self.trained = {str(key): int(value) for key, value in (saved.get('trained') or {}).items()}
        self.eggs = {str(key): int(value) for key, value in (saved.get('eggs') or {}).items()}
        self.levels = {str(key): int(value) for key, value in (saved.get('levels') or {}).items()}
        self.held = saved.get('held')
        # The Gen II copies ``credit`` counted, oldest first.
        self.copies = dict.fromkeys(str(key) for key in saved.get('copies') or ())
        # The story flags ever set, read from the store at the first reading.
        self.flags, self.last_held, self.last_frame = b'', None, None
        # ``pending``: {(table, key): (new number of copies, frame first read with it)}. ``boxes``: the last boxes
        # read, their copies by key and each boxed Pokémon's keys by id.
        self.pending, self.boxes, self.day_care = {}, (None, {}, {}, {}), (None, None, None)
        # The parts of the last scored reading and the count held after it, while scoring them again can do nothing.
        self.settled = None
        # Whether the tables and flags wait to be kept, and the event rows of new flags that wait with them.
        self.dirty, self.events = old, []
        self.flush()

    def restored(self):
        """After a load or a power cycle, a rise or a change in copies held counts from the next reading."""
        self.last_held = None
        self.pending.clear()

    def credit(self, mons):
        """The Pokémon of ``mons`` never credited before. Emulation is deterministic, so a load from before a
        catch or an evolution can make the very same Pokémon again, and it counts once."""
        mons = list(mons)
        keys = [mon_key(mon) for mon in mons]
        new = [mon for mon, key in zip(mons, keys) if key not in self.copies]
        self.copies.update(dict.fromkeys(keys))
        # Every copy presented goes last, credited or not, so the table forgets the copy seen longest ago.
        trim(self.copies, keys)
        self.dirty |= bool(new)
        self.flush()
        return new

    def observe(self, snapshot, areas, wins, held=None):
        """The REASONS ``snapshot`` earned. ``areas`` and ``wins`` are counts of areas visited and League wins.
        ``held`` is the number of Pokémon held, or None where they do not count."""
        frame = getattr(snapshot, 'frame', None)
        if not scored(snapshot):
            if self.last_frame is None or frame is None or not 0 <= frame - self.last_frame <= GAP:
                self.last_held = None
            self.flush()
            return []
        self.last_frame = frame
        flags = getattr(snapshot, 'event_flags', None)
        parts = (snapshot.party, getattr(snapshot, 'owned', None), getattr(snapshot, 'badges', 0), flags,
                 getattr(snapshot, 'stored_details', None), getattr(snapshot, 'daycare', None), areas, wins, held)
        if self.settled == (parts, self.last_held):
            self.flush()
            return []
        reasons = self._score(snapshot, areas, wins, held)
        # A number of copies that has yet to last, and flags a busy database kept from the reading, wait for the next.
        waits = self.pending or flags and not self.flags
        self.settled = None if waits else (parts, self.last_held)
        return reasons

    def _score(self, snapshot, areas, wins, held):
        frame, party = getattr(snapshot, 'frame', None), snapshot.party
        score = {'badges': (getattr(snapshot, 'badges', 0) or 0).bit_count(),
                 'owned': len(getattr(snapshot, 'owned', None) or ()), 'areas': areas,
                 'experience': sum(getattr(mon, 'experience', 0) or 0 for mon in party), 'wins': wins}
        first, bests = self.bests is None, self.bests or {}
        changed = first
        found = {name for name in SCORE if score[name] > bests.get(name, score[name])}
        if found or first:
            bests = {name: max(score[name], bests.get(name, score[name])) for name in SCORE}
            changed = True
        trained, eggs, levels, most_held = dict(self.trained), dict(self.eggs), dict(self.levels), self.held
        # {key of a party copy: [(value, BOX, PARTY or DAY_CARE)]}.
        experience, level = {}, {}
        for mon in party:
            key = mon_key(mon)
            experience.setdefault(key, []).append((getattr(mon, 'experience', 0) or 0, PARTY))
            egg = getattr(mon, 'egg', False)
            # A hatched egg stays on record below any cycle count, so its hatching counts only once.
            cycles = (getattr(mon, 'friendship', 0) or 0) if egg else -1
            fewest = eggs.get(key)
            if fewest is None and cycles >= 0 or fewest is not None and cycles < fewest:
                if fewest is not None:
                    found.add('egg' if cycles >= 0 else 'hatch')
                eggs[key], changed = cycles, True
            if egg:
                continue
            level.setdefault(pokemon_key(mon), []).append((getattr(mon, 'level', 0) or 0, PARTY))
        self.held_copies(snapshot, experience, level)
        keys, kept = [], []
        for table, reason, groups, rows in ((trained, 'trained', experience, keys), (levels, 'level', level, kept)):
            for key, copies in groups.items():
                if len(copies) > 1 or f'{key}#1' in table:
                    credit, moved, places = self.ranked(table, reason, key, copies, frame)
                    if credit:
                        found.add(reason)
                    changed |= moved
                    rows.extend(places)
                    continue
                # The nearly universal case, kept to one compare.
                (value, _), best = copies[0], table.get(key)
                if best is not None and self.pending:
                    self.pending.pop((reason, key), None)
                if best is None or value > best:
                    if best is not None:
                        found.add(reason)
                    table[key], changed = value, True
                rows.append(key)
        if held is not None:
            if most_held is not None and held > most_held:
                found.add('held')
            if self.last_held is not None and held > self.last_held:
                found.add('rise')
            if most_held is None or held > most_held:
                most_held, changed = held, True
        # Every reading puts its party last, changed or not, so each table forgets the Pokémon seen longest ago.
        trim(trained, keys)
        trim(eggs, keys)
        trim(levels, kept)
        self.bests, self.trained, self.eggs, self.levels, self.held = bests, trained, eggs, levels, most_held
        self.dirty |= changed
        if held is not None:
            self.last_held = held
        if self.flagged(getattr(snapshot, 'event_flags', None)):
            found.add('flags')
        return [] if first else [reason for reason in REASONS if reason in found]

    def held_copies(self, snapshot, experience, level):
        """Add to ``experience`` and ``level`` each boxed and Day Care copy on a key a party copy carries. Only
        Gen I readings carry boxes, the same objects until one changes (ram._read_storage)."""
        if (stored := getattr(snapshot, 'stored_details', None)) is None:
            return
        if stored != self.boxes[0]:
            keys = {id(mon): self.boxes[3].get(id(mon)) or (mon, mon_key(mon), pokemon_key(mon)) for mon in stored}
            self.boxes = (stored, {}, {}, keys)
            for mon, by_mon, by_pokemon in keys.values():
                self.boxes[1].setdefault(by_mon, []).append((mon.experience or 0, BOX))
                self.boxes[2].setdefault(by_pokemon, []).append((mon.level or 0, BOX))
        for held, boxed in zip((experience, level), self.boxes[1:3]):
            for key in held.keys() & boxed.keys():
                held[key].extend(boxed[key])
        if (day_care := getattr(snapshot, 'daycare', None)) is not None:
            if day_care is not self.day_care[0]:
                self.day_care = (day_care, mon_key(day_care), pokemon_key(day_care))
            for held, key, value in zip((experience, level), self.day_care[1:], (day_care.experience or 0, day_care.level or 0)):
                if key in held:
                    held[key].append((value, DAY_CARE))

    def ranked(self, table, reason, key, copies, frame):
        """Score the ``copies`` held on ``key`` against its bests, kept highest first as ``key``, ``key#1`` and so on.
        Returns (whether a party copy passed the best at its place, whether the bests changed, their rows).

        A change in the number held takes effect only once it has lasted ``GAP`` frames, as a Gen I PC move can
        show a copy twice or not at all for a moment. It earns nothing."""
        bests, credit = [], False
        while (name := row(key, len(bests))) in table:
            bests.append(table[name])
        copies.sort(key=lambda copy: (-copy[0], copy[1]))
        values = [value for value, _ in copies]
        if len(values) == len(bests):
            self.pending.pop((reason, key), None)
            credit = any(value > best and place == PARTY for (value, place), best in zip(copies, bests))
            new = [max(value, best) for value, best in zip(values, bests)]
        elif not bests:
            new = values
        else:
            size, since = self.pending.get((reason, key), (None, None))
            new = bests
            if size != len(values) or since is not None and (frame is None or frame < since):
                self.pending[(reason, key)] = (len(values), frame)
            elif since is None or frame - since >= GAP:
                del self.pending[(reason, key)]
                new = refit(bests, values)
        if new != bests:
            table.update({row(key, place): value for place, value in enumerate(new)})
            place = len(new)
            while table.pop(row(key, place), None) is not None:
                place += 1
        return credit, new != bests, [row(key, place) for place in range(len(new))]

    def flagged(self, flags):
        """Whether ``flags`` sets a story flag the run never saw set. The first reading only takes the flags
        already set, with those the store kept, so a start or a worker restart counts none of them."""
        flags, new = bytes(flags or b''), False
        if flags and not self.flags:
            try:
                kept = progress_events.stored_flags(self.store) if self.store is not None else b''
            except Exception as error:
                if not busy(error):
                    raise
                log.warning('The story flags wait for the next reading, the database was busy: %s', error)
                return False
            self.flags = progress_events.union(kept, flags) if kept else flags
            self.dirty |= self.flags != kept
        elif flags:
            seen = self.flags.ljust(len(flags), b'\0')
            new = any(now & ~old for old, now in zip(seen, flags))
            if new:
                self.flags, self.dirty = progress_events.union(seen, flags), True
                if self.store is not None:
                    watch = getattr(self.store, 'goal_watch', None)
                    self.events.append({'frame': progress_events.frame(self.store), 'goal': getattr(watch, 'key', None),
                                        'tier': getattr(watch, 'tier', ''),
                                        'score': sum(byte.bit_count() for byte in self.flags)})
        self.flush()
        return new

    def flush(self):
        """Keep the tables, the story flags and the event rows of new flags in one transaction. A busy database
        leaves them all for the next reading, which tries again."""
        if not self.dirty:
            return
        if self.store is not None:
            try:
                with self.store.transaction() as db:
                    self.store.set(BEST_KEY, {'bests': self.bests, 'trained': self.trained, 'eggs': self.eggs,
                                              'levels': self.levels, 'held': self.held, 'copies': list(self.copies)})
                    if self.flags:
                        progress_events.save_flags(self.store, self.flags)
                    for row in self.events:
                        progress_events.record(db, 'event', **row)
            except Exception as error:
                if not busy(error):
                    raise
                log.warning('The bests and story flags wait for the next reading, the database was busy: %s', error)
                return
        self.dirty, self.events = False, []
