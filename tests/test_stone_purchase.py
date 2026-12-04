"""A Gen I stone evolution is drawn only while the Celadon counter would sell the stone it lacks.

The draft offered one with too little cash or a full bag the counter sells nothing from, and the
counter then refused the stone, so the trip ended where it began.
"""
import random
from dataclasses import replace
from unittest.mock import Mock

from pokesim.policies.collection import Collection
from pokesim.policies.kinds import STONE_PURSE
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.policies.shopping import ShoppingController
from pokesim.strategy_data import ITEMS, MAPS, PRICES, WORLD
from test_collection import sid
from test_level100_priority import candidates, individual, postgame

GLOOM, VILEPLUME, CLEFAIRY, CLEFABLE = 44, 45, 35, 36
# Twenty bag entries the counter never sells: the rods, the HMs and key items.
UNSELLABLE = tuple((ITEMS[name], 1) for name in (
    'OLD_ROD', 'GOOD_ROD', 'SUPER_ROD', 'HM01', 'HM02', 'HM03', 'HM04', 'HM05', 'BICYCLE', 'TOWN_MAP',
    'ITEMFINDER', 'SILPH_SCOPE', 'POKE_FLUTE', 'EXP_ALL', 'CARD_KEY', 'COIN_CASE', 'LIFT_KEY', 'S_S_TICKET',
    'SECRET_KEY', 'GOLD_TEETH'))


def stone_run(**changes):
    """A Gloom and a Clefairy, with Vileplume and Clefable missing."""
    return replace(postgame(party=(individual(30, 1, GLOOM), individual(30, 2, CLEFAIRY))),
                   owned=frozenset(range(1, 152)) - {VILEPLUME, CLEFABLE}, **changes)


def evolutions(**changes):
    """The stone evolutions the draft offers ``stone_run``."""
    return {p['species'] for _, p in candidates(stone_run(**changes)) if p['method'] == 'evolve'}


def test_a_purse_that_reaches_the_counters_price_draws_the_plan_again():
    """An empty draw is kept until something the plan reads changes. The purse was read only as funds_short,
    the same just under and at the counter's price, so a stone the purse now paid for stayed hidden."""
    c = Collection()
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    c.director.select = Mock(return_value=None)
    short = stone_run(money=STONE_PURSE - 1)
    c.observe(short)
    main = Goal('collect_plan', 'Plan', 'Plan')
    assert c.choose(short, nav, random.Random(4), main) is None
    c.choose(replace(short, money=STONE_PURSE), nav, random.Random(4), main)
    assert c.director.select.call_count == 2
    options, projects = c.director.select.call_args.args
    assert sid(VILEPLUME) in {projects[o.key]['species'] for o in options if projects[o.key]['method'] == 'evolve'}


def test_a_stone_evolution_waits_for_the_cash_the_counter_asks():
    assert sid(VILEPLUME) in evolutions()
    assert sid(VILEPLUME) not in evolutions(money=1000)


def test_a_stone_evolution_waits_for_bag_room_the_counter_can_make():
    full = replace(postgame(), items=UNSELLABLE)
    assert ShoppingController.sale_index(full) is None
    assert sid(VILEPLUME) not in evolutions(items=UNSELLABLE)


def test_the_stone_is_drawn_once_the_counter_has_sold_what_pays_for_it():
    """The draft does not forecast the counter's sales. A full bag sells its Nugget at the counter first, and
    once that sale has lifted the purse past the stone's price the stone evolution is drawn."""
    nugget = UNSELLABLE[:-1] + ((ITEMS['NUGGET'], 1),)
    at_counter = replace(postgame(), map=MAPS['CELADON_MART_4F'], money=STONE_PURSE - 1, items=nugget)
    leaf = {'evolution': {'requirement': 'LEAF_STONE'}}
    assert ShoppingController().step(at_counter, 'collect_stone', leaf).request == ('sell', ITEMS['NUGGET'], 1)
    after = replace(at_counter, money=at_counter.money + PRICES[ITEMS['NUGGET']] // 2, items=nugget[:-1])
    assert after.money >= STONE_PURSE
    assert sid(VILEPLUME) in evolutions(money=after.money, items=after.items)


def test_a_held_stone_evolves_whatever_the_purse_and_bag():
    leaf = UNSELLABLE[:-1] + ((ITEMS['LEAF_STONE'], 1),)
    assert sid(VILEPLUME) in evolutions(money=1000, items=leaf)


def test_a_moon_stone_evolution_still_waits_for_a_found_moon_stone():
    # The counter sells no Moon Stone, so only one in the bag evolves Clefairy.
    assert sid(CLEFABLE) not in evolutions()
    assert sid(CLEFABLE) in evolutions(items=((ITEMS['MOON_STONE'], 1),))
