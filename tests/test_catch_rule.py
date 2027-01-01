"""Every path that throws a ball at an owned species asks the PC's one catch rule (pcvalue.verdict)."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim import pcvalue
from pokesim.policies.battle import W_ENEMY_MON, choose_battle, useful_capture
from pokesim.policies.collection import Collection
from pokesim.policies.strategic import StrategicPolicy
from pokesim.runtime.supervision import Supervisor
from pokesim.screen import Screen
from battle_fakes import fight
from tests.game_data import gen2_game
from test_capture_diversity import collection, sid
from test_level100_priority import individual, postgame
from test_strategy import menu, mon


@pytest.fixture
def refuse(monkeypatch):
    """Make the PC refuse every new copy, so a path that still catches has skipped verdict."""
    def use():
        monkeypatch.setattr(pcvalue, 'verdict', lambda *args, **kwargs: pcvalue.Worth(False, 'Spare'))
    return use


def wild(dvs=b'\xff\xff'):
    mem = bytearray(0x10000)
    mem[W_ENEMY_MON + 12:W_ENEMY_MON + 14] = dvs
    return mem


def test_gen1_incidental_catch_asks_verdict(refuse):
    policy, state, mem = StrategicPolicy(7), collection(stored_pokemon=()), wild()
    enemy = mon(species=sid(67), types=(1, 1), level=41, hp=1, moves=(), pp=())
    keeps = policy._keeps(state, sid(67), mem)
    assert useful_capture(state, sid(67), 41, keeps=keeps)
    assert choose_battle(state, state.party[0], enemy, 0, keeps=keeps).kind == 'item'
    refuse()
    assert not useful_capture(state, sid(67), 41, keeps=keeps)
    assert choose_battle(state, state.party[0], enemy, 0, keeps=keeps).kind != 'item'


@pytest.mark.parametrize('kind', ['dv_hunt', 'repeat', 'returned'])
def test_gen1_hunts_and_returned_legendaries_ask_verdict(refuse, kind):
    c = Collection()
    species = sid(150) if kind == 'returned' else sid(10)
    c.project = {'species': species, 'method': 'grass', 'repeat': True, 'dv_hunt': kind == 'dv_hunt', 'map': 51}
    c.returned_legendaries = {150} if kind == 'returned' else set()
    s = postgame(party=(individual(100, 1), replace(individual(5, 2), species=species)), in_battle=1)
    assert c.repeat_target(species, 51, s, (15,) * 5) == species
    refuse()
    assert c.repeat_target(species, 51, s, (15,) * 5) is None


def test_gen1_safari_catch_asks_verdict(refuse):
    policy = StrategicPolicy(7)
    state = collection(stored_pokemon=(), enemy_species=sid(67), enemy_level=41)
    memory = menu({12: 'BALL', 14: 'ROCK'}, (1, 12), top=(1, 12))
    assert policy._dispatch(state, Screen(memory), 'safari', memory)[0].button == 'a'
    refuse()
    assert policy._dispatch(state, Screen(memory), 'safari', memory)[0].button == 'right'


def test_gen1_a_missing_entry_takes_the_last_place_but_not_the_one_of_the_day_cares_pokemon():
    from pokesim.emulator import Emulator
    # A full party and one free box slot, with nothing boxed that may go.
    party = tuple(mon(level=50) for _ in range(6))
    state = collection(party=party, stored_pokemon=(), box_counts=(20,) * 11 + (19,), active_box=11,
                       boxed_pokemon=((sid(1), 50),) * 19)
    policy, mem = StrategicPolicy(7), wild()
    enemy = mon(species=sid(25), types=(23, 23), level=30, hp=1, moves=(), pp=())
    assert policy._reserve(state, sid(25), mem)() and not policy.boxes_full
    assert not policy._reserve(replace(state, owned=state.owned | {25}), sid(25), mem)()
    state = replace(state, daycare=party[0])
    reserve = policy._reserve(state, sid(25), mem)
    assert choose_battle(state, party[0], enemy, 0, collect_missing=True).kind == 'item'
    assert choose_battle(state, party[0], enemy, 0, collect_missing=True, reserve=reserve).kind != 'item'
    emulator = SimpleNamespace(paused=False, manual_mode=False, stall=None, loop_guard=None, policy=policy, snapshot=state,
                               supervisor=Supervisor(), play_clock=SimpleNamespace(frames=0))
    assert policy.boxes_full and Emulator.help_request(emulator, {'action': 'battle'})['reason'] == pcvalue.BOXES_FULL
    roomy = replace(state, box_counts=(20,) * 11 + (18,), boxed_pokemon=((sid(1), 50),) * 18)
    assert choose_battle(roomy, party[0], enemy, 0, collect_missing=True,
                         reserve=policy._reserve(roomy, sid(25), mem)).kind == 'item'
    assert not policy.boxes_full and Emulator.help_request(SimpleNamespace(**{**vars(emulator), 'snapshot': roomy}), {}) is None


def test_gen1_a_trainers_missing_species_never_asks_for_room():
    from pokesim.emulator import Emulator
    # The missing species belongs to a trainer, so no ball can be thrown.
    party = tuple(mon(level=50) for _ in range(6))
    state = collection(party=party, stored_pokemon=(), box_counts=(20,) * 11 + (19,), active_box=11,
                       boxed_pokemon=((sid(1), 50),) * 19, in_battle=2)
    policy, mem = StrategicPolicy(7), wild()
    enemy = mon(species=sid(25), types=(23, 23), level=30, hp=1, moves=(), pp=())
    choose_battle(state, party[0], enemy, 0, collect_missing=True, keeps=policy._keeps(state, sid(25), mem),
                  reserve=policy._reserve(state, sid(25), mem))
    emulator = SimpleNamespace(paused=False, manual_mode=False, stall=None, loop_guard=None, policy=policy, snapshot=state,
                               supervisor=Supervisor(), play_clock=SimpleNamespace(frames=0))
    assert not policy.boxes_full and Emulator.help_request(emulator, {'action': 'battle'}) is None


def test_gen1_a_trainers_copy_never_closes_a_legendary_return(refuse):
    c = Collection()
    c.returned_legendaries = {150}
    s = postgame(party=(individual(100, 1),), in_battle=2)
    refuse()
    c.repeat_target(sid(150), 51, s, (15,) * 5)
    assert c.returned_legendaries == {150} and not getattr(c, 'declined_returns', set())


@pytest.fixture(scope='module')
def real_data():
    return gen2_game('crystal')


@pytest.mark.parametrize('reason', ['requested', 'returned'])
def test_gen2_battle_catch_of_an_owned_species_asks_verdict(refuse, real_data, reason):
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.release import keeps_another
    policy = Policy(real_data)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    if reason == 'requested':
        policy.collection['prerequisites'] = [157]
    else:
        policy.returned = {157}
    snapshot = SimpleNamespace(party=(), stored=(), text='FIGHT', tiles=(), map=real_data.map_ids['ROUTE_36'],
        in_battle=1, enemy_species=157, enemy_level=40, enemy_hp=1, enemy_max_hp=60, owned={157}, can_catch=True, badges=65535,
        money=10000, pockets={'balls': [(real_data.items['POKE_BALL'], 20)]}, bug_contest=False, box_counts=(0,) * 14)
    mem = SimpleNamespace(byte=lambda name: 0, read=lambda name, size: b'\xff' * size)
    throw = ('Throw', real_data.items['POKE_BALL'])
    assert keeps_another(policy, snapshot, 157, dvs=(15,) * 5)
    assert fight(policy, snapshot, mem).button == throw
    refuse()
    assert not keeps_another(policy, snapshot, 157, dvs=(15,) * 5)
    assert fight(policy, snapshot, mem).button != throw


@pytest.mark.parametrize('reason', ['requested', 'returned'])
def test_gen2_a_legendary_trip_leaves_a_better_copy_of_an_owned_species(real_data, reason):
    # The copy could fill the party or the box, and the storage goal after it walks back to a PC first.
    from pokesim.gen2.policy import Policy
    from pokesim.planning.stance import HUNT
    policy = Policy(real_data)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    if reason == 'requested':
        policy.collection['prerequisites'] = [157]
    else:
        policy.returned = {157, 249}
    snapshot = SimpleNamespace(party=(), stored=(), text='FIGHT', tiles=(), map=real_data.map_ids['ROUTE_41'],
        in_battle=1, enemy_species=157, enemy_level=40, enemy_hp=1, enemy_max_hp=60, owned={157, 249}, can_catch=True, badges=65535,
        money=10000, pockets={'balls': [(real_data.items['POKE_BALL'], 20)]}, bug_contest=False, box_counts=(0,) * 14)
    mem = SimpleNamespace(byte=lambda name: 0, read=lambda name, size: b'\xff' * size)
    throw = ('Throw', real_data.items['POKE_BALL'])
    assert fight(policy, snapshot, mem).button == throw
    policy.goal = SimpleNamespace(key='legend_lugia', kind=HUNT)
    assert fight(policy, snapshot, mem).button != throw
    if reason == 'returned':
        lugia = SimpleNamespace(**{**vars(snapshot), 'map': real_data.map_ids['WHIRL_ISLAND_LUGIA_CHAMBER'],
                                   'enemy_species': 249, 'enemy_max_hp': 200, 'roamers': ()})
        assert fight(policy, lugia, mem).button == throw


def test_gen2_a_missing_entry_takes_the_last_place_but_not_the_one_of_the_day_cares_pokemon(real_data):
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.release import room
    policy = Policy(real_data)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    # Nothing boxed may go, as when every box holds only copies.
    floor = pcvalue.Entry((0, 0), (16, 0), 'Pidgey', 5, dvs=(8,) * 5)
    policy.pc_rated = lambda snapshot, extra=(): pcvalue.rate([floor, *extra])
    from pokecore.gen2.ram import Mon
    party = (Mon(16, 'PIDGEY', 50, 150, 150, 0, 0, (33, 0, 0, 0), (35, 0, 0, 0), (0,) * 4,
                 (150, 80, 80, 80, 80, 80), 125000, (8,) * 4, (0,) * 5, 1, 70),) * 6
    snapshot = SimpleNamespace(party=party, stored=(), text='FIGHT', tiles=(), map=real_data.map_ids['ROUTE_36'],
        in_battle=1, enemy_species=157, enemy_level=40, enemy_hp=1, enemy_max_hp=60, owned={16}, can_catch=True, badges=65535,
        money=10000, box_counts=(20,) * 13 + (19,), active_box=13, pockets={'balls': [(real_data.items['POKE_BALL'], 20)]},
        bug_contest=False)
    mem = SimpleNamespace(byte=lambda name: 0, read=lambda name, size: b'\xff' * size)
    throw = ('Throw', real_data.items['POKE_BALL'])
    assert room(policy, snapshot) == 1
    assert fight(policy, snapshot, mem).button == throw and not policy.boxes_full
    # So may a shiny of a species in the Pokédex.
    snapshot.owned, snapshot.enemy_shiny, snapshot.roamers, snapshot.event = {16, 157}, True, (), lambda flag: True
    shiny = SimpleNamespace(byte=mem.byte, read=lambda name, size: b'\x2a\xaa' if name == 'wEnemyMonDVs' else b'\xff' * size)
    assert fight(policy, snapshot, shiny).button == throw
    snapshot.owned, snapshot.enemy_shiny = {16}, False
    snapshot.daycare = (party[0], None)
    assert fight(policy, snapshot, mem).button != throw and policy.boxes_full
    assert pcvalue.boxes_full(policy.boxes_full, room(policy, snapshot))
    spare = pcvalue.Entry((0, 1), (16, 0), 'Pidgey', 5, dvs=(1,) * 5)
    policy.pc_rated = lambda snapshot, extra=(): pcvalue.rate([floor, spare, *extra])
    assert fight(policy, snapshot, mem).button == throw and not policy.boxes_full
