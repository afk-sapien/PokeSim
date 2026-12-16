"""A due Lugia or Ho-Oh trip keeps its Ultra Ball stock from ordinary catches (quests.reserved_ultras), and a hunt
left with only those balls has none to throw."""
from types import SimpleNamespace

import pytest

from tests.test_gen2_return_balls import crystal, data, postgame, rows, trip  # noqa: F401


def battle(snapshot, species, shiny=False, contest=False):
    """``snapshot`` in a wild battle with ``species``."""
    snapshot.in_battle, snapshot.enemy_species = 1, species
    snapshot.enemy_shiny, snapshot.bug_contest = shiny, contest
    return snapshot


def test_a_hunt_left_with_only_the_trips_ultra_balls_stands_down_and_the_shop_restocks(data):
    """A Silver run hunted Shellder and Seel copies with 20 Ultra Balls first while 40 Poké Balls stayed in the
    pack. Its Lugia trip then waited for the Ultra Ball stock and came 30 minutes later, after a League run for
    money. The stock a due trip waits for is not a hunt ball: with only those left no hunt starts
    (postgame.hunting), one under way ends (kinds.Activity.done), the battle has no ball for an ordinary catch
    (battle.ball_labels, ledger.spare_throw) and the shop's ball row buys the hunt its own (ledger.supplies)."""
    from pokesim.gen2 import kinds, ledger, postgame as pg
    from pokesim.gen2.quests import ULTRA_STOCK, ball_ready, reserved_ultras, trip_due
    ultra = data.items['ULTRA_BALL']
    policy, snapshot = postgame(data, 249, 'missing', [(ultra, ULTRA_STOCK)], 50000)
    assert trip_due(policy, snapshot) and ball_ready(policy, snapshot)
    assert reserved_ultras(policy, snapshot) == ULTRA_STOCK
    assert ledger.hunt_balls(policy, snapshot) == 0
    assert not pg.hunting(policy, snapshot)
    assert kinds.activity({'kind': 'search'}).done(policy, snapshot, {}, None)
    assert 'balls' in rows(policy, snapshot)
    battle(snapshot, 98)
    assert 'ULTRA BALL' not in policy.ball_labels(snapshot)
    # Without money to buy a floor back the spare throw rule refuses too. The trip's own stock is still no
    # reason for a League run before the trip: once it is over they are hunt balls again.
    snapshot.money = 0
    assert not ledger.spare_throw(policy, snapshot, 98)
    assert ledger.funding_short(policy, snapshot) is None
    # Ultra Balls past the stock are hunt balls.
    snapshot.money = 50000
    snapshot.pockets['balls'] = [(ultra, ULTRA_STOCK + 5)]
    assert ledger.hunt_balls(policy, snapshot) == 5 and pg.hunting(policy, snapshot)
    assert 'ULTRA BALL' in policy.ball_labels(snapshot)


def test_a_trip_past_a_rock_no_one_can_smash_keeps_its_ultra_balls_before_the_stand_down_lands(data, monkeypatch):
    """The Silver run's beasts were still behind the Burned Tower rock and no one could smash it. static_quest
    stands the rock down and goes on to Lugia, but that stand-down is a write of the legends rung's build, which
    lands only when the rung's writes do (collection.draft). Until it landed the shop and the battle read no
    trip, and the Shellder hunt threw the trip's Ultra Balls. static_due passes the rock as the quest does."""
    from pokesim.gen2 import ledger, quests
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import standing_down
    great, ultra = data.items['GREAT_BALL'], data.items['ULTRA_BALL']
    policy, snapshot = postgame(data, 249, 'missing', [(great, 20), (ultra, 3)], 50000)
    snapshot.event = lambda name, event=snapshot.event: (name == 'EVENT_GOT_TM08_ROCK_SMASH'
                                                          or name != 'EVENT_RELEASED_THE_BEASTS' and event(name))
    monkeypatch.setattr(quests, 'rock_smash_task', lambda policy, snapshot: None)
    assert quests.static_gate(policy, snapshot, snapshot.owned) == 'no_rock_smash'
    assert not standing_down(policy, quests.RELEASE_ROCK_KEY)
    # The trip waits for its stock, and the shop row a missing legendary keeps buys it.
    assert quests.trip_due(policy, snapshot) and not quests.ball_ready(policy, snapshot)
    assert 'ultras' in rows(policy, snapshot)
    # With the stock in the pack an ordinary catch leaves it.
    snapshot.pockets['balls'] = [(great, 20), (ultra, quests.ULTRA_STOCK)]
    assert quests.reserved_ultras(policy, snapshot) == quests.ULTRA_STOCK and ledger.hunt_balls(policy, snapshot) == 20
    battle(snapshot, 90)
    assert 'ULTRA BALL' not in policy.ball_labels(snapshot)
    # And the quest, which stands the rock down itself, goes on to the trip.
    snapshot.in_battle = 0
    assert trip(quests.legends(policy, snapshot, Goal), 'legend_lugia')


@pytest.mark.parametrize('who', ['shiny', 'one_chance', 'roamer', 'contest'])
def test_a_shiny_a_one_time_encounter_a_roamer_and_a_contest_catch_keep_every_ball(data, who):
    """Only an ordinary catch leaves the trip's Ultra Balls. A shiny, a one-time encounter (ledger.ONE_CHANCE),
    a roaming beast and a contest catch may throw them (ledger.keeps_every_ball). With no money the battle's
    ball list and the ball floor ask the same predicate, so both let it throw."""
    from pokesim.gen2 import ledger
    from pokesim.gen2.quests import ULTRA_STOCK, reserved_ultras
    ultra = data.items['ULTRA_BALL']
    policy, snapshot = postgame(data, 249, 'missing', [(ultra, ULTRA_STOCK)], 0)
    assert reserved_ultras(policy, snapshot) == ULTRA_STOCK
    species = {'shiny': 98, 'one_chance': 143, 'roamer': 243, 'contest': 123}[who]
    battle(snapshot, species, shiny=who == 'shiny', contest=who == 'contest')
    assert ledger.keeps_every_ball(policy, snapshot, species)
    assert 'ULTRA BALL' in policy.ball_labels(snapshot)
    assert ledger.spare_throw(policy, snapshot, species)
    # An ordinary species in the same pack is held to the floor by both.
    battle(snapshot, 98)
    assert not ledger.keeps_every_ball(policy, snapshot, 98)
    assert 'ULTRA BALL' not in policy.ball_labels(snapshot) and not ledger.spare_throw(policy, snapshot, 98)


@pytest.mark.parametrize('whose, why', [('missing', 'rung'), ('missing', 'setup'), ('missing', 'route'),
                                        ('returned', 'rung'), ('returned', 'setup')])
def test_a_due_trip_the_ladder_passes_over_keeps_no_ultra_ball(data, whose, why):
    """A due trip the ladder cannot offer now keeps no stock, or a pack of only those Ultra Balls and no money
    left the hunt no ball and no League run (ledger.funding_short counts them back). Rungs.offer passes the trip
    over while the watchdog stands its rung down (rung), while its setups stand down (setup) and while its walk
    waits after no route (route), so reserved_ultras releases the stock for as long (quests.trip_waits)."""
    from pokesim.gen2 import ledger, postgame as pg
    from pokesim.gen2.quests import ULTRA_STOCK, reserved_ultras, trip_due
    from pokesim.gen2.standdown import rung_key, setup_key, stand_down
    ultra = data.items['ULTRA_BALL']
    policy, snapshot = postgame(data, 249, whose, [(ultra, ULTRA_STOCK)], 0)
    rung = 'legends' if whose == 'missing' else 'returned'
    assert trip_due(policy, snapshot) and reserved_ultras(policy, snapshot) == ULTRA_STOCK
    assert not pg.hunting(policy, snapshot) and ledger.funding_short(policy, snapshot) is None
    if why == 'rung':
        stand_down(policy, rung_key(rung))
    elif why == 'setup':
        stand_down(policy, setup_key(f'{rung}:legend_lugia'))
    else:
        policy.unreachable().record('legend_lugia', 'WHIRL_ISLAND_LUGIA_CHAMBER', [(9, 13)], policy.clock)
    assert not trip_due(policy, snapshot)
    assert reserved_ultras(policy, snapshot) == 0 and ledger.hunt_balls(policy, snapshot) == ULTRA_STOCK
    assert pg.hunting(policy, snapshot)
    battle(snapshot, 98)
    assert 'ULTRA BALL' in policy.ball_labels(snapshot) and ledger.spare_throw(policy, snapshot, 98)


def test_a_stood_down_rung_keeps_the_stock_for_the_other_rungs_due_trip(data):
    """Each trip waits on its own rung: with the returned rung stood down, a Ho-Oh still missing from the
    Pokédex keeps the legends rung's trip due, and its stock with it."""
    from pokesim.gen2.quests import ULTRA_STOCK, reserved_ultras
    from pokesim.gen2.standdown import rung_key, stand_down
    ultra = data.items['ULTRA_BALL']
    policy, snapshot = postgame(data, 250, 'missing', [(ultra, ULTRA_STOCK)], 0)
    policy.returned = {249}
    stand_down(policy, rung_key('returned'))
    assert reserved_ultras(policy, snapshot) == ULTRA_STOCK
    stand_down(policy, rung_key('legends'))
    assert reserved_ultras(policy, snapshot) == 0


@pytest.mark.parametrize('dex', [249, 250])
def test_only_a_return_worth_a_new_entry_reserves_as_a_missing_legendary_does(data, dex):
    """A delivered return with no copy held is the species' copy, a new entry (collection.return_price), so its
    trip keeps its stock as a missing legendary's does. With a copy held it is worth one better roll, and the
    hunts keep every Ultra Ball: on the Silver save that return lost every ballot to training while its trip
    held ten Ultra Balls back."""
    from pokesim.gen2 import ledger
    from pokesim.gen2.quests import ULTRA_STOCK, reserved_ultras, trip_due
    ultra = data.items['ULTRA_BALL']
    policy, snapshot = postgame(data, dex, 'returned', [(ultra, ULTRA_STOCK)], 50000)
    assert dex in snapshot.owned and policy.returned == {dex}
    assert reserved_ultras(policy, snapshot) == ULTRA_STOCK and ledger.hunt_balls(policy, snapshot) == 0
    snapshot.stored = (SimpleNamespace(species=dex, egg=False, dvs=(15, 15, 15, 15, 15), trainer_id=1),)
    assert not trip_due(policy, snapshot)
    assert reserved_ultras(policy, snapshot) == 0 and ledger.hunt_balls(policy, snapshot) == ULTRA_STOCK


@pytest.mark.parametrize('case', ['beast', 'red'])
def test_no_ultra_ball_is_kept_without_a_due_lugia_or_ho_oh_trip(data, case):
    """A roaming beast still wanted does not go through ball_ready, so it keeps no Ultra Ball (beast). Nor does
    Lugia before Red is beaten, when the collection ladder does not run (red)."""
    from pokesim.gen2 import ledger, postgame as pg
    from pokesim.gen2.quests import ULTRA_STOCK, reserved_ultras, trip_due
    ultra = data.items['ULTRA_BALL']
    if case == 'beast':
        policy, snapshot = postgame(data, 244, 'missing', [(ultra, ULTRA_STOCK)], 50000, roaming=True)
    else:
        policy, snapshot = postgame(data, 249, 'missing', [(ultra, ULTRA_STOCK)], 50000)
        snapshot.event = lambda name, event=snapshot.event: name != 'EVENT_RED_IN_MT_SILVER' and event(name)
    assert not trip_due(policy, snapshot) and reserved_ultras(policy, snapshot) == 0
    assert ledger.hunt_balls(policy, snapshot) == ULTRA_STOCK and pg.hunting(policy, snapshot)
    battle(snapshot, 98)
    assert 'ULTRA BALL' in policy.ball_labels(snapshot)


def test_crystals_tin_tower_suicune_keeps_no_ultra_ball(crystal):
    """Crystal's Suicune is met at the Tin Tower without a ball_ready wait, so it keeps no Ultra Ball either."""
    from pokesim.gen2.quests import ULTRA_STOCK, reserved_ultras
    ultra = crystal.items['ULTRA_BALL']
    policy, snapshot = postgame(crystal, 245, 'missing', [(ultra, ULTRA_STOCK)], 50000)
    assert reserved_ultras(policy, snapshot) == 0
