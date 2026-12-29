"""Notice a run that keeps playing without achieving anything."""
from __future__ import annotations

import logging
import re
import threading
import time

from .state import journal

log = logging.getLogger(__name__)

FRAMES_PER_GAME_MINUTE = 3600
# The replay gate's stall limit in game minutes.
GATE_QUIET = 20
# The first autosave after progress, so a capture can start from before the stall.
BEFORE_STALL_CHECKPOINT = 'before-stall.state'
# Managed trades are left out, since the coordinator arranges them.
PROGRESS_EVENTS = ('badge', 'catch', 'evolve', 'obtain', 'champion', 'item', 'trainer', 'level', 'map')
# The journal entries the pages can show as the last achievement.
ACHIEVEMENTS = (*PROGRESS_EVENTS, 'trade', 'marathon')
# Gen I also restarts the stall clock when the run holds more Pokémon, so a long hunt that catches
# known species is not a stall. Gen II never counts it.
GEN1_HELD_RISE = True
# The library watchdog's no_progress line.
ALERT_GAME_MINUTES = 60
KEY = 'stall-watch-v1'
# The tries of a quiet stretch, one stall limit apart (StallWatch.try_due): save and load in place, load
# the save from before the stall, then ask the owner for help.
IN_PLACE, BEFORE_STALL, HOLD = 1, 2, 3
# A game week, since the longest gate the Gen II cartridge clock has is a weekday (StallWatch.waits).
WAIT_FRAMES = 7 * 24 * 60 * FRAMES_PER_GAME_MINUTE


def achieved(kind, title):
    """Whether a journal entry can be the last achievement. Only the first League win can."""
    return kind in ACHIEVEMENTS and (kind != 'champion' or title.endswith('#1'))


def last_achievement(store):
    others = [kind for kind in ACHIEVEMENTS if kind != 'champion']
    rows = store.events(limit=1, types=others) + store.events(limit=1, types=('champion',))
    return max((row for row in rows if achieved(row['type'], row['title'])), key=lambda row: row['id'], default=None)


class StallWatch:
    """Game time decides a stall. Real time only paces the alerts (docs/design/progress-and-recovery.md
    section 4.3.1).

    Frames are PlayClock frames, which a reload never takes back, so the quiet stretch goes on through
    every reload. ``exempt`` reads the frames a healthy hunt spent from its budget, which count as no
    quiet, or is None in Gen II. ``settled`` gives the frame to count up to (progress_events.settled), so no
    frame a coming decision can still spare is counted."""

    def __init__(self, game_minutes=120, real_minutes=15, repeat_hours=6, exempt=None, settled=None):
        self.game_frames = game_minutes * FRAMES_PER_GAME_MINUTE
        self.real_seconds = real_minutes * 60
        self.repeat_seconds = repeat_hours * 3600
        self.exempt, self.settled = exempt, settled
        self.frame = self.since = self.alerted = None
        # The exempt frames when the stretch began.
        self.base = 0
        # True until the next autosave, which is then the save to keep from before any stall.
        self.fresh = True
        # The clocks from before a boss attempt under way, which a loss puts back.
        self.held = None
        # The start frame of the quiet stretch that already has a capture.
        self.captured = None
        # (start frame of the quiet stretch, its last try), or None.
        self.tried = None
        # The frame of the first check of a named clock wait since the last progress, or None.
        self.waited = None

    # What a worker restart keeps. The PlayClock must be saved in the same write.
    KEPT = ('frame', 'since', 'alerted', 'fresh', 'captured', 'held', 'base', 'tried', 'waited')

    def state_dict(self):
        return {name: getattr(self, name) for name in self.KEPT}

    def restore(self, saved):
        """Go on with the quiet stretch a worker restart left, or a worker that restarts often never alerts.
        A boss hold of an older shape is dropped."""
        if isinstance(saved, dict):
            for name in self.KEPT:
                if name in saved:
                    setattr(self, name, saved[name])
            held = self.held
            self.held = tuple(held) if isinstance(held, (list, tuple)) and len(held) == 4 else None
        return self

    def spent(self):
        return self.exempt() if self.exempt is not None else 0

    def progress(self, frame, now):
        self.frame, self.since, self.alerted, self.fresh, self.captured = frame, now, None, True, None
        self.base, self.waited = self.spent(), None

    def counted(self, frame):
        """Frames of quiet at ``frame``. Changes nothing, so any thread may ask."""
        if frame is None or self.frame is None:
            return 0
        at = self.settled(frame) if self.settled is not None else frame
        return max(0, at - self.frame - max(0, self.spent() - self.base))

    def attempt(self):
        """Start holding the clocks for a boss attempt. True when this starts a new attempt."""
        if self.held is not None:
            return False
        self.held = (self.frame, self.since, self.alerted, self.base)
        return True

    def settle(self):
        self.held = None

    def lost(self):
        """Progress made during a boss attempt that blacked out does not count."""
        if self.held is not None:
            self.frame, self.since, self.alerted, self.base = self.held
            self.held = None

    def quiet(self, frame, now):
        """(game minutes of quiet, real minutes since the last progress). Starts the clocks on first use."""
        if self.frame is None:
            self.frame, self.since, self.alerted, self.base = frame, now, None, self.spent()
        return self.counted(frame) // FRAMES_PER_GAME_MINUTE, int(now - self.since) // 60

    def game_minutes(self, frame):
        return self.counted(frame) // FRAMES_PER_GAME_MINUTE

    def alerting(self, frame):
        return self.frame is not None and self.counted(frame) >= ALERT_GAME_MINUTES * FRAMES_PER_GAME_MINUTE

    def stalled(self, frame):
        """Must change nothing: the web status thread asks too."""
        return bool(self.game_frames) and self.frame is not None and self.counted(frame) >= self.game_frames

    def check(self, frame, now):
        """Return the quiet minutes when an alert is due, otherwise None."""
        quiet = self.quiet(frame, now)
        if (not self.stalled(frame) or now - self.since < self.real_seconds
                or self.alerted is not None and now - self.alerted < self.repeat_seconds):
            return None
        self.alerted = now
        return quiet

    def capture_due(self, frame):
        """True once for each quiet stretch past the limit. Call it after ``check``, which starts the clocks."""
        if not self.stalled(frame) or self.captured == self.frame:
            return False
        self.captured = self.frame
        return True

    def try_due(self, frame):
        """The next try of a captured quiet stretch, or 0 when none is due. Each is due once a stretch, and
        the capture's own reload is IN_PLACE. Call it after ``capture_due``."""
        if self.frame is None or self.captured != self.frame:
            return 0
        last = self.tried[1] if self.tried and self.tried[0] == self.frame else IN_PLACE
        if last >= HOLD or self.counted(frame) < (last + 1) * self.game_frames:
            return 0
        self.tried = [self.frame, last + 1]
        return last + 1

    def waits(self, frame, named):
        """Whether a Gen II wait stays out of the quiet stretch. ``named`` is the clock wait it names or None.

        An unnamed one, such as a finished adventure's patrol, always does, since only a trade or a return
        ends it. A named one does for WAIT_FRAMES from its first check since the last progress."""
        if not named:
            return True
        if self.waited is None:
            self.waited = frame
        return frame - self.waited <= WAIT_FRAMES


def quiet_sources(store):
    """(exempt, settled) for a StallWatch. Live and offline runs share them, so a stretch is as quiet offline as live."""
    from . import progress_events
    return lambda: progress_events.exempt(store()), lambda frame: progress_events.settled(store(), frame)


def worker_watch(store, saved=None):
    from . import config
    return StallWatch(config.STALL_ALERT_GAME_MINUTES, config.STALL_ALERT_REAL_MINUTES,
                      config.STALL_ALERT_REPEAT_HOURS, *quiet_sources(lambda: store)).restore(saved)


# A Gen II collection field, so a rung's build that was undone or not picked counts nothing.
RUNS_ENDED = 'runs_ended'


def ended(policy):
    policy.collection[RUNS_ENDED] = policy.collection.get(RUNS_ENDED, 0) + 1


def runs_ended(policy):
    """The goal runs ``policy`` finished or won so far, never those given up or set aside. A load gives back
    the save's count, so it never rises by a load."""
    collection = getattr(policy, 'collection', None)
    director = getattr(collection, 'director', None)
    if director is not None:
        return sum(director.completed.values())
    return collection.get(RUNS_ENDED, 0) if isinstance(collection, dict) else 0


def run_ended(watch, policy):
    """Whether ``policy`` ended a goal run normally since ``watch`` last asked, which restarts the quiet
    stretch. The first ask after a worker starts only takes the count."""
    count = runs_ended(policy)
    seen, watch.runs_seen = getattr(watch, 'runs_seen', None), count
    return seen is not None and count > seen


def raced(host, rows):
    """``rows`` as a list, after restarting ``host``'s quiet stretch if they reach a Marathon checkpoint.

    Pass the rows policies.marathon.written leaves, so a checkpoint reached again after a reload counts nothing."""
    rows = list(rows)
    stall = getattr(host, 'stall', None)
    if stall is not None and any(isinstance(row, dict) and row.get('progress') == 'checkpoint' for row in rows):
        stall.progress(host.play_clock.frames, time.time())
    return rows


def held(snapshot):
    """Pokémon in the party, every box and the Day Care."""
    return (len(snapshot.party) + (sum(snapshot.box_counts) if snapshot.box_counts else len(snapshot.boxed_pokemon))
            + (getattr(snapshot, 'daycare', None) is not None))


def collected(previous, snapshot, rarity, demand):
    """The Pokémon a Gen II run caught as a better copy, or caught or evolved for a linked adventure, since
    ``previous``. A finished run spends its play on these. Other catches are churn.

    A better copy is at least RARITY_STEP times rarer than the rarest of its species held before, as in
    pcvalue.verdict. A copy for a linked adventure is one more of a species in ``demand`` while the PC held
    fewer than its own one and one for each adventure that misses it. Only a species and pokemon_key not
    held before counts, so a box read twice in one look adds nothing.
    """
    if previous is None or not (previous.valid and previous.started and snapshot.valid and snapshot.started):
        return []
    from collections import Counter
    from .pcvalue import RARITY_STEP
    from .runtime.ledger import pokemon_key as key

    # A catch adds a Pokémon. An evolution keeps the count.
    if len(snapshot.party) + len(snapshot.stored) <= len(previous.party) + len(previous.stored):
        return evolved_for_peer(previous, snapshot, demand)
    before = [mon for mon in (*previous.party, *previous.stored) if not mon.egg]
    known = {(mon.species, key(mon)) for mon in before}
    new = [mon for mon in (*snapshot.party, *snapshot.stored)
           if not mon.egg and (mon.species, key(mon)) not in known]
    if not new:
        return []
    species = {mon.species for mon in new}
    counts, best = Counter(), {}
    for mon in before:
        counts[mon.species] += 1
        if mon.species in species:
            best[mon.species] = min(rarity(mon), best.get(mon.species, 1.0))
    return [mon for mon in new if demand.get(mon.species) and counts[mon.species] < demand[mon.species] + 1
            or mon.species in best and rarity(mon) * RARITY_STEP <= best[mon.species]]


def evolved_for_peer(previous, snapshot, demand):
    """The party Pokémon that evolved since ``previous`` into a species in ``demand``, can travel to a linked
    adventure (training.could_travel) and found no copy held before that could.

    An evolution keeps the party slot and runtime.ledger.pokemon_key.
    """
    if not demand:
        return []
    from .runtime.ledger import pokemon_key
    evolved = [after for before, after in zip(previous.party, snapshot.party)
               if after.species != before.species and demand.get(after.species) and not after.egg and not before.egg
               and pokemon_key(before) == pokemon_key(after)]
    if not evolved:
        return []
    from .gen2.training import could_travel
    return [mon for mon in evolved if could_travel(mon) and not any(
        could_travel(old) for old in (*previous.party, *previous.stored) if old.species == mon.species and not old.egg)]


# Losses to one boss within LOSS_GAME_MINUTES that make a loss loop (LossLoop).
LOSS_LIMIT = 6
LOSS_GAME_MINUTES = 120


class LossLoop:
    """Notice a run that keeps losing to the same boss, whatever levels it gains in between.

    A boss is named by planning/league.boss_key, so every League room is one boss. Frames are PlayClock
    frames. ``reason`` holds the last loop found, but nothing acts on it while the progress model stays in
    shadow."""

    def __init__(self, saved=None, limit=LOSS_LIMIT, game_minutes=LOSS_GAME_MINUTES):
        self.limit, self.frames = limit, game_minutes * FRAMES_PER_GAME_MINUTE
        self.losses = {str(key): [int(at) for at in frames] for key, frames in (saved or {}).items()}
        self.reason = None

    def note(self, boss, frame):
        """Returns the reason when this loss makes a loop, which starts the boss's count again, else None."""
        kept = [at for at in self.losses.get(boss, ()) if frame - at <= self.frames] + [frame]
        if len(kept) < self.limit:
            self.losses[boss] = kept
            return None
        self.losses.pop(boss, None)
        self.reason = (f'Lost to {boss} {len(kept)} times in '
                       f'{(frame - kept[0]) // FRAMES_PER_GAME_MINUTE} game minutes.')
        log.warning('Loss loop, in shadow: %s', self.reason)
        return self.reason

    def state_dict(self):
        return {key: list(frames) for key, frames in self.losses.items()}


# Events a gift and release loop cannot fake.
REAL_PROGRESS = ('badge', 'catch', 'event_return', 'evolve', 'hatch', 'champion', 'trainer', 'level', 'map')
# Times the same Pokémon is received and released.
LOOP_LIMIT = 6
LOOP_EVENTS = 400
# Half a game minute.
SCAN_FRAMES = 1800
# How far back a progress entry is compared after a reload, whose replay journals the same entries again.
REPLAY_EVENTS = 2000
# Gen II names the species, Gen I the nickname and then the species in brackets.
_RECEIVED = re.compile(r'^Received (?:[^(]+ \()?(.+?)\)? (?:from|for) ')
_RELEASED = re.compile(r'^Said goodbye to a spare (.+?)(?: Lv \d+)?$')
# A return caught or a gift completed. "Has returned" and "available" only open the next visit.
_RETURNED = re.compile(r'^(?:Caught the returning (.+)|Completed (?:the )?(.+?)(?: gift| exchange)?)$')


def species_key(name):
    """Gen I gifts say MR_MIME or NIDORAN_F, releases Mr. Mime or Nidoran♀."""
    return re.sub(r"[\s.'’_]", '', name.casefold().replace('♀', 'f').replace('♂', 'm'))


class LoopGuard:
    """Notice a run that receives and releases the same gift over and over since its last real progress.

    The run then asks for help, and gifts and reloading stop until it makes real progress again.
    ``clock`` counts PlayClock frames, so a scan falls at the same point of a replay at any pace.
    ``replaying`` says the run has reloaded since its last new high, so a repeated entry is the replay.
    Only the emulator thread may scan. The web status thread reads ``reason``.
    """

    def __init__(self, clock, limit=LOOP_LIMIT, every=SCAN_FRAMES, replaying=lambda: False):
        self.limit, self.every, self.clock, self.replaying = limit, every, clock, replaying
        self.since, self.scanned, self.returned = None, None, {}
        self.reason, self.checked = None, None
        # The last real progress from before a boss attempt under way.
        self.held = None
        # A loop reason without a capture yet (take_trip).
        self.tripped = None
        self.lock = threading.Lock()

    def hold(self, store):
        with self.lock:
            with store.reading() as db:
                self._advance(db)
            self.held = self.since

    def settle(self):
        with self.lock:
            self.held = None

    def lost(self, store):
        """Scan past the lost attempt's entries and put ``since`` back to where it stood before it."""
        with self.lock:
            if self.held is None:
                return
            with store.reading() as db:
                self._advance(db)
            self.since, self.held, self.checked = self.held, None, None

    def looping(self, store):
        """Why the run is in a loop, or None. A clock that went back, as on a new game, scans again at once."""
        with self.lock:
            now = self.clock()
            if self.checked is not None and 0 <= now - self.checked < self.every:
                return self.reason
            self.checked = now
            with store.reading() as db:
                self._advance(db)
                rows = journal.turnover(db, self.since or 0, LOOP_EVENTS)
            received, released, names = {}, {}, {}
            for kind, title in rows:
                match = (_RECEIVED if kind == 'obtain' else _RELEASED).match(title)
                if match:
                    key = species_key(match.group(1))
                    counts = received if kind == 'obtain' else released
                    counts[key] = counts.get(key, 0) + 1
                    if kind == 'release':
                        names[key] = match.group(1)
            reason = None
            churn = max(((min(count, received.get(key, 0)), key) for key, count in released.items()), default=(0, ''))
            if churn[0] >= self.limit:
                reason = f'It received and released {names[churn[1]]} {churn[0]} times without other progress'
            if reason and reason != self.reason:
                log.error('Loop guard: %s', reason)
                self.tripped = reason
            self.reason = reason
            return reason

    def take_trip(self):
        """The reason of a loop noticed since the last call, or None, so each loop keeps one capture."""
        with self.lock:
            tripped, self.tripped = self.tripped, None
            return tripped

    def _advance(self, db):
        """Move ``since`` to the newest real progress entry. A caught return or completed gift counts only
        once it has been kept for a check, since the PC may release it straight away."""
        kinds = (*REAL_PROGRESS, 'release')
        if self.scanned is None:
            self.since, self.scanned = journal.marked(db, kinds)
            self.since, self.scanned = self.since or 0, self.scanned or 0
            return
        fresh = journal.marked_after(db, self.scanned, kinds)
        now = self.clock()
        for row_id, kind, title in fresh:
            self.scanned = row_id
            if kind == 'release':
                match = _RELEASED.match(title)
                if match:
                    self.returned.pop(species_key(match.group(1)), None)
                continue
            if self.replaying() and journal.repeats(db, row_id - REPLAY_EVENTS, row_id - 1, kind, title):
                continue
            if kind == 'event_return':
                match = _RETURNED.match(title)
                if match:
                    self.returned[species_key(match.group(1) or match.group(2))] = (row_id, now)
                continue
            self.since = row_id
        for key, (row_id, seen) in list(self.returned.items()):
            if now - seen >= self.every:
                del self.returned[key]
                self.since = max(self.since, row_id)
