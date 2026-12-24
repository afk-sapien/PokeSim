"""Managed Gen II runtime with isolated saves, manual input and policy control."""
from __future__ import annotations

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
from ..loop_errors import loop_failed
from ..play_clock import PlayClock
from ..runtime import battle_clock, capture, trace
from ..runtime.emulator import (BEFORE_LOAD_CHECKPOINT, BEFORE_RESTART_CHECKPOINT,  # noqa: F401
                                LEAGUE_CHECKPOINT, MANUAL_QUEUE, EmulatorBase)
from ..runtime.game_loop import GEN2_WAIT, Decider, GameLoop
from ..runtime.policy import BUTTONS, Action
from ..runtime.reload import FRAMES_PER_SECOND, reload_target  # noqa: F401
from ..planning import decide
from ..runtime import ledger as progress_ledger
from ..runtime.supervision import (CANNOT_END, GIVE_UP, HOLD, NEVER_ENDED, NO_PROGRESS, PARK, REPEAT_LOADS,
                                   Supervisor, battle_key)
from ..runtime.supervision import hold_report, report as stuck_report
from ..stalls import KEY as STALL_KEY, LoopGuard, StallWatch, collected, run_ended, worker_watch
from pokecore.gen2.clock import boot, clock_elapsed, follow_game_time, host_elapsed, rebase_to_host
from pokecore.emulator_state import validate_runtime
from .adapter import SCREEN_FRAMES, cartridge_game_data, new_history, write_options
from .collection import named_on_ladder
from . import journal
from ..runtime import same_battle
from .ledger import balls
from .menus import drop_menu, gives_up
from .policy import Policy, back_out
from .release import headroom
from pokecore.gen2.ram import BADGES, read_snapshot
from .store_stock import StoreStock
from .views import mon_view, state_view

log = logging.getLogger('pokesim.gen2')

# The running cartridge clock's latest reading, in seconds since its zero point (see core.clock_elapsed).
CLOCK_KEY = 'gen2-clock-v1'


# pret engine/events/halloffame.asm: the cartridge stops counting Hall of Fame entries at
# HOF_MASTER_COUNT, so every League win after the 200th leaves wHallOfFameCount where it is.
HOF_MASTER_COUNT = 200


def count_league(history, data, snapshot, *, observe=True):
    """Return the snapshot with the League wins the cartridge no longer counts added back.

    Reaching the Hall of Fame from Lance's Room with the count already at the cap is a win the
    cartridge drops. The run then saw no new victory, so its League loop waited for one forever
    and the stall alert fired every few hours. The visit is kept in the history so a reload
    rewinds it along with the count. Only the observation loop records a win. Other reads only
    add the wins already recorded.
    """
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
    """The Gen II part of the day: Morning 4:00-9:59, Day 10:00-17:59, Night 18:00-3:59."""
    return 'Morning' if MORNING_HOUR <= hour < DAY_HOUR else 'Day' if DAY_HOUR <= hour < NIGHT_HOUR else 'Night'


def game_clock(memory, data):
    """The in-game clock as the game last worked it out: weekday, hour, minute and part of the day.

    The game copies the cartridge clock plus its own saved offsets into these bytes as it runs,
    so this is a few memory reads with no emulator stepping.
    """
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
# The first stall of the collection's goal sets it aside in place of a reload, and a second stall before
# any new progress reloads as before (runtime/supervision.py).
RELOAD_AFTER_PARK = True
# The stalls that can set the goal that stopped aside, and the failure each one records.
PARKS = {'stuck': decide.STUCK, NO_PROGRESS: decide.NO_PROGRESS, 'a menu task kept failing': decide.MENU_FAILED}
# The pipeline sources of the collection's goal besides its rungs: an activity under way, and the Day Care
# walk or the patrol when no rung has work.
PARK_SOURCES = frozenset({'holds', 'collection'})


@dataclass(frozen=True)
class Event:
    type: str
    title: str
    body: str = ''
    priority: int = 3
    notable: bool = True
    # The Pokédex number of the Pokémon a receive or release is about, for its progress row.
    species: int | None = None
    # The progress_events kind this entry also writes, such as ``dex`` or ``badge``, or empty.
    progress: str = ''
    # For an ``item`` row, whether the item was needed: True for a key item or HM, False for a purchase.
    needed: bool | None = None
    # For a level gain's row, the Pokémon's identity (progress_events.mon_identity) and its new level.
    identity: str | None = None
    score: int | None = None
    # Run inside the transaction that writes the entry, for state that must be kept with it or not at all.
    on_write: Callable[[], None] | None = None
    # JSON text for the entry's detail column, such as an evolution's species pair (Store.MILESTONE_KIND), or None.
    detail: str | None = None



def boss_attempt(policy, data, before, snapshot):
    """The boss a Gold, Silver or Crystal run is attempting in ``snapshot``, by the key its losses are
    kept under, or None, and whether the party blacked out since ``before`` (Supervisor.watch_boss).

    An attempt runs while the party is inside the League or in the room of the boss its goal names.
    """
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


def progress_key(tiles, maps, snapshot):
    """What must change within the no-progress limit for a run to count as getting somewhere.

    Hit points and PP move during a battle that never ends, so they are not progress. The Day Care
    walk can outlast the limit with nothing else changing, so it counts two things that end:

    - An egg keeps its species, level and experience when it hatches, and walking one to hatching
      takes longer than the limit for many species. Each egg cycle counts, the friendship byte that
      drops every 256 steps until the egg hatches.
    - While a compatible pair waits for an egg, every step is another draw at it, and a poorly
      matched pair can take longer than the limit to make one. The cartridge clears the flag once
      the egg is made, so steps stop counting after that.

    The party counts as a set of members, not in slot order. A swap moves no one forward, and two steps
    that undid each other's swap read as progress forever.
    """
    return (tiles, maps, snapshot.event_flags, snapshot.badges, snapshot.owned, snapshot.items,
            tuple(sorted((mon.species, mon.level, mon.experience, mon.egg, mon.friendship if mon.egg else None)
                         for mon in snapshot.party)),
            snapshot.step_count if snapshot.breeding_compatible else None)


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
        # The newest autosave's manifest gives the policy its state, and the journal its history, when it loads.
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
        # A reset replaces the clock, so the store asks for the current one each time.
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
        self.progress_key = None
        self.explored = set()
        # A worker restart goes on with the quiet stretch, so the watchdog's no_progress still comes.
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
        # The battle the journal's blackout row names (journal.events), kept apart from the policy's own.
        self.last_battle = LastBattle()
        self.last_achievement = next(iter(store.events(limit=1)), None)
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
        """Boot the cartridge with the trackers attached. The game's own boots pass its ``tracer``, so
        a clone booted for a trade or reward check never joins the trace."""
        # Save states own both SRAM and RTC. Shared ROM assets never own save files.
        from ..randomized import rom_stream
        pb = boot(rom_stream(self.rom), sound=True)
        if tracer is not None:
            # Before the trackers register their hooks, so the trace knows every hook.
            tracer.attach(pb)
        # Game time from the first frame. The reading belongs to no adventure yet: a loaded state
        # or _sync_clock sets it before the policy plays.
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
        """Observe the Champion counter (store_observe.shop) and journal the purchases that landed."""
        from . import champion_shop, store_observe
        for item, count, price in store_observe.shop(self, snapshot):
            name = champion_shop.label(self.data, item)
            self._event(Event('item', f'Bought {f"{count} × " if count > 1 else ""}{name}',
                              f'Spent ₽{price * count:,} at the Goldenrod Dept. Store Champion counter. '
                              'The purchase went through the cartridge BUY menu into the bag.', priority=3,
                              progress='item', needed=False), snapshot)

    def _remember_clock(self, elapsed):
        """Store the running clock's reading, so no restart, reload or trade can go back before it.

        Callers pass the live reading, which only moves forward with frames unless the game itself
        writes the clock registers: it zeroes the clock on a blank cartridge and takes 140 days off
        once the day counter reaches 140. Those writes are the game's time, so the newest reading
        replaces the stored one even when it is lower. Keeping the largest instead would put the
        clock back to before such a write on the next restart, and the game would see its time rewind.
        """
        self.store.set(CLOCK_KEY, {'elapsed': elapsed})

    def _clock_reading(self):
        """Seconds the running cartridge clock shows, or None before it belongs to an adventure."""
        return clock_elapsed(self.pb) if getattr(self, '_clock_live', False) else None

    def _sync_clock(self, metadata=None, running=None, fresh=False):
        """Lock the cartridge clock to game time at the furthest reading this adventure has seen.

        Gen II reads a clock earlier than its saved time as a reset, so the clock resumes from the
        largest of the stored reading, the checkpoint's own reading and the reading just before a
        reload. ``fresh`` adds what the state shows on the host clock, for a trade result made a
        moment ago on unlocked copies. A save from before game time existed has none of these and
        keeps the reading it had on the host clock, which then moves on with frames.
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
        # Any failure before the thread runs, such as a Core capability error, would otherwise leave
        # the booted emulator open with nothing to stop it.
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

    def _report_pin(self, snapshot):
        """Write a pin the planner dropped to the journal."""
        from ..events import Event as Entry
        rows = getattr(self.policy, 'pin_events', None)
        if not isinstance(rows, list) or not rows:
            return
        self.policy.pin_events = []
        for row in rows:
            self._event(Entry(**row), snapshot)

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

    def _shot_png(self):
        output = io.BytesIO()
        image = self.pb.screen.image
        image.save(output, format='PNG')
        # Gold and Silver flash a single colour between screens. A thumbnail keeps the last picture.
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
        # The raw state keeps only the clock's zero point. Rebasing it on the host clock first means
        # an unlocked copy (a cable session or a save export) reads this game time or later.
        rebase_to_host(self.pb)

    def _manifest_fields(self):
        return {'generation': 2, 'pb': self.pb, 'history': self.history}

    def _autosave(self, trade_prepare=False):
        if self.store.get('trade_hold') and not trade_prepare:
            return
        # Remember the clock even when no checkpoint follows, so a crash never resumes before it.
        if getattr(self, '_clock_live', False):
            self._remember_clock(clock_elapsed(self.pb))
        # So is the PlayClock that a hold's deadline counts, or a restart in a held battle loses its grace.
        # So is the quiet stretch, so a worker restart goes on with it, in the same transaction as the clock.
        with self.store.transaction():
            self.store.set('play_clock', self.play_clock.state_dict())
            if (stall := getattr(self, 'stall', None)) is not None:
                self.store.set(STALL_KEY, stall.state_dict())
            self.store.set(same_battle.KEY, same_battle.kept(self))
        # The goals' stand-downs and budgets sit beside the clock they count on, not in the save.
        self.policy.monitor_tables.flush()
        if self.snapshot is not None and not self.snapshot.valid:
            return
        # A save taken while backing out of a screen no plan owns would only bring the run back there.
        if not trade_prepare and getattr(self.policy, 'backing_out', False):
            return
        # A save keeps the policy's menu alone. Loaded, a preparation's open release would have no task to back out.
        if gives_up(getattr(getattr(self, 'preparation', None), 'menu', None)):
            return
        # Keep older saves intact while the run is wedged so a reload has somewhere good to go.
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
        # A raw state restores the clock's zero point but not the lock, so lock again at the furthest reading.
        self._sync_clock(metadata, running, fresh=fresh)
        for button in BUTTONS:
            self.pb.button_release(button)
        self.frame = metadata.get('frame', 0)
        # The load clears the pin, which belongs to the moment it was set, and discards in-flight actions.
        self.policy.load_state_dict(metadata.get('policy_state', {}))
        self.play_clock.restore(metadata.get('play_clock'))
        # A League gift, legendary return or event return delivered after this save is not in it, so its claim opens again.
        from .. import rewards
        rewards.rewound(self.store, metadata)
        if 'gen2_history' in metadata:
            # A reload keeps the areas this game has entered, so a replay journals no area again. The sweep
            # reads the newest area row as progress before the League (app/progress_sweep.py).
            entered = getattr(self, 'history', None) or new_history()
            self.history = metadata['gen2_history']
            self.history['maps'] += [area for area in entered['maps'] if area not in self.history['maps']]
        else:
            if not getattr(self, 'history_loaded', True):
                # A manifest from before 2026-10-16 carries no history. A rewind keeps the current game's,
                # and a boot takes the last copy the autosaves kept in kv, so the journal does not announce
                # every map, catch and badge again.
                self.history = self.store.get('gen2-history', new_history())
            # Without its own history the save's League count cannot be matched to the wins kept
            # past the cartridge's cap, and adding them to an older count would invent victories.
            self.history.pop('capped_wins', None)
            self.history.pop('league_attempt', None)
        self.history_loaded = True
        self.previous = None
        self.statistics.previous = None
        from .legendary import Recovery
        self.legendary_recovery = Recovery(metadata.get('legendary_recovery'))
        self.snapshot = self._read()
        # A restart empties the gift ledger. Loading a game from before it would otherwise count
        # every earlier League win as new on the next win, and pay each gift out again.
        rewards.initialize(self.store, self.snapshot.hall_of_fame_count if self.snapshot else 0)
        self.audio.clear()
        self.options_written = None
        self._reset_watch()
        self._publish_frame()

    def _report_marathon(self, snapshot):
        """Write the Johto Marathon's start and finish to the journal, each with a screenshot, then let the goal
        watch take the running goal, through the step a headless run takes too (invariants.reported)."""
        invariants.reported(self, snapshot, lambda event: self._event(event, snapshot))

    def _event(self, event, snapshot):
        shot = self._shot_png()
        # Timeline-only entries such as faints and first sightings keep a picture but no save, as in Red, Blue and Yellow.
        self._journal(event, snapshot, shot, self._state_bytes() if event.notable else None)

    def _note_achievement(self, event, eid):
        if event.type not in journal.NOT_PROGRESS:
            self.last_achievement = self.store.event(eid)

    def _shiny_reason(self, snapshot):
        return getattr(self.policy, 'shiny_missed', None)

    def _catches(self):
        return getattr(getattr(self, 'tracker', None), 'caught', None)

    def _foe_leaves(self, snapshot):
        reads = getattr(self.policy, 'reads', None)
        return reads is not None and self.policy.foe_can_leave(reads.battle, reads.enemy)

    def _foe_hp(self, snapshot):
        return snapshot.enemy_hp

    def _balls(self, snapshot):
        master = self.data.items['MASTER_BALL']
        balls = snapshot.pockets.get('balls', ())
        return (sum(qty for item, qty in balls if item != master), sum(qty for item, qty in balls if item == master))

    def _shiny_watched(self, snapshot):
        # The Bug-Catching Contest and the catching tutorial end their own way.
        return not snapshot.bug_contest and snapshot.battle_type not in (3, 6)

    def _species_name(self, species):
        return self.data.species.get(species, {}).get('name')

    def _read(self, observe=False):
        return count_league(self.history, self.data, read_snapshot(self.pb.memory, self.data, self.frame), observe=observe)

    def _sync_options(self):
        """Write the options byte after each load, and again when a play setting it holds changes."""
        wanted = (config.FAST_TEXT, config.BATTLE_ANIMATIONS)
        if self.options_written != wanted and not self.manual_mode:
            write_options(self.pb, self.data)
            self.options_written = wanted

    def _observe(self):
        snapshot = self._read(observe=True)
        self.snapshot = snapshot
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
        if not self.store.get('trade_hold') and not self.preparation and not self.manual_mode:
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
        for event in self.releases.observe(self.policy.menu, snapshot, self.data, Event, self._pc_value_text):
            self._event(event, snapshot)
        from ..pcvalue import full_alert, full_notice
        from .release import headroom
        # The ledger sets the flag only when it looks for room, so a box with room again clears it here.
        free = headroom(snapshot)
        if full_notice(self.store, bool(getattr(self.policy, 'pc_deadlock', False)) and free <= 0, free):
            goal = getattr(self.policy, 'goal', None)
            text = full_alert(getattr(snapshot, 'box_counts', ()), [getattr(goal, 'label', None)])
            self._event(Event('pc_full', 'PC full', f'{text} Release or unlock one from the PC tab.',
                              priority=HIGH), snapshot)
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
        """Keep a save on arriving at the Indigo Plateau Pokémon Center, the way into the League.

        Nobody leaves the League part way and nothing inside restores PP, so this is the save that
        can undo an attempt that ran out of attacks.
        """
        lobby = self.data.map_ids['INDIGO_PLATEAU_POKECENTER_1F']
        if not before or before.map == lobby or snapshot.map != lobby or self.store.get('trade_hold'):
            return
        try:
            self.store.write_checkpoint(self._state_bytes(), self._manifest(), name=LEAGUE_CHECKPOINT)
        except OSError:
            log.exception('cannot write the League entry checkpoint')

    def _time_battle(self, snapshot):
        """Restart the hung-battle clock each time a new opposing Pokémon enters.

        A long trainer battle, like Red's six Pokémon against an underlevelled team, can outlast
        BATTLE_TIMEOUT_SECONDS while still knocking out opponents. Only a battle that stops
        bringing out new opponents is hung. Each opponent counts once, so switching cannot
        keep a stuck battle alive forever. A ball thrown restarts the clock the timeout counts as
        well, in every generation (runtime.battle_clock).
        """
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
        """Hold back the progress of a boss attempt, which a loss drops (Supervisor.watch_boss)."""
        stall = getattr(self, 'stall', None)
        if stall is None or not hasattr(self.policy, 'in_league'):
            return
        boss, blackout = boss_attempt(self.policy, self.data, before, snapshot)
        self.supervisor.watch_boss(boss, blackout, stall, getattr(self, 'loop_guard', None))

    def _note_progress(self, snapshot, now):
        """Restart the stall clocks on any achievement (Supervisor.progressed), which also starts the
        ladder again. A better copy caught, a catch for a linked adventure (stalls.collected) and any copy
        that wrote an improve row (GoalWatch.take_kept) restart the stall clock and leave the ladder alone. So
        does a goal run that ended normally (stalls.run_ended), such as a Battle Tower challenge played to its
        end, which also ends quiet_unclimbed's stretch and leaves the progress ledger's."""
        from .postgame import tail
        reasons = self.supervisor.progressed(snapshot, len(self.history['maps']), self.history.get('league', 0))
        invariants.achieved(self, reasons)
        kept = self.supervisor.achievements.credit(collected(self.previous, snapshot, lambda mon: tail(self.data, mon),
                                                             getattr(self.policy, 'demand', None) or {}))
        watch = getattr(self, 'goal_watch', None)
        improved = watch is not None and watch.take_kept()
        if kept or improved:
            # Durable progress only the worker can judge, so quiet_unclimbed's stretch and the ledger's end here too.
            invariants.note_progress(self)
            progress_ledger.of(self).durable('collected' if kept else 'improved')
        lived = run_ended(self, getattr(self, 'policy', None))
        if lived and not (kept or improved):
            invariants.note_progress(self)
        if reasons or kept or improved or lived:
            self.stall.progress(self.play_clock.frames, now)

    def _watch_progress(self, snapshot):
        """Restart the progress clocks and the failure streak when the run achieves something new.

        Tiles stepped on count from this record, not from the policy's navigator. Each policy recovery
        starts a fresh navigator, so its first tile looked new after every failure. A goal that failed
        for want of a route then never reached the failure limit, and a Crystal run kept failing at the
        Battle Tower for hours without a reload.
        """
        self.explored.add((snapshot.map, snapshot.x, snapshot.y))
        key = progress_key(len(self.explored), len(self.history['maps']), snapshot)
        if key != self.progress_key:
            self.progress_key, self.progress_frame = key, self.frame
            self.progress_exempt = self.play_clock.exempt
            self.stuck_frame = self.frame
            self.failure_streak = 0
            # A new key is activity, not durable progress, for the progress ledger.
            progress_ledger.of(self).active()

    def _reset_watch(self):
        """Restart the stuck clocks after a reload, which also rewinds the frame counter, and the invariant
        counters' reads of the policy and party it restored. The goal runs ended are counted afresh from the
        restored policy, so a reload never counts as one (stalls.run_ended). The battle's start is cleared
        too, and kept aside for a reload or hold that leaves the run in the same battle (runtime/same_battle.py)."""
        same_battle.of(self).leave(getattr(self, 'snapshot', None), getattr(self, 'battle_frame', None),
                                   getattr(self, 'battle_opponents', None), self.frame)
        self.explored = set()
        if counters := getattr(self, 'invariants', None):
            counters.reset()
        self.progress_frame = self.screen_frame = self.stuck_frame = self.last_reload_frame = self.frame
        self.progress_exempt = self.play_clock.exempt
        self.screen_key = self.progress_key = None
        self.invalid_frame = self.battle_frame = self.throws = self.runs_seen = None
        self._reward_check_frame = self.frame
        # A reload rewinds the frame counter, so the next guard check must be due from the restored
        # frame. Left at the old frame, the guards slept until the run caught up, a clock wait was
        # never seen and its progress clock never restarted, and the first check then reloaded it.
        self.guard_frame = self.frame
        self.waiting = False

    def _give_up(self, why):
        """Block the collection rung that every reload left stuck, so the next goal runs instead.

        The rung and the objectives under it stand down (standdown.py) and come back later, and the
        reloads start over for whatever runs next. A story goal has no rung to block, so it stays
        flagged as stalled. It returns the PlayClock frame the rung's stand-down ends, which the status's
        help request waits for after a give-up for a third load of one save (Supervisor.climb).
        """
        from .standdown import rung_key, stalled_objectives, stand_down
        policy, snapshot = getattr(self, 'policy', None), getattr(self, 'snapshot', None)
        rung, goal = getattr(policy, 'ladder_rung', None), getattr(policy, 'goal', None)
        if rung is None or not getattr(snapshot, 'started', False):
            return False
        capture.keep(self, 'give_up', why)
        until = stand_down(policy, rung_key(rung))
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

    def _parking(self, why):
        """How a stall for ``why`` sets the goal that stopped aside in place of a reload, or None when it cannot.

        Only the collection's goal parks: the activity under way or a rung's goal, when the last decision
        picked it, it is still the goal and it has objectives of its own to stand down. A park never sets
        aside another goal's (standdown.stalled_objectives). A story goal, a battle, a glitch and the League
        reload as before, since standing down gets none of them going.
        """
        from .collection import RUNGS
        failure = PARKS.get(why)
        policy, snapshot = getattr(self, 'policy', None), getattr(self, 'snapshot', None)
        goal, picked = getattr(policy, 'goal', None), getattr(policy, 'picked', None)
        if failure is None or goal is None or snapshot is None or picked is None:
            return None
        if picked[0] not in PARK_SOURCES and picked[0] not in RUNGS or picked[1] != goal.key:
            return None
        if not (getattr(snapshot, 'valid', False) and getattr(snapshot, 'started', False)):
            return None
        if getattr(snapshot, 'in_battle', 0) or policy.in_league(snapshot):
            return None
        from .standdown import stalled_objectives
        stalled = stalled_objectives(policy, picked[0], snapshot)
        if not stalled['keys']:
            return None
        return lambda: Emulator._park(self, failure, stalled)

    def _park(self, failure, stalled):
        """Set the collection's goal aside for ``failure`` and let the next decision pick again, with no reload.

        Its objectives stand down with the failure as a reload's would (standdown.carry_over), and each
        comes back once its stand-down on the PlayClock runs out (standdown.STAND_DOWN). The run keeps
        everything it did since the last save.
        """
        from .standdown import carry_over
        policy, snapshot = self.policy, self.snapshot
        label = policy.goal.label
        carry_over(policy, stalled, failure=failure.kind)
        log.warning('%s, setting %s aside', failure.detail, label)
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
        """Why the loop guard saw the same gift and release repeating, or None.

        This is the answer of the last scan. Only the guard check scans, on the emulator thread, so
        the status page cannot move a scan to a frame a replay would not reach.
        """
        guard = getattr(self, 'loop_guard', None)
        return guard.reason if guard else None

    def _unstick(self, since_frame, why):
        """Set the collection's goal that stopped aside, or go back to an autosave from before the trouble
        started, or power-cycle a game still in its intro when there is none."""
        from ..planning.pin import STUCK
        from .collection import league_run_under_way
        pinned = Emulator._drop_pin(self, STUCK)
        # A reload out of a boss attempt loses it, so the progress it made does not start the ladder again.
        self.supervisor.lost(getattr(self, 'stall', None), getattr(self, 'loop_guard', None))
        rung = self.supervisor.climb(why, lambda: Emulator._give_up(self, why), looping=lambda: Emulator._looping(self),
                                     in_league=lambda: self.snapshot is not None and self.policy.in_league(self.snapshot),
                                     park=Emulator._parking(self, why), reload_after_park=RELOAD_AFTER_PARK,
                                     battle=lambda: battle_key(self.snapshot),
                                     call_off=lambda: league_run_under_way(self.policy),
                                     entry=lambda: Emulator._league_entry(self) is not None,
                                     place=lambda: self.snapshot.map_name, played=lambda: self.play_clock.frames,
                                     target=lambda: getattr(Emulator._reload_saves(self, since_frame, False, why)[2],
                                                            'name', None))
        invariants.note_climb(self, rung.kind)
        if rung.kind in (GIVE_UP, PARK):
            return
        if rung.kind == HOLD:
            # Reloading again would only replay the same trouble. Leave the run as it is, flagged as
            # stalled, and say so once rather than at every guard check.
            if rung.first and rung.repeat:
                log.error('%s in the battle the last reload left, not reloading again', why)
                capture.keep(self, 'repeat', why)
            elif rung.first:
                log.error('%s and %d reloads did not help, not reloading again', why, rung.reloads)
            if rung.row:
                # Marked in the row's own transaction, as in Red, Blue and Yellow.
                self._event(Event('stall', *hold_report(self.supervisor.hold), priority=HIGH,
                                  on_write=lambda: self.supervisor.wrote(rung)), self.snapshot)
            self._reset_watch()
            return
        if rung.call_off:
            # The same battle came back, so this restart from the entry save only calls the run off. It is
            # a repeat all the same, and keeps the one capture, of the battle, before the restart leaves it.
            log.error('%s in the battle the last reload left, restarting once more to call the League run off', why)
            capture.keep(self, 'repeat', why)
        all_saves, saves, target, entry = Emulator._reload_saves(self, since_frame, rung.league, why)
        same = same_battle.of(self)
        if entry is None and same.spent(self.snapshot):
            # Reloads keep landing back in this battle, so this one goes to the newest save from before it, or,
            # when that is older than any reload goes back, nowhere, and the battle backstop keeps at it.
            before, refused = same.save_before(self)
            if before is None:
                same.refuse(refused)
                self._reset_watch()
                return
            target, saves = before, [before]
        stuck = self.snapshot
        # A restart from the League entry save reports after the call-off, so a League run the call-off
        # frees never asks the owner for help. Any other reload reports first, as in Red, Blue and Yellow.
        report = rung.report and stuck is not None and stuck.valid and stuck.started
        if report and entry is None:
            self._event(Event('stall', *stuck_report(why, stuck.map_name), priority=HIGH), stuck)
            report = False
        restored = None
        clock = self.play_clock.frames
        from .postgame import stalled_kind
        from .standdown import carry_over, kind_key, stalled_objectives
        if self.snapshot is not None and (why == CANNOT_END or getattr(self.snapshot, 'in_battle', 0) == 2):
            # A boss battle the reload leaves is lost, though not everyone fainted, so the team trains
            # before it goes back in. note_boss_loss ignores trainers outside a boss room and the League.
            note = getattr(self.policy, 'note_boss_loss', None)
            if note is not None:
                note(self.snapshot)
        stalled = stalled_objectives(self.policy, snapshot=self.snapshot)
        kind = stalled_kind(self.policy, stalled['keys'])
        wins = getattr(self.snapshot, 'hall_of_fame_count', 0)
        from .. import progress_events
        capture.reload_row(self, why, target, pinned)
        progress_events.reload(self.store, why)
        if target:
            log.warning('%s for %.1f game minutes, reloading %s', why, max(0, self.frame - since_frame) / 3600, target.name)
            # A save whose body fails part way through the load leaves the emulator holding part of it,
            # so the game in progress is kept to go back in when no save loads.
            running, live = self._clock_reading(), self._state_bytes()
            for path in [target] + [path for path in reversed(saves) if path != target]:
                try:
                    with trace.reason(self, 'reload'):
                        self._load_state_file(path)
                    restored = path
                    break
                except (ValueError, OSError, EOFError):
                    log.exception('Cannot reload Gen II checkpoint %s', path.name)
            if not restored:
                self.pb.load_state(io.BytesIO(live))
                self._sync_clock(running=running)
        called_off = False
        if restored:
            self.supervisor.loaded(rung, entry is not None and restored == entry)
            if (rung.battle is None and entry is None
                    and self.supervisor.reloaded(restored.name, target.name) >= REPEAT_LOADS and kind):
                # A second load of one save with no durable progress between stands the search's kind down, so
                # the next pick takes another kind in place of a new map of the same one.
                stalled['keys'].append(kind_key(kind))
            carry_over(self.policy, stalled)
            if entry is not None and restored == entry:
                from .collection import call_off_league, league_restarted
                # A trainee the run took in stands down from League runs, and the run is called off now.
                # So is a run whose restart the ladder would otherwise not repeat.
                early = league_restarted(self.policy, stuck)
                called_off = self.supervisor.call_off_league(wins, lambda: call_off_league(self.policy),
                                                             now=early or rung.call_off)
                if called_off:
                    log.warning('the League attempt restarted without a new Hall of Fame entry, leaving to prepare the team')
        if report and not called_off:
            self._event(Event('stall', *stuck_report(why, stuck.map_name), priority=HIGH), stuck)
        if restored:
            # The emulator is deterministic, so the same save and choices would replay the same
            # trouble. Idling a moment drawn from the reload stream moves the game's random numbers
            # along, the same way in a replay.
            self._tick(seeds.reload_idle(self.adventure_seed, clock))
        elif target:
            # Every save was refused, and the game in progress went back in above. Falling through to a
            # power-cycle would start a new game on blank battery RAM. The ladder bounds how often this is tried.
            log.error('%s and no save could be restored, playing on from here', why)
            self._reset_watch()
            return
        elif all_saves and not saves:
            # Every save predates the trade or reward or is damaged. A power-cycle starts a new game on
            # blank battery RAM, so keep playing from here instead.
            log.error('%s and every save predates a completed trade or reward or is damaged, playing on from here',
                      why)
            self._reset_watch()
            return
        elif stuck is None or not stuck.valid or stuck.started:
            # A power-cycle starts a new game on blank battery RAM, so only a game still in its intro
            # takes one. This is the first minutes after an owner restart, or every save damaged with
            # no trade or reward, or a game this read cannot place.
            log.error('%s and no save state to go back to, playing on from here', why)
            self._reset_watch()
            return
        else:
            log.warning('%s and no save state to go back to in the intro, power-cycling', why)
            self.pb.stop(save=False)
            self.pb = self._boot(tracer=getattr(self, 'tracer', None))
            self._sync_clock()
            self.options_written = None
            self.previous = self.snapshot = None
            self.audio.clear()
            self.policy.on_restore()
            self.statistics.previous = None
        drop_menu(self.policy)
        self.reloads += 1
        self.last_reload = time.time()
        if restored:
            same.loading()
        self._reset_watch()

    def _check_guards(self):
        """Escalate from a gentle policy reset, to exploratory buttons, to reloading an older save."""
        if self.paused or self.manual_mode or self.preparation or self.store.get('trade_hold'):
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
        # The longest gate the cartridge clock has is a weekday, so a named clock wait past a game week is a wrong one,
        # and the checks below watch it as any quiet stretch. A patrol that names no wait stays out of them.
        named = waiting and named_on_ladder(self.policy)
        if named and not self.stall.waits(self.play_clock.frames, named):
            idle = waiting = False
        if idle:
            # Standing still until the cartridge clock reaches another day is the plan, not a
            # stuck run. Reloading cannot hurry the clock and only rewinds the adventure.
            self.stuck_frame = self.screen_frame = self.progress_frame = self.frame
            self.progress_exempt = self.play_clock.exempt
            self.stall.frame = None
            self.waiting = True
            progress_ledger.of(self).hidden('idle')
            return
        # Walking the grass while the clock is wrong is the plan too. It earns no progress, so only
        # the progress clocks restart; a patrol that stops moving still trips the stuck checks.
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
            # Nobody standing can hurt the foe and Struggle is out of reach, so the timeout has nothing to wait for.
            self._unstick(self.battle_frame, CANNOT_END)
        elif frame - self.stuck_frame > limit:
            self._unstick(self.stuck_frame, 'stuck')
        elif frame - self.progress_frame - (self.play_clock.exempt - self.progress_exempt) > 3 * limit:
            # The frames a healthy hunt spared since progress last came are no quiet (invariants.spare).
            self._unstick(self.progress_frame, NO_PROGRESS)
        elif frame - self.screen_frame >= SCREEN_FRAMES and not getattr(snapshot, 'in_battle', 0):
            # A battle that stops advancing is the battle backstop's (runtime/battle_still.py), whose stages a back-out
            # would cut across.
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
        """The rows the new game starts with, which the restart's transaction writes. The trade and
        reward barriers stay, so a named checkpoint from before a trade or a gift still cannot load.
        The cartridge clock row goes, so the new game starts a new clock."""
        from .. import adventure_records, shiny
        from .tracking import CAPTURES, new_ledger
        return {'play_clock': PlayClock().state_dict(), CAPTURES: new_ledger(True), shiny.GEN2_KEY: shiny.fresh(True),
                adventure_records.KEY: adventure_records.fresh()}

    def _start_new_game(self):
        """Boot the committed new game, with trackers that hold nothing of the old one in memory."""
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
        # The restart's transaction dropped the old seed, so the new game draws its own starter and choices.
        self.adventure_seed = seeds.adventure_seed(self.store)
        self.policy = Policy(self.data, seed=self.adventure_seed, starter=config.STARTER)
        self.policy.goal_watch = getattr(self, 'goal_watch', None)
        self.store.attach(self.policy, 2)
        self.play_clock = PlayClock()
        self.paused = self.manual_mode = False
        # The old run's bests and reload streak would hold the new one stalled for good, and the
        # watch clocks still pointed at its frames, which kept the guards and reward checks off.
        self.supervisor = Supervisor(self.store)
        self.loop_guard = LoopGuard(lambda: self.play_clock.frames, replaying=lambda: self.supervisor.reloads > 0)
        self.invariants = invariants.worker(self, 2)
        self.stall = StallWatch(config.STALL_ALERT_GAME_MINUTES, config.STALL_ALERT_REAL_MINUTES,
                                config.STALL_ALERT_REPEAT_HOURS)
        self._reset_watch()
        self._autosave()

    def _run(self):
        # The autosave counts game time, so a replay saves on the same frames at any pace. A reload
        # rewinds the frame and the cadence counts again from there.
        loop = GameLoop(self, Decider(lambda: self.play_clock.frames, wait=GEN2_WAIT), self._tick, guards=self._check_guards,
                        autosave=self._autosave, ready=lambda: not getattr(self.policy, 'backing_out', False))
        self.consecutive_errors = 0
        tracer = getattr(self, 'tracer', None)
        try:
            running = True
            while running:
                try:
                    if tracer is not None:
                        # A run that has not saved since power-on or a reboot begins a start segment.
                        tracer.ensure(self._manifest, self.policy)
                    while not self.commands.empty():
                        name, arg = self.commands.get_nowait()
                        trace.note(self, 'command', trace.command(name, arg))
                        running = self._handle_command(name, arg)
                        if not running:
                            break
                    if not running:
                        break
                    if self.store.get('trade_hold'):
                        self.last_activity = time.monotonic()
                        time.sleep(0.03)
                        continue
                    if self.frame - getattr(self, '_reward_check_frame', -300) >= 300:
                        from .rewards import deliver
                        from .celebi import activate
                        self._reward_check_frame = self.frame
                        if activate(self) or deliver(self):
                            continue
                    if self.preparation and not self.paused:
                        snapshot = self._read()
                        loop.pending = [self.preparation.step(snapshot)]
                        # A finished preparation clears itself in its step.
                        invariants.count(self, snapshot, self.preparation and self.preparation.state)
                    elif not self.manual.empty():
                        loop.pending = [self.manual.get_nowait()]
                    elif self.manual_mode:
                        # One frame at a time, so a press waits at most a frame for the loop to pick it up.
                        loop.pending = [Action(None, 0, 1)]
                    elif self.paused:
                        self.last_activity = time.monotonic()
                        self.consecutive_errors = 0
                        time.sleep(0.03)
                        continue
                    else:
                        snapshot = self._read()
                        loop.decide(snapshot)
                        invariants.count(self, snapshot)
                        self._report_missed_shiny(snapshot)
                        self._report_marathon(snapshot)
                        self._report_pin(snapshot)
                    loop.act()
                    self.consecutive_errors = 0
                except Exception:
                    if loop_failed(self, log):
                        break
        finally:
            try:
                self.steps.flush(force=True)
                if not self.fatal_error:
                    self._autosave()
            except Exception as error:
                self.fatal_error = f'The final save failed: {error}'
                log.exception('Gen II final save failed')
            if tracer is not None:
                tracer.close()
            self.pb.stop(save=False)
            self.stopping = True

    def status(self):
        from ..pcvalue import boxes_full
        from ..stall_truth import observe_help
        from .release import room
        from ..progress_events import paged, trained
        # The same help request and progress line as Red, Blue and Yellow (Supervisor.help_request).
        held, frames, snapshot = self.paused or self.manual_mode, self.play_clock.frames, self.snapshot
        shared = dict(held=held, waiting=self.waiting, loop=None if held else Emulator._looping(self))

        def full():
            return boxes_full(getattr(self.policy, 'boxes_full', False), room(snapshot) if snapshot else None)
        # The party slot in training, which the Stats page marks, and the level it trains to, as Red, Blue
        # and Yellow send them.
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
        """The PC value breakdown of a boxed Pokémon a release is about to take, for its journal entry."""
        if not hasattr(self.policy, 'pc_rated'):
            return ''
        member = journal._member(mon)
        row = next((row for row in self.policy.pc_rated(snapshot)
                    if not row.entry.egg and journal._member(row.entry.record) == member), None)
        return row.describe() if row else ''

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
