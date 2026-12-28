"""The Gen II overworld decision on the decide pipeline (docs/design/decide-pipeline.md).

The order of ``SITES`` decides what runs: a goal needs every enabler whose site comes later, the latest
first.
"""
from __future__ import annotations

from dataclasses import replace

from ..planning import decide, values
from ..planning.arbiter import Candidate, Tier

ERRAND_FRAMES = 3000
STORY_FRAMES = 12000

SITES = decide.Sites((
    ('story', 'story', ''),
    ('holds', 'holds', ''),              # An activity under way that no rung cuts into (collection.holds).
    ('rung', 'collection', ''),          # A collection rung's goal, whose source is the rung's name.
    ('current', 'current', ''),          # The goal a battle that is starting keeps.
    ('boss', 'boss', 'trained'),         # Training for the next boss.
    ('release', 'party', 'room'),        # A release that makes room in storage.
    ('talk_heal', 'heal', 'healthy'),    # A heal that a talk on the way runs under.
    ('partner', 'party', 'field_move'),  # A partner that knows a field move the party lacks.
    ('delete_hm', 'moves', 'field_move'),  # Deleting an HM to make room for the one the party lacks.
    ('shop', 'supplies', 'supplies'),
    ('heal', 'heal', 'healthy'),
    ('sudowoodo', 'sudowoodo', ''),      # The returned tree that walls off Route 36.
    ('well_boulder', 'well_boulder', ''),  # The Slowpoke Well boulder that shuts the player in.
), holds={'holds'}, forced={'sudowoodo', 'well_boulder'})
offer = SITES.offer
# The sources of errands, the goals that serve a need of the goal behind them.
ERRANDS = frozenset(SITES.sources[site] for site, serves in SITES.serves.items() if serves)


def story_candidate(goal, kind, tier=Tier.STORY):
    return Candidate(goal.key, tier, values.NEW_ENTRY, STORY_FRAMES, goal=kind)


class Ballot(decide.Ballot):
    """The offers of one Gen II overworld decision.

    Each method that adds an offer returns the goal that runs now. Only the offer that runs writes.
    """

    def __init__(self):
        super().__init__()
        self._committed = None

    @property
    def running(self):
        return self.decision.pick

    @property
    def goal(self):
        running = self.running
        return None if running is None else running.goal

    def offer(self, goal, site, candidate, commit=None, pinned=False):
        offered = offer(site, goal, candidate, commit=commit)
        if pinned:
            self.pinned = candidate.key
        return self._add(offered)

    def errand_candidate(self, key, kind, frames=ERRAND_FRAMES):
        """An errand takes the tier and value of the goal it serves."""
        running = self.running
        if running is None:
            return Candidate(key, Tier.UPKEEP, values.SMALL, frames, goal=kind)
        held = running.candidate
        return Candidate(key, held.tier, max(held.value, values.SMALL), frames, goal=kind)

    def errand(self, goal, site, commit=None):
        return self.offer(goal, site, self.errand_candidate(goal.key, SITES.sources.get(site, 'legacy')), commit)

    def extend(self, offers, pinned=None):
        """Add the collection rungs' offers (collection.Rungs)."""
        if pinned is not None:
            self.pinned = pinned
        return self._add(*offers)

    def park(self, goal, reason=decide.NO_ROUTE):
        """Park the latest offer of ``goal``, which cannot run now."""
        key = getattr(goal, 'key', None)
        offered = next((offered for offered in reversed(self.offers) if offered.key == key), None)
        if offered is None:
            return self.goal
        return self._add(replace(offered, parked=reason))

    def commit(self):
        """Run the writes of the offer that runs, once per offer, so calling this again is safe."""
        running = self.running
        commit = None if running is None else running.commit
        if commit is not None and commit is not self._committed:
            self._committed = commit
            commit()
