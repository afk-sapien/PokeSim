from types import SimpleNamespace

import pytest

from pokesim.gen2 import npc_trades
from pokesim.gen2.menus import Take
from pokesim.gen2.policy import Goal
from pokesim.gen2.npc_trades import TRADES, Trade, candidate, completed, worth_trading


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
    """The game derives the HP DV from the other four."""
    hp = (attack & 1) << 3 | (defense & 1) << 2 | (speed & 1) << 1 | special & 1
    return hp, attack, defense, speed, special


SHINY, PERFECT = dvs(10, 10, 10, 10), dvs(15, 15, 15, 15)


KYLE = TRADES['gold'][1]
EMY = TRADES['gold'][3]
# No water HM is owned in these states, so the candidate reads no species' machines.
DATA = SimpleNamespace(species={})


def no_hms(flag):
    return False


def test_candidate_prefers_a_spare_party_copy_and_never_a_needed_one(monkeypatch):
    cutter = mon(69, level=5, moves=(15,))
    boxed = mon(69, level=3, box=0, position=0)
    holding = mon(69, level=4, held=7)
    snapshot = SimpleNamespace(party=[mon(155), cutter, holding], stored=[boxed], event=no_hms, items=(), pockets={})
    monkeypatch.setattr(npc_trades, 'fits', lambda *args: True)
    # The only Cut user stays, and a copy that holds nothing goes before the item holder.
    assert candidate(DATA, snapshot, KYLE) is boxed
    spare = mon(69, level=8)
    snapshot.party.append(spare)
    assert candidate(DATA, snapshot, KYLE) is spare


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
                           storage_goal=lambda snapshot: None, **fields)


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
    policy.goal, policy.collection['npc_trade'] = SimpleNamespace(key='collection_npc_trade'), KYLE.index
    assert npc_trades.arrive(policy, snapshot) == 'b'


def test_trade_requests_ask_for_another_copy_when_the_held_one_is_kept(monkeypatch):
    from pokesim.gen2.release import _keys
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    data = SimpleNamespace(symbols={'wTradeFlags': [0, 0]}, game='gold', encounters=[{'species': 69}])
    owned = frozenset(range(1, 252)) - {95}
    locked = mon(69, dvs=dvs(5, 6, 7, 8))
    policy = SimpleNamespace(data=data, trade_preferences=lambda: {_keys(locked)[0]: {'state': 'locked'}})
    assert npc_trades.requests(policy, SimpleNamespace(owned=owned, party=(locked,), stored=()), b'') == {69}
    shiny = SimpleNamespace(owned=owned, party=(mon(69, dvs=SHINY),), stored=())
    assert npc_trades.requests(SimpleNamespace(data=data), shiny, b'') == {69}
    spare = SimpleNamespace(owned=owned, party=(locked, mon(69, level=12, dvs=dvs(9, 6, 7, 8))), stored=())
    assert not npc_trades.requests(policy, spare, b'')


@pytest.mark.parametrize('only', [{'level': 80, 'dvs': dvs(5, 6, 7, 8)}, {'level': 12, 'dvs': dvs(15, 15, 15, 14)}],
                         ids=['trained', 'very rare'])
def test_a_trained_or_very_rare_copy_is_never_handed_over_and_another_one_is_hunted(monkeypatch, only):
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    policy, prized, plain = kyle_policy(), mon(69, **only), mon(69, level=20, dvs=dvs(9, 6, 7, 8))
    policy.data.encounters = [{'species': 69}]
    snapshot = SimpleNamespace(party=(mon(155), prized), stored=(), owned=frozenset(range(1, 252)) - {95}, event=no_hms)
    mem, goal = SimpleNamespace(memory=b''), lambda key, *rest: key
    assert npc_trades.journey(policy, snapshot, mem, goal) is None
    assert npc_trades.requests(policy, snapshot, b'') == {69} and 69 in policy.partners
    # The one the hunt brings goes, whatever its level.
    snapshot.party += (plain,)
    assert npc_trades.requests(policy, snapshot, b'') == frozenset() and not policy.partners
    assert npc_trades.journey(policy, snapshot, mem, goal) == 'collection_npc_trade'
    policy.goal = SimpleNamespace(key='collection_npc_trade')
    assert npc_trades.arrive(policy, snapshot) == 'a' and policy.menu.slot == 2


def test_a_request_for_another_copy_opens_the_hunt_and_the_catch_when_the_only_copy_is_kept(real_data, monkeypatch):
    # The only held copy is a shiny, which the trade refuses.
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
                               box_counts=(0, 1) + (0,) * 12, active_box=0, items=())
    asked = npc_trades.requests(policy, snapshot, b'')
    assert asked == {kyle.request}
    policy.collection['prerequisites'] = sorted(asked)
    mem = SimpleNamespace(byte=lambda name: 0, read=lambda name, size: b'\xff' * size)
    hunted = collection.own_wanted(policy, snapshot, kyle.request)
    thrown = fight(policy, snapshot, mem).button == ('Throw', real_data.items['POKE_BALL'])
    assert (hunted, thrown) == (True, True)


def test_female_only_trade_skips_males_and_eggs():
    snapshot = SimpleNamespace(party=[mon(148, gender='Male'), mon(148, gender='Female', egg=True)], stored=[],
                               event=no_hms)
    assert candidate(DATA, snapshot, EMY) is None
    female = mon(148, gender='Female')
    snapshot.party.append(female)
    assert candidate(DATA, snapshot, EMY) is female


@pytest.mark.parametrize('owned,returned,demand,bellsprout,onix,worth', [
    (False, False, {}, 1, 0, True),
    (False, False, {69: 1}, 1, 0, True),
    (True, False, {}, 5, 1, False),
    (True, True, {}, 1, 0, True),
    (True, True, {69: 1}, 1, 0, False),
    (True, False, {95: 1}, 1, 0, True),
    (True, False, {95: 1}, 1, 1, True),
    (True, False, {95: 1}, 1, 2, False),
    (True, False, {95: 1, 69: 1}, 1, 1, False),
], ids=['not owned', 'not owned, the last copy is asked for', 'spares alone', 'returned', 'returned, the copy is asked for',
        'asked for, none held', 'asked for, only the copy it needs held', 'asked for, a spare held',
        'asked for, the copy is asked for'])
def test_a_trade_is_worth_making_only_for_a_species_that_is_missing_returned_or_asked_for(
        owned, returned, demand, bellsprout, onix, worth):
    policy = SimpleNamespace(demand=demand, collection={}, returned={95} if returned else set())
    snapshot = SimpleNamespace(party=tuple(mon(69) for _ in range(bellsprout)), owned={95} if owned else set(),
                               stored=tuple(mon(95, box=0, position=i) for i in range(onix)))
    assert worth_trading(policy, snapshot, KYLE) is worth


def test_a_copy_the_trade_rule_keeps_covers_no_request_for_the_one_handed_over():
    # A linked adventure asks for both species. Only the plain Bellsprout can be sent, so it is not traded away.
    from pokesim.gen2.release import _keys
    policy = SimpleNamespace(demand={95: 1, 69: 1}, collection={}, returned=set())
    shiny, plain = mon(69, dvs=SHINY), mon(69, dvs=dvs(5, 6, 7, 8))
    snapshot = SimpleNamespace(party=(shiny, plain), owned={95}, stored=(mon(95, box=0, position=0),))
    assert not worth_trading(policy, snapshot, KYLE)
    snapshot.stored += (mon(69, box=0, position=1, dvs=dvs(6, 6, 7, 8)),)
    assert worth_trading(policy, snapshot, KYLE)
    policy.trade_preferences = lambda: {_keys(plain)[0]: {'state': npc_trades.KEEP}}
    assert not worth_trading(policy, snapshot, KYLE)


@pytest.mark.parametrize('items,mail,given', [(0, False, True), (20, False, False), (0, True, False)],
                         ids=['room in the bag', 'full pocket', 'mail'])
def test_the_only_copy_gives_its_held_item_up_before_the_trade(data, monkeypatch, items, mail, given):
    from pokesim.gen2.policy import Policy
    from pokecore.timecapsule import is_mail
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    trade = TRADES[data.game][1]
    berry = data.items['BERRY']
    held = next(item for item in data.items.values() if is_mail(item)) if mail else berry
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.person = lambda snapshot, key, label, *rest: Goal(key, label, 'ROUTE_29', 1, 1)
    holder = mon(trade.request, held=held, dvs=dvs(5, 6, 7, 8))
    bag = [(item, 1) for item in range(1, 60) if item != berry][:items]
    snapshot = SimpleNamespace(party=(mon(155), holder), stored=(), owned=set(), event=lambda name: True,
                               items=tuple(bag), pockets={'items': bag, 'balls': []})
    goal = npc_trades.journey(policy, snapshot, SimpleNamespace(memory=b''), Goal)
    assert (goal is not None) is given
    if not given:
        return
    policy.goal = goal
    assert npc_trades.arrive(policy, snapshot) == 'wait'
    assert type(policy.menu) is Take and policy.menu.slot == 1
    holder.held_item = 0
    assert npc_trades.arrive(policy, snapshot) == 'a'
    assert type(policy.menu) is Trade and policy.menu.slot == 1


@pytest.mark.parametrize('eggs', [1, 3])
@pytest.mark.parametrize('fielders', [0, 2, 3])
@pytest.mark.parametrize('egg_holder', [False, True], ids=['no holder', 'Lucky Egg holder boxed'])
@pytest.mark.parametrize('start', ['trade', 'hatching'])
@pytest.mark.parametrize('cut', [False, True], ids=['in one go', 'cut into'])
def test_a_wanted_trade_and_a_hatching_trip_never_swap_a_member_back_and_forth(data, monkeypatch, cut, start, egg_holder,
                                                                               fielders, eggs):
    """The trade's partner and the holder of the trainee's Lucky Egg both want one slot of a full party."""
    import test_gen2_trainee_egg as trainee
    from test_gen2_less_waiting import stub_activities
    from pokesim.gen2 import breeding, collection
    rungs = npc_trades.journey, breeding.hatching
    stub_activities(monkeypatch)
    monkeypatch.setattr(npc_trades, 'journey', rungs[0])
    monkeypatch.setattr(breeding, 'hatching', rungs[1])
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    trade = TRADES[data.game][1]
    asked = trainee.mon(60, 12, box=1)
    asked.species = trade.request
    stored = [asked, *(trainee.egg(30 + i, box=0, position=i) for i in range(eggs))]
    if egg_holder:
        stored.append(trainee.mon(7, 25, held=data.items['LUCKY_EGG'], box=9))
    party = [trainee.mon(1, 100), trainee.mon(3, trainee.first_tall(data), held=data.items['EXP_SHARE']),
             *trainee.fielders(1)[:fielders]]
    party += [trainee.mon(50 + i, 30 + i) for i in range(6 - len(party))]
    for i, row in enumerate(party):
        row.position = i
    policy, snapshot = trainee.setup(data, party, 1, stored=stored)
    policy.person = lambda snapshot, key, label, *rest: Goal(key, label, 'ROUTE_29', 1, 1)
    snapshot.owned = set(range(1, 252)) - {16, trade.give}
    policy.ladder_record = 'npc_trades' if start == 'trade' else 'hatching'
    clock, boxed = SimpleNamespace(byte=lambda name: 1, memory=b''), []
    for step in range(60):
        if cut and step:
            policy.ladder_record = None
        policy.goal = collection.journey(policy, snapshot, clock, Goal)
        if policy.goal.key == 'collection_npc_trade':
            break
        assert policy.goal.key in ('collection_hatch_pc', 'collection_npc_trade_pc')
        policy.menu = None
        collection.arrive(policy, snapshot)
        if getattr(policy.menu, 'operation', None) == 'DEPOSIT':
            boxed.append(snapshot.party[policy.menu.slot].trainer_id)
        assert trainee.play(policy, snapshot)
    assert policy.goal.key == 'collection_npc_trade'
    assert len(boxed) == len(set(boxed))


def test_journey_scans_the_party_and_boxes_again_only_when_they_change(monkeypatch):
    scanned, accepts = [], npc_trades.qualifies
    monkeypatch.setattr(npc_trades, 'qualifies', lambda mon, trade: scanned.append(mon) or accepts(mon, trade))
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    species = {n: {'name': n} for n in range(252)}
    data = SimpleNamespace(symbols={'wTradeFlags': [0, 0]}, game='gold', species=species)
    policy = SimpleNamespace(data=data, demand={}, collection={}, person=lambda snapshot, key, *rest: key,
                             storage_goal=lambda snapshot: Goal('storage', 'PC', 'GOLDENROD_POKECENTER_1F', 1, 1, 'up'))
    snapshot = SimpleNamespace(party=(mon(155), mon(69)), stored=(), owned=frozenset(), event=no_hms)
    mem, goal = SimpleNamespace(memory=b''), lambda key, *rest: key
    assert npc_trades.journey(policy, snapshot, mem, goal) == 'collection_npc_trade'
    assert len(scanned) == 4
    assert npc_trades.journey(policy, snapshot, mem, goal) == 'collection_npc_trade' and len(scanned) == 4
    snapshot.stored = (mon(96, box=0, position=0),)
    assert npc_trades.journey(policy, snapshot, mem, goal).key == 'collection_npc_trade_pc'
    assert policy.collection['npc_trade'] == 0 and len(scanned) == 7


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


def test_trade_requests_answer_again_when_a_flag_the_dex_or_a_return_changes(monkeypatch):
    value = {'flags': 0}
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: value['flags'])
    data = SimpleNamespace(symbols={'wTradeFlags': [0, 0]}, game='gold', encounters=[{'species': 69}])
    policy = SimpleNamespace(data=data)
    snapshot = SimpleNamespace(owned=frozenset(range(1, 252)) - {95}, party=(), stored=())
    # Kyle's Onix is the one trade missing from the dex, and Bellsprout is wild.
    first = npc_trades.requests(policy, snapshot, b'')
    assert first == {69}
    assert npc_trades.requests(policy, snapshot, b'') is first
    value['flags'] = 0b10
    assert not npc_trades.requests(policy, snapshot, b'')
    value['flags'], snapshot.owned = 0, frozenset(range(1, 252))
    assert not npc_trades.requests(policy, snapshot, b'')
    policy.returned, policy.monitor_tables, policy.clock = {95}, {}, 0
    assert npc_trades.requests(policy, snapshot, b'') == {69}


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
    pick = SimpleNamespace(party=party, text='QUILAVA ♂ BELLSPROUT ♂ CANCEL Choose a #MON.', tiles=[], active_box=0,
                           script_running=0)
    assert policy.menu_step(yes, Mem()) == 'a'
    assert policy.menu_step(pick, Mem(cursor=1)) == 'down'
    if kept_by == 'owner':
        locks[_keys(bellsprout)[0]] = {'state': 'locked'}
    else:
        policy.collection['breeding'] = {'parents': [[bellsprout.trainer_id, list(bellsprout.dvs)]]}
    presses = [policy.menu_step(pick, Mem(cursor=2)) for _ in range(10)]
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
