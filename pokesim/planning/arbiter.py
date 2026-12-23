"""One utility arbiter that picks the next goal, for both generations.

Each generation's adapter turns its goal sources into candidates. A candidate says how much progress
it buys and how many frames it is expected to take. The arbiter takes the highest tier that has an
active candidate and, within it, the most value per frame. A candidate that cuts into a running goal
adds the frames lost by leaving it. Ties break on key, so the same list always gives the same pick.

A passive candidate, such as Day Care steps or a clock wait, accrues while something else runs and is
never chosen. The arbiter keeps no game knowledge and no value weights. Values come in on each
candidate from the adapter that built it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum


class Tier(IntEnum):
    """A higher tier always goes first, whatever the scores. A lower number is a higher tier."""
    STORY = 0
    UPKEEP = 1
    # New Pokédex entries and what opens them.
    PROGRESS = 2
    # A marathon that is due. It goes after new entries and urgent supplies and before every upgrade,
    # and its own cooldown keeps it rare (docs/marathon.md).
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
    # A wait that accrues on any walk. It is never chosen.
    passive: bool = False
    # Frames lost by cutting into the running goal: the walk back to it and any puzzle that resets.
    interrupt_frames: float = 0.0
    # The adapter's own goal, handed back with the pick. It takes no part in comparing candidates.
    goal: object = field(default=None, compare=False)

    @property
    def score(self):
        """Value per frame. A candidate expected to take no frames counts as taking one."""
        return self.value / max(self.expected_frames + self.interrupt_frames, 1.0)


def ahead(candidate, tier):
    """Whether ``candidate`` ranks above every candidate ``tier`` could offer, so that tier cannot win."""
    return candidate.tier < tier


def _lane(candidate, pinned):
    """Where a pin puts a candidate. Upkeep still goes first, then the pinned key, then the rest."""
    if pinned is None:
        return 0
    if candidate.tier == Tier.UPKEEP:
        return 0
    return 1 if candidate.key == pinned else 2


def _order(candidate, pinned=None):
    return _lane(candidate, pinned), int(candidate.tier), -candidate.score, candidate.key


def rank(candidates, pinned=None):
    """The candidates that may be chosen, best first. Passive candidates are left out.

    ``pinned`` is the key a manager set as the next activity. It goes after upkeep and before every
    other candidate. Without a pin, or when no active candidate has its key, the order is the usual one.
    """
    active = [candidate for candidate in candidates if not candidate.passive]
    if all(candidate.key != pinned for candidate in active):
        pinned = None
    return sorted(active, key=lambda candidate: _order(candidate, pinned))


def choose(candidates, state=None, pinned=None):
    """The candidate to run next, or None when the list is empty or holds only passive waits.

    ``state`` is the snapshot the candidates were built from. The arbiter reads nothing from it, since
    each adapter puts what the snapshot says into its candidates. ``pinned`` is as for ``rank``.
    """
    ranked = rank(candidates, pinned)
    return ranked[0] if ranked else None
