"""Which medicine a Pokémon gets in battle, and which cure outside one, for both generations."""
from __future__ import annotations

from typing import NamedTuple

from .boss import fighting

# A battle restores HP only under this share of it.
HEAL_BAR = 0.4
# What an item that restores all HP counts as.
ALL_HP = 999


class Medicine(NamedTuple):
    """An item in the bag. ``item`` is what the caller knows it by, ``cures`` the status bits it clears."""
    price: int
    item: int
    restores: int = 0
    cures: int = 0


def cheapest_cure(bag, mon, league=False):
    """The cheapest cure for ``mon``'s status, or None. A Full Restore comes last, and outside the League it is
    kept for its HP."""
    if not mon.hp or not mon.status:
        return None
    found = [(row.restores > 0, row.price, row.item) for row in bag
             if mon.status & row.cures and (league or not row.restores)]
    return min(found)[2] if found else None


def battle_medicine(bag, mon, incoming=0):
    """The cheapest item that cures ``mon`` or restores more than the ``incoming`` hit takes, or None. HP past the
    full bar counts against an item like its price."""
    if mon.hp <= 0:
        return None
    missing = mon.max_hp - mon.hp
    hurt = missing >= 10 and mon.hp < mon.max_hp * HEAL_BAR
    found = [(row.price + (0 if mon.status & row.cures else max(0, row.restores - missing)), row.item) for row in bag
             if mon.status & row.cures or hurt and min(missing, row.restores) > incoming]
    return min(found)[1] if found else None


def fallen_fighter(party, active, hp, incoming, wins):
    """The slot of the strongest fainted fighter once ``active`` alone stands and its ``hp`` lasts two hits at
    most, or None. ``wins`` says its next attack ends the foe. A fighter is a member the League kit is spent on."""
    fighters = [slot for slot in fighting(party) if not getattr(party[slot], 'egg', False)]
    if wins or hp > incoming * 2 or any(slot != active and party[slot].hp > 0 for slot in fighters):
        return None
    return max(((party[slot].level, slot) for slot in fighters if party[slot].hp <= 0), default=(0, None))[1]
