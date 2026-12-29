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
    # What a person asked for (runtime/requests.py), or None in a policy that takes no requests.
    requests = None
    # The bot's own jobs for the Queue page (runtime/jobs.py), or None where no page shows them.
    jobs = None
    # Whether a request's catch is still being judged after its battle, so its limit does not end it yet.
    judging_catch = False

    def step(self, ctx: PolicyContext) -> list[Action]:
        """One or more actions to play in order before the policy is asked again."""
        raise NotImplementedError

    def describe(self) -> str:
        return self.name

    def state_dict(self) -> dict:
        """A policy with state saves it under a ``version`` its load checks."""
        return {}

    def load_state_dict(self, state: dict):
        """Calls ``on_restore`` itself, so a caller does not."""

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

    def catalogue(self, snapshot, query=None, limit=None) -> dict:
        """The goal catalogue (planning/catalogue.py). A ValueError says why there is none."""
        raise ValueError('This policy has no goal list')

    def request_options(self, snapshot, kind, target) -> dict:
        """What a person can ask of ``target``, a species for a hunt or a held Pokémon otherwise, and why not
        (docs/design/goal-queue.md section 5)."""
        raise ValueError('This policy takes no requests')

    def bot_story(self, snapshot) -> dict | None:
        """The ``title`` and ``note`` of the story while it goes before every job, or None."""
        return None

    def bot_job(self, snapshot):
        """What the bot does of its own accord now (planning/jobs.py Now)."""
        raise NotImplementedError

    def bot_jobs(self, snapshot):
        """The bot's own next jobs as its last pick ranked them, best first, or None when it ranked none."""
        raise NotImplementedError

    def bot_pick(self):
        """An object that is another one after each new ranking, or None before the first."""
        raise NotImplementedError

    def bot_job_met(self, snapshot, job) -> bool:
        """Whether the goal of a ranked ``job`` is reached already."""
        raise NotImplementedError
