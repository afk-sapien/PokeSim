"""Errands: short trips that serve the goal under way, such as a heal or a shop visit
(docs/design/one-bot.md, section 5)."""
from __future__ import annotations


class Errand:
    """``offer`` gives (goal, commit), or ``(None, None)`` once the errand is done. ``commit`` writes its
    state only when the decision picks it. ``act`` gives the press at its site, or None when the usual
    arrival serves. ``reset`` forgets what a reload does not keep."""
    key = ''

    def offer(self, policy, snapshot):
        return None, None

    def act(self, policy, snapshot):
        return None

    def state_dict(self):
        return {}

    def load_state_dict(self, state):
        pass

    def reset(self):
        pass


class Trip:
    """The errand under way, held until the next errand decision ends it."""

    def __init__(self):
        self.goal = self.offer = None

    def start(self, goal, offer):
        self.goal, self.offer = goal, offer

    def end(self):
        self.goal = self.offer = None

    def resume(self, ballot):
        """The trip's goal on a step that did not reach the errand decision, offered again as it was picked,
        so menus and talks on the way run under the errand and not the goal behind it."""
        return self.goal if ballot is None else ballot.resume(self.offer)
