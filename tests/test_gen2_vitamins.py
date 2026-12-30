"""The best copy of a species gets the vitamins in the bag before it trains toward level 100 (gen2/vitamins.py)."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from pokecore.shortcuts import Done

from pokesim.events import Event
from pokesim.gen2 import journal, kinds, menus, training, vitamins
from pokesim.gen2.ledger import units
from pokesim.invariants import menu_task
from pokesim.pcvalue import Entry, Inputs, rate
from tests.game_data import gen2_game

MACHAMP = 68


def mon(level=50, dvs=(8, 8, 8, 8, 8), stat_exp=(0,) * 5, box=None, **extra):
    return SimpleNamespace(**{'species': MACHAMP, 'level': level, 'dvs': dvs, 'stat_exp': stat_exp, 'box': box, 'egg': False,
                              'trainer_id': 7, 'held_item': 0, 'name': 'Machamp', 'nick': 'MACHAMP', 'experience': level ** 3, **extra})


@pytest.fixture
def world():
    data = gen2_game('crystal')

    def start(party, stored=(), items=(('PROTEIN', 5),), project=True):
        snapshot = SimpleNamespace(party=tuple(party), stored=tuple(stored), data=data, in_battle=0,
                                   items=tuple((data.items[name], count) for name, count in items))
        snapshot.pockets = {'items': snapshot.items}
        rows = rate([Entry(None if one.box is None else (one.box, i), (one.species, 0), one.name, one.level, one.experience,
                           one.dvs, one.stat_exp, record=one) for i, one in enumerate((*party, *stored))],
                    Inputs(rarity=lambda dex, dvs: 1 / (1 + sum(dvs)), evolutions={}, owned=frozenset(range(1, 252))))
        policy = SimpleNamespace(data=data, collection={}, pc_rated=lambda snapshot: rows,
                                 goal=SimpleNamespace(key='collection_train'))
        if project:
            policy.collection['training'] = turn(party[0], postgame=True)
        return policy, snapshot
    return start


def turn(mon, **fields):
    return kinds.project({'identity': training.identity(mon), 'species': MACHAMP, 'target': MACHAMP, 'item': None,
                          'terminal': True, 'level_goal': 100, **fields})


def test_the_copy_that_leads_its_species_gets_them_once_a_turn(world):
    policy, snapshot = world([mon()])
    walk, policy.goal = policy.goal, SimpleNamespace(key='gift_hm05')
    assert vitamins.offer(policy, snapshot) is None, 'other work goes first'
    policy.goal = walk
    task = vitamins.offer(policy, snapshot)
    assert (type(task), task.slot) == (menus.Vitamins, 0)
    assert vitamins.offer(policy, snapshot) is None


@pytest.mark.parametrize('change', [
    dict(stored=[mon(dvs=(15,) * 5, box=0)]),                   # Another copy is better.
    dict(items=()), dict(items=(('CALCIUM', 3),), full=True),   # Nothing it can still take.
    dict(project=False), dict(level=100)])
def test_no_other_pokemon_gets_any(world, change):
    full, level = change.pop('full', False), change.pop('level', 50)
    policy, snapshot = world([mon(level, stat_exp=(0, 0, 0, 0, 25600 if full else 0))], **change)
    assert vitamins.offer(policy, snapshot) is None


def test_a_trained_copy_that_would_lose_its_place_to_it_keeps_it_from_getting_any(world):
    trained = mon(40, (7,) * 5, (30000,) * 5, box=0)
    assert vitamins.offer(*world([mon()], [trained])) is None
    # One with a higher level keeps its place.
    assert vitamins.offer(*world([mon()], [mon(100, (7,) * 5, (30000,) * 5, box=0)])) is not None


def test_a_training_for_an_evolution_gives_none(world):
    policy, snapshot = world([mon()])
    policy.collection['training'] = turn(snapshot.party[0])
    assert vitamins.offer(policy, snapshot) is None


def test_the_tidy_leaves_them_in_the_bag(world):
    _, snapshot = world([mon()])
    assert [unit.value for unit in units(snapshot.data, snapshot)] == [float('inf')]


class Use:
    """Core's shortcut, which takes one copy out of the bag and adds what the cartridge adds."""

    def __init__(self, item, slot, **options):
        self.item, self.pressed = item, False

    def step(self, memory, ui=None):
        if not self.pressed:
            self.pressed = True
            return 'a'
        world, constant = Use.world, {number: name for name, number in Use.world.data.items.items()}
        world.items = tuple((item, count - (item == self.item)) for item, count in world.items if (item, count) != (self.item, 1))
        stat, values = vitamins.STATS[constant[self.item]], list(world.party[0].stat_exp)
        assert values[stat] < vitamins.LIMIT, 'the cartridge would refuse it'
        values[stat] += 2560
        world.party[0].stat_exp = tuple(values)
        return Done('Used the requested item.', True, True)


def test_all_of_them_go_in_one_visit_up_to_the_last_the_cartridge_takes(world, monkeypatch):
    screens = ['bag']
    monkeypatch.setattr(menus, 'UseInBag', Use)
    monkeypatch.setattr(menus, 'current_screen', lambda memory, version: screens[-1])
    policy, snapshot = world([mon(stat_exp=(0, 25599, 0, 0, 5000))], items=(('PROTEIN', 5), ('IRON', 99), ('CALCIUM', 2)))
    Use.world, task, buttons, told = snapshot, vitamins.offer(policy, snapshot), [], []
    mem = SimpleNamespace(memory=None, data=snapshot.data)
    world, uses = SimpleNamespace(menu=task, goal=None, task_key=lambda menu: menu.key()), []
    for _ in range(60):
        button = task.step(snapshot, mem)
        if (use := menu_task(world))[0] is not None:
            uses.append(use)
        told += journal.fed(task, snapshot, Event)
        if button is None:
            break
        buttons.append(button)
        if button == 'b':
            screens.append('overworld')
    assert button is None and buttons.count('b') == 1
    # The alarm for a task held too long or started too often sees 13 short ones.
    assert len({id(ref) for ref, _ in uses}) == len({key for _, key in uses}) == 13
    assert snapshot.party[0].stat_exp == (0, 28159, 25600, 0, 10120)
    assert [(event.type, event.title) for event in told] == [('item', 'Machamp got 1 Protein, 10 Iron and 2 Calcium')]


def test_the_pc_stop_for_a_trainee_stores_what_no_plan_uses(world):
    boxed = mon(box=0, position=0)
    policy, snapshot = world([mon(dvs=(1,) * 5)], [boxed], [('SACRED_ASH', 2), ('GOLD_LEAF', 3), ('X_ACCURACY', 1)])
    snapshot.active_box, items = 0, snapshot.data.items
    policy.collection['training'] = turn(boxed)
    policy.goal, refused = SimpleNamespace(key='collection_train_pc'), set()
    policy.allowed = lambda task, snapshot: getattr(task, 'item', None) not in refused
    stored = []
    for _ in range(3):
        training.arrive(policy, snapshot)
        stored.append(policy.menu)
        refused.add(getattr(policy.menu, 'item', None))
    assert stored[:2] == [menus.PutAway(items['GOLD_LEAF'], 3), menus.PutAway(items['X_ACCURACY'], 1)]
    # With the item PC full the training goes on.
    assert isinstance(stored[2], menus.Storage)


def test_a_visit_under_way_goes_on_after_a_reload(world):
    policy, snapshot = world([mon()])
    task = vitamins.offer(policy, snapshot)
    task.given = {'PROTEIN': 2}
    again = menus.restore(menus.TASKS['Vitamins'], replace(task).__dict__)
    assert again.given == {'PROTEIN': 2} and again.slot == 0
