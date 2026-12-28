"""The Gen I overworld decision on the decide pipeline (docs/design/decide-pipeline.md).

Each site in ``strategic.py`` offers its goal on the step's ``Ballot`` under its site name. A goal needs every
enabler whose site comes later in ``SITES``, and the most urgent need is the one the latest site serves, so
the order of that table changes behaviour.
"""
from __future__ import annotations

from dataclasses import replace

from ..planning import arbiter, decide, values
from ..planning.arbiter import Candidate
from ..planning.decide import Offer

# The frames of a short errand. One cutting into another under way pays them again.
ERRAND_FRAMES = 3000
# Short goals that serve the goal behind them.
ERRANDS = frozenset(('heal', 'party', 'moves', 'supplies', 'pickup', 'passage', 'trash'))
# Goals that pick the party members they need, so no party upgrade cuts into them.
OWNS_PARTY = frozenset(('collection', 'catch', 'plan'))

# (site, source, need it serves) in the order the step offers them.
SITES = (
    ('base', 'story', ''),             # The story goal, the plan placeholder or the current goal.
    ('boss', 'boss', 'trained'),       # Training for the next boss.
    ('project', 'collection', ''),     # The collection project under way.
    ('pickup', 'pickup', ''),          # A ground item pickup under way.
    ('swap', 'party', 'reserve'),      # A reserve swap under way.
    ('release', 'party', 'room'),      # A release that makes room in storage.
    ('box', 'party', 'room'),          # A box change that makes room for catches.
    ('heal_latch', 'heal', 'healthy'),  # The heal under way, set by the step.
    ('heal', 'heal', 'healthy'),       # The heal under way, set again by the overworld step.
    ('upgrade', 'party', 'team'),      # A stronger reserve in the box.
    ('supplies', 'supplies', 'supplies'),  # A restock the goal cannot go on without.
    ('teach', 'moves', ''),            # An owned HM.
    ('tm_trip', 'moves', ''),          # A TM trip under way.
    ('tm', 'moves', ''),               # An owned TM or supply item, or a TM to buy.
    ('trash', 'trash', 'lock'),        # The trash can locks in Vermilion Gym.
    ('collection', 'collection', ''),  # The collection's pick.
    ('pickup_new', 'pickup', ''),      # A new ground item pickup.
    ('passage', 'passage', ''),        # Leaving the League side of Victory Road.
    ('elevator', 'elevator', ''),      # Riding a lift.
    ('ceremony', 'ceremony', ''),      # The Hall of Fame after the Champion falls.
)

# Sites whose goal is under way, and sites the game forces by map.
HOLDS = frozenset({'pickup', 'tm_trip'})
FORCED = frozenset({'passage', 'elevator', 'ceremony'})


NEEDS = decide.needs(SITES)
SOURCES = {site: source for site, source, _ in SITES}
SERVES = {site: serves for site, _, serves in SITES}


def offer(site, goal, candidate, source=None, commit=None):
    return Offer(source or SOURCES.get(site, 'legacy'), goal, candidate, needs=NEEDS.get(site, ()),
                 serves=SERVES.get(site, ''), hold=site in HOLDS, forced=site in FORCED, commit=commit)


class Ballot:
    """The offers of one Gen I overworld decision, which ``decide.decide`` picks from.

    ``goal`` and ``pick`` are the decision over the offers so far. Only the offer that runs when the step ends
    runs its ``commit``, which holds its writes. While the pick is an errand, a plain goal of another kind is
    left out.

    ``pinned`` is the key of the offer a manager pinned (planning/pin.py), which ranks after upkeep and
    before every other source's goals.
    """

    def __init__(self, goal, candidate, site='base', source='current', pinned=False):
        self.offers = [offer(site, goal, candidate, source)]
        self.pinned = candidate.key if pinned else None
        self._decision = None

    @property
    def decision(self):
        if self._decision is None:
            self._decision = decide.decide(self.offers, self.pinned)
        return self._decision

    @property
    def running(self):
        # Every Gen I candidate is active, so the first offer is only a guard.
        return self.decision.pick or self.offers[0]

    @property
    def goal(self):
        return self.running.goal

    @property
    def pick(self):
        return self.running.candidate

    @property
    def kind(self):
        return self.pick.goal

    @property
    def errand(self):
        return self.kind in ERRANDS

    @property
    def owns_party(self):
        return self.kind in OWNS_PARTY

    def errand_candidate(self, key, kind, frames=ERRAND_FRAMES):
        """An errand that serves the pick. It takes the pick's tier and value, so it goes before the longer
        pick."""
        held = self.pick
        return Candidate(key, held.tier, max(held.value, values.SMALL), frames,
                         interrupt_frames=ERRAND_FRAMES if self.errand else 0.0, goal=kind)

    def wins(self, candidate):
        """Whether ``candidate`` would replace the pick, for a site that must know before it offers. A goal
        under the pick's own key is its update."""
        if candidate.key == self.pick.key:
            return True
        if self.errand:
            return candidate.goal == self.kind
        return arbiter.choose([self.pick, candidate], pinned=self.pinned) is candidate

    def offer(self, goal, candidate, site, source=None, commit=None, pinned=False):
        """Offer ``goal`` as ``candidate`` from ``site`` and return the goal that runs now."""
        offered = offer(site, goal, candidate, source, commit)
        if (offered.serves or offered.hold or offered.forced or not self.errand
                or candidate.key == self.pick.key or candidate.goal == self.kind):
            self.offers.append(offered)
            if pinned:
                self.pinned = candidate.key
            self._decision = None
        return self.goal

    def resume(self, picked):
        """Offer ``picked``, the errand an earlier decision picked, again and return the goal that runs now. Its
        writes already ran, so it carries none."""
        self.offers.append(replace(picked, hold=True, commit=None))
        self._decision = None
        return self.goal

    def commit(self):
        if self.running.commit is not None:
            self.running.commit()
