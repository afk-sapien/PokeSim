"""What one generation gives the shared runtime: its settings and the few things only its cartridge knows.

This module loads no game code, so a Gen II process never reads Gen I game data, and the reverse.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Protocol

from .game_loop import GEN1_WAIT, GEN2_WAIT


@dataclass(frozen=True)
class Settings:
    generation: int
    # The frames after a policy press whose action names no gap.
    wait: int
    options_each_decision: bool
    # Only the Gen II cartridge has a real-time clock, which follows game time.
    clock: bool
    reload_after_park: bool


GEN1 = Settings(generation=1, wait=GEN1_WAIT, options_each_decision=True, clock=False, reload_after_park=False)
GEN2 = Settings(generation=2, wait=GEN2_WAIT, options_each_decision=False, clock=True, reload_after_park=True)


class GameAdapter(Protocol):
    """One generation's part of a run. ``run`` is a ``HeadlessRun``. The emulators do not use it."""

    generation: int
    settings: Settings

    def boot(self, run, rom, trace=None, fair_wild_dvs=None):
        """Start the cartridge on ``run.pb``, with the tracer and the hooks the generation plays with."""

    def new_policy(self, run, seed):
        """The policy a new run of this cartridge plays with."""

    def start_fresh(self, run):
        """Start a new game with no checkpoint."""

    def read(self, run):
        """The snapshot of the game as it is now. A Gen I read also leaves the journal entries it confirms in
        ``run.events`` and writes them to the run's store."""

    def decided(self, run, snapshot):
        """Count the decision the policy just made from ``snapshot`` in ``run.invariants``."""

    def options(self, pb):
        """Write the text speed and battle animation byte."""

    def check(self, metadata):
        """Raise ValueError for a checkpoint another cartridge wrote."""

    def before_load(self, run, first):
        """What the run keeps from before a load."""

    def after_load(self, run, metadata, first):
        """What a load restores beyond the save state and the policy. ``first`` is the load a run starts from."""

    def manifest_fields(self, run):
        """The fields this generation's checkpoint manifest adds."""

    def before_save(self, pb):
        """Get the emulator ready for its save state to be taken."""

    def after_step(self, run, snapshot):
        """The guard a headless run keeps after each step."""

    def waiting(self, run, snapshot):
        """Whether the run waits on purpose, which the stall watch does not count."""


def generation(raw):
    """An unknown cartridge plays as Gen I."""
    from ..cartridges import identify
    cartridge = identify(raw)
    return cartridge.generation if cartridge is not None else 1


def adapter_for(raw, data_root=None):
    sha1 = hashlib.sha1(raw).hexdigest()
    if generation(raw) == 2:
        from ..gen2.adapter import Gen2Adapter
        return Gen2Adapter(raw, sha1, data_root)
    from ..adapter import Gen1Adapter
    return Gen1Adapter(raw, sha1)
