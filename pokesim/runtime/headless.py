"""Play a cartridge of either generation with its policy and no application around it.

The stall finder, the stuck scenarios, the ladder and the replay tools share this, so a checkpoint one of
them writes replays in the others and in the application. The cartridge picks its generation's adapter
(runtime/adapter.py), and only that generation's code is imported.

A Gen II run keeps the parts of the runtime that decide where the run goes: the clock locked to game
time, the League count past the cartridge's cap, the Mart stock and the recovery the guards start when
the screen stops changing. Like a Red, Blue or Yellow run, it also keeps the walked steps, the returns,
the Champion counter's offers and the legendary retries in a store of its own (``open_store``).
Rewards, statistics, trades and notifications stay out.
"""
from __future__ import annotations

import io
from pathlib import Path

from .. import progress_events
from ..checkpoints import CheckpointStore, open_state
from ..seeds import RELOAD_IDLE, reload_idle
from . import trace as runtime_trace
from .adapter import adapter_for
from .game_loop import Decider, GameLoop
from .manifest import checkpoint_manifest
from .policy import BUTTONS
from .supervision import Tables


class RunClock:
    """The run's frames as the PlayClock the counters read, which a reload never takes back, and the frames
    a healthy hunt spent from its budget, which no quiet clock counts (invariants.spare), with each hunt's
    share of them (invariants.allowance)."""

    def __init__(self, run):
        self.run, self.exempt, self.settled = run, 0, None
        self.hunts, self.spared = 0, {}

    @property
    def frames(self):
        return self.run.frame

    def take_hunts(self, data):
        """Go on from the hunt counts a save's PlayClock kept, as a live worker does, so a hunt taken up
        from that save spares only what is left of its cap."""
        from ..play_clock import PlayClock
        clock = PlayClock(data)
        self.hunts, self.spared = clock.hunts, clock.spared


class HeadlessRun(runtime_trace.HeadlessPins):
    # A tool that saves screenshots renders every frame.
    render = False
    tracer = None

    def __init__(self, rom, checkpoint=None, seed=7, rng=None, trace=None, pins=None, reseed=False,
                 fair_wild_dvs=None, data_root=None):
        """``trace`` is a folder to record the run in, one segment from the start, as an adventure's
        trace folder keeps them. None records nothing. ``pins`` is a trace segment's ``pin_script``, the
        pins a replay of it sets. ``reseed`` gives a loaded checkpoint's policy ``seed`` in place of the
        random state it saved. ``fair_wild_dvs`` rerolls wild DVs in Red, Blue and Yellow, keyed from the
        seed when True or by the bytes given. ``data_root`` is where Gen II reads its game data."""
        rom = Path(rom)
        self.adapter = adapter_for(rom.read_bytes(), data_root)
        self.generation, self.rom_sha1 = self.adapter.generation, self.adapter.sha1
        # A scenario passes its own generator so that a failure replays the same way.
        self.rng, self.seed = rng, seed
        self.frame = 0
        self.play_clock = RunClock(self)
        # The journal entries the last read confirmed, which the read wrote to the run's store.
        self.events = []
        self.adapter.boot(self, rom, trace=trace, fair_wild_dvs=fair_wild_dvs)
        from ..invariants import Invariants
        # The waste counters the application's worker keeps, counted at each decision (adapter.decided).
        self.invariants = Invariants(self.generation, exempt=lambda: self.play_clock.exempt,
                                     settled=lambda frame: progress_events.settled(getattr(self, 'store', None), frame))
        self.policy = self.adapter.new_policy(self, seed)
        # The goals' stand-downs count on the run's frames, which a reload keeps, as the PlayClock does live.
        self.policy.monitor_tables = Tables(clock=lambda: self.frame)
        settings = self.adapter.settings
        options = self.adapter.options if settings.options_each_decision else None
        self.loop = GameLoop(self, Decider(lambda: self.frame, options, wait=settings.wait), self.tick)
        if checkpoint:
            # A checkpoint carries the policy's own random state, so every run of one checkpoint
            # makes the same choices whatever seed is asked for. Exploring needs the seed to matter;
            # replaying a saved stall needs the original choices, so this is the caller's decision.
            self._load(Path(checkpoint), reseed=reseed, first=True)
        else:
            self.adapter.start_fresh(self)
        self.take_pins(pins)
        if self.tracer is not None:
            self.tracer.ensure(self.manifest, self.policy)

    def _load(self, path, reseed=False, first=False):
        metadata = CheckpointStore(path.parent).checkpoint_metadata(path)
        if not metadata:
            raise ValueError('A checkpoint manifest is required for a faithful replay')
        self.adapter.check(metadata)
        self.adapter.before_load(self, first)
        if first:
            # The run counts its frames on from the save's, before the policy reads a wait timed on them.
            # A reload keeps counting, so the frames never go back.
            self.frame = metadata.get('frame', 0)
            # A reload keeps the run's own hunt counts, as PlayClock.restore does live.
            if metadata.get('play_clock'):
                self.play_clock.take_hunts(metadata['play_clock'])
        with open_state(path) as stream:
            self.pb.load_state(stream)
        self.resume(metadata, reseed=reseed, first=first)
        return metadata

    def resume(self, metadata, reseed=False, first=False):
        """Take the policy and run memory a load's ``metadata`` carries, after the load itself."""
        for button in BUTTONS:
            self.pb.button_release(button)
        # The load clears the pin and discards in-flight actions, as in the application.
        self.policy.load_state_dict(metadata.get('policy_state', {}))
        if reseed:
            self.policy.rng.seed(self.seed)
        self.adapter.after_load(self, metadata, first)

    def reload(self, path, why):
        """Go back to a checkpoint as the application's guards do for ``why`` (runtime/supervision.py),
        idling a moment so the trouble differs. As there, the reload writes its progress row first and the
        counters forget their last reads after it."""
        frame = self.frame
        progress_events.reload(self.store, why)
        with runtime_trace.reason(self, 'reload'):
            self._load(Path(path))
        self.invariants.reset()
        # The same save and the same choices would replay the same trouble. A scenario's own
        # generator picks the idle, and otherwise the reload stream does, so a rerun idles the same.
        self.tick(1 + self.rng.randrange(RELOAD_IDLE) if self.rng else reload_idle(self.seed, frame))

    def open_store(self):
        """A store of the run's own, in a folder ``stop`` removes. Its claims count on the run's frames,
        as an adventure's on its PlayClock."""
        import tempfile

        from ..store import Store
        self.store_dir = tempfile.TemporaryDirectory(prefix='pokesim-run-')
        self.store = Store(Path(self.store_dir.name))
        self.store.clock = lambda: self.frame
        self.store.exempt = lambda: self.play_clock.exempt
        self.store.settled = lambda: self.play_clock.settled

    def manifest(self):
        """The manifest a checkpoint of this moment carries."""
        return checkpoint_manifest(self.policy, rom_sha1=self.rom_sha1, rom_sha256=self.pb.rom_sha256,
                                   frame=self.frame, **self.adapter.manifest_fields(self))

    def state(self):
        """The save state of this moment."""
        self.adapter.before_save(self.pb)
        stream = io.BytesIO()
        self.pb.save_state(stream)
        return stream.getvalue()

    def save(self, path, compress=False):
        """Write a checkpoint the application and the replay tools both accept. ``compress`` writes
        the state and its manifest gzipped, as the library keeps journal saves."""
        return CheckpointStore(path.parent).write_checkpoint(self.state(), self.manifest(), name=path.name,
                                                             compress=compress)

    def read(self):
        """The snapshot of the game as it is now."""
        return self.adapter.read(self)

    def tick(self, frames):
        if frames > 0:
            self.pb.tick(frames, render=self.render)
            self.frame += frames

    def step(self, snapshot):
        """One decision, counted as the application's worker counts it, and its actions, through the loop
        the application plays."""
        self.feed_pins(snapshot)
        self.loop.decide(snapshot)
        self.adapter.decided(self, snapshot)
        while self.loop.pending:
            self.loop.act()
        self.adapter.after_step(self, snapshot)

    def waiting(self, snapshot):
        """Whether the run is waiting on purpose, which the stall watch does not count."""
        return self.adapter.waiting(self, snapshot)

    def stop(self):
        if self.tracer is not None:
            self.tracer.close()
        self.pb.stop(save=False)
        if getattr(self, 'store_dir', None) is not None:
            self.store.close()
            self.store_dir.cleanup()
