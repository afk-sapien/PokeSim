"""One medicine rule in Red, Blue and Yellow and in Gold, Silver and Crystal (planning/medicine.py)."""
from types import SimpleNamespace

import pytest

from battle_fakes import fight
from pokesim.policies.battle import choose_battle
from pokesim.strategy_data import ITEMS
from test_events import snap
from test_gen2_robustness import fight_menu, mon as gen2_mon, screen
from test_strategy import mon as gen1_mon
from tests.game_data import gen2_game

# Both hit for a set number in both generations: 40, and the user's level.
DRAGON_RAGE, SEISMIC_TOSS = 82, 69
GROWL = 45
POISONED, ASLEEP, BURNED, FROZEN, PARALYZED = 8, 2, 16, 32, 64
WHOLE_BAG = ('FULL_RESTORE', 'MAX_POTION', 'HYPER_POTION', 'SUPER_POTION', 'POTION')
CURES = ('FULL_RESTORE', 'FULL_HEAL', 'ANTIDOTE', 'AWAKENING', 'BURN_HEAL', 'ICE_HEAL', 'PARLYZ_HEAL')


def member(hp=150, level=50, status=0, max_hp=150, egg=False):
    return SimpleNamespace(hp=hp, level=level, status=status, max_hp=max_hp, egg=egg)


def gen1_item(party, bag, hit=GROWL, in_battle=2, foe_hp=300):
    mons = tuple(gen1_mon(hp=row.hp, max_hp=row.max_hp, level=row.level, status=row.status) for row in party)
    foe = gen1_mon(level=60, hp=foe_hp, max_hp=300, moves=(hit,), pp=(10,))
    found = choose_battle(snap(party=mons, in_battle=in_battle, items=tuple((ITEMS[name], 2) for name in bag)),
                          mons[0], foe, 0, can_switch=False)
    return (bag[found.index], found.target) if found.kind == 'item' else None


def gen2_policy(data, bag, party, hit=GROWL, in_battle=2, foe_hp=300, refused=(), **values):
    """A policy after its answer to the FIGHT menu, with the task it started in ``menu``."""
    from pokesim.gen2.menus import Remedy
    from pokesim.gen2.policy import Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key(), hold=0, gap=0)
    for name, slot in refused:
        policy.blocked[Remedy(data.items[name], slot, 2).key()] = 10 ** 9
    mons = [gen2_mon(hp=row.hp, max_hp=row.max_hp, level=row.level, status=row.status, egg=row.egg) for row in party]
    snapshot = screen(fight_menu('ZZZZ'), party=mons, in_battle=in_battle, enemy_level=60, enemy_hp=foe_hp,
                      enemy_max_hp=300, items=tuple((data.items[name], 2) for name in bag), **values)
    fields = {'wEnemyMonMoves': bytes((hit, 0, 0, 0))}
    fight(policy, snapshot, SimpleNamespace(byte=lambda name: 0, word=lambda name: 100,
                                            read=lambda name, size: fields.get(name, bytes(size))))
    return policy


def gen2_item(party, bag, **values):
    data = gen2_game('gold')
    task = gen2_policy(data, bag, party, **values).menu
    return task and (next(name for name in bag if data.items[name] == task.item), task.slot)


@pytest.fixture(params=[gen1_item, gen2_item], ids=['red', 'gold'])
def item(request):
    """(item name, party slot) of the medicine a battle turn uses, or None."""
    return request.param


@pytest.mark.parametrize('hp, hit, used', [
    (60, GROWL, None), (59, GROWL, 'POTION'), (59, DRAGON_RAGE, 'SUPER_POTION'), (59, SEISMIC_TOSS, 'HYPER_POTION')])
def test_a_battle_heals_under_two_fifths_with_the_cheapest_item_that_outdoes_the_next_hit(item, hp, hit, used):
    assert item([member(hp)], WHOLE_BAG, hit=hit) == (used and (used, 0))


def test_no_item_goes_on_a_fighter_the_next_hit_takes_back_down(item):
    assert item([member(59)], ('POTION',), hit=DRAGON_RAGE) is None
    assert item([member(20, max_hp=60)], WHOLE_BAG, hit=DRAGON_RAGE) is None


def test_a_small_wound_is_healed_with_the_item_that_wastes_least(item):
    # A Hyper Potion gives 170 HP too many here, and its price is higher as well.
    assert item([member(15, max_hp=45)], ('HYPER_POTION', 'SUPER_POTION', 'POTION')) == ('POTION', 0)
    assert item([member(59)], ('FULL_RESTORE', 'MAX_POTION')) == ('MAX_POTION', 0)


@pytest.mark.parametrize('status, cure', [
    (POISONED, 'ANTIDOTE'), (ASLEEP, 'AWAKENING'), (BURNED, 'BURN_HEAL'), (FROZEN, 'ICE_HEAL'), (PARALYZED, 'PARLYZ_HEAL')])
def test_a_status_takes_the_cheapest_cure(item, status, cure):
    assert item([member(status=status)], CURES) == (cure, 0)
    assert item([member(status=status)], CURES[:2]) == ('FULL_HEAL', 0)
    assert item([member(status=status)], CURES[:1]) == ('FULL_RESTORE', 0)


def test_the_last_fighter_close_to_falling_revives_the_strongest_fainted_fighter(item):
    party = [member(70), member(0, 48), member(0, 55), member(30, 20)]
    assert item(party, ('MAX_REVIVE', 'REVIVE'), hit=DRAGON_RAGE) == ('REVIVE', 2)
    assert item(party, ('MAX_REVIVE',), hit=DRAGON_RAGE) == ('MAX_REVIVE', 2)


def test_no_revive_while_a_fighter_stands_or_the_battler_is_healthy_or_its_attack_ends_the_foe(item):
    fallen, bag = member(0, 55), ('REVIVE',)
    assert item([member(70), fallen, member(40, 45)], bag, hit=DRAGON_RAGE) is None
    assert item([member(81), fallen], bag, hit=DRAGON_RAGE) is None
    assert item([member(70), fallen], bag, hit=DRAGON_RAGE, foe_hp=1) is None
    assert item([member(70), fallen], bag, hit=DRAGON_RAGE, in_battle=1) is None


def test_a_heal_that_helps_goes_before_a_revive(item):
    party = [member(50), member(0, 55)]
    assert item(party, ('REVIVE', 'HYPER_POTION'), hit=DRAGON_RAGE) == ('HYPER_POTION', 0)
    assert item(party, ('REVIVE', 'POTION'), hit=DRAGON_RAGE) == ('REVIVE', 1)


def test_an_egg_is_never_revived():
    party = [member(70, 8), member(0, 5, egg=True)]
    assert gen2_item(party, ('REVIVE',), hit=DRAGON_RAGE) is None


def test_a_refused_item_leaves_the_turn_to_the_next_one():
    party = [member(59), member(0, 55)]
    assert gen2_item(party, WHOLE_BAG, refused=[('POTION', 0)]) == ('SUPER_POTION', 0)
    refused = [('REVIVE', 1), ('POTION', 0)]
    assert gen2_item(party, ('REVIVE', 'POTION'), hit=SEISMIC_TOSS, refused=refused) is None


def test_no_item_is_used_where_the_battle_forbids_them():
    """The Battle Tower refuses every item, and a catch that can end the battle gets its ball first."""
    data = gen2_game('gold')
    party, bag = [member(10, status=POISONED)], (*WHOLE_BAG, *CURES[1:])
    assert gen2_policy(data, bag, party).menu is not None
    crystal = gen2_game('crystal')
    tower = crystal.map_ids['BATTLE_TOWER_BATTLE_ROOM']
    assert gen2_policy(crystal, bag, party, map=tower).menu is None


def test_a_battler_out_of_attacking_pp_takes_an_elixir_before_a_potion():
    data = gen2_game('gold')
    from pokesim.gen2.policy import Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key(), hold=0, gap=0)
    dry = gen2_mon(hp=10, pp=(0, 30, 0, 0))
    snapshot = screen(fight_menu('ZZZZ'), party=[dry],
                      items=((data.items['HYPER_POTION'], 1), (data.items['MAX_ELIXER'], 1)))
    fight(policy, snapshot, SimpleNamespace(byte=lambda name: 0))
    assert (policy.menu.item, policy.menu.slot) == (data.items['MAX_ELIXER'], 0)


def test_the_cheapest_cure_is_used_between_the_league_rooms():
    from pokesim.gen2.policy import Policy
    data = gen2_game('gold')
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.level_lead = lambda snapshot: None
    policy._teach_field_move = policy._wants_iron_tail = policy.league_items = lambda snapshot: False
    policy.in_league = lambda snapshot: True

    def cure(*bag, status=PARALYZED):
        policy.menu = None
        started = policy._team_step(screen(fight_menu('ZZZZ'), party=[gen2_mon(hp=0), gen2_mon(status=status)],
                                           in_battle=0, items=tuple((data.items[name], 1) for name in bag)))
        return started and (policy.menu.item, policy.menu.slot)
    assert cure('FULL_RESTORE', 'FULL_HEAL', 'PARLYZ_HEAL') == (data.items['PARLYZ_HEAL'], 1)
    assert cure('FULL_RESTORE', 'FULL_HEAL') == (data.items['FULL_HEAL'], 1)
    assert cure('FULL_RESTORE') == (data.items['FULL_RESTORE'], 1)
    assert not cure('FULL_RESTORE', status=0)
