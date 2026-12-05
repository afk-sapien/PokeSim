"""The progress ledger: one quiet stretch per adventure, on the PlayClock (docs/design/progress-and-recovery.md).

Step 2 of the note runs it in shadow, in both workers. It changes nothing the run does. Each rung it
would climb writes one ``ledger`` row to stall_truth, with what today's guards did in the same stretch,
so the store copies replay of step 3 can hold the two side by side.

Only durable progress ends a stretch: a durable achievement (runtime/achievement.py), a better copy kept
in Gold, Silver and Crystal (``collected``), and the net ``checkpoint`` and ``improve`` rows of
progress_events that no snapshot shows. The stretch is kept under ``KEY``, so a worker restart keeps it
and its rung. An owner restart empties it with the old game.

Experience, position, a battle and an egg's steps are activity. They end nothing, and they tell a
stretch that circles (``CIRCLING``) from one that is frozen (``FROZEN``).

The first rung is due ``LIMIT`` after the stretch began and each later one ``INTERVAL`` after the last
climb, up to ``LAST_RUNG``. A guard trip climbs the next rung at once, and a loop hold climbs to the
last. Every goal has the default limit but one: a healthy Red, Blue or Yellow hunt holds the rung at its
budget end, and the stretch starts again there (``hunt``), the worker half of section 4.3 item 3. The rest
of the declared quiet waits.
"""
from __future__ import annotations

import functools
import json
import logging

from pokecore.identity import family

from .. import progress_events, stall_truth
from ..stalls import FRAMES_PER_GAME_MINUTE as MINUTE
from ..state import journal

log = logging.getLogger(__name__)

KEY = 'progress-ledger-v1'
# A stretch's first rung is due at its limit, StallWatch's 120 game minutes until each goal declares its
# expected quiet, and each later rung one interval after the last climb. The interval is twice the longest
# a healthy run went from a rung to durable progress, 41.7 game minutes after a stand-down on the deep
# Yellow postgame rung, rounded up to a whole game minute. It holds until the store copies replay of
# section 5 measures it again. A stretch at the last rung is held.
LIMIT = 120 * MINUTE
INTERVAL = 84 * MINUTE
LAST_RUNG = 5
# Pokémon whose own bests are kept (runtime/achievement.py), and net rows whose keys are kept so that a replay of one ends nothing.
KEEP_MONS = 64
KEEP_ROWS = 256
# Why the first stretch of a run began, and the two tiers of a stretch.
START = 'start'
CIRCLING, FROZEN = 'circling', 'frozen'
# The stall_truth rows of today's guards that a ledger row counts, each told apart by one of its fields:
# a bundle by its stall, a help request by what it asks, and a restart by who caused it.
GUARD_ROWS = ('bundle', 'help', 'restart')
FIELDS = {'bundle': 'stall', 'help': 'request'}
# The levels and the most held a store from before runtime/achievement.py kept here, which Achievements imports.
LEGACY = ('levels', 'held')


def shadow(method):
    """A ledger call never costs the run a decision. An error is logged, the first time only, and the call
    does nothing more."""
    @functools.wraps(method)
    def call(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception:
            if not self.failed:
                self.failed = True
                log.exception('The progress ledger failed in %s', method.__name__)
    return call


def trim(table, party):
    """Forget the Pokémon seen longest ago past ``KEEP_MONS``, never one in the party. ``party`` is what one
    reading or one look at the copies saw, and goes last, so a trainee held since the run began is not the first to
    go once it leaves. The store keeps the order of its last save."""
    for key in party:
        if key in table:
            table[key] = table.pop(key)
    for key in list(table)[:max(0, len(table) - KEEP_MONS)]:
        del table[key]


def pokemon_key(mon):
    """One key per Pokémon that a reload, a swap, an evolution or a hatch does not change: its trainer, DVs and
    evolution family. The family tells apart two Pokémon of one trainer whose DVs match (pokecore.identity)."""
    dvs = ','.join(str(dv) for dv in (getattr(mon, 'dvs', ()) or ()))
    return f"{getattr(mon, 'trainer_id', None)}/{dvs}/{family(getattr(mon, 'dex', None))}"


class ProgressLedger:
    """The quiet stretch of one adventure, kept in shadow.

    ``store`` is the adventure store. Without one, or without a PlayClock, as in a unit test or on a page,
    the ledger keeps nothing.
    """

    def __init__(self, store=None):
        self.store = store
        # The last read's activity, and when the net rows were last read and the ledger last kept.
        self.motion = self.read_at = self.saved_at = None
        self.dirty = self.failed = False
        # The ledger rows of climbs the store has not kept yet. Each is written with the stretch (_save).
        self.unwritten = []
        saved = store.get(KEY) if store is not None else None
        try:
            self._load(saved if isinstance(saved, dict) else {})
        except (TypeError, ValueError, AttributeError):
            # A kept state the ledger cannot read starts a new stretch, never a worker that cannot start.
            log.exception('Cannot read the kept progress ledger, so a new stretch begins')
            self._load({})

    def _load(self, saved):
        self.since, self.began = saved.get('since'), saved.get('began')
        self.rung, self.due = int(saved.get('rung') or 0), saved.get('due')
        last = saved.get('last')
        self.last = tuple(last) if last else None
        self.activity = saved.get('activity', self.since)
        self.actions = dict(saved.get('acted') or {})
        self.hiding = {str(kind): list(kept) for kind, kept in (saved.get('hidden') or {}).items()}
        self.after = saved.get('after')
        self.ends, self.visit = saved.get('ends'), saved.get('visit')
        self.rows = dict.fromkeys(saved.get('rows') or ())
        self.legacy = {name: saved[name] for name in LEGACY if name in saved}

    @property
    def live(self):
        return self.now() is not None

    def now(self):
        """The adventure's PlayClock frame, or None without one."""
        frame = progress_events.frame(self.store) if self.store is not None else None
        return frame if isinstance(frame, int) else None

    def _ready(self):
        """The frame now, with a stretch begun, or None when the ledger keeps nothing."""
        now = self.now()
        if now is None:
            return None
        if self.after is None:
            with self.store.reading() as db:
                self.after = journal.last_progress_id(db)
        if self.since is None:
            self._start(now, START)
        return now

    @shadow
    def look(self, snapshot, durable=()):
        """Read one decision's ``snapshot``, with the ``durable`` achievements it holds."""
        now = self._ready()
        if now is None:
            return
        party = snapshot.party
        motion = (getattr(snapshot, 'map', None), getattr(snapshot, 'x', None), getattr(snapshot, 'y', None),
                  getattr(snapshot, 'in_battle', None), sum(getattr(mon, 'experience', 0) or 0 for mon in party),
                  sum(getattr(mon, 'friendship', 0) or 0 for mon in party if getattr(mon, 'egg', False)))
        if self.motion is not None and motion != self.motion:
            self.activity = now
        self.motion = motion
        if durable:
            self._end(durable[0], now)
        due = self._due(now)
        if due or self.read_at is None or now - self.read_at >= MINUTE:
            self._read_rows(now)
        if self._due(now):
            self._climb(now, 'quiet', '')
        self._keep(now)

    def _due(self, now):
        # A healthy hunt holds the rung until the decision that reads its budget out (ran_out). A side visit
        # from it counts the limit from the frame it began.
        due = self.due if self.visit is None else max(self.due, self.visit + LIMIT)
        return self.ends is None and self.rung < LAST_RUNG and now >= due

    @shadow
    def hunt(self, ends, visit=None):
        """Hold the next rung at ``ends``, the PlayClock frame where a healthy hunt's budget runs out, or count
        it from ``visit``, the frame a side visit from it began, or put it back with both None
        (invariants.hunt_lines)."""
        now = self._ready()
        if now is None:
            return
        if (ends, visit) != (self.ends, self.visit):
            self.ends, self.visit, self.dirty = ends, visit, True
        self._keep(now)

    @shadow
    def ran_out(self):
        """Start a held stretch again now, at the decision where a healthy hunt stood down on its own budget
        (Collection.budget_out): it decided to."""
        now = self._ready()
        if now is None:
            return
        if self.ends is not None:
            self._end('hunt', now)
        self._keep(now)

    @shadow
    def durable(self, why, frame=None):
        """Note durable progress named ``why`` that only the worker can judge, such as a better copy kept."""
        now = self._ready()
        if now is not None:
            self._end(why, now if frame is None else frame)
            self._keep(now)

    def _end(self, why, frame):
        if frame >= self.since:
            self._start(frame, why)

    def _start(self, frame, why):
        self.since, self.began, self.rung, self.due, self.last = frame, why, 0, frame + LIMIT, None
        self.activity, self.actions, self.hiding, self.ends, self.visit = frame, {}, {}, None, None
        self.dirty, self.saved_at = True, None

    def _read_rows(self, now):
        """End the stretch at each net row no snapshot shows: a marathon checkpoint, and an improve row
        without a level, a better copy kept. A level is the best level's, and an item row names no item in
        Red, Blue and Yellow, so neither is read. A row already seen, as after a reload, ends nothing."""
        self.read_at = now
        with self.store.reading() as db:
            found = journal.durable_progress(db, self.after)
        for row, kind, frame, goal, species, identity, score in found:
            self.after, self.dirty = row, True
            key = f'{kind}|{goal}|{species}|{identity}|{score}'
            if key in self.rows:
                continue
            self.rows[key] = None
            if len(self.rows) > KEEP_ROWS:
                del self.rows[next(iter(self.rows))]
            self._end(kind, now if frame is None else min(frame, now))

    @shadow
    def tripped(self, trigger, guard, loop=False):
        """Note one of today's guards tripping on ``trigger``, with the Supervisor's rung ``guard``. It
        climbs the next rung at once, and a loop hold climbs to the last."""
        now = self._ready()
        if now is None:
            return
        self._read_rows(now)
        if self.rung < LAST_RUNG:
            self._climb(now, trigger, guard, loop)
        self._keep(now)

    def _climb(self, now, trigger, guard, loop=False):
        tier = CIRCLING if self.activity > (self.last[0] if self.last else self.since) else FROZEN
        guards = self._guards(now)
        self.rung = LAST_RUNG if loop else self.rung + 1
        self.due, self.last = now + INTERVAL, (now, trigger)
        hidden = {kind: {'episodes': episodes, 'first': first, 'last': last, 'game_minutes': round(frames / MINUTE, 1)}
                  for kind, (episodes, first, last, frames) in self.hiding.items()}
        self.unwritten.append({'frame': now, 'rung': self.rung, 'since': self.since, 'began': self.began,
                               'limit': self._limit(), 'tier': tier, 'trigger': trigger, 'guard': guard, 'loop': loop,
                               'quiet_game_minutes': round((now - self.since) / MINUTE, 1),
                               'acted': dict(self.actions), 'guards': guards, 'hidden': hidden})
        self.dirty, self.saved_at = True, None

    def _limit(self):
        """The stretch's first rung line in force, in frames from its start."""
        if self.ends is not None:
            return max(LIMIT, self.ends - self.since)
        return LIMIT + max(0, self.visit - self.since) if self.visit is not None else LIMIT

    def _guards(self, now):
        """The bundles, help requests and restarts of the stretch, counted by what each was about."""
        with self.store.reading() as db:
            found = journal.stall_truth_between(db, self.since, now, GUARD_ROWS)
        guards = {}
        for kind, source, detail in found:
            name = str(json.loads(detail).get(FIELDS[kind]) if kind in FIELDS else source)
            counts = guards.setdefault(kind, {})
            counts[name] = counts.get(name, 0) + 1
        return guards

    @shadow
    def acted(self, frame, kind):
        """Note a recovery action of ``kind`` by today's guards (invariants.Quiet.climbed)."""
        if self._ready() is not None:
            self.actions[kind] = self.actions.get(kind, 0) + 1
            self.dirty = True

    @shadow
    def hidden(self, kind):
        """Note a guard that reset the progress clocks without acting, Gen II's ``idle`` or ``waiting``. Reads
        a game minute or less apart are one episode."""
        now = self._ready()
        if now is None:
            return
        kept = self.hiding.get(kind)
        if kept is None or now - kept[2] > MINUTE:
            self.hiding[kind] = [kept[0] + 1 if kept else 1, kept[1] if kept else now, now, kept[3] if kept else 0]
        else:
            kept[2], kept[3] = now, kept[3] + now - kept[2]
        self.dirty = True

    @shadow
    def active(self):
        """Note activity the snapshot does not show, as a change of Gen II's progress key."""
        now = self._ready()
        if now is not None:
            self.activity = now

    def state(self):
        return {'since': self.since, 'began': self.began, 'rung': self.rung, 'due': self.due,
                'last': list(self.last) if self.last else None, 'activity': self.activity, 'acted': self.actions,
                'hidden': self.hiding, 'after': self.after, 'ends': self.ends, 'visit': self.visit,
                'rows': list(self.rows)}

    def _keep(self, now):
        """Keep the stretch once a game minute, and at once when it began or climbed, or when the last save
        failed."""
        if self.dirty and (self.saved_at is None or now - self.saved_at >= MINUTE):
            self._save(now)

    def _save(self, now):
        """Keep the stretch with the ledger rows of its climbs, in one transaction. A failed save leaves both for
        the next call, which tries again. The legacy levels and most held stay in the saved state until the
        Achievements record that holds them is committed, since a busy database can fail that write."""
        from .achievement import BEST_KEY
        try:
            with self.store.transaction() as db:
                for row in self.unwritten:
                    stall_truth.record(db, 'ledger', source='ledger', **row)
                if self.legacy and 'bests' in (self.store.get(BEST_KEY) or {}):
                    self.legacy = {}
                self.store.set(KEY, {**self.state(), **self.legacy})
        except Exception as error:
            # The shadow must never cost the run a decision.
            self.saved_at = None
            log.warning('Cannot keep the progress ledger: %s', error)
            return
        self.dirty, self.saved_at, self.unwritten = False, now, []


# A ledger that keeps nothing, for a worker without a Supervisor, as a test's stand-in may be.
INERT = ProgressLedger()


def of(host):
    """The progress ledger of ``host``'s Supervisor, or one that keeps nothing."""
    found = getattr(getattr(host, 'supervisor', None), 'ledger', None)
    return found if isinstance(found, ProgressLedger) else INERT
