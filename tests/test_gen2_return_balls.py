"""A legendary trip that waits for a ball stock has a shop offer that buys that stock."""
import ast
import inspect
import os
from types import SimpleNamespace

import pytest

from pokesim.gen2.data import GameData


@pytest.fixture(scope='module', params=['gold', 'silver'])
def data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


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
    snapshot = SimpleNamespace(map=data.map_ids['ECRUTEAK_CITY'], x=1, y=1, items=wings, party=[], stored=[],
                               owned=owned, roamers=roamers, pockets={'balls': list(balls), 'items': wings},
                               money=money, can_catch=True, badges=65535, hall_of_fame_count=1,
                               event=lambda name: name in flags)
    return policy, snapshot


def trip(goal, key):
    """Whether ``goal`` is the trip ``key`` or one of its setup steps (policy/state.py Goal.trip)."""
    return goal is not None and (goal.key == key or goal.trip is not None and goal.trip.key == key)


def rows(policy, snapshot):
    from pokesim.gen2.ledger import supplies
    return [row[0] for row in supplies(policy, snapshot)]


TRIPS = {249: 'legend_lugia', 250: 'legend_ho_oh'}


def test_a_delivered_return_that_waits_for_its_ultra_balls_has_them_bought(data):
    """The Silver autosave: a delivered Lugia return, a pocket of Great Balls with fewer than ten Ultra Balls and
    money for the rest. The trip waits for the stock (quests.ball_ready) while the shop buys it only for the
    legends or returned rung or a legendary missing from the Pokédex (ledger.supplies), so neither moves."""
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import ULTRA_STOCK, ball_ready, legends, ultra_shortfall
    great, ultra = data.items['GREAT_BALL'], data.items['ULTRA_BALL']
    policy, snapshot = postgame(data, 249, 'returned', [(great, 20), (ultra, 3)], 50000)
    # The return's own trip waits for a stock the money can buy.
    assert not ball_ready(policy, snapshot) and not ultra_shortfall(policy, snapshot)
    assert not trip(legends(policy, snapshot, Goal, returned={249}), 'legend_lugia')
    # So the shop buys it, though the return's rung is not the one this decision picked.
    assert 'ultras' in rows(policy, snapshot)
    # With the stock in the bag, the trip is offered.
    snapshot.pockets['balls'] = [(great, 20), (ultra, ULTRA_STOCK)]
    assert ball_ready(policy, snapshot)
    assert trip(legends(policy, snapshot, Goal, returned={249}), 'legend_lugia')


@pytest.fixture(scope='module')
def crystal():
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, 'crystal')


def test_each_rung_asks_the_quest_with_its_own_pokedex(crystal):
    """In Crystal a walking return of Suicune clears its fought flag, so its rung goes back to the Tin Tower,
    while the legends rung owns Suicune and waits for Lugia's balls. The shop asks the quest as each rung does
    (collection.journey), so that wait still has its row."""
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import ball_wait, legends
    great, ultra = crystal.items['GREAT_BALL'], crystal.items['ULTRA_BALL']
    policy, snapshot = postgame(crystal, 249, 'missing', [(great, 20), (ultra, 3)], 50000)
    policy.returned = {245}
    passage = 'EVENT_KOJI_ALLOWS_YOU_PASSAGE_TO_TIN_TOWER'
    snapshot.event = lambda name, event=snapshot.event: name == passage or name != 'EVENT_FOUGHT_SUICUNE' and event(name)
    assert trip(legends(policy, snapshot, Goal, returned={245}), 'legend_suicune')
    assert not trip(legends(policy, snapshot, Goal), TRIPS[249])
    assert ball_wait(policy, snapshot) == 'ultras'


def test_every_trip_legends_holds_back_for_balls_is_listed_here():
    """Each ball_ready wait in legends() (its static quest, quests.static_quest) guards one trip, named by the
    Pokédex number tested beside it. A new wait must join TRIPS, so the test below drives it."""
    from pokesim.gen2 import quests
    tree = ast.parse(inspect.getsource(quests.static_quest))
    guarded = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        calls = {call.func.id for call in ast.walk(node.test)
                 if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)}
        if 'ball_ready' not in calls:
            continue
        dexes = {compare.left.value for compare in ast.walk(node.test)
                 if isinstance(compare, ast.Compare) and isinstance(compare.left, ast.Constant)
                 and isinstance(compare.ops[0], (ast.In, ast.NotIn))}
        assert len(dexes) == 1, ast.unparse(node.test)
        guarded |= dexes
    assert guarded == set(TRIPS)


@pytest.mark.parametrize('whose', ['missing', 'returned'])
@pytest.mark.parametrize('why', ['stock', 'ball'])
@pytest.mark.parametrize('dex', sorted(TRIPS))
def test_every_ball_wait_in_legends_has_an_offer_that_ends_it(data, dex, why, whose):
    """A trip legends() holds back for balls alone has a shop row that buys what it waits for, and once that is
    in the bag the trip is offered. It waits for a full Ultra Ball stock it can afford (stock), or for any ball
    but the Master Ball, which a roaming beast keeps (ball). A missing legendary and a delivered return alike."""
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import ULTRA_STOCK, ball_ready, legends
    master, great, ultra = (data.items[name] for name in ('MASTER_BALL', 'GREAT_BALL', 'ULTRA_BALL'))
    returned = {dex} if whose == 'returned' else frozenset()
    if why == 'stock':
        policy, snapshot = postgame(data, dex, whose, [(great, 20), (ultra, 3)], 50000)
        wanted, stocked = 'ultras', [(great, 20), (ultra, ULTRA_STOCK)]
    else:
        # Too little money for an Ultra Ball stock, so only the missing ball holds the trip back.
        policy, snapshot = postgame(data, dex, whose, [(master, 1)], 3000, roaming=True)
        wanted, stocked = 'balls', [(master, 1), (great, 10)]
    assert not ball_ready(policy, snapshot)
    assert not trip(legends(policy, snapshot, Goal, returned=returned), TRIPS[dex])
    assert wanted in rows(policy, snapshot)
    snapshot.pockets['balls'] = stocked
    assert ball_ready(policy, snapshot)
    assert trip(legends(policy, snapshot, Goal, returned=returned), TRIPS[dex])


@pytest.mark.parametrize('gate', ['gift_master_ball', 'rock_smash', 'pewter_wing', 'red'])
def test_the_shop_buys_for_a_trip_only_once_the_quest_waits_for_it(data, gate):
    """The shop and the quest read one answer (quests.static_gate). While the quest still has a step to take
    before the trip, the shop buys nothing for the trip, and once every step is passed the wait has its row.
    Before Red is beaten the collection ladder, and so the quest, does not run at all (kanto.red_beaten)."""
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import ball_wait, legends
    great, ultra = data.items['GREAT_BALL'], data.items['ULTRA_BALL']
    policy, snapshot = postgame(data, 249, 'missing', [(great, 20), (ultra, 3)], 50000)
    assert ball_wait(policy, snapshot) == 'ultras'
    if gate == 'pewter_wing':
        snapshot.items = ()
    else:
        flag = {'gift_master_ball': 'EVENT_GOT_MASTER_BALL_FROM_ELM', 'rock_smash': 'EVENT_RELEASED_THE_BEASTS',
                'red': 'EVENT_RED_IN_MT_SILVER'}[gate]
        snapshot.event = lambda name, event=snapshot.event: name != flag and event(name)
    if gate != 'red':
        assert legends(policy, snapshot, Goal).key == gate
    assert ball_wait(policy, snapshot) is None
