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
    monkeypatch.setattr(training, 'walk_goal', lambda policy, snapshot, Goal_, label, map_name=SITE, choice=None: Goal(
        'collection_train', label(), map_name, 5, 5))


def mon(trainer_id, level, held=0, box=None, position=0):
    return SimpleNamespace(egg=False, species=16, name=str(trainer_id), gender='Male', level=level, hp=100,
                           max_hp=100, status=0, moves=(33,), pp=(35,), held_item=held, trainer_id=trainer_id,
                           dvs=(trainer_id, 0, 0, 0), friendship=70, experience=0, stat_exp=(0,) * 5, box=box,
                           position=position)


def egg(trainer_id, box=None, position=0, cycles=20):
    """An egg with ``cycles`` egg cycles left, which the game keeps in the friendship byte."""
    row = mon(trainer_id, 5, box=box, position=position)
    row.egg, row.friendship = True, cycles
    return row


def fielders(start):
    """Three party members that each know the only copy of a field move, so the PC never takes one."""
    from pokesim.planning.ledger import FIELD_MOVES
    rows = [mon(20 + i, 50, position=start + i) for i in range(3)]
    for row, move in zip(rows, sorted(FIELD_MOVES)):
        row.moves = (move,)
    return rows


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


def play(policy, snapshot):
    """Do on the fakes what the cartridge does with the menu task the policy handed over, from the task's own fields
    and the Core shortcut it builds, so each step a test follows is one the policy asked for. Say whether the game
    did it, which the task then reads as finished.

    A Give to a Pokémon that holds an item goes through only when the shortcut swaps. The given item comes out of
    the bag before the held one goes back in, at the end of the pocket unless it has an entry, as Gold and Crystal
    did on the cartridge. A Take puts the held item in the bag the same way. ChangeBox makes its box current. A
    deposit puts the party slot at the end of the current box, and a withdrawal brings the current box's slot to
    the end of the party.
    """
    task = policy.menu
    kind = type(task).__name__
    if kind in ('Give', 'Take'):
        mon, bag = snapshot.party[task.slot], dict(snapshot.items)
        held = mon.held_item
        if kind == 'Give':
            if held and not task.build(SimpleNamespace(data=policy.data)).swap:
                return False
            bag[task.item] -= 1
            if not bag[task.item]:
                del bag[task.item]
        mon.held_item = task.item if kind == 'Give' else 0
        if held:
            bag[held] = bag.get(held, 0) + 1
        snapshot.items = tuple(bag.items())
        snapshot.pockets['items'] = list(snapshot.items)
    elif kind == 'ChangeBox':
        snapshot.active_box = task.box
    elif kind == 'Storage':
        counts, box = list(snapshot.box_counts), snapshot.active_box
        if task.operation == 'DEPOSIT':
            mon = snapshot.party[task.slot]
            mon.box, mon.position = box, counts[box]
            counts[box] += 1
            snapshot.party = tuple(row for row in snapshot.party if row is not mon)
            for slot, row in enumerate(snapshot.party):
                row.position = slot
            snapshot.stored = (*snapshot.stored, mon)
        else:
            mon = next(row for row in snapshot.stored if (row.box, row.position) == (box, task.slot))
            for row in snapshot.stored:
                if row.box == box and row.position > task.slot:
                    row.position -= 1
            counts[box] -= 1
            mon.box, mon.position = None, len(snapshot.party)
            snapshot.stored = tuple(row for row in snapshot.stored if row is not mon)
            snapshot.party = (*snapshot.party, mon)
        snapshot.box_counts = tuple(counts)
    else:
        raise AssertionError(f'no fake for {kind}')
    assert task.finished(snapshot)
    return True


def test_a_tall_trainee_swaps_its_share_for_the_egg_in_one_give(data):
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(egg, 1)])
    assert plan(policy, snapshot).key == 'collection_equip'
    # Giving the egg hands the share back to the bag, so no menu trip takes the share off first.
    assert task(policy, snapshot) == ('wait', ('Give', egg, 1))
    assert play(policy, snapshot) and party[1].held_item == egg and snapshot.items == ((share, 1),)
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
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data), held=egg, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(share, 1)])
    assert plan(policy, snapshot).key == 'collection_train'
    # After two faints the partner leads (training.heal_trip), where the egg pays a trainee that only holds it nothing.
    for _ in range(2):
        party[1].hp = 0
        goal, _ = policy.heal.offer(policy, snapshot)
        assert goal is not None and goal.key == 'heal'
        party[1].hp = 100
        assert policy.heal.offer(policy, snapshot) == (None, None)
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', share, 1))


def test_a_trainee_that_gave_the_lead_back_keeps_the_share_after_it_evolves(data):
    """A terminal project's target follows its Pokémon through evolution, and a stand-down keyed by the target
    ended there, in the middle of the project."""
    from pokesim.gen2.standdown import lead_key, stand_down
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data), held=egg, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(share, 1)])
    stand_down(policy, lead_key(policy.collection['training']))
    party[1].species = data.species[16]['evolutions'][0]['species']
    assert plan(policy, snapshot).key == 'collection_equip'
    assert policy.collection['training']['target'] == party[1].species
    assert task(policy, snapshot) == ('wait', ('Give', share, 1))


def test_each_ten_level_project_keeps_its_own_counts(data):
    """One copy trains through many ten-level projects toward the same species, and a lead given back on the way
    to one level held for the next project too while the keys named only the trainee and its target."""
    from pokesim.gen2 import kinds
    from pokesim.gen2.standdown import egg_key, lead_key, stand_down
    from pokesim.gen2.training import begin, identity
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data), held=egg, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(share, 1)])

    def project(level):
        return kinds.project({'identity': identity(party[1]), 'target': 16, 'item': None, 'species': 16,
                              'terminal': True, 'level_goal': level, 'postgame': True})

    low = (tall(data) // 10 + 1) * 10
    assert lead_key(project(low)) != lead_key(project(low + 10)) and egg_key(project(low)) != egg_key(project(low + 10))
    begin(policy, project(low))
    stand_down(policy, lead_key(policy.collection['training']))
    assert plan(policy, snapshot).key == 'collection_equip'
    begin(policy, project(low + 10))
    assert plan(policy, snapshot).key == 'collection_train'


def test_two_trainees_alike_in_trainer_and_dvs_keep_their_own_keys(data):
    """Two Pokémon of different families can share trainer and DVs (training.find), and keys naming only the
    trainee and its level goal set one aside for the other's project. The family root tells them apart, and it
    stays the same through evolution."""
    from pokesim.gen2 import kinds
    from pokesim.gen2.standdown import egg_key, lead_key
    from pokesim.gen2.training import identity
    trainee = mon(3, tall(data))

    def project(species):
        return kinds.project({'identity': identity(trainee), 'target': species, 'item': None, 'species': species,
                              'terminal': True, 'level_goal': 60, 'postgame': True})

    evolved = data.species[16]['evolutions'][0]['species']
    assert lead_key(project(16)) != lead_key(project(7)) and egg_key(project(16)) != egg_key(project(7))
    assert lead_key(project(16)) == lead_key(project(evolved)) and egg_key(project(16)) == egg_key(project(evolved))


def test_a_project_for_a_lookalike_of_another_family_starts_without_the_holder(data):
    """A holder named for an item fetch belongs to the trainee it was named for (training.begin). Two Pokémon of
    different families can share trainer and DVs, so the next project compares the family root beside them, as
    the stand-down keys do, and keeps the holder only for the same trainee, evolved or not."""
    from pokesim.gen2 import kinds
    from pokesim.gen2.training import begin, identity
    trainee = mon(3, tall(data))
    policy, _ = setup(data, [mon(1, 100), trainee], 1)

    def project(species):
        return kinds.project({'identity': identity(trainee), 'target': species, 'item': None, 'species': species,
                              'terminal': True, 'level_goal': 60, 'postgame': True})

    evolved = data.species[16]['evolutions'][0]['species']
    for species, kept in ((evolved, True), (7, False)):
        policy.collection['training'] = project(16)
        policy.collection['share_holder'] = [4321, [7, 7, 7, 7, 7]]
        assert begin(policy, project(species)) == project(species)
        assert ('share_holder' in policy.collection) is kept, species


def test_without_an_egg_the_tall_trainee_keeps_the_share(data):
    share = data.items['EXP_SHARE']
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1)
    assert plan(policy, snapshot).key == 'collection_train'


def spare(data, count):
    """``count`` Items pocket entries of one each that no plan uses, so the PC may take any of them."""
    from pokesim.gen2.ledger import wanted_items
    keep = wanted_items(data) | {data.items['EXP_SHARE'], data.items['LUCKY_EGG']}
    rows = [(item, 1) for item, attributes in sorted(data.item_attributes.items())
            if attributes['pocket'] == 'ITEM' and item not in keep]
    assert len(rows) >= count
    return rows[:count]


def wanted(data, count):
    """``count`` Items pocket entries of one each that some plan uses, so none of them may go to the PC."""
    from pokesim.gen2.ledger import wanted_items
    rows = [(item, 1) for item in sorted(wanted_items(data) - {data.items['EXP_SHARE'], data.items['LUCKY_EGG']})
            if data.item_attributes[item]['pocket'] == 'ITEM']
    assert len(rows) >= count
    return rows[:count]


def tidied(policy, snapshot, pc=None):
    """Arrive at the planned tidy and do on the fakes what Core's shortcut does with the menu task handed over, from
    the task's own fields and the shortcut it builds. Say whether the game did it.

    The deposit or toss goes through Core's own checks, with ``pc`` as the item PC's (item, count) rows. Core takes
    the amount from the item's first entry in its pocket (bag_index), and its quantity box tops out at that entry's
    count, so it cannot take more than that entry holds. A refusal blocks the task for a while, as the policy does.
    """
    from pokecore.shortcuts.machine import Abort
    from pokesim.gen2.ledger import quantity
    from pokesim.gen2.training import arrive
    pc = [] if pc is None else pc
    assert arrive(policy, snapshot) == 'a'
    task = policy.menu
    shortcut = task.build(SimpleNamespace(data=policy.data))
    shortcut.quantity = lambda item, obs=None: quantity(snapshot, item)
    shortcut.pockets = lambda obs=None: snapshot.pockets
    shortcut.pc_items = lambda obs=None: pc
    deposit = type(task).__name__ != 'Toss'
    try:
        shortcut.check_pc(None) if deposit else shortcut.check(SimpleNamespace(battle=False))
        rows = next(rows for rows in snapshot.pockets.values() if task.item in dict(rows))
        index = shortcut.bag_index(task.item)
        if rows[index][1] < shortcut.amount:
            raise Abort('The quantity box never reaches the amount.')
    except Abort:
        policy.block(task, snapshot.active_box)
        return False
    left = rows[index][1] - shortcut.amount
    rows[index:index + 1] = [(task.item, left)] if left else []
    snapshot.items = (*snapshot.pockets['items'], *snapshot.pockets['balls'])
    if deposit:
        stored = dict(pc).get(task.item, 0)
        pc[:] = [row for row in pc if row[0] != task.item] + [(task.item, stored + shortcut.amount)]
    assert task.finished(snapshot)
    return True


def test_a_full_bag_is_tidied_before_a_boxed_egg_comes_out(data):
    """Gold kept the share on a tall trainee for the rest of the run once its Items pocket filled, though the PC
    could take a spare entry: the room check gave up on the egg before the tidy had its chance."""
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=egg, box=2, position=4)
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, stored=[holder], bag=spare(data, 20))
    assert plan(policy, snapshot).key == 'collection_tidy'
    tidied(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_train_pc'


def test_a_last_egg_in_a_full_bag_goes_on_in_one_give(data):
    """The game takes a last copy of the given item out of the bag before it puts the held one back, so the share
    takes the egg's entry and a full Items pocket needs no tidy first."""
    from pokesim.gen2.training import trainee_slot
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(egg, 1)] + spare(data, 19))
    assert plan(policy, snapshot).key == 'collection_equip' and trainee_slot(policy, snapshot) is None
    assert task(policy, snapshot) == ('wait', ('Give', egg, 1))


def test_a_full_bag_is_tidied_before_one_of_two_eggs_goes_on(data):
    """A second copy keeps the egg's entry, so the share needs another."""
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(egg, 2)] + spare(data, 19))
    assert plan(policy, snapshot).key == 'collection_tidy'
    tidied(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_equip'


def test_a_last_given_item_frees_no_entry_in_another_pocket(data):
    """The share's last copy leaves the Items pocket, but a held ball goes back to the Balls pocket, where a full
    pocket leaves it no entry. Nothing puts a ball away, so the give waits."""
    from pokesim.gen2.training import share_room
    share = data.items['EXP_SHARE']
    balls = [item for item, row in sorted(data.item_attributes.items()) if row['pocket'] == 'BALL']
    trainee = mon(3, tall(data) - 1, held=balls[0], position=1)
    policy, snapshot = setup(data, [mon(1, 100), trainee], 1, bag=[(share, 1)] + spare(data, 19))
    snapshot.pockets['balls'] = [(balls[1 + n % (len(balls) - 1)], 1) for n in range(12)]
    snapshot.items = (*snapshot.pockets['items'], *snapshot.pockets['balls'])
    assert share_room(data, snapshot, trainee, share) == balls[0]
    assert plan(policy, snapshot).key != 'collection_equip'
    snapshot.pockets['balls'] = snapshot.pockets['balls'][:-1]
    snapshot.items = (*snapshot.pockets['items'], *snapshot.pockets['balls'])
    assert share_room(data, snapshot, trainee, share) is None
    assert plan(policy, snapshot).key == 'collection_equip'


def test_a_full_ball_stack_waits_whatever_the_pocket_has_free(data):
    """A held ball whose kind holds 99 in the bag gets no entry, even with entries free (ledger.fits). Nothing puts a
    ball away, so the give waits, and a stack below 99 takes it."""
    from pokesim.gen2.training import share_room
    share = data.items['EXP_SHARE']
    balls = [item for item, row in sorted(data.item_attributes.items()) if row['pocket'] == 'BALL']
    trainee = mon(3, tall(data) - 1, held=balls[0], position=1)
    policy, snapshot = setup(data, [mon(1, 100), trainee], 1, bag=[(share, 1)] + spare(data, 19))
    for count, blocked in ((99, balls[0]), (98, None)):
        snapshot.pockets['balls'] = [(balls[0], count)]
        snapshot.items = (*snapshot.pockets['items'], *snapshot.pockets['balls'])
        assert share_room(data, snapshot, trainee, share) == blocked
        assert (plan(policy, snapshot).key == 'collection_equip') is (blocked is None)


@pytest.mark.parametrize('others', [18, 10])
def test_a_last_given_item_frees_no_entry_for_a_full_stack(data, others):
    """The shortcut refuses a give that would put a 100th copy of the held item in the bag before it looks for an
    entry, so a full stack of it goes to the PC first, though the share's last copy leaves its entry. That holds
    whatever the pocket has free: main put the stack away only from a full pocket, and with entries free it planned
    the give the shortcut refuses."""
    share, pearl = data.items['EXP_SHARE'], data.items['PEARL']
    trainee = mon(3, tall(data) - 1, held=pearl, position=1)
    policy, snapshot = setup(data, [mon(1, 100), trainee], 1, bag=[(share, 1), (pearl, 99)] + wanted(data, others))
    assert plan(policy, snapshot).key == 'collection_tidy' and policy.collection['tidy_item'] == pearl
    tidied(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', share, 1))


def test_a_full_stack_with_one_in_the_pc_stores_one_copy_and_tosses_none(data):
    """The PC holds 99 at most, so with one copy already there it refuses a deposit of the whole stack. Main then
    tossed the stack. A full stack makes room by putting one copy away, which the PC takes, and nothing is tossed."""
    from pokesim.gen2.ledger import quantity
    share, pearl = data.items['EXP_SHARE'], data.items['PEARL']
    trainee = mon(3, tall(data) - 1, held=pearl, position=1)
    policy, snapshot = setup(data, [mon(1, 100), trainee], 1, bag=[(share, 1), (pearl, 99)] + wanted(data, 18))
    pc = [(pearl, 1)]
    for _ in range(3):
        if plan(policy, snapshot).key != 'collection_tidy':
            break
        tidied(policy, snapshot, pc)
    assert (quantity(snapshot, pearl), pc) == (98, [(pearl, 2)])
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', share, 1)) and play(policy, snapshot)
    assert quantity(snapshot, pearl) == 99 and trainee.held_item == share


def test_a_full_stack_of_a_medicine_keeps_all_but_one_copy(data):
    """A full stack of a medicine the League plan spends goes to the PC one copy at a time, so the bag keeps 98."""
    from pokesim.gen2.ledger import quantity
    share, ether = data.items['EXP_SHARE'], data.items['ETHER']
    trainee = mon(3, tall(data) - 1, held=ether, position=1)
    policy, snapshot = setup(data, [mon(1, 100), trainee], 1, bag=[(share, 1), (ether, 99)] + wanted(data, 18))
    assert plan(policy, snapshot).key == 'collection_tidy' and policy.collection['tidy_item'] == ether
    pc = []
    assert tidied(policy, snapshot, pc)
    assert (quantity(snapshot, ether), pc) == (98, [(ether, 1)])
    assert plan(policy, snapshot).key == 'collection_equip'


def test_a_full_stack_over_two_entries_goes_on_after_one_deposit(data):
    """Core deposits from the item's first entry and its quantity box stops at that entry's count. Main asked for
    the last entry's count, which the first entry cannot give. One copy comes from any entry."""
    from pokesim.gen2.ledger import quantity
    share, pearl = data.items['EXP_SHARE'], data.items['PEARL']
    trainee = mon(3, tall(data) - 1, held=pearl, position=1)
    bag = [(share, 1), (pearl, 20)] + wanted(data, 17) + [(pearl, 79)]
    policy, snapshot = setup(data, [mon(1, 100), trainee], 1, bag=bag)
    assert plan(policy, snapshot).key == 'collection_tidy' and policy.collection['tidy_item'] == pearl
    assert tidied(policy, snapshot)
    assert quantity(snapshot, pearl) == 98 and snapshot.pockets['items'][1] == (pearl, 19)
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', share, 1))


def test_a_full_spare_entry_picked_to_free_an_entry_goes_whole_in_one_trip(data):
    """Only a full stack of the item a give hands back makes room by one copy. A spare entry of 99 that the tidy
    picks to free an entry goes to the PC whole in one trip, as any other spare entry does."""
    from pokesim.gen2.ledger import quantity
    share, pearl = data.items['EXP_SHARE'], data.items['PEARL']
    extra = next(item for item, _ in spare(data, 2) if item != pearl)
    trainee = mon(3, tall(data) - 1, held=pearl, position=1)
    policy, snapshot = setup(data, [mon(1, 100), trainee], 1, bag=[(share, 2)] + wanted(data, 18) + [(extra, 99)])
    assert plan(policy, snapshot).key == 'collection_tidy' and policy.collection['tidy_item'] == extra
    pc = []
    assert tidied(policy, snapshot, pc)
    assert (quantity(snapshot, extra), pc) == (0, [(extra, 99)])
    assert plan(policy, snapshot).key == 'collection_equip'


def test_a_last_copy_is_counted_over_every_entry(data):
    """The shortcut counts the given item over all its bag entries, so an egg split over two keeps an entry and
    the share needs another."""
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(egg, 1)] + spare(data, 18) + [(egg, 1)])
    assert plan(policy, snapshot).key == 'collection_tidy'


@pytest.mark.parametrize('case', ['last copy', 'two copies', 'split copies', 'other pocket', 'full stack', 'stack',
                                  'full stack with room', 'split full stack', 'full ball stack with room', 'room'])
def test_a_give_into_a_full_pocket_fits_by_cores_rule(data, case):
    """ledger.fits finds room for the item a give hands back exactly when Core's check_room lets that give go on,
    so the planner never plans a give the shortcut refuses. Any case where the two differ fails here."""
    from pokecore.shortcuts.actions import GameShortcut
    from pokecore.shortcuts.machine import Abort
    from pokesim.gen2.ledger import fits, quantity
    share, egg, pearl = data.items['EXP_SHARE'], data.items['LUCKY_EGG'], data.items['PEARL']
    ball = next(item for item, row in sorted(data.item_attributes.items()) if row['pocket'] == 'BALL')
    given, held, items, balls = {
        'last copy': (share, egg, [(share, 1)] + spare(data, 19), []),
        'two copies': (share, egg, [(share, 2)] + spare(data, 19), []),
        'split copies': (egg, share, [(egg, 1)] + spare(data, 18) + [(egg, 1)], []),
        'other pocket': (ball, egg, spare(data, 20), [(ball, 1)]),
        'full stack': (share, pearl, [(share, 1), (pearl, 99)] + spare(data, 18), []),
        'stack': (share, pearl, [(share, 1), (pearl, 50)] + spare(data, 18), []),
        'full stack with room': (share, pearl, [(share, 1), (pearl, 99)] + spare(data, 10), []),
        'split full stack': (share, pearl, [(share, 1), (pearl, 99)] + spare(data, 5) + [(pearl, 1)], []),
        'full ball stack with room': (share, ball, [(share, 1)] + spare(data, 5), [(ball, 99)]),
        'room': (share, egg, [(share, 2)] + spare(data, 10), []),
    }[case]
    snapshot = SimpleNamespace(items=(*items, *balls), pockets={'items': items, 'balls': balls})
    shortcut = SimpleNamespace(gen=2, version=data.game, item_id=held, amount=1, before=quantity(snapshot, held),
                               pockets=lambda: snapshot.pockets, quantity=lambda item: quantity(snapshot, item))
    try:
        GameShortcut.check_room(shortcut, leaving=given)
        refused = False
    except Abort:
        refused = True
    assert fits(data, snapshot, held, leaving=given) is not refused, (
        f'fits and check_room differ: check_room {"refuses" if refused else "lets the give go on"}')
    assert refused is (case not in ('last copy', 'stack', 'room'))


def test_an_egg_taken_into_a_full_bag_costs_one_tidy(data):
    """Gold put a spare in the PC to take the egg from a partner into a full bag, then walked back to put
    another away before the give, though the egg's last copy frees the entry the share goes back to."""
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=egg, position=2)
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1), holder]
    policy, snapshot = setup(data, party, 1, bag=spare(data, 20))
    assert plan(policy, snapshot).key == 'collection_tidy'
    tidied(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_take' and policy.collection['take_slot'] == 2
    holder.held_item = 0
    snapshot.items = (*snapshot.items, (egg, 1))
    snapshot.pockets['items'] = list(snapshot.items)
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', egg, 1))


@pytest.mark.parametrize('where', ['bag', 'box'])
@pytest.mark.parametrize('key', ['buy_balls', 'collection_train_pc', 'collection_tidy', 'collection_equip'])
def test_a_share_holder_waiting_on_a_full_bag_keeps_its_slot_under_any_goal(data, key, where):
    """Gold moved a tall trainee holding the share to the front and back four times before one walk: a bought
    entry filled the bag before the egg swap, and the full bag read the share holder as a trainee without a
    share, which leads under every goal (Policy.level_lead)."""
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import trainee_slot
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(4, 50, position=1), mon(5, 50, position=2), mon(3, tall(data), held=share, position=3)]
    if where == 'bag':
        # Two copies, so the give frees no entry and the swap waits on a tidy.
        policy, snapshot = setup(data, party, 3, bag=[(lucky, 2)] + spare(data, 19))
    else:
        policy, snapshot = setup(data, party, 3, stored=[mon(7, 40, held=lucky, box=2, position=4)],
                                 bag=spare(data, 20))
    assert plan(policy, snapshot).key == 'collection_tidy'
    assert trainee_slot(policy, snapshot) is None
    policy.goal = Goal(key, key, 'GOLDENROD_POKECENTER_1F', 1, 1)
    assert policy.level_lead(snapshot) is None


def test_a_full_bag_with_nothing_to_put_away_keeps_the_share_on_the_trainee(data):
    """G3: the egg that cannot go on costs the bonus, never the project, and the walk does not try again."""
    from pokesim.gen2.standdown import train_key, standing_down
    from pokesim.gen2.training import identity
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=egg, box=2, position=4)
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, stored=[holder], bag=wanted(data, 20))
    for _ in range(3):
        goal = plan(policy, snapshot)
        assert goal.key == 'collection_train' and not goal.label.endswith('in the lead')
    assert policy.collection['training'] is not None and not standing_down(policy, train_key(identity(party[1])))


def test_a_tidy_for_the_egg_the_game_keeps_refusing_costs_the_egg_never_the_project(data):
    from pokesim.gen2.menus import PutAway, Toss
    from pokesim.gen2.standdown import egg_key, standing_down, train_key
    from pokesim.gen2.training import arrive, identity
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=egg, box=2, position=4)
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, stored=[holder], bag=spare(data, 20))
    assert plan(policy, snapshot).key == 'collection_tidy'
    project = policy.collection['training']
    results = []
    for _ in range(3):
        # The tidy asks to put the item away, then to toss it, and the game refuses both.
        until = REFUSED_SHORTCUT.until(policy.clock)
        while (result := arrive(policy, snapshot)) == 'a':
            assert isinstance(policy.menu, (PutAway, Toss))
            policy.block(policy.menu, None)
            policy.menu = None
        results.append(result)
        policy.clock = until
    # The third refusal in a row sets the egg aside, and the project trains on with the share.
    assert results == ['wait', 'wait', 'b']
    assert policy.collection['training'] is not None and standing_down(policy, egg_key(project))
    assert not standing_down(policy, train_key(identity(party[1])))
    assert plan(policy, snapshot).key == 'collection_train' and party[1].held_item == share


def test_a_boxed_egg_is_fetched_while_the_share_stays_on_the_trainee(data):
    from pokesim.gen2.training import identity
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=egg, box=2, position=4)
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    policy, snapshot = setup(data, party, 1, stored=[holder])
    goal = plan(policy, snapshot)
    assert goal.key == 'collection_train_pc' and policy.collection['share_holder'] == identity(holder)
    # The trip withdraws the holder, and nothing takes the share off the trainee before the egg is in hand.
    assert menu(policy, snapshot) == ('a', ('ChangeBox', 2)) and play(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_train_pc'
    assert menu(policy, snapshot) == ('a', ('Storage', 'WITHDRAW', 4)) and play(policy, snapshot)
    assert snapshot.party[2] is holder and party[1].held_item == share
    # Once the holder is in the party its egg comes off, then goes to the trainee.
    assert plan(policy, snapshot).key == 'collection_take' and policy.collection['take_slot'] == 2
    assert task(policy, snapshot) == ('wait', ('Take', 2)) and play(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', egg, 1)) and play(policy, snapshot)
    assert party[1].held_item == egg and plan(policy, snapshot).key == 'collection_train'


@pytest.mark.parametrize('fetched', ['egg', 'share'])
def test_a_fetch_is_not_ended_by_a_party_copy_holding_the_other_item(data, fetched):
    """Copies alike in trainer and DVs answer to one identity, and a party copy holding the other item ended the
    fetch before the holder came out."""
    from pokesim.gen2.training import identity
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    if fetched == 'egg':
        # The tall trainee holds the share, and its boxed copy holds the egg.
        holder = mon(3, 40, held=lucky, box=2, position=4)
        party = [mon(1, 100), mon(3, tall(data), held=share, position=1)]
    else:
        # The trainee below the line wants the share, and the holder's copy in the party holds the egg.
        holder = mon(7, 40, held=share, box=2, position=4)
        party = [mon(1, 100), mon(3, tall(data) - 1, position=1), mon(7, 40, held=lucky, position=2)]
    policy, snapshot = setup(data, party, 1, stored=[holder])
    assert plan(policy, snapshot).key == 'collection_train_pc'
    assert policy.collection['share_holder'] == identity(holder)
    assert menu(policy, snapshot) == ('a', ('ChangeBox', 2))


def test_with_the_pc_sealed_the_trainee_is_given_the_share_in_the_bag(data):
    """A full party with every box full and nothing to release cannot bring a boxed egg out, so the plan gives
    the share in the bag, and the arrival gives that share rather than an egg the bag does not have."""
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=lucky, box=2, position=4)
    party = [mon(1, 100), mon(3, tall(data), position=1), *fielders(2), mon(10, 50, position=5)]
    policy, snapshot = setup(data, party, 1, stored=[holder], bag=[(share, 1)])
    snapshot.box_counts, snapshot.can_catch = (20,) * 14, False
    policy.storage_target = lambda snapshot: None
    assert policy.no_room(snapshot)
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', share, 1))


def test_a_new_tall_trainee_takes_the_egg_from_the_old_one(data):
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(2, tall(data), held=egg, position=1), mon(3, tall(data), held=share, position=2)]
    policy, snapshot = setup(data, party, 2)
    assert plan(policy, snapshot).key == 'collection_take' and policy.collection['take_slot'] == 1
    assert task(policy, snapshot) == ('wait', ('Take', 1)) and play(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', egg, 2)) and play(policy, snapshot)
    assert (party[1].held_item, party[2].held_item, snapshot.items) == (0, egg, ((share, 1),))
    assert plan(policy, snapshot).key == 'collection_train'


def refuse(policy, snapshot, times):
    """What arriving answers each time the game refuses the planned item task, ``times`` blocks in a row. Each
    round the project asks for the task once the last block ended, and the game refuses it."""
    from pokesim.gen2.menus import block_key
    from pokesim.gen2.training import arrive
    results = []
    for _ in range(times):
        assert arrive(policy, snapshot) == 'wait' and policy.menu is not None
        key = block_key(policy.menu, snapshot.active_box)
        policy.block(policy.menu, snapshot.active_box)
        policy.menu = None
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


def test_a_stalled_share_fetch_is_not_charged_to_an_egg_on_a_lookalike(data):
    """Copies alike in trainer and DVs all answer to the holder's name, and one of another family holding the
    Lucky Egg made a stalled fetch of the Exp. Share read as a trip for the egg, which set only the egg aside.
    The trip goes by the item the trainee wants, as arrival picks the holder."""
    from pokesim.gen2.standdown import egg_key, stalled_objectives, train_key
    from pokesim.gen2.training import egg_fetch, identity
    share, egg = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=share, box=2, position=4)
    lookalike = mon(7, 40, held=egg, box=2, position=5)
    lookalike.species = 7
    party = [mon(1, 100), mon(3, tall(data) - 1, position=1)]
    policy, snapshot = setup(data, party, 1, stored=[lookalike, holder])
    assert plan(policy, snapshot).key == 'collection_train_pc'
    assert policy.collection['share_holder'] == identity(holder) == identity(lookalike)
    assert not egg_fetch(policy, snapshot)
    keys = stalled_objectives(policy, snapshot=snapshot)['keys']
    assert train_key(identity(party[1])) in keys and egg_key(policy.collection['training']) not in keys
    # Arrival fetches the share's holder by the same rule.
    assert menu(policy, snapshot) == ('a', ('ChangeBox', 2))


def test_a_boxed_egg_comes_out_once_a_carried_egg_hatches_and_hatching_goes_on_after(data):
    """All three games walked a carried egg before the egg fetch, and each hatch let the hatching trip fill the
    freed slot with the next boxed egg, so the fetch never came."""
    from pokesim.gen2.breeding import egg_key
    from pokesim.gen2.training import identity
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=lucky, box=2, position=4)
    carried = egg(30, position=5, cycles=1)
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1), *fielders(2), carried]
    policy, snapshot = setup(data, party, 1, stored=[holder, egg(31, box=0)])
    # The eggs' species is not registered yet, so each one is worth hatching.
    snapshot.owned = snapshot.owned - {carried.species}
    policy.collection['hatching'] = [egg_key(carried)]
    # The carried egg is a cycle from hatching, so the fetch waits for it.
    goal = plan(policy, snapshot)
    assert goal.key == 'collection_train' and goal.label.startswith('Walk to hatch the egg')
    # The hatched partner is a spare, and the hatching trip brings the holder out in its slot ahead of the
    # boxed egg.
    snapshot.party = (*party[:5], mon(30, 5, position=5))
    assert plan(policy, snapshot).key == 'collection_hatch_pc'
    assert policy.collection['share_holder'] == identity(holder)
    # The holder comes out, its egg goes to the trainee and the share to the bag.
    holder.box, holder.position = None, 5
    snapshot.party, snapshot.stored = (*party[:5], holder), snapshot.stored[1:]
    assert plan(policy, snapshot).key == 'collection_take'
    holder.held_item = 0
    snapshot.items = ((lucky, 1),)
    snapshot.pockets['items'] = list(snapshot.items)
    assert plan(policy, snapshot).key == 'collection_equip'
    party[1].held_item = lucky
    snapshot.items = ((share, 1),)
    snapshot.pockets['items'] = list(snapshot.items)
    assert plan(policy, snapshot).key == 'collection_train' and 'share_holder' not in policy.collection
    # With the egg on the trainee the holder is a spare again, and the boxed eggs come out to hatch.
    assert plan(policy, snapshot).key == 'collection_hatch_pc'


def test_a_holder_named_for_a_project_that_ended_on_the_hatch_walk_is_not_fetched_for_the_next(data):
    """The holder is named before the walk that hatches a carried egg. A project that ends on that walk left the
    name behind, and the next trainee's trip to the PC fetched the old holder first."""
    from pokesim.gen2 import postgame
    from pokesim.gen2.breeding import egg_key
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import identity
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=lucky, box=2, position=4)
    nextone = mon(40, tall(data), box=0, position=3)
    carried = egg(30, position=5, cycles=1)
    party = [mon(1, 100), mon(3, tall(data), held=share, position=1), *fielders(2), carried]
    policy, snapshot = setup(data, party, 1, stored=[holder, nextone])
    # The egg's species is not registered yet, so it is worth hatching.
    snapshot.owned = snapshot.owned - {carried.species}
    policy.collection['hatching'] = [egg_key(carried)]
    goal = plan(policy, snapshot)
    assert goal.key == 'collection_train' and goal.label.startswith('Walk to hatch the egg')
    assert policy.collection['share_holder'] == identity(holder)
    # The trainee reaches its goal on the walk as the egg hatches, and the project ends.
    party[1].level = 100
    snapshot.party = (*party[:5], mon(30, 5, position=5))
    assert plan(policy, snapshot) is None and policy.collection['training'] is None
    # The next project raises a boxed trainee, and its trip to the PC brings that trainee out.
    activity = {'identity': identity(nextone), 'species': nextone.species, 'level_goal': 100}
    policy.goal = postgame.train(policy, snapshot, clock(), Goal, activity)
    assert policy.goal.key == 'collection_train_pc'
    snapshot.party = snapshot.party[:5]
    assert menu(policy, snapshot) == ('a', ('Storage', 'WITHDRAW', 3))
    assert 'share_holder' not in policy.collection


def menu(policy, snapshot):
    """What arriving at the planned PC goal hands the menu, as its kind and fields."""
    from pokesim.gen2.breeding import arrive as hatch_arrive
    from pokesim.gen2.training import arrive
    result = (hatch_arrive if policy.goal.key == 'collection_hatch_pc' else arrive)(policy, snapshot)
    task = policy.menu
    return result, (type(task).__name__, *[getattr(task, name) for name in ('operation', 'slot', 'box')
                                            if hasattr(task, name)])


def far_egg_party(data, fetched, cycles):
    """A full party whose only spare slots hold carried eggs ``cycles`` from hatching, with the item the
    trainee's ``fetched`` trip wants on a boxed holder."""
    from pokesim.gen2.breeding import egg_key
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    held = lucky if fetched == 'egg' else share
    holder = mon(7, 40, held=held, box=2, position=4)
    eggs = [egg(30 + i, position=6 - len(cycles) + i, cycles=count) for i, count in enumerate(cycles)]
    trainee = mon(3, tall(data), held=share if fetched == 'egg' else 0, position=1)
    party = [mon(1, 100), trainee, *fielders(2)[:4 - len(eggs)], *eggs]
    policy, snapshot = setup(data, party, 1, stored=[holder])
    # The eggs' species is not registered yet, so each one is worth hatching.
    snapshot.owned = snapshot.owned - {eggs[0].species}
    policy.collection['hatching'] = [egg_key(row) for row in eggs]
    return policy, snapshot, holder, eggs


@pytest.mark.parametrize('fetched', ['egg', 'share'])
def test_a_carried_egg_far_from_hatching_goes_to_the_pc_for_the_holder(data, fetched):
    """Crystal walked one carried egg all run while the egg fetch waited for it to hatch: the training walk
    takes about 35,000 frames a cycle, mostly in battle, and the egg had 20 cycles. Only an egg a cycle from
    hatching holds a fetch up, for the egg and the share alike."""
    from pokesim.gen2.training import identity
    policy, snapshot, holder, eggs = far_egg_party(data, fetched, [2])
    assert plan(policy, snapshot).key == 'collection_train_pc'
    assert policy.collection['share_holder'] == identity(holder)
    assert menu(policy, snapshot) == ('a', ('Storage', 'DEPOSIT', 5))
    # A cycle from hatching, the egg holds the fetch up.
    eggs[0].friendship = 1
    goal = plan(policy, snapshot)
    assert goal.key == 'collection_train' and goal.label.startswith('Walk to hatch the egg')


def test_a_party_carrying_two_eggs_sends_only_the_one_furthest_from_hatching(data):
    policy, snapshot, holder, eggs = far_egg_party(data, 'egg', [3, 12])
    assert plan(policy, snapshot).key == 'collection_train_pc'
    assert menu(policy, snapshot) == ('a', ('Storage', 'DEPOSIT', 5))
    # With the one slot the fetch needs free, the trip goes for the holder and the other egg stays.
    snapshot.party = snapshot.party[:5]
    eggs[1].box, eggs[1].position = 0, 5
    snapshot.stored = (*snapshot.stored, eggs[1])
    assert plan(policy, snapshot).key == 'collection_train_pc'
    assert menu(policy, snapshot) == ('a', ('ChangeBox', 2))
    # Either egg a cycle from hatching holds the fetch up.
    snapshot.party, snapshot.stored = (*snapshot.party, eggs[1]), snapshot.stored[:1]
    eggs[1].box, eggs[1].position, eggs[0].friendship = None, 5, 1
    goal = plan(policy, snapshot)
    assert goal.key == 'collection_train' and goal.label.startswith('Walk to hatch the egg')


def test_the_egg_sent_to_the_pc_for_the_fetch_comes_back_out_to_hatch(data):
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    policy, snapshot, holder, eggs = far_egg_party(data, 'egg', [20])
    trainee = snapshot.party[1]
    assert plan(policy, snapshot).key == 'collection_train_pc'
    # The egg goes to the current box, and the holder comes out in its slot.
    assert menu(policy, snapshot) == ('a', ('Storage', 'DEPOSIT', 5)) and play(policy, snapshot)
    assert (eggs[0].box, eggs[0].position) == (0, 5)
    # With an egg in the box, the hatching trip takes the fetch over and brings the holder out first.
    assert plan(policy, snapshot).key == 'collection_hatch_pc'
    assert menu(policy, snapshot) == ('a', ('ChangeBox', 2)) and play(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_hatch_pc'
    assert menu(policy, snapshot) == ('a', ('Storage', 'WITHDRAW', 4)) and play(policy, snapshot)
    assert snapshot.party[5] is holder
    assert plan(policy, snapshot).key == 'collection_take'
    assert task(policy, snapshot) == ('wait', ('Take', 5)) and play(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', lucky, 1)) and play(policy, snapshot)
    assert trainee.held_item == lucky and snapshot.items == ((share, 1),)
    assert plan(policy, snapshot).key == 'collection_train' and 'share_holder' not in policy.collection
    # The holder is a spare now, so the hatching trip stores it and brings the egg back.
    assert plan(policy, snapshot).key == 'collection_hatch_pc'
    assert menu(policy, snapshot) == ('a', ('Storage', 'DEPOSIT', 5)) and play(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_hatch_pc'
    assert menu(policy, snapshot) == ('a', ('ChangeBox', 0)) and play(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_hatch_pc'
    assert menu(policy, snapshot) == ('a', ('Storage', 'WITHDRAW', 5)) and play(policy, snapshot)
    assert snapshot.party[5] is eggs[0]


def first_tall(data):
    """A level tall enough to lead on the map a walk tries first (training.site), which stands for the walk's map
    until journey picks it."""
    from pokesim.gen2.policy import Policy
    from pokesim.gen2 import training
    top = training.wild_levels(Policy(data, seed=1, starter='cyndaquil'))[data.map_ids[training.SITE]]
    return top + training.LEAD_MARGIN


def test_the_first_hatch_trip_brings_the_egg_holder_out_so_no_second_visit_follows(data):
    """Gold's first PC visit of a project brought two eggs out, the egg fetch then sent one back to the PC to
    make room for the holder, and a second visit after the give brought it out again, 4,812 to 4,836 frames on
    every seed. The holder now comes out in the first visit's box session, and the egg left in the box waits for
    the next hatch, whose visit happens anyway."""
    from pokesim.gen2.training import identity
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=lucky, box=9, position=0)
    far, near = egg(30, box=2, position=0, cycles=17), egg(31, box=0, position=0, cycles=5)
    trainee = mon(3, first_tall(data), held=share, position=1)
    party = [mon(1, 100), trainee, *fielders(2)[:2], mon(50, 30, position=4), mon(51, 30, position=5)]
    policy, snapshot = setup(data, party, 1, stored=[holder, far, near])
    snapshot.active_box = 2
    # The eggs' species is not registered yet, so each one is worth hatching.
    snapshot.owned = snapshot.owned - {far.species}
    steps = []
    while (goal := plan(policy, snapshot)).key == 'collection_hatch_pc':
        result, step = menu(policy, snapshot)
        assert result == 'a' and play(policy, snapshot) and len(steps) < 10
        steps.append(step)
    # The holder comes out first, then one egg in the slot the next spare frees.
    assert steps == [('Storage', 'DEPOSIT', 4), ('ChangeBox', 9), ('Storage', 'WITHDRAW', 0),
                     ('Storage', 'DEPOSIT', 4), ('ChangeBox', 0), ('Storage', 'WITHDRAW', 0)]
    assert snapshot.party[4:] == (holder, near) and policy.collection['share_holder'] == identity(holder)
    # The egg comes off the holder and goes to the trainee, and the share goes to the bag.
    assert goal.key == 'collection_take'
    assert task(policy, snapshot) == ('wait', ('Take', 4)) and play(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', lucky, 1)) and play(policy, snapshot)
    assert trainee.held_item == lucky and snapshot.items == ((share, 1),)
    # No second visit: the carried egg walks, and the boxed one comes out once it hatches.
    assert plan(policy, snapshot).key == 'collection_train' and 'share_holder' not in policy.collection
    assert plan(policy, snapshot).key == 'collection_train'
    snapshot.party = (*snapshot.party[:5], mon(31, 5, position=5))
    assert plan(policy, snapshot).key == 'collection_hatch_pc'


def test_a_holder_the_pc_will_not_hand_over_costs_the_egg_and_the_eggs_still_come_out(data):
    """The hatching trip brings the egg's holder out ahead of the eggs. A pull the game refused named the holder
    again on every step, so the trip spent its whole budget on it, stood hatching down and brought no egg out.
    Each refused pull now costs the egg, as a refused give does, and an egg comes out while the block lasts."""
    from pokesim.gen2.breeding import HATCH_KEY
    from pokesim.gen2.menus import block_key
    from pokesim.gen2.standdown import egg_key, standing_down, train_key
    from pokesim.gen2.training import ITEM_REFUSALS, identity
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=lucky, box=9, position=0)
    eggs = [egg(30 + i, box=0, position=1 + i) for i in range(ITEM_REFUSALS)]
    trainee = mon(3, first_tall(data), held=share, position=1)
    policy, snapshot = setup(data, [mon(1, 100), trainee], 1, stored=[holder, *eggs])
    # The eggs' species is not registered yet, so each one is worth hatching.
    snapshot.owned = snapshot.owned - {eggs[0].species}
    project = policy.collection['training']
    steps = []
    while (goal := plan(policy, snapshot)).key == 'collection_hatch_pc':
        result, step = menu(policy, snapshot)
        assert result == 'a' and len(steps) < 4 * ITEM_REFUSALS
        steps.append(step)
        if step == ('Storage', 'WITHDRAW', 0):
            # The game refuses the holder's pull and blocks it for a minute.
            policy.block(policy.menu, snapshot.active_box)
            policy.menu = None
        else:
            assert play(policy, snapshot)
        # Each step at the PC takes a third of the block.
        policy.clock += REFUSED_SHORTCUT.frames // 3
    assert steps == [('ChangeBox', 9), ('Storage', 'WITHDRAW', 0), ('ChangeBox', 0), ('Storage', 'WITHDRAW', 1)] * 3
    assert snapshot.party[2:] == tuple(eggs) and holder in snapshot.stored
    # The third refusal sets the egg aside. Hatching and the project go on, and the trainee keeps the share.
    assert standing_down(policy, egg_key(project)) and not standing_down(policy, HATCH_KEY)
    assert policy.collection['training']['identity'] == identity(trainee)
    assert not standing_down(policy, train_key(identity(trainee)))
    assert goal.key == 'collection_train' and trainee.held_item == share


def test_an_egg_whose_pull_the_game_refused_waits_while_the_others_come_out(data):
    """An egg whose pull the game refused was named again on every step until its block ended. It waits in the
    box, and the other eggs come out."""
    from pokesim.gen2.menus import Storage, block_key
    eggs = [egg(30, box=0, position=0), egg(31, box=0, position=1)]
    policy, snapshot = setup(data, [mon(1, 100), mon(3, 40, position=1)], 1, stored=eggs)
    snapshot.owned = snapshot.owned - {eggs[0].species}
    policy.blocked[block_key(Storage('WITHDRAW', 0, 2), 0)] = REFUSED_SHORTCUT.until(policy.clock)
    assert plan(policy, snapshot).key == 'collection_hatch_pc'
    assert menu(policy, snapshot) == ('a', ('Storage', 'WITHDRAW', 1))


def egg_holder_trip(data, eggs):
    """A trainee tall enough for the Lucky Egg, whose holder waits in box 9 slot 0, and ``eggs`` in the PC worth
    hatching, planned up to the hatching trip that brings the holder out ahead of them."""
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=lucky, box=9, position=0)
    trainee = mon(3, first_tall(data), held=share, position=1)
    policy, snapshot = setup(data, [mon(1, 100), trainee], 1, stored=[holder, *eggs])
    snapshot.owned = snapshot.owned - {eggs[0].species}
    return policy, snapshot


def test_a_refused_pull_at_the_holders_slot_in_another_box_costs_the_project_nothing(data):
    """A refusal blocked a pull by its slot alone, so an egg the game refused in box 2 slot 0 blocked the holder
    in box 9 slot 0 too, and was charged to the Lucky Egg (the third such charge stood the egg down). The block
    names the box now, so the holder still comes out first and nothing is charged."""
    from pokesim.gen2.menus import Storage, block_key
    policy, snapshot = egg_holder_trip(data, [egg(30, box=2, position=0), egg(31, box=0, position=1)])
    policy.blocked[block_key(Storage('WITHDRAW', 0, 2), 2)] = REFUSED_SHORTCUT.until(policy.clock)
    assert plan(policy, snapshot).key == 'collection_hatch_pc'
    assert menu(policy, snapshot) == ('a', ('ChangeBox', 9))
    assert not policy.collection['training'].get('refused')


def test_a_refusal_counts_only_against_the_project_that_asked(data):
    """A block names the task and, for a pull, the box and slot, never the Pokémon or the errand that asked. A
    block left by another project, or by an errand that asked for the same give, was charged to this project's
    item. Only a refusal of the project's own request counts now, once, and any other block is waited out free."""
    from pokesim.gen2.menus import Give, Storage, block_key
    from pokesim.gen2.training import ask, held_back
    policy, snapshot = egg_holder_trip(data, [egg(31, box=0, position=1), egg(32, box=0, position=2)])
    project, other = policy.collection['training'], {'identity': [9, [9, 0, 0, 0]]}
    # Another project asked for the pull at the holder's box and slot, and the game refused it.
    ask(policy, other, Storage('WITHDRAW', 0, 2))
    policy.block(policy.menu, 9)
    policy.menu = None
    until = policy.blocked[block_key(Storage('WITHDRAW', 0, 2), 9)]
    assert plan(policy, snapshot).key == 'collection_hatch_pc'
    assert menu(policy, snapshot) == ('a', ('Storage', 'WITHDRAW', 1)) and not project.get('refused')
    assert play(policy, snapshot)
    # Once the block ends the trip asks for the holder, and the game refuses that pull.
    policy.clock = until
    assert plan(policy, snapshot).key == 'collection_hatch_pc'
    assert menu(policy, snapshot) == ('a', ('ChangeBox', 9)) and play(policy, snapshot)
    assert menu(policy, snapshot) == ('a', ('Storage', 'WITHDRAW', 0))
    policy.block(policy.menu, 9)
    policy.menu = None
    refused = policy.blocked[block_key(Storage('WITHDRAW', 0, 2), 9)]
    assert plan(policy, snapshot).key == 'collection_hatch_pc'
    assert menu(policy, snapshot)[0] == 'a' and project['refused'] == [refused]
    # The same holds for an item task: a give some other errand asked for, which the game refused.
    give = Give(data.items['LUCKY_EGG'], 1)
    policy.block(give, None)
    assert held_back(policy, give, project, egg=True) == 'wait' and project['refused'] == [refused]


def test_a_refusal_counts_only_against_the_goal_that_asked_for_the_same_trainee(data):
    """A request was marked with the trainee alone, while an egg refusal is charged to the trainee's project for
    one goal. A rewind from one goal to another for the same trainee charged the other goal's egg for a give it
    never asked for. The mark names the project's trainee and goal now, so only the project that asked pays."""
    from pokesim.gen2.menus import Give, block_key
    from pokesim.gen2.standdown import project_scope
    from pokesim.gen2.training import ask, held_back
    policy, snapshot = egg_holder_trip(data, [egg(31, box=0, position=1)])
    project = policy.collection['training']
    tower = {**{key: value for key, value in project.items() if key != 'refused'}, 'terminal': True, 'level_goal': 99}
    assert project_scope(tower) != project_scope(project)
    give = Give(data.items['LUCKY_EGG'], 1)
    ask(policy, project, give)
    policy.block(give, None)
    policy.menu = None
    assert held_back(policy, give, tower, egg=True) == 'wait' and not tower.get('refused')
    assert held_back(policy, give, project, egg=True) == 'wait'
    assert project['refused'] == [policy.blocked[block_key(give, None)]]


def test_a_request_resumed_from_a_save_still_names_the_project_that_asked(data):
    """The request's mark was kept on the task outside its fields, and a menu restored from a save keeps only its
    fields, so a give the worker resumed from its autosave lost the mark and a real refusal of it was waited out
    without counting. The mark is a saved field of the task now."""
    import json
    from pokesim.gen2.menus import Give, block_key
    from pokesim.gen2.training import ask, held_back
    policy, snapshot = egg_holder_trip(data, [egg(31, box=0, position=1)])
    ask(policy, policy.collection['training'], Give(data.items['LUCKY_EGG'], 1))
    policy.load_state_dict(json.loads(json.dumps(policy.state_dict())))
    project, give = policy.collection['training'], policy.menu
    policy.block(give, None)
    policy.menu = None
    assert held_back(policy, give, project, egg=True) == 'wait'
    assert project.get('refused') == [policy.blocked[block_key(give, None)]]


def test_eggs_the_game_refused_wait_in_the_box_and_cost_the_trip_nothing(data):
    """With only eggs whose pull the game refused left, each step named a blocked pull again, which spent the
    trip's budget and stood hatching down while the blocks lasted. Such eggs wait in the box now: no trip starts
    for them, a running one ends, and only HATCH_REFUSALS trips ended that way stand hatching down."""
    from pokesim.gen2.breeding import HATCH_KEY, HATCH_REFUSALS, hatch_arrive
    from pokesim.gen2.menus import Storage, block_key
    from pokesim.gen2.standdown import standing_down
    eggs = [egg(30, box=0, position=0), egg(31, box=3, position=0)]
    policy, snapshot = setup(data, [mon(1, 100), mon(3, 40, position=1)], 1, stored=eggs)
    snapshot.owned = snapshot.owned - {eggs[0].species}
    for row in eggs:
        policy.blocked[block_key(Storage('WITHDRAW', row.position, 2), row.box)] = REFUSED_SHORTCUT.until(policy.clock)
    assert plan(policy, snapshot).key != 'collection_hatch_pc'
    for trip in range(HATCH_REFUSALS):
        # Each trip that ends this way met a refusal of its own, so its blocks end on a later frame.
        policy.clock += 1
        for row in eggs:
            policy.blocked[block_key(Storage('WITHDRAW', row.position, 2), row.box)] = REFUSED_SHORTCUT.until(policy.clock)
        policy.collection['hatch_fill'] = True
        assert hatch_arrive(policy, snapshot) == 'b' and policy.menu is None
        assert 'hatch_fill' not in policy.collection and 'hatch_ops' not in policy.collection
        assert standing_down(policy, HATCH_KEY) is (trip == HATCH_REFUSALS - 1)


def test_a_hatching_trip_replayed_from_a_restored_save_counts_its_refusal_once(data):
    """Restoring a save made while a trip was filling replayed the trip's one refusal, and the live count survives
    a load, so restoring the same save twice could stand all hatching down after one refusal. Each block counts
    once, by the frame it ends on, however often a restored save replays it."""
    import json
    from pokesim.gen2.breeding import HATCH_KEY, hatch_arrive
    from pokesim.gen2.menus import Storage, block_key
    from pokesim.gen2.standdown import standing_down
    eggs = [egg(30, box=0, position=0), egg(31, box=3, position=0)]
    policy, snapshot = setup(data, [mon(1, 100), mon(3, 40, position=1)], 1, stored=eggs)
    snapshot.owned = snapshot.owned - {eggs[0].species}
    policy.collection['hatch_fill'] = True
    saved = json.loads(json.dumps(policy.state_dict()))
    for row in eggs:
        policy.blocked[block_key(Storage('WITHDRAW', row.position, 2), row.box)] = REFUSED_SHORTCUT.until(policy.clock)
    for load in range(3):
        if load:
            policy.load_state_dict(json.loads(json.dumps(saved)))
            assert policy.collection['hatch_fill']
        assert hatch_arrive(policy, snapshot) == 'b' and 'hatch_fill' not in policy.collection
    assert not standing_down(policy, HATCH_KEY)


def test_a_give_refusal_replayed_from_a_restored_save_counts_once(data):
    """The same hole on the training side: a project restored from a save made before a refusal lacks that
    refusal in its record, so each restore counted the one live block again until the egg stood down."""
    import json
    from pokesim.gen2.menus import Give
    from pokesim.gen2.standdown import egg_key, standing_down
    from pokesim.gen2.training import ask, held_back
    policy, snapshot = egg_holder_trip(data, [egg(31, box=0, position=1)])
    ask(policy, policy.collection['training'], Give(data.items['LUCKY_EGG'], 1))
    saved = json.loads(json.dumps(policy.state_dict()))
    give = policy.menu
    policy.block(give, None)
    for load in range(3):
        if load:
            policy.load_state_dict(json.loads(json.dumps(saved)))
        project = policy.collection['training']
        assert held_back(policy, give, project, egg=True) == 'wait'
    assert not standing_down(policy, egg_key(project))


def test_with_no_share_in_the_save_a_tall_trainee_still_takes_the_egg(data):
    """Silver and Crystal lost their share, and the walk for a save without one returned before the egg."""
    lucky = data.items['LUCKY_EGG']
    party = [mon(1, 100), mon(3, tall(data), position=1)]
    policy, snapshot = setup(data, party, 1, bag=[(lucky, 1)])
    assert plan(policy, snapshot).key == 'collection_equip'
    assert task(policy, snapshot) == ('wait', ('Give', lucky, 1))
    party[1].held_item = lucky
    snapshot.items = ()
    snapshot.pockets['items'] = []
    goal = plan(policy, snapshot)
    assert goal.key == 'collection_train' and not goal.label.endswith('in the lead')
    # Below the line the walk is the one a save without a share always had.
    party[1].held_item, party[1].level = 0, tall(data) - 1
    snapshot.items = ((lucky, 1),)
    snapshot.pockets['items'] = list(snapshot.items)
    goal = plan(policy, snapshot)
    assert goal.key == 'collection_train' and goal.label.endswith('in the lead')


def test_a_give_keeps_its_goal_while_the_egg_is_in_neither_place(data):
    """The game takes a given item out of the bag a moment before the trainee holds it, 84 to 192 frames on
    Crystal and Silver. The picker read the bag in that window, found the egg nowhere and planned the walk, so
    the give's last frames went to the walk and the held item it handed over counted for neither goal."""
    from pokesim.gen2.training import stored_holder, trainee_slot
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    # A trainee that swaps its share for the egg, and one in a save with no share.
    for held in (share, 0):
        party = [mon(1, 100), mon(3, tall(data), held=held, position=1)]
        policy, snapshot = setup(data, party, 1, bag=[(lucky, 1)])
        assert plan(policy, snapshot).key == 'collection_equip'
        assert task(policy, snapshot) == ('wait', ('Give', lucky, 1))
        readers = trainee_slot(policy, snapshot), stored_holder(policy, snapshot)
        # The egg is out of the bag and the held byte is not written yet.
        snapshot.items = ()
        snapshot.pockets['items'] = []
        assert plan(policy, snapshot).key == 'collection_equip'
        # The other readers of the wanted item answer as they did before the give.
        assert (trainee_slot(policy, snapshot), stored_holder(policy, snapshot)) == readers
        party[1].held_item = lucky
        if held:
            snapshot.items = ((share, 1),)
            snapshot.pockets['items'] = list(snapshot.items)
        assert policy.menu.finished(snapshot)
        assert plan(policy, snapshot).key == 'collection_train'


def test_with_no_share_in_the_save_a_full_bag_is_tidied_before_the_egg_comes_out(data):
    lucky = data.items['LUCKY_EGG']
    rows = spare(data, 21)
    holder = mon(7, 40, held=lucky, box=2, position=4)
    party = [mon(1, 100), mon(3, tall(data), held=rows[0][0], position=1)]
    policy, snapshot = setup(data, party, 1, stored=[holder], bag=rows[1:])
    assert plan(policy, snapshot).key == 'collection_tidy'
    tidied(policy, snapshot)
    assert plan(policy, snapshot).key == 'collection_train_pc'


def test_a_share_fetch_saved_before_the_egg_restores_as_it_was(data):
    """A save from before the egg named only an Exp. Share holder under share_holder, and it reads the same."""
    from pokesim.gen2.training import egg_fetch, identity
    share, lucky = data.items['EXP_SHARE'], data.items['LUCKY_EGG']
    holder = mon(7, 40, held=share, box=2, position=4)
    party = [mon(1, 100), mon(3, tall(data) - 1, position=1)]
    policy, snapshot = setup(data, party, 1, stored=[holder])
    policy.collection['share_holder'] = identity(holder)
    assert plan(policy, snapshot).key == 'collection_train_pc'
    assert policy.collection['share_holder'] == identity(holder)
    # The trip withdraws that holder, and a stall there still sets the project aside, as before.
    assert not egg_fetch(policy, snapshot)
    assert task(policy, snapshot)[1][0] == 'ChangeBox'
    # A trainee tall enough for an egg in the bag takes it instead, and the old key clears once it holds it.
    policy.menu = None
    party[1].level = tall(data)
    snapshot.items = ((lucky, 1),)
    snapshot.pockets['items'] = list(snapshot.items)
    assert plan(policy, snapshot).key == 'collection_equip'
    party[1].held_item = lucky
    snapshot.items = ()
    snapshot.pockets['items'] = []
    assert plan(policy, snapshot).key == 'collection_train' and 'share_holder' not in policy.collection


def test_a_boxed_trainee_comes_out_as_a_setup_of_its_walk_and_costs_what_the_walk_does(data):
    """Gold, a 0.7.16 replay of a deep save: a roaming beast's team builder put its lead in the sixth slot over a
    Lv 39 trainee, and the training's PC step put the trainee back, 14 party moves in 18 game minutes until the
    roam's setups stood down. The step was priced at the PC with no walk on to the training map, half what the
    walk cost, so it outranked the roam's lead step while the walk itself lost to the roam. Bringing the trainee
    out is a setup of the walk (policy/state.py Goal.trip), so the step costs what the walk does."""
    from pokesim.gen2.collection import Rungs
    party = [mon(1 + i, 100, position=i) for i in range(4)] + [egg(5, position=4), mon(6, 100, position=5)]
    trainee = mon(7, 39, box=2, position=3)
    policy, snapshot = setup(data, [trainee], 0)
    snapshot.party, snapshot.stored = tuple(party), (trainee,)
    step = plan(policy, snapshot)
    assert step.key == 'collection_train_pc'
    rungs = Rungs(policy, snapshot)
    priced = rungs.travel(step)
    # The trainee comes out in the lead's slot, and the walk from the PC costs the same.
    trainee.box = None
    snapshot.party, snapshot.stored = (*party[:5], trainee), (party[5],)
    walk = plan(policy, snapshot)
    assert walk.key == 'collection_train' and priced == rungs.travel(walk) > 0
    assert (step.trip.key, step.trip.map_name) == (walk.key, walk.map_name)
