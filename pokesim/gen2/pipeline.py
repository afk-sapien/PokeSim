"""The Gen II overworld decision on the decide pipeline (docs/design/decide-pipeline.md).

The order of ``SITES`` decides what runs: a goal needs every enabler whose site comes later, the latest
first.
"""
from __future__ import annotations

from dataclasses import replace

from ..planning import decide, values
from ..planning.arbiter import Candidate, Tier
from ..planning.decide import Offer

ERRAND_FRAMES = 3000
STORY_FRAMES = 12000

# Every overworld site in the order the step reaches it: the site, its source and the need it serves.
SITES = (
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
)

# Sites whose goal is under way, and sites the game forces by map.
HOLDS = frozenset({'holds'})
FORCED = frozenset({'sudowoodo', 'well_boulder'})

NEEDS = decide.needs(SITES)
SOURCES = {site: source for site, source, _ in SITES}
SERVES = {site: serves for site, _, serves in SITES}
# The sources of errands, the goals that serve a need of the goal behind them.
ERRANDS = frozenset(source for _, source, serves in SITES if serves)


def offer(site, goal, candidate, source=None, commit=None):
    """``commit`` runs only when the offer is picked. ``source`` replaces the site's source, as a rung's
    name does."""
    return Offer(source or SOURCES.get(site, 'legacy'), goal, candidate, needs=NEEDS.get(site, ()),
                 serves=SERVES.get(site, ''), hold=site in HOLDS, forced=site in FORCED, commit=commit)


def story_candidate(goal, kind, tier=Tier.STORY):
    return Candidate(goal.key, tier, values.NEW_ENTRY, STORY_FRAMES, goal=kind)


class Ballot:
    """The offers of one Gen II overworld decision, which ``decide.decide`` picks from.

    Each method that adds an offer returns the goal that runs now. Only the offer that runs writes.
    ``pinned`` is the key of the offer a manager pinned (planning/pin.py).
    """

    def __init__(self):
        self.offers = []
        self.pinned = None
        self._decision = None
        self._committed = None

    @property
    def decision(self):
        if self._decision is None:
            self._decision = decide.decide(self.offers, self.pinned)
        return self._decision

    @property
    def running(self):
        return self.decision.pick

    @property
    def goal(self):
        running = self.running
        return None if running is None else running.goal

    def _add(self, *offered):
        self.offers.extend(offered)
        self._decision = None
        return self.goal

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
        return self.offer(goal, site, self.errand_candidate(goal.key, SOURCES.get(site, 'legacy')), commit)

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

    def resume(self, picked):
        """Offer the errand an earlier decision picked again. Its writes already ran, so it carries none."""
        return self._add(replace(picked, hold=True, parked=None, commit=None))

    def commit(self):
        """Run the writes of the offer that runs, once per offer, so calling this again is safe."""
        running = self.running
        commit = None if running is None else running.commit
        if commit is not None and commit is not self._committed:
            self._committed = commit
            commit()
