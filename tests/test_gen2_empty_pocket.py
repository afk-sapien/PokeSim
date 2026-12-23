"""A Gen II hunt with no ball it may throw goes on only as a trip to buy balls.

A Gold run hunted for hours inside a cave with an empty ball pocket and money in hand. The hunt counted on
the shop, because the money for balls was there, and the shop refused every trip out of a puzzle map.
"""
from types import SimpleNamespace

import pytest

from pokesim.gen2 import collection, errands, standdown
from pokesim.gen2.menus import Buy
from pokesim.gen2.policy import Goal
from pokesim.planning.stance import HUNT, STORY
from tests.test_gen2_errand_goal import deciding

PIDGEY = 16


@pytest.fixture
def run(data, monkeypatch):
    """A run with no ball on the first floor of Ice Path, whose only work is the Pokédex hunt there."""
    policy, step = deciding(data, monkeypatch)
    # deciding's own snapshot, which its step reads.
    snapshot = next(cell.cell_contents for cell in step.__closure__ if hasattr(cell.cell_contents, 'tiles'))
    for name, value in dict(map=data.map_ids['ICE_PATH_1F'], x=4, y=19, money=20000, badges=65535, can_catch=True,
                            pockets={'items': (), 'balls': ()}, owned=frozenset(), stored=(), daycare=(None, None),
                            objects=(), event=lambda name: True).items():
        setattr(snapshot, name, value)
    monkeypatch.setattr(collection, 'hunt_refused', lambda *args: False)
    policy.heal.offer = lambda policy, snapshot: (None, None)
    # The run has its field moves, so no partner trip comes before the hunt.
    policy.partner_goal = lambda *args, **kwargs: None
    policy.nav.toward = lambda *args, **kwargs: []
    # In front of the counter, which lies at one place in every mart a buy trip picks here.
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 3, 3)
    policy.collection['target'] = {'species': PIDGEY, 'time': 'any', 'map': snapshot.map, 'method': 'grass', 'chance': 30}
    hunt = Goal('collection_hunt', 'Search', data.maps[snapshot.map]['constant'], 5, 19, kind=HUNT, species=PIDGEY)
    policy.other = Goal('collection_wait', 'Other work', hunt.map_name, 4, 19)
    policy.journey = lambda view, mem: policy.other if collection.hunt_blocked(policy, view) else hunt

    def decide():
        step()
        return policy.goal.key
    return SimpleNamespace(policy=policy, snapshot=snapshot, decide=decide)


def give(data, snapshot, count):
    snapshot.pockets = {**snapshot.pockets, 'balls': ((data.items['POKE_BALL'], count),) if count else ()}


@pytest.mark.parametrize('place', ['ICE_PATH_1F', 'ICE_PATH_B3F'])
def test_a_hunt_with_no_ball_leaves_the_puzzle_map_to_buy_and_comes_back(run, data, place):
    run.snapshot.map = data.map_ids[place]
    warp = data.maps[run.snapshot.map]['warps'][0]
    run.snapshot.x, run.snapshot.y = warp['x'], warp['y']
    assert run.decide() == 'buy_balls'
    # The trip holds until it bought, and the hunt goes on after it.
    assert run.decide() == 'buy_balls'
    give(data, run.snapshot, 20)
    assert run.decide() == 'collection_hunt'


def test_a_hunt_with_no_ball_and_no_money_past_the_reservations_stands_down(run):
    # The price of one Poké Ball is there, and a reservation holds it.
    run.snapshot.money = 1000
    assert run.decide() == 'buy_balls'
    run.policy.trip.end()
    from pokecore.gen2 import breeding
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(breeding, 'retrieval_cost', lambda data, snapshot: 5000)
        assert run.decide() == 'collection_wait'
    run.snapshot.money = 100
    assert run.decide() == 'collection_wait'


def test_a_hunt_with_no_ball_and_no_shop_in_reach_stands_down(run):
    run.policy.nav.walk = lambda *args, **kwargs: None
    assert run.decide() == 'collection_wait'


def test_a_hunt_with_no_ball_whose_shop_found_no_route_stands_down(run):
    # The regions join the shop, and no walk to it is found, so the trip gives way and nothing hunts without a ball.
    run.snapshot.map_name = 'ICE_PATH_1F'
    run.policy.nav.toward = lambda snapshot, target, *args, **kwargs: (
        [] if target == run.snapshot.map else None)
    from pokesim.gen2 import flight
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(flight, 'shortcut', lambda *args: None)
        run.decide()
        assert run.decide() == 'collection_wait'


def test_a_hunt_with_no_ball_outside_buys_with_only_hunts_to_do(run, data):
    run.snapshot.map = data.map_ids['ROUTE_44']
    run.snapshot.x, run.snapshot.y = 56, 8
    assert run.decide() == 'buy_balls'


@pytest.mark.parametrize('balls, kind', [(0, STORY), (4, HUNT)])
def test_a_story_goal_and_a_hunt_with_a_ball_stay_inside_the_puzzle_map(run, data, balls, kind):
    give(data, run.snapshot, balls)
    goal = Goal('work', 'Work', data.maps[run.snapshot.map]['constant'], 5, 19, kind=kind, species=PIDGEY)
    run.policy.journey = lambda view, mem: goal
    assert run.decide() == 'work'


def test_asking_whether_a_shop_trip_can_be_had_writes_nothing(run):
    shop = run.policy.shop

    def saved():
        # Reading a table the run has not used yet leaves it there empty.
        return shop.state_dict(), {name: table for name, table in run.policy.monitor_tables.items() if table}
    before = saved()
    assert shop.restocks(run.policy, run.snapshot)
    assert saved() == before


def test_a_purchase_that_keeps_failing_stands_the_ball_trip_and_its_hunt_down(run):
    policy, snapshot = run.policy, run.snapshot
    presses = 0
    for _ in range(10):
        if run.decide() != 'buy_balls':
            break
        policy.shop.offer(policy, snapshot, empty=True)[1]()
        policy.interaction = 'buy_balls'
        policy.menu = None
        policy.shop.act(policy, snapshot)
        # The clerk never sells: the press opened a Buy menu that bought nothing.
        presses += isinstance(policy.menu, Buy)
        policy.menu = policy.interaction = None
    assert presses == errands.BUY_TRIES
    assert [run.decide() for _ in range(5)] == ['collection_wait'] * 5
    # The trip may be tried again once the stand-down ran out.
    policy.clock += standdown.STAND_DOWN + 1
    assert run.decide() == 'buy_balls'


def bought(run, buy):
    """End the purchase ``buy`` as one the clerk served."""
    buy.step = lambda snapshot, mem: 'b'
    buy.result = SimpleNamespace(completed=True)
    run.policy.menu = buy
    type(run.policy).menu_step(run.policy, run.snapshot, None)
    run.policy.menu = run.policy.interaction = None


def test_a_purchase_that_works_clears_the_failed_tries(run):
    policy, snapshot = run.policy, run.snapshot
    for _ in range(3 * errands.BUY_TRIES):
        assert run.decide() == 'buy_balls'
        policy.interaction = 'buy_balls'
        policy.shop.offer(policy, snapshot, empty=True)[1]()
        policy.shop.act(policy, snapshot)
        assert isinstance(policy.menu, Buy)
        bought(run, policy.menu)


def test_a_potion_bought_between_failed_ball_purchases_keeps_their_count(run, data):
    policy, snapshot = run.policy, run.snapshot
    presses = 0
    for _ in range(10):
        if run.decide() != 'buy_balls':
            break
        policy.shop.offer(policy, snapshot, empty=True)[1]()
        policy.interaction, policy.menu = 'buy_balls', None
        policy.shop.act(policy, snapshot)
        presses += isinstance(policy.menu, Buy)
        bought(run, Buy(data.items['POTION'], 1, 0))
    assert presses == errands.BUY_TRIES
    assert run.decide() == 'collection_wait'
