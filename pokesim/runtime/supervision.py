"""One supervisor for both generations: the ladder a stuck run climbs, and where it stops.

Goal system v2, section 6 of docs/design/goal-system.md. Each generation still loads its own saves.
The supervisor picks the rung and keeps its counts in the adventure store under ``KEY``, so a worker
restart does not start the ladder again. An owner restart empties them with the old game's state.

The rungs, in order:

0. Park the goal that stopped, when the generation can set it aside: it stands down with its failure
   and the planner picks again, with no reload. A park counts as a rung. With ``reload_after_park``,
   as in Gold, Silver and Crystal, only the first stall of a streak parks and the next one reloads.
1. Reload a save from before the trouble. The third reload in a row without new progress reports
   the run as stalled.
2. Inside the League, from the second reload on, or at once for a battle that cannot end, restart
   the attempt from the League entry save. A save part way through keeps the PP already spent, so
   going back a little replays the same lost battle. The third restart without a new Hall of Fame
   entry calls the League run off, and so does a restart on the stall that would report the run, so
   a run the call-off frees never asks the owner for help.
3. After twelve reloads, give up on the goal every reload left stuck. When there is nothing to give
   up, or the loop guard sees the run repeating itself, stop reloading and stay flagged as stalled
   until the run makes progress again. A reload that would load the same save a third time with no
   durable progress since the first gives up the same way, and the status asks for help until the
   stand-down that give-up set ends.

Progress is one rule in both generations and every watch: a new best (runtime/achievement.py). A reload
rewinds the game, and the replay journals the same maps, trainers and levels again, which is not progress. A boss
attempt holds the ladder until it ends, and a blackout or a reload out of it is a loss whose progress
does not count.

The status page's help request and progress line are written here too, once for both generations.
So are the policy's own waits, each a named ``Budget`` on the PlayClock, and the progress monitor's
stand-downs and spent frames, kept in ``Tables`` under ``MONITOR_KEY`` so that a reload keeps them.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import logging

from ..pcvalue import BOXES_FULL
from ..planning.monitor import LEGENDARY_RETRY, STOOD_DOWN
from ..stalls import LossLoop
from ..state.schema import busy
from .achievement import Achievements, durable, restarts_ladder, scored
from .ledger import ProgressLedger

log = logging.getLogger(__name__)

KEY = 'supervisor-ladder-v1'
MONITOR_KEY = 'supervisor-monitor-v1'
# Reloads in a row without new progress before the run is reported as stalled, and the report's title.
STALL_RELOADS = 3
STALL_TITLE = 'Stuck? The adventure had to reload three times'
# The journal entry's title for a battle the run stays in, once for each battle.
HOLD_TITLE = 'Stuck in a battle'
# The reload from which a run stuck inside the League restarts the attempt from its entry save.
LEAGUE_RELOADS = 2
# League attempts restarted from the entry save without a new Hall of Fame entry before the run is
# called off. Experience gained before each loss counts as progress, so the reload streak never caps it.
LEAGUE_RESTARTS = 3
# Reloads in a row without new progress after which reloading stops, since it only replays the same trouble.
MAX_RELOADS = 12
# Played frames a hold waits, one game hour, before the ladder tries once more (docs/design/live-loss-loop.md).
GRACE_FRAMES = 216_000
# Loads of one save with no durable progress between, after which a reload that would load it again gives up
# (docs/design/trained-out-adventure.md item 2).
REPEAT_LOADS = 2
# The guards' reason for a battle that neither side can finish. Waiting longer cannot help it.
CANNOT_END = 'battle cannot end'
# The guards' reason for a battle that outlasted its timeout.
NEVER_ENDED = 'battle never ended'
# The reasons of a battle reload, whose battle comes back after a reload that changed nothing.
BATTLE_REASONS = frozenset({CANNOT_END, NEVER_ENDED})
# Gen II's guard for a run whose progress key stood still. The key moves with activity, so the ledger
# takes no trigger from it.
NO_PROGRESS = 'no progress'
# The help request of a run that has stopped making game progress.
STOPPED = 'The policy has stopped making game progress'
# The policy's mode once it drops its way to a goal and looks for another.
ANOTHER_APPROACH = 'finding another approach'
# Real seconds after a reload that the status page says the run is recovering.
RECOVERING_SECONDS = 30
# Real seconds after an achievement that the status page says the run is making progress.
FRESH_SECONDS = 120

GIVE_UP, HOLD, PARK, RELOAD = 'give up', 'hold', 'park', 'reload'


@dataclass(frozen=True)
class Budget:
    """A named wait the policy counts on the PlayClock, at 60 frames a second.

    The PlayClock never goes back, so a reload neither restarts a wait nor stretches it. A cap on
    tries stays a count, since a slow screen or a long walk would spend frames without another try.
    """
    name: str
    frames: int

    def until(self, now):
        """The PlayClock frame at which a wait begun at ``now`` ends."""
        return now + self.frames


# A Core shortcut the game refused waits about a minute of game time before another try.
REFUSED_SHORTCUT = Budget('refused shortcut', 3600)
# Gen I trains a promising partner at most once every five game minutes.
PARTNER_TRAINING = Budget('partner training', 18000)
# Gen I's chats and detours: a minute's rest after a detour, half a minute after a look around, and
# a quarter minute after a talk.
DETOUR_REST = Budget('detour rest', 3600)
LOOK_AROUND = Budget('look around', 1800)
CHAT_REST = Budget('chat rest', 900)
# Gen I's ground-item detours: a look for items nearby every 5 seconds, half a minute to pick one up,
# and 5 minutes before an item it gave up on is tried again.
PICKUP_SCAN = Budget('pickup scan', 300)
PICKUP_DETOUR = Budget('pickup detour', 1800)
PICKUP_RETRY = Budget('pickup retry', 18000)


class LegendaryRetries:
    """The missed legendary encounters a generation reopens: the misses in a row for each, and the
    PlayClock frame each may return at, ``LEGENDARY_RETRY`` after its miss.

    The state travels in each checkpoint, so a reload reopens a miss only while its RAM shows one. The
    frames a battle takes count toward the wait, and the encounter still reopens only outside battle.
    A checkpoint from before kept each wait as the frames it had left. ``count_from`` moves those
    onto the PlayClock once, each with the wait it had left.
    """
    # The mark of a state whose waits are PlayClock frames.
    CLOCK = 'play'

    def __init__(self, state=None):
        state = state or {}
        self.pending = deepcopy(state.get('pending', {}))
        self.attempts = deepcopy(state.get('attempts', {}))
        self.on_clock = state.get('clock') == self.CLOCK

    @classmethod
    def loaded(cls, metadata, frame):
        """The retries a checkpoint's ``metadata`` carries, each wait counted on a headless run's frames,
        the run being at ``frame``. An application save counts them on its PlayClock, so each wait keeps
        the frames it had left."""
        retries = cls(metadata.get('legendary_recovery'))
        clock = (metadata.get('play_clock') or {}).get('frames')
        if retries.on_clock and clock is not None:
            retries.pending = {key: at - clock + frame for key, at in retries.pending.items()}
        return retries

    def state_dict(self):
        state = {'pending': self.pending, 'attempts': self.attempts}
        return deepcopy({**state, 'clock': self.CLOCK} if self.on_clock else state)

    def count_from(self, now):
        if not self.on_clock:
            self.pending = {key: now + left for key, left in self.pending.items()}
            self.on_clock = True

    def miss(self, key, now):
        """Count one more miss in a row, and wait before the encounter returns."""
        self.attempts[key] = self.attempts.get(key, 0) + 1
        self.pending[key] = now + LEGENDARY_RETRY.wait(self.attempts[key])


class Tables(dict):
    """The progress monitor's tables (planning/monitor.py), kept in the adventure store rather than a save.

    A reload rewinds the game but not the frames a goal really spent, so a goal that stood down keeps
    waiting and a spent budget stays spent. The stand-down times are PlayClock frames, which never go
    back. ``flush`` writes the tables to the store at each autosave, so a worker restart keeps them too,
    and an owner restart empties them with the old game. Without a store, as in a headless run, nothing is kept.

    ``clock`` gives the frames the policy counts on, and defaults to the store's PlayClock. A headless
    run has no store and counts its own frames.
    """

    def __init__(self, store=None, clock=None):
        saved = store.get(MONITOR_KEY) if store is not None else None
        super().__init__(deepcopy(saved) if isinstance(saved, dict) else {})
        self.store = store
        self.clock = clock

    def adopt(self, saved, then, factor=1, now=None):
        """Take the tables a save carried from before they moved here, when there are none yet.

        The save timed its stand-downs on its own clock, which stood at ``then`` and counts ``factor``
        frames per unit. Each keeps the wait it had left, counted from ``now``, which defaults to the
        clock's frame, or ``then`` without a clock. True when there were no tables, whether or not the
        save had any.
        """
        if any(self.values()):
            return False
        if now is None:
            now = self.now(then)
        self.clear()
        self.update({name: deepcopy(table) for name, table in (saved or {}).items()
                     if isinstance(table, dict) and table})
        stood = self.get(STOOD_DOWN)
        for key, when in (stood or {}).items():
            stood[key] = now - (then - when) * factor
        return True

    def now(self, default=None):
        """The frame the tables count on now, or ``default`` when they have no clock."""
        # The emulator sets the store's clock after it attaches the tables, so it is read here.
        clock = self.clock if self.clock is not None else getattr(self.store, 'clock', None)
        return clock() if callable(clock) else default

    def flush(self):
        if self.store is not None:
            self.store.set(MONITOR_KEY, {name: dict(table) for name, table in self.items() if table})


@dataclass(frozen=True)
class Rung:
    """What a stuck run does next. ``reloads`` counts the reloads in a row without progress, this one included."""
    kind: str
    reloads: int
    # Restart the League attempt from its entry save rather than reload a recent save.
    league: bool = False
    # Tell the owner the run is stuck. Once in each streak.
    report: bool = False
    # The first hold of a streak, so the log says it once rather than at every guard check.
    first: bool = False
    # A hold because the same battle came back after a reload that changed nothing. Its first is captured.
    repeat: bool = False
    # For a battle reload, the battle it leaves and the save it goes to, which the ladder keeps once a save
    # loaded (Supervisor.loaded).
    battle: list | None = None
    # For a hold in a battle that has no journal row yet, that battle. The caller writes one (hold_report), then
    # passes the rung to Supervisor.wrote, so a write that fails is tried again at the next hold.
    row: list | None = None
    # A restart from the League entry save that calls the League run under way off, which is how Gold,
    # Silver and Crystal give one up (Supervisor.climb).
    call_off: bool = False


def battle_key(snapshot):
    """Which battle a reload leaves, to tell when the same battle comes back: the map, the battle kind,
    and the trainer class in a trainer battle or the foe's species in a wild one. A list, as the store
    keeps it, or None outside a battle."""
    kind = getattr(snapshot, 'in_battle', 0)
    if kind not in (1, 2):
        return None
    return [snapshot.map, kind, snapshot.trainer_class if kind == 2 else snapshot.enemy_species]


def report(why, place):
    """The title and body of the journal entry for a run that reloads for the third time in a row."""
    return STALL_TITLE, f'{why.capitalize()} at {place} and {STALL_RELOADS - 1} reloads did not help.'


def hold_report(hold):
    """The title and body of the journal entry for a battle the run stays in (Supervisor.hold)."""
    return (HOLD_TITLE, f'Reloading again would only replay the {hold["kind"]} battle at {hold["place"]}, '
                        'so the run stays in it and tries again after one game hour.')


class Supervisor:
    """The reload ladder of one adventure, the same in Red, Blue and Yellow and in Gold, Silver and Crystal.

    ``store`` is the adventure store. Without one, as in a unit test, nothing is kept.
    """

    def __init__(self, store=None):
        self.store = store
        saved = (store.get(KEY) if store is not None else None) or {}
        self.reloads = int(saved.get('reloads', 0))
        self.exhausted = bool(saved.get('exhausted', False))
        # The battle the last battle reload left (battle_key) and the save it went to, until new progress
        # starts the ladder again.
        self.battle = saved.get('battle')
        # The battle a hold leaves the run in, its kind (trainer or wild) and place, for the status, until
        # the battle ends or the ladder starts again. And the last battle held that got a journal row, so
        # each battle gets one, until new progress.
        self.hold = saved.get('hold')
        self.noted = saved.get('noted')
        # The PlayClock frame at which a hold, in a battle or not, tries once more, or None, and the battle the
        # run was in at the hold that set it (battle_key), whatever the hold's reason, None outside a battle. A
        # hold in another battle, or outside it, sets its own. Progress, a give-up, a call-off, a counted reload
        # or park and the end of that battle clear it. A store from before it has none, and the next hold sets one.
        self.until = saved.get('until')
        self.until_battle = saved.get('until_battle')
        # The save the last reloads outside a battle loaded, how many times with no durable progress between, and
        # the PlayClock frame the stand-down of a give-up for a third load ends, or None (``reloaded``).
        self.streak = saved.get('streak')
        # Whether this guard pass gave a hold its one more try, so the stall watch's in-place reload waits a pass.
        self.retried = False
        # The most Hall of Fame entries seen, and the League restarts since the last new one.
        seen, restarts = saved.get('league', (0, 0))
        self.league = (int(seen), int(restarts))
        self.achievements = Achievements(store)
        # The ladder's counts as a boss attempt under way began. Kept in memory only, like the clocks it holds with.
        self.held = None
        # The boss the attempt under way takes on, by the key its losses are kept under, or None.
        self.boss = None
        # Recent losses to each boss, which the loss loop check counts, and the loop under way.
        self.loss_loop = LossLoop(saved.get('losses'), found=saved.get('loss_loop'))
        # The quiet stretch and the rungs it would climb, in shadow too.
        self.ledger = ProgressLedger(store)
        # Whether the ladder in memory waits to be kept, after a busy database failed its save (progressed).
        self.unkept = False

    @property
    def stalled(self):
        """Whether the ladder flags the run as stalled: three reloads without progress, or reloading stopped."""
        return self.reloads >= STALL_RELOADS or self.exhausted

    def reset(self):
        """Start the ladder again from the bottom, after new progress or after giving up on a goal."""
        if self.reloads or self.exhausted:
            self.reloads, self.exhausted, self.battle, self.hold, self.until = 0, False, None, None, None
            self._save()

    def may_park(self, reload_after_park):
        """Whether a stall may park its goal rather than reload. With ``reload_after_park``, only the
        first stall since new progress may."""
        return not reload_after_park or self.reloads == 0

    def climb(self, why, give_up, *, looping=lambda: None, in_league=lambda: False, park=None,
              reload_after_park=True, battle=lambda: None, save=None, call_off=lambda: False, entry=lambda: True,
              place=lambda: '', played=lambda: None, target=lambda: None):
        """The next rung for a run stuck because of ``why``.

        ``give_up`` stands down whatever every reload left stuck and says whether there was anything. It may
        say so with the PlayClock frame its stand-down ends, which the status's help request waits for when
        the give-up was for a third load of one save.
        ``looping`` gives the loop guard's reason, if any, ``in_league`` whether the party is inside
        the League, and ``entry`` whether the League entry save can load, else the restart goes to a
        recent save. Each is asked only when the rung depends on it, since a loop scan reads the journal.
        ``park``, when the stall can park, sets the goal that stopped aside and says whether it did.
        ``battle`` gives the battle the run is in (battle_key), asked for a battle reason and at a hold, and
        ``place`` its place's name, asked only when a hold keeps it.

        The same reload is not repeated: when the last battle reload left this battle, with no progress
        since, and this reload would go to the same save, it changed nothing, so the stretch ends at once
        the way the cap ends it. The save is the ladder's own, a recent one or the League entry save, or
        ``save`` when the caller's ladder picks it, as a replay's does. Inside the League with no entry
        save that can load, the ladder climbs to its cap as before.

        ``call_off`` says whether a League run under way can be called off. Gold, Silver and Crystal give
        one up that way, and only from their entry save, which is outside the League, so when the stretch
        ends there the restart goes ahead once more and calls the run off (Rung.call_off).

        No hold waits forever. ``played`` gives the PlayClock's frames, asked only at a hold: the first
        hold sets a deadline GRACE_FRAMES on, and a hold past it gives one reload rung in its place, to the
        save a reload would go to. That rung keeps the reload count and the hold's exhausted flag, so it
        reports and logs nothing again, and if the trouble comes back the next hold waits anew. Without a
        clock, as in a replay, a hold waits for progress.

        Outside a battle and the League, ``target`` gives the name of the save a reload would load. When the
        streak (``reloaded``) has loaded that save REPEAT_LOADS times with no durable progress between, a third
        load would replay the same trouble, so the stretch ends at once the same way. A target the last load
        aimed at and fell back from counts as the save that loaded in its place. Any give-up stands down
        what those loads replayed, so the count starts again at 0 and the next stall loads the save again.
        """
        read_battle, battle = battle, battle() if why in BATTLE_REASONS else None
        capped = self.reloads >= MAX_RELOADS
        inside = not capped and (self.reloads + 1 >= LEAGUE_RELOADS or why == CANNOT_END) and bool(in_league())
        league = inside and bool(entry())
        reload = [battle, league if save is None else save]
        # Inside the League only a restart from the entry save calls the run off, so with no entry save
        # that can load, a hold would wait for new progress. The ladder climbs to its cap there instead.
        # A stretch at the cap ends there, as the cap, whatever the last reload left.
        repeat = not capped and battle is not None and reload == self.battle and (league or not inside)
        calls_off = repeat and league and bool(call_off())
        same = (not capped and battle is None and not inside and self.streak is not None
                and self.streak['loads'] >= REPEAT_LOADS
                and target() in (self.streak['save'], self.streak.get('aim', self.streak['save'])))
        spent = capped or repeat and not calls_off or same
        gave = spent and give_up()
        if gave:
            reloads = self.reloads
            if repeat and inside:
                # Giving up the same League battle ends the attempt, as a call-off does, so the next
                # attempt counts its restarts from the start (call_off_league).
                self.league = (self.league[0], 0)
            self.reset()
            if self.streak is not None:
                # The give-up stood down what the loads replayed, so the next load of the save is a first.
                self.streak['loads'] = 0
                if same:
                    self.streak['until'] = None if gave is True else gave
                self._save()
            return self._tripped(why, Rung(GIVE_UP, reloads))
        if spent or looping():
            first, self.exhausted = not self.exhausted, True
            frames = played()
            # The deadline goes with the battle the run is in, whatever the reason, so a hold in another battle
            # than the one that set it, or outside it, is a new hold.
            seen = battle if why in BATTLE_REASONS else read_battle()
            if seen != self.until_battle:
                self.until = None
            if self.until is not None and frames is not None and frames >= self.until:
                log.warning('%s and the hold waited %d played frames, trying once more', why, GRACE_FRAMES)
                if capped:
                    # The cap ends counted reloads, not the retry: inside the League it restarts from the
                    # entry save as a reload there would, so the call-off still has its turn.
                    league = bool(in_league()) and bool(entry())
                    reload = [battle, league if save is None else save]
                self.until, self.retried = None, True
                self._save()
                return self._tripped(why, Rung(RELOAD, self.reloads, league=league,
                                               battle=reload if battle is not None else None), loop=not spent)
            starts = self.until is None and frames is not None
            if starts:
                self.until, self.until_battle = frames + GRACE_FRAMES, seen
            # A hold in a battle keeps it for the status, and the first hold of each battle gets a journal row.
            row = battle is not None and battle != self.noted
            keep = battle is not None and (self.hold is None or row)
            if keep:
                self.hold = {'kind': 'trainer' if battle[1] == 2 else 'wild', 'place': place()}
            if first or starts or keep:
                self._save()
            return self._tripped(why, Rung(HOLD, self.reloads, first=first, repeat=repeat, row=battle if row else None),
                                 loop=not spent)
        # A counted reload or park leaves the battle a hold was in, so the next hold waits a full grace period.
        if park is not None and self.may_park(reload_after_park) and park():
            self.reloads += 1
            self.hold = self.until = None
            self._save()
            return self._tripped(why, Rung(PARK, self.reloads))
        self.reloads += 1
        self.hold = self.until = None
        self._save()
        return self._tripped(why, Rung(RELOAD, self.reloads, league=league, report=self.reloads == STALL_RELOADS,
                                       battle=reload if battle is not None else None, call_off=calls_off))

    def loaded(self, rung, entry=None):
        """Keep the battle a reload leaves, and the save it went to, once that save loaded. ``entry`` says
        whether the save that loaded was the League entry save, since a save that fails to load passes
        the reload on to the next one. A reload that was refused or loaded nothing is no reload that
        changed nothing, so the next one is no repeat."""
        if rung.battle is not None:
            self.battle = rung.battle if entry is None else [rung.battle[0], entry]
            self._save()

    def reloaded(self, name, aim=None):
        """Count a load of the save ``name`` by a reload outside a battle and the League, and return how many
        times in a row it has loaded with no durable progress between. ``name`` is the save that loaded, after
        any fallback, never the one the reload aimed at. ``aim`` is that one, when it differs. The streak keeps
        it, since a reload aimed there again falls back to the same save (``climb``). A stand-down's end the
        streak keeps stays with it."""
        streak = self.streak
        loads = streak['loads'] + 1 if streak is not None and streak['save'] == name else 1
        self.streak = {'save': name, 'aim': aim or name, 'loads': loads,
                       'until': streak['until'] if streak is not None else None}
        self._save()
        return loads

    def wrote(self, rung):
        """Keep the battle a hold wrote its journal row for. The row's write runs it in its own transaction
        (Event.on_write), so the mark is kept with the row or not at all."""
        if rung.row is not None:
            self.noted = rung.row
            self._save()

    def _tripped(self, why, rung, loop=False):
        """Tell the progress ledger of a guard that tripped, unless the trigger was Gen II's progress key."""
        if why != NO_PROGRESS:
            self.ledger.tripped(why, rung.kind, loop)
        return rung

    def restarted_league(self, wins):
        """Count a League attempt restarted from its entry save. True when it is time to call the League run off.

        A live Crystal run reloaded its League entry fourteen times in half an hour, as the same team
        met the same trouble at Koga each time. The entry save forgets every attempt, so the count
        lives here and starts again only with a new Hall of Fame entry. ``wins`` is the run's League wins:
        events.league_wins in Red, Blue and Yellow, whose cartridge stops counting at 255, and the
        cartridge's count, read through gen2.emulator.count_league, in Gold, Silver and Crystal.
        """
        seen, count = self.league
        count = count + 1 if wins <= seen else 1
        call_off = count >= LEAGUE_RESTARTS
        self.league = (max(wins, seen), 0 if call_off else count)
        self._save()
        return call_off

    def call_off_league(self, wins, call_off, now=False):
        """Count a League attempt restarted from its entry save and call the League run off when it is time.
        True when it did. One rule for both generations.

        It is time on the third restart without a new Hall of Fame entry (``restarted_league``), or on a
        restart the ladder would report as stalled. A live Red run was reported at the third reload and
        gave up by itself at the twelfth, so the call-off acts first and the owner is only asked when it
        cannot. ``now`` makes it time at once, as when the run took in a trainee the team cannot carry.
        ``call_off`` calls the generation's run off and says whether there was one to call off.
        A first League run has none and restarts as before. A run called off starts the ladder again,
        as a give up does.
        """
        due = self.restarted_league(wins) or now or self.reloads >= STALL_RELOADS
        if not due or not call_off():
            return False
        self.league = (self.league[0], 0)
        self.reloads, self.exhausted, self.battle, self.hold, self.until = 0, False, None, None, None
        self._save()
        return True

    def stood_aside(self, frames):
        """A person played ``frames`` with the guards aside. They spend none of a hold's grace period, so its
        deadline moves back by as many, kept with the next reading."""
        if self.until is not None:
            self.until += frames
            self.unkept = True

    def progressed(self, snapshot, areas, wins, held=None):
        """What the run achieved in ``snapshot`` (Achievements.observe), as a list of reasons. Any but
        more Pokémon held starts the ladder again, and the durable ones end the progress ledger's stretch.

        ``areas`` and ``wins`` are the run's areas visited and League wins, and ``held`` the Pokémon held,
        for Red, Blue and Yellow while stalls.GEN1_HELD_RISE lives.

        The reasons come from memory, so no write may fail the pass that found them. The ladder starts again
        from the bottom in memory and is kept after the reading, and a busy database leaves it for the next look.
        """
        reasons = self.achievements.observe(snapshot, areas, wins, held)
        lasting = durable(reasons)
        if scored(snapshot):
            # The motion of a party the PC is writing is no motion.
            self.ledger.look(snapshot, lasting)
        if self.streak is not None and lasting:
            self.streak, self.unkept = None, True
        if self.loss_loop.found is not None and {'badges', 'wins'} & set(reasons):
            self.loss_loop.won()
            self.unkept = True
        if restarts_ladder(reasons) and (self.reloads or self.exhausted or self.noted):
            self.reloads, self.exhausted, self.battle, self.noted, self.unkept = 0, False, None, None, True
            self.hold = self.until = None
        elif ((self.hold is not None or self.until is not None and self.until_battle is not None)
              and not getattr(snapshot, 'in_battle', 0)):
            # The held battle ended, where the battle clock clears too, and its deadline goes with it, as does a
            # deadline set in a battle by a hold for any reason.
            self.hold, self.until, self.unkept = None, None, True
        if self.unkept:
            try:
                self._save()
            except Exception as error:
                if not busy(error):
                    raise
                log.warning('The ladder waits for the next look, the database was busy: %s', error)
        return reasons

    def watch_boss(self, boss, blackout, stall=None, guard=None):
        """Hold back the progress of a boss attempt until it ends, and drop it when the attempt is lost.

        A team too weak for the Elite Four lost to Lance for 12 hours, and each run earned experience,
        levels and trainer wins on the way, so the stall alert never fired. A loss to a boss is never
        progress. ``boss`` says an attempt is under way, and names the boss when it is the key its
        losses are kept under (planning/league.boss_key). ``blackout`` says the party just fainted. The
        stall watch and the loop guard hold their own clocks with the ladder's counts.
        """
        if blackout and self.held is not None:
            self.lost(stall, guard)
        elif boss and self.held is None:
            self.held = (self.reloads, self.exhausted, self.battle)
            self.boss = boss if isinstance(boss, str) else None
            if stall is not None:
                stall.attempt()
            if guard is not None:
                guard.hold(self.store)
        elif not boss and self.held is not None:
            self.held = self.boss = None
            if stall is not None:
                stall.settle()
            if guard is not None:
                guard.settle()

    def lost(self, stall=None, guard=None):
        """End a boss attempt as a loss, by a blackout or by a reload out of it.

        Its progress does not count, so the ladder, the stall clocks and the loop guard go back to where
        they stood as it began. At Chuck's gym in Crystal each reload left an attempt whose experience
        started the ladder again, and the run reloaded six times without a report.

        A loss to a named boss also writes a ``loss`` row and counts toward the loss loop check
        (stalls.LossLoop). A loop shows in the status (progress) and the watchdog alerts on it.
        """
        if self.held is None:
            return
        reloads, exhausted, battle = self.held
        boss, self.held, self.boss = self.boss, None, None
        if reloads > self.reloads or exhausted and not self.exhausted:
            self.reloads, self.exhausted = max(reloads, self.reloads), exhausted or self.exhausted
            self.battle = self.battle or battle
            self._save()
        if boss is not None and self.store is not None:
            from .. import progress_events
            progress_events.loss(self.store, boss)
            at = progress_events.frame(self.store)
            if at is not None:
                self.loss_loop.note(boss, at)
                self._save()
        if stall is not None:
            stall.lost()
        if guard is not None:
            guard.lost(self.store)

    def stuck(self, stall, frames, *, held=False, waiting=False, loop=None):
        """Whether the status shows the run as stalled: looping, high on the ladder or quiet past the
        stall watch's limit in game time. Never while it is paused, in manual play or waiting.

        ``frames`` is the PlayClock. ``loop`` is the loop guard's last answer, which the status reads
        and never scans for, so the status page cannot move a scan to a frame a replay would not reach.
        It is also stalled until the stand-down of a give-up for a third load of one save ends, unless
        durable progress came first.
        """
        if held or waiting:
            return False
        until = self.streak['until'] if self.streak is not None else None
        return (bool(loop) or self.stalled or bool(stall is not None and stall.stalled(frames))
                or until is not None and frames is not None and frames < until)

    def help_request(self, stall, frames, *, held=False, waiting=False, loop=None, full=lambda: False, action='',
                     invariant=None, battle=None):
        """Ask the owner for a hand, the same in all six games, or None.

        A loop asks first, then ``battle``, the reason a run stuck in one battle did not reload out of it
        (runtime/same_battle.py), then a stall, then ``invariant``, the request of an invariant counter that
        tripped (pokesim/invariants.py). ``full`` says a missing entry is left uncaught for want of a
        slot, with nothing in the PC that may go. It reads the boxes, so it is asked only when the run
        is not stalled. ``action`` is what the policy is doing.
        """
        if held:
            return None
        if battle and not loop:
            return {'reason': battle, 'action': action}
        if self.stuck(stall, frames, waiting=waiting, loop=loop):
            return {'reason': f'The run is caught in a loop. {loop}' if loop else STOPPED, 'action': action}
        if invariant:
            return {**invariant, 'action': action}
        if full():
            return {'reason': BOXES_FULL, 'action': action}
        return None

    def progress(self, stall, frames, now, *, achievement=None, held=False, waiting=False, loop=None,
                 glitched=False, last_reload=0.0, mode='', bosses=None):
        """The status page's progress line, the same in all six games.

        ``achievement`` is the newest journal achievement, ``last_reload`` the real time of the last
        reload and ``mode`` what the policy is doing. ``quiet_game_minutes`` is the stall watch's, and
        ``hold`` the battle a hold leaves the run in, which the watchdog's stalled alert names. ``losing``
        is the loss loop under way (stalls.LossLoop), its leader named by ``bosses``, the generation's boss table.
        """
        age = max(0, int(now - achievement['ts'])) if achievement else None
        if self.stuck(stall, frames, held=held, waiting=waiting, loop=loop):
            state = 'stalled'
        elif waiting and not held:
            state = 'waiting'
        elif glitched or now - last_reload < RECOVERING_SECONDS or mode == ANOTHER_APPROACH:
            state = 'recovering'
        else:
            state = 'making_progress' if age is not None and age < FRESH_SECONDS else 'exploring'
        losing = self.loss_loop.losing(frames)
        if losing is not None:
            boss = losing.pop('boss')
            losing = {'leader': next((row.name for row in bosses.rows if row.key == boss), boss) if bosses else boss,
                      **losing}
        return {'state': state, 'quiet_game_minutes': stall.game_minutes(frames) if stall is not None else 0,
                'losing': losing,
                'last_achievement': {'id': achievement['id'], 'title': achievement['title'], 'ts': achievement['ts'],
                                     'age_seconds': age} if achievement else None,
                'hold': dict(self.hold) if self.hold else None}

    def _save(self):
        if self.store is not None:
            self.store.set(KEY, {'reloads': self.reloads, 'exhausted': self.exhausted, 'battle': self.battle,
                                 'hold': self.hold, 'noted': self.noted, 'until': self.until,
                                 'until_battle': self.until_battle, 'league': list(self.league),
                                 'losses': self.loss_loop.state_dict(), 'loss_loop': self.loss_loop.found,
                                 'streak': self.streak})
        self.unkept = False
