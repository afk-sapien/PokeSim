"""Picks the next goal: the highest tier with an active candidate, then the most value per frame.

Ties break on key, so the same list always gives the same pick.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum


class Tier(IntEnum):
    """A lower number always goes first, whatever the scores."""
    STORY = 0
    UPKEEP = 1
    # New Pokédex entries and what opens them.
    PROGRESS = 2
    # A marathon that is due (docs/marathon.md).
    RACE = 3
    # Better copies, training and other gains to what is already registered.
    UPGRADE = 4
    FILLER = 5


@dataclass(frozen=True)
class Candidate:
    key: str
    tier: Tier
    # Progress the goal buys, such as dex entries, level credit or a better copy.
    value: float
    # Travel plus the expected encounters times the frames per encounter.
    expected_frames: float
    # A wait that accrues on any walk, such as Day Care steps. It is never chosen.
    passive: bool = False
    # Frames lost by cutting into the running goal: the walk back to it and any puzzle that resets.
    interrupt_frames: float = 0.0
    goal: object = field(default=None, compare=False)
    # Its place in its tier when an order other than the score decides, the lowest first.
    place: int = 0

    @property
    def score(self):
        return self.value / max(self.expected_frames + self.interrupt_frames, 1.0)


def ahead(candidate, tier):
    return candidate.tier < tier


def _lane(candidate, pinned):
    """Upkeep goes first, then the pinned key, then the rest."""
    if pinned is None:
        return 0
    if candidate.tier == Tier.UPKEEP:
        return 0
    return 1 if candidate.key == pinned else 2


def _order(candidate, pinned=None):
    return _lane(candidate, pinned), int(candidate.tier), candidate.place, -candidate.score, candidate.key


def rank(candidates, pinned=None):
    """The active candidates, best first. ``pinned`` is the key of a person's request."""
    active = [candidate for candidate in candidates if not candidate.passive]
    if all(candidate.key != pinned for candidate in active):
        pinned = None
    return sorted(active, key=lambda candidate: _order(candidate, pinned))


def choose(candidates, state=None, pinned=None):
    ranked = rank(candidates, pinned)
    return ranked[0] if ranked else None
