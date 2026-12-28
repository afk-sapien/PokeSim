"""Typed progress events and encounter counters, for both generations (docs/design/goal-system.md, section 4).

``net`` says whether a ``progress_events`` row counts as progress. ``encounter_counts`` keeps one row per
goal per game hour.

Another connection can hold the database past the busy timeout. The writers a play pass calls (drain,
GoalWatch and the story flags) must then log one warning instead of failing the pass (busy).
"""
import logging
import time
from contextlib import nullcontext
from dataclasses import dataclass

from .state.journal import add_encounters, add_progress, best_level, goal_encounters
from .state.schema import busy

log = logging.getLogger(__name__)

# An item is net only when it was needed, so its writer says which.
NET = {'dex': 1, 'improve': 1, 'badge': 1, 'league': 1, 'event': 1, 'area': 1, 'checkpoint': 1,
       'catch': 0, 'receive': 0, 'release': 0, 'room': 0, 'level': 0, 'goal': 0, 'plan': 0, 'loss': 0}
KINDS = frozenset(NET) | {'item'}
# Custom gifts skip add_event, so their receipts write the row instead.
JOURNAL = {'obtain': 'receive', 'trade': 'receive', 'hatch': 'receive', 'release': 'release'}
# PlayClock frames in one game hour.
HOUR = 216000
# The story flags this run has seen set, as hex. A reload and a worker restart keep it, and a new game
# empties it (state/domains.py).
FLAGS_KEY = 'goal-watch-flags-v1'
# GoalWatch.state_dict. A new game empties it.
WATCH_KEY = 'goal-watch-rate-v1'
# planning.cost.GEN2_PACE is worked out from these log lines.
END_LINE = ('A hunt ended: {kind}, {species}, {method}, {frames} frames, {battles} wild battles, '
            '{spread} frames from the first to the last, {aim}')


@dataclass(frozen=True)
class Choice:
    """The Pokémon a training walk raises, for the Stats page. ``level`` is None when no level ends the walk,
    as for an evolution by friendship."""
    mon: object
    slot: int
    level: int | None = None


def paged(emu, store):
    """The goal watch as the pages read it, or None while a trade has the game, since the watch then still holds
    what the trade interrupted. Read ``preparation`` first: it sets the hold before it ends."""
    trading = getattr(emu, 'preparation', None) or store.get('trade_hold')
    return None if trading else getattr(store, 'goal_watch', None)


def trained(watch, party):
    """(party slot, level goal) of the Pokémon the last decision trains, or (None, None), also when it moved
    and two copies match it. ``watch`` must come from ``paged``."""
    choice = getattr(watch, 'choice', None)
    if choice is None:
        return None, None
    wanted = _named(choice.mon)
    matches = [slot for slot, mon in enumerate(party) if wanted and _named(mon) == wanted]
    matches = [slot for slot in matches if party[slot].species == choice.mon.species] or matches
    if choice.slot in matches:
        return choice.slot, choice.level
    return (matches[0], choice.level) if len(matches) == 1 else (None, None)


def _named(mon):
    """What stays the same as a party Pokémon levels and evolves, or None when it cannot be read."""
    from .trade.preferences import identity, tag
    fields = {name: getattr(mon, name, None) for name in ('trainer_id', 'dex', 'name', 'nick', 'egg')}
    key = identity({**fields, 'dvs': getattr(mon, 'dvs', None) or ()})
    return key and (key, tag(fields))


def same_hunt(saved, hunt):
    """Whether ``hunt`` is the one a worker restart saved. An old save has only its first three elements."""
    saved = tuple(saved or ())
    return saved == tuple(hunt)[:3 if len(saved) == 3 else None]


def frame(store):
    """The PlayClock frame, or None where no emulator runs."""
    clock = getattr(store, 'clock', None)
    return clock() if clock else None


def exempt(store):
    """The PlayClock frames a healthy hunt spent from its budget, which count as no quiet, or 0."""
    spent = getattr(store, 'exempt', None)
    return spent() if spent else 0


# The most frames one read charges a hunt's budget (Collection.observe), so the most one decision spares.
READ_FRAMES = 120


def settled(store, frame):
    """The PlayClock frame every quiet threshold must read at ``frame``.

    The guards run between decisions, on frames the next decision can still spare (invariants.spare), and a
    capture, reload or rung cannot be undone. So a threshold reads the last decision that ran spare
    (PlayClock.settled), or READ_FRAMES back where that is later, since a trade preparation runs no spare."""
    hook = getattr(store, 'settled', None)
    at = hook() if hook else None
    return frame if at is None else min(frame, max(at, frame - READ_FRAMES))


def identity(trainer_id, dvs, species):
    """The key that tells two copies of a species apart."""
    return f'{"" if trainer_id is None else trainer_id}:{bytes(dvs).hex()}:{species}'


def record(db, kind, *, frame=None, goal='', tier='', species=None, identity=None, score=None, net=None):
    """Must run in the caller's transaction."""
    if kind not in KINDS:
        raise ValueError(f'Unknown progress event kind {kind!r}')
    if net is None:
        if kind not in NET:
            raise ValueError('An item row says whether the item was needed')
        net = NET[kind]
    add_progress(db, frame, time.time(), kind, goal or '', tier or '', species, identity, score, int(bool(net)))


def write(store, kind, **fields):
    with store.transaction() as db:
        record(db, kind, frame=frame(store), **fields)


def journal(db, event_type, *, frame=None, species=None):
    """Must run in the journal entry's own transaction."""
    kind = JOURNAL.get(event_type)
    if kind:
        record(db, kind, frame=frame, species=species)


def entry(store, db, ev, snapshot=None):
    """Every row for a journal entry. Must run in the entry's own transaction."""
    at, species = frame(store), getattr(ev, 'species', None)
    journal(db, ev.type, frame=at, species=species)
    watch = getattr(store, 'goal_watch', None)
    if ev.type == 'level' and species is not None and getattr(ev, 'identity', None):
        gained(db, watch, ev, at, snapshot)
    if kind := getattr(ev, 'progress', ''):
        record(db, kind, frame=at, goal=watch.key if watch else '', tier=watch.tier if watch else '',
               species=species, net=getattr(ev, 'needed', None))


def mon_identity(trainer_id, dvs, dex):
    """``dvs`` as read or as the two bytes the cartridge holds."""
    return identity(trainer_id, packed(dvs), dex) if dvs else None


def readiness(watch, snapshot, species=None):
    """(lowest, highest) level at which a gain by ``species`` is progress under the running goal, or None."""
    hook = getattr(watch, 'readiness', None)
    if hook is None or snapshot is None:
        return None
    try:
        return hook(snapshot, watch.key, species)
    except Exception:
        # This must never cost the run its journal entry.
        log.exception('Cannot read the readiness target')
        return None


def gained(db, watch, ev, at, snapshot):
    """A level gain is ``improve`` the first time the Pokémon reaches the level inside the ``readiness`` band,
    else ``level``. The rows keep each Pokémon's highest level, so a reload, a trade back or a loop of losses
    cannot count a level twice."""
    best = best_level(db, ev.species, ev.identity)
    kind = 'level'
    if best is None or ev.score > best:
        levels = readiness(watch, snapshot, ev.species)
        if levels is not None and levels[0] <= ev.score <= levels[1]:
            kind = 'improve'
    record(db, kind, frame=at, goal=watch.key if watch else '', tier=watch.tier if watch else '',
           species=ev.species, identity=ev.identity, score=ev.score)


def reload(store, why):
    """A ``plan`` row whose identity names the reason, such as ``reload:battle cannot end``."""
    watch = getattr(store, 'goal_watch', None)
    try:
        write(store, 'plan', goal=watch.key if watch else '', tier=watch.tier if watch else '', identity=f'reload:{why}')
    except Exception:
        # The row must never cost the run its reload.
        log.exception('Cannot record the reload row')


def loss(store, boss):
    """A ``loss`` row for a lost boss attempt. ``boss`` is planning/league.boss_key."""
    watch = getattr(store, 'goal_watch', None)
    try:
        write(store, 'loss', goal=watch.key if watch else '', tier=watch.tier if watch else '', identity=boss)
    except Exception:
        # A failed row must never stop the run.
        log.exception('Cannot record the loss row')


def encounter(store, species):
    """Count a wild encounter in memory until the next decision writes it."""
    watch, at = getattr(store, 'goal_watch', None), frame(store)
    if watch is not None and at is not None:
        # Only an encounter on the hunt's own map, as the last decision read it, can be its target.
        hunt = watch.hunt if watch.hunt and watch.on_map() else None
        watch.pending.append((watch.key or '', at // HOUR, hunt, species))
        if hunt:
            # Any wild battle on the hunt's map counts, its target or not (GoalWatch.healthy).
            watch.last = at
            watch.battles = [watch.battles[0] + 1, watch.battles[1] or at, at]


def stepped(store):
    """Note a finished walking step (GoalWatch.walking)."""
    watch = getattr(store, 'goal_watch', None)
    if watch is not None:
        watch.step = frame(store)


def packed(dvs):
    """The two DV bytes the cartridge holds, from HP, Attack, Defense, Speed and Special or as read."""
    if len(dvs) == 5:
        return bytes((dvs[1] << 4 | dvs[2], dvs[3] << 4 | dvs[4]))
    return bytes(dvs)


def improved(store, db, species, dvs, identity=None):
    """The ``improve`` row for a copy noted by GoalWatch.expect. Must run in the catch's own transaction."""
    watch = getattr(store, 'goal_watch', None)
    noted = watch.expected.pop((species, packed(dvs)), None) if watch is not None else None
    if noted:
        record(db, 'improve', frame=frame(store), goal=noted[0], tier=noted[1], species=species, identity=identity)
        watch.kept = True


def queued(kind, **fields):
    """A row for an emulator queue that otherwise holds journal entries, kept as plain data for the save."""
    return {'progress': kind, **fields}


def drain(store, rows):
    """Write the queued rows and return the journal entries left.

    A busy database costs the queued rows, never the journal entries. A row's ``on_write`` must run in the
    transaction that writes it, so both land or neither does.
    """
    rows = list(rows)
    progress = [row for row in rows if isinstance(row, dict) and 'progress' in row]
    if progress:
        try:
            with store.transaction() as db:
                for row in progress:
                    fields = dict(row)
                    on_write = fields.pop('on_write', None)
                    fields.pop('race', None)
                    record(db, fields.pop('progress'), frame=frame(store), **fields)
                    if on_write is not None:
                        on_write()
        except Exception as error:
            if not busy(error):
                raise
            log.warning('%d progress rows not written, the database was busy: %s', len(progress), error)
    return [row for row in rows if not (isinstance(row, dict) and 'progress' in row)]


def checkpoints(before, after, goal, race=None):
    """A ``checkpoint`` row for each marathon checkpoint reached past the starting line.

    ``before`` and ``after`` count the starting line, the score does not. ``race`` is the race's number, or
    None before it has one.
    """
    return [queued('checkpoint', goal=goal, tier='RACE', score=point - 1, race=[race, 'checkpoint', point])
            for point in range(max(before, 1) + 1, after + 1)]


class GoalWatch:
    """The running goal, kept on the store as ``store.goal_watch``. All frames are PlayClock frames.

    ``hunt`` is (target species, map, kind, 'catch', 'better' or 'shiny'), possibly shorter, or None. A target
    or map of None takes any. ``choice`` is what the last decision trains and ``hunting`` whether it runs the
    hunt itself, both for the pages only and not saved. ``expected`` holds the copies kept for an improve
    reason, by species and DV bytes, until one arrives. ``last`` is the frame of the last wild battle on the
    hunt's map or of the hunt's start. ``battles`` is [count, first frame, last frame] on its map. ``base`` is
    the [battles, target meetings] its key had counted before the hunt began, since Gen II files every search
    of a kind under one key, or [None, None] when that read failed.
    """
    # The most copies ``expected`` holds, since most are never thrown at.
    EXPECTED = 32
    # A hunt is healthy while its map gave a wild battle within this many paces.
    SHARE = 4

    def __init__(self):
        self.key, self.tier, self.hunt, self.place = None, '', None, None
        self.choice, self.hunting = None, False
        self.pending, self.expected = [], {}
        self.last = self.step = None
        self.method, self.start, self.battles, self.base = None, None, [0, None, None], None
        # The emulator's hook for the module's ``readiness``.
        self.readiness = None
        # Whether a copy noted in ``expected`` arrived since the last take_kept.
        self.kept = False
        # The state_dict a worker restart left, until the first goal after it.
        self.resumed = None
        # The policy's goal at a checkpoint load, until its first new one (loaded).
        self.stale = None

    def state_dict(self):
        # A worker that stops again before its first decision must hand on what it resumed.
        if self.key is None and self.resumed is not None:
            return {name: self.resumed.get(name) for name in ('key', 'last', 'hunt', 'base')}
        return {'key': self.key, 'last': self.last, **({'hunt': self.hunt, 'base': self.base} if self.base else {})}

    def restore(self, saved):
        """Only the same goal goes on from ``saved``, so a healthy hunt stays healthy through a restart."""
        self.resumed = saved if isinstance(saved, dict) and saved.get('key') else None
        return self

    def take_kept(self):
        """Whether a copy noted in ``expected`` arrived since the last call. The Gen II worker restarts its
        stall clock on it, since stalls.collected credits no family member or needed copy."""
        kept, self.kept = self.kept, False
        return kept

    def healthy(self, at, pace):
        """Whether the hunt met any wild battle, or started, within SHARE paces of frame ``at``. ``pace`` is the
        expected frames between two wild battles there, or None for a goal that is never healthy. The target is
        left out, since a rare one is met once in a hundred battles or less
        (docs/design/progress-and-recovery.md 4.3)."""
        return bool(pace) and self.last is not None and at is not None and at - self.last <= self.SHARE * pace

    def walking(self, at):
        """Whether a walking step finished within SHARE full reads of frame ``at``. Only a step may say so, never
        a new goal, a reload or a restart, so the spared frames stay bounded by the steps left."""
        return self.step is not None and at is not None and at - self.step <= self.SHARE * READ_FRAMES

    def expect(self, species, dvs, found):
        """``found`` is a pcvalue.Worth."""
        from .pcvalue import improvement
        if not improvement(found) or len(dvs) not in (2, 5):
            return
        key = (species, packed(dvs))
        self.expected.pop(key, None)
        self.expected[key] = (self.key or '', self.tier)
        while len(self.expected) > self.EXPECTED:
            del self.expected[next(iter(self.expected))]

    def on_map(self):
        return len(self.hunt) < 2 or self.hunt[1] is None or self.hunt[1] == self.place

    def observe(self, store, key, tier='', hunt=None, place=None, method=None, choice=None, hunting=True):
        """Must be called at each decision: write the encounters so far, then take the goal now running.

        While the database is busy the old goal stays running, so the next decision writes its row. A hunt with
        another target, map or kind under the same key starts again. One that only looks for something else
        keeps its last battle. The page reads on another thread, so all of it changes under the store's lock
        (statistics.running_hunt).
        """
        with getattr(store, 'lock', None) or nullcontext():
            self.choice, self.hunting = choice, hunting
            self.flush(store)
            self.place = place
            method = method if hunt else None
            if key == self.key:
                if (hunt or ())[:3] != (self.hunt or ())[:3]:
                    self.last = frame(store)
                if (hunt, method) != (self.hunt, self.method):
                    self.ended(store)
                    self.began(store, key, hunt, method)
                return
            if self.key:
                try:
                    write(store, 'goal', goal=self.key, tier=self.tier)
                except Exception as error:
                    if not busy(error):
                        raise
                    log.warning('The goal row for %s waits for the next decision, the database was busy: %s',
                                self.key, error)
                    return
            self.ended(store)
            self.tier = tier
            self.began(store, key, hunt, method)
            resumed, self.resumed = self.resumed, None
            same = resumed is not None and resumed['key'] == key
            last = resumed.get('last') if same else None
            self.last = frame(store) if last is None else last
            if same and hunt and resumed.get('base') and same_hunt(resumed.get('hunt'), hunt):
                self.base = resumed['base']

    def began(self, store, key, hunt, method):
        base = None
        if hunt:
            try:
                base = self.counted(store, key)
            except Exception:
                # A count for the Stats page must never cost the run its decision.
                base = [None, None]
                log.exception('Cannot read what %s counted before its hunt began', key)
        self.key, self.hunt, self.method, self.base = key, hunt, method, base
        self.start, self.battles = frame(store) if hunt else None, [0, None, None]

    def counted(self, store, key):
        """[wild battles, how many met the target] under the goal ``key``, written or pending, or None where the
        store keeps no counts."""
        if not hasattr(store, 'reading'):
            return None
        with store.reading() as db:
            encounters, met = goal_encounters(db, key)
            # Under the same lock as the rows, since flush moves these to them.
            for goal, _, aim, found in list(self.pending):
                if goal == key:
                    encounters += 1
                    met += bool(aim) and aim[0] in (None, found)
        return [encounters, met]

    def ended(self, store):
        at = frame(store)
        if not self.hunt or self.start is None or at is None:
            return
        count, first, last = self.battles
        log.info(END_LINE.format(kind=self.hunt[2] if len(self.hunt) > 2 else None,
                                 species='any' if self.hunt[0] is None else self.hunt[0], method=self.method,
                                 frames=at - self.start, battles=count, spread=last - first if count else 0,
                                 aim=self.hunt[3] if len(self.hunt) > 3 else None))

    def flush(self, store):
        """While the database is busy the encounters stay pending for the next decision."""
        if not self.pending:
            return
        counts = {}
        for goal, hour, hunt, species in self.pending:
            row = counts.setdefault((goal, hour), [0, 0])
            row[0] += 1
            row[1] += bool(hunt) and hunt[0] in (None, species)
        pending = self.pending
        try:
            with store.transaction() as db:
                self.pending = []
                for (goal, hour), row in counts.items():
                    add_encounters(db, goal, hour, *row)
        except Exception as error:
            if not busy(error):
                raise
            self.pending = pending
            log.warning('%d encounters wait for the next decision, the database was busy: %s', len(pending), error)

    def loaded(self, goal):
        """After a checkpoint load. ``goal`` is the one the policy still holds from before it, which a save made in
        a battle keeps until the battle ends, so it names nothing until then (doing)."""
        self.choice, self.hunting, self.stale = None, False, goal

    def doing(self, goal, hunts):
        """``observe``'s ``choice`` and ``hunting`` for ``goal``. ``hunts`` are the generation's hunt keys. A goal a
        load left behind does neither."""
        if goal is self.stale:
            return {'choice': None, 'hunting': False}
        self.stale = None
        return {'choice': getattr(goal, 'choice', None), 'hunting': getattr(goal, 'key', None) in hunts}

    def restart(self):
        """A new game (Store.restart). Only the emulator's hook stays."""
        readiness = self.readiness
        self.__init__()
        self.readiness = readiness


def union(seen, flags):
    """Every flag set in either reading, as long as the longer one."""
    seen = seen.ljust(len(flags), b'\0')
    return bytes(old | now for old, now in zip(seen, flags)) + seen[len(flags):]


def stored_flags(store):
    """The story flags the run has seen set, or b''."""
    try:
        return bytes.fromhex(store.get(FLAGS_KEY) or '')
    except (AttributeError, TypeError, ValueError):
        return b''


def save_flags(store, flags):
    if hasattr(store, 'set'):
        store.set(FLAGS_KEY, flags.hex())
