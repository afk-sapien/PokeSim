"""Each ball thrown in a wild battle restarts the hung-battle clock, in every generation.

A static legendary can outlast BATTLE_TIMEOUT_SECONDS while the battle still moves: Lugia's catch rate of
3 lets about one Ultra Ball in eighty land. A battle cannot add balls to the bag, so the clock restarts at
most once for each ball carried in. A throw never moves the battle's start, so a reload still lands before
the battle and not on a save taken part way through it.
"""
from __future__ import annotations


def gen1_balls(snapshot):
    """The bag's balls that count as throws. A Master Ball ends the battle it is thrown in, and the Safari
    Zone keeps its own count outside the bag."""
    from ..policies.battle import BALLS
    return sum(count for item, count in snapshot.items if item in BALLS)


class ThrowClock:
    """The frame of the latest ball thrown in the current wild battle."""

    fewest = frame = None

    def look(self, snapshot, frame, count):
        """The frame of the latest throw in this wild battle, or None. An invalid snapshot changes nothing."""
        if not getattr(snapshot, 'valid', True):
            return self.frame
        if snapshot.in_battle != 1 or not getattr(snapshot, 'started', True):
            self.fewest = self.frame = None
            return None
        balls = count(snapshot)
        if self.fewest is not None and balls < self.fewest:
            self.frame = frame
        self.fewest = balls if self.fewest is None else min(self.fewest, balls)
        return self.frame

    def since(self, start):
        return start if start is None or self.frame is None else max(start, self.frame)


def note_throws(emulator, snapshot, count):
    """A reload sets ``throws`` to None as it rewinds the frames, so the clock starts again."""
    throws = getattr(emulator, 'throws', None)
    if throws is None:
        throws = emulator.throws = ThrowClock()
    throws.look(snapshot, emulator.frame, count)


def timed_from(emulator):
    """The frame an emulator's hung-battle timeout counts from."""
    throws = getattr(emulator, 'throws', None)
    return emulator.battle_frame if throws is None else throws.since(emulator.battle_frame)
