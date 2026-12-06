"""A trainee that stands tall over the training walk's map holds the Lucky Egg, and the Exp. Share goes to the bag.

The tall trainee leads the walk and wins its battles alone (training.share_lead), so the egg's half again pays it
more than the share. An egg that cannot be moved costs that bonus, never the project, and the share stays on the
trainee until the egg is in hand.
"""
import os
from types import SimpleNamespace

import pytest

from pokesim.gen2.data import GameData
from pokesim.runtime.supervision import REFUSED_SHORTCUT

SITE = 'ROUTE_29'


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


@pytest.fixture(autouse=True)
def walk(monkeypatch):
    """These fakes carry no navigation, so every walk trains at SITE and is taken as reachable."""
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    monkeypatch.setattr(training, 'site', lambda policy, snapshot, project, mon: SITE)
    monkeypatch.setattr(training, 'walk_goal', lambda policy, snapshot, Goal_, label, map_name=SITE: Goal(
        'collection_train', label(), map_name, 5, 5))


def mon(trainer_id, level, held=0, box=None, position=0):
    return SimpleNamespace(egg=False, species=16, name=str(trainer_id), gender='Male', level=level, hp=100,
                           max_hp=100, status=0, moves=(33,), pp=(35,), held_item=held, trainer_id=trainer_id,
                           dvs=(trainer_id, 0, 0, 0), friendship=70, experience=0, box=box, position=position)


def clock():
    return SimpleNamespace(byte=lambda name: 1 if name == 'wTimeOfDay' else 0, memory=None)


def setup(data, party, trainee, stored=(), bag=()):
    """A policy whose training project raises ``party[trainee]`` on the walk at SITE, and the snapshot it reads."""
    from pokesim.gen2 import kinds
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2.training import identity
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.storage_goal = lambda snapshot: Goal('storage', 'PC', 'GOLDENROD_POKECENTER_1F', 1, 1, 'up')
    policy.release_target = lambda snapshot: None
    mon = party[trainee]
    policy.collection['training'] = kinds.project({'identity': identity(mon), 'target': mon.species, 'item': None,
                                                   'species': mon.species, 'terminal': True, 'level_goal': 100})
    rows = list(bag)
    snapshot = SimpleNamespace(party=tuple(party), stored=tuple(stored), items=tuple(rows),
                               pockets={'items': rows, 'balls': []}, daycare=(None, None), egg_ready=False,
                               owned=set(range(1, 252)), money=50000, box_counts=(5,) * 14, active_box=0,
                               map=data.map_ids['GOLDENROD_POKECENTER_1F'], x=1, y=1, can_catch=True,
                               hall_of_fame_count=3, badges=65535, event=lambda name: True)
    return policy, snapshot


def top(data):
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.training import wild_levels
    return wild_levels(Policy(data, seed=1, starter='cyndaquil'))[data.map_ids[SITE]]


def tall(data):
    from pokesim.gen2.training import LEAD_MARGIN
    return top(data) + LEAD_MARGIN


def plan(policy, snapshot):
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import journey
    goal = journey(policy, snapshot, clock(), Goal, terminal=True)
    policy.goal = goal
    return goal


def task(policy, snapshot):
    """What arriving at the planned goal hands the menu, as its kind and fields."""
    from pokesim.gen2.training import arrive
    result = arrive(policy, snapshot)
    menu = policy.menu
    return result, (type(menu).__name__, *[getattr(menu, name) for name in ('item', 'slot') if hasattr(menu, name)])


def test_a_tall_trainee_swaps_its_share_for_the_egg_in_one_give(data):
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(egg, 1)])
    assert plan(policy, snapshot).key == 'collection_equip'
    # Giving the egg hands the share back to the bag, so no menu trip takes the share off first.
    assert task(policy, snapshot) == ('wait', ('Give', egg, 1))
    party[1].held_item = egg
    snapshot.items = ((share, 1),)
    snapshot.pockets['items'] = list(snapshot.items)
    assert plan(policy, snapshot).key == 'collection_train'


def test_below_the_line_the_trainee_keeps_the_share_and_gives_the_egg_back(data):
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data) - 1, held=share, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(egg, 1)])
    # A partner leads below the line and the trainee only holds an item, so only the share pays it.
    assert plan(policy, snapshot).key == 'collection_train'
    # An egg already on it below the line, as after a rewind, goes back for the share.
    party[1].held_item = egg
    snapshot.items = ((share, 1),)
    snapshot.pockets['items'] = list(snapshot.items)
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', share, 1))


def test_a_trainee_that_gave_the_lead_back_keeps_the_share(data):
    from pokesim.gen2.standdown import lead_key, stand_down
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data), held=egg, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(share, 1)])
    assert plan(policy, snapshot).key == 'collection_train'
    # After two faints the partner leads (training.heal_trip), where the egg pays a trainee that only holds it nothing.
    stand_down(policy, lead_key(policy.collection['training']))
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', share, 1))


def test_without_an_egg_the_tall_trainee_keeps_the_share(data):
    share = data.items['EXP_SHARE']
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1)
    assert plan(policy, snapshot).key == 'collection_train'


def test_a_bag_with_no_room_for_the_share_keeps_it_on_the_trainee(data):
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    rows = [(item, 1) for item, attributes in sorted(data.item_attributes.items())
            if attributes['pocket'] == 'ITEM' and item not in (share, egg)]
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(egg, 1)] + rows[:19])
    assert plan(policy, snapshot).key == 'collection_train'


def test_a_boxed_egg_is_fetched_while_the_share_stays_on_the_trainee(data):
    from pokesim.gen2.training import identity
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=egg, box=2, position=4)
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, stored=[holder])
    goal = plan(policy, snapshot)
    assert goal.key == 'collection_train_pc' and policy.collection['share_holder'] == identity(holder)
    # The trip withdraws the holder, and nothing takes the share off the trainee before the egg is in hand.
    assert task(policy, snapshot)[1][0] == 'ChangeBox' and party[1].held_item == share
    # Once the holder is in the party its egg comes off, then goes to the trainee.
    holder.box, holder.position = None, 2
    snapshot.party, snapshot.stored = (*party, holder), ()
    assert plan(policy, snapshot).key == 'collection_take' and policy.collection['take_slot'] == 2
    assert task(policy, snapshot) == ('wait', ('Take', 2))


def test_a_new_tall_trainee_takes_the_egg_from_the_old_one(data):
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(2, tall(data), held=egg, position=1), mon(3, tall(data), held=share, position=2)]
    policy, snapshot = setup(data, party, 2)
    assert plan(policy, snapshot).key == 'collection_take' and policy.collection['take_slot'] == 1


def refuse(policy, snapshot, times):
    """What arriving answers each time the game refuses the planned item task, ``times`` blocks in a row."""
    from pokesim.gen2.training import arrive
    assert arrive(policy, snapshot) == 'wait'
    key = policy.task_key(policy.menu)
    results = []
    for _ in range(times):
        policy.menu = None
        policy.blocked[key] = REFUSED_SHORTCUT.until(policy.clock)
        results.append(arrive(policy, snapshot))
        policy.clock = policy.blocked[key]
    return results


def test_an_egg_the_game_keeps_refusing_costs_the_bonus_never_the_project(data):
    from pokesim.gen2.standdown import egg_key, standing_down, train_key
    from pokesim.gen2.training import identity
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(egg, 1)])
    assert plan(policy, snapshot).key == 'collection_equip'
    project = policy.collection['training']
    # The third refusal in a row sets the egg aside, and the project trains on with the share.
    assert refuse(policy, snapshot, 3) == ['wait', 'wait', 'b']
    assert policy.collection['training'] is not None and standing_down(policy, egg_key(project))
    assert not standing_down(policy, train_key(identity(party[1])))
    assert plan(policy, snapshot).key == 'collection_train' and party[1].held_item == share


def test_an_egg_no_box_can_make_room_for_costs_the_bonus_never_the_project(data):
    from pokesim.gen2.standdown import egg_key, standing_down
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=egg, box=2, position=4)
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)] + [mon(10 + i, 50, position=2 + i) for i in range(4)]
    policy, snapshot = setup(data, party, 1, stored=[holder])
    snapshot.box_counts = (20,) * 14
    assert plan(policy, snapshot).key == 'collection_train_pc'
    project = policy.collection['training']
    assert task(policy, snapshot)[0] == 'b'
    assert policy.collection['training'] is not None and standing_down(policy, egg_key(project))
    assert plan(policy, snapshot).key == 'collection_train' and party[1].held_item == share


def test_a_stalled_egg_fetch_sets_the_egg_aside_not_the_project(data):
    from pokesim.gen2.standdown import egg_key, stalled_objectives, train_key
    from pokesim.gen2.training import identity
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=egg, box=2, position=4)
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, stored=[holder])
    assert plan(policy, snapshot).key == 'collection_train_pc'
    project = policy.collection['training']
    keys = stalled_objectives(policy, snapshot=snapshot)['keys']
    assert egg_key(project) in keys and train_key(identity(party[1])) not in keys
    # A stalled fetch of the share itself still sets the project aside, as before.
    holder.held_item, party[1].held_item = share, 0
    assert plan(policy, snapshot).key == 'collection_train_pc'
    assert train_key(identity(party[1])) in stalled_objectives(policy, snapshot=snapshot)['keys']
