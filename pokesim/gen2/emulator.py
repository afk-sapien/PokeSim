"""Managed Gen II runtime with isolated saves, manual input and policy control."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
import io
import logging
from pathlib import Path
import queue
import threading
import time

from .. import config, invariants, seeds
from ..audio import AudioFeed
from ..cartridges import check_bytes
from ..checkpoints import open_state
from ..events import HIGH, LOW
from ..experimental.gen2 import identify
from ..play_clock import PlayClock
from ..runtime import battle_clock, capture, trace
from ..runtime.emulator import (BEFORE_LOAD_CHECKPOINT, BEFORE_RESTART_CHECKPOINT,  # noqa: F401
                                LEAGUE_CHECKPOINT, MANUAL_QUEUE, EmulatorBase)
from ..runtime.game_loop import GEN2_WAIT, Decider, GameLoop
from ..runtime.policy import BUTTONS
from ..runtime.reload import FRAMES_PER_SECOND, reload_target  # noqa: F401
from ..planning import decide
from ..runtime import ledger as progress_ledger
from ..runtime.supervision import CANNOT_END, NEVER_ENDED, NO_PROGRESS, REPEAT_LOADS, Supervisor
from ..runtime.unstick import Unstick
from ..stalls import (KEY as STALL_KEY, LoopGuard, StallWatch, achieved, collected, last_achievement, run_ended,
                      worker_watch)
from pokecore.gen2.clock import boot, clock_elapsed, follow_game_time, host_elapsed, rebase_to_host
from pokecore.emulator_state import validate_runtime
from .adapter import SCREEN_FRAMES, cartridge_game_data, new_history, write_options
from .collection import named_on_ladder
from . import journal
from ..runtime import same_battle
from .ledger import balls
from .menus import drop_menu
from .policy import Policy, back_out
from .release import headroom
from pokecore.gen2.ram import BADGES, read_snapshot
from .store_stock import StoreStock
from .views import mon_view, state_view

log = logging.getLogger('pokesim.gen2')

# The store key of the cartridge clock's latest reading, in seconds since its zero point.
CLOCK_KEY = 'gen2-clock-v1'


# pret engine/events/halloffame.asm: wHallOfFameCount stops at HOF_MASTER_COUNT.
HOF_MASTER_COUNT = 200


def count_league(history, data, snapshot, *, observe=True):
    """Return the snapshot with the League wins the cartridge no longer counts added back. The history keeps them, so
    a reload rewinds them with the count. Only the observation loop (``observe``) records a win."""
    if snapshot is None or not snapshot.valid or not snapshot.started:
        return snapshot
    if observe and snapshot.map == data.map_ids['LANCES_ROOM']:
        history['league_attempt'] = snapshot.hall_of_fame_count >= HOF_MASTER_COUNT
    elif observe and snapshot.map == data.map_ids['HALL_OF_FAME'] and history.pop('league_attempt', False):
        history['capped_wins'] = history.get('capped_wins', 0) + 1
    extra = history.get('capped_wins', 0)
    return replace(snapshot, hall_of_fame_count=snapshot.hall_of_fame_count + extra) if extra else snapshot


WEEKDAYS = ('Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday')
# pret engine/overworld/time.asm GetTimeOfDay: MORN_HOUR 4, DAY_HOUR 10, NITE_HOUR 18.
MORNING_HOUR, DAY_HOUR, NIGHT_HOUR = 4, 10, 18


def period(hour):
    return 'Morning' if MORNING_HOUR <= hour < DAY_HOUR else 'Day' if DAY_HOUR <= hour < NIGHT_HOUR else 'Night'


def game_clock(memory, data):
    """The in-game clock from the bytes where the game keeps the cartridge clock plus its own saved offsets."""
    from pokecore.gen2.ram import Memory
    try:
        mem = Memory(memory, data)
        day, hour, minute = mem.byte('wCurDay'), mem.byte('hHours'), mem.byte('hMinutes')
    except (KeyError, IndexError, TypeError):
        return None
    if hour > 23 or minute > 59:
        return None
    return {'weekday': WEEKDAYS[day % 7], 'hour': hour, 'minute': minute, 'period': period(hour)}


def solid(image):
    """Whether a frame is one flat colour, like the white flash between Gold and Silver screens."""
    extrema = image.getextrema()
    bands = extrema if isinstance(extrema[0], tuple) else (extrema,)
    return all(low == high for low, high in bands)


# A second stall before any new progress reloads (runtime/supervision.py).
RELOAD_AFTER_PARK = True
# The stalls that can set a goal aside, and the failure each one records.
PARKS = {'stuck': decide.STUCK, NO_PROGRESS: decide.NO_PROGRESS, 'a menu task kept failing': decide.MENU_FAILED}
# The pipeline sources of the collection's goal besides its rungs.
PARK_SOURCES = frozenset({'holds', 'collection', 'request'})


@dataclass(frozen=True)
class Event:
    type: str
    title: str
    body: str = ''
    priority: int = 3
    notable: bool = True
    # A Pokédex number, for the progress row.
    species: int | None = None
    # The progress_events kind this entry also writes, such as ``dex`` or ``badge``, or empty.
    progress: str = ''
    # For an ``item`` row: True for a key item or HM, False for a purchase.
    needed: bool | None = None
    # For a level gain: progress_events.mon_identity and the new level.
    identity: str | None = None
    score: int | None = None
    # Run inside the transaction that writes the entry, for state that must be kept with it or not at all.
    on_write: Callable[[], None] | None = None
    # JSON text for the entry's detail column.
    detail: str | None = None



def boss_attempt(policy, data, before, snapshot):
    """The key of the boss the run is attempting or None, and whether the party blacked out since ``before``."""
    from ..planning import league
    from .readiness import BOSS_TABLE
    goal = getattr(policy, 'goal', None)
    boss = None
    if not (snapshot.valid and snapshot.started):
        pass
    elif policy.in_league(snapshot) and policy.constant(snapshot) != 'HALL_OF_FAME':
        boss = league.LEAGUE
    elif league.challenges(BOSS_TABLE, goal) and data.map_ids.get(goal.map_name) == snapshot.map:
        boss = league.boss_key(goal.key)
    blackout = before is not None and snapshot.all_fainted and not before.all_fainted
    return boss, blackout


# The last states a run was in, which do not count as progress when it comes back to them.
PROGRESS_KEYS = 64


def progress_key(tiles, maps, snapshot):
    """What must change within the no-progress limit for a run to count as getting somewhere.

    HP and PP move during a battle that never ends, so they do not count. The Day Care walk can outlast the limit, so
    an egg's cycles count (its friendship byte, which drops every 256 steps), and so do steps while a compatible pair
    waits for an egg. The cartridge clears that flag once the egg is made. The party is sorted, as two steps that
    undo each other's swap would read as progress forever.
    """
    return (tiles, maps, snapshot.event_flags, snapshot.badges, snapshot.owned, snapshot.items,
            tuple(sorted((mon.species, mon.level, mon.experience, mon.egg, mon.friendship if mon.egg else None)
                         for mon in snapshot.party)),
            snapshot.step_count if snapshot.breeding_compatible else None)


class Gen2Unstick(Unstick):
    """The unstick ladder for Generation II, which can also set the collection's goal aside in place of a reload."""

    def event(self, event):
        self.game._event(event, self.snapshot)

    def reset(self):
        self.game._reset_watch()

    def give_up(self):
        return Emulator._give_up(self.game, self.why)

    def in_league(self):
        return self.game.policy.in_league(self.snapshot)

    def rules(self):
        from .collection import league_run_under_way
        return {'park': Emulator._parking(self.game, self.why), 'reload_after_park': RELOAD_AFTER_PARK,
                'call_off': lambda: league_run_under_way(self.game.policy)}

    def before_load(self):
        from .postgame import stalled_kind
        from .standdown import rung_key, stalled_objectives
        self.note_lost_boss()
        self.stalled = stalled_objectives(self.game.policy, snapshot=self.snapshot)
        self.kind = stalled_kind(self.game.policy, self.stalled['keys'])
        if not self.stalled['keys'] and (rung := self.stalled_rung()):
            self.stalled['keys'].append(rung_key(rung))

    def stalled_rung(self):
        """The rung of the visit that ran into the stall, or None. A turn is over after a reload (Unstick.load), and a
        League run and a marathon end by their own rules."""
        source = Emulator._sets_aside(self.game, self.why)
        return None if self.turn() is not None or source in PARK_SOURCES | {'funding', 'postgame'} else source

    def turn(self):
        policy = self.game.policy
        turns = getattr(policy, 'turns', None)
        works = turns is not None and turns.rung is not None and getattr(policy, 'ladder_record', None) == turns.rung
        return turns.rotation if works else None

    def restore(self, paths):
        game = self.game
        # A save whose body fails part way through the load leaves the emulator holding part of it.
        running, live = game._clock_reading(), game._state_bytes()
        for path in paths:
            try:
                game._load_state_file(path)
                return path
            except (ValueError, OSError, EOFError):
                log.exception('Cannot reload Gen II checkpoint %s', path.name)
        game.pb.load_state(io.BytesIO(live))
        game._sync_clock(running=running)
        return None

    def loaded(self, at_entry, repeats):
        from .standdown import carry_over, kind_key
        policy = self.game.policy
        if repeats >= REPEAT_LOADS and self.kind:
            # Stand the search's kind down, or the next pick is a new map of the same kind.
            self.stalled['keys'].append(kind_key(self.kind))
        carry_over(policy, self.stalled)
        drop_menu(policy)
        if not at_entry:
            return False
        from .collection import call_off_league, league_restarted
        early = league_restarted(policy, self.snapshot)
        called_off = self.game.supervisor.call_off_league(
            getattr(self.snapshot, 'hall_of_fame_count', 0), lambda: call_off_league(policy), now=early or self.rung.call_off)
        if called_off:
            log.warning('the League attempt restarted without a new Hall of Fame entry, leaving to prepare the team')
        return called_off

    def booted(self):
        game = self.game
        game._sync_clock()
        game.options_written = None
        game.previous = game.snapshot = None
        game.audio.clear()
        game.policy.on_restore()
        game.statistics.previous = None
        drop_menu(game.policy)


class Emulator(EmulatorBase):
    generation = 2
    PUSH_TAGS = False

    def __init__(self, store, ntfy=None, *, isolated_ram=True):
        self.store, self.ntfy = store, ntfy
        self.rom = Path(config.ROM_PATH)
        self.profile = identify(self.rom.read_bytes())
        self.rom_sha1 = self.profile.sha1
        self.rom_note = f'Pokémon {self.profile.game.title()} ({self.profile.revision})'
        from ..game_data import directory
        self.data = cartridge_game_data(self.rom, self.profile.game, directory())
        self.isolated_ram = isolated_ram
        self.preparation = None
        self.options_written = None
        self.adventure_seed = seeds.adventure_seed(store)
        self.policy = Policy(self.data, seed=self.adventure_seed, starter=config.STARTER)
        store.attach(self.policy, 2)
        self.speed = config.SPEED
        self.paused = False
        self.frozen = False
        self.manual_mode = False
        self.stopping = False
        self.fatal_error = None
        self.frame = self.executed_frames = 0
        self.frame_seq = 0
        self.frame_image = b''
        self.snapshot = self.previous = None
        self.audio = AudioFeed()
        self.play_clock = PlayClock(store.get('play_clock', {}))
        # A new game replaces the clock, so the store must not hold this one.
        store.clock = lambda: self.play_clock.frames
        store.exempt = lambda: self.play_clock.exempt
        store.settled = lambda: self.play_clock.settled
        invariants.attach_gen2(self, self.policy)
        self.lock = threading.Lock()
        self.frame_cond = threading.Condition()
        self.commands = queue.Queue()
        self.manual = queue.Queue(maxsize=MANUAL_QUEUE)
        self.started_at = time.time()
        self.last_activity = time.monotonic()
        self.progress_frame = 0
        # The PlayClock's exempt count when the progress clock last restarted (_check_guards).
        self.progress_exempt = self.play_clock.exempt
        self.progress_keys = deque(maxlen=PROGRESS_KEYS)
        self.explored = set()
        # A worker restart must go on with the quiet stretch, or the watchdog's no_progress never comes.
        self.stall = worker_watch(store, store.get(STALL_KEY))
        self.loop_guard = LoopGuard(lambda: self.play_clock.frames, replaying=lambda: self.supervisor.reloads > 0)
        self.invariants = invariants.worker(self, 2)
        self.reloads = 0
        self.last_reload = 0.0
        self.supervisor = Supervisor(store)
        self.waiting = False
        self.failure_streak = 0
        self.invalid_frame = self.battle_frame = None
        self.screen_key = None
        self.screen_frame = self.stuck_frame = 0
        self.last_reload_frame = -10 ** 9
        self.guard_frame = 0
        self._watch_until = self._last_publish = 0.0
        self.history = new_history()
        self.history_loaded = False
        from ..planning.losses import LastBattle
        # For the journal's blackout row, apart from the policy's own.
        self.last_battle = LastBattle()
        self.last_achievement = last_achievement(store)
        from .tracking import Tracker
        self.tracker = Tracker(store, self.data, fresh=not bool(store.autosaves()))
        from .activity import Ledger
        self.activity = Ledger(store, self.data, fresh=not bool(store.autosaves()))
        from .statistics import Statistics
        self.statistics = Statistics(store, clock=lambda: self.play_clock.status())
        from ..goal_time import GoalTime
        self.goal_time = GoalTime(store)
        self.releases = journal.Releases()
        from .legendary import Recovery
        self.legendary_recovery = Recovery()
        from .steps import StepTracker
        self.steps = StepTracker(store, self.data)
        self.tracer = trace.for_store(store, 2)
        self.pb = self._boot(tracer=self.tracer)
        self.thread = threading.Thread(target=self._run, name='gen2-emulator', daemon=True)

    def _boot(self, tracer=None):
        """Boot the cartridge with the trackers attached. A clone booted for a trade or reward check passes no
        ``tracer``, so it never joins the trace."""
        # Save states own both SRAM and RTC. Shared ROM assets never own save files.
        from ..randomized import rom_stream
        pb = boot(rom_stream(self.rom), sound=True)
        if tracer is not None:
            # Before the trackers register their hooks, so the trace knows every hook.
            tracer.attach(pb)
        # This clock reading belongs to no adventure until _sync_clock sets it.
        follow_game_time(pb)
        self._clock_live = False
        self.tracker.attach(pb)
        self.activity.attach(pb)
        self.steps.attach(pb)
        from . import store_observe
        self.store_stock = StoreStock(self.data, champion=lambda: store_observe.catalogue(self),
                                      on_bought=self.activity.bought)
        self.store_stock.attach(pb)
        return pb

    def _champion_shop(self, snapshot):
        from . import champion_shop, store_observe
        for item, count, price in store_observe.shop(self, snapshot):
            name = champion_shop.label(self.data, item)
            self._event(Event('item', f'Bought {f"{count} × " if count > 1 else ""}{name}',
                              f'Spent ₽{price * count:,} at the Goldenrod Dept. Store Champion counter. '
                              'The purchase went through the cartridge BUY menu into the bag.', priority=3,
                              progress='item', needed=False), snapshot)

    def _remember_clock(self, elapsed):
        """Store the running clock's reading, so no restart, reload or trade can go back before it.

        The newest reading wins even when it is lower. The game itself zeroes the clock on a blank cartridge and takes
        140 days off once the day counter reaches 140, and keeping the largest reading would undo that.
        """
        self.store.set(CLOCK_KEY, {'elapsed': elapsed})

    def _clock_reading(self):
        """Seconds the running cartridge clock shows, or None before it belongs to an adventure."""
        return clock_elapsed(self.pb) if getattr(self, '_clock_live', False) else None

    def _sync_clock(self, metadata=None, running=None, fresh=False):
        """Lock the cartridge clock to game time at the furthest reading this adventure has seen.

        Gen II reads a clock earlier than its saved time as a reset, so the clock resumes from the largest reading.
        ``fresh`` adds the host clock's reading, for a trade result made a moment ago on unlocked copies. An old save
        with no stored reading also uses the host clock.
        """
        stored = (self.store.get(CLOCK_KEY) or {}).get('elapsed')
        candidates = [value for value in (stored, (metadata or {}).get('rtc_elapsed'), running)
                      if isinstance(value, (int, float))]
        if fresh or not candidates:
            candidates.append(host_elapsed(self.pb))
        elapsed = follow_game_time(self.pb, max(candidates))
        self._clock_live = True
        self._remember_clock(elapsed)
        return elapsed

    def start(self):
        # A failure before the thread runs would leave the booted emulator open with nothing to stop it.
        try:
            self._prepare_start()
        except BaseException:
            self.pb.stop(save=False)
            raise
        self.thread.start()

    def freeze(self):
        """Show the newest save of a stopped adventure without running it."""
        for path in reversed(self.store.autosaves()):
            try:
                self._load_state_file(path)
                break
            except (ValueError, OSError, EOFError):
                log.exception('Cannot show Gen II checkpoint %s', path.name)
        else:
            raise RuntimeError('This adventure has no save to show yet')
        self.frozen = self.paused = True

    def _prepare_start(self):
        errors = []
        for path in reversed(self.store.autosaves()):
            try:
                self._load_state_file(path)
                break
            except (ValueError, OSError, EOFError) as error:
                errors.append(error)
                log.exception('Cannot restore Gen II checkpoint %s', path.name)
        else:
            if errors:
                raise ValueError(f'No compatible Gen II autosave could be restored ({len(errors)} tried). '
                                 f'The newest was refused: {str(errors[0]).rstrip(".")[:200]}') from errors[-1]
            self._sync_clock()
        # The load restarted the watch, so the battle a restart lands back in comes from the store.
        same_battle.restore(self, self.store.get(same_battle.KEY))
        from .. import rewards
        rewards.initialize(self.store, self.snapshot.hall_of_fame_count if self.snapshot else 0)
        self._clear_stale_hold()
        preparation = self.store.get('interaction_preparation') or {}
        if preparation.get('phase') in {'travelling', 'storage', 'rendezvous'} or self.store.get('trade_hold'):
            self.paused = True

    def _clear_stale_hold(self):
        """Drop a trade hold whose exchange no longer exists, since a hold freezes every command."""
        hold = self.store.get('trade_hold')
        if not hold:
            return
        from ..runtime.participant import _records
        live = {row.get('id') for row in _records(self.store) if row.get('phase') != 'aborted'}
        if hold.get('id') not in live:
            log.warning('Clearing a trade hold with no live exchange')
            self.store.set('trade_hold', None)

    def _report_plans(self, snapshot):
        """Journal what the policy noted since the last look, then the requests that ended."""
        from ..events import Event as Entry
        rows = getattr(self.policy, 'plan_events', None)
        if isinstance(rows, list) and rows:
            self.policy.plan_events = []
            for row in rows:
                self._event(Entry(**row), snapshot)
        for event in self._queue_events():
            self._event(event, snapshot)

    def held_back(self, name):
        """Why the game drops this command now, or None when it runs it."""
        if name != 'stop' and self.store.get('trade_hold'):
            return 'An exchange is holding this adventure'
        return None

    def current_frame(self, timeout=1):
        self.watch()
        if (self.paused or not self.frame_image) and not self.frozen:
            self.call(self._publish_frame, timeout=max(1, timeout))
        with self.frame_cond:
            if not self.frame_image:
                self.frame_cond.wait(timeout)
        return self.frame_image

    def _shot_png(self, image=None):
        output = io.BytesIO()
        image = image or self.pb.screen.image
        image.save(output, format='PNG')
        # Gold and Silver flash a single colour between screens.
        if not solid(image):
            self.still_image = output.getvalue()
        return output.getvalue()

    def still_frame(self, timeout=1):
        """The latest frame that shows a picture, never a blank screen transition."""
        frame = self.current_frame(timeout)
        return getattr(self, 'still_image', b'') or frame

    def _frame_png(self):
        return self._shot_png()

    def _before_save(self):
        # The raw state keeps only the clock's zero point. Rebased on the host clock, an unlocked copy (a cable
        # session or a save export) reads this game time or later.
        rebase_to_host(self.pb)

    def _manifest_fields(self):
        return {'generation': 2, 'pb': self.pb, 'history': self.history}

    def _autosave(self, trade_prepare=False):
        if self.store.get('trade_hold') and not trade_prepare:
            return
        # Remember the clock even when no checkpoint follows, so a crash never resumes before it.
        if getattr(self, '_clock_live', False):
            self._remember_clock(clock_elapsed(self.pb))
        # A hold's deadline and the quiet stretch count on the PlayClock, so they are written in one transaction.
        with self.store.transaction():
            self.store.set('play_clock', self.play_clock.state_dict())
            if (stall := getattr(self, 'stall', None)) is not None:
                self.store.set(STALL_KEY, stall.state_dict())
            self.store.set(same_battle.KEY, same_battle.kept(self))
            if (jobs := getattr(self.policy, 'jobs', None)) is not None:
                jobs.flush()
        self.policy.monitor_tables.flush()
        if (requests := getattr(self.policy, 'requests', None)) is not None:
            requests.flush()
        if self.snapshot is not None and not self.snapshot.valid:
            return
        # A save taken while backing out of a screen would bring the run back there.
        if not trade_prepare and getattr(self.policy, 'backing_out', False):
            return
        # No new save while the run is wedged, or it pushes out the good ones a reload needs.
        if not trade_prepare and (self.frame - self.screen_frame >= SCREEN_FRAMES
                                  or self.battle_frame is not None
                                  and self.frame - self.battle_frame > config.BATTLE_TIMEOUT_SECONDS * 20):
            return
        self.steps.flush(force=True)
        self.statistics.flush(self.snapshot)
        return self._write_autosave()

    def _load_state_file(self, path):
        metadata = self.store.checkpoint_metadata(path)
        if self._behind_barrier(metadata):
            raise ValueError('Checkpoint predates a completed trade or custom reward')
        if metadata and (metadata.get('rom_sha1') != self.rom_sha1 or metadata.get('generation') != 2):
            raise ValueError('This checkpoint belongs to a different cartridge')
        if metadata is None:
            raise ValueError('Gen II checkpoints require cartridge identity metadata')
        validate_runtime(metadata)
        check_bytes(metadata, getattr(self.pb, 'rom_sha256', None))
        running = self._clock_reading()
        if running is not None:
            self._remember_clock(running)
        hold = self.store.get('trade_hold') or {}
        # A committed trade result is loaded once while its hold is still 'prepared'.
        fresh = (Path(path).name.startswith('auto-v1-link-') and hold.get('phase') == 'prepared'
                 and metadata.get('trade_id') == hold.get('id'))
        with open_state(path) as source:
            self.pb.load_state(source)
        if watch := getattr(self, 'goal_watch', None):
            watch.loaded(getattr(self.policy, 'goal', None))
        # A raw state restores the clock's zero point but not the lock.
        self._sync_clock(metadata, running, fresh=fresh)
        for button in BUTTONS:
            self.pb.button_release(button)
        self.frame = metadata.get('frame', 0)
        self.policy.load_state_dict(metadata.get('policy_state', {}))
        self._queue_loaded(metadata)
        self.play_clock.restore(metadata.get('play_clock'))
        # A gift or return delivered after this save is not in it, so its claim opens again.
        from .. import rewards
        rewards.rewound(self.store, metadata)
        if 'gen2_history' in metadata:
            # Keep the areas already entered. A second area row for a replay would read as progress
            # (app/progress_sweep.py).
            entered = getattr(self, 'history', None) or new_history()
            self.history = metadata['gen2_history']
            self.history['maps'] += [area for area in entered['maps'] if area not in self.history['maps']]
        else:
            if not getattr(self, 'history_loaded', True):
                # An old manifest has no history. Without the copy in kv the journal would announce every map, catch
                # and badge again.
                self.history = self.store.get('gen2-history', new_history())
            # Wins kept past the cartridge's cap may not belong to this save, and adding them would invent victories.
            self.history.pop('capped_wins', None)
            self.history.pop('league_attempt', None)
        self.history_loaded = True
        self.previous = None
        self.statistics.previous = None
        from .legendary import Recovery
        self.legendary_recovery = Recovery(metadata.get('legendary_recovery'))
        self.snapshot = self._read()
        # A new game empties the gift ledger. Without this, loading an older game would pay out the gift of every
        # earlier League win again.
        rewards.initialize(self.store, self.snapshot.hall_of_fame_count if self.snapshot else 0)
        self.audio.clear()
        self.options_written = None
        self._reset_watch()
        self._publish_frame()

    def _report_marathon(self, snapshot):
        invariants.reported(self, snapshot, lambda event: self._event(event, snapshot))

    def _event(self, event, snapshot):
        self._journal_pictured([event], snapshot)

    def _event_state(self, event):
        # Timeline-only entries such as faints and first sightings keep a picture but no save.
        return self._state_bytes() if event.notable else None

    def _picture_shows(self, event):
        # The win counts on a white screen, and the first Pokémon slides in before its text.
        return event.type != 'champion' or 'Hall of Famer' in self._read().text

    def _image(self):
        return self.pb.screen.image

    def _loaded_map(self):
        from pokecore.gen2.ram import Memory
        memory = Memory(self.pb.memory, self.data)
        return memory.byte('wMapGroup') * 256 + memory.byte('wMapNumber')

    def _note_achievement(self, event, eid):
        if achieved(event.type, event.title):
            self.last_achievement = self.store.event(eid)

    def _shiny_reason(self, snapshot):
        return getattr(self.policy, 'shiny_missed', None)

    def _catches(self):
        return getattr(getattr(self, 'tracker', None), 'caught', None)

    def _foe_leaves(self, snapshot):
        return getattr(self.policy, 'shiny_can_leave', False)

    def _foe_hp(self, snapshot):
        return snapshot.enemy_hp

    def _balls(self, snapshot):
        master = self.data.items['MASTER_BALL']
        balls = snapshot.pockets.get('balls', ())
        return (sum(qty for item, qty in balls if item != master), sum(qty for item, qty in balls if item == master))

    def _shiny_watched(self, snapshot):
        # Battle types 3 and 6 are the catching tutorial and the Bug-Catching Contest.
        return not snapshot.bug_contest and snapshot.battle_type not in (3, 6)

    def _species_name(self, species):
        return self.data.species.get(species, {}).get('name')

    def _read(self, observe=False):
        return count_league(self.history, self.data, read_snapshot(self.pb.memory, self.data, self.frame), observe=observe)

    def _sync_options(self):
        wanted = (config.FAST_TEXT, config.BATTLE_ANIMATIONS)
        if self.options_written != wanted and not self.manual_mode:
            write_options(self.pb, self.data)
            self.options_written = wanted

    def _observe(self):
        snapshot = self._read(observe=True)
        self.snapshot = snapshot
        self._hold_evolution(snapshot.text)
        self.invalid_frame = (self.invalid_frame if self.invalid_frame is not None else self.frame) if not snapshot.valid else None
        if not snapshot.valid or not snapshot.started:
            self.stuck_frame = self.frame
            return
        self._sync_options()
        self.play_clock.seed(snapshot.playtime_seconds)
        self.store.upgrade_trade_preferences(lambda: [mon_view(mon, egg_view=True) for mon in (*snapshot.party, *snapshot.stored)])
        self.game_clock = game_clock(self.pb.memory, self.data)
        self.tracker.observe(snapshot)
        from .steps import observe_mew
        self._champion_shop(snapshot)
        self.statistics.observe(snapshot)
        if hasattr(self, 'goal_time'):
            from ..goal_time import gen2_view
            self.goal_time.observe(*gen2_view(self.policy), self.frame)
        if not self.store.read('trade_hold') and not self.preparation and not self.manual_mode:
            from . import store_observe
            events, changed = store_observe.observe(self, snapshot, self.play_clock.frames)
            for event in events:
                self._event(event, snapshot)
            if changed:
                snapshot = self.snapshot = self._read()
        if snapshot.map not in self.history['maps']:
            self.history['maps'].append(snapshot.map)
            self._event(Event('map', f'Arrived at {snapshot.map_name}', priority=2, progress='area'), snapshot)
        for dex in sorted(snapshot.owned - set(self.history['owned'])):
            self.history['owned'].append(dex)
            self._event(journal.catch(self.data, dex, self.previous, snapshot, Event), snapshot)
        from .npc_trades import completed
        if 'npc_trades' not in self.history:
            # Trades finished before this record existed are history, not news.
            completed(self.pb.memory, self.data, self.history.setdefault('npc_trades', []))
        for trade in completed(self.pb.memory, self.data, self.history['npc_trades']):
            from .activity import npc_trade
            npc_trade(self.store, trade)
            self._event(Event('trade', f'Traded {self.data.species[trade.request]["name"]} to {trade.npc} for '
                              f'{self.data.species[trade.give]["name"]}', 'An in-game trade completed on this cartridge.',
                              priority=4, species=trade.give), snapshot)
        for i, badge in enumerate(BADGES):
            if snapshot.badges & (1 << i) and not self.history['badges'] & (1 << i):
                self.history['badges'] |= 1 << i
                self._event(Event('badge', f'Earned the {badge} Badge', priority=5, progress='badge'), snapshot)
        if snapshot.hall_of_fame_count > self.history['league']:
            from .. import rewards
            rewards.earn(self.store, snapshot.hall_of_fame_count, enabled=getattr(config, 'LEAGUE_REWARDS', False))
            from .league import record
            record(self.store, self.data, snapshot)
            self.history['league'] = snapshot.hall_of_fame_count
            self._event(Event('champion', f'Champion! League victory #{snapshot.hall_of_fame_count}', priority=5,
                              progress='league'), snapshot)
        observe_mew(self.store, snapshot, self.steps.value['total'])
        before = self.previous
        self._note_league_entry(before, snapshot)
        for event in journal.events(before, snapshot, self.history, self.data, Event, self.last_battle):
            self._event(event, snapshot)
        for event in (*journal.level_ball(self.tracker, self.data, Event),
                      *journal.present(self.policy, self.data, Event),
                      *journal.savings(self.policy.menu, before, snapshot, Event),
                      *self.releases.observe(self.policy.menu, snapshot, self.data, Event, self._pc_value_text),
                      *journal.fed(self.policy.menu, snapshot, Event)):
            self._event(event, snapshot)
        from ..pcvalue import full_event, full_notice
        from .release import headroom
        # The ledger updates pc_deadlock only when it looks for room, so it can be out of date.
        free = headroom(snapshot)
        if full_notice(self.store, bool(getattr(self.policy, 'pc_deadlock', False)) and free <= 0, free):
            goal = getattr(self.policy, 'goal', None)
            self._event(full_event(self, snapshot, [getattr(goal, 'label', None)]), snapshot)
        for event in journal.party_events(before, snapshot, self.data, Event):
            self._event(event, snapshot)
        now = time.time()
        self._watch_boss(before, snapshot)
        self._watch_progress(snapshot)
        self._note_progress(snapshot, now)
        screen = hash((snapshot.tiles, snapshot.map, snapshot.x, snapshot.y, snapshot.in_battle))
        if screen != self.screen_key:
            self.screen_key, self.screen_frame = screen, self.frame
        if before and (before.map, before.x, before.y) != (snapshot.map, snapshot.x, snapshot.y) or snapshot.in_battle:
            self.stuck_frame = self.frame
        self._time_battle(snapshot)
        self.previous = snapshot

    def _note_league_entry(self, before, snapshot):
        """Keep a save on arriving at the Indigo Plateau Pokémon Center. Nobody leaves the League part way and nothing
        inside restores PP, so only this save can undo an attempt that ran out of attacks."""
        lobby = self.data.map_ids['INDIGO_PLATEAU_POKECENTER_1F']
        if not before or before.map == lobby or snapshot.map != lobby or self.store.read('trade_hold'):
            return
        try:
            self.store.write_checkpoint(self._state_bytes(), self._manifest(), name=LEAGUE_CHECKPOINT)
        except OSError:
            log.exception('cannot write the League entry checkpoint')

    def _time_battle(self, snapshot):
        """Restart the hung-battle clock each time a new opposing Pokémon enters, since a long trainer battle can outlast
        BATTLE_TIMEOUT_SECONDS. Each opponent counts once, so switching cannot keep a stuck battle alive."""
        battle_clock.note_throws(self, snapshot, balls)
        if not snapshot.in_battle:
            self.battle_frame, self.battle_opponents = None, set()
            same_battle.of(self).clear()
            return
        opponents = getattr(self, 'battle_opponents', None)
        if self.battle_frame is None or opponents is None:
            # A reload or hold that left the run in the same battle keeps the battle's start (runtime/same_battle.py).
            self.battle_frame, opponents = same_battle.of(self).land(snapshot, self.frame) or (self.frame, set())
        opponent = (snapshot.enemy_species, snapshot.enemy_level)
        if opponent not in opponents:
            if opponents:
                self.battle_frame = self.frame
            opponents.add(opponent)
        self.battle_opponents = opponents

    def _watch_boss(self, before, snapshot):
        stall = getattr(self, 'stall', None)
        if stall is None or not hasattr(self.policy, 'in_league'):
            return
        boss, blackout = boss_attempt(self.policy, self.data, before, snapshot)
        self.supervisor.watch_boss(boss, blackout, stall, getattr(self, 'loop_guard', None))

    def _note_progress(self, snapshot, now):
        """Restart the stall clocks on any achievement (Supervisor.progressed), which also starts the ladder again. A
        better copy, a catch for a linked adventure and a goal run that ended normally leave the ladder alone."""
        from .postgame import tail
        reasons = self.supervisor.progressed(snapshot, len(self.history['maps']), self.history.get('league', 0))
        invariants.achieved(self, reasons)
        kept = self.supervisor.achievements.credit(collected(self.previous, snapshot, lambda mon: tail(self.data, mon),
                                                             getattr(self.policy, 'demand', None) or {}))
        watch = getattr(self, 'goal_watch', None)
        improved = watch is not None and watch.take_kept()
        if kept or improved:
            # Durable progress only the worker can judge.
            invariants.note_progress(self)
            progress_ledger.of(self).durable('collected' if kept else 'improved')
        lived = run_ended(self, getattr(self, 'policy', None))
        if lived and not (kept or improved):
            invariants.note_progress(self)
        if reasons or kept or improved or lived:
            self.stall.progress(self.play_clock.frames, now)

    def _watch_progress(self, snapshot):
        """Restart the progress clocks and the failure streak when the run achieves something new. Tiles must not count
        from the policy's navigator: each recovery starts a fresh one, and the failure limit is never reached."""
        self.explored.add((snapshot.map, snapshot.x, snapshot.y))
        key = progress_key(len(self.explored), len(self.history['maps']), snapshot)
        # A state it was just in is no progress, as when the same two Pokémon trade places at a PC for ever.
        if key not in self.progress_keys:
            self.progress_keys.append(key)
            self.progress_frame = self.frame
            self.progress_exempt = self.play_clock.exempt
            self.stuck_frame = self.frame
            self.failure_streak = 0
            progress_ledger.of(self).active()

    def _reset_watch(self):
        """Restart the stuck clocks and the invariant counters after a reload. The battle's start is kept aside for a
        reload or hold that leaves the run in the same battle (runtime/same_battle.py)."""
        same_battle.of(self).leave(getattr(self, 'snapshot', None), getattr(self, 'battle_frame', None),
                                   getattr(self, 'battle_opponents', None), self.frame)
        self.explored = set()
        if counters := getattr(self, 'invariants', None):
            counters.reset()
        self.progress_frame = self.screen_frame = self.stuck_frame = self.last_reload_frame = self.frame
        self.progress_exempt = self.play_clock.exempt
        self.screen_key = None
        self.progress_keys = deque(maxlen=PROGRESS_KEYS)
        self.invalid_frame = self.battle_frame = self.throws = self.runs_seen = None
        self._reward_check_frame = self.frame
        # A reload rewinds the frame counter. Left at the old frame, the guards sleep until the run catches up.
        self.guard_frame = self.frame
        self.waiting = False

    def _give_up(self, why):
        """Stand down the collection rung that every reload left stuck, with the objectives under it. Returns the
        PlayClock frame the stand-down ends, or False for a story goal, which has no rung and stays stalled."""
        from .standdown import rung_key, stalled_objectives, stand_down
        policy, snapshot = getattr(self, 'policy', None), getattr(self, 'snapshot', None)
        rung, goal = getattr(policy, 'ladder_rung', None), getattr(policy, 'goal', None)
        if rung is None or not getattr(snapshot, 'started', False):
            return False
        capture.keep(self, 'give_up', why)
        # One stuck request must not keep the others waiting.
        until = stand_down(policy, rung_key(policy.ladder_pick or rung if rung == 'request' else rung))
        for key in stalled_objectives(policy, snapshot=snapshot)['keys']:
            stand_down(policy, key)
        label = goal.label if goal is not None else rung
        reloads = self.supervisor.reloads
        log.error('%s and %d reloads did not help, blocking %s for now', why, reloads, rung)
        self._event(Event('stall', f'Gave up on “{label}” for now',
                          f'{why.capitalize()} at {snapshot.map_name} and {reloads} reloads did not '
                          'help, so it waits while other goals run.', priority=HIGH), snapshot)
        policy.goal, policy.ladder_rung, policy.ladder_record = None, None, None
        policy.pick = policy.pick_offer = None
        drop_menu(policy)
        self._reset_watch()
        return until

    def _sets_aside(self, why):
        """The source of the stalled goal, or None when it cannot be set aside. Only the collection's goal can. Standing
        down gets no story goal, battle, glitch or League run going."""
        from .collection import RUNGS
        policy, snapshot = getattr(self, 'policy', None), getattr(self, 'snapshot', None)
        goal, picked = getattr(policy, 'goal', None), getattr(policy, 'picked', None)
        if why not in PARKS or goal is None or snapshot is None or picked is None:
            return None
        if picked[0] not in PARK_SOURCES and picked[0] not in RUNGS or picked[1] != goal.key:
            return None
        if not (getattr(snapshot, 'valid', False) and getattr(snapshot, 'started', False)):
            return None
        return None if getattr(snapshot, 'in_battle', 0) or policy.in_league(snapshot) else picked[0]

    def _parking(self, why):
        """A function that sets the stalled goal aside in place of a reload, or None when it cannot be."""
        from .standdown import stalled_objectives
        source = Emulator._sets_aside(self, why)
        stalled = stalled_objectives(self.policy, source, self.snapshot) if source else {'keys': []}
        return (lambda: Emulator._park(self, PARKS[why], stalled)) if stalled['keys'] else None

    def _park(self, failure, stalled):
        """Set the collection's goal aside for ``failure``. The run keeps everything it did since the last save."""
        from .standdown import carry_over
        policy, snapshot = self.policy, self.snapshot
        label = policy.goal.label
        carry_over(policy, stalled, failure=failure.kind)
        log.warning('%s at %s %s, %s, setting %s aside, step %s', failure.detail, snapshot.map_name, snapshot.x, snapshot.y,
                    label, type(policy.menu).__name__ if policy.menu else policy.mode)
        self._event(Event('stall', f'Set aside: {label}',
                          f'{failure.detail.capitalize()} at {snapshot.map_name}, so it waits while other goals '
                          'run and comes back later.', priority=LOW), snapshot)
        # An open talk keeps the goal it began under (Policy.step), so the pick goes too.
        policy.goal = policy.pick = policy.pick_offer = None
        drop_menu(policy)
        self.failure_streak = 0
        self._reset_watch()
        return True

    def _looping(self):
        """The loop guard's last answer, or None. Only the guard check scans, on the emulator thread, so the status page
        cannot move a scan to a frame a replay would not reach."""
        guard = getattr(self, 'loop_guard', None)
        return guard.reason if guard else None

    def _unstick(self, since_frame, why):
        Gen2Unstick(self, since_frame, why).run()

    def _check_guards(self):
        if self.paused or self.manual_mode or self.preparation or self.store.read('trade_hold'):
            self.stuck_frame = self.screen_frame = self.progress_frame = self.frame
            self.progress_exempt = self.play_clock.exempt
            return
        if guard := getattr(self, 'loop_guard', None):
            guard.looping(self.store)
            if why := guard.take_trip():
                capture.keep(self, 'loop', why)
        snapshot = self.snapshot
        if snapshot is None or self.frame - self.last_reload_frame < 3600:
            return
        idle = self.policy.idle(snapshot)
        waiting = idle or bool(self.policy.waiting(snapshot))
        # The cartridge clock's longest gate is a weekday, so a named clock wait past a game week is a wrong one.
        named = waiting and named_on_ladder(self.policy)
        if named and not self.stall.waits(self.play_clock.frames, named):
            idle = waiting = False
        if idle:
            # A planned wait for the cartridge clock. A reload would only rewind the adventure.
            self.stuck_frame = self.screen_frame = self.progress_frame = self.frame
            self.progress_exempt = self.play_clock.exempt
            self.stall.frame = None
            self.waiting = True
            progress_ledger.of(self).hidden('idle')
            return
        # A patrol earns no progress, so its progress clocks restart. One that stops moving still trips the stuck checks.
        self.waiting = waiting
        if self.waiting:
            self.progress_frame = self.frame
            self.progress_exempt = self.play_clock.exempt
            self.stall.frame = None
            progress_ledger.of(self).hidden('waiting')
        limit, frame = config.STUCK_RELOAD_SECONDS * 60, self.frame
        failure = self.policy.take_failure()
        if failure:
            self.failure_streak += 1
            log.warning('policy gave up: %s', failure)
        if self.invalid_frame is not None and frame - self.invalid_frame > 600:
            self._unstick(self.invalid_frame, 'game state glitched')
        elif self.failure_streak >= 3:
            self._unstick(self.stuck_frame, 'a menu task kept failing')
        elif (self.battle_frame is not None and frame - same_battle.of(self).timed_from(battle_clock.timed_from(self))
              > config.BATTLE_TIMEOUT_SECONDS * 60):
            self._unstick(self.battle_frame, NEVER_ENDED)
        elif self.battle_frame is not None and self.policy.hopeless_battle(snapshot):
            self._unstick(self.battle_frame, CANNOT_END)
        elif frame - self.stuck_frame > limit:
            self._unstick(self.stuck_frame, 'stuck')
        elif frame - self.progress_frame - (self.play_clock.exempt - self.progress_exempt) > 3 * limit:
            # A healthy hunt's frames are exempt (invariants.spare).
            self._unstick(self.progress_frame, NO_PROGRESS)
        elif frame - self.screen_frame >= SCREEN_FRAMES and not getattr(snapshot, 'in_battle', 0):
            # In battle a back-out would cut across the stages of runtime/battle_still.py.
            level = back_out(self.policy)
            self.screen_frame = frame
            log.warning('the screen has not changed for %d frames, recovery level %d', SCREEN_FRAMES, level)
        self._check_stall()

    def _take_control(self, name):
        drop_menu(self.policy)
        self.policy.on_restore()

    def _resume(self):
        self.policy.on_restore()

    def _flush_before_restart(self):
        self.steps.flush(force=True)
        self.statistics.flush(self.snapshot)

    def _new_game(self):
        """The rows the new game starts with, which the restart's transaction writes. The trade and reward barriers stay,
        so a named checkpoint from before a trade or a gift still cannot load."""
        from .. import adventure_records, shiny
        from .tracking import CAPTURES, new_ledger
        return {'play_clock': PlayClock().state_dict(), CAPTURES: new_ledger(True), shiny.GEN2_KEY: shiny.fresh(True),
                adventure_records.KEY: adventure_records.fresh()}

    def _start_new_game(self):
        """Boot the committed new game. Nothing in memory may hold state of the old one."""
        from ..goal_time import GoalTime
        from .legendary import Recovery
        from .statistics import Statistics
        from .tracking import Tracker
        self.pb.stop(save=False)
        self.tracker = Tracker(self.store, self.data, fresh=True)
        self.statistics = Statistics(self.store, clock=lambda: self.play_clock.status())
        self.goal_time = GoalTime(self.store)
        self.legendary_recovery = Recovery()
        self.pb = self._boot(tracer=getattr(self, 'tracer', None))
        self._sync_clock()
        self.options_written = None
        self.frame = 0
        self.previous = self.snapshot = None
        self.history = new_history()
        from ..planning.losses import LastBattle
        self.last_battle = LastBattle()
        # The restart's transaction dropped the old seed, so this draws a new one.
        self.adventure_seed = seeds.adventure_seed(self.store)
        self.policy = Policy(self.data, seed=self.adventure_seed, starter=config.STARTER)
        self.policy.goal_watch = getattr(self, 'goal_watch', None)
        self.store.attach(self.policy, 2)
        self.play_clock = PlayClock()
        self.paused = self.manual_mode = False
        # The old run's bests, reload streak and watch clocks would hold the new one stalled for good.
        self.supervisor = Supervisor(self.store)
        self.loop_guard = LoopGuard(lambda: self.play_clock.frames, replaying=lambda: self.supervisor.reloads > 0)
        self.invariants = invariants.worker(self, 2)
        self.stall = StallWatch(config.STALL_ALERT_GAME_MINUTES, config.STALL_ALERT_REAL_MINUTES,
                                config.STALL_ALERT_REPEAT_HOURS)
        self._reset_watch()
        self._autosave()

    def _game_loop(self):
        return GameLoop(self, Decider(lambda: self.play_clock.frames, wait=GEN2_WAIT), self._tick, guards=self._check_guards,
                        autosave=self._autosave, ready=lambda: not getattr(self.policy, 'backing_out', False))

    def _next_action(self, loop):
        if self.store.read('trade_hold'):
            self._rest(0.03)
            return False
        if self._delivered():
            return False
        if self.preparation and not self.paused:
            snapshot = self._read()
            loop.pending = [self.preparation.step(snapshot)]
            # A finished preparation clears itself in its step, so it can be None here.
            invariants.count(self, snapshot, self.preparation and self.preparation.state)
            return True
        if self._by_hand(loop):
            return True
        if self.paused:
            self._rest(0.03)
            return False
        snapshot = self._read()
        loop.decide(snapshot)
        invariants.count(self, snapshot)
        self._report_missed_shiny(snapshot)
        self._report_marathon(snapshot)
        self._report_plans(snapshot)
        return True

    def _delivered(self):
        """Look every 300 frames for a gift that is due. True when one changed the game."""
        if self.frame - getattr(self, '_reward_check_frame', -300) < 300:
            return False
        from .rewards import deliver
        from .celebi import activate
        self._reward_check_frame = self.frame
        return activate(self) or deliver(self)

    def status(self):
        from ..pcvalue import boxes_full
        from ..stall_truth import observe_help
        from .release import room
        from ..progress_events import paged, trained
        held, frames, snapshot = self.paused or self.manual_mode, self.play_clock.frames, self.snapshot
        shared = dict(held=held, waiting=self.waiting, loop=None if held else Emulator._looping(self))

        def full():
            return boxes_full(getattr(self.policy, 'boxes_full', False), room(self.policy, snapshot) if snapshot else None)
        # The party slot in training and the level it trains to, for the Stats page.
        trainee, goal = trained(paged(self, self.store), snapshot.party if snapshot else ())
        return {**self._shared_status(), 'generation': 2,
                'strategy': {**self.policy.details(), 'trainee': trainee, 'trainee_goal': goal},
                'game': state_view(snapshot, egg_view=True) if snapshot else None,
                'clock': getattr(self, 'game_clock', None), 'areas_discovered': len(self.history['maps']),
                'glitched': self.invalid_frame is not None and self.frame - self.invalid_frame > 300,
                'help_request': observe_help(self, self.supervisor.help_request(
                    self.stall, frames, full=full, action=self.policy.mode, invariant=invariants.help_request(self),
                    battle=same_battle.of(self).refused, **shared)),
                'progress': self.supervisor.progress(
                    self.stall, frames, time.time(), achievement=self.last_achievement, glitched=self.invalid_frame is not None,
                    last_reload=self.last_reload, mode=self.policy.mode, **shared)}

    def _pc_value_text(self, snapshot, mon):
        if not hasattr(self.policy, 'pc_rated'):
            return ''
        from ..pcvalue import farewell
        member, rated = journal._member(mon), self.policy.pc_rated(snapshot)
        row = next((row for row in rated if not row.entry.egg and journal._member(row.entry.record) == member), None)
        return farewell(rated, row) if row else ''

    _headroom = staticmethod(headroom)

    @staticmethod
    def _identity(mon):
        from .release import _keys
        return _keys(mon)[0]

    @staticmethod
    def _request_slots(snapshot, key):
        from .release import request_slots
        return request_slots(snapshot, key)

    def set_trade_preference(self, key, state):
        from ..trade.preferences import update
        from .web import live_status
        return self.call(lambda: update(self.store, live_status(self.status().get('game'),
                                                              self.policy.details()['collection']), key, state))
