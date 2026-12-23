"""Teach first: a copy whose attacks hold too few uses between heals learns one more before it trains
(docs/design/finished-adventures.md, section 3.1)."""
import random
from dataclasses import asdict, replace
from unittest.mock import Mock

from pokesim import tm_shop
from pokesim.battle_power import moveset_score
from pokesim.planning.arbiter import Candidate, Tier
from pokesim.policies.collection import Collection, can_train
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.strategy_data import ITEMS, MAPS, MOVES, WORLD
from pokesim.trade.preferences import identity
from shortcut_fakes import PRESS, Recorder
from test_battle_power import live, partner
from test_level100_priority import individual, postgame
from test_tm_shop import shopper

CLEFABLE, DITTO = 142, 76
DOUBLE_SLAP, SING, MINIMIZE, METRONOME = 3, 47, 107, 118
STRENGTH = ITEMS['HM04']
# TM10 Double-Edge and TM11 BubbleBeam cost ₽10,000, TM03 Swords Dance ₽25,000, TM13 Ice Beam ₽50,000.
MOVES_TABLE = {210: 38, 211: 61, 203: 14, 213: 58}
ALL = {CLEFABLE: frozenset(MOVES_TABLE), DITTO: frozenset()}
# Swords Dance does not attack, so no counter TM can make this Clefable train.
NO_ATTACK = {CLEFABLE: frozenset({203}), DITTO: frozenset()}


def clefable(moves=(DOUBLE_SLAP, SING, MINIMIZE, METRONOME)):
    return live(partner('CLEFABLE', level=60, moves=list(moves)))


def taught(mon, slot, move):
    moves = list(mon.moves)
    moves[slot] = move
    return moveset_score(mon, tuple(moves))


def test_the_counter_tm_the_purse_covers_with_the_best_moveset_goes_into_the_least_useful_slot():
    mon = clefable()
    assert not can_train({'moves': mon.moves})
    item, slot = tm_shop.teach_first(mon, shopper(party=(mon,)), MOVES_TABLE, ALL)
    # Only a non-attacking move is replaced, the one whose loss costs the moveset least.
    others = (1, 2, 3)
    assert slot in others and mon.moves[slot] != DOUBLE_SLAP
    without = {i: moveset_score(mon, tuple(0 if j == i else m for j, m in enumerate(mon.moves))) for i in others}
    assert without[slot] == max(without.values())
    # Swords Dance adds no attack, so it does not qualify.
    qualifying = (210, 211, 213)
    assert item in qualifying
    assert taught(mon, slot, MOVES_TABLE[item]) == max(taught(mon, slot, MOVES_TABLE[i]) for i in qualifying)
    # A TM already in the bag costs nothing, so it is taught even when the purse is empty.
    bag = shopper(party=(mon,), money=0, items=((211, 1),))
    assert tm_shop.teach_first(mon, bag, MOVES_TABLE, ALL) == (211, slot)


def test_the_copy_waits_for_the_purse_rather_than_take_an_hm():
    mon = clefable()
    # A ₽10,000 TM needs ₽30,000 with the shop's reserve.
    short = shopper(party=(mon,), money=29999, items=((STRENGTH, 1),))
    assert tm_shop.teach_first(mon, short, MOVES_TABLE, ALL) == 'wait'
    covered = replace(short, money=30000)
    assert tm_shop.teach_first(mon, covered, MOVES_TABLE, ALL)[0] in (210, 211)


def full_bag(items=()):
    """A bag of PURCHASE_BAG_LIMIT kinds: ``items``, then ordinary items that teach nothing."""
    filler = tuple((item, 1) for item in range(1, 60) if item not in dict(items))
    return (*items, *filler[:tm_shop.PURCHASE_BAG_LIMIT - len(items)])


def test_a_full_bag_is_no_wait_since_nothing_is_sure_to_empty_it():
    mon = clefable()
    # The purse covers any TM, but the bag has no room to buy one.
    full = shopper(party=(mon,), items=full_bag())
    assert tm_shop.teach_first(mon, full, MOVES_TABLE, ALL) is None
    # An owned HM is taught instead, as when no counter TM qualifies.
    held = shopper(party=(mon,), items=full_bag(((STRENGTH, 1),)))
    assert tm_shop.teach_first(mon, held, MOVES_TABLE, ALL)[0] == STRENGTH
    # A TM the full bag already holds is still taught.
    owned = shopper(party=(mon,), items=full_bag(((211, 1),)))
    assert tm_shop.teach_first(mon, owned, MOVES_TABLE, ALL)[0] == 211


def test_an_owned_hm_is_taught_only_when_no_counter_tm_qualifies():
    mon = clefable()
    owned = shopper(party=(mon,), money=0, items=((STRENGTH, 1),))
    item, slot = tm_shop.teach_first(mon, owned, MOVES_TABLE, NO_ATTACK)
    assert item == STRENGTH and mon.moves[slot] != DOUBLE_SLAP
    assert tm_shop.teach_first(mon, replace(owned, items=()), MOVES_TABLE, NO_ATTACK) is None


def test_an_attacking_or_hm_move_is_never_replaced():
    # Every slot attacks except Flash, an HM move, so nothing can make room.
    mon = clefable((63, 126, 59, 148))
    assert not can_train({'moves': mon.moves})
    assert tm_shop.teach_first(mon, shopper(party=(mon,)), MOVES_TABLE, ALL) is None


def test_ditto_learns_no_machine():
    ditto = live(partner('DITTO', level=60, moves=[144, 0, 0, 0]))
    bag = shopper(party=(ditto,), items=tuple((ITEMS[f'HM0{n}'], 1) for n in range(1, 6)))
    assert tm_shop.teach_first(ditto, bag, MOVES_TABLE, ALL) is None


def drawn(snapshot, machines, demand=()):
    """The arbiter's options and the projects by key that the collection draws for ``snapshot``."""
    c = Collection()
    c.peer_demand = dict(demand)
    c.tm_moves, c.tm_compatible = machines
    c.quality_searches = {str(mon.species): 3 for mon in snapshot.party}
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    c.observe(snapshot)
    c.director.select = Mock(wraps=c.director.select)
    c.choose(snapshot, nav, random.Random(4), Goal('collect_plan', 'Plan', 'Plan'))
    return c.director.select.call_args.args


def offered(snapshot, machines=(MOVES_TABLE, ALL), demand=()):
    """The train projects the collection offers for ``snapshot`` with these TM tables."""
    options, projects = drawn(snapshot, machines, demand)
    return [projects[option.key] for option in options if projects[option.key]['method'] == 'train']


def chansey(trainer=1, dvs=(15, 1, 3, 5, 7)):
    # Double Slap, 10 uses, is this Chansey's only attack (test_level100_priority.py).
    return replace(individual(53, trainer), moves=(39, 135, 3, 107), pp=(30, 10, 10, 20), dvs=dvs,
                   stat_exp=(0,) * 5)


def test_the_collection_trains_a_blocked_copy_only_when_a_machine_lets_it():
    blocked = chansey()
    chansey_moves = {210: 38}
    compatible = {blocked.species: frozenset({210})}
    assert [p['initial_level'] for p in offered(postgame(party=(blocked,)), (chansey_moves, compatible))] == [53]
    # The purse cannot cover the TM yet, so the copy waits.
    assert not offered(replace(postgame(party=(blocked,)), money=29999), (chansey_moves, compatible))
    # With no machine at all it is not trained.
    assert not offered(postgame(party=(blocked,)), ({}, {}))


def test_a_stronger_copy_that_cannot_train_does_not_shut_out_a_weaker_one():
    strong = chansey(trainer=2, dvs=(15, 15, 15, 15, 15))
    weak = replace(chansey(), moves=(34, 3), pp=(15, 10))
    # A linked adventure lacks a Chansey, so the weaker copy is worth its levels too.
    lacks = {113: 1}
    trained = offered(postgame(party=(strong, weak)), ({}, {}), lacks)
    assert [p['trainee_key'] for p in trained] == [identity(asdict(weak))]
    # A copy waiting for the purse still counts, since it trains once the purse covers its TM.
    waiting = offered(replace(postgame(party=(strong, weak)), money=29999),
                      ({210: 38}, {strong.species: frozenset({210})}), lacks)
    assert not waiting
    # A full bag is not sure to empty, so a copy that needs a TM bought does not wait on it.
    full = offered(replace(postgame(party=(strong, weak)), items=full_bag()),
                   ({210: 38}, {strong.species: frozenset({210})}), lacks)
    assert [p['trainee_key'] for p in full] == [identity(asdict(weak))]


def rematch_tier(snapshot, machines):
    options, projects = drawn(snapshot, machines)
    return next((option.tier for option in options if projects[option.key]['method'] == 'rematch'), None)


def test_a_copy_waiting_for_a_tm_keeps_the_rematch_worth_its_prize():
    # ₽29,999 covers the ball reserve, so funds are not short, but not a ₽10,000 TM with the reserve.
    blocked = chansey()
    s = replace(postgame(party=(blocked,)), money=29999)
    assert rematch_tier(s, ({210: 38}, {blocked.species: frozenset({210})})) == Tier.UPKEEP
    assert rematch_tier(s, ({}, {})) != Tier.UPKEEP


def policy_with(snapshot, machines):
    """A policy training the first party member ten levels, as tm_shop's project_pick sets one up."""
    policy = StrategicPolicy(1)
    policy.tm_moves, policy.tm_compatible = machines
    key, trainee = 'train:a:70', snapshot.party[0]
    pick = Candidate(key, Tier.UPGRADE, 0.5, 10 ** 6, goal='collection training')
    policy.collection.project = {'method': 'train', 'key': key, 'parent': trainee.species,
                                 'family': [trainee.species], 'target_level': 70}
    policy.collection.weighed = (key, pick, {key: pick})
    return policy


def test_the_policy_buys_then_teaches_the_tm_into_the_chosen_slot():
    mon = clefable()
    s = shopper(party=(mon,), map=MAPS['CELADON_CITY'])
    item, slot = tm_shop.teach_first(mon, s, MOVES_TABLE, ALL)
    # The training pick is worth more than any ordinary TM, and the trip serves it, so it still goes.
    policy = policy_with(s, (MOVES_TABLE, ALL))
    goal = Goal('collect_train', 'Train', 'Train a partner')
    trip, action = policy._tm_development(s, goal, False)
    assert trip.key == 'buy_tm' and action is None and policy.tm_plan['item'] == item
    assert tm_shop.valid_plan(s, policy.tm_plan, MOVES_TABLE, ALL)
    recorder = Recorder.on(policy)
    held = replace(s, items=((item, 1),), money=s.money - tm_shop.PRICES[item])
    teach, action = policy._tm_development(held, goal, False)
    assert teach.key == 'teach_tm' and action[0] == PRESS
    assert (recorder.last.kind, recorder.last.item, recorder.last.target, recorder.last.forget_move) == (
        'use_item', item, 0, slot)


def test_the_policy_teaches_an_owned_hm_only_when_no_tm_qualifies_and_never_while_waiting():
    mon = clefable()
    s = shopper(party=(mon,), map=MAPS['CELADON_CITY'], money=0, items=((STRENGTH, 1),))
    _, slot = tm_shop.teach_first(mon, s, MOVES_TABLE, NO_ATTACK)
    policy = policy_with(s, (MOVES_TABLE, NO_ATTACK))
    recorder = Recorder.on(policy)
    goal = Goal('collect_train', 'Train', 'Train a partner')
    teach, action = policy._tm_development(s, goal, False)
    assert teach.key == 'teach_tm' and action[0] == PRESS
    assert (recorder.last.item, recorder.last.forget_move) == (STRENGTH, slot)
    # With a qualifying TM the purse cannot cover, the HM stays in the bag.
    waiting = policy_with(s, (MOVES_TABLE, ALL))
    recorder = Recorder.on(waiting)
    assert waiting._tm_development(s, goal, False) == (goal, None)
    assert recorder.last is None
    assert MOVES[MOVES_TABLE[210]]['pp'] + MOVES[DOUBLE_SLAP]['pp'] >= 20


def test_a_tm_the_trainee_needs_waits_out_its_stand_down_like_any_purchase():
    """Every purchase waits out its item's backoff, the TM a trainee needs included, with or without a load
    that brings its trip back."""
    import json
    mon = clefable()
    s = shopper(party=(mon,), map=MAPS['CELADON_CITY'])
    item, _ = tm_shop.teach_first(mon, s, MOVES_TABLE, ALL)
    goal, key = Goal('collect_train', 'Train', 'Train a partner'), f'tm:{item}'
    later = replace(s, frame=s.frame + 5000)
    # Standing down before any trip.
    idle = policy_with(s, (MOVES_TABLE, ALL))
    idle.collection.director.monitor.stand_down(key, idle.clock)
    idle._tm_development(later, goal, False)
    assert (idle.tm_plan or {}).get('item') != item
    # A save from before the trip stood down, then a load.
    policy = policy_with(s, (MOVES_TABLE, ALL))
    trip, _ = policy._tm_development(s, goal, False)
    assert trip.key == 'buy_tm' and policy.tm_plan['item'] == item
    saved, monitor = json.loads(json.dumps(policy.state_dict())), policy.collection.director.monitor
    monitor.stand_down(key, policy.clock)
    policy.load_state_dict(saved)
    policy._tm_development(later, goal, False)
    assert monitor.standing_down(key, policy.clock) and (policy.tm_plan or {}).get('item') != item
