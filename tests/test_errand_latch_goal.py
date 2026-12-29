"""An errand under way stays the goal on the walking, warp, menu and battle steps between overworld decisions."""
import pytest

from pokesim.planning import values
from pokesim.planning.arbiter import Candidate, Tier
from pokesim.runtime.policy import PolicyContext
from pokesim.policies.pickups import Pickups
from pokesim.policies.pipeline import ERRAND_FRAMES, offer
from pokesim.policies.progression import Goal
from pokesim.policies.shopping import ShoppingController
from pokesim.policies.strategic import W_WALK_COUNTER, StrategicPolicy, wait
from pokesim.strategy_data import ITEMS, MAPS
from test_events import snap
from test_strategy import mon

RESTOCK = Goal('restock', 'Restock supplies', 'Buy useful balls and medicine with a cash reserve',
               ((MAPS['LAVENDER_MART'], 2, 5),), 'left', True)


def restocking():
    """A policy whose last decision picked the restock, with the offer it picked, as the step leaves them."""
    policy = StrategicPolicy(7)
    policy.trip.start(RESTOCK, offer('supplies', RESTOCK, Candidate('restock', Tier.PROGRESS, values.SMALL,
                                                                    ERRAND_FRAMES, goal='supplies')))
    return policy


def walk(policy, **changes):
    mem = bytearray(65536)
    mem[W_WALK_COUNTER] = 8
    s = snap(**{**dict(map=MAPS['ROUTE_8'], x=10, y=9, frame=1000, party=(mon(),)), **changes})
    policy.observed_map = s.map
    policy.step(PolicyContext(s, 0, mem))
    return policy.goal


def test_a_walking_step_keeps_the_errand_under_way():
    assert walk(restocking()) is RESTOCK


@pytest.mark.parametrize('place, steers', [('ROUTE_8', False), ('ROUTE_17', True)])
def test_only_the_hill_of_cycling_road_is_steered_in_the_middle_of_a_step(monkeypatch, place, steers):
    # The hill keeps the player moving, so a wait for a finished step would last all the way down.
    policy, asked = restocking(), []
    monkeypatch.setattr(policy, '_overworld', lambda s, mem: asked.append(s.map) or wait())
    walk(policy, map=MAPS[place])
    assert bool(asked) is steers


def test_a_battle_on_the_way_is_decided_under_the_pick_and_keeps_the_errand():
    policy = restocking()
    decided = []
    step = policy._step

    def recorded(ctx):
        actions = step(ctx)
        decided.append(policy.goal)
        return actions
    policy._step = recorded
    assert walk(policy, in_battle=1) is RESTOCK
    assert decided and decided[0].key != 'restock'


def test_without_an_errand_the_walking_step_keeps_the_pick():
    policy = StrategicPolicy(7)
    assert walk(policy).key != 'restock'


TRAIN = Goal('train_partner', 'Give a promising partner some experience', 'Train a partner in nearby grass',
             ((MAPS['ROUTE_8'], 12, 9),))


def training():
    """A policy whose last decision walked a development excursion, as the step leaves it."""
    policy = StrategicPolicy(7)
    policy.detour.excursion = (TRAIN, None, 'development')
    policy.detour.ran = (TRAIN, Goal('story', 'Story', 'Story').to_dict())
    policy.goal = TRAIN
    return policy


def test_a_walking_step_keeps_the_development_excursion_under_way():
    assert walk(training()) is TRAIN
    assert walk(training(), in_battle=1) is TRAIN


def test_a_step_that_ends_before_the_pick_keeps_the_excursion_for_the_steps_after_it():
    # A battle's run away menu steps end before the step picks a goal.
    policy = training()
    policy.settle_until = 2000
    assert walk(policy) is TRAIN
    policy.settle_until = 0
    assert walk(policy) is TRAIN


def test_an_ended_excursion_leaves_the_walking_step_to_the_pick():
    policy = training()
    policy.detour.excursion = None
    assert walk(policy).key != 'train_partner'


def test_a_held_excursion_names_the_goal_it_stands_over_for_the_gate():
    # The ladder gate reseeds on the pick behind the hold (replay/rung.py run_one).
    policy = training()
    assert walk(policy) is TRAIN
    pick = policy.held_pick
    assert pick is not None and pick is policy.pick and pick.key != 'train_partner'
    policy.settle_until = 2000
    assert walk(policy) is TRAIN and policy.pick is None and policy.held_pick is pick
    policy.settle_until = 0
    policy.detour.excursion = None
    assert walk(policy).key != 'train_partner' and policy.held_pick is None
    plain = StrategicPolicy(7)
    walk(plain)
    assert plain.held_pick is None


def bag(count):
    names = ('POTION ANTIDOTE BURN_HEAL ICE_HEAL AWAKENING PARLYZ_HEAL FULL_HEAL REVIVE ESCAPE_ROPE REPEL '
             'FIRE_STONE THUNDER_STONE WATER_STONE LEAF_STONE RARE_CANDY CALCIUM NUGGET CARBOS HP_UP').split()
    return ((ITEMS['POKE_BALL'], 3),) + tuple((ITEMS[name], 1) for name in names[:count - 1])


def plan(s):
    lift = Goal('lift_rocket', 'Take the Lift Key', 'Beat the Rocket who holds the Lift Key')
    return ShoppingController().plan(s, lift, None, requested_goal=lift.key, healing=False, in_league=False,
                                     has_pokedex=True).goal.key


def test_a_dungeon_does_not_start_a_restock_for_a_crowded_bag_or_few_balls():
    hideout = snap(map=MAPS['ROCKET_HIDEOUT_B3F'], money=20000, items=bag(18))
    assert plan(hideout) == 'lift_rocket'
    assert not Pickups.has_space(hideout, ITEMS['MAX_ETHER'])
    assert plan(snap(map=MAPS['ROCKET_HIDEOUT_B3F'], money=20000, items=bag(20))) == 'restock'
    assert plan(snap(map=MAPS['CELADON_CITY'], money=20000, items=bag(18))) == 'restock'
