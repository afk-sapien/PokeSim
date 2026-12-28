"""The one policy shape both generations play through.

This module imports no game data, so a Gen II worker never loads Gen I code through it.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

BUTTONS = ("up", "down", "left", "right", "a", "b", "start", "select")


def stack_pointer(emulator):
    return getattr(getattr(emulator, 'register_file', None), 'SP', None)


@dataclass(frozen=True)
class Action:
    """Press ``button`` for ``hold`` frames, then release and wait ``gap`` frames. No button waits without a
    press. With no ``gap`` the host waits its generation's own: 2 frames in Gen I and 16 in Gen II."""
    button: str | None = None
    hold: int = 8
    gap: int | None = None

    def frames(self, wait):
        return self.hold + (wait if self.gap is None else self.gap)


@dataclass(frozen=True)
class Hold(Action):
    """An action whose press ends early once ``stop(frames held so far)`` is true. ``hold`` is the longest the
    button stays down."""
    stop: Callable[[int], bool] | None = field(default=None, compare=False)


@dataclass
class PolicyContext:
    snapshot: object            # the generation's ram.Snapshot
    clock: int = 0              # game frames that never rewind: PlayClock frames, or the run's frame count
    mem: object = None          # live memory view (pyboy.memory) for policies that read the screen
    sp: int | None = None       # CPU stack pointer, for Core's continue-only text check

    def __post_init__(self):
        if isinstance(self.mem, (int, float)):
            raise TypeError('PolicyContext takes (snapshot, clock, mem, sp). stuck_seconds and real_time are gone')


class Stillness:
    """Frames the player has stood on one tile outside battle, on the context clock."""

    def __init__(self):
        self.pos = self.since = None

    def frames(self, ctx):
        s = ctx.snapshot
        pos = (s.map, s.x, s.y)
        if (self.since is None or ctx.clock < self.since or pos != self.pos
                or s.in_battle or not s.started):
            self.pos, self.since = pos, ctx.clock
        return ctx.clock - self.since


class Policy(Protocol):
    """What a host asks of a policy. Subclassing it gives a policy the defaults below."""

    name = 'base'
    # The next activity a manager set (planning/pin.py), or None. Never saved.
    pin = None

    def step(self, ctx: PolicyContext) -> list[Action]:
        """One or more actions to play in order before the policy is asked again."""
        raise NotImplementedError

    def describe(self) -> str:
        return self.name

    def state_dict(self) -> dict:
        """A policy with state saves it under a ``version`` its load checks."""
        return {}

    def load_state_dict(self, state: dict):
        """Clears the pin and calls ``on_restore`` itself, so a caller does neither."""

    def on_restore(self):
        """Discard in-flight actions after a rewind or manual intervention."""

    def reset(self):
        """Start over for a new game."""

    def details(self) -> dict:
        return {}

    def goal_record(self) -> dict | None:
        """The running goal in the shape both generations share (docs/design/typed-goals.md), or None."""
        return None

    def hopeless_battle(self, snapshot) -> bool:
        """Whether the battle under way can never end, so waiting out the battle timeout gains nothing."""
        return False

    def goals(self, snapshot, query=None) -> tuple[list[dict], str | None]:
        """(the goals a manager can set as the next activity, why the list is empty)."""
        return [], 'This policy has no goal list'

    def catalogue(self, snapshot, query=None, limit=None) -> dict:
        """The goal catalogue (planning/catalogue.py). A ValueError says why there is none."""
        raise ValueError('This policy has no goal list')

    def pin_goal(self, snapshot, key):
        """Set ``key`` as the next activity. A ValueError says why it cannot be."""
        raise ValueError('This policy has no goal list')

    def unpin_goal(self):
        """Clear the next activity."""

    def drop_pin(self):
        """Returns the label dropped, or None with no pin."""
        return None

    def restore_pin(self, pin):
        raise ValueError('This policy has no goal list')
