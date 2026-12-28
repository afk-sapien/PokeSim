"""Fight, flee or catch, decided by the goal under way.

A shiny the run cannot catch is run from rather than knocked out. A wild battle a map script started is
always fought. The Electrodes in Gen II's transmitter room stay after a run, and the game keeps the player
in that room until all three are beaten, so fleeing them loops forever.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .ledger import Need


class Stance(Enum):
    FIGHT = 'fight'
    FLEE = 'flee'
    CATCH = 'catch'


FIGHT, FLEE, CATCH = Stance.FIGHT, Stance.FLEE, Stance.CATCH

# Goal kinds. A goal that names none is a story goal.
STORY = 'story'
TRAVEL = 'travel'
TRAIN = 'train'
HUNT = 'hunt'
FLEEING = frozenset({TRAVEL, HUNT})
# What a goal needs left to walk on without turning back to heal: one HP above the heal line for every
# Pokémon, and one use of an attack for every Pokémon that has one.
WALK = Need(hp=1, pp=1)
# Failed run attempts in one battle before it is fought out.
FLEE_TRIES = 2


@dataclass(frozen=True)
class Encounter:
    """One battle as the stance sees it.

    ``wanted`` is a Pokémon the run wants and can catch now. ``shiny`` is a wild shiny it cannot catch.
    ``escape`` is False when the battle forbids running, and ``tries`` counts the failed run attempts.
    """
    wild: bool
    wanted: bool = False
    shiny: bool = False
    escape: bool = True
    tries: int = 0
    scripted: bool = False


def budget_spent(ledger, goal, resources=None):
    """Whether ``goal`` has spent the HP or PP it needs for its walk. ``resources`` may be a function."""
    if callable(resources):
        resources = resources()
    return not ledger.reserve(goal, WALK, resources).ok


def stance(kind, encounter, ledger, goal=None, resources=None):
    if not encounter.wild:
        return FIGHT
    if encounter.wanted:
        return CATCH
    if not encounter.escape or encounter.scripted or encounter.tries >= FLEE_TRIES:
        return FIGHT
    if encounter.shiny or kind in FLEEING:
        return FLEE
    if kind == TRAIN:
        return FIGHT
    return FLEE if budget_spent(ledger, goal or kind, resources) else FIGHT
