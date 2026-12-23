"""The resource ledger holds reservations and answers a shortfall with the units worth least."""
import logging
from types import SimpleNamespace

from pokesim.planning.ledger import BOX, MONEY, PARTY, PRICELESS, Ledger, Need, Resources, Shortfall, Unit


def books(free, units=(), money=0):
    resources = Resources(free, money, tuple(units))
    ledger = Ledger(lambda snapshot, kinds: resources)
    ledger.snapshot(None)
    return ledger


def test_a_need_that_fits_is_reserved_and_counts_against_the_next_goal():
    ledger = books({BOX: 3, 'items': 1}, money=1000)
    assert ledger.reserve('catch', Need(box_slots=2, money=600)).ok
    short = ledger.reserve('gift', Need(box_slots=2, money=600))
    assert not short.ok and dict(short.missing) == {BOX: 1, MONEY: 200}
    # A goal reserving again replaces its own hold instead of adding to it.
    assert ledger.reserve('catch', Need(box_slots=3)).ok
    ledger.release('catch')
    assert ledger.reserve('gift', Need(box_slots=3, money=1000)).ok


def test_make_room_gives_up_the_units_worth_least_and_never_priceless_or_kept_ones():
    units = [Unit('potion', 'items', 300, 'deposit'), Unit('berry', 'items', 20, 'deposit'),
             Unit('share', 'items', PRICELESS, 'deposit'), Unit('nugget', 'items', 10 ** 7, 'deposit')]
    ledger = books({'items': 0}, units)
    short = ledger.reserve('tidy', Need(pocket_slots={'items': 2}))
    assert [unit.key for unit in ledger.make_room(short)] == ['berry', 'potion']
    assert [unit.key for unit in ledger.make_room(short, keep={'berry'})] == ['potion', 'nugget']
    ledger.reservations['tower'] = Need(keep=frozenset({'potion', 'nugget'}))
    # Only the Berry is left to give, which does not cover two entries.
    assert ledger.make_room(short) == []


def test_a_unit_that_needs_room_of_its_own_brings_that_room_first():
    # Releasing a duplicate takes its Leftovers off first, so the release needs a free bag entry.
    held = Unit('marill', BOX, 1, 'release', needs=Need(pocket_slots={'items': 1}))
    plain = Unit('rattata', BOX, 5, 'release')
    berry = Unit('berry', 'items', 20, 'deposit')
    ledger = books({BOX: 0, 'items': 0}, [held, plain, berry])
    plan = ledger.make_room(Shortfall('catch', {BOX: 1}))
    assert [unit.key for unit in plan] == ['berry', 'marill']
    # Without anything to put away the held one cannot go, so the plain one does.
    ledger = books({BOX: 0, 'items': 0}, [held, plain])
    assert [unit.key for unit in ledger.make_room(Shortfall('catch', {BOX: 1}))] == ['rattata']


def test_money_units_rank_by_worth_per_coin():
    nugget = Unit('nugget', MONEY, 5000, 'sell', amount=5000)
    candy = Unit('candy', MONEY, 2 * 2400, 'sell', amount=2400)
    ledger = books({}, [candy, nugget], money=0)
    assert [unit.key for unit in ledger.make_room(Shortfall('fee', {MONEY: 500}))] == ['nugget']
    assert [unit.key for unit in ledger.make_room(Shortfall('fee', {MONEY: 6000}))] == ['nugget', 'candy']


def test_compare_logs_only_a_different_choice(caplog):
    ledger = books({'items': 0}, [Unit('berry', 'items', 20, 'deposit', detail=173)])
    with caplog.at_level(logging.DEBUG, logger='pokesim.ledger'):
        assert ledger.compare('tidy', 'items', 173) == [173]
        assert not caplog.records
        ledger.compare('tidy', 'items', None)
    assert 'existing check picks None' in caplog.text


def gen2_data():
    from tests.test_gen2_bag_room import data
    d = data()
    for item in range(200, 220):
        d.item_attributes[item] = {'price': 99999, 'pocket': 'ITEM'}
    return d


def gen2_view(rows, filler=True):
    from tests.test_gen2_bag_room import bag
    pockets = bag(*rows, filler=filler)
    pockets['balls'] = ((5, 3),)
    return SimpleNamespace(pockets=pockets, items=pockets['items'], party=(1, 2), stored=(), money=4000,
                           box_counts=(20,) * 13 + (17,))


def test_the_gen2_ledger_reads_every_kind_and_frees_an_entry_only_when_the_item_does_not_stack():
    from pokesim.gen2 import ledger
    d = gen2_data()
    view = gen2_view([(18, 5), (151, 1), (22, 1), (173, 16), (30, 1), (15, 1)])
    resources = ledger.ledger(d).snapshot(view)
    assert resources.available('items') == 0 and resources.available('balls') == 11
    assert resources.available(BOX) == 3 and resources.available(PARTY) == 4 and resources.available(MONEY) == 4000
    assert ledger.needs(d, view, 173) == Need()
    assert ledger.needs(d, view, 110) == Need(pocket_slots={'items': 1})
    # The Berry stacks, so it fits. A Pearl needs the Lucky Punch put away.
    assert ledger.fits(d, view, 173)
    assert [unit.detail for unit in ledger.room(d, view, 'tidy', 110)] == [30]
    full = gen2_view([(57, 1), (18, 5), (151, 1), (22, 1)] * 5, filler=False)
    assert ledger.room(d, full, 'tidy', 30) is None


def test_the_gen1_ledger_sells_in_the_order_the_shop_raises_funds():
    from pokesim.policies import ledger
    from pokesim.policies.shopping import ShoppingController
    from pokesim.strategy_data import ITEMS
    rows = ((ITEMS['POTION'], 3), (ITEMS['NUGGET'], 1), (ITEMS['RARE_CANDY'], 1), (ITEMS['POKE_BALL'], 9))
    # A Nugget, then a luxury, then a supply, and balls last.
    expected = {rows: ITEMS['NUGGET'], rows[2:]: ITEMS['RARE_CANDY'], rows[3:]: ITEMS['POKE_BALL'],
                rows[:1] + rows[3:]: ITEMS['POTION']}
    for items, item in expected.items():
        view = SimpleNamespace(items=items, party=(1,), box_counts=(20,) * 12, money=120)
        assert items[ShoppingController.fund_index(view)][0] == item


def test_the_gen1_ledger_frees_a_bag_entry_with_surplus_before_a_finite_tm():
    from pokesim.policies import ledger
    from pokesim.strategy_data import ITEMS
    keys = tuple((ITEMS[name], 1) for name in ('S_S_TICKET', 'HM01', 'LIFT_KEY', 'SILPH_SCOPE', 'POKE_FLUTE',
                                               'CARD_KEY', 'HM03', 'HM04', 'HM05', 'SECRET_KEY', 'SUPER_ROD',
                                               'OLD_ROD', 'GOOD_ROD', 'COIN_CASE', 'BICYCLE'))
    bag = keys + ((ITEMS['SUPER_REPEL'], 2), (ITEMS['X_SPEED'], 1), (ITEMS['MAX_REPEL'], 1))
    view = SimpleNamespace(items=bag, party=(), box_counts=(20,) * 12, money=0)
    # The X Speed and the weaker repel are both spare in a crowded bag. The first in the bag goes.
    assert bag[ledger.first_sale(view, 'items', 'sale')][0] == ITEMS['SUPER_REPEL']
    # With room left in the bag a finite TM never goes, and in a full bag the cheapest one does.
    tms = keys + ((213, 1), (224, 2))
    assert ledger.first_sale(SimpleNamespace(items=tms, party=(), money=0, box_counts=()), 'items', 'sale') is None
    full = tms + ((ITEMS['POTION'], 1), (ITEMS['POKE_BALL'], 5), (ITEMS['ANTIDOTE'], 1))
    assert full[ledger.first_sale(SimpleNamespace(items=full, party=(), money=0, box_counts=()), 'items', 'sale')][0] == 213


def test_the_gen1_ledger_holds_the_safari_fee_until_both_prizes_are_in():
    from pokesim.policies import ledger
    from pokesim.strategy_data import ITEMS
    view = SimpleNamespace(items=(), party=(SimpleNamespace(moves=(57,)),), badges=8, money=0)
    assert set(ledger.money_needs(view)) == {'cash', 'safari'}
    assert ledger.cash_reserve(view) == ledger.CASH_RESERVE + ledger.SAFARI_FEE
    done = SimpleNamespace(items=((ITEMS['GOLD_TEETH'], 1),), party=view.party, badges=8, money=0)
    assert set(ledger.money_needs(done)) == {'cash'}


MONEY_ITEMS = {'MASTER_BALL': 1, 'POKE_BALL': 5, 'GREAT_BALL': 4, 'ULTRA_BALL': 2, 'HYPER_POTION': 17, 'MAX_POTION': 15,
               'FULL_RESTORE': 14, 'REVIVE': 28, 'NUGGET': 145, **{f'TM{n:02d}': 190 + n for n in range(1, 51)}}
MONEY_PRICES = {'POKE_BALL': 200, 'GREAT_BALL': 600, 'ULTRA_BALL': 1200, 'HYPER_POTION': 1200, 'MAX_POTION': 2500,
                'FULL_RESTORE': 3000, 'REVIVE': 1500, 'NUGGET': 10000}


def money_policy(items=(), balls=(), money=0, badges=65535):
    data = SimpleNamespace(items=MONEY_ITEMS, item_attributes={
        item: {'price': MONEY_PRICES.get(name, 3000)} for name, item in MONEY_ITEMS.items()})
    pockets = {'items': tuple((MONEY_ITEMS[name], count) for name, count in items),
               'balls': tuple((MONEY_ITEMS[name], count) for name, count in balls)}
    # Red is not beaten, so no legendary trip keeps Ultra Balls from a hunt (quests.reserved_ultras).
    snapshot = SimpleNamespace(pockets=pockets, items=pockets['items'], money=money, badges=badges,
                               event=lambda name: False)
    return SimpleNamespace(data=data, completed=set()), snapshot


def owe(monkeypatch, fees):
    import pokecore.gen2.breeding
    monkeypatch.setattr(pokecore.gen2.breeding, 'retrieval_cost', lambda data, snapshot: fees)


def test_gen2_money_reservations_hold_the_cash_and_the_day_care_fees(monkeypatch):
    from pokesim.gen2 import ledger
    policy, snapshot = money_policy()
    assert ledger.held_money(policy.data, snapshot) == 400
    # Balls to catch with may spend the cash reserve.
    assert ledger.held_money(policy.data, snapshot, 'balls') == 0
    owe(monkeypatch, 700)
    assert ledger.held_money(policy.data, snapshot) == 1700
    assert ledger.held_money(policy.data, snapshot, 'balls') == 1300


def test_gen2_ball_buys_leave_the_breeding_funds_while_a_pairing_waits_on_them(monkeypatch):
    """A Gen II run bought 20 Ultra Balls from 25,799 money down to 1,799 with a Day Care pairing waiting, then
    left on a League run for the 3,000 the pairing needs to start (breeding.journey)."""
    from pokesim.gen2 import breeding, ledger, standdown
    policy, snapshot = money_policy(money=25799)
    policy.collection, snapshot.daycare = {}, (None, None)
    monkeypatch.setattr(standdown, 'standing_down', lambda policy, key: False)
    monkeypatch.setattr(breeding, 'pairings', lambda policy, snapshot: [])
    assert ledger.buy_reserve(policy, snapshot, 'balls') == 0
    monkeypatch.setattr(breeding, 'pairings', lambda policy, snapshot: [('pair',)])
    assert ledger.buy_reserve(policy, snapshot, 'balls') == ledger.buy_reserve(policy, snapshot, 'ultras') == 3000
    # 18 Ultra Balls instead of 20, and the pairing starts on the 4,199 left.
    assert (snapshot.money - ledger.buy_reserve(policy, snapshot, 'ultras')) // MONEY_PRICES['ULTRA_BALL'] == 18
    # Only balls are held from it. The other rows keep the cash reserve alone.
    assert ledger.buy_reserve(policy, snapshot, 'potions') == 400
    # A running project, a pairing standing down, or a purse already under the funds holds nothing more.
    policy.collection['breeding'] = {'target': 1}
    assert ledger.buy_reserve(policy, snapshot, 'balls') == 0
    policy.collection['breeding'] = None
    monkeypatch.setattr(standdown, 'standing_down', lambda policy, key: key == breeding.BREED_KEY)
    assert ledger.buy_reserve(policy, snapshot, 'balls') == 0
    monkeypatch.setattr(standdown, 'standing_down', lambda policy, key: False)
    snapshot.money = 2999
    assert ledger.buy_reserve(policy, snapshot, 'balls') == 0


def test_gen2_ball_money_sells_valuables_then_renewable_machines_and_never_a_tower_machine():
    from pokesim.gen2 import ledger
    policy, snapshot = money_policy([('TM01', 1), ('TM02', 1), ('TM30', 1), ('NUGGET', 1)])
    assert ledger.ball_sale(policy.data, snapshot) == (MONEY_ITEMS['NUGGET'], 1)
    policy, snapshot = money_policy([('TM01', 1), ('TM02', 1), ('TM30', 1)])
    assert ledger.ball_sale(policy.data, snapshot) == (MONEY_ITEMS['TM02'], 1)
    policy, snapshot = money_policy([('TM30', 1)])
    assert ledger.ball_sale(policy.data, snapshot) is None
    policy, snapshot = money_policy([('NUGGET', 1)], money=200)
    assert ledger.ball_sale(policy.data, snapshot) is None


def test_gen2_last_balls_wait_for_money_unless_the_encounter_comes_once():
    from pokesim.gen2 import ledger
    # The money to buy the floor back is the cash reserve and five Poké Balls.
    policy, snapshot = money_policy(balls=[('POKE_BALL', 3)], money=1399)
    assert not ledger.spare_throw(policy, snapshot, 16)
    assert ledger.spare_throw(policy, snapshot, 243)
    snapshot.money = 1400
    assert ledger.spare_throw(policy, snapshot, 16)
    policy, snapshot = money_policy(balls=[('POKE_BALL', 4)])
    assert ledger.spare_throw(policy, snapshot, 16)
    # A Master Ball is not one of the last balls an ordinary catch throws.
    policy, snapshot = money_policy(balls=[('MASTER_BALL', 1), ('POKE_BALL', 3)])
    assert not ledger.spare_throw(policy, snapshot, 16)
    # With no ball and no money a one-time encounter has nothing to throw, so its hunt waits instead of
    # fleeing every one it finds.
    policy, snapshot = money_policy(money=1399)
    assert not ledger.spare_throw(policy, snapshot, 243)
    snapshot.money = 1400
    assert ledger.spare_throw(policy, snapshot, 243)


def test_one_spare_ball_rule_keeps_three_balls_in_gen2_and_none_in_gen1():
    from pokesim.planning import throws
    assert not throws.spare_throw(2, 3) and throws.spare_throw(2, 4)
    assert throws.spare_throw(2, 3, once=True) and throws.spare_throw(2, 0, restock=lambda: True)
    # A species met once may take the last ball, but an empty bag with no money to restock has none to throw.
    assert throws.spare_throw(2, 1, once=True) and not throws.spare_throw(2, 0, once=True)
    assert throws.spare_throw(2, 0, once=True, restock=lambda: True)
    # Red, Blue and Yellow throw the last ball, so the rule is the plain "needs a Poké Ball" there.
    assert throws.spare_throw(1, 1) and not throws.spare_throw(1, 0)
    assert throws.spare_words(1) == 'a Poké Ball'
    assert throws.spare_words(2) == 'more than 3 Poké Balls or the money to buy more'


def test_gen2_a_hunt_whose_catch_keeps_the_last_balls_is_not_feasible(monkeypatch):
    from pokesim.gen2 import collection
    policy, snapshot = money_policy(balls=[('ULTRA_BALL', 1), ('POKE_BALL', 2)], money=1399)
    # Every target is a missing entry, which the battle keeps whatever its roll (collection.hunt_refused).
    snapshot.owned = frozenset()
    policy.collection = {'target': {'species': 177}}
    assert collection.hunt_blocked(policy, snapshot) is collection.NO_SPARE_BALL
    assert str(collection.NO_SPARE_BALL) == 'needs more than 3 Poké Balls or the money to buy more'
    # A species met only once still gets the hunt, and so does a run with money for the floor. A wild
    # Gyarados is met again, so its hunt keeps the last balls like any other.
    policy.collection = {'target': {'species': 143}}
    assert collection.hunt_blocked(policy, snapshot) is None
    policy.collection = {'target': {'species': 130}}
    assert collection.hunt_blocked(policy, snapshot) is collection.NO_SPARE_BALL
    policy.collection = {'target': {'species': 177}}
    snapshot.money = 1400
    assert collection.hunt_blocked(policy, snapshot) is None
    policy.collection = {'target': None}
    assert collection.hunt_blocked(policy, snapshot) is None
    # With no ball at all, even a species met once waits until the shop errand offers a trip that buys some,
    # and money alone does not start the hunt.
    policy, snapshot = money_policy(money=99999)
    policy.collection = {'target': {'species': 243}}
    policy.shop = SimpleNamespace(restocks=lambda policy, snapshot: False)
    assert collection.hunt_blocked(policy, snapshot) is collection.NO_SPARE_BALL
    policy.shop = SimpleNamespace(restocks=lambda policy, snapshot: True)
    monkeypatch.setattr(collection, 'hunt_refused', lambda *args: False)
    assert collection.hunt_blocked(policy, snapshot) is None


def test_gen2_league_funding_covers_the_day_care_fees_or_a_ball_floor(monkeypatch):
    from pokesim.gen2 import ledger
    # The floor is the five balls a hunt needs, bought in the shop's best ball.
    policy, snapshot = money_policy(balls=[('POKE_BALL', 3)], money=5999)
    assert ledger.funding_short(policy, snapshot) == 'balls'
    snapshot.money = 6000
    assert ledger.funding_short(policy, snapshot) is None
    policy, snapshot = money_policy(balls=[('MASTER_BALL', 1), ('POKE_BALL', 4)], money=0)
    assert ledger.funding_short(policy, snapshot) == 'balls'
    policy, snapshot = money_policy(balls=[('POKE_BALL', 5)], money=0)
    assert ledger.funding_short(policy, snapshot) is None
    owe(monkeypatch, 700)
    snapshot.money = 1699
    assert ledger.funding_short(policy, snapshot) == 'daycare'


def test_gen2_red_funding_is_the_cost_of_restocking_the_potions():
    from pokesim.gen2 import ledger
    policy, snapshot = money_policy(money=14799)
    assert ledger.red_short(policy, snapshot)
    snapshot.money = 14800
    assert not ledger.red_short(policy, snapshot)
    policy, snapshot = money_policy([('HYPER_POTION', 8)])
    assert not ledger.red_short(policy, snapshot)


def test_gen1_rematch_funding_is_the_cash_reserve_and_a_ball_reserve_of_ultra_balls():
    from pokesim.policies import ledger
    view = SimpleNamespace(items=(), party=(), badges=0, money=12299)
    assert ledger.funds_needed(view) == 12300
    assert ledger.funds_short(view)
    view.money = 12300
    assert not ledger.funds_short(view)
