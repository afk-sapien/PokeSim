"""One supervisor for both generations: the ladder a stuck run climbs, and where it stops.

The rungs, in order (docs/design/goal-system.md section 6):

0. Park the goal that stopped, with no reload. With ``reload_after_park`` only a streak's first stall parks.
1. Reload a save from before the trouble. The third in a row without new progress reports the run as stalled.
2. Inside the League, restart the attempt from the League entry save, since a save part way through keeps
   the PP already spent. The third restart without a new Hall of Fame entry calls the League run off.
3. After twelve reloads, give up on the goal every reload left stuck. With nothing to give up, or a run that
   repeats itself, hold: stop reloading and stay flagged as stalled until the run makes progress.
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
# Reloads in a row without new progress before the run is reported as stalled.
STALL_RELOADS = 3
STALL_TITLE = 'Stuck? The adventure had to reload three times'
HOLD_TITLE = 'Stuck in a battle'
# The reload from which a run stuck inside the League restarts the attempt from its entry save.
LEAGUE_RELOADS = 2
# Entry save restarts without a new Hall of Fame entry before the League run is called off. Experience gained
# before each loss counts as progress, so the reload streak never caps it.
LEAGUE_RESTARTS = 3
MAX_RELOADS = 12
# Played frames a hold waits, one game hour, before the ladder tries once more.
GRACE_FRAMES = 216_000
# Loads of one save with no durable progress between, after which a reload that would load it again gives up.
REPEAT_LOADS = 2
# A battle that neither side can finish.
CANNOT_END = 'battle cannot end'
# A battle that outlasted its timeout.
NEVER_ENDED = 'battle never ended'
BATTLE_REASONS = frozenset({CANNOT_END, NEVER_ENDED})
# Gen II's progress key stood still. The key moves with activity, so the ledger takes no trigger from it.
NO_PROGRESS = 'no progress'
STOPPED = 'The policy has stopped making game progress'
ANOTHER_APPROACH = 'finding another approach'
# Real seconds the status page says the run is recovering after a reload, and making progress after an achievement.
RECOVERING_SECONDS = 30
FRESH_SECONDS = 120

GIVE_UP, HOLD, PARK, RELOAD = 'give up', 'hold', 'park', 'reload'


@dataclass(frozen=True)
class Budget:
    """A named wait the policy counts on the PlayClock, at 60 frames a second, so a reload neither restarts it
    nor stretches it."""
    name: str
    frames: int

    def until(self, now):
        return now + self.frames


REFUSED_SHORTCUT = Budget('refused shortcut', 3600)
# The rest are Gen I's.
PARTNER_TRAINING = Budget('partner training', 18000)
DETOUR_REST = Budget('detour rest', 3600)
LOOK_AROUND = Budget('look around', 1800)
CHAT_REST = Budget('chat rest', 900)
PICKUP_SCAN = Budget('pickup scan', 300)
PICKUP_DETOUR = Budget('pickup detour', 1800)
PICKUP_RETRY = Budget('pickup retry', 18000)


class LegendaryRetries:
    """The missed legendary encounters a generation reopens. ``attempts`` counts the misses in a row for each,
    and ``pending`` holds the PlayClock frame each may return at. The state travels in each checkpoint.
    """
    # The mark of a state whose waits are PlayClock frames. An old one holds the frames each had left.
    CLOCK = 'play'

    def __init__(self, state=None):
        state = state or {}
        self.pending = deepcopy(state.get('pending', {}))
        self.attempts = deepcopy(state.get('attempts', {}))
        self.on_clock = state.get('clock') == self.CLOCK

    @classmethod
    def loaded(cls, metadata, frame):
        """The retries a checkpoint carries, moved from its PlayClock onto a headless run's frames, the run being
        at ``frame``."""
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
        self.attempts[key] = self.attempts.get(key, 0) + 1
        self.pending[key] = now + LEGENDARY_RETRY.wait(self.attempts[key])


class Tables(dict):
    """The progress monitor's tables (planning/monitor.py), kept in the adventure store rather than a save.

    A reload rewinds the game but not the frames a goal really spent, so a goal that stood down keeps waiting
    and a spent budget stays spent. ``clock`` gives the frames the policy counts on, by default the store's
    PlayClock.
    """

    def __init__(self, store=None, clock=None):
        saved = store.get(MONITOR_KEY) if store is not None else None
        super().__init__(deepcopy(saved) if isinstance(saved, dict) else {})
        self.store = store
        self.clock = clock

    def adopt(self, saved, then, factor=1, now=None):
        """Take the tables an old save carried, when there are none yet. True when there were none.

        The save's own clock stood at ``then`` and counts ``factor`` frames per unit. Each stand-down keeps the
        wait it had left, counted from ``now``.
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
    # The first hold of a streak, so the log says it once.
    first: bool = False
    # A hold because the same battle came back after a reload that changed nothing.
    repeat: bool = False
    # For a battle reload, [the battle it leaves, the save it goes to].
    battle: list | None = None
    # For a hold in a battle that has no journal row yet, that battle. The caller writes one, then passes the rung
    # to Supervisor.wrote, so a write that fails is tried again at the next hold.
    row: list | None = None
    # A restart from the League entry save that calls the League run off, which is how Gen II gives one up.
    call_off: bool = False


def battle_key(snapshot):
    """[map, 1 for wild or 2 for trainer, foe species or trainer class], or None outside a battle. A list, as
    the store keeps it."""
    kind = getattr(snapshot, 'in_battle', 0)
    if kind not in (1, 2):
        return None
    return [snapshot.map, kind, snapshot.trainer_class if kind == 2 else snapshot.enemy_species]


def report(why, place):
    return STALL_TITLE, f'{why.capitalize()} at {place} and {STALL_RELOADS - 1} reloads did not help.'


def hold_report(hold):
    return (HOLD_TITLE, f'Reloading again would only replay the {hold["kind"]} battle at {hold["place"]}, '
                        'so the run stays in it and tries again after one game hour.')


class Supervisor:
    """The reload ladder of one adventure. Without a ``store`` nothing is kept."""

    def __init__(self, store=None):
        self.store = store
        saved = (store.get(KEY) if store is not None else None) or {}
        self.reloads = int(saved.get('reloads', 0))
        self.exhausted = bool(saved.get('exhausted', False))
        # [the battle_key the last battle reload left, the save it went to].
        self.battle = saved.get('battle')
        # The kind and place of the battle a hold leaves the run in, for the status, and the last battle held that
        # got a journal row, so each battle gets one.
        self.hold = saved.get('hold')
        self.noted = saved.get('noted')
        # The PlayClock frame at which a hold tries once more, and the battle_key the run was in at the hold that
        # set it, None outside a battle.
        self.until = saved.get('until')
        self.until_battle = saved.get('until_battle')
        # ``save``, ``aim`` and ``loads`` of the last reloads outside a battle (``reloaded``), and ``until``, the
        # PlayClock frame the stand-down of a give-up for a third load ends.
        self.streak = saved.get('streak')
        # Whether this guard pass gave a hold its one more try, so the stall watch's in-place reload waits a pass.
        self.retried = False
        # The most Hall of Fame entries seen, and the League restarts since the last new one.
        seen, restarts = saved.get('league', (0, 0))
        self.league = (int(seen), int(restarts))
        self.achievements = Achievements(store)
        # The ladder's counts as a boss attempt under way began.
        self.held = None
        # The key the losses to the boss of the attempt under way are kept under.
        self.boss = None
        # These two run in shadow and change nothing the run does.
        self.loss_loop = LossLoop(saved.get('losses'))
        self.ledger = ProgressLedger(store)
        # Whether the ladder in memory waits to be kept, after a busy database failed its save.
        self.unkept = False

    @property
    def stalled(self):
        return self.reloads >= STALL_RELOADS or self.exhausted

    def reset(self):
        if self.reloads or self.exhausted:
            self.reloads, self.exhausted, self.battle, self.hold, self.until = 0, False, None, None, None
            self._save()

    def may_park(self, reload_after_park):
        return not reload_after_park or self.reloads == 0

    def climb(self, why, give_up, *, looping=lambda: None, in_league=lambda: False, park=None,
              reload_after_park=True, battle=lambda: None, save=None, call_off=lambda: False, entry=lambda: True,
              place=lambda: '', played=lambda: None, target=lambda: None):
        """The next rung for a run stuck because of ``why``.

        ``give_up`` and ``park`` stand the stuck goal down and say whether they did. ``give_up`` may say so with
        the PlayClock frame its stand-down ends. ``save`` is the save a caller's own ladder picks, and ``target``
        names the one a reload would load. Each callable is asked only when the rung depends on it, since a loop
        scan reads the journal.

        A reload that would leave the same battle for the same save, or load one save a third time with no
        durable progress between, changes nothing, so the stretch ends at once as the cap ends it.
        """
        read_battle, battle = battle, battle() if why in BATTLE_REASONS else None
        capped = self.reloads >= MAX_RELOADS
        inside = not capped and (self.reloads + 1 >= LEAGUE_RELOADS or why == CANNOT_END) and bool(in_league())
        league = inside and bool(entry())
        reload = [battle, league if save is None else save]
        # Inside the League only a restart from the entry save calls the run off, so with no entry save
        # that can load, the ladder climbs to its cap instead of holding.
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
                # Giving up a League battle ends the attempt, so the next one counts its restarts from the start.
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
            # A hold in another battle than the one that set the deadline, or outside it, is a new hold.
            seen = battle if why in BATTLE_REASONS else read_battle()
            if seen != self.until_battle:
                self.until = None
            if self.until is not None and frames is not None and frames >= self.until:
                log.warning('%s and the hold waited %d played frames, trying once more', why, GRACE_FRAMES)
                if capped:
                    # Inside the League the retry still restarts from the entry save, so the call-off has its turn.
                    league = bool(in_league()) and bool(entry())
                    reload = [battle, league if save is None else save]
                self.until, self.retried = None, True
                self._save()
                return self._tripped(why, Rung(RELOAD, self.reloads, league=league,
                                               battle=reload if battle is not None else None), loop=not spent)
            starts = self.until is None and frames is not None
            if starts:
                self.until, self.until_battle = frames + GRACE_FRAMES, seen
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
        """Keep the battle a reload left, once a save loaded. ``entry`` says whether that was the League entry
        save, since a save that fails to load passes the reload on to the next one."""
        if rung.battle is not None:
            self.battle = rung.battle if entry is None else [rung.battle[0], entry]
            self._save()

    def reloaded(self, name, aim=None):
        """Count a load of the save ``name`` outside a battle and the League. Returns how many times in a row it
        has loaded with no durable progress between. ``aim`` is the save the reload aimed at when it fell back,
        since a reload aimed there again falls back to the same save."""
        streak = self.streak
        loads = streak['loads'] + 1 if streak is not None and streak['save'] == name else 1
        self.streak = {'save': name, 'aim': aim or name, 'loads': loads,
                       'until': streak['until'] if streak is not None else None}
        self._save()
        return loads

    def wrote(self, rung):
        """Mark the battle as having its journal row. Runs inside the row's own transaction (Event.on_write), so
        the mark is kept with the row or not at all."""
        if rung.row is not None:
            self.noted = rung.row
            self._save()

    def _tripped(self, why, rung, loop=False):
        if why != NO_PROGRESS:
            self.ledger.tripped(why, rung.kind, loop)
        return rung

    def restarted_league(self, wins):
        """Count a League attempt restarted from its entry save. True when it is time to call the League run off.
        The entry save forgets every attempt, so the count lives here. ``wins`` is the run's League wins, not
        the Gen I cartridge's count, which stops at 255."""
        seen, count = self.league
        count = count + 1 if wins <= seen else 1
        call_off = count >= LEAGUE_RESTARTS
        self.league = (max(wins, seen), 0 if call_off else count)
        self._save()
        return call_off

    def call_off_league(self, wins, call_off, now=False):
        """Count a League attempt restarted from its entry save and call the League run off when it is time. True
        when it did. A restart the ladder would report as stalled is time too, so the owner is asked only when
        the call-off cannot help. ``now`` makes it time at once. ``call_off`` says whether there was a run to
        call off, which a first League run is not."""
        due = self.restarted_league(wins) or now or self.reloads >= STALL_RELOADS
        if not due or not call_off():
            return False
        self.league = (self.league[0], 0)
        self.reloads, self.exhausted, self.battle, self.hold, self.until = 0, False, None, None, None
        self._save()
        return True

    def stood_aside(self, frames):
        """A person played ``frames`` with the guards aside, which spend none of a hold's grace period."""
        if self.until is not None:
            self.until += frames
            self.unkept = True

    def progressed(self, snapshot, areas, wins, held=None):
        """The reasons of Achievements.observe, after they moved the ladder and the ledger. No write may fail the
        pass that found them, so a busy database leaves the ladder's save for the next look."""
        reasons = self.achievements.observe(snapshot, areas, wins, held)
        lasting = durable(reasons)
        if scored(snapshot):
            # The motion of a party the PC is writing is no motion.
            self.ledger.look(snapshot, lasting)
        if self.streak is not None and lasting:
            self.streak, self.unkept = None, True
        if restarts_ladder(reasons) and (self.reloads or self.exhausted or self.noted):
            self.reloads, self.exhausted, self.battle, self.noted, self.unkept = 0, False, None, None, True
            self.hold = self.until = None
        elif ((self.hold is not None or self.until is not None and self.until_battle is not None)
              and not getattr(snapshot, 'in_battle', 0)):
            # The held battle ended, and its deadline goes with it.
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

        A lost attempt still earns experience, levels and trainer wins on the way, which would keep the stall
        alert quiet for good. ``boss`` is true while an attempt is under way, or the key its losses are kept
        under (planning/league.boss_key).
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
        """End a boss attempt as a loss, by a blackout or by a reload out of it. Its progress does not count, so
        the ladder, the stall clocks and the loop guard go back to where they stood as it began."""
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
        """Whether the status shows the run as stalled. ``frames`` is the PlayClock, and ``held`` says it is paused
        or in manual play. ``loop`` is the loop guard's last answer. The status never scans for one, since that
        would move a scan to a frame a replay would not reach."""
        if held or waiting:
            return False
        until = self.streak['until'] if self.streak is not None else None
        return (bool(loop) or self.stalled or bool(stall is not None and stall.stalled(frames))
                or until is not None and frames is not None and frames < until)

    def help_request(self, stall, frames, *, held=False, waiting=False, loop=None, full=lambda: False, action='',
                     invariant=None, battle=None):
        """What to ask the owner, or None. ``battle`` is the reason a run stuck in one battle did not reload out
        of it (runtime/same_battle.py), and ``invariant`` the request of a tripped invariant counter. ``full``
        reads the boxes, so it is asked last."""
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
                 glitched=False, last_reload=0.0, mode=''):
        """The status page's progress line. ``achievement`` is the newest journal achievement and ``last_reload``
        the real time of the last reload."""
        age = max(0, int(now - achievement['ts'])) if achievement else None
        if self.stuck(stall, frames, held=held, waiting=waiting, loop=loop):
            state = 'stalled'
        elif waiting and not held:
            state = 'waiting'
        elif glitched or now - last_reload < RECOVERING_SECONDS or mode == ANOTHER_APPROACH:
            state = 'recovering'
        else:
            state = 'making_progress' if age is not None and age < FRESH_SECONDS else 'exploring'
        return {'state': state, 'quiet_game_minutes': stall.game_minutes(frames) if stall is not None else 0,
                'last_achievement': {'id': achievement['id'], 'title': achievement['title'], 'ts': achievement['ts'],
                                     'age_seconds': age} if achievement else None,
                'hold': dict(self.hold) if self.hold else None}

    def _save(self):
        if self.store is not None:
            self.store.set(KEY, {'reloads': self.reloads, 'exhausted': self.exhausted, 'battle': self.battle,
                                 'hold': self.hold, 'noted': self.noted, 'until': self.until,
                                 'until_battle': self.until_battle, 'league': list(self.league),
                                 'losses': self.loss_loop.state_dict(), 'streak': self.streak})
        self.unkept = False
