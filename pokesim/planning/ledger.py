"""One resource ledger for bag pockets, box and party slots and money.

It holds one reservation per goal and answers a shortfall with the units worth least that would cover
it. A unit a reservation keeps is never offered.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from types import MappingProxyType

log = logging.getLogger('pokesim.ledger')

MONEY = 'money'
BOX = 'box'
PARTY = 'party'
# The HP the weakest Pokémon has above the heal line, and the attack uses the Pokémon with the fewest has.
HP = 'hp'
PP = 'pp'
# A unit worth this much is never given up, whatever the shortfall.
PRICELESS = float('inf')
# Moves never replaced in Gen II: Cut, Fly, Surf, Strength, Flash, Whirlpool and Waterfall.
FIELD_MOVES = frozenset({15, 19, 57, 70, 148, 250, 127})
# A level-up move also leaves Headbutt and Rock Smash, which shake trees and break rocks.
LEARN_KEPT = FIELD_MOVES | {29, 249}
# Free box slots kept across all boxes. A release visit starts below BOX_RESERVE and frees up to
# BOX_REFILL, so one catch after it does not send the run back to the PC.
BOX_RESERVE = 5
BOX_REFILL = 10
# What a game holds for its trades goes only below this many, so a full PC still has something to give.
STOCK_RESERVE = 2


def box_wanted(headroom, releasing):
    return max((BOX_REFILL if releasing else BOX_RESERVE) - headroom, 0)


def stock_wanted(headroom):
    """How many of the trade stock and the kept copies a PC visit lets go: none before the last free place."""
    return max(STOCK_RESERVE - headroom, 0)


def _frozen(mapping):
    return MappingProxyType(dict(mapping or {}))


@dataclass(frozen=True)
class Need:
    """What a goal needs before it starts. ``keep`` names units the goal relies on."""
    pocket_slots: dict = field(default_factory=dict)  # "balls": 1
    box_slots: int = 0
    party_slots: int = 0
    money: int = 0
    move_slot: str | None = None   # a move such as "SURF" that no plan may overwrite
    keep: frozenset = frozenset()
    hp: int = 0
    pp: int = 0

    def amounts(self):
        """Kind to count: pocket names, ``box``, ``party``, ``money``, ``hp`` and ``pp``."""
        table = {pocket: count for pocket, count in self.pocket_slots.items() if count > 0}
        for kind, count in ((BOX, self.box_slots), (PARTY, self.party_slots), (MONEY, self.money),
                            (HP, self.hp), (PP, self.pp)):
            if count > 0:
                table[kind] = count
        return table


@dataclass(frozen=True)
class Unit:
    """Something that can be given up for room.

    ``frees`` is the kind it frees and ``amount`` how much: one slot, or the money a sale brings.
    ``action`` is deposit, sell, toss, release or unequip. ``needs`` is what the action itself takes
    first, such as a bag entry for the item a release takes off.
    """
    key: object
    frees: str
    value: float
    action: str
    amount: int = 1
    needs: Need = field(default_factory=Need)
    detail: object = field(default=None, compare=False)
    # Breaks ties between units of equal value, lowest first.
    order: tuple = ()


@dataclass(frozen=True)
class Resources:
    free: dict
    money: int = 0
    units: tuple = ()

    def __post_init__(self):
        object.__setattr__(self, 'free', _frozen(self.free))

    def available(self, kind):
        return self.money if kind == MONEY else self.free.get(kind, 0)


@dataclass(frozen=True)
class Reservation:
    goal: str
    need: Need
    ok = True


@dataclass(frozen=True)
class Shortfall:
    goal: str
    missing: dict
    ok = False

    def __post_init__(self):
        object.__setattr__(self, 'missing', _frozen(self.missing))


class Ledger:
    """Reservations against one generation's resources, kept for the session only."""

    def __init__(self, read):
        self.read = read
        self.reservations = {}
        self.resources = None

    def snapshot(self, snapshot, kinds=None):
        """Read and keep the resources. ``kinds`` limits the units read, since ranking every boxed Pokémon
        is slow."""
        self.resources = self.read(snapshot, kinds)
        return self.resources

    def kept(self, goal=None):
        return frozenset().union(*(need.keep for name, need in self.reservations.items() if name != goal))

    def held(self, kind, goal=None):
        return sum(need.amounts().get(kind, 0) for name, need in self.reservations.items() if name != goal)

    def available(self, kind, goal=None, resources=None):
        resources = resources or self.resources
        return resources.available(kind) - self.held(kind, goal)

    def reserve(self, goal, need, resources=None):
        """Hold ``need`` for ``goal``, or say what is missing. A goal reserving again replaces its old need."""
        resources = resources or self.resources
        missing = {}
        for kind, count in need.amounts().items():
            have = self.available(kind, goal, resources)
            if count > have:
                missing[kind] = count - max(have, 0)
        if missing:
            return Shortfall(goal, missing)
        self.reservations[goal] = need
        return Reservation(goal, need)

    def release(self, goal):
        self.reservations.pop(goal, None)

    def make_room(self, shortfall, resources=None, keep=frozenset()):
        """Units to give up, worth least first, that cover ``shortfall``, or [] when nothing covers it.

        A unit whose action needs room of its own is chosen only when that room is free or can be made
        from other units, which the plan lists first.
        """
        resources = resources or self.resources
        kept = self.kept(shortfall.goal) | frozenset(keep)
        plan = self._cover(dict(shortfall.missing), resources, kept, shortfall.goal, [], depth=0)
        return plan or []

    def _cover(self, missing, resources, kept, goal, planned, depth):
        plan = []
        used = {unit.key for unit in planned}
        for kind, count in missing.items():
            got = 0
            candidates = sorted((unit for unit in resources.units if unit.frees == kind and unit.value != PRICELESS
                                 and unit.key not in kept),
                                key=lambda unit: (unit.value / max(unit.amount, 1), unit.order))
            for unit in candidates:
                if got >= count:
                    break
                if unit.key in used:
                    continue
                before = self._prepare(unit, resources, kept, goal, planned + plan, depth)
                if before is None:
                    continue
                plan.extend(before)
                plan.append(unit)
                used.update(row.key for row in before)
                used.add(unit.key)
                got += unit.amount
            if got < count:
                return None
        return plan

    def compare(self, goal, kind, existing, count=1, resources=None):
        """The details of the units the ledger would free, logged when they differ from ``existing``, the
        detail another check chose or None."""
        resources = resources or self.resources
        plan = self.make_room(Shortfall(goal, {kind: count}), resources)
        chosen = [unit.detail for unit in plan if unit.frees == kind]
        if chosen[:1] != ([] if existing is None else [existing]):
            log.debug('ledger %s for %s picks %s where the existing check picks %s', kind, goal, chosen, existing)
        return chosen

    def _prepare(self, unit, resources, kept, goal, planned, depth):
        """Units that make the room ``unit`` itself needs, [] when it is free, or None when it cannot be made."""
        missing = {}
        for kind, count in unit.needs.amounts().items():
            # Room already freed by units planned before this one counts, and room they consume does not.
            have = self.available(kind, goal, resources) + sum(
                row.amount for row in planned if row.frees == kind) - sum(
                row.needs.amounts().get(kind, 0) for row in planned)
            if count > have:
                missing[kind] = count - max(have, 0)
        if not missing:
            return []
        if depth:
            return None
        return self._cover(missing, resources, kept, goal, planned, depth + 1)
