"""Notice a run that keeps playing without achieving anything."""
from __future__ import annotations

import logging
import re
import threading
import time

from .state import journal

log = logging.getLogger(__name__)

FRAMES_PER_GAME_MINUTE = 3600
# The game minutes without an achievement that the replay gate's stall watch counts as a stall. The
# collection's comeback hunt ends inside it (collection.comeback_bound).
GATE_QUIET = 20
# The first autosave after progress, kept under this name so a capture can start from before the stall.
BEFORE_STALL_CHECKPOINT = 'before-stall.state'
# The journal kinds a Red, Blue or Yellow scenario report lists as achievements. A managed trade is
# arranged by the coordinator, so it says nothing about the run's own progress.
PROGRESS_EVENTS = ('badge', 'catch', 'evolve', 'obtain', 'champion', 'item', 'trainer', 'level', 'map')
# Red, Blue and Yellow also restart the stall clock when the run holds more Pokémon, so a long hunt
# that catches species the Pokédex already has is not a stall. A held rise is churn (goal-system.md
# section 4), and the hunt's encounter rate is what should tell a healthy hunt apart. This setting goes
# when that rate leaves shadow, in the switch to net rows. Gold, Silver and Crystal never count it.
GEN1_HELD_RISE = True
# The library watchdog's no_progress alert line, an hour of quiet as it always was. The watchdog reads the
# worker's quiet time in its status against it and keeps no clock of its own.
ALERT_GAME_MINUTES = 60
# The store key a worker keeps its StallWatch under, beside the PlayClock it counts on (StallWatch.state_dict).
KEY = 'stall-watch-v1'
# The tries of a quiet stretch, one stall limit apart (StallWatch.try_due): the game saved and loaded back in
# place, then the save kept from before the stall, then a hold that asks the owner for help.
IN_PLACE, BEFORE_STALL, HOLD = 1, 2, 3
# The longest a named Gold, Silver or Crystal clock wait stays out of the quiet stretch (StallWatch.waits): a game
# week, since the longest gate the cartridge clock has is a weekday.
WAIT_FRAMES = 7 * 24 * 60 * FRAMES_PER_GAME_MINUTE


class StallWatch:
    """Game time decides a stall, so pace does not matter. Real time only paces the alert and its
    repeat, so Max pace does not send one every few minutes.

    The frames are PlayClock frames, which a reload never takes back. A reload is not progress, so the
    quiet stretch goes on through every reload that tries to escape it.

    A frame a healthy hunt spent from its budget is no quiet (PlayClock.exempt, invariants.spare), so the
    stretch counts the frames played since the last progress less those. ``exempt`` reads that count now,
    or is None where no hunt is spared, as in Gold, Silver and Crystal. The watchdog's alert comes at
    ALERT_GAME_MINUTES of quiet and the stall at ``game_minutes`` (docs/design/progress-and-recovery.md
    section 4.3.1). Every read counts up to the frame ``settled`` gives (progress_events.settled), so no
    frame a decision still to come can spare is counted, or the frame itself where ``settled`` is None."""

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
        # The clocks from before a boss attempt under way, which a loss to the boss puts back.
        self.held = None
        # The start frame of the quiet stretch that already has a capture.
        self.captured = None
        # The start frame of the quiet stretch and the last try it had (try_due), or None.
        self.tried = None
        # The frame of the first check of a named clock wait since the last progress (waits), or None.
        self.waited = None

    # What a worker restart keeps (state_dict): each is a PlayClock frame or count, a time.time() or a flag,
    # none of which a restart takes back. The PlayClock is kept in the same write.
    KEPT = ('frame', 'since', 'alerted', 'fresh', 'captured', 'held', 'base', 'tried', 'waited')

    def state_dict(self):
        return {name: getattr(self, name) for name in self.KEPT}

    def restore(self, saved):
        """Go on with the quiet stretch a worker restart left (state_dict). The watchdog reads the quiet
        minutes from the worker's status and keeps no window of its own, so a worker that started the
        stretch again at each restart, more often than the alert line, never alerted. Nothing kept starts
        the stretch at the first check, as before. A boss hold of any shape but the four clocks ``attempt``
        holds is dropped, so a loss after the restart puts back nothing."""
        if isinstance(saved, dict):
            for name in self.KEPT:
                if name in saved:
                    setattr(self, name, saved[name])
            held = self.held
            self.held = tuple(held) if isinstance(held, (list, tuple)) and len(held) == 4 else None
        return self

    def spent(self):
        """The exempt frames now (PlayClock.exempt), 0 where no hunt is spared."""
        return self.exempt() if self.exempt is not None else 0

    def progress(self, frame, now):
        self.frame, self.since, self.alerted, self.fresh, self.captured = frame, now, None, True, None
        self.base, self.waited = self.spent(), None

    def counted(self, frame):
        """Frames of quiet at ``frame``: played since the last progress up to the settled frame, less those a
        healthy hunt spent from its budget since. 0 before the stretch begins. It changes nothing."""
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
        """End a boss attempt that did not black out, so the progress it made stands."""
        self.held = None

    def lost(self):
        """Put back the clocks from before a boss attempt that blacked out, so its progress does not count."""
        if self.held is not None:
            self.frame, self.since, self.alerted, self.base = self.held
            self.held = None

    def quiet(self, frame, now):
        """Game minutes of quiet and real minutes since the last progress, starting the clocks on first use."""
        if self.frame is None:
            self.frame, self.since, self.alerted, self.base = frame, now, None, self.spent()
        return self.counted(frame) // FRAMES_PER_GAME_MINUTE, int(now - self.since) // 60

    def game_minutes(self, frame):
        """Game minutes of quiet, for the status page. Like ``stalled`` it changes nothing."""
        return self.counted(frame) // FRAMES_PER_GAME_MINUTE

    def alerting(self, frame):
        """Whether the quiet stretch has reached the watchdog's no_progress line. It changes nothing."""
        return self.frame is not None and self.counted(frame) >= ALERT_GAME_MINUTES * FRAMES_PER_GAME_MINUTE

    def stalled(self, frame):
        """Whether the quiet stretch has passed the stall limit.

        It changes nothing, so the web status thread can ask at any time without moving the clocks
        the emulator thread keeps.
        """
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
        """True once for each quiet stretch past the game-minute limit, so its capture never waits
        for the real-minute pacing of the alert. Call it after ``check``, which starts the clocks."""
        if not self.stalled(frame) or self.captured == self.frame:
            return False
        self.captured = self.frame
        return True

    def try_due(self, frame):
        """The next try of a quiet stretch past its capture, or 0 when none is due. The capture's reload in
        place is try 1 (IN_PLACE). One stall limit later comes BEFORE_STALL, and one more limit later HOLD.
        Each is due once a stretch. Call it after ``capture_due``."""
        if self.frame is None or self.captured != self.frame:
            return 0
        last = self.tried[1] if self.tried and self.tried[0] == self.frame else IN_PLACE
        if last >= HOLD or self.counted(frame) < (last + 1) * self.game_frames:
            return 0
        self.tried = [self.frame, last + 1]
        return last + 1

    def waits(self, frame, named):
        """Whether a Gold, Silver or Crystal wait at ``frame`` stays out of the quiet stretch, with ``named`` the clock
        wait it names or None. A wait that names none, as a finished adventure's patrol, always does, since only a trade
        or a return ends it. A named clock wait does for WAIT_FRAMES from its first check since the last progress."""
        if not named:
            return True
        if self.waited is None:
            self.waited = frame
        return frame - self.waited <= WAIT_FRAMES


def quiet_sources(store):
    """The exempt and settled sources of a StallWatch, read from the store ``store()`` gives at each read: the
    frames a healthy hunt spent from its budget and the frame a quiet threshold reads up to
    (progress_events.exempt and settled). A worker and an offline run, the gate, the stage ladder and a
    scenario, all read these two, so a stretch is as quiet offline as live."""
    from . import progress_events
    return lambda: progress_events.exempt(store()), lambda frame: progress_events.settled(store(), frame)


def worker_watch(store, saved=None):
    """A worker's StallWatch on the configured lines, reading its quiet from ``store`` (quiet_sources) and
    going on with the quiet stretch ``saved``, which a new game leaves None."""
    from . import config
    return StallWatch(config.STALL_ALERT_GAME_MINUTES, config.STALL_ALERT_REAL_MINUTES,
                      config.STALL_ALERT_REPEAT_HOURS, *quiet_sources(lambda: store)).restore(saved)


# The Gold, Silver and Crystal collection field that counts the goal runs ended normally (ended). It is a
# collection field so a rung's build that was asked and undone, or not picked, counts nothing.
RUNS_ENDED = 'runs_ended'


def ended(policy):
    """Count a Gold, Silver or Crystal goal run that just ended normally (runs_ended)."""
    policy.collection[RUNS_ENDED] = policy.collection.get(RUNS_ENDED, 0) + 1


def runs_ended(policy):
    """The goal runs ``policy`` ended normally so far, by finishing or winning: never idle, given up or set
    aside. Red, Blue and Yellow count the projects their director recorded as completed, Gold, Silver and
    Crystal the ends their goals counted (ended). A load gives back the save's count, so it never rises
    by a load."""
    collection = getattr(policy, 'collection', None)
    director = getattr(collection, 'director', None)
    if director is not None:
        return sum(director.completed.values())
    return collection.get(RUNS_ENDED, 0) if isinstance(collection, dict) else 0


def run_ended(watch, policy):
    """Whether ``policy`` ended a goal run normally since ``watch`` last asked, a sign of life that restarts
    the quiet stretch whatever the run's kind. A filler that never ends a run still stalls. The first ask
    after a worker starts only takes the count."""
    count = runs_ended(policy)
    seen, watch.runs_seen = getattr(watch, 'runs_seen', None), count
    return seen is not None and count > seen


def raced(host, rows):
    """``rows``, a host's queue of journal entries and progress rows, as a list, after restarting ``host``'s
    quiet stretch if they reach a Marathon checkpoint (progress_events.checkpoints).

    Each checkpoint is new and the race is bounded, so one reached is progress, as the progress ledger
    already reads it (runtime/ledger.py). A Silver race's leg of 27 game minutes after a long shiny session
    reached the no_progress line between two checkpoints (Dec 15). Pass the rows policies.marathon.written
    leaves, so a checkpoint a reload to a save taken during the race writes again counts nothing, and a race
    stuck between two checkpoints still stalls."""
    rows = list(rows)
    stall = getattr(host, 'stall', None)
    if stall is not None and any(isinstance(row, dict) and row.get('progress') == 'checkpoint' for row in rows):
        stall.progress(host.play_clock.frames, time.time())
    return rows


def held(snapshot):
    """Pokémon in the party, every box and the Day Care. A catch of a species already registered is still
    progress. Leaving a copy at the Day Care or taking it back changes nothing held."""
    return (len(snapshot.party) + (sum(snapshot.box_counts) if snapshot.box_counts else len(snapshot.boxed_pokemon))
            + (getattr(snapshot, 'daycare', None) is not None))


def collected(previous, snapshot, rarity, demand):
    """The Pokémon a Gold, Silver or Crystal run caught as a better copy, caught for a linked adventure
    or evolved for one (evolved_for_peer) since the ``previous`` snapshot. Achievements.credit takes
    those it never credited, so a load from before one and the same Pokémon again counts once.

    A finished run with every entry and a level 100 team spends its play on these, and none is a new
    best (Supervisor.progressed), so the stall alert fired every hour between League wins while the
    run caught, hatched and traded. Other catches are churn and count nothing, as GEN1_HELD_RISE
    counts no catch in these games. A hatch is the Supervisor's own, once per egg (runtime.achievement),
    so a load back to the egg and the same hatch again counts nothing.

    A better copy is better as the PC counts it (pcvalue.verdict): at least RARITY_STEP times rarer
    than the rarest copy of its species held before. A species with no copy held before has no copy to
    beat, and a new Pokédex entry is a new best. ``rarity`` gives a Pokémon's rarity. A copy for a
    linked adventure is one more of a species in ``demand`` while the PC held fewer than its own
    one and one for each adventure that misses it. A copy counts only by a species and a Pokémon
    (runtime.ledger.pokemon_key) not held before, so a box read twice in one look adds nothing.
    """
    if previous is None or not (previous.valid and previous.started and snapshot.valid and snapshot.started):
        return []
    from collections import Counter
    from .pcvalue import RARITY_STEP
    from .runtime.ledger import pokemon_key as key

    # A catch adds a Pokémon, so most looks end here. An evolution keeps the count.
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
    """The party Pokémon that evolved since ``previous`` into a species in ``demand``, could travel to a
    linked adventure (training.could_travel) and found no copy of that species held before that could.

    An evolution keeps the held count, so the catch rules never see it. A Crystal run past the League
    whose stones went only to spare copies for its peers counted none of them, and the gate stopped it
    as stalled after 20 game minutes. A second copy of a species that could already travel gives a
    peer nothing, and nor does a veteran, which automatic trading keeps. With stones for any copy, the
    same run evolved a level 100 Pikachu, and Nidorino and Poliwhirl twice each. An evolution keeps
    the party slot and runtime.ledger.pokemon_key.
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
    """Notice a run that keeps losing to the same boss, in either generation.

    Silver blacked out in the League eight times in under three hours of play while its ace gained a
    level or two between losses. Each gain a progress row counts cuts the quiet stretch short.
    LOSS_LIMIT losses to one boss within LOSS_GAME_MINUTES game minutes are a stall whatever else the
    run gained. A boss is named by the key its losses are kept under (planning/league.boss_key), so
    every League room is one boss. The frames are PlayClock frames, which a reload never takes back.

    The limit and the window were picked on the second soak's stores, the same data the progress
    bar replays. The supervisor keeps one (Supervisor.lost) and ``reason`` holds the last loop it
    found. The loop under way stays in ``found`` with every loss since, and the status sends it to the
    watchdog, which alerts. It reloads nothing, since a reload cannot make the team stronger."""

    def __init__(self, saved=None, limit=LOSS_LIMIT, game_minutes=LOSS_GAME_MINUTES, found=None):
        self.limit, self.frames = limit, game_minutes * FRAMES_PER_GAME_MINUTE
        self.losses = {str(key): [int(at) for at in frames] for key, frames in (saved or {}).items()}
        self.reason = None
        # The loop under way: its boss, its losses, and the frames of the first and the last one.
        self.found = dict(found) if found else None

    def note(self, boss, frame):
        """Count a loss to ``boss`` at PlayClock ``frame``. Returns the reason when it makes a loop,
        which starts the count for that boss again, else None."""
        running = self.losing(frame) is not None and self.found['boss'] == boss
        if running:
            self.found = {**self.found, 'losses': self.found['losses'] + 1, 'last': frame}
        kept = [at for at in self.losses.get(boss, ()) if frame - at <= self.frames] + [frame]
        if len(kept) < self.limit:
            self.losses[boss] = kept
            return None
        self.losses.pop(boss, None)
        self.reason = (f'Lost to {boss} {len(kept)} times in '
                       f'{(frame - kept[0]) // FRAMES_PER_GAME_MINUTE} game minutes.')
        if not running:
            self.found = {'boss': boss, 'losses': len(kept), 'first': kept[0], 'last': frame}
        log.warning('Loss loop: %s', self.reason)
        return self.reason

    def losing(self, frame):
        """The loop under way at PlayClock ``frame``, as its boss, its losses and the game minutes from the
        first to the last, or None. It ends once the window passes with no other loss to that boss."""
        found = self.found
        if found is None or frame is None or frame - found['last'] > self.frames:
            return None
        return {'boss': found['boss'], 'losses': found['losses'],
                'game_minutes': (found['last'] - found['first']) // FRAMES_PER_GAME_MINUTE}

    def won(self, reasons, boss):
        """End the loop under way and forget the losses to the boss beaten, when ``reasons``
        (Supervisor.progressed) hold a badge or a League win. ``boss`` is the attempt under way, which the
        League's has left by its Hall of Fame. Returns whether anything changed."""
        if not {'badges', 'wins'} & set(reasons):
            return False
        found, self.found = self.found, None
        return self.losses.pop('league' if 'wins' in reasons else boss, None) is not None or found is not None

    def state_dict(self):
        return {key: list(frames) for key, frames in self.losses.items()}


# Events a gift and release loop cannot fake. A received gift, an item and a release are left out.
REAL_PROGRESS = ('badge', 'catch', 'event_return', 'evolve', 'hatch', 'champion', 'trainer', 'level', 'map')
# Repeats that count as a loop: the same Pokémon received and released.
LOOP_LIMIT = 6
LOOP_EVENTS = 400
# The loop guard reads the journal at most once in this many game frames, half a game minute.
SCAN_FRAMES = 1800
# How far back a progress entry is compared after a reload. A reload rewinds the run, and the replay
# journals the same maps, trainers and levels again, which is not progress.
REPLAY_EVENTS = 2000
# Gen II names the species, Gen I the nickname and then the species in brackets.
_RECEIVED = re.compile(r'^Received (?:[^(]+ \()?(.+?)\)? (?:from|for) ')
_RELEASED = re.compile(r'^Said goodbye to a spare (.+?)(?: Lv \d+)?$')
# A return caught or a gift completed. "Has returned" and "available" only open the next visit.
_RETURNED = re.compile(r'^(?:Caught the returning (.+)|Completed (?:the )?(.+?)(?: gift| exchange)?)$')


def species_key(name):
    """One key per species for both spellings: Gen I gifts say SQUIRTLE, MR_MIME or NIDORAN_F, releases
    Squirtle, Mr. Mime or Nidoran♀."""
    return re.sub(r"[\s.'’_]", '', name.casefold().replace('♀', 'f').replace('♂', 'm'))


class LoopGuard:
    """Notice a run caught repeating itself since its last real progress, in either generation.

    Live, a League gift went in and the same starter came out at every PC visit, hundreds of times,
    and each gift counted as progress, so neither the reload limit nor the stall alert ever fired.
    Once the same gift and release repeats LOOP_LIMIT times, the run asks for help, gifts stop and
    reloading stops, until it makes real progress again. The reload ladder counts reloads itself.

    ``clock`` counts game frames, PlayClock frames in both emulators, so a scan falls at the same
    point of a replay at any pace. ``replaying`` says the run has reloaded since its last new high,
    so a journal entry that repeats a recent one is the replay. Only the emulator thread scans. The
    web status thread reads ``reason``, so when it asks cannot move a scan. The state is still
    behind a lock.
    """

    def __init__(self, clock, limit=LOOP_LIMIT, every=SCAN_FRAMES, replaying=lambda: False):
        self.limit, self.every, self.clock, self.replaying = limit, every, clock, replaying
        self.since, self.scanned, self.returned = None, None, {}
        self.reason, self.checked = None, None
        # The last real progress from before a boss attempt under way.
        self.held = None
        # A new loop reason that the emulator has not kept a capture of yet (take_trip).
        self.tripped = None
        self.lock = threading.Lock()

    def hold(self, store):
        """Note where real progress stood as a boss attempt starts (Supervisor.watch_boss)."""
        with self.lock:
            with store.reading() as db:
                self._advance(db)
            self.held = self.since

    def settle(self):
        """Keep the progress of a boss attempt that ended without a blackout."""
        with self.lock:
            self.held = None

    def lost(self, store):
        """Drop the progress of a boss attempt that was lost. Its entries are scanned past, and
        ``since`` goes back to where it stood when it started."""
        with self.lock:
            if self.held is None:
                return
            with store.reading() as db:
                self._advance(db)
            self.since, self.held, self.checked = self.held, None, None

    def looping(self, store):
        """Why the run is in a loop, or None. Reads the journal at most once every ``every`` frames.

        A clock that went back, as on a new game, scans again at once.
        """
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
        """The reason of a loop noticed since the last call, or None, so each new loop keeps one capture.
        A loop noticed by a reward check waits here for the emulator's next guard check."""
        with self.lock:
            tripped, self.tripped = self.tripped, None
            return tripped

    def _advance(self, db):
        """Move ``since`` to the newest real progress entry. Only entries after the last scan are read,
        and after a reload one that repeats a recent entry is the replay, not progress.

        A caught return or completed gift counts once it has been kept for a check, so one the PC
        releases straight away, as Sudowoodo was 11 seconds after its return, is not progress.
        """
        kinds = (*REAL_PROGRESS, 'release')
        if self.scanned is None:
            # A release already in the journal is scanned past, but only real progress moves ``since``.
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
