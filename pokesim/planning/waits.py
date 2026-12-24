"""The training after LOSSES losses in a row to a gym leader of Red, Blue and Yellow, in waits of a few levels.

Up to then the loss bar and the matchup decide, as for any boss (planning/readiness.py). From then on a
wait raises one member: of those the training ground can train, the one with the best matchup score
once rested, against the moves the leader really has. It ends STEP levels over the level it started
with, and then the team goes in, whatever its score. Each further loss starts the next wait, so it never
sends the same team straight back in. A win clears the count.

A Yellow run lost to its seventh leader up to 30 times. The bar was the level of its best fighter, which
the losses had already met, while the member with the only good matchup stood 17 levels lower and never
led the training.

A member at the cap, MARGIN over the leader's ace, takes no further wait, and the next best takes it. Only
with every able member at the cap does the team go in as it is.

The wait is kept with the losses (losses.Losses.waits), so a reload neither picks again nor counts the
levels from a new start. Whether it is over is read from the member's level each time, so a save that takes
levels back trains them again. One from before the wait began picks afresh, as does a party without the
member. A member is known by its trade key and nickname, which a level, an evolution
and a new party order leave alone.
"""
from __future__ import annotations

from typing import NamedTuple

from . import readiness
from .losses import ace_slot, can_fight, fighter, lead_slot

# The losses in a row to one leader that start the waits.
LOSSES = 3


class Wait(NamedTuple):
    """The party ``slot`` that trains and the ``target`` level that ends the wait."""
    slot: int
    target: int


def due(losses, key):
    """Whether the team has lost to the leader ``key`` often enough in a row to train in waits."""
    return losses is not None and losses.waits().get(key, {}).get('losses', 0) >= LOSSES


def who(mon):
    """What names ``mon`` in the saved wait, as plain data for the store."""
    from ..progress_events import named
    return list(named(mon) or (mon.species, mon.nick))


def slot(losses, key, party):
    """The party slot of the member the wait before ``key`` trains, or None with no such member."""
    saved = losses.waits().get(key, {}).get('who')
    return None if saved is None else next((i for i, mon in enumerate(party) if who(mon) == saved), None)


def lead(losses, key, party, power, uses=1):
    """The slot that leads the training before ``key``: the wait's member, or the best fighter when there is
    no wait or that member has no HP or fewer than ``uses`` attacks left (losses.lead_slot)."""
    chosen = slot(losses, key, party)
    return chosen if chosen is not None and can_fight(party[chosen], power, uses) else lead_slot(party, power, uses)


def pick(party, power, cap, grass, scores):
    """The slot the next wait trains, or None when every able member is at ``cap``.

    ``grass`` is the highest wild level on the training ground, and ``scores()`` gives each slot's rested
    matchup, where the higher level wins a tie. With no member strong enough for the ground the best fighter trains."""
    able = [i for i, mon in enumerate(party) if fighter(mon, power) and readiness.trainable(mon.level, grass)]
    if not able:
        best = ace_slot(party, power)
        able = [] if best is None else [best]
    able = [i for i in able if party[i].level < cap]
    if not able:
        return None
    rated = scores()
    return max(able, key=lambda i: (rated[i], party[i].level, -i))


def ask(losses, key, party, power, ace, grass, scores):
    """The wait before the leader ``key``, or None to go in, and the record of it to keep, or None.

    It saves nothing, so the boss check can ask about a party as it would be."""
    cap = readiness.wait_cap(ace)
    chosen, start = slot(losses, key, party), losses.waits().get(key, {}).get('level')
    if chosen is None or not fighter(party[chosen], power) or party[chosen].level < start:
        chosen = pick(party, power, cap, grass, scores)
        if chosen is None:
            return None, None
        start = party[chosen].level
    target = readiness.wait_target(start, cap)
    return (Wait(chosen, target) if party[chosen].level < target else None,
            {'who': who(party[chosen]), 'level': start})
