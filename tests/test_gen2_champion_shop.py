"""Gen II TM shop and Champion shop, open to every Champion as in Gen I."""
import os
from types import SimpleNamespace

import pytest

from pokesim import config
from pokesim.gen2 import champion_shop as shop
from pokesim.gen2 import store_stock
from pokesim.gen2.standdown import standing_down
from tests.test_gen2_store_stock import Emulator, open_list


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real_data(request):
    from pokesim.gen2.data import GameData
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, 'EXTRA_STORE_ITEMS', True, raising=False)


def mon(species, level=100, moves=(70, 15, 29, 76), **extra):
    return SimpleNamespace(**{'species': species, 'level': level, 'moves': tuple(moves), 'egg': False, 'held_item': 0,
                              'hp': 300, 'max_hp': 300, 'status': 0, 'trainer_id': 1, 'nick': 'PAL', 'dvs': (5, 4, 11, 12, 5),
                              'stat_exp': (40000,) * 5, 'friendship': 200, 'pp': (10,) * len(moves),
                              'max_pp': (10,) * len(moves), 'box': None, 'position': 0, **extra})


def snap(data, party=(), items=(), money=500000, champion=1, stored=(), ground=()):
    # Every TM ball is picked up except the ones whose flags ``ground`` names.
    return SimpleNamespace(party=tuple(party), stored=tuple(stored), items=list(items), money=money,
                           hall_of_fame_count=champion, in_battle=False, valid=True, started=True,
                           pockets={'items': [], 'balls': []}, data=data, event=lambda flag: flag not in ground)


def policy_for(data, **extra):
    state = SimpleNamespace(data=data, collection={}, monitor_tables={}, decisions=10000, clock=10000, goal=None, menu=None, shop_offers=set(),
                            clerk_present=lambda *args: True, allowed=lambda task, snapshot: True,
                            person=lambda snap, key, label, place, script: SimpleNamespace(
                                key=key, label=label, map=place, script=script))
    for name, value in extra.items():
        setattr(state, name, value)
    return state


class Store(dict):
    def set(self, key, value):
        self[key] = value


def test_limited_tms_and_prices(real_data):
    tms = shop.limited_tms(real_data)
    assert len(tms) == 34
    numbers = {shop.tm_number(real_data, item) for item in tms}
    assert not numbers & shop.RENEWABLE
    earthquake = real_data.items['TM26']
    assert real_data.moves[tms[earthquake]]['name'].upper() == 'EARTHQUAKE'
    assert shop.unit_price(real_data, earthquake) == 50000
    assert shop.unit_price(real_data, real_data.items['TM44']) == 25000
    assert shop.unit_price(real_data, real_data.items['TM04']) == 10000
    assert shop.unit_price(real_data, real_data.items['TM02']) is None
    assert shop.unit_price(real_data, real_data.items['MASTER_BALL']) == 100000
    assert shop.unit_price(real_data, real_data.items['RARE_CANDY']) == 5000
    assert shop.label(real_data, earthquake) == 'TM26 Earthquake'


def test_the_shop_opens_to_a_champion_with_extra_store_items_off(real_data, monkeypatch):
    # Red, Blue and Yellow open their Champion shop without the setting, so Gen II does too.
    monkeypatch.setattr(config, 'EXTRA_STORE_ITEMS', False, raising=False)
    tm, ball = real_data.items['TM26'], real_data.items['MASTER_BALL']
    assert shop.catalogue(real_data, {'item': tm}, set()) == {mart: {tm: 50000} for mart in shop.TM_MARTS}
    assert shop.status(Store(), real_data)['offers']
    policy = policy_for(real_data)
    assert shop.journey(policy, snap(real_data, [mon(154)]), None).map == 'GOLDENROD_DEPT_STORE_5F'
    assert type(shop.use(policy, snap(real_data, [mon(154)], [(tm, 1)]))).__name__ == 'Teach'
    # The 4F list gains the planned Master Ball but none of the setting's stones.
    emulator = Emulator(real_data)
    assert store_stock.StoreStock(real_data, champion=lambda: shop.catalogue(real_data, {'item': ball}, {ball})).attach(emulator)
    supplies = next(entry for maps in real_data.maps.values() for entry in maps['shops']
                    if entry['mart'] == 'MART_GOLDENROD_4F')
    assert open_list(real_data, emulator, supplies['items']) == list(supplies['items']) + [ball]
    # A stone left in wCurItem keeps the cartridge price while the setting is off.
    symbols = real_data.symbols
    emulator.register_file.D = emulator.register_file.E = 7
    emulator.memory[0, slice(symbols['wCurItem'][1], symbols['wCurItem'][1] + 1)] = [real_data.items['MOON_STONE']]
    bank, address = symbols['SelectQuantityToBuy']
    emulator.hooks[bank, address + 6]()
    assert (emulator.register_file.D, emulator.register_file.E) == (7, 7)


def test_catalogue_routes_tms_to_5f_and_capped_supplies_need_an_offer(real_data, on):
    tm, ball = real_data.items['TM26'], real_data.items['MASTER_BALL']
    assert shop.catalogue(real_data, {'item': tm}, set()) == {mart: {tm: 50000} for mart in shop.TM_MARTS}
    assert shop.catalogue(real_data, {'item': ball}, set()) == {}
    assert shop.catalogue(real_data, {'item': ball}, {ball}) == {'MART_GOLDENROD_4F': {ball: 100000}}
    assert shop.catalogue(real_data, {'item': tm, 'bought': True}, set()) == {}


def test_a_headless_replay_offers_the_planned_item_like_the_app(real_data, on):
    # Replays bought nothing at the Champion shop because their clerks never listed the plan.
    from pokesim.gen2 import store_observe
    tm, ball = real_data.items['TM26'], real_data.items['MASTER_BALL']
    run = SimpleNamespace(data=real_data, store=Store(), policy=policy_for(real_data),
                          steps=SimpleNamespace(value={'available': True, 'total': 0}, flush=lambda: None))
    assert store_observe.catalogue(run) == {}
    run.policy.collection[shop.PLAN] = {'item': tm}
    assert store_observe.catalogue(run) == {mart: {tm: 50000} for mart in shop.TM_MARTS}
    run.policy.collection[shop.PLAN] = {'item': ball}
    assert store_observe.catalogue(run) == {}
    # A run's own store walks the capped offers' countdowns, as an adventure's does.
    snapshot = snap(real_data, [mon(154)])
    store_observe.shop(run, snapshot)
    run.steps.value['total'] = shop.INTERVAL
    store_observe.shop(run, snapshot)
    assert ball in run.policy.shop_offers
    assert store_observe.catalogue(run) == {'MART_GOLDENROD_4F': {ball: 100000}}


def test_walking_offers_start_at_champion_and_renew_after_a_purchase(real_data, on):
    store = Store()
    walking = {'available': True, 'total': 5000}
    shop.observe(store, snap(real_data, champion=0), walking)
    assert store == {}
    shop.observe(store, snap(real_data), walking)
    assert shop.ready(store, real_data, walking) == set()
    later = {'available': True, 'total': 5000 + shop.INTERVAL}
    ball, candy = real_data.items['MASTER_BALL'], real_data.items['RARE_CANDY']
    assert shop.ready(store, real_data, later) == {ball, candy}
    assert shop.consume(store, real_data, ball, later)
    assert shop.ready(store, real_data, later) == {candy}
    assert not shop.consume(store, real_data, real_data.items['ELIXER'], later)
    row = next(row for row in shop.status(store, real_data, later)['offers'] if row['item'] == ball)
    assert row['purchased'] == 1 and row['remaining'] == shop.INTERVAL
    assert 'Goldenrod' in shop.status(store, real_data, later)['counter']


def test_best_tm_buys_earthquake_for_typhlosion_and_keeps_hms(real_data, on):
    snapshot = snap(real_data, [mon(154)])
    plan = shop.best_tm(real_data, snapshot, owned=False)
    assert plan['item'] == real_data.items['TM26'] and plan['target'] == 0
    assert plan['replace'] not in (70, 15)
    # Too little money above the reserve buys nothing.
    assert shop.best_tm(real_data, snap(real_data, [mon(154)], money=60000), owned=False)['item'] != plan['item']
    assert shop.best_tm(real_data, snap(real_data, [mon(154)], money=20000), owned=False) is None
    # Partners under level 50 and a run before the Hall of Fame are left alone.
    assert shop.best_tm(real_data, snap(real_data, [mon(154, level=40)]), owned=False) is None
    assert shop.choose(real_data, snap(real_data, [mon(154)], champion=0), set()) is None


def test_journey_and_arrive_buy_the_planned_tm_then_teach_it(real_data, on):
    tm = real_data.items['TM26']
    policy = policy_for(real_data)
    snapshot = snap(real_data, [mon(154)])
    goal = shop.journey(policy, snapshot, None)
    assert goal.key == 'collection_champion_shop' and goal.map == 'GOLDENROD_DEPT_STORE_5F'
    assert 'TM26 Earthquake' in goal.label
    policy.goal = goal
    assert shop.arrive(policy, snapshot) == 'wait'
    assert policy.menu.item == tm and policy.menu.amount == 1
    bought = snap(real_data, [mon(154)], [(tm, 1)])
    assert shop.journey(policy, bought, None) is None and policy.collection[shop.PLAN]['bought']
    task = shop.use(policy, bought)
    assert type(task).__name__ == 'Teach' and task.move == shop.limited_tms(real_data)[tm] and task.slot == 0


def test_ground_balls_hold_the_one_time_tms_once_each(real_data):
    balls = shop.ground_balls(real_data)
    assert len(balls) == 14 and len({event for _, _, event, _ in balls}) == 14
    assert ('VICTORY_ROAD', 'VictoryRoadTMEarthquake', 'EVENT_VICTORY_ROAD_TM_EARTHQUAKE',
            real_data.items['TM26']) in balls
    # The contest's copy of the park shares the park ball's flag, and Rain Dance is sold again and again.
    assert not any(place.endswith('_BUG_CONTEST') for place, *_ in balls)
    assert real_data.items['TM18'] not in {item for *_, item in balls}


def test_a_tm_on_the_ground_comes_before_the_counter_and_is_picked_up(real_data, on):
    tm, flag = real_data.items['TM26'], 'EVENT_VICTORY_ROAD_TM_EARTHQUAKE'
    policy = policy_for(real_data)
    # The ball is free, so a purse the counter would turn away still plans it.
    snapshot = snap(real_data, [mon(154)], money=0, ground={flag})
    goal = shop.journey(policy, snapshot, None)
    assert goal.key == 'collection_fetch_tm' and goal.map == 'VICTORY_ROAD'
    assert goal.label == 'Collect TM26 Earthquake'
    plan = policy.collection[shop.PLAN]
    assert plan['item'] == tm and plan['ground'][2] == flag
    # No clerk lists it, and the walk's own press at the ball picks it up.
    assert shop.catalogue(real_data, plan, set()) == {}
    policy.goal = goal
    assert shop.arrive(policy, snapshot) is None
    bought = snap(real_data, [mon(154)], [(tm, 1)], money=0)
    assert shop.journey(policy, bought, None) is None and policy.collection[shop.PLAN]['bought']
    task = shop.use(policy, bought)
    assert type(task).__name__ == 'Teach' and task.move == shop.limited_tms(real_data)[tm] and task.slot == 0
    # A ball another walk picked up, with the TM gone since, is no plan any more.
    assert not shop.valid_plan(real_data, snap(real_data, [mon(154)]), plan, set())
    assert shop.valid_plan(real_data, snap(real_data, [mon(154)], money=0, ground={flag}), plan, set())


def test_a_tm_on_the_ground_waits_for_a_race_past_its_starting_line(real_data, on):
    flag = 'EVENT_VICTORY_ROAD_TM_EARTHQUAKE'
    snapshot = snap(real_data, [mon(154)], money=0, ground={flag})

    def racer(checkpoint):
        return policy_for(real_data, collection={'postgame': {'activity': {'kind': 'marathon', 'checkpoint': checkpoint}}})
    # The ball keeps while the race clock runs, so the race goes on and no plan starts.
    policy = racer(3)
    assert shop.journey(policy, snapshot, None) is None and shop.PLAN not in policy.collection
    # The walk to the starting line is not timed, so the ball is fetched first.
    assert shop.journey(racer(0), snapshot, None).key == 'collection_fetch_tm'
    # Once the race is over the next check plans it.
    del policy.collection['postgame']
    policy.decisions += shop.CHECK_DECISIONS
    assert shop.journey(policy, snapshot, None).key == 'collection_fetch_tm'


def test_the_watch_marks_a_move_learned_by_its_gen2_constant(real_data):
    from pokesim.scenarios import Gen2Watch, matches
    watch = Gen2Watch(SimpleNamespace(data=real_data, history={}, policy=SimpleNamespace(collection={})))
    look = lambda *party: watch.learned_marks(snap(real_data, party))  # noqa: E731
    assert look(mon(154), mon(18)) == []
    [(kind, detail, _)] = look(mon(154, moves=(70, 15, 29, 89)), mon(18))
    assert (kind, detail) == ('learned', 'EARTHQUAKE') and matches('learned:EARTHQUAKE', kind, detail)


def test_a_purchase_that_never_lands_stands_down(real_data, on):
    policy = policy_for(real_data)
    snapshot = snap(real_data, [mon(154)])
    policy.goal = shop.journey(policy, snapshot, None)
    item = policy.collection[shop.PLAN]['item']
    for _ in range(shop.PLAN_TRIES):
        assert shop.arrive(policy, snapshot) == 'wait'
    assert shop.arrive(policy, snapshot) == 'b'
    assert standing_down(policy, shop.plan_key(item))


def test_a_loaded_plan_whose_item_stood_down_after_its_save_waits_out_the_backoff(real_data, on):
    """The retry tables outlive a load, so a plan a save brings back after its item stood down is left aside,
    as a new plan is."""
    from copy import deepcopy
    from pokesim.gen2.standdown import stand_down
    policy = policy_for(real_data)
    snapshot = snap(real_data, [mon(154)])
    assert shop.journey(policy, snapshot, None).key == 'collection_champion_shop'
    saved = deepcopy(policy.collection)
    stand_down(policy, shop.plan_key(saved[shop.PLAN]['item']))
    policy.collection = saved
    assert shop.journey(policy, snapshot, None) is None and shop.PLAN not in policy.collection


@pytest.fixture
def supplies(monkeypatch):
    """No TM is worth buying, so the plan is a supply that takes an items-pocket entry."""
    monkeypatch.setattr(shop, 'ground_tm', lambda *args: None)
    monkeypatch.setattr(shop, 'best_tm', lambda *args, **kwargs: None)


def bag_of(snapshot, entries):
    """Fill the items pocket with ``entries`` entries."""
    snapshot.pockets['items'] = [(1000 + entry, 1) for entry in range(entries)]
    return snapshot


def test_no_purchase_is_planned_while_the_trainee_item_is_handed_over(real_data, on, supplies):
    """Gold planned a champion shop purchase right after the hatch trip brought out the holder of the trainee's
    Lucky Egg. The purchase took the bag entry the Take needed, so the Take waited for a trip to put an item in
    the PC, about 4,120 frames each time. While the holder is in the party the Take and the give go first."""
    from pokesim.gen2.training import SITE, identity
    trainee = mon(154)
    holder = mon(18, level=60, moves=(17,), held_item=real_data.items['LUCKY_EGG'], trainer_id=2, position=1)
    policy = policy_for(real_data)
    policy.collection.update(training={'identity': identity(trainee), 'species': 154, 'site': SITE},
                             share_holder=identity(holder))
    # Named while still boxed, the holder takes no bag entry yet, so the purchase is planned.
    boxed = bag_of(snap(real_data, [trainee], stored=[holder]), 18)
    assert shop.journey(policy, boxed, None).key == 'collection_champion_shop'
    policy.collection.pop(shop.PLAN)
    policy.collection.pop('champion_check')
    snapshot = bag_of(snap(real_data, [trainee, holder]), 18)
    assert shop.journey(policy, snapshot, None) is None
    assert shop.PLAN not in policy.collection and 'champion_check' not in policy.collection
    # After the Take the egg waits in the bag for the give.
    taken = mon(18, level=60, moves=(17,), trainer_id=2, position=1)
    in_bag = bag_of(snap(real_data, [trainee, taken], items=[(real_data.items['LUCKY_EGG'], 1)]), 18)
    assert shop.journey(policy, in_bag, None) is None
    # Once the give is done training drops the holder's name, and the plan is made on the next decision.
    policy.collection.pop('share_holder')
    policy.decisions += 1
    assert shop.journey(policy, snapshot, None).key == 'collection_champion_shop'


def test_a_project_that_hatches_before_its_walk_keeps_the_purchase_waiting_for_the_take(real_data, on, supplies):
    """A fresh project has no map until journey picks one, and a hatching trip can come first and bring out the
    Lucky Egg holder the fetch named (stored_holder read the map the walk tries first). The shop read the wanted
    item on the project as it was, found the Exp. Share, and planned a purchase before the Take. Every reader
    of the wanted item now takes the same map."""
    from pokesim.gen2.training import handing_over, identity, stored_holder
    trainee = mon(154)
    holder = mon(18, level=60, moves=(17,), held_item=real_data.items['LUCKY_EGG'], trainer_id=2, position=1)
    policy = policy_for(real_data)
    policy.collection['training'] = {'identity': identity(trainee), 'species': 154}
    boxed = bag_of(snap(real_data, [trainee], stored=[holder]), 18)
    assert identity(stored_holder(policy, boxed)) == identity(holder)
    policy.collection['share_holder'] = identity(holder)
    snapshot = bag_of(snap(real_data, [trainee, holder]), 18)
    assert handing_over(policy, snapshot)
    assert shop.journey(policy, snapshot, None) is None
    assert shop.PLAN not in policy.collection


def test_no_purchase_is_planned_while_the_give_has_the_item_in_neither_place(real_data, on, supplies):
    """The game takes the given Lucky Egg out of the bag a moment before the trainee holds it. In that gap the
    wanted item read as the Exp. Share, which the bag lacks and a save with no share has nowhere, and the holder
    gave its egg up in the Take, so a due purchase could be planned in the middle of the give. The shop waits
    until the give is finished, as the give's goal does (training.giving)."""
    from pokesim.gen2.menus import Give
    from pokesim.gen2.training import SITE, identity
    share, lucky = real_data.items['EXP_SHARE'], real_data.items['LUCKY_EGG']
    # A trainee that swaps its share for the egg, and one in a save with no share.
    for held in (share, 0):
        trainee = mon(154, held_item=held)
        taken = mon(18, level=60, moves=(17,), trainer_id=2, position=1)
        policy = policy_for(real_data, goal=SimpleNamespace(key='collection_equip'), menu=Give(lucky, 0))
        policy.collection.update(training={'identity': identity(trainee), 'species': 154, 'site': SITE},
                                 share_holder=identity(taken))
        # The egg is out of the bag and the held byte is not written yet.
        snapshot = bag_of(snap(real_data, [trainee, taken]), 18)
        assert shop.journey(policy, snapshot, None) is None
        assert shop.PLAN not in policy.collection
        # The egg lands and training drops the holder's name, and the plan is made.
        trainee.held_item = lucky
        policy.collection.pop('share_holder')
        assert shop.journey(policy, snapshot, None).key == 'collection_champion_shop'


def test_a_lookalike_or_a_holder_of_a_stood_down_egg_keeps_no_purchase_waiting(real_data, on, supplies):
    """The shop waited while any party Pokémon answered to the holder's name. A copy alike in trainer and DVs
    that holds nothing, or the Lucky Egg holder once the egg stood down, kept every offer waiting with no Take or
    give to come. The shop waits only for a holder with the item the trainee wants."""
    from pokesim.gen2.standdown import egg_key, stand_down
    from pokesim.gen2.training import SITE, identity
    trainee = mon(154)
    holder = mon(18, level=60, moves=(17,), held_item=real_data.items['LUCKY_EGG'], trainer_id=2, position=1)
    lookalike = mon(18, level=60, moves=(17,), trainer_id=2, position=1)
    policy = policy_for(real_data)
    project = {'identity': identity(trainee), 'species': 154, 'site': SITE}
    policy.collection.update(training=project, share_holder=identity(holder))
    snapshot = bag_of(snap(real_data, [trainee, lookalike], stored=[holder]), 18)
    assert shop.journey(policy, snapshot, None).key == 'collection_champion_shop'
    policy.collection.pop(shop.PLAN)
    policy.collection.pop('champion_check')
    # The game kept refusing the egg, so the trainee trains on with the Exp. Share and the holder keeps the egg.
    stand_down(policy, egg_key(project))
    snapshot = bag_of(snap(real_data, [trainee, holder]), 18)
    assert shop.journey(policy, snapshot, None).key == 'collection_champion_shop'


def test_a_full_bag_refuses_the_plan_once_per_check_and_makes_it_again_with_room(real_data, on, supplies,
                                                                                  monkeypatch):
    """After the give the bag has no entry to spare, so the plan is refused. It is looked for once per check, not
    on every decision, and made again once an entry frees. This guard passes before the change too."""
    snapshot = bag_of(snap(real_data, [mon(154)]), 19)
    policy = policy_for(real_data)
    calls, choose = [], shop.choose
    monkeypatch.setattr(shop, 'choose', lambda *args, **kwargs: calls.append(policy.decisions) or choose(*args, **kwargs))
    start = policy.decisions
    for _ in range(shop.CHECK_DECISIONS):
        assert shop.journey(policy, snapshot, None) is None and shop.PLAN not in policy.collection
        policy.decisions += 1
    assert calls == [start]
    snapshot.pockets['items'].pop()
    assert shop.journey(policy, snapshot, None).key == 'collection_champion_shop'
    assert calls == [start, start + shop.CHECK_DECISIONS]


def test_no_pp_medicine_is_planned_while_a_training_project_is_active(real_data, on, supplies):
    """In a Gold replay past the Champion every Max Elixir bought on a training walk went to the partner leading
    the walk, never the trainee, and the walks that held none healed at the Center and gained more exp per frame.
    Whether the trip was made hung on whether the bag held 18 entries or 19. While a training project is active
    the plan offers no PP medicine, with room in the bag or without. The plan outside training, and every other
    supply, are as before."""
    from pokesim.gen2.training import identity
    leftovers, egg, candy = (real_data.items[name] for name in ('LEFTOVERS', 'LUCKY_EGG', 'RARE_CANDY'))
    trainee = mon(154, held_item=egg)
    partner = mon(18, level=60, moves=(17,), held_item=leftovers, trainer_id=2, position=1)
    snapshot = bag_of(snap(real_data, [trainee, partner]), 18)
    policy = policy_for(real_data)
    # With no project the plan buys a Max Elixir for the highest level partner, as before.
    assert shop.journey(policy, snapshot, None).key == 'collection_champion_shop'
    assert policy.collection[shop.PLAN]['item'] == real_data.items['MAX_ELIXER']
    # A project starts before the purchase: the plan is dropped, and no PP medicine is planned on later checks.
    policy.collection['training'] = {'identity': identity(trainee), 'species': 154}
    assert shop.journey(policy, snapshot, None) is None and shop.PLAN not in policy.collection
    policy.decisions += shop.CHECK_DECISIONS
    assert shop.journey(policy, snapshot, None) is None and shop.PLAN not in policy.collection
    # Another supply is still bought on the walk.
    policy.shop_offers = {candy}
    policy.decisions += shop.CHECK_DECISIONS
    assert shop.journey(policy, snapshot, None).key == 'collection_champion_shop'
    assert policy.collection[shop.PLAN]['item'] == candy


def test_supplies_follow_the_capped_offers_then_held_items(real_data, on):
    ball, candy = real_data.items['MASTER_BALL'], real_data.items['RARE_CANDY']
    leftovers, egg = real_data.items['LEFTOVERS'], real_data.items['LUCKY_EGG']
    party = [mon(154, moves=(70, 15)), mon(18, level=60, moves=(17,))]
    snapshot = snap(real_data, party)
    assert shop.best_supply(real_data, snapshot, {ball, candy})['item'] == ball
    plan = shop.best_supply(real_data, snapshot, {candy})
    assert plan['item'] == candy and plan['quantity'] == 5 and plan['target'] == 1
    plan = shop.best_supply(real_data, snapshot, set())
    assert plan['item'] == leftovers and plan['target'] == 0
    # One Leftovers anywhere is enough; the Lucky Egg goes to the lower level partner.
    snapshot = snap(real_data, party, stored=[mon(25, held_item=leftovers)])
    plan = shop.best_supply(real_data, snapshot, set())
    assert plan['item'] == egg and plan['target'] == 1
    # PP Up waits for Core to drive the Gen II move list.
    assert 'PP_UP' not in shop.ORDER


def test_bought_supplies_are_used_or_given(real_data, on):
    candy, leftovers = real_data.items['RARE_CANDY'], real_data.items['LEFTOVERS']
    party = [mon(154), mon(18, level=60, moves=(17,))]
    policy = policy_for(real_data)
    policy.collection[shop.PLAN] = {'item': candy, 'target': 1, 'signature': shop.signature(party[1]),
                                    'quantity': 5, 'bought': True}
    task = shop.use(policy, snap(real_data, party, [(candy, 5)]))
    assert type(task).__name__ == 'UseOn' and task.slot == 1 and task.initial == 5
    policy = policy_for(real_data)
    policy.collection[shop.PLAN] = {'item': leftovers, 'target': 0, 'signature': shop.signature(party[0]),
                                    'quantity': 1, 'bought': True}
    task = shop.use(policy, snap(real_data, party, [(leftovers, 1)]))
    assert type(task).__name__ == 'Give' and task.slot == 0 and shop.PLAN not in policy.collection


def test_a_refused_give_keeps_the_bought_item_for_its_partner(real_data, on):
    """The plan went as the Give was chosen, so a Give the game had just refused left the bought
    Leftovers in the bag with no partner to give them to."""
    leftovers = real_data.items['LEFTOVERS']
    party = [mon(154), mon(18, level=60, moves=(17,))]
    policy = policy_for(real_data, allowed=lambda task, snapshot: False)
    plan = {'item': leftovers, 'target': 1, 'signature': shop.signature(party[1]), 'quantity': 1, 'bought': True}
    policy.collection[shop.PLAN] = plan
    task = shop.use(policy, snap(real_data, party, [(leftovers, 1)]))
    assert type(task).__name__ == 'Give' and task.slot == 1 and policy.collection.get(shop.PLAN) == plan
    # Once the game takes the Give again it goes to the same partner, and the plan is done.
    policy.allowed = lambda task, snapshot: True
    task = shop.use(policy, snap(real_data, party, [(leftovers, 1)]))
    assert task.slot == 1 and shop.PLAN not in policy.collection


def test_elixir_restores_a_partner_out_of_attacking_pp(real_data):
    elixir = real_data.items['ELIXER']
    partner = mon(154, moves=(53, 15), pp=(0, 30))
    assert shop.elixir(real_data, snap(real_data, [partner], [(elixir, 1)]), partner) == elixir
    partner = mon(154, moves=(53, 15), pp=(5, 30))
    assert shop.elixir(real_data, snap(real_data, [partner], [(elixir, 1)]), partner) is None


def test_buy_list_adds_the_planned_item_and_charges_above_65535(real_data, on):
    tm, ball = real_data.items['TM26'], real_data.items['MASTER_BALL']
    emulator = Emulator(real_data)
    plan = {'value': {'item': ball}}
    stock = store_stock.StoreStock(real_data, champion=lambda: shop.catalogue(real_data, plan['value'], {ball}))
    assert stock.attach(emulator)
    supplies = next(entry for maps in real_data.maps.values() for entry in maps['shops']
                    if entry['mart'] == 'MART_GOLDENROD_4F')
    listed = open_list(real_data, emulator, supplies['items'])
    assert ball in listed and tm not in listed
    symbols = real_data.symbols
    emulator.memory[0, slice(symbols['wCurItem'][1], symbols['wCurItem'][1] + 1)] = [ball]
    bank, address = symbols['SelectQuantityToBuy']
    emulator.hooks[bank, address + 6]()
    assert (emulator.register_file.D, emulator.register_file.E) == (0xFF, 0xFF)
    # The cartridge multiplies 0xFFFF; the subtotal hook charges the full ₽100,000 instead.
    price = symbols['wBuySellItemPrice'][1]
    emulator.memory[0, slice(price, price + 2)] = [0xFF, 0xFF]
    change = symbols['wItemQuantityChange'][1]
    emulator.memory[0, slice(change, change + 1)] = [1]
    emulator.hooks[tuple(symbols['BuySell_DisplaySubtotal'])]()
    product = symbols['hProduct'][1] + 1
    assert emulator.memory[slice(product, product + 3)] == [0x01, 0x86, 0xA0]
    bank, address = symbols['BuyMenuLoop']
    emulator.hooks[bank, address + 87]()
    assert stock.purchases == [(ball, 1, 100000)]


def test_emulator_records_a_landed_purchase_and_renews_the_offer(real_data, on):
    from pokesim.gen2.emulator import Emulator as Gen2Emulator
    ball = real_data.items['MASTER_BALL']
    emu = Gen2Emulator.__new__(Gen2Emulator)
    emu.data, emu.store = real_data, Store()
    emu.steps = SimpleNamespace(value={'available': True, 'total': 0}, flush=lambda: None)
    emu.policy = policy_for(real_data)
    emu.store_stock = SimpleNamespace(purchases=[])
    events = []
    emu._event = lambda event, snapshot: events.append(event)
    snapshot = snap(real_data, [mon(154)])
    emu._champion_shop(snapshot)
    assert emu.policy.shop_offers == set()
    emu.steps.value['total'] = shop.INTERVAL
    emu._champion_shop(snapshot)
    assert ball in emu.policy.shop_offers
    emu.policy.collection[shop.PLAN] = {'item': ball}
    emu.store_stock.purchases.append((ball, 1, 100000))
    emu._champion_shop(snapshot)
    assert emu.policy.collection[shop.PLAN]['bought'] and ball not in emu.policy.shop_offers
    assert emu.store_stock.purchases == [] and '₽100,000' in str(vars(events[0]))
