"""Notice a run that keeps playing without achieving anything."""
from __future__ import annotations

import logging
import re
import threading

from .state import journal

log = logging.getLogger(__name__)

FRAMES_PER_GAME_MINUTE = 3600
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


class StallWatch:
    """Game time decides a stall, so pace does not matter. Real time only paces the alert and its
    repeat, so Max pace does not send one every few minutes.

    The frames are PlayClock frames, which a reload never takes back. A reload is not progress, so the
    quiet stretch goes on through every reload that tries to escape it.

    Every caller keeps its quiet window here: the live run, the gate, a scenario replay, the stage
    ladder and find_stalls. A boss loss gives back what the attempt achieved and starts the window
    again, once per achievement (``lost``, docs/design/achievement-credit.md section 9)."""

    def __init__(self, game_minutes=120, real_minutes=15, repeat_hours=6):
        self.game_frames = game_minutes * FRAMES_PER_GAME_MINUTE
        self.real_seconds = real_minutes * 60
        self.repeat_seconds = repeat_hours * 3600
        self.frame = self.since = self.alerted = None
        # True until the next autosave, which is then the save to keep from before any stall.
        self.fresh = True
        # The clocks from before a boss attempt under way, which a loss to the boss puts back.
        self.held = None
        # The start frame of the quiet stretch that already has a capture.
        self.captured = None
        # Whether the window started with an achievement, which one boss loss may spend to start it again.
        self.earned = True
        # The loss loop (LossLoop) that ended the window, until the next achievement.
        self.looped = None

    def progress(self, frame, now):
        self.frame, self.since, self.alerted, self.fresh, self.captured = frame, now, None, True, None
        self.earned, self.looped = True, None

    def attempt(self):
        """Start holding the clocks for a boss attempt. True when this starts a new attempt."""
        if self.held is not None:
            return False
        self.held = (self.frame, self.since, self.alerted, self.earned, self.looped)
        return True

    def settle(self):
        """End a boss attempt that did not black out, so the progress it made stands."""
        self.held = None

    def lost(self, frame=None, now=None, loop=None):
        """Put back the clocks from before a boss attempt that blacked out, so its progress does not count.

        A League run takes about 25 game minutes, longer than the gate's quiet window, so a loss at
        ``frame`` also starts the window again there, without an achievement. A second loss with
        nothing achieved between keeps the window it found, so it trips. ``loop`` is the loss loop
        this loss made (LossLoop.note), which ends the window at once. A caller that passes no frame
        only gets the clocks back."""
        if self.held is None:
            return
        self.frame, self.since, self.alerted, self.earned, self.looped = self.held
        self.held = None
        if loop:
            self.looped = loop
        elif self.earned and frame is not None:
            self.frame, self.since, self.alerted, self.fresh, self.captured = frame, now, None, True, None
            self.earned = False

    def quiet_reason(self, frame, frames):
        """Why the window of ``frames`` game frames ending at ``frame`` is a stall, or None. It changes nothing."""
        if self.looped:
            return self.looped
        if frame is not None and self.frame is not None and frame - self.frame >= frames:
            return f'nothing achieved for {frames // FRAMES_PER_GAME_MINUTE} game minutes'
        return None

    def quiet(self, frame, now):
        """Game minutes and real minutes since the last progress, starting the clocks on first use."""
        if self.frame is None:
            self.frame, self.since, self.alerted = frame, now, None
        return max(0, frame - self.frame) // FRAMES_PER_GAME_MINUTE, int(now - self.since) // 60

    def game_minutes(self, frame):
        """Game minutes since the last progress, for the status page. Like ``stalled`` it changes nothing."""
        if frame is None or self.frame is None:
            return 0
        return max(0, frame - self.frame) // FRAMES_PER_GAME_MINUTE

    def stalled(self, frame):
        """Whether the game clock has passed the stall limit since the last progress.

        It changes nothing, so the web status thread can ask at any time without moving the clocks
        the emulator thread keeps.
        """
        return bool(self.game_frames) and self.quiet_reason(frame, self.game_frames) is not None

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


def held(snapshot):
    """Pokémon in the party, every box and the Day Care. A catch of a species already registered is still
    progress. Leaving a copy at the Day Care or taking it back changes nothing held."""
    return (len(snapshot.party) + (sum(snapshot.box_counts) if snapshot.box_counts else len(snapshot.boxed_pokemon))
            + (getattr(snapshot, 'daycare', None) is not None))


def collected(previous, snapshot, rarity, demand):
    """True when a Gold, Silver or Crystal run hatched an egg, caught a better copy, caught a copy
    for a linked adventure or evolved one for it (evolved_for_peer) since the ``previous`` snapshot.

    A finished run with every entry and a level 100 team spends its play on these, and none is a new
    best (Supervisor.progressed), so the stall alert fired every hour between League wins while the
    run caught, hatched and traded. Other catches are churn and count nothing, as GEN1_HELD_RISE
    counts no catch in these games.

    A better copy is better as the PC counts it (pcvalue.verdict): at least RARITY_STEP times rarer
    than the rarest copy of its species held before. A species with no copy held before has no copy to
    beat, and a new Pokédex entry is a new best. ``rarity`` gives a Pokémon's rarity. A copy for a
    linked adventure is one more of a species in ``demand`` while the PC held fewer than its own
    one and one for each adventure that misses it. A copy counts only by a species and a Pokémon
    (runtime.ledger.pokemon_key) not held before, so a box read twice in one look adds nothing.
    """
    if previous is None or not (previous.valid and previous.started and snapshot.valid and snapshot.started):
        return False
    from collections import Counter
    from .pcvalue import RARITY_STEP
    from .runtime.ledger import pokemon_key as key

    # The egg keeps its species, trainer and DVs when it hatches.
    hatched = {key(mon) for mon in previous.party if mon.egg} & {key(mon) for mon in snapshot.party if not mon.egg}
    before = [mon for mon in (*previous.party, *previous.stored) if not mon.egg] if hatched else None
    if hatched and hatched - {key(mon) for mon in before}:
        return True
    # A catch adds a Pokémon, so most looks end here. An evolution keeps the count.
    if len(snapshot.party) + len(snapshot.stored) <= len(previous.party) + len(previous.stored):
        return evolved_for_peer(previous, snapshot, demand)
    before = before or [mon for mon in (*previous.party, *previous.stored) if not mon.egg]
    known = {(mon.species, key(mon)) for mon in before}
    new = [mon for mon in (*snapshot.party, *snapshot.stored)
           if not mon.egg and (mon.species, key(mon)) not in known]
    if not new:
        return False
    species = {mon.species for mon in new}
    counts, best = Counter(), {}
    for mon in before:
        counts[mon.species] += 1
        if mon.species in species:
            best[mon.species] = min(rarity(mon), best.get(mon.species, 1.0))
    return any(demand.get(mon.species) and counts[mon.species] < demand[mon.species] + 1
               or mon.species in best and rarity(mon) * RARITY_STEP <= best[mon.species] for mon in new)


def evolved_for_peer(previous, snapshot, demand):
    """True when a party Pokémon evolved since ``previous`` into a species in ``demand``, the evolved
    copy could travel to a linked adventure (training.could_travel) and no copy of that species held
    before could.

    An evolution keeps the held count, so the catch rules never see it. A Crystal run past the League
    whose stones went only to spare copies for its peers counted none of them, and the gate stopped it
    as stalled after 20 game minutes. A second copy of a species that could already travel gives a
    peer nothing, and nor does a veteran, which automatic trading keeps. With stones for any copy, the
    same run evolved a level 100 Pikachu, and Nidorino and Poliwhirl twice each. An evolution keeps
    the party slot and runtime.ledger.pokemon_key.
    """
    if not demand:
        return False
    from .runtime.ledger import pokemon_key
    evolved = [after for before, after in zip(previous.party, snapshot.party)
               if after.species != before.species and demand.get(after.species) and not after.egg and not before.egg
               and pokemon_key(before) == pokemon_key(after)]
    if not evolved:
        return False
    from .gen2.training import could_travel
    return any(could_travel(mon) and not any(could_travel(old) for old in (*previous.party, *previous.stored)
                                             if old.species == mon.species and not old.egg)
               for mon in evolved)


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
    found. A loop ends the quiet window at once (StallWatch.lost), on every caller.

    Each loss starts the quiet window again only once per achievement, so losses with nothing
    achieved between them trip the window anyway. This limit is for losses with training between
    them. Losses further apart than LOSS_GAME_MINUTES / LOSS_LIMIT on average never make a loop,
    and each of those needs an achievement before it to start the window again."""

    def __init__(self, saved=None, limit=LOSS_LIMIT, game_minutes=LOSS_GAME_MINUTES):
        self.limit, self.frames = limit, game_minutes * FRAMES_PER_GAME_MINUTE
        self.losses = {str(key): [int(at) for at in frames] for key, frames in (saved or {}).items()}
        self.reason = None

    def note(self, boss, frame):
        """Count a loss to ``boss`` at PlayClock ``frame``. Returns the reason when it makes a loop,
        which starts the count for that boss again, else None."""
        kept = [at for at in self.losses.get(boss, ()) if frame - at <= self.frames] + [frame]
        if len(kept) < self.limit:
            self.losses[boss] = kept
            return None
        self.losses.pop(boss, None)
        self.reason = (f'Lost to {boss} {len(kept)} times in '
                       f'{(frame - kept[0]) // FRAMES_PER_GAME_MINUTE} game minutes.')
        log.warning('Loss loop: %s', self.reason)
        return self.reason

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
