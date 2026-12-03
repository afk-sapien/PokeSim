"""A Gen I stone evolution is drawn only while the Celadon counter would sell the stone it lacks.

The draft offered one with too little cash or a full bag the counter sells nothing from, and the
counter then refused the stone, so the trip ended where it began.
"""
from dataclasses import replace

from pokesim.policies.shopping import ShoppingController
from pokesim.strategy_data import ITEMS
from test_collection import sid
from test_level100_priority import candidates, individual, postgame

GLOOM, VILEPLUME, CLEFAIRY, CLEFABLE = 44, 45, 35, 36
# Twenty bag entries the counter never sells: the rods, the HMs and key items.
UNSELLABLE = tuple((ITEMS[name], 1) for name in (
    'OLD_ROD', 'GOOD_ROD', 'SUPER_ROD', 'HM01', 'HM02', 'HM03', 'HM04', 'HM05', 'BICYCLE', 'TOWN_MAP',
    'ITEMFINDER', 'SILPH_SCOPE', 'POKE_FLUTE', 'EXP_ALL', 'CARD_KEY', 'COIN_CASE', 'LIFT_KEY', 'S_S_TICKET',
    'SECRET_KEY', 'GOLD_TEETH'))


def evolutions(**changes):
    """The stone evolutions the draft offers a Gloom and a Clefairy, with Vileplume and Clefable missing."""
    s = replace(postgame(party=(individual(30, 1, GLOOM), individual(30, 2, CLEFAIRY))),
                owned=frozenset(range(1, 152)) - {VILEPLUME, CLEFABLE}, **changes)
    return {p['species'] for _, p in candidates(s) if p['method'] == 'evolve'}


def test_a_stone_evolution_waits_for_the_cash_the_counter_asks():
    assert sid(VILEPLUME) in evolutions()
    assert sid(VILEPLUME) not in evolutions(money=1000)


def test_a_stone_evolution_waits_for_bag_room_the_counter_can_make():
    full = replace(postgame(), items=UNSELLABLE)
    assert ShoppingController.sale_index(full) is None
    assert sid(VILEPLUME) not in evolutions(items=UNSELLABLE)


def test_a_held_stone_evolves_whatever_the_purse_and_bag():
    leaf = UNSELLABLE[:-1] + ((ITEMS['LEAF_STONE'], 1),)
    assert sid(VILEPLUME) in evolutions(money=1000, items=leaf)


def test_a_moon_stone_evolution_still_waits_for_a_found_moon_stone():
    # The counter sells no Moon Stone, so only one in the bag evolves Clefairy.
    assert sid(CLEFABLE) not in evolutions()
    assert sid(CLEFABLE) in evolutions(items=((ITEMS['MOON_STONE'], 1),))
