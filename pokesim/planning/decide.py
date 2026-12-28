"""One decision pipeline for both generations (docs/design/decide-pipeline.md).

Nothing here writes state, draws a random number or steps the emulator. An offer's ``commit`` holds the
writes that run only when it is picked.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from . import arbiter
from .arbiter import Candidate

# The rule that picked.
FORCED = 'forced'   # A move the game forces now, by map or event.
HOLD = 'hold'       # A goal under way, weighed only against its own steps.
NEED = 'need'       # The enabler of the best goal's first unmet need.
RANK = 'rank'       # The arbiter's best goal, with nothing it needs left unmet.

@dataclass(frozen=True)
class Failure:
    kind: str
    detail: str

    def __str__(self):
        return self.detail


# Why an offer was parked.
STOOD_DOWN = Failure('stood_down', 'stood down')   # The supervisor stood it down or its budget ran out.
NO_ROUTE = Failure('no_route', 'no route')
CLAIM_HELD = Failure('claim_held', 'claim held')   # Its gift claim is held.
# Why a goal that ran was set aside. The stand-down keeps the kind (planning/monitor.py).
STUCK = Failure('stuck', 'it stopped moving')
NO_PROGRESS = Failure('no_progress', 'it stopped making progress')
MENU_FAILED = Failure('menu_failed', 'a menu task for it kept failing')
NO_CALL = Failure('no_call', 'the phone call it waited for never came')
NO_GIFT = Failure('no_gift', 'talking at its spot never got the gift')
BAG_FULL = Failure('bag_full', 'the bag had no room for its item')
FAILURES = {failure.kind: failure for failure in (STOOD_DOWN, NO_ROUTE, CLAIM_HELD, STUCK, NO_PROGRESS, MENU_FAILED,
                                                  NO_CALL, NO_GIFT, BAG_FULL)}
# Failure kinds for a goal the catalogue lists though its source left it out (planning/catalogue.py).
NEEDS = 'needs'       # Something it cannot start without, such as a ball or a rod.
NOT_NOW = 'not_now'   # A rule of its source holds it back for now, such as a party too weak for the grass.


@dataclass(frozen=True)
class Offer:
    source: str              # The source that offered it, such as 'heal', 'story' or 'collection'.
    goal: object
    candidate: Candidate
    needs: tuple = ()        # The most urgent first.
    serves: str = ''         # For an enabler, the need it meets.
    hold: bool = False       # A goal under way.
    forced: bool = False     # A move the game forces now.
    parked: Failure | None = None
    commit: object = field(default=None, compare=False)

    @property
    def key(self):
        key = getattr(self.goal, 'key', None)
        return key if isinstance(key, str) else self.candidate.key

    @property
    def kind(self):
        return self.candidate.goal or self.candidate.key


@dataclass(frozen=True)
class Decision:
    pick: Offer | None
    rule: str | None
    offers: tuple = ()
    parked: tuple = ()
    # For an enabler, the goal whose need it meets.
    serving: Offer | None = None

    @property
    def key(self):
        return None if self.pick is None else self.pick.key

    def record(self):
        if self.pick is None:
            return None
        return {'goal': self.pick.key, 'source': self.pick.source, 'rule': self.rule}


def needs(sites):
    """The needs of each site, from ``(site, source, serves)`` rows in chain order. A site needs the
    serves of every later site, the latest first, since that is the most urgent."""
    table = {}
    for index, (site, _, _) in enumerate(sites):
        later = []
        for _, _, serves in reversed(sites[index + 1:]):
            if serves and serves not in later:
                later.append(serves)
        table[site] = tuple(later)
    return table


class Sites:
    """The places where one generation's overworld step offers a goal.

    ``rows`` are (site, source, need it serves) in the order the step reaches them. ``holds`` are the sites whose
    goal is under way and ``forced`` those the game forces by map.
    """

    def __init__(self, rows, *, holds, forced):
        self.needs = needs(rows)
        self.sources = {site: source for site, source, _ in rows}
        self.serves = {site: serves for site, _, serves in rows}
        self.holds, self.forced = holds, forced

    def offer(self, site, goal, candidate, source=None, commit=None):
        """``commit`` runs only when the offer is picked. ``source`` replaces the site's source, as a rung's name
        does."""
        return Offer(source or self.sources.get(site, 'legacy'), goal, candidate, needs=self.needs.get(site, ()),
                     serves=self.serves.get(site, ''), hold=site in self.holds, forced=site in self.forced,
                     commit=commit)


class Ballot:
    """The offers of one overworld decision, which ``decide`` picks from. ``goal`` is the one that runs now.

    ``pinned`` is the key of the offer a manager pinned (planning/pin.py), which ranks after upkeep and
    before every other source's goals.
    """

    def __init__(self, offers=(), pinned=None):
        self.offers = list(offers)
        self.pinned = pinned
        self._decision = None

    @property
    def decision(self):
        if self._decision is None:
            self._decision = decide(self.offers, self.pinned)
        return self._decision

    def _add(self, *offered):
        self.offers.extend(offered)
        self._decision = None
        return self.goal

    def resume(self, picked):
        """Offer the errand an earlier decision picked again. Its writes already ran, so it carries none."""
        return self._add(replace(picked, hold=True, commit=None))


def latest(offers):
    """The latest offer of each goal. A later offer of a goal under way is its update, so it stays held."""
    kept = {}
    for offer in offers:
        earlier = kept.pop(offer.key, None)
        if earlier is not None and earlier.hold and not offer.hold:
            offer = replace(offer, hold=True)
        kept[offer.key] = offer
    return tuple(kept.values())


def _ranked(offers, pinned):
    order = arbiter.rank([offer.candidate for offer in offers], pinned)
    return [next(offer for offer in offers if offer.candidate is candidate) for candidate in order]


def serve(best, enablers):
    """(offer that runs for ``best``, goal it serves or None). An enabler that meets a need runs in the
    pick's place, and its own needs are walked the same way. A need is met once, so the walk ends."""
    pick, serving, met = best, None, set()
    while True:
        need = next((need for need in pick.needs if need in enablers and need not in met), None)
        if need is None:
            return pick, serving
        met.add(need)
        pick, serving = enablers[need], best


def decide(offers, pinned=None):
    offers = latest(offers)
    parked = tuple(offer for offer in offers if offer.parked)
    live = [offer for offer in offers if not offer.parked]
    forced = [offer for offer in live if offer.forced]
    if forced:
        # The game allows one forced move at a time. Of two, the later source is the narrower one.
        return Decision(forced[-1], FORCED, offers, parked)
    goals = [offer for offer in live if not offer.serves]
    enablers = {}
    for offer in live:
        if offer.serves:
            enablers[offer.serves] = offer
    held = [offer for offer in goals if offer.hold]
    if held:
        hold = held[-1]
        pool, rule = [offer for offer in goals if offer is hold or offer.kind == hold.kind], HOLD
    else:
        pool, rule = goals, RANK
    ranked = _ranked(pool, pinned)
    best = ranked[0] if ranked else None
    if best is None:
        # With no goal to serve, the latest enabler still meets its need.
        enabler = next(reversed(enablers.values()), None)
        return Decision(enabler, None if enabler is None else NEED, offers, parked)
    pick, serving = serve(best, enablers)
    return Decision(pick, rule if serving is None else NEED, offers, parked, serving)
