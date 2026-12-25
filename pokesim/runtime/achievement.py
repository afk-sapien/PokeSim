"""One answer to "did the run achieve something" for every watch (docs/design/achievement-credit.md).

Live supervision, the scenario and gate watches, quiet_unclimbed and the progress ledger each kept a
copy of this rule, and the copies disagreed. Each now asks ``Achievements.observe``, which names what
a reading achieved, in this order:

- ``badges``, ``owned``, ``areas`` and ``wins``: a new high in badges, Pokédex entries owned, areas
  visited or League wins.
- ``flags``: a story flag set that the run never saw set before, so one flag set as another clears
  counts. The count of flags set does not.
- ``experience``: a new high in the party's total experience.
- ``trained``: a Pokémon past its own most experience, as when a trainee replaced a trained one.
- ``egg``: an egg one cycle nearer hatching than its fewest seen, and ``hatch``: an egg hatched.
- ``level``: a Pokémon past its own best level.
- ``held``: more Pokémon held than ever, and ``rise``: more than at the last valid reading, at most
  ``GAP`` frames back across invalid ones. Only Red, Blue and Yellow pass the count, while
  stalls.GEN1_HELD_RISE lives.

Copies of one Pokémon share a key, and Red, Blue and Yellow's correlated wild DVs make them common. Each key
keeps a best for every copy held, so each copy past its own place counts (``Achievements.ranked``).

An invalid reading, or one from before the game starts, achieves nothing (``scored``), so every caller
passes each reading.

``ACTIVITY`` restarts a stall clock but is no durable progress, so it ends no quiet stretch. A held
count leaves the reload ladder alone (``KEEPS_LADDER``). ``credit`` keeps the Gold, Silver and Crystal
copies stalls.collected credited, so a load that makes one again counts nothing.

The first reading only sets each best, so a start or a restart counts nothing. A reload that replays a
best counts nothing either. With a store, the bests are kept under ``BEST_KEY`` and the flags under
progress_events.FLAGS_KEY, so a worker restart keeps them, and each new flag writes its ``event`` net
row under the running goal in the same transaction.

Every reason comes from memory, on the reading that earned it. A busy database leaves the writes for the
next reading (``flush``), so no reason waits on a write (docs/design/achievement-credit.md section 10).
"""
from __future__ import annotations

from bisect import bisect_left
import logging

from .. import progress_events
from ..state.schema import busy
from .ledger import KEY as LEDGER_KEY, pokemon_key, trim

log = logging.getLogger(__name__)

BEST_KEY = 'supervisor-best-v1'
# The new highs a reading is scored on, and every reason, in the order observe names them.
SCORE = ('badges', 'owned', 'areas', 'experience', 'wins')
# The order the Supervisor kept its bests in before this function, one list under 'score'.
OLD_SCORE = ('badges', 'flags', 'owned', 'areas', 'experience', 'wins')
REASONS = ('badges', 'flags', 'owned', 'areas', 'experience', 'wins', 'trained', 'egg', 'hatch', 'level', 'held',
           'rise')
# Reasons that restart a stall clock but end no quiet stretch, and reasons that leave the reload ladder alone.
ACTIVITY = frozenset({'experience', 'trained', 'egg', 'rise'})
KEEPS_LADDER = frozenset({'held', 'rise'})
# A Gen I party fails validation while a PC transfer writes it. A rise compares two valid readings at most
# this many frames apart, so a longer invalid stretch starts the count again, as the worker's previous snapshot.
GAP = 120
# Where a held copy sorts among copies of one Pokémon at one value: a boxed copy, then a party copy, then the Day
# Care's. A boxed copy never changes, so a party copy that reaches it is the one that trained, and only a party copy
# earns credit. A Day Care copy only walks, so one that reaches a party copy earns nothing.
BOX, PARTY, DAY_CARE = 0, 1, 2


def scored(snapshot):
    """Whether ``snapshot`` is a valid reading of a started game, the only kind ``observe`` scores. Gen II
    workers read nothing else, and their readings carry neither field."""
    return getattr(snapshot, 'valid', True) and getattr(snapshot, 'started', True)


def restarts_ladder(reasons):
    """Whether ``reasons`` start the reload ladder again: any but more Pokémon held (``KEEPS_LADDER``). Live's
    ladder and the stage ladder's count of battle reloads both ask this."""
    return any(reason not in KEEPS_LADDER for reason in reasons)


def mon_key(mon):
    """One key per Pokémon that a reload or a swap does not change: its trainer, DVs and species. A level or
    experience would tell apart two catches of one species whose four DVs match, but not a copy evolved again after
    a reload to before its last level. Red, Blue and Yellow make such catches often, and the tables keep a best for
    each copy held (``Achievements.ranked``). A second catch still counts nothing as a copy (``credit``,
    docs/design/achievement-credit.md section 9)."""
    dvs = ','.join(str(dv) for dv in (getattr(mon, 'dvs', ()) or ()))
    return f"{getattr(mon, 'trainer_id', None)}/{dvs}/{getattr(mon, 'species', None)}"


def row(key, place):
    """The table row of ``key``'s best at ``place``, 0 the highest. The highest keeps the key alone."""
    return f'{key}#{place}' if place else key


def refit(bests, values):
    """The bests kept when the number of copies held on a key changes. Each value, highest first, takes the lowest
    best not taken that is at least its value, or starts one at its value. The bests no copy takes go, so the copy
    that stays keeps its own best and a departed copy's best frees its place."""
    free, kept = sorted(bests), []
    for value in values:
        place = bisect_left(free, value)
        kept.append(free.pop(place) if place < len(free) else value)
    return sorted(kept, reverse=True)


def durable(reasons):
    """The reasons that are durable progress."""
    return [reason for reason in reasons if reason not in ACTIVITY]


def upgraded(saved, store):
    """``saved`` as kept before this function, in its shape. The Supervisor kept the bests as one list in
    OLD_SCORE's order, with the count of flags set, and the progress ledger kept the levels and the most held
    under its own key. A list of another length is no bests, so the first reading only sets them."""
    score = saved.get('score') or ()
    bests = {name: int(value) for name, value in zip(OLD_SCORE, score) if name in SCORE}
    ledger = store.get(LEDGER_KEY)
    ledger = ledger if isinstance(ledger, dict) else {}
    return dict(saved, bests=bests if len(score) == len(OLD_SCORE) else None, levels=ledger.get('levels'),
                held=ledger.get('held'))


class Achievements:
    """The bests of one run. ``store`` is the adventure store. Without one, as in a scenario, a gate or a
    unit test, the bests live in memory."""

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
        # The Gold, Silver and Crystal copies stalls.collected credited (``credit``), oldest first.
        self.copies = dict.fromkeys(str(key) for key in saved.get('copies') or ())
        # The story flags ever set, read from the store at the first reading, and the last scored reading's count
        # held and frame.
        self.flags, self.last_held, self.last_frame = b'', None, None
        # Each key whose number of copies held changed, by table, with that number and the frame first read with it
        # (``ranked``), the last boxes read with their copies by key and each boxed Pokémon's keys by id, and the last
        # Day Care copy with its keys (``held_copies``).
        self.pending, self.boxes, self.day_care = {}, (None, {}, {}, {}), (None, None, None)
        # The parts of the last scored reading and the count held after it, while scoring them again can do nothing.
        self.settled = None
        # Whether the tables and flags wait to be kept, and the event rows of new flags that wait with them. The
        # tables of an old shape are kept at once, and the progress ledger keeps the levels and the most held under
        # its own key until they are (ledger.ProgressLedger._save).
        self.dirty, self.events = old, []
        self.flush()

    def restored(self):
        """A load or a power cycle brought back the party and boxes of an older game, so the rise in Pokémon
        held counts from the next reading, as main's previous snapshot did, and so does a change in copies held."""
        self.last_held = None
        self.pending.clear()

    def credit(self, mons):
        """The Pokémon of ``mons`` never credited before, as stalls.collected names them, which it keeps.
        Emulation is deterministic, so a load from before a catch or an evolution can make the very same
        Pokémon again, with its trainer, DVs and species, and it counts once."""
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
        """What ``snapshot`` achieved, as a list of reasons. ``areas`` and ``wins`` are the run's areas
        visited and League wins, and ``held`` the Pokémon held, or None where they do not count. A reading that
        is not ``scored`` achieves nothing, and one more than ``GAP`` frames after the last scored reading starts
        the rise in Pokémon held again."""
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
        """Score a reading against the bests and move them on. The same reading scored again achieves nothing and
        moves nothing."""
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
        # The copies held on each key a party copy carries, as (value, place in a tie).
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
                # One copy held, a party copy, and one best at most, as nearly always: one compare.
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
        """Add to ``experience`` and ``level`` each boxed and Day Care copy on a key a party copy carries. Only Red,
        Blue and Yellow readings carry boxes, read back as the same Pokémon until one changes (ram._read_storage)."""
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
        """Score the ``copies`` held on ``key`` against its bests in ``table``, kept highest first as ``key``,
        ``key#1`` and so on. Returns whether a party copy passed the best at its place, whether the bests changed,
        and their rows. Each copy's value is compared with the best at its place, so a copy below its twin counts
        its own levels, and a boxed or Day Care copy holds its place but earns nothing.

        A change in the number held takes effect only once it has lasted ``GAP`` frames of scored readings, or a
        second reading without frames, as a Gen I PC move can show a copy twice or not at all for a moment. It earns
        nothing (``refit``): a departure frees its place and a copy that comes back starts at its value."""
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
        """Whether ``flags`` sets a story flag the run never saw set. The first reading only takes the
        flags already set, with those the store kept, so a start or a worker restart counts none of them.
        A Gold League run restarted from its entry save beat Will, Koga and Bruno again after each worker
        start, and each win was counted though the reload had taken it back. A new flag counts on its reading,
        and its ``event`` net row keeps that reading's frame until the store keeps it (``flush``)."""
        flags, new = bytes(flags or b''), False
        if flags and not self.flags:
            try:
                kept = progress_events.stored_flags(self.store) if self.store is not None else b''
            except Exception as error:
                # A read waits only for another connection's commit. The next reading reads again.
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
