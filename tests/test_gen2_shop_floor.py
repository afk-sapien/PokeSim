"""The shop refills the balls below ten once Red is beaten, while a hunt still starts with five.

Six shinies emptied the bag, and three of them were met with 5, 7 and 9 balls, all late in the game. A refill from
five balls or more is taken only after Red, when the money buys ten more, outside a hunt that is under way, and after
everything else the shop restocks.
"""
from types import SimpleNamespace

import pytest

from pokesim.gen2 import breeding, ledger, postgame, standdown
from pokesim.gen2.policy import Goal, Policy
from pokesim.planning.stance import HUNT

PIDGEY = 16


@pytest.fixture
def town(real_data, monkeypatch):
    """A run in Ecruteak City with Red beaten, nine balls and one mart in reach that sells Poké Balls."""
    policy = Policy(real_data)
    policy.completed['red'] = True
    ids, items = real_data.map_ids, real_data.items
    mart = ids['ECRUTEAK_MART']
    policy.travel_region = lambda snapshot: real_data.maps[mart]['region']
    policy.nav.walk = lambda snapshot, target: [(None, target, None, None)] if target == mart else None
    policy.nav.regions.route = lambda snapshot, target, *args, **kwargs: [(None, (target, 0), None, 'warp')]
    policy.nav.regions.between = lambda snapshot, cut, surf: False
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 1, 1)
    policy.no_room = lambda snapshot: False
    monkeypatch.setattr(breeding, 'pairings', lambda policy, snapshot: [])
    monkeypatch.setattr(standdown, 'standing_down', lambda policy, key: False)
    policy.goal = Goal('mineral', 'Beat Jasmine', 'OLIVINE_GYM', 5, 4)
    snapshot = SimpleNamespace(map=ids['ECRUTEAK_CITY'], items=(), party=(), owned=set(range(1, 252)), daycare=(None, None),
        pockets={'balls': ((items['POKE_BALL'], 9),), 'items': ()}, money=20000, can_catch=True, badges=15,
        hall_of_fame_count=0, event=lambda name: True)

    def hold(balls, money=None):
        snapshot.pockets = {'balls': ((items['POKE_BALL'], balls),) if balls else (), 'items': ()}
        snapshot.money = snapshot.money if money is None else money

    def trip():
        """What the shop would buy now as (ball, amount), or None. The offer is taken, as the ballot does."""
        goal, commit = policy.shop.offer(policy, snapshot)
        if goal is None:
            return None
        commit()
        return policy.shop.purchase
    return SimpleNamespace(policy=policy, snapshot=snapshot, hold=hold, trip=trip, poke=items['POKE_BALL'],
                           ultra=items['ULTRA_BALL'])


def hunt(name):
    return Goal('collection_hunt', 'Search', name, 5, 5, kind=HUNT, species=PIDGEY)


@pytest.mark.parametrize('balls, amount', [(4, 20), (5, 20), (9, 20), (10, None), (19, None)])
def test_the_shop_refills_below_ten_balls(town, balls, amount):
    town.hold(balls)
    assert town.trip() == (None if amount is None else (town.poke, amount))


@pytest.mark.parametrize('balls, amount', [(0, 20), (4, 20), (5, None), (9, None), (10, None)])
@pytest.mark.parametrize('champion', [False, True])
def test_before_red_the_shop_refills_only_below_five_balls(town, balls, amount, champion):
    """The refill at five balls ran in the story too, where a new game left for a shop right after its first five."""
    del town.policy.completed['red']
    if champion:
        town.policy.completed['champion'] = True
        town.snapshot.hall_of_fame_count = 1
    town.hold(balls)
    assert town.trip() == (None if amount is None else (town.poke, amount))


def test_a_hunt_still_starts_with_five_balls(town):
    town.hold(5)
    assert postgame.hunting(town.policy, town.snapshot)
    town.hold(4)
    assert not postgame.hunting(town.policy, town.snapshot)


@pytest.mark.parametrize('money, amount', [(228, None), (2399, None), (2400, 10), (3000, 13), (4400, 20)])
def test_a_refill_the_money_cannot_pay_for_waits_until_the_bag_is_under_five(town, money, amount):
    town.hold(9, money)
    assert town.trip() == (None if amount is None else (town.poke, amount))
    # Under five balls any ball is still worth the trip.
    town.hold(4, money)
    assert town.trip() == (town.poke, min(20, money // 200))


def test_no_refill_leads_to_the_next(town):
    """Every buy from five balls or more ends above the floor, whatever the money, so no trip follows a trip."""
    for balls in range(5, 10):
        for money in range(0, 6000, 100):
            town.policy.shop.drop()
            town.hold(balls, money)
            bought = town.trip()
            if bought is None:
                continue
            town.hold(balls + bought[1], money - bought[1] * 200)
            assert town.trip() is None


def test_the_best_ball_the_money_buys_ten_of_is_the_one_bought(town, real_data):
    # Blackthorn Mart sells Great and Ultra Balls.
    town.snapshot.badges = 127
    town.policy.completed['red'] = True
    mart, great = real_data.map_ids['BLACKTHORN_MART'], real_data.items['GREAT_BALL']
    town.policy.nav.walk = lambda snapshot, target: [(None, target, None, None)] if target == mart else None
    town.hold(9, 6399)
    assert town.trip() is None
    town.hold(9, 6400)
    assert town.trip() == (great, 10)
    town.hold(9, 12400)
    assert town.trip() == (town.ultra, 10)
    # Under five balls the best ball the money buys one of stays the pick.
    town.hold(4, 5000)
    assert town.trip()[0] == town.ultra


def test_a_hunt_under_way_is_not_broken_off_until_it_is_under_five(town):
    town.policy.goal = hunt('ECRUTEAK_CITY')
    town.hold(9)
    assert town.trip() is None
    town.hold(5)
    assert town.trip() is None
    town.hold(4)
    assert town.trip() == (town.poke, 20)


def test_a_hunt_that_still_walks_to_its_place_refills_first(town):
    town.policy.goal = hunt('ROUTE_42')
    town.hold(9)
    assert town.trip() == (town.poke, 20)


def test_a_refill_chosen_on_the_way_is_kept_across_the_hunts_own_map(town):
    town.policy.goal = hunt('ROUTE_42')
    town.hold(9)
    assert town.trip() == (town.poke, 20)
    town.policy.goal = hunt('ECRUTEAK_CITY')
    assert town.trip() == (town.poke, 20)


def test_the_stock_for_a_legendary_is_the_same_as_before(town):
    town.policy.goal = Goal('snorlax', 'Wake Snorlax', 'ROUTE_11', 1, 1)
    for balls in (5, 9, 10, 19):
        town.hold(balls)
        assert ('balls', ledger.ball_names(town.snapshot), 40) in ledger.supplies(town.policy, town.snapshot)
    town.hold(20)
    assert 'balls' not in [row[0] for row in ledger.supplies(town.policy, town.snapshot)]
    # Its stock is bought with whatever the money buys, as before.
    town.hold(9, 600)
    assert town.trip() == (town.poke, 3)


def test_before_red_the_balls_under_five_come_before_the_potions(town):
    del town.policy.completed['red']
    town.snapshot.badges, town.snapshot.hall_of_fame_count = 65535, 1
    town.hold(4)
    keys = [row[0] for row in ledger.supplies(town.policy, town.snapshot)]
    assert keys.index('balls') < keys.index('potions')
    # All eight badges and no Hall of Fame yet: the League kit has the money.
    town.snapshot.badges, town.snapshot.hall_of_fame_count = 255, 0
    town.hold(9)
    assert not {'balls', 'early_balls'} & {row[0] for row in ledger.supplies(town.policy, town.snapshot)}


def test_a_legendary_short_of_ultra_balls_keeps_the_money_for_them(town, monkeypatch):
    from pokesim.gen2 import quests
    town.snapshot.badges = 127
    monkeypatch.setattr(quests, 'static_wanted', lambda policy, snapshot: True)
    monkeypatch.setattr(quests, 'reserved_ultras', lambda policy, snapshot: 0)
    town.hold(9, 6000)
    assert ledger.supplies(town.policy, town.snapshot) == []
    monkeypatch.setattr(quests, 'static_wanted', lambda policy, snapshot: False)
    assert [row[0] for row in ledger.supplies(town.policy, town.snapshot)] == ['early_balls']


def test_an_early_refill_leaves_the_hold_of_the_breeding_funds(town, monkeypatch):
    monkeypatch.setattr(breeding, 'pairings', lambda policy, snapshot: [('pair',)])
    town.hold(9, 5400)
    assert town.trip() == (town.poke, 12)
    assert not town.policy.shop.held
    # The trip under five balls is then still offered, as it was before.
    town.hold(4, 3400)
    assert town.trip() == (town.poke, 2)
    assert town.policy.shop.held
