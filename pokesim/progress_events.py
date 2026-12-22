"""Typed progress events and encounter counters, for both generations (docs/design/goal-system.md, section 4).

Catches, receives, releases, marathon checkpoints and goal ends each write one row to
``progress_events``. So do a new Pokédex entry, a badge, a League win, a new area and an item, each
from the journal entry that reports it, and story flags set for the first time this run
(runtime/achievement.py). A caught or
received copy the worth oracle kept for an improve reason (pcvalue.improvement), such as rarer DVs
or a later stage its family lacks, writes an ``improve`` row. So does a level gain toward the next
boss's readiness target, the first time that Pokémon reaches the level (gained). Any other level
gain writes a ``level`` row. Each reload writes a ``plan`` row that
names its reason, and each lost boss attempt a ``loss`` row that names the boss (loss). ``net`` says
whether a row counts as progress, from the Kinds table. The rows are written in shadow mode: nothing
reads them for a decision yet, and a stall, LoopGuard or the watchdog still go by the journal.

``encounter_counts`` keeps one row per goal per game hour. The cartridge's wild battle hook counts
each encounter in memory and the next decision writes them, judged by the hunt's target.
Both tables come from the schema version (pokesim.state).

On a slow host another connection can hold the database past the busy timeout. The writers a play
pass calls (drain, GoalWatch and the story flags) then log one warning instead of failing the pass (busy).
"""
import logging
import time
from contextlib import nullcontext
from dataclasses import dataclass

from .state.journal import add_encounters, add_progress, best_level, goal_encounters
from .state.schema import busy

log = logging.getLogger(__name__)

# Net per kind. An item is net only when it was needed, so its writer says which.
NET = {'dex': 1, 'improve': 1, 'badge': 1, 'league': 1, 'event': 1, 'area': 1, 'checkpoint': 1,
       'catch': 0, 'receive': 0, 'release': 0, 'room': 0, 'level': 0, 'goal': 0, 'plan': 0, 'loss': 0}
KINDS = frozenset(NET) | {'item'}
# Journal entries that stand for a Pokémon joining or leaving. Custom gifts skip add_event, so their
# receipts write the row instead.
JOURNAL = {'obtain': 'receive', 'trade': 'receive', 'hatch': 'receive', 'release': 'release'}
# Active PlayClock frames in one game hour, the encounter counters' bucket.
HOUR = 216000
# The story flags this run has seen set, as hex. A reload and a worker restart keep it, and a new game
# empties it (state/domains.py).
FLAGS_KEY = 'goal-watch-flags-v1'
# The running goal and the frame of its map's last wild battle (GoalWatch.state_dict), which a Red, Blue or Yellow
# worker restart keeps so a healthy hunt goes on being judged on its own pace, and its hunt counts from its own
# start (GoalWatch.base). A new game empties it.
WATCH_KEY = 'goal-watch-rate-v1'
# The line a hunt logs when it ends (GoalWatch.ended): its kind, its target species or any, its encounter
# method, the frames from its start, its wild battles on its map and the frames from the first to the last,
# so the hosted log gives each method's pace from its own hunts (planning.cost.GEN2_PACE). Last comes what it
# looked for, 'catch', 'better' or 'shiny'.
END_LINE = ('A hunt ended: {kind}, {species}, {method}, {frames} frames, {battles} wild battles, '
            '{spread} frames from the first to the last, {aim}')


@dataclass(frozen=True)
class Choice:
    """The Pokémon a training walk raises and the level it raises it to, recorded on the walk's Goal by the
    code that builds it, in both generations. ``mon`` is the party's record of it, in party slot ``slot``.
    ``level`` is None when no level ends the walk, as for an evolution by friendship. Only the Stats page reads
    it, through the goal watch (GoalWatch.choice, trained)."""
    mon: object
    slot: int
    level: int | None = None


def paged(emu, store):
    """The goal watch as the pages read it, or None while a trade has the game: its preparation decides without the
    watch, and the game then waits at the Cable Club and decides nothing. The watch still holds what the trade
    interrupted. The preparation sets the hold before it ends, so reading it first leaves no gap."""
    trading = getattr(emu, 'preparation', None) or store.get('trade_hold')
    return None if trading else getattr(store, 'goal_watch', None)


def trained(watch, party):
    """The party slot of the Pokémon the last decision trains and its level goal, for the pages, or (None,
    None): no training walk runs, the Pokémon left the party, or it moved and two copies match it. Members of its
    own species go before one that shares its key as the species it evolves into. The pages ask with the watch
    ``paged`` gives."""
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
    """What stays the same as a party Pokémon levels and evolves: its trade key and nickname tag
    (trade.preferences). None when its trainer, DVs or species cannot be read."""
    from .trade.preferences import identity, tag
    fields = {name: getattr(mon, name, None) for name in ('trainer_id', 'dex', 'name', 'nick', 'egg')}
    key = identity({**fields, 'dvs': getattr(mon, 'dvs', None) or ()})
    return key and (key, tag(fields))


def same_hunt(saved, hunt):
    """Whether ``hunt`` is the one a worker restart saved. A save from before the tuple named what the hunt
    looks for has its first three elements."""
    saved = tuple(saved or ())
    return saved == tuple(hunt)[:3 if len(saved) == 3 else None]


def frame(store):
    """The adventure's PlayClock frame, or None where no emulator runs, as for a page or a trade worker."""
    clock = getattr(store, 'clock', None)
    return clock() if clock else None


def exempt(store):
    """The frames a healthy hunt spent from its budget on the adventure's PlayClock (PlayClock.exempt), which
    count as no quiet, or 0 where no Red, Blue or Yellow emulator runs."""
    spent = getattr(store, 'exempt', None)
    return spent() if spent else 0


# The most frames one read charges a hunt's budget (Collection.observe), so the most one decision spares.
READ_FRAMES = 120


def settled(store, frame):
    """The PlayClock frame every quiet threshold reads at ``frame``: StallWatch's alert, capture and stall,
    the quiet_unclimbed rung (invariants.Quiet) and the progress ledger's rungs. The guards run between
    decisions, on frames the next decision's read can charge to a healthy hunt and spare (invariants.spare),
    and a capture, reload or rung cannot be undone. So a threshold reads the frame of the last decision that
    ran spare (PlayClock.settled), or READ_FRAMES back where that is later, as no read charges more and a
    trade preparation's decisions run no spare. ``frame`` before the first such decision and where no hunt is
    spared, as in Gold, Silver and Crystal."""
    hook = getattr(store, 'settled', None)
    at = hook() if hook else None
    return frame if at is None else min(frame, max(at, frame - READ_FRAMES))


def identity(trainer_id, dvs, species):
    """Trainer id, DVs and species, the key that tells two copies of a species apart."""
    return f'{"" if trainer_id is None else trainer_id}:{bytes(dvs).hex()}:{species}'


def record(db, kind, *, frame=None, goal='', tier='', species=None, identity=None, score=None, net=None):
    """Write one row inside the caller's transaction."""
    if kind not in KINDS:
        raise ValueError(f'Unknown progress event kind {kind!r}')
    if net is None:
        if kind not in NET:
            raise ValueError('An item row says whether the item was needed')
        net = NET[kind]
    add_progress(db, frame, time.time(), kind, goal or '', tier or '', species, identity, score, int(bool(net)))


def write(store, kind, **fields):
    """Write one row in a transaction of its own, at the adventure's PlayClock frame."""
    with store.transaction() as db:
        record(db, kind, frame=frame(store), **fields)


def journal(db, event_type, *, frame=None, species=None):
    """The receive or release row for a journal entry, written in the entry's own transaction."""
    kind = JOURNAL.get(event_type)
    if kind:
        record(db, kind, frame=frame, species=species)


def entry(store, db, ev, snapshot=None):
    """The rows for a journal entry, in its own transaction: receive or release, a level gain's row,
    and the kind the detector tagged it with, such as ``dex`` or ``badge``, under the running goal."""
    at, species = frame(store), getattr(ev, 'species', None)
    journal(db, ev.type, frame=at, species=species)
    watch = getattr(store, 'goal_watch', None)
    if ev.type == 'level' and species is not None and getattr(ev, 'identity', None):
        gained(db, watch, ev, at, snapshot)
    if kind := getattr(ev, 'progress', ''):
        record(db, kind, frame=at, goal=watch.key if watch else '', tier=watch.tier if watch else '',
               species=species, net=getattr(ev, 'needed', None))


def mon_identity(trainer_id, dvs, dex):
    """``identity`` for a party Pokémon, from its DVs as read or as the two bytes the cartridge holds."""
    return identity(trainer_id, packed(dvs), dex) if dvs else None


def readiness(watch, snapshot, species=None):
    """The levels a gain by ``species`` counts toward as progress under the running goal, as (lowest,
    highest), from the emulator's hook (GoalWatch.readiness), or None."""
    hook = getattr(watch, 'readiness', None)
    if hook is None or snapshot is None:
        return None
    try:
        return hook(snapshot, watch.key, species)
    except Exception:
        # A shadow row must never cost the run its journal entry.
        log.exception('Cannot read the readiness target')
        return None


def gained(db, watch, ev, at, snapshot):
    """The row for a Pokémon's level gain: ``improve`` the first time it reaches the level and only
    inside the band the hook gives (planning/readiness.band), else ``level``.

    The band runs from near the party's best level up to the next boss's readiness target, which a
    loss to that boss raises once. Every gain writes one row with the level as its score, so the rows
    keep each Pokémon's highest level and a reload, a trade back or a loop of losses cannot count a
    level twice. Such a loop adds at most the levels left to the target, and the loss loop check
    (stalls.LossLoop) counts the losses themselves."""
    best = best_level(db, ev.species, ev.identity)
    kind = 'level'
    if best is None or ev.score > best:
        levels = readiness(watch, snapshot, ev.species)
        if levels is not None and levels[0] <= ev.score <= levels[1]:
            kind = 'improve'
    record(db, kind, frame=at, goal=watch.key if watch else '', tier=watch.tier if watch else '',
           species=ev.species, identity=ev.identity, score=ev.score)


def reload(store, why):
    """A ``plan`` row for a reload or power cycle under the running goal. Its identity names the
    reason, such as ``reload:battle cannot end``, so a progress model can read it as a flag."""
    watch = getattr(store, 'goal_watch', None)
    try:
        write(store, 'plan', goal=watch.key if watch else '', tier=watch.tier if watch else '', identity=f'reload:{why}')
    except Exception:
        # A shadow row must never cost the run its reload.
        log.exception('Cannot record the reload row')


def loss(store, boss):
    """A ``loss`` row for a lost boss attempt under the running goal, with ``boss`` naming the boss's
    losses (planning/league.boss_key) as its identity, for the loss loop check (stalls.LossLoop)."""
    watch = getattr(store, 'goal_watch', None)
    try:
        write(store, 'loss', goal=watch.key if watch else '', tier=watch.tier if watch else '', identity=boss)
    except Exception:
        # A shadow row must never cost the run its loss.
        log.exception('Cannot record the loss row')


def encounter(store, species):
    """Count a wild encounter for the running goal. It stays in memory until the next decision."""
    watch, at = getattr(store, 'goal_watch', None), frame(store)
    if watch is not None and at is not None:
        # Only an encounter on the hunt's own map, as the last decision read it, can be its target.
        hunt = watch.hunt if watch.hunt and watch.on_map() else None
        watch.pending.append((watch.key or '', at // HOUR, hunt, species))
        if hunt:
            # Any wild battle on the hunt's map is the hunt at work, its target or not (GoalWatch.healthy).
            watch.last = at
            watch.battles = [watch.battles[0] + 1, watch.battles[1] or at, at]


def stepped(store):
    """Note a finished walking step, which judges the walk between expeditions (GoalWatch.walking)."""
    watch = getattr(store, 'goal_watch', None)
    if watch is not None:
        watch.step = frame(store)


def packed(dvs):
    """The two DV bytes the cartridge holds, from HP, Attack, Defense, Speed and Special or as read."""
    if len(dvs) == 5:
        return bytes((dvs[1] << 4 | dvs[2], dvs[3] << 4 | dvs[4]))
    return bytes(dvs)


def improved(store, db, species, dvs, identity=None):
    """The ``improve`` row for a caught or received copy the worth oracle kept for an improve reason
    (pcvalue.improvement), in the catch's own transaction, under the goal that noted it."""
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

    A busy database costs the queued rows, never the journal entries that came with them. A row's
    ``on_write`` runs in the transaction that writes it, so what it keeps lands with the row or not at
    all. A Marathon row's mark is for policies.marathon.written, so a row that did not pass there is
    written without it.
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

    ``before`` and ``after`` count the starting line, as the race's own counter does. The score is the
    checkpoints reached so far. Each row is marked with ``race``, the race's number or None before it
    has one, and its checkpoint (policies.marathon.place).
    """
    return [queued('checkpoint', goal=goal, tier='RACE', score=point - 1, race=[race, 'checkpoint', point])
            for point in range(max(before, 1) + 1, after + 1)]


class GoalWatch:
    """The running goal as the shadow writers see it, kept on the store as ``store.goal_watch``.

    It writes a ``goal`` row when the running goal ends, seen as its key changing between decisions.
    ``hunt`` is the goal's target species for the encounter counters, then its map, its kind and what it
    looks for ('catch', 'better' or 'shiny') when it names them, or None. A target of None takes any species
    and a map of None any map. ``place`` is the map at the last decision. ``choice`` is what that decision
    trains (Choice), or None, and ``hunting`` whether it runs the hunt itself, not a step that interrupts it,
    such as a heal, a box errand or a training walk. Both are for the pages: they never start or end a hunt,
    write no row and are not saved. ``pending`` holds the encounters the next decision writes. ``expected``
    holds the copies the worth oracle kept for an improve reason, by species and DV bytes, until one is caught
    or received (improved). ``last`` is the PlayClock frame of the last wild battle of any species on the
    hunt's map, or of the hunt's start, for its health (healthy). ``step`` is that of the last finished
    walking step, for the walk between expeditions (walking).

    A hunt ends when the goal's key, the hunt's target, map or kind, or its encounter method (``method``, such
    as grass or good rod) changes, and then logs END_LINE: its method, the frames from its start, its wild
    battles on its map and the frames from the first of them to the last, so the log gives each method's
    pace. ``start`` is its starting frame and ``battles`` the count, first and last frame of those battles.
    A worker restart counts them from the restart. ``base`` holds the wild battles and target meetings its key
    had counted when it began (counted), which the Stats page leaves out: Gold, Silver and Crystal file every
    search of a kind under one key. A Red, Blue or Yellow worker restart keeps it for the same hunt. When that
    read fails it holds None twice, and the hunt's counts stay unknown until the hunt ends.
    """
    # The newest copies ``expected`` holds. One is noted at each catch decision, and most are never thrown at.
    EXPECTED = 32
    # A hunt is healthy while its map gave a wild battle within this many paces.
    SHARE = 4

    def __init__(self):
        self.key, self.tier, self.hunt, self.place = None, '', None, None
        self.choice, self.hunting = None, False
        self.pending, self.expected = [], {}
        self.last = self.step = None
        self.method, self.start, self.battles, self.base = None, None, [0, None, None], None
        # The emulator's hook from a snapshot to the next boss's readiness target, for level gains (gained).
        self.readiness = None
        # Whether a copy noted in ``expected`` arrived since the last take_kept.
        self.kept = False
        # The goal a worker restart left and its rate (state_dict), until the first goal after it.
        self.resumed = None
        # The policy's goal at a checkpoint load, until its first new one (loaded).
        self.stale = None

    def state_dict(self):
        # A worker that stops again before its first decision hands on the battle it resumed, not an empty goal.
        if self.key is None and self.resumed is not None:
            return {name: self.resumed.get(name) for name in ('key', 'last', 'hunt', 'base')}
        return {'key': self.key, 'last': self.last, **({'hunt': self.hunt, 'base': self.base} if self.base else {})}

    def restore(self, saved):
        """Resume the last battle of the goal a worker restart left (state_dict) if the first goal after it is
        that goal, so a healthy hunt stays healthy through the restart (healthy). Another goal counts from its
        own start. A save from before the gap test holds no battle, so its goal counts from the restart. The same
        hunt also keeps its ``base``, so its counts go on from its own start."""
        self.resumed = saved if isinstance(saved, dict) and saved.get('key') else None
        return self

    def take_kept(self):
        """Whether a copy noted in ``expected`` arrived and wrote its improve row since the last call.
        Gold, Silver and Crystal count no rise in Pokémon held (stalls.GEN1_HELD_RISE), so their worker
        restarts its stall clock here for a family member or a needed copy, which stalls.collected does
        not credit. Red, Blue and Yellow count the catch as a rise in Pokémon held."""
        kept, self.kept = self.kept, False
        return kept

    def healthy(self, at, pace):
        """Whether the running hunt's map gave a wild battle of any species, or the hunt started, within
        SHARE paces of the PlayClock frame ``at``. ``pace`` is the frames it expects from one wild battle there
        to the next, or None when it is no hunt priced by its place, which is never healthy. The target is
        left out: a rare one is met in one battle in a hundred or fewer, and a hunt fleeing every other foe on
        its map is at work all the same. Its budget, at most HUNT_CAP, ends a hunt that never meets it
        (docs/design/progress-and-recovery.md 4.3)."""
        return bool(pace) and self.last is not None and at is not None and at - self.last <= self.SHARE * pace

    def walking(self, at):
        """Whether a walking step finished within SHARE full reads of the PlayClock frame ``at``. Only a step
        says so, never a new goal, a reload or a restart, so the walk between expeditions spares at most that
        many frames for each step left to its return, and a reload never takes a counted step back (StepTracker)."""
        return self.step is not None and at is not None and at - self.step <= self.SHARE * READ_FRAMES

    def expect(self, species, dvs, found):
        """Note a copy ``found`` (pcvalue.Worth) keeps for an improve reason, under the running goal."""
        from .pcvalue import improvement
        if not improvement(found) or len(dvs) not in (2, 5):
            return
        key = (species, packed(dvs))
        self.expected.pop(key, None)
        self.expected[key] = (self.key or '', self.tier)
        while len(self.expected) > self.EXPECTED:
            del self.expected[next(iter(self.expected))]

    def on_map(self):
        """Whether the last decision was on the running hunt's map, or the hunt names none."""
        return len(self.hunt) < 2 or self.hunt[1] is None or self.hunt[1] == self.place

    def observe(self, store, key, tier='', hunt=None, place=None, method=None, choice=None, hunting=True):
        """Called at each decision on the map ``place``: write the encounters so far, then take the goal now
        running, with the encounter method ``method`` of its hunt, what it trains (``choice``) and whether it
        runs the hunt itself (``hunting``).

        While the database is busy the old goal and its hunt stay running, so the next decision writes
        its row. A hunt bound to another target, map or kind under the same key starts again, so one key
        held across two hunts never lends one's last battle to the other. One that only looks for something
        else, a partner catch that turned to a better copy, counts from there on the Stats page, and the
        last battle health reads stays. ``choice`` and ``hunting`` follow every decision, also under an unchanged
        key and while the database is busy. The page reads on another thread, so all of it changes under the store's
        lock, which the page's read holds too (statistics.running_hunt).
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
        """``hunt`` by ``method`` starts now under ``key``, or no hunt runs, with no battle counted yet, and none
        of what the key counted before it (base)."""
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
        """The wild battles counted under the goal ``key``, written to ``encounter_counts`` or pending, and how
        many met their hunt's target, as [battles, met], or None where the store keeps no counts."""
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
        """Log END_LINE for the hunt that ran until now, if one did."""
        at = frame(store)
        if not self.hunt or self.start is None or at is None:
            return
        count, first, last = self.battles
        log.info(END_LINE.format(kind=self.hunt[2] if len(self.hunt) > 2 else None,
                                 species='any' if self.hunt[0] is None else self.hunt[0], method=self.method,
                                 frames=at - self.start, battles=count, spread=last - first if count else 0,
                                 aim=self.hunt[3] if len(self.hunt) > 3 else None))

    def flush(self, store):
        """Add the pending encounters to ``encounter_counts``, one row per goal per game hour.

        While the database is busy they stay pending for the next decision.
        """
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
        """A checkpoint load: what the last decision trained or hunted goes, and the next decision records its own.
        ``goal`` is the one the policy still holds from before the load. A save made in a battle keeps it
        until the battle ends, and it names nothing until then (doing)."""
        self.choice, self.hunting, self.stale = None, False, goal

    def doing(self, goal, hunts):
        """What a decision's running ``goal`` does, as ``observe`` takes it: what it trains (Choice), or None, and
        whether its key is one of ``hunts``, the generation's own. A goal a load left behind does neither."""
        if goal is self.stale:
            return {'choice': None, 'hunting': False}
        self.stale = None
        return {'choice': getattr(goal, 'choice', None), 'hunting': getattr(goal, 'key', None) in hunts}

    def restart(self):
        """A new game (Store.restart): only the emulator's hook stays, and nothing the old game ran, met or
        counted."""
        readiness = self.readiness
        self.__init__()
        self.readiness = readiness


def union(seen, flags):
    """Every flag set in either reading, as long as the longer one."""
    seen = seen.ljust(len(flags), b'\0')
    return bytes(old | now for old, now in zip(seen, flags)) + seen[len(flags):]


def stored_flags(store):
    """The story flags the run has seen set, as the store keeps them, or b'' when it keeps none."""
    try:
        return bytes.fromhex(store.get(FLAGS_KEY) or '')
    except (AttributeError, TypeError, ValueError):
        return b''


def save_flags(store, flags):
    if hasattr(store, 'set'):
        store.set(FLAGS_KEY, flags.hex())
