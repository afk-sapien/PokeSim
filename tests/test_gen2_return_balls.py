"""A Lugia or Ho-Oh trip short of its balls starts with their buy, as its own first step at its own price."""
import ast
import inspect
from types import SimpleNamespace

import pytest

from tests.game_data import gen2_game


@pytest.fixture(scope='module', params=['gold', 'silver'])
def data(request):
    return gen2_game(request.param)


FLAGS = {243: None, 244: None, 245: None, 249: 'EVENT_FOUGHT_LUGIA', 250: 'EVENT_FOUGHT_HO_OH'}


def postgame(data, dex, whose, balls, money, roaming=False):
    """A Champion training under the collection's training rung with every legendary owned and fought but
    ``dex``, which is missing from the Pokédex or walks back as a delivered return (``whose``).

    The bag holds ``balls`` and ``money``. With ``roaming`` a beast still roams and is wanted."""
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(data)
    policy.person = lambda snapshot, key, label, map_name, script: Goal(key, label, map_name, 0, 0)
    policy.goal = Goal('collection_train', 'Train the partner', 'SILVER_CAVE_ROOM_1', 9, 31)
    policy.collection['phase'] = 'training'
    owned = {243, 244, 245, 249, 250, 251}
    if whose == 'missing':
        owned.discard(dex)
    else:
        policy.returned = {dex}
    roamers = ()
    if roaming:
        owned.discard(244)
        roamers = ({'species': 244, 'level': 40, 'map': data.map_ids['ROUTE_36']},)
    flags = {'EVENT_GOT_MASTER_BALL_FROM_ELM', 'EVENT_RELEASED_THE_BEASTS', 'EVENT_FOUGHT_SUICUNE',
             'EVENT_RED_IN_MT_SILVER'}
    flags |= {flag for number, flag in FLAGS.items() if flag and number != dex}
    wings = ((data.items['RAINBOW_WING'], 1), (data.items['SILVER_WING'], 1))
    snapshot = SimpleNamespace(map=data.map_ids['ECRUTEAK_CITY'], x=1, y=1, items=wings, party=(), stored=(),
                               owned=owned, roamers=roamers, pockets={'balls': list(balls), 'items': wings},
                               money=money, can_catch=True, badges=65535, hall_of_fame_count=1,
                               event=lambda name: name in flags)
    return policy, snapshot


def trip(goal, key):
    """Whether ``goal`` is the trip ``key`` or one of its setup steps (policy/state.py Goal.trip)."""
    return goal is not None and (goal.key == key or goal.trip is not None and goal.trip.key == key)


def going(goal, key):
    """Whether ``goal`` is the trip ``key`` or a setup step past its ball buy."""
    return trip(goal, key) and goal.key != BUY


def rows(policy, snapshot):
    from pokesim.gen2.ledger import supplies
    return [row[0] for row in supplies(policy, snapshot)]


def sells(data, goal, item):
    """Whether a clerk on ``goal``'s map sells ``item``."""
    return any(item in shop['items'] for shop in data.maps[data.map_ids[goal.map_name]]['shops'])


TRIPS = {249: 'legend_lugia', 250: 'legend_ho_oh'}
BUY = 'collection_static_balls'


@pytest.fixture(scope='module')
def crystal():
    return gen2_game('crystal')


def test_each_rung_asks_the_quest_with_its_own_pokedex(crystal):
    """In Crystal a walking return of Suicune clears its fought flag, so its rung goes back to the Tin Tower,
    while the legends rung owns Suicune and goes on to Lugia, whose trip starts with its balls."""
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import legends, trip_due
    great, ultra = crystal.items['GREAT_BALL'], crystal.items['ULTRA_BALL']
    policy, snapshot = postgame(crystal, 249, 'missing', [(great, 20), (ultra, 3)], 50000)
    policy.returned = {245}
    passage = 'EVENT_KOJI_ALLOWS_YOU_PASSAGE_TO_TIN_TOWER'
    snapshot.event = lambda name, event=snapshot.event: name == passage or name != 'EVENT_FOUGHT_SUICUNE' and event(name)
    assert trip(legends(policy, snapshot, Goal, returned={245}), 'legend_suicune')
    step = legends(policy, snapshot, Goal)
    assert step.key == BUY and step.trip.key == TRIPS[249]
    assert trip_due(policy, snapshot)


def test_only_the_trips_own_step_holds_it_back_for_balls():
    """ball_ready holds a trip back in one place, static_trip, which then returns the buy (quests.ball_buy), so no
    trip waits for balls without the step that starts their buy. static_quest sends each trip in TRIPS through
    it."""
    from pokesim.gen2 import quests
    tree = ast.parse(inspect.getsource(quests))
    callers = {function.name for function in ast.walk(tree) if isinstance(function, ast.FunctionDef)
               and any(isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'ball_ready'
                       for call in ast.walk(function))}
    assert callers == {'static_trip'}
    quest = ast.parse(inspect.getsource(quests.static_quest))
    species = {call.args[2].value for call in ast.walk(quest)
               if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'static_trip'}
    assert species == set(TRIPS)


@pytest.mark.parametrize('whose', ['missing', 'returned'])
@pytest.mark.parametrize('why', ['stock', 'ball'])
@pytest.mark.parametrize('dex', sorted(TRIPS))
def test_every_trip_short_of_balls_buys_them_first_then_goes(data, dex, why, whose):
    """A trip ball_ready holds back starts with the buy that ends the wait, and once that is in the bag the trip
    goes. It waits for a full Ultra Ball stock it can afford (stock), or for any ball but the Master Ball, which
    a roaming beast keeps, and then the best ball the money covers is bought (ball). A missing legendary and a
    delivered return with no copy held alike."""
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import ULTRA_STOCK, ball_ready, legends, trip_balls
    master, great, ultra = (data.items[name] for name in ('MASTER_BALL', 'GREAT_BALL', 'ULTRA_BALL'))
    returned = {dex} if whose == 'returned' else frozenset()
    if why == 'stock':
        policy, snapshot = postgame(data, dex, whose, [(great, 20), (ultra, 3)], 50000)
        bought, stocked = (ultra, ULTRA_STOCK - 3), [(great, 20), (ultra, ULTRA_STOCK)]
    else:
        # Money for two Ultra Balls and no full stock.
        policy, snapshot = postgame(data, dex, whose, [(master, 1)], 3000, roaming=True)
        bought, stocked = (ultra, 2), [(master, 1), (ultra, 2)]
    assert not ball_ready(policy, snapshot)
    step = legends(policy, snapshot, Goal, returned=returned)
    assert step.key == BUY and step.trip.key == TRIPS[dex] and sells(data, step, bought[0])
    assert trip_balls(policy, snapshot)[0] == bought[0]
    snapshot.pockets['balls'] = stocked
    snapshot.money -= bought[1] * data.item_attributes[bought[0]]['price']
    assert ball_ready(policy, snapshot)
    assert going(legends(policy, snapshot, Goal, returned=returned), TRIPS[dex])


@pytest.mark.parametrize('whose', ['missing', 'returned'])
def test_a_trip_never_walks_in_with_no_ball_to_throw(data, whose):
    """With no ball at all and no roaming beast, ball_ready held nothing back, so the trip walked in with nothing
    to throw. Now it starts with the buy, and with no money for a ball no trip is offered."""
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import ULTRA_STOCK, ball_ready, legends, trip_balls
    ultra = data.items['ULTRA_BALL']
    returned = {249} if whose == 'returned' else frozenset()
    policy, snapshot = postgame(data, 249, whose, [], 50000)
    assert not ball_ready(policy, snapshot)
    step = legends(policy, snapshot, Goal, returned=returned)
    assert step.key == BUY and step.trip.key == 'legend_lugia'
    assert trip_balls(policy, snapshot)[0] == ultra
    snapshot.money = 0
    assert trip_balls(policy, snapshot) == []
    assert not trip(legends(policy, snapshot, Goal, returned=returned), 'legend_lugia')


def test_the_shop_row_for_a_legendary_is_the_one_before_the_buy_step(data):
    """A legendary missing from the Pokédex keeps its Ultra Ball row under any goal (ledger.supplies,
    quests.static_wanted). A delivered return has none: its trip's first step opens the row while it is the work."""
    great, ultra = data.items['GREAT_BALL'], data.items['ULTRA_BALL']
    policy, snapshot = postgame(data, 249, 'missing', [(great, 20), (ultra, 3)], 50000)
    assert 'ultras' in rows(policy, snapshot)
    policy, snapshot = postgame(data, 249, 'returned', [(great, 20), (ultra, 3)], 50000)
    assert 'ultras' not in rows(policy, snapshot)


@pytest.mark.parametrize('gate', ['gift_master_ball', 'rock_smash', 'pewter_wing'])
def test_no_ball_is_bought_or_kept_for_a_trip_before_the_quest_reaches_it(data, gate):
    """The buy step and the reserve read one answer (quests.static_gate). While the quest still has a step to take
    before the trip, that step is offered, not the buy, and no Ultra Ball is kept."""
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import legends, reserved_ultras, trip_due
    great, ultra = data.items['GREAT_BALL'], data.items['ULTRA_BALL']
    policy, snapshot = postgame(data, 249, 'missing', [(great, 20), (ultra, 3)], 50000)
    assert legends(policy, snapshot, Goal).key == BUY and trip_due(policy, snapshot)
    if gate == 'pewter_wing':
        snapshot.items = ()
    else:
        flag = {'gift_master_ball': 'EVENT_GOT_MASTER_BALL_FROM_ELM', 'rock_smash': 'EVENT_RELEASED_THE_BEASTS'}[gate]
        snapshot.event = lambda name, event=snapshot.event: name != flag and event(name)
    assert legends(policy, snapshot, Goal).key == gate
    assert not trip_due(policy, snapshot) and reserved_ultras(policy, snapshot) == 0
