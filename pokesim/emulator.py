"""Headless CoreEmulator loop: policy-driven input, save states, RAM diff -> events, frame publishing."""
from __future__ import annotations

import dataclasses
import hashlib
import io
import logging
import queue
import threading
from pokecore.emulator_state import validate_runtime
import time
from pathlib import Path

from PIL import Image
from pokecore.emulator import Emulator as CoreEmulator
from pokecore.gen1 import W_WALK_COUNTER

from .yellow import YELLOW_SHA1, open_emulator

from . import config
from .audio import AudioFeed, enable_checkpoint_sound
from .cartridges import check_bytes
from .checkpoints import open_state
from .events import HIGH, Event, RunMemory, diff, league_wins
from . import invariants, progress_events, rewards, seeds, stall_truth
from .legendary import LegendaryRecovery
from .loop_errors import loop_failed
from .play_clock import PlayClock
from .palettes import PALETTES, recolor, validate_palette
from .planning import pin
from .policies import make_policy
from .policies.battle import BALLS, W_ENEMY_MON, can_leave, read_battler, shiny_refusal
from .policies.team import storage_headroom
from .ram import SPECIES_NAMES, Snapshot, end_damaged_nicknames, read_snapshot, start_wild_battle
from .runtime.game_loop import Decider, GameLoop, gen1_options, write_gen1_options
from .runtime.policy import BUTTONS, Action
from .runtime import battle_clock, capture, same_battle, trace
from .runtime.emulator import (BEFORE_LOAD_CHECKPOINT, BEFORE_RESTART_CHECKPOINT, CHUNK,  # noqa: F401
                               LEAGUE_CHECKPOINT, MANUAL_QUEUE, SNAPSHOT_EVERY, WATCH_GRACE, EmulatorBase)
from .runtime.reload import FRAMES_PER_SECOND
from .runtime.achievement import GAP
from .runtime.supervision import CANNOT_END, GIVE_UP, HOLD, NEVER_ENDED, PARK, Supervisor, battle_key, hold_report
from .runtime.supervision import report as stuck_report
from .screen import W_OPTIONS
from .stalls import BEFORE_STALL_CHECKPOINT, GEN1_HELD_RISE, KEY as STALL_KEY, LoopGuard, StallWatch, held, run_ended, worker_watch  # noqa: F401
from .strategy_data import ITEMS, MAPS

LEAGUE = {MAPS[name] for name in ('LORELEIS_ROOM', 'BRUNOS_ROOM', 'AGATHAS_ROOM', 'LANCES_ROOM', 'CHAMPIONS_ROOM', 'HALL_OF_FAME')}
LEAGUE_ENTRY = MAPS['LORELEIS_ROOM']
# The playtime hours already announced. A reload keeps them, so a rewound game does not announce an hour twice.
PLAYTIME_MILESTONES = 'playtime-milestones-v1'
# The phases of an exchange's preparation that hold back every command but stop, speed and pause.
PREPARING = {'travelling', 'storage', 'rendezvous'}
# Game frames, as in Generation II: no guard runs for a minute after a reload, and a glitched state
# gets 5 seconds, or a minute in a Pokémon Center while the healing trip finishes.
RELOAD_QUIET_FRAMES = 60 * FRAMES_PER_SECOND
INVALID_GRACE_FRAMES = 5 * FRAMES_PER_SECOND
CENTER_GRACE_FRAMES = 60 * FRAMES_PER_SECOND
# A stall away from battle sets the running project aside with no reload. Red, Blue and Yellow do not
# climb to a reload after a park (runtime/supervision.py), and the project comes back once its
# stand-down on the PlayClock runs out (policies/director.RETRY). The one exception is a player who
# has not moved since the last park, which reloads (Emulator._check_guards).
RELOAD_AFTER_PARK = False
# The story step the journal last said waits on bag room (Emulator._bag_wait_journal).
BAG_WAIT_KEY = 'story_bag_wait'

log = logging.getLogger("pokesim.emu")

SHOT_SCALE = 4
RETAKE_FRAMES = 600      # how long a journal screenshot waits for a fade or warp to end
BLANK_SHARE = 0.98        # a frame this much one colour shows nothing worth keeping


def blank_frame(image) -> bool:
    """True for a frame caught mid-fade or mid-warp: nearly every pixel one colour."""
    pixels = image.width * image.height
    colors = image.getcolors(pixels)
    return bool(colors) and max(count for count, _ in colors) >= BLANK_SHARE * pixels


def boss_attempt(policy, before, snap):
    """The boss a Red, Blue or Yellow run is attempting in ``snap``, by the key its losses are kept
    under, or None, and whether the party blacked out since ``before`` (Supervisor.watch_boss).

    An attempt runs while the party is inside the League or on the map of the boss its goal challenges.
    """
    from .planning import league
    from .policies.progression import BOSS_TABLE
    goal = getattr(policy, 'goal', None)
    boss = None
    if snap.map in LEAGUE - {MAPS['HALL_OF_FAME']}:
        boss = league.LEAGUE
    elif league.challenges(BOSS_TABLE, goal) and any(target[0] == snap.map for target in goal.targets):
        boss = league.boss_key(goal.key)
    blackout = before is not None and before.valid and snap.all_fainted and not before.all_fainted
    return boss, blackout


class Emulator(EmulatorBase):
    generation = 1
    # Journal entries whose screenshot caught a blank frame, as (event id, event), and the
    # frame after which whatever is on screen is kept anyway.
    _retakes = ()
    _retake_until = 0
    STALL_NOTE = ' The saved moment is attached to this journal entry.'
    # The last park of a stall as (the frame the stall began, the frame of the park), or None.
    parked = None

    def __init__(self, store, ntfy=None, *, isolated_ram=False):
        self.isolated_ram = isolated_ram
        self.preparation = None
        self.store = store
        self.ntfy = ntfy
        from .milestones import MilestoneTracker
        self.milestones = MilestoneTracker(store)
        from .statistics import StatisticsTracker
        self.statistics = StatisticsTracker(store)
        from .goal_time import GoalTime
        self.goal_time = GoalTime(store)
        self.rom = Path(config.ROM_PATH)
        self.speed = config.SPEED
        self.palette = validate_palette(getattr(config, 'PALETTE', 'original'))
        self.paused = False
        self.frozen = False
        self.manual_mode = False
        self.adventure_seed = seeds.adventure_seed(store)
        self.policy = make_policy(config.POLICY, self.adventure_seed)
        store.attach(self.policy, 1)
        self.lock = threading.Lock()
        self.frame_cond = threading.Condition()
        self.frame_image: bytes = b""
        self.frame_seq = 0
        self.audio = AudioFeed()
        self.frame = 0
        self.executed_frames = 0
        self.play_clock = PlayClock(store.get("play_clock", {}))
        # A reset replaces the clock, so the store asks for the current one each time.
        store.clock = lambda: self.play_clock.frames
        store.exempt = lambda: self.play_clock.exempt
        store.settled = lambda: self.play_clock.settled
        self.invariants = invariants.worker(self, 1)
        invariants.attach(self, self.policy)
        self.snapshot: Snapshot | None = None
        self.prev_snapshot: Snapshot | None = None
        # The newest autosave's manifest replaces this, and the policy's state, when start() loads it.
        self.mem = RunMemory()
        self.legendary_recovery = LegendaryRecovery()
        achievements = store.events(limit=1, types=('badge', 'catch', 'evolve', 'obtain', 'champion', 'item', 'trainer', 'level', 'map', 'trade'))
        self.last_achievement = achievements[0] if achievements else None
        # A worker restart goes on with the quiet stretch, and the running hunt's rate it is judged on.
        self.stall = worker_watch(store, store.get(STALL_KEY))
        self.goal_watch.restore(store.get(progress_events.WATCH_KEY))
        self.loop_guard = LoopGuard(lambda: self.play_clock.frames, replaying=lambda: self.supervisor.reloads > 0)
        self.supervisor = Supervisor(store)
        self.commands: queue.Queue = queue.Queue()
        self.manual: queue.Queue = queue.Queue(maxsize=MANUAL_QUEUE)
        self.started_at = time.time()
        self.last_activity = time.monotonic()
        self.fatal_error = None
        self.stopping = False
        self.consecutive_errors = 0
        # The guards count emulator frames, which a reload rewinds with the save, so they fire on the
        # same frames in a replay at any pace. ``last_reload`` is wall time for the status page only.
        self.stuck_frame = 0
        self.last_pos = None
        self.last_reload = 0.0
        self.last_reload_frame = -10 ** 9
        self.invalid_frame: int | None = None
        self.battle_frame: int | None = None
        self.reloads = 0
        self.pending: list = []      # events waiting for confirmation on the next snapshot
        self.rom_note = self._check_rom()
        if isolated_ram and config.POLICY == 'strategic':
            from .tm_shop import cartridge_data
            self.policy.tm_moves, self.policy.tm_compatible = cartridge_data(self.rom.read_bytes())
        from .catches import CatchTracker
        fresh = (not store.autosaves() and not store.events(limit=1)
                 and (isolated_ram or not Path(str(self.rom) + '.ram').exists()))
        self.catch_tracker = CatchTracker(store, self.rom_sha1, fresh=fresh)
        from .shiny import ShinyTracker
        self.shiny_tracker = ShinyTracker(store, self.rom_sha1)
        from .legendary_returns import StepTracker
        self.step_tracker = StepTracker(store, self.rom_sha1)
        from .activity_ledger import ActivityLedger
        self.activity_ledger = ActivityLedger(store, self.rom_sha1)
        if hasattr(self.policy, "collection"):
            self.policy.collection.version = ("yellow" if "Yellow" in self.rom_note
                                              else "blue" if "Blue" in self.rom_note else "red")
            # The cartridge's own encounter odds, with a randomized run's overrides, read once.
            from .planning.cost import wild_odds
            self.policy.collection.wild = wild_odds(self.rom, self.policy.collection.version)
        if hasattr(self.policy, "nav"):
            self.policy.nav.use_world = not self.rom_note.startswith("unverified")
        self.input_epoch = 0
        if hasattr(self.policy, 'nav'):
            # Pay optional compilation cost during startup, before gameplay begins.
            from .policies.navigation_numba import kernel
            kernel()
        self.tracer = trace.for_store(store, 1)
        self.pb = self._boot(tracer=self.tracer)
        self._audio_enabled = False
        self.thread = threading.Thread(target=self._run, name="emulator", daemon=True)

    # ---------------- lifecycle ----------------
    def _check_rom(self) -> str:
        sha = hashlib.sha1(self.rom.read_bytes()).hexdigest()
        self.rom_sha1 = sha
        known = config.GEN1_ROM_SHA1.get(sha)
        if known:
            log.info("ROM verified: %s", known)
            return known
        log.warning("ROM sha1 %s is not a known clean Red, Blue or Yellow dump, so RAM addresses may be off", sha)
        return f"unverified ROM (sha1 {sha[:12]})"

    def _boot(self, *, sound=True, tracer=None) -> CoreEmulator:
        """A new emulator. The game's own boots pass the ``tracer``, and a clone for a gift passes none."""
        options = {'color_palette': PALETTES['original']}
        if getattr(self, 'isolated_ram', False):
            import io
            options['ram_file'] = io.BytesIO(bytes(32768))
        from .randomized import rom_stream
        # A snapshot emulator copies work RAM once per step, so the many reads between steps
        # cost no native calls, and ram.read_snapshot decodes once per step.
        pb = open_emulator(rom_stream(self.rom), default=CoreEmulator, window="null", sound_emulated=sound,
                           yellow=self.rom_sha1 == YELLOW_SHA1, snapshot=True, **options)
        if tracer is not None:
            # Before the trackers register their hooks, so the trace knows every hook.
            tracer.attach(pb)
        pb.set_emulation_speed(0)
        if getattr(self, 'activity_ledger', None) is not None:
            self.activity_ledger.attach(pb)
        shiny_tracker = getattr(self, 'shiny_tracker', None)
        if shiny_tracker is not None:
            shiny_tracker.attach(pb)
        tracker = getattr(self, 'catch_tracker', None)
        if tracker is not None:
            tracker.attach(pb)
        if getattr(self, 'step_tracker', None) is not None:
            self.step_tracker.attach(pb)
        return pb

    def start(self):
        from .league_history import recover
        recover(self.store, self.rom)
        saves = self.store.autosaves()
        if saves:
            self._restore_first_valid(reversed(saves))
        # The battle a restart lands back in keeps its start and reload count (runtime/same_battle.py).
        same_battle.restore(self, self.store.get(same_battle.KEY))
        rewards.initialize(self.store, self.mem.championships)
        self.paused = bool(self.store.get("trade_hold"))
        if self.isolated_ram:
            from .runtime.preparation import restore
            restore(self)
        self.thread.start()

    def freeze(self):
        """Show the newest save of a stopped adventure without running it."""
        saves = self.store.autosaves()
        if not saves:
            raise RuntimeError('This adventure has no save to show yet')
        self._restore_first_valid(reversed(saves))
        self.frozen = self.paused = True
        self._publish_frame()

    # ---------------- public controls (thread-safe) ----------------
    def held_back(self, name):
        """Why the game drops this command now, or None when it runs it."""
        if not getattr(self, 'store', None) or name in ('stop', 'speed', 'pause'):
            return None
        if (self.store.get('interaction_preparation') or {}).get('phase') in PREPARING:
            return 'The adventure is getting ready for an exchange'
        if self.store.get('trade_hold'):
            return 'An exchange is holding this adventure'
        return None

    def status(self) -> dict:
        from .investment import rating_problem
        from .progress_events import paged, trained
        snap = self.snapshot
        strategy = self.policy.details()
        preparation = getattr(self, 'preparation', None)
        if preparation:
            strategy = preparation.details(strategy)
        # The party slot in training, which the Stats page marks, and the level it trains to, which the page
        # counts toward, as the last decision recorded them.
        trainee, goal = trained(paged(self, self.store), snap.party if snap else ())
        strategy = {**strategy, 'trainee': trainee, 'trainee_goal': goal}
        return {
            **self._shared_status(),
            # Yellow renders its own Game Boy Color palettes, so like Generation II it reports none.
            "palette": None if self._color_cartridge() else getattr(self, 'palette', 'original'),
            "fair_wild_dvs": getattr(config, 'FAIR_WILD_DVS', False) is True,
            "help_request": stall_truth.observe_help(self, self.help_request(strategy)),
            # Why the PC cannot rate or release, for the library watchdog (investment.rating_problem).
            "rating_problem": rating_problem(),
            "game": snap.to_dict() if snap else None,
            "areas_discovered": len(self.mem.seen_maps),
            "glitched": self.invalid_frame is not None,
            "strategy": strategy,
            "progress": self.progress_status(),
        }

    def help_request(self, strategy):
        """Ask the owner for a hand when live play has stopped making game progress (Supervisor.help_request)."""
        from .pcvalue import boxes_full
        from .policies.collection import catch_room

        def full():
            snap = getattr(self, 'snapshot', None)
            return boxes_full(getattr(getattr(self, 'policy', None), 'boxes_full', False), catch_room(snap) if snap else None)
        guard = getattr(self, 'loop_guard', None)
        return self.supervisor.help_request(getattr(self, 'stall', None), self.play_clock.frames,
                                            held=self.paused or self.manual_mode, loop=guard and guard.reason,
                                            full=full, action=strategy.get('action', ''),
                                            invariant=invariants.help_request(self),
                                            battle=same_battle.of(self).refused)

    def progress_status(self):
        """The status page's progress line (Supervisor.progress)."""
        guard = getattr(self, 'loop_guard', None)
        return self.supervisor.progress(
            getattr(self, 'stall', None), self.play_clock.frames, time.time(),
            achievement=getattr(self, 'last_achievement', None), held=self.paused or self.manual_mode,
            loop=guard and guard.reason, glitched=self.invalid_frame is not None, last_reload=self.last_reload,
            mode=self.policy.details().get('action', ''))

    # ---------------- internals ----------------
    def _restore_first_valid(self, paths):
        """Load the first of ``paths`` that loads and return it."""
        errors = {}
        for path in paths:
            try:
                self._load_state_file(path)
                log.info("resumed from %s", path.name)
                return path
            except Exception as error:
                reason = str(error).rstrip('.') or type(error).__name__
                errors.setdefault(f"{type(error).__name__}: {reason}"[:200], []).append(path.name)
                log.warning("cannot restore %s: %s", path.name, reason, exc_info=not isinstance(error, ValueError))
                self.pb.stop(save=False)
                self.pb = self._boot(tracer=getattr(self, 'tracer', None))
                self._audio_enabled = False
        # The reasons travel to the Library and the server log, where the adventure's own log is out of reach.
        tried = sum(map(len, errors.values()))
        reasons = ''.join(f" {reason} ({len(names)} {'save' if len(names) == 1 else 'saves'}, first {names[0]})."
                          for reason, names in list(errors.items())[:3])
        raise RuntimeError(f"No compatible autosave could be restored ({tried} tried).{reasons} "
                           "Restore a backup or use a new data directory.")

    def _load_state_file(self, path: Path):
        metadata = self.store.checkpoint_metadata(path)
        if Emulator._behind_barrier(self, metadata):
            raise ValueError('Checkpoint predates a completed trade or custom reward')
        if metadata:
            if metadata.get("rom_sha1") != self.rom_sha1:
                raise ValueError("Checkpoint was created with a different ROM")
            validate_runtime(metadata)
            check_bytes(metadata, getattr(self.pb, 'rom_sha256', None))
            if metadata.get("policy") != config.POLICY:
                raise ValueError("Checkpoint requires a different policy")
        with open_state(path) as f:
            raw = f.read()
            self.pb.load_state(io.BytesIO(enable_checkpoint_sound(raw)))
        if watch := getattr(self, 'goal_watch', None):
            watch.loaded(getattr(self.policy, 'goal', None))
        if getattr(self, "audio", None) is not None:
            self.audio.clear()
        # A checkpoint can be captured while a direction is held. The next
        # policy action must not inherit that button from the saved joypad.
        for button in BUTTONS:
            self.pb.button_release(button)
        # The load clears the pin, which belongs to the moment it was set.
        if metadata:
            self.policy.load_state_dict(metadata["policy_state"])
            before = getattr(self, 'mem', RunMemory())
            announced = before.playtime_milestones.copy()
            announced.update(self.store.get(PLAYTIME_MILESTONES, []))
            self.mem = RunMemory.from_dict(metadata["run_memory"])
            with self.store.reading() as db:
                self.mem.championships = max(self.mem.championships, rewards.championship_count(rewards.ledger(db)))
            self.mem.playtime_milestones.update(announced)
            # A reload keeps the areas this game has entered, so a replay journals no area again. The sweep
            # reads the newest area row as progress before the League (app/progress_sweep.py).
            self.mem.seen_maps |= before.seen_maps
            self.frame = metadata.get("frame", self.frame)
        else:
            # A save from before checkpoint manifests rewinds the cartridge alone. Its policy takes the last kv
            # copy, the one case docs/design/adventure-state-store.md section 3.5 keeps that copy readable for.
            self.policy.load_state_dict(self.store.get('policy_state', {}))
        self._reset_transient(clear_observation=True)
        self.legendary_recovery = LegendaryRecovery((metadata or {}).get('legendary_recovery'))
        self.play_clock.restore(metadata.get("play_clock") if metadata else None)
        # A League gift, legendary return or event return delivered after this save is not in it, so its claim opens again.
        rewards.rewound(self.store, metadata)
        self.snapshot = read_snapshot(self.pb.memory, self.frame)
        if self.snapshot.started:
            self.play_clock.seed(self.snapshot.playtime_seconds)
        # A restart empties the gift ledger. Loading a game from before it would otherwise count
        # every earlier League win as new on the next win, and pay each gift out again.
        rewards.initialize(self.store, getattr(self, 'mem', RunMemory()).championships)

    def _reset_transient(self, *, clear_observation=False):
        """Discard queued input and recovery timers without erasing durable progress."""
        self.policy.on_restore()
        if hasattr(self.policy, 'collection') and hasattr(self, 'store'):
            from .legendary_returns import claims
            from .store_observe import decline_returns
            decline_returns(self.store, self.policy)
            ready, closed = claims(self.store)
            self.policy.collection.returned_legendaries = ready
            self.policy.collection.closed_legendaries = closed
            from . import return_claims, step_events
            self.policy.collection.returned_at = return_claims.delivered_at(self.store)
            self.policy.collection.returned_events = step_events.available(self.store)
        if hasattr(self, 'statistics'):
            self.statistics.reset_baseline()
        self.input_epoch = getattr(self, 'input_epoch', 0) + 1
        Emulator._reset_watch(self)
        self.last_pos = None
        manual = getattr(self, 'manual', None)
        if manual is not None:
            while not manual.empty():
                manual.get_nowait()
        if clear_observation:
            self.prev_snapshot = None
            self.pending = []
            if supervisor := getattr(self, 'supervisor', None):
                supervisor.achievements.restored()

    def _color_cartridge(self):
        from .game_data import current_variant
        return current_variant() == 'yellow'

    def _image(self) -> Image.Image:
        image = self.pb.screen.image.convert("RGB")
        return image if self._color_cartridge() else recolor(image, getattr(self, 'palette', 'original'))

    def set_palette(self, value):
        """Called on the emulator thread, including while the game is paused."""
        self.palette = validate_palette(value)
        self._publish_frame()
        return {'palette': self.palette}

    def set_fair_wild_dvs(self, value):
        """Called on the emulator thread, so the next wild encounter already follows the new setting."""
        from . import fair_dvs
        config.FAIR_WILD_DVS = value is True
        tracker = self.shiny_tracker
        tracker.fair_key = fair_dvs.secret(tracker.store) if tracker.supported and config.FAIR_WILD_DVS else None
        return {'fair_wild_dvs': config.FAIR_WILD_DVS}

    def _shot_png(self, img=None) -> bytes:
        img = self._image() if img is None else img
        img = img.resize((img.width * SHOT_SCALE, img.height * SHOT_SCALE), Image.NEAREST)
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue()

    def current_frame(self, timeout: float = 1.0) -> bytes:
        """The latest frame, waiting for the first one if the run has only just started."""
        self.watch()
        if self.frame_image:
            return self.frame_image
        with self.frame_cond:
            self.frame_cond.wait_for(lambda: bool(self.frame_image), timeout)
            return self.frame_image

    def _frame_png(self) -> bytes:
        # Native size, lossless: about 3 KB against 90 KB for an upscaled JPEG, and
        # quicker to encode. The page scales it up with crisp pixels.
        buf = io.BytesIO()
        self._image().save(buf, "PNG", compress_level=1)
        return buf.getvalue()

    def _shiny_reason(self, snapshot):
        return shiny_refusal(snapshot, getattr(getattr(self, 'policy', None), 'reserve_refused', False))

    def _foe(self):
        pb = getattr(self, 'pb', None)
        return read_battler(pb.memory, W_ENEMY_MON) if pb is not None else None

    def _foe_hp(self, snapshot):
        foe = self._foe()
        return foe.hp if foe is not None else None

    def _foe_leaves(self, snapshot):
        foe = self._foe()
        return foe is not None and can_leave(foe)

    def _catches(self):
        tracker = getattr(self, 'catch_tracker', None)
        return tracker.caught if tracker is not None and tracker.supported else None

    def _balls(self, snapshot):
        return (sum(qty for item, qty in snapshot.items if item in BALLS),
                sum(qty for item, qty in snapshot.items if item == ITEMS['MASTER_BALL']))

    def _species_name(self, species):
        return SPECIES_NAMES.get(species)

    def _observe(self):
        self._retake_shots()
        self._observe_snapshot()

    def _watch_boss(self, before, snap):
        """Hold back the progress of a boss attempt, which a loss drops (Supervisor.watch_boss)."""
        stall = getattr(self, 'stall', None)
        if stall is None or not snap.valid:
            return
        boss, blackout = boss_attempt(self.policy, before, snap)
        self.supervisor.watch_boss(boss, blackout, stall, getattr(self, 'loop_guard', None))

    def _note_progress(self, snap):
        """Restart the stall clocks on any achievement (Supervisor.progressed), which also starts the
        ladder again. A journal entry alone is not one, so neither a replay after a reload nor a gift
        loop restarts them. A rise in Pokémon held is one until stalls.GEN1_HELD_RISE goes. A goal run that
        ended normally (stalls.run_ended) restarts the stall clock and the quiet stretch and leaves the
        ladder alone."""
        reasons = self.supervisor.progressed(snap, len(self.mem.seen_maps), self.mem.championships,
                                             held(snap) if GEN1_HELD_RISE else None)
        invariants.achieved(self, reasons)
        lived = run_ended(self, getattr(self, 'policy', None))
        if lived:
            invariants.note_progress(self)
        stall = getattr(self, 'stall', None)
        if stall is not None and (reasons or lived):
            stall.progress(self.play_clock.frames, time.time())

    def _observe_snapshot(self):
        snap = read_snapshot(self.pb.memory, self.frame)
        # A text command in a party nickname makes every action through the party menu fail.
        if end_damaged_nicknames(self.pb.memory, snap.party, self.prev_snapshot and self.prev_snapshot.party):
            snap = read_snapshot(self.pb.memory, self.frame)
        start_wild_battle(self.pb.memory, snap, self.prev_snapshot)
        if snap.started:
            self.play_clock.seed(snap.playtime_seconds)
            self._enforce_options()
        came_from = self.prev_snapshot.map if self.prev_snapshot else None
        Emulator._watch_boss(self, self.prev_snapshot, snap)
        new = diff(self.prev_snapshot, snap, self.mem)
        Emulator._note_progress(self, snap)
        if (snap.valid and snap.map == LEAGUE_ENTRY and came_from is not None and came_from not in LEAGUE
                and not snap.in_battle):
            # Nobody can leave the League, and no trade happens inside it, so this is the one save that
            # can undo an attempt that reaches a battle neither side can finish.
            try:
                self.store.write_checkpoint(self._state_bytes(), self._manifest(), name=LEAGUE_CHECKPOINT)
            except OSError:
                log.exception("cannot write the League entry checkpoint")
        # Party structures briefly fail validation while a PC transfer writes them.
        # Keep a recent valid event baseline across that write, while publishing the
        # actual snapshot to health and policy below. Longer invalid gaps start fresh.
        if (snap.valid or self.prev_snapshot is None
                or not 0 <= snap.frame - self.prev_snapshot.frame <= GAP):
            self.prev_snapshot = snap
        # confirm last round's tentative events against this snapshot, then hold this round's tentative ones
        events = [ev for ev in self.pending if ev.still(snap)]
        dropped = len(self.pending) - len(events)
        if dropped:
            log.info("dropped %d transient event(s)", dropped)
        self.pending = [ev for ev in new if ev.still is not None]
        events += [ev for ev in new if ev.still is None]
        self._release_journal(events, snap)
        self._bag_wait_journal(events, snap)
        from . import store_observe
        returns = (self.rom_sha1 in config.GEN1_ROM_SHA1 and not self.manual_mode
                   and not self.store.read('trade_hold'))
        store_events, snap, restored_legendary = store_observe.observe(self, snap, self.play_clock.frames,
                                                                       returns=returns)
        events += store_events
        if restored_legendary:
            self.prev_snapshot = snap
        if hasattr(self, 'statistics'):
            self.statistics.observe(snap, self.pb.memory, clock=self.play_clock.status())
        if hasattr(self, 'goal_time') and snap.valid and snap.started:
            from .goal_time import gen1_view
            self.goal_time.observe(*gen1_view(self.policy), self.frame)
        with self.lock:
            self.snapshot = snap
        if snap.valid and snap.started:
            self.store.upgrade_trade_preferences(
                lambda: [dataclasses.asdict(mon) for mon in snap.party] + snap.storage_entries())
        pos = (snap.map, snap.x, snap.y)
        if pos != self.last_pos or snap.in_battle or not snap.started:
            self.last_pos = pos
            self.stuck_frame = self.frame
        if not snap.valid:
            self.invalid_frame = self.frame if self.invalid_frame is None else self.invalid_frame
        else:
            self.invalid_frame = None
        Emulator._time_battle(self, snap)
        if events:
            self._handle_events(events, snap)
            if any(event.type == 'playtime' for event in events):
                self.store.set(PLAYTIME_MILESTONES, sorted(self.mem.playtime_milestones))
        if restored_legendary:
            self._autosave()

    def _time_battle(self, snap):
        """Start the battle clock at a battle's first read and clear it outside one. A reload or hold that left
        the run in the same battle keeps the battle's start (runtime/same_battle.py). A ball thrown restarts
        the clock the timeout counts (runtime.battle_clock)."""
        if snap.in_battle and snap.started:
            if self.battle_frame is None:
                self.battle_frame = (same_battle.of(self).land(snap, self.frame) or (self.frame,))[0]
        else:
            self.battle_frame = None
            same_battle.of(self).clear()
        battle_clock.note_throws(self, snap, battle_clock.gen1_balls)

    def _handle_events(self, events, snap):
        if any(ev.type in ('catch', 'obtain', 'evolve', 'champion', 'trainer') for ev in events):
            rewards.observe_progress(self.store, snap)
        if any(ev.type == 'champion' for ev in events):
            rewards.earn(self.store, self.mem.championships,
                         enabled=getattr(config, 'LEAGUE_REWARDS', False))
        image = self._image()
        blank = blank_frame(image)
        png = self._shot_png(image)
        # A journal entry keeps its screenshot, not a save state. Going back to a moment is what
        # the rotating autosaves are for, and on any adventure that has completed a trade the
        # rewind is refused anyway, because every earlier checkpoint predates the trade barrier.
        for ev in events:
            eid = self._journal(ev, snap, png, push=not blank)
            log.info("event #%d %s p%d: %s", eid, ev.type, ev.priority, ev.title)
            if blank:
                # Badges, warps and catches often land during a fade. Keep the entry now and
                # take its picture, and push it, once the screen shows something again.
                self._retakes = (*self._retakes, (eid, ev))
                self._retake_until = self.frame + RETAKE_FRAMES

    def _event(self, event, snapshot):
        self._handle_events([event], snapshot)

    def _note_achievement(self, event, eid):
        if event.type in ('badge', 'catch', 'evolve', 'obtain', 'champion', 'item', 'trainer', 'level', 'map', 'trade'):
            self.last_achievement = {'id': eid, 'title': event.title, 'ts': time.time()}

    def _retake_shots(self):
        if not self._retakes:
            return
        image = self._image()
        blank = blank_frame(image)
        if blank and self.frame < self._retake_until:
            return
        png = self._shot_png(image)
        retakes, self._retakes = self._retakes, ()
        for eid, ev in retakes:
            if not blank:
                try:
                    self.store.replace_shot(eid, png)
                except OSError:
                    log.exception("cannot retake the screenshot for event #%d", eid)
            self._push(eid, ev, png)

    def _enforce_options(self):
        """Keep text speed FAST (random menu presses can set it to SLOW) and optionally animations off."""
        want = gen1_options(self.pb.memory[W_OPTIONS])
        if want != self.pb.memory[W_OPTIONS]:
            self.pb.memory[W_OPTIONS] = want

    def _manifest_fields(self):
        return {'run_memory': self.mem}

    def _autosave(self, trade_prepare=False):
        if self.store.get("trade_hold") and not trade_prepare:
            return
        # So do the quiet stretch and the running hunt's rate, so a worker restart goes on with both. The clock
        # carries the exempt frames the stretch counts from, so all three commit together or not at all.
        with self.store.transaction():
            self.store.set("play_clock", self.play_clock.state_dict())
            if (stall := getattr(self, 'stall', None)) is not None:
                self.store.set(STALL_KEY, stall.state_dict())
            if (watch := getattr(self, 'goal_watch', None)) is not None:
                self.store.set(progress_events.WATCH_KEY, watch.state_dict())
            self.store.set(same_battle.KEY, same_battle.kept(self))
        # The goals' stand-downs and spent frames sit beside the clock they count on, not in the save.
        if (tables := getattr(self.policy, 'monitor_tables', None)) is not None:
            tables.flush()
        if hasattr(self, 'step_tracker'):
            self.step_tracker.flush(force=True)
        if hasattr(self, 'statistics'):
            self.statistics.flush()
        snap = self.snapshot
        battle_frame = getattr(self, 'battle_frame', None)
        if battle_frame is not None and not trade_prepare and (
                self.frame - battle_frame > config.BATTLE_TIMEOUT_SECONDS * FRAMES_PER_SECOND // 3
                or self.policy.hopeless_battle(snap)):
            # A battle this long may never end, and the only way out is a save from before it began.
            # Rotating autosaves during it would push that save out before the timeout reloads it.
            return
        if snap is not None and not snap.valid:
            log.warning("skipping autosave: game state looks glitched")
            return
        return self._write_autosave()

    def _reset_watch(self):
        """Restart the guard clocks from the current frame, which a reload has just rewound, and the invariant
        counters' reads of the policy and party it restored. The goal runs ended are counted afresh from the
        restored policy, so a reload never counts as one (stalls.run_ended). The battle's start is cleared too,
        and kept aside for a reload or hold that leaves the run in the same battle (runtime/same_battle.py)."""
        same_battle.of(self).leave(getattr(self, 'snapshot', None), getattr(self, 'battle_frame', None), (),
                                   self.frame)
        self.stuck_frame = self.last_reload_frame = self.frame
        self.last_reload = time.time()
        self.invalid_frame = self.battle_frame = self.throws = self.parked = self.runs_seen = None
        if counters := getattr(self, 'invariants', None):
            counters.reset()

    def _give_up(self, why, reloads=None):
        """Abandon the collection project that every reload left stuck, so the next goal runs instead.

        The project stands down in the director and comes back later, and the reloads start over for
        whatever runs next. A story goal has no project to abandon, so it stays flagged as stalled.
        ``reloads`` is how many reloads were spent, the ladder's count when None.
        """
        policy, snapshot = getattr(self, 'policy', None), getattr(self, 'snapshot', None)
        collection = getattr(policy, 'collection', None)
        if not getattr(collection, 'project', None) or not getattr(snapshot, 'started', False):
            return False
        goal = getattr(policy, 'goal', None)
        label = goal.title if goal is not None else 'the current project'
        capture.keep(self, 'give_up', why)
        reloads = self.supervisor.reloads if reloads is None else reloads
        collection.abandon(f'{why.capitalize()} and {reloads} reloads did not help')
        log.error('%s and %d reloads did not help, giving up on %s for now', why, reloads, label)
        self._handle_events([Event('stall', f'Gave up on “{label}” for now',
                                   f'{why.capitalize()} at {snapshot.map_name} and {reloads} reloads '
                                   'did not help, so it waits while other goals run.', priority=HIGH)], snapshot)
        policy.on_restore()
        Emulator._reset_watch(self)
        self.input_epoch += 1
        return True

    def _unstick(self, since_frame: int, why: str):
        """Go back to an autosave from before the trouble started (or power-cycle a game still in its intro).

        ``since_frame`` is the frame the trouble started on. The target is picked by the frame each
        autosave records, not by file time, so a replay picks the same save at any pace.
        """
        pinned = Emulator._drop_pin(self, pin.STUCK)
        note = getattr(getattr(self, 'policy', None), 'note_boss_loss', None)
        snapshot = getattr(self, 'snapshot', None)
        if note is not None and snapshot is not None and (why == CANNOT_END or getattr(snapshot, 'in_battle', 0) == 2):
            # A boss battle the reload leaves is lost, though not everyone fainted, so the team trains
            # before it goes back in. note_boss_loss ignores trainers outside a boss gym.
            note(snapshot)
        guard = getattr(self, 'loop_guard', None)
        # A reload out of a boss attempt loses it, so the progress it made does not start the ladder again.
        self.supervisor.lost(getattr(self, 'stall', None), guard)
        rung = self.supervisor.climb(why, lambda: Emulator._give_up(self, why),
                                     looping=lambda: guard and guard.looping(self.store),
                                     in_league=lambda: snapshot is not None and snapshot.map in LEAGUE,
                                     battle=lambda: battle_key(snapshot),
                                     entry=lambda: Emulator._league_entry(self) is not None,
                                     place=lambda: snapshot.map_name, played=lambda: self.play_clock.frames,
                                     target=lambda: getattr(Emulator._reload_saves(self, since_frame, False, why)[2],
                                                            'name', None))
        invariants.note_climb(self, rung.kind)
        if rung.kind == GIVE_UP:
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
                # The battle is marked as having its row in the row's own transaction, so a raise after the
                # write, as in the push, writes no second row at the next trip.
                self._handle_events([Event('stall', *hold_report(self.supervisor.hold), priority=HIGH,
                                           on_write=lambda: self.supervisor.wrote(rung))], snapshot)
            Emulator._reset_watch(self)
            return
        all_saves, saves, target, entry = Emulator._reload_saves(self, since_frame, rung.league, why)
        if entry is not None and self.supervisor.call_off_league(
                league_wins(snapshot, self.mem), lambda: Emulator._give_up(self, why, rung.reloads - 1)):
            # The entry save is in Lorelei's room and nobody leaves the League part way, so a restart
            # would only begin the same attempt again. A live Red run did that twelve times. The run
            # gives up where it stands, and the battle ends in a black out that sends the team to train.
            log.warning('%s and the League attempt restarted without a new Hall of Fame entry, calling it off', why)
            return
        same = same_battle.of(self)
        if entry is None and same.spent(snapshot):
            # Reloads keep landing back in this battle, so this one goes to the newest save from before it, or,
            # when that is older than any reload goes back, nowhere, and the battle backstop keeps at it.
            before, refused = same.save_before(self)
            if before is None:
                same.refuse(refused)
                Emulator._reset_watch(self)
                return
            target, saves = before, [before]
        if rung.report and snapshot is not None and snapshot.valid and snapshot.started:
            title, body = stuck_report(why, snapshot.map_name)
            self._handle_events([Event('stall', title, body, priority=HIGH)], snapshot)
        capture.reload_row(self, why, target, pinned)
        progress_events.reload(self.store, why)
        if target:
            log.warning("%s for %.1f game minutes, reloading %s", why,
                        max(0, self.frame - since_frame) / FRAMES_PER_SECOND / 60, target.name)
            candidates = [target] + [p for p in reversed(saves) if p != target]
            clock = self.play_clock.frames
            live = self._state_bytes()
            try:
                with trace.reason(self, 'reload'):
                    restored = self._restore_first_valid(candidates)
            except RuntimeError as error:
                # Each refused save left a fresh boot, a new game on blank battery RAM. The game in
                # progress goes back in, and the ladder bounds how often this is tried.
                self.pb.load_state(io.BytesIO(enable_checkpoint_sound(live)))
                log.error('%s and no save could be restored, playing on from here: %s', why, error)
                Emulator._reset_watch(self)
                return
            self.supervisor.loaded(rung, entry is not None and restored == entry)
            same.loading()
            if rung.battle is None and entry is None:
                self.supervisor.reloaded(restored.name, target.name)
            # The emulator is deterministic, so the same save and the same choices would replay the
            # same trouble. Idling a moment drawn from the reload stream moves the game's random
            # numbers along, the same way in a replay.
            self._tick(seeds.reload_idle(self.adventure_seed, clock))
        elif all_saves and not saves:
            # Every save predates the trade or reward or is damaged. A power-cycle starts a new game on
            # blank battery RAM, so keep playing from here instead.
            log.error('%s and every save predates a completed trade or reward or is damaged, playing on from here',
                      why)
            Emulator._reset_watch(self)
            return
        elif snapshot is None or not snapshot.valid or snapshot.started:
            # A power-cycle starts a new game on blank battery RAM, so only a game still in its intro
            # takes one. This is the first minutes after an owner restart, or every save damaged with
            # no trade or reward, or a game this read cannot place.
            log.error('%s and no save state to go back to, playing on from here', why)
            Emulator._reset_watch(self)
            return
        else:
            log.warning("%s and no save state to go back to in the intro; power-cycling", why)
            self.pb.stop(save=False)
            self.pb = self._boot(tracer=getattr(self, 'tracer', None))
            self._audio_enabled = False
            self.prev_snapshot = None
            if supervisor := getattr(self, 'supervisor', None):
                supervisor.achievements.restored()
            self.policy.on_restore()
            if hasattr(self, 'statistics'):
                self.statistics.reset_baseline()
            self.input_epoch += 1
        Emulator._reset_watch(self)
        self.reloads += 1

    def _check_guards(self):
        """Reload or replan a run that is stuck, glitched or in a battle that never ends.

        Every limit counts emulator frames, so a guard fires on the same frame in a replay and at
        any pace. The configured limits are in game seconds.
        """
        if guard := getattr(self, 'loop_guard', None):
            guard.looping(self.store)
            if why := guard.take_trip():
                capture.keep(self, 'loop', why)
        frame = self.frame
        if frame - self.last_reload_frame < RELOAD_QUIET_FRAMES:
            return
        invalid_grace = INVALID_GRACE_FRAMES
        if self.invalid_frame is not None:
            from pokecore.centers import CENTERS
            snapshot = self.snapshot
            if (snapshot is not None and snapshot.map in CENTERS and not snapshot.in_battle
                    and snapshot.hp_overflow_only and hasattr(getattr(self.policy, 'heal', None), 'latched')):
                # Give the normal healing trip time to finish. The state remains invalid for saving
                # and the grace is still bounded.
                invalid_grace = CENTER_GRACE_FRAMES
        if self.invalid_frame is not None and frame - self.invalid_frame > invalid_grace:
            self._unstick(self.invalid_frame, "game state glitched")
        elif config.STUCK_RELOAD_SECONDS and frame - self.stuck_frame > config.STUCK_RELOAD_SECONDS * FRAMES_PER_SECOND:
            recover = getattr(self.policy, 'recover_stall', None)
            if self.parked is not None and self.parked[1] == self.stuck_frame:
                # The player has not moved since the last park, so setting a project aside did not free
                # it. A screen the policy misreads held a Red run in the link cable help this way for
                # hours. Go back to a save from before the stall began.
                self._unstick(self.parked[0], "stuck")
            elif (recover and self.snapshot and self.snapshot.valid and not self.snapshot.in_battle
                    and self.supervisor.may_park(RELOAD_AFTER_PARK)):
                self._drop_pin(pin.STUCK)
                recover(self.snapshot)
                invariants.note_climb(self, PARK)
                self.parked = (self.stuck_frame, frame)
                self.stuck_frame = frame
                self.input_epoch += 1
                log.warning('stationary objective abandoned, replanning without a save reload')
            else:
                self._unstick(self.stuck_frame, "stuck")
        elif (self.battle_frame is not None and frame - same_battle.of(self).timed_from(battle_clock.timed_from(self))
              > config.BATTLE_TIMEOUT_SECONDS * FRAMES_PER_SECOND):
            self._unstick(self.battle_frame, NEVER_ENDED)
        elif self.battle_frame is not None and self.policy.hopeless_battle(self.snapshot):
            # The player has worked out that neither side can finish, so the timeout has nothing to wait for.
            self._unstick(self.battle_frame, CANNOT_END)
        self._check_stall()

    def _release_journal(self, events, snap):
        """Quote the PC value of a spare the policy let go, and say once when the PC is full with nothing
        that may go, with the box counts and the objective waiting for room (pcvalue.full_alert)."""
        from .pcvalue import full_alert, full_notice
        policy = getattr(self, 'policy', None)
        # The note of the release the policy started, not the next target's.
        note = getattr(policy, 'released_note', None)
        for ev in events:
            if ev.type == 'release' and note and ev.title == f"Said goodbye to a spare {SPECIES_NAMES.get(note[0], f'#{note[0]}')}":
                ev.body += f' PC value: {note[1]}.'
        free = storage_headroom(snap)
        blocked = bool(getattr(policy, 'pc_deadlock', False)) and free <= 0
        if policy is not None and full_notice(self.store, blocked, free):
            details = policy.details() if hasattr(policy, 'details') else {}
            waiting = [(details.get('objective') or {}).get('title')]
            text = full_alert(getattr(snap, 'box_counts', ()), waiting)
            events.append(Event('pc_full', 'PC full', f'{text} Release or unlock one from the PC tab.',
                                priority=HIGH, tags='warning'))

    def _bag_wait_journal(self, events, snap):
        """Say once that the story waits on bag room, while a story step stands down for a full bag with
        nothing to store or sell and the team trains in its place (progression.bag_full_training). The step
        said is kept in the store, so a restart does not repeat it, and a free bag entry clears it."""
        from .policies.progression import BAG_SLOTS
        waits = getattr(getattr(self, 'policy', None), 'story_waits', None)
        said = self.store.read(BAG_WAIT_KEY)
        if said and len(getattr(snap, 'items', ())) < BAG_SLOTS:
            self.store.set(BAG_WAIT_KEY, None)
        elif waits and waits[0] != said:
            self.store.set(BAG_WAIT_KEY, waits[0])
            events.append(Event('bag_full', 'Story waits on bag room',
                                f'{waits[1]}, so the team trains until an entry frees.',
                                priority=HIGH, tags='warning'))

    _headroom = staticmethod(storage_headroom)

    @staticmethod
    def _identity(mon):
        from .trade.preferences import identity
        return identity(mon)

    @staticmethod
    def _request_slots(snapshot, key):
        from .policies.team import request_slots
        return request_slots(snapshot, key)

    def set_trade_preference(self, key, state):
        done, response = threading.Event(), {}
        self.commands.put(('trade_preference', (key, state, done, response)))
        if not done.wait(15):
            raise ValueError('The preference update is still pending. Refresh before retrying.')
        if 'error' in response:
            raise ValueError(response['error'])

    def _set_trade_preference(self, key, state):
        from .trade.preferences import update
        from .web.pokedex import live_status
        snapshot = read_snapshot(self.pb.memory, self.frame)
        if not snapshot.valid or not snapshot.started:
            raise ValueError('Wait for the adventure to be ready before changing partner protection.')
        update(self.store, live_status(snapshot.to_dict()), key, state)
        self.snapshot = snapshot
        self.input_epoch += 1

    def trade(self, action, transaction):
        done, response = threading.Event(), {}
        self.commands.put(('trade', (action, transaction, done, response)))
        if not done.wait(15):
            raise ValueError('Trade command is still pending, retry the same transaction')
        if 'error' in response:
            raise ValueError(response['error'])
        return response['result']

    def _trade(self, action, transaction):
        hold = self.store.get('trade_hold')
        if hold and hold['id'] != transaction:
            raise ValueError('Another exchange holds this game')
        if action == 'prepare':
            if hold and hold.get('source'):
                return hold
            if not hold:
                s = read_snapshot(self.pb.memory, self.frame)
                if self.paused or not s.valid or not s.started or s.in_battle or s.textbox or s.start_menu:
                    raise ValueError('Waiting for an unpaused overworld safe point')
                self.paused = True
                self.manual_mode = False
                self.snapshot = s
                hold = {'id': transaction, 'source': None, 'phase': 'preparing'}
                self.store.set('trade_hold', hold)
            self._autosave(trade_prepare=True)
            hold.update(source=self.store.latest_state().name, phase='prepared')
            self.store.set('trade_hold', hold)
            return hold
        if not hold:
            if action in ('load', 'release') and self.store.get('trade_barrier') != transaction:
                raise ValueError('This exchange has not committed')
            return {'id': transaction, 'phase': 'released'}
        if action == 'load':
            if hold['phase'] != 'loaded':
                path = self.store.state_path(f'auto-v1-trade-{transaction}.state')
                if not path or self.store.get('trade_barrier') != transaction:
                    raise ValueError('The committed checkpoint is not ready')
                self._load_state_file(path)
                events = self.store.events(limit=1, types=('trade', 'obtain'))
                if events:
                    self.last_achievement = events[0]
                hold['phase'] = 'loaded'
                self.store.set('trade_hold', hold)
            return hold
        if action == 'release':
            if hold['phase'] != 'loaded':
                raise ValueError('The exchanged inventory has not loaded')
        elif action == 'abort':
            if self.store.get('trade_barrier') == transaction:
                raise ValueError('A committed exchange cannot be cancelled')
            # From here on only the removed coordinator's records say whether the other game committed.
            if self.store.state_path(f'auto-v1-trade-{transaction}.state'):
                raise ValueError('The other game may have traded already, so PokeSim 0.7.18 must finish this exchange')
            source = self.store.state_path(hold['source']) if hold.get('source') else self.store.latest_state()
            if source:
                self._load_state_file(source)
        else:
            raise ValueError('Unknown trade action')
        self.store.set('trade_hold', None)
        self.paused = False
        self.policy.on_restore()
        if hasattr(self, 'statistics'):
            self.statistics.reset_baseline()
        self.stuck_frame = self.frame
        return {'id': transaction, 'phase': 'released'}

    def _side_command(self, name, arg) -> bool:
        if name == 'trade_preference':
            key, state, done, response = arg
            try:
                self._set_trade_preference(key, state)
            except Exception as error:
                response['error'] = str(error)
            finally:
                done.set()
            return True
        if name == 'trade':
            action, transaction, done, response = arg
            try:
                response['result'] = self._trade(action, transaction)
            except Exception as error:
                response['error'] = str(error)
            finally:
                done.set()
            return True
        if getattr(self, 'store', None):
            preparation = self.store.get('interaction_preparation') or {}
            if preparation.get('phase') in PREPARING and name == 'pause' and getattr(self, 'preparation', None):
                from .runtime.preparation import cancel
                cancel(self, preparation['id'])
        return False

    def _take_control(self, name):
        if name == 'take_control':
            self.input_epoch += 1
        if not self.manual_mode:
            self.policy.on_restore()
            if hasattr(self, 'statistics'):
                self.statistics.reset_baseline()

    def _resume(self):
        self._reset_transient()

    def _flush_before_restart(self):
        if hasattr(self, 'statistics'):
            self.statistics.flush()

    def _new_game(self):
        """The rows the new game starts with, which the restart's transaction writes. The trade and
        reward barriers stay, so a named checkpoint from before a trade or a gift still cannot load."""
        from . import adventure_records, catches, milestones, shiny
        values = {'play_clock': PlayClock().state_dict(), milestones.KEY: milestones.empty(),
                  adventure_records.KEY: adventure_records.fresh()}
        if getattr(self, 'catch_tracker', None) is not None:
            values[catches.KEY] = self.catch_tracker.empty(True)
        if getattr(self, 'shiny_tracker', None) is not None:
            values[shiny.KEY] = shiny.fresh(self.shiny_tracker.supported)
        return values

    def _start_new_game(self):
        """Boot the committed new game, with trackers that hold nothing of the old one in memory."""
        from .goal_time import GoalTime
        self.pb.stop(save=False)
        self.loop_guard = LoopGuard(lambda: self.play_clock.frames, replaying=lambda: self.supervisor.reloads > 0)
        self.invariants = invariants.worker(self, 1)
        # The restart emptied the old run's reload streak from the store, so it cannot hold the new one stalled.
        self.supervisor = Supervisor(self.store)
        self.goal_time = GoalTime(self.store)
        if hasattr(self, 'milestones'):
            from .milestones import MilestoneTracker
            self.milestones = MilestoneTracker(self.store)
        if getattr(self, 'catch_tracker', None) is not None:
            from .catches import CatchTracker
            self.catch_tracker = CatchTracker(self.store, self.rom_sha1, fresh=True)
        if getattr(self, 'shiny_tracker', None) is not None:
            from .shiny import ShinyTracker
            self.shiny_tracker = ShinyTracker(self.store, self.rom_sha1)
        if hasattr(self, 'statistics'):
            from .statistics import StatisticsTracker
            self.statistics = StatisticsTracker(self.store)
            # The capture baseline moves to the new game's empty count.
            self.statistics.flush()
        self.mem = RunMemory()
        self.legendary_recovery = LegendaryRecovery()
        self.last_achievement = None
        self.play_clock = PlayClock()
        # The old game's quiet stretch counted on its clock, which the new game starts again at 0.
        self.stall = worker_watch(self.store)
        # Gift spacing counts on the PlayClock, so the last game's gift frame means nothing on the new clock.
        self._reward_frame = None
        self.snapshot = None
        # The restart's transaction dropped the old seed, so the new game draws its own starter and choices.
        self.adventure_seed = self.policy.seed = seeds.adventure_seed(self.store)
        self.policy.reset()
        if hasattr(self.policy, 'collection'):
            self.policy.collection.repeats = self.invariants.repeats
        self.pb = self._boot(tracer=getattr(self, 'tracer', None))
        self._audio_enabled = False
        self.frame = 0
        self.paused = self.manual_mode = False
        self._reset_transient(clear_observation=True)

    def _guards(self):
        """The stuck, battle and glitch guards, which stand aside while a person or a trade has the game."""
        if not self.manual_mode and not self.paused and not getattr(self, 'preparation', None):
            self._check_guards()

    def _run(self):
        # The autosave counts game time, so a replay saves on the same frames at any pace. A reload
        # rewinds the frame and the cadence counts again from there.
        loop = GameLoop(self, Decider(lambda: self.play_clock.frames, write_gen1_options), self._tick, guards=self._guards,
                        autosave=self._autosave)
        running = True
        self.consecutive_errors = 0
        input_epoch = self.input_epoch
        tracer = getattr(self, 'tracer', None)
        while running and not getattr(self, "stopping", False):
            try:
                if tracer is not None:
                    tracer.ensure(self._manifest, self.policy)
                while running and not self.commands.empty():
                    name, arg = self.commands.get_nowait()
                    trace.note(self, 'command', trace.command(name, arg))
                    running = self._handle_command(name, arg)
                if not running:
                    break
                if input_epoch != self.input_epoch:
                    loop.pending.clear()
                    input_epoch = self.input_epoch
                    while not self.manual.empty():
                        self.manual.get_nowait()
                if not self.manual.empty():
                    loop.pending = [self.manual.get_nowait()]
                elif self.manual_mode:
                    # One frame at a time, so a press waits at most a frame for the loop to pick it up.
                    loop.pending = [Action(None, 0, 1)]
                elif self.paused:
                    self.last_activity = time.monotonic()
                    self.consecutive_errors = 0
                    loop.pending.clear()
                    time.sleep(0.1)
                    continue
                if not loop.pending:
                    snap = read_snapshot(self.pb.memory, self.frame)
                    preparation = getattr(self, 'preparation', None)
                    loop.decide(snap, preparation)
                    # After the decision, so a reserve refusal it made names itself.
                    self._report_missed_shiny(snap)
                    if activity_events := invariants.decided(self, snap, self.mem, preparation):
                        self._handle_events(activity_events, snap)
                    if self.paused:
                        continue
                act = loop.pending[0]
                nav = getattr(self.policy, "nav", None) if self.manual_mode else None
                if nav and act.button in ("up", "down", "left", "right") and not self.pb.memory[W_WALK_COUNTER]:
                    before = read_snapshot(self.pb.memory, self.frame)
                    if not before.in_battle and not before.textbox and not before.start_menu:
                        nav.issued((before.map, before.x, before.y), act.button, self.frame)
                loop.act()
                if nav:
                    after = read_snapshot(self.pb.memory, self.frame)
                    nav.observe((after.map, after.x, after.y), self.frame, bool(self.pb.memory[W_WALK_COUNTER]),
                                interrupted=bool(after.in_battle or after.textbox or after.start_menu))
                if getattr(self, 'isolated_ram', False) and getattr(self.policy, 'tm_plan', None):
                    from .runtime.tm_purchase import purchase
                    purchase(self)
                if getattr(self, 'isolated_ram', False):
                    from .runtime.reward_delivery import deliver, reward_due, schedule
                    if reward_due(self):
                        schedule(self, True)
                        delivered = deliver(self, league_rewards=config.LEAGUE_REWARDS,
                                            mew_event=config.MEW_EVENT)
                        schedule(self, delivered)
                self.last_activity = time.monotonic()
                self.consecutive_errors = 0
            except Exception:  # noqa: BLE001
                if loop_failed(self, log):
                    break
        try:
            if not getattr(self, "fatal_error", None):
                self._autosave()
        except Exception:
            self.fatal_error = 'The final save failed. Check disk space and the logs before relaunching.'
            log.exception('Final emulator save failed')
        finally:
            if tracer is not None:
                tracer.close()
            self.pb.stop(save=False)
