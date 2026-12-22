"""Gen 2 NPC trades and the data-driven Pokédex status table."""
import os
from types import SimpleNamespace

import pytest

from pokesim.gen2 import npc_trades
from pokesim.gen2.policy import Goal
from pokesim.gen2.npc_trades import TRADES, Trade, candidate, completed, worth_trading


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real_data(request):
    from pokesim.gen2.data import GameData
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


# pret data/events/npc_trades.asm, in wTradeFlags bit order.
PRET = {
    'gold': [('MIKE', 'Drowzee', 'Machop'), ('KYLE', 'Bellsprout', 'Onix'), ('TIM', 'Krabby', 'Voltorb'),
             ('EMY', 'Dragonair', 'Rhydon'), ('CHRIS', 'Gloom', 'Rapidash'), ('KIM', 'Chansey', 'Aerodactyl')],
    'crystal': [('MIKE', 'Abra', 'Machop'), ('KYLE', 'Bellsprout', 'Onix'), ('TIM', 'Krabby', 'Voltorb'),
                ('EMY', 'Dragonair', 'Dodrio'), ('CHRIS', 'Haunter', 'Xatu'), ('KIM', 'Chansey', 'Aerodactyl'),
                ('FOREST', 'Dugtrio', 'Magneton')],
}
PRET['silver'] = PRET['gold']


def test_trade_table_matches_pret(real_data):
    rows = [(trade.npc.upper(), real_data.species[trade.request]['name'], real_data.species[trade.give]['name'])
            for trade in TRADES[real_data.game]]
    assert rows == PRET[real_data.game]
    assert [trade.index for trade in TRADES[real_data.game]] == list(range(len(rows)))
    assert all(trade.map_name in real_data.map_ids for trade in TRADES[real_data.game])
    assert TRADES['silver'] == TRADES['gold']


def mon(species, *, level=10, box=None, position=None, held=0, moves=(33,), gender='Male', egg=False, dvs=None):
    return SimpleNamespace(species=species, level=level, box=box, position=position, held_item=held,
                           moves=list(moves), gender=gender, egg=egg, trainer_id=1, dvs=dvs or (level,) * 4)


def dvs(attack, defense, speed, special):
    """Five DVs with the HP DV the game derives, so the copy has a trade key."""
    hp = (attack & 1) << 3 | (defense & 1) << 2 | (speed & 1) << 1 | special & 1
    return hp, attack, defense, speed, special


SHINY, PERFECT = dvs(10, 10, 10, 10), dvs(15, 15, 15, 15)


KYLE = TRADES['gold'][1]
EMY = TRADES['gold'][3]
# No water HM is owned in these states, so the candidate reads no species' machines.
DATA = SimpleNamespace(species={})


def no_hms(flag):
    return False


def test_candidate_prefers_a_spare_party_copy_and_never_a_needed_one():
    cutter = mon(69, level=5, moves=(15,))
    boxed = mon(69, level=3, box=0, position=0)
    holding = mon(69, level=4, held=7)
    data = SimpleNamespace(species={}, item_attributes={7: {'pocket': 'ITEM'}})
    snapshot = SimpleNamespace(party=[mon(155), cutter, holding], stored=[boxed], event=no_hms, items=(), pockets={})
    # The only Cut user stays and an item holder goes last, so the boxed copy is the one to bring.
    assert candidate(data, snapshot, KYLE) is boxed
    spare = mon(69, level=8)
    snapshot.party.append(spare)
    assert candidate(data, snapshot, KYLE) is spare


@pytest.mark.parametrize('dvs', [SHINY, PERFECT], ids=['shiny', 'perfect'])
def test_candidate_never_gives_a_shiny_or_perfect_dv_copy(dvs):
    snapshot = SimpleNamespace(party=[mon(155), mon(69, level=5, dvs=dvs)], stored=[], event=no_hms)
    assert candidate(DATA, snapshot, KYLE) is None
    spare = mon(69, level=30, box=0, position=0)
    snapshot.stored.append(spare)
    assert candidate(DATA, snapshot, KYLE) is spare


def kyle_policy(**fields):
    data = SimpleNamespace(symbols={'wTradeFlags': [0, 0]}, game='gold', species={n: {'name': n} for n in range(252)})
    return SimpleNamespace(data=data, demand={}, collection={}, person=lambda snapshot, key, *rest: key,
                           storage_goal=lambda snapshot: None, allowed=lambda task, snapshot: True, **fields)


@pytest.mark.parametrize('kept_by', ['owner', 'plan'])
def test_journey_and_arrival_never_give_a_copy_the_owner_or_a_plan_keeps(monkeypatch, kept_by):
    from pokesim.gen2.release import _keys
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    bellsprout = mon(69, dvs=dvs(5, 6, 7, 8))
    assert _keys(bellsprout)[0]
    snapshot = SimpleNamespace(party=(mon(155), bellsprout), stored=(), owned=frozenset(), event=no_hms)
    mem, goal = SimpleNamespace(memory=b''), lambda key, *rest: key
    assert npc_trades.journey(kyle_policy(), snapshot, mem, goal) == 'collection_npc_trade'
    if kept_by == 'owner':
        policy = kyle_policy(trade_preferences=lambda: {_keys(bellsprout)[0]: {'state': 'locked'}})
    else:
        policy = kyle_policy()
        policy.collection['breeding'] = {'parents': [[bellsprout.trainer_id, list(bellsprout.dvs)]]}
    assert npc_trades.journey(policy, snapshot, mem, goal) is None
    # A trade goal set before the copy was kept stops at the partner instead of handing it over.
    policy.goal, policy.collection['npc_trade'] = SimpleNamespace(key='collection_npc_trade'), KYLE.index
    assert npc_trades.arrive(policy, snapshot) == 'b'


def test_trade_requests_ask_for_another_copy_when_the_held_one_is_kept(monkeypatch):
    from pokesim.gen2.release import _keys
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    data = SimpleNamespace(symbols={'wTradeFlags': [0, 0]}, game='gold', encounters=[{'species': 69}])
    owned = frozenset(range(1, 252)) - {95}
    locked = mon(69, dvs=dvs(5, 6, 7, 8))
    policy = SimpleNamespace(data=data, trade_preferences=lambda: {_keys(locked)[0]: {'state': 'locked'}})
    alone = SimpleNamespace(owned=owned, party=(locked,), stored=(), event=no_hms)
    assert npc_trades.plan(policy, alone, b'')[0] == {69}
    shiny = SimpleNamespace(owned=owned, party=(mon(69, dvs=SHINY),), stored=(), event=no_hms)
    assert npc_trades.plan(SimpleNamespace(data=data), shiny, b'')[0] == {69}
    spare = SimpleNamespace(owned=owned, party=(locked, mon(69, level=12, dvs=dvs(9, 6, 7, 8))), stored=(), event=no_hms)
    assert not npc_trades.plan(policy, spare, b'')[0]


def test_trade_requests_ask_for_a_species_whose_only_copy_is_the_sole_field_mover(monkeypatch):
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    policy = kyle_policy()
    policy.data.encounters = [{'species': 69}]
    cutter = mon(69, level=20, moves=(15,), dvs=dvs(5, 6, 7, 8))
    snapshot = SimpleNamespace(owned=frozenset(range(1, 252)) - {95}, party=(mon(155), cutter), stored=(), event=no_hms)
    assert candidate(policy.data, snapshot, KYLE) is None
    assert npc_trades.plan(policy, snapshot, b'')[0] == {69}
    # The request ends with the first copy that may go, and that copy keeps a plan role until the trade.
    caught = mon(69, level=5, dvs=dvs(1, 2, 3, 4))
    snapshot.party = (*snapshot.party, caught)
    assert npc_trades.plan(policy, snapshot, b'')[0] == frozenset()
    assert npc_trades.plan(policy, snapshot, b'')[1] == [[[1, list(caught.dvs)], 69]]


ITEM, FLOWER_MAIL = 7, 0x9E


def holder_state(held, bag=()):
    policy = kyle_policy(menu=None, goal=SimpleNamespace(key='collection_npc_trade'))
    policy.data.encounters = [{'species': 69}]
    policy.data.item_attributes = {item: {'pocket': 'ITEM'} for item in range(256)}
    policy.collection['npc_trade'] = KYLE.index
    holder = mon(69, held=held, dvs=dvs(5, 6, 7, 8))
    return policy, holder, SimpleNamespace(owned=frozenset(range(1, 252)) - {95}, party=(mon(155), holder), stored=(),
                                           event=no_hms, items=tuple(bag), pockets={'items': tuple(bag)})


def test_a_trade_takes_the_item_off_its_only_copy_first(monkeypatch):
    from pokesim.gen2.menus import Take
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    policy, holder, snapshot = holder_state(ITEM)
    mem, goal = SimpleNamespace(memory=b''), lambda key, *rest: key
    assert npc_trades.journey(policy, snapshot, mem, goal) == 'collection_npc_trade'
    assert npc_trades.plan(policy, snapshot, b'')[0] == frozenset()
    assert npc_trades.arrive(policy, snapshot) == 'wait'
    assert isinstance(policy.menu, Take) and policy.menu.slot == 1
    holder.held_item = 0
    snapshot.party = tuple(snapshot.party)
    assert npc_trades.arrive(policy, snapshot) == 'a' and policy.menu == Trade(1, KYLE.index)
    # A copy that holds nothing goes first, whatever the levels.
    holder.held_item, spare = ITEM, mon(69, level=50, box=0, position=0)
    snapshot.stored = (spare,)
    assert candidate(policy.data, snapshot, KYLE) is spare


@pytest.mark.parametrize('held, bag', [(ITEM, [(item, 1) for item in range(20, 40)]), (FLOWER_MAIL, [])],
                         ids=['full bag', 'mail'])
def test_trade_requests_ask_for_a_species_whose_only_copy_holds_an_item_that_stays_on(monkeypatch, held, bag):
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    policy, _, snapshot = holder_state(held, bag)
    assert candidate(policy.data, snapshot, KYLE) is None
    assert npc_trades.plan(policy, snapshot, b'')[0] == {69}


def test_a_boxed_copy_with_no_way_out_neither_hides_a_party_copy_nor_is_reserved(monkeypatch):
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    policy, holder, snapshot = holder_state(ITEM)
    mem, goal = SimpleNamespace(memory=b''), lambda key, *rest: key
    boxed = mon(69, level=5, box=0, position=0, dvs=dvs(4, 6, 7, 8))
    snapshot.party = (*(mon(155) for _ in range(5)), holder)
    snapshot.stored, snapshot.box_counts = (boxed,), (20,) * 14
    # Nothing can leave the full party for a box, so the boxed copy stays where it is.
    assert npc_trades.plan(policy, snapshot, b'')[1] == [[[holder.trainer_id, list(holder.dvs)], 69]]
    assert npc_trades.journey(policy, snapshot, mem, goal) == 'collection_npc_trade'
    snapshot.party = tuple(mon(155) for _ in range(6))
    assert npc_trades.plan(policy, snapshot, b'')[1] == []
    # A free slot in any box lets it out again.
    snapshot.box_counts = (20,) * 13 + (19,)
    assert npc_trades.plan(policy, snapshot, b'')[1] == [[[boxed.trainer_id, list(boxed.dvs)], 69]]


def test_a_refused_item_take_is_not_asked_again_until_its_block_ends(monkeypatch):
    from pokesim.gen2.menus import Take, block_key
    from pokesim.gen2.policy.menus import MenuPart
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    policy, _, snapshot = holder_state(ITEM)
    snapshot.active_box = 0
    policy.blocked, policy.clock = {block_key(Take(1), 0): 3600}, 0
    policy.allowed = lambda task, shown: MenuPart.allowed(policy, task, shown)
    policy.unlisted_box = MenuPart.unlisted_box
    mem, goal = SimpleNamespace(memory=b''), lambda key, *rest: key
    assert npc_trades.arrive(policy, snapshot) == 'b' and policy.menu is None
    assert npc_trades.journey(policy, snapshot, mem, goal) is None
    # The copy still waits for its trade, so no hunt asks for another.
    assert npc_trades.plan(policy, snapshot, b'')[0] == frozenset()
    policy.clock = 3600
    assert npc_trades.journey(policy, snapshot, mem, goal) == 'collection_npc_trade'
    assert npc_trades.arrive(policy, snapshot) == 'wait' and isinstance(policy.menu, Take)


def test_a_request_for_another_copy_opens_the_hunt_and_the_catch_when_the_only_copy_is_kept(real_data, monkeypatch):
    # The trade refuses the only held copy (a shiny here), so it asks for another catch. The collection
    # records that ask, and the Pokédex hunt and the wild battle must both act on it.
    from battle_fakes import fight
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Policy
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    kyle = TRADES[real_data.game][1]
    policy = Policy(real_data)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    shiny = SimpleNamespace(**vars(mon(kyle.request, level=12, box=1, position=0, dvs=SHINY)), experience=1728,
                            stat_exp=(0,) * 5, name='SHINY')
    snapshot = SimpleNamespace(party=(), stored=(shiny,), owned=frozenset(range(1, 252)) - {kyle.give}, text='FIGHT',
                               tiles=(), map=real_data.map_ids['ROUTE_36'], in_battle=1, enemy_species=kyle.request,
                               enemy_level=10, enemy_hp=1, enemy_max_hp=30, can_catch=True, badges=65535, money=10000,
                               pockets={'balls': [(real_data.items['POKE_BALL'], 20)]}, bug_contest=False,
                               box_counts=(0, 1) + (0,) * 12, active_box=0, items=(), event=no_hms)
    asked = npc_trades.plan(policy, snapshot, b'')[0]
    assert asked == {kyle.request}
    policy.collection['prerequisites'] = policy.collection['npc_requests'] = sorted(asked)
    mem = SimpleNamespace(byte=lambda name: 0, read=lambda name, size: b'\xff' * size)
    hunted = collection.own_wanted(policy, snapshot, kyle.request)
    thrown = fight(policy, snapshot, mem).button == ('Throw', real_data.items['POKE_BALL'])
    assert (hunted, thrown) == (True, True)


MALE, FEMALE = dvs(12, 3, 4, 5), dvs(1, 3, 4, 5)


def partner_policy(species, copies, requests):
    """A policy whose PC holds ``copies`` of ``species`` under ``requests``, and the snapshot it reads."""
    names = {147: 'Dratini', 148: 'Dragonair', 69: 'Bellsprout'}
    policy = SimpleNamespace(data=SimpleNamespace(game='gold', species={dex: {'name': name, 'gender_ratio': 127}
                                                                        for dex, name in names.items()}),
                             demand={}, collection={'prerequisites': [species], 'npc_requests': requests},
                             trade_preferences=lambda: {})
    stored = [SimpleNamespace(**vars(mon(species, level=50, box=0, position=i, dvs=PERFECT)), experience=125000,
                              stat_exp=(0,) * 5) for i in range(copies)]
    return policy, SimpleNamespace(party=(), stored=tuple(stored), active_box=0, box_counts=(10,) * 14, event=no_hms,
                                   owned=frozenset(names), hall_of_fame_count=1)


@pytest.mark.parametrize('species, met, kept', [(69, MALE, True), (148, FEMALE, True), (148, MALE, False)],
                         ids=['any gender', 'female', 'male'])
def test_a_requested_partner_is_kept_whatever_its_dvs_when_the_trade_accepts_it(monkeypatch, species, met, kept):
    # The held copies are perfect, so by rarity alone no wild copy would be kept.
    from pokesim.gen2 import collection
    from pokesim.gen2.release import keeps_another
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy, snapshot = partner_policy(species, 3, [])
    assert not keeps_another(policy, snapshot, species, dvs=met)
    assert not collection.hunt_wanted(policy, snapshot)(species)
    policy.collection['npc_requests'] = [species]
    assert keeps_another(policy, snapshot, species, dvs=met) is kept
    assert collection.hunt_wanted(policy, snapshot)(species)


@pytest.mark.parametrize('held, full, kept', [(0, True, True), (ITEM, False, True), (ITEM, True, False), (FLOWER_MAIL, False, False)],
                         ids=['no item', 'room', 'full bag', 'mail'])
def test_a_wild_partner_is_kept_for_a_trade_only_when_its_item_can_come_off(monkeypatch, held, full, kept):
    from pokesim.gen2.release import keeps_another
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy, snapshot = partner_policy(69, 3, [69])
    policy.data.item_attributes = {item: {'pocket': 'ITEM'} for item in range(256)}
    snapshot.items = tuple((item, 1) for item in range(20, 40)) if full else ()
    snapshot.pockets = {'items': snapshot.items}
    assert keeps_another(policy, snapshot, 69, dvs=MALE, item=held) is kept
    # The trade takes the same copy once it is held.
    caught = mon(69, held=held, dvs=MALE)
    assert (candidate(policy.data, SimpleNamespace(**{**vars(snapshot), 'party': (caught,), 'stored': ()}), KYLE) is caught) is kept


def test_the_partner_for_a_trade_is_never_a_spare(monkeypatch):
    from pokesim.gen2.release import release_rated
    from pokesim.pcvalue import queue
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy, snapshot = partner_policy(69, 3, [])
    caught = SimpleNamespace(**vars(mon(69, level=5, box=0, position=3, dvs=MALE)), experience=125, stat_exp=(0,) * 5)
    snapshot.stored += (caught,)
    released = lambda: [row.entry.record for row in queue(release_rated(policy, snapshot))]  # noqa: E731
    assert caught in released()
    policy.collection['npc_gives'] = [[[caught.trainer_id, list(caught.dvs)], 69]]
    assert caught not in released()
    # The trade itself still gives it.
    assert candidate(policy.data, snapshot, KYLE, npc_trades.kept(policy)) is caught


def test_the_worst_wild_copy_a_hunt_is_rated_with_fits_every_trade(real_data):
    policy = SimpleNamespace(data=real_data, collection={'npc_requests': [row.request for row in TRADES[real_data.game]]})
    from pokesim.pcvalue import WORST_WILD
    assert all(npc_trades.asks_for(policy, None, row.request, WORST_WILD) for row in TRADES[real_data.game])


def test_female_only_trade_skips_males_and_eggs():
    snapshot = SimpleNamespace(party=[mon(148, gender='Male'), mon(148, gender='Female', egg=True)], stored=[],
                               event=no_hms)
    assert candidate(DATA, snapshot, EMY) is None
    female = mon(148, gender='Female')
    snapshot.party.append(female)
    assert candidate(DATA, snapshot, EMY) is female


def test_worth_trading_keeps_copies_other_plans_need():
    policy = SimpleNamespace(demand={69: 1}, collection={'prerequisites': [69]})
    snapshot = SimpleNamespace(party=[mon(69)], stored=[], owned={95})
    assert not worth_trading(policy, snapshot, KYLE)
    snapshot.owned = set()
    assert worth_trading(policy, snapshot, KYLE)
    snapshot.owned = {95}
    snapshot.stored = [mon(69, box=0, position=0), mon(69, box=0, position=1)]
    assert worth_trading(policy, snapshot, KYLE)


def test_journey_scans_the_party_and_boxes_again_only_when_they_change(monkeypatch):
    scanned, accepts = [], npc_trades.qualifies
    monkeypatch.setattr(npc_trades, 'qualifies', lambda mon, trade: scanned.append(mon) or accepts(mon, trade))
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    species = {n: {'name': n} for n in range(252)}
    data = SimpleNamespace(symbols={'wTradeFlags': [0, 0]}, game='gold', species=species)
    policy = SimpleNamespace(data=data, demand={}, collection={}, person=lambda snapshot, key, *rest: key,
                             allowed=lambda task, snapshot: True, storage_goal=lambda snapshot: Goal('storage', 'PC', 'GOLDENROD_POKECENTER_1F', 1, 1, 'up'))
    snapshot = SimpleNamespace(party=(mon(155), mon(69)), stored=(), owned=frozenset(), event=no_hms)
    mem, goal = SimpleNamespace(memory=b''), lambda key, *rest: key
    assert npc_trades.journey(policy, snapshot, mem, goal) == 'collection_npc_trade'
    # Mike and Kyle are each counted and searched once, then answered from the facts.
    assert len(scanned) == 8
    assert npc_trades.journey(policy, snapshot, mem, goal) == 'collection_npc_trade' and len(scanned) == 8
    # A Drowzee in a box makes Mike's trade the errand.
    snapshot.stored = (mon(96, box=0, position=0),)
    assert npc_trades.journey(policy, snapshot, mem, goal).key == 'collection_npc_trade_pc'
    assert policy.collection['npc_trade'] == 0 and len(scanned) == 14


def test_completed_reports_each_new_flag_once(monkeypatch):
    data = SimpleNamespace(symbols={'wTradeFlags': [0, 0]}, game='gold')
    value = {'flags': 0b10}
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: value['flags'])
    history = []
    assert [trade.npc for trade in completed(None, data, history)] == ['Kyle']
    assert completed(None, data, history) == []
    value['flags'] = 0b110
    assert [trade.npc for trade in completed(None, data, history)] == ['Tim']
    assert history == [1, 2]


def test_trade_requests_answer_again_when_a_flag_the_dex_a_copy_or_a_return_changes(monkeypatch):
    value = {'flags': 0}
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: value['flags'])
    data = SimpleNamespace(symbols={'wTradeFlags': [0, 0]}, game='gold', encounters=[{'species': 69}])
    policy = SimpleNamespace(data=data)
    snapshot = SimpleNamespace(owned=frozenset(range(1, 252)) - {95}, party=(), stored=(), event=no_hms)
    # Kyle's Onix is the one trade missing from the dex, and Bellsprout is wild.
    first = npc_trades.plan(policy, snapshot, b'')[0]
    assert first == {69}
    assert npc_trades.plan(policy, snapshot, b'')[0] is first
    value['flags'] = 0b10
    assert not npc_trades.plan(policy, snapshot, b'')[0]
    value['flags'], snapshot.owned = 0, frozenset(range(1, 252))
    assert not npc_trades.plan(policy, snapshot, b'')[0]
    policy.returned = {95}
    assert npc_trades.plan(policy, snapshot, b'')[0] == {69}
    snapshot.party = (mon(69),)
    assert not npc_trades.plan(policy, snapshot, b'')[0]


class Mem:
    def __init__(self, flags=0, cursor=1):
        self.values = {'wTradeFlags': flags, 'wMenuCursorY': cursor}

    def byte(self, name):
        return self.values[name]


def test_trade_task_answers_yes_then_picks_the_slot_and_stops_on_the_flag():
    party = [mon(155), mon(69)]
    task = Trade(1, 1)
    yes = SimpleNamespace(party=party, text='Want to trade?', tiles=['▶YES', ' NO'])
    assert task.step(yes, Mem()) == 'a'
    menu = SimpleNamespace(party=party, text='QUILAVA ♂ BELLSPROUT ♂ CANCEL Choose a #MON.', tiles=[])
    assert task.step(menu, Mem(cursor=1)) == 'down'
    assert task.step(menu, Mem(cursor=2)) == 'a'
    assert task.step(menu, Mem(flags=0b10, cursor=2)) is None


@pytest.mark.parametrize('kept_by', ['owner', 'plan'])
def test_a_trade_under_way_backs_out_when_its_copy_is_kept_before_the_pick(kept_by):
    from pokesim.gen2.policy.menus import MenuPart
    from pokesim.gen2.release import _keys
    bellsprout = mon(69, dvs=dvs(5, 6, 7, 8))
    locks = {}
    policy = MenuPart()
    vars(policy).update(menu=Trade(1, KYLE.index), menu_ref=None, menu_steps=0, blocked={}, clock=0, result_ref=None,
                        collection={'npc_trade': KYLE.index}, trade_preferences=lambda: locks)
    party = [mon(155), bellsprout]
    yes = SimpleNamespace(party=party, text='Want to trade?', tiles=['▶YES', ' NO'], active_box=0)
    pick = SimpleNamespace(party=party, text='QUILAVA ♂ BELLSPROUT ♂ CANCEL Choose a #MON.', tiles=[], active_box=0)
    assert policy.menu_step(yes, Mem()) == 'a'
    assert policy.menu_step(pick, Mem(cursor=1)) == 'down'
    if kept_by == 'owner':
        locks[_keys(bellsprout)[0]] = {'state': 'locked'}
    else:
        policy.collection['breeding'] = {'parents': [[bellsprout.trainer_id, list(bellsprout.dvs)]]}
    presses = [policy.menu_step(pick, Mem(cursor=2)) for _ in range(10)]
    # B leaves the party list and then the conversation, and the task ends.
    assert set(presses[:presses.index(None)]) == {'b'}


def test_trade_task_ends_when_the_partner_leaves_its_slot():
    party = [mon(155), mon(69)]
    task = Trade(1, 1)
    screen = SimpleNamespace(party=party, text='', tiles=[])
    task.step(screen, Mem())
    party[1] = mon(95, level=20)
    assert task.step(screen, Mem()) is None


def test_dex_table_covers_every_species_with_sources(real_data):
    from pokesim.gen2.dex_sources import describe
    rows = describe(real_data, owned=[1], seen=[2])
    assert [row['dex'] for row in rows] == list(range(1, 252))
    assert [row['state'] for row in rows[:3]] == ['owned', 'seen', 'missing']
    assert rows[0]['status'] == 'caught'
    assert all(row['sources'] and row['reason'] for row in rows)
    by = {row['name']: row for row in rows}
    assert by['Aerodactyl']['status'] == 'available'
    assert 'Kim' in by['Aerodactyl']['reason']
    assert by['Mew']['status'] == 'external'
    # Once Kim's one-time trade is spent, Aerodactyl needs another route in.
    after = {row['name']: row for row in describe(real_data, done_trades=[5])}
    assert after['Aerodactyl']['status'] != 'available'
    kinds = {source['kind'] for row in rows for source in row['sources']}
    assert {'wild', 'breed', 'evolve', 'npc_trade', 'cable_trade', 'time_capsule', 'event'} <= kinds


def test_live_status_serves_the_dex_table(real_data):
    from pokesim.gen2.web import live_status
    game = {'dex_owned': [152], 'dex_seen': [152, 16], 'party': [{'species': 69, 'level': 5}]}
    status = live_status(game, {'npc_trades': [1]}, data=real_data)
    plan = {row['dex']: row for row in status['plan']}
    assert len(plan) == 251 and plan[152]['status'] == 'caught'
    trade = next(source for source in plan[95]['sources'] if source['kind'] == 'npc_trade')
    assert trade['needs'] == [69]
