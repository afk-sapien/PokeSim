"""Champion shop decisions, finite-item protection, and recoverable purchases."""
from contextlib import closing
from dataclasses import replace
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from pokesim import tm_shop
from pokesim.activity_ledger import KEY as ACTIVITY, status
from pokesim.policies.progression import Goal
from pokesim.policies.shopping import ShoppingController
from pokesim.policies.strategic import TM_TRIP_FRAMES, StrategicPolicy
from pokesim.runtime import tm_purchase
from pokesim.runtime.reward_delivery import BARRIER, PENDING, recover_storage
from pokesim.store import Store
from pokesim.strategy_data import ITEMS, MAPS
from test_battle_power import live, partner
from test_collection import state
from shortcut_fakes import PRESS, Recorder


@pytest.fixture
def shop_data():
    # Starmie and Magikarp deliberately have different compatibility.
    return {213: 58, 224: 85, 229: 94}, {152: {213, 224, 229}, 133: set()}


def shopper(**changes):
    defaults = dict(party=(live(partner(moves=[57, 105, 33, 0])),), hall_of_fame_count=1,
                    money=100000, map=tm_shop.COUNTER[0], x=6, y=5, frame=10000)
    defaults.update(changes)
    return state(**defaults)


def test_catalogue_has_all_38_limited_tms_and_no_renewable_ones():
    assert len(tm_shop.LIMITED) == 38
    assert set(tm_shop.PRICES) == tm_shop.LIMITED
    assert set(tm_shop.PRICES.values()) == {10000, 25000, 50000}
    assert all(200 + number not in tm_shop.PRICES for number in tm_shop.RENEWABLE)


def test_clean_cartridge_data_supports_existing_bundles():
    rom = Path('roms/pokered.gb')
    if not rom.exists():
        pytest.skip('Private Red ROM unavailable')
    moves, compatible = tm_shop.cartridge_data(rom.read_bytes())
    assert len(moves) == 50 and len(compatible) == 151
    assert moves[213] == 58 and moves[224] == 85
    assert 213 in compatible[152] and 224 in compatible[152]
    assert not compatible[133]
    assert tm_shop.cartridge_data(b'unsupported') == ({}, {})


def test_purchase_requires_champion_cash_capacity_and_compatible_recipient(shop_data):
    moves, compatible = shop_data
    s = shopper()
    chosen = tm_shop.choose(s, moves, compatible, owned=False)
    assert chosen and chosen['target'] == 0
    for changed in (replace(s, hall_of_fame_count=0), replace(s, money=69999),
                    replace(s, items=tuple((item, 1) for item in range(1, 21))),
                    replace(s, party=(live(partner('MAGIKARP')),)),
                    replace(s, party=(live(partner(level=5)),))):
        assert tm_shop.choose(changed, moves, compatible, owned=False) is None
    assert tm_shop.choose(replace(s, money=70000), moves, compatible, owned=False)


def test_owned_tm_does_not_require_purchase_budget_or_free_bag_slot(shop_data):
    moves, compatible = shop_data
    s = shopper(money=0, items=((213, 1),))
    assert tm_shop.choose(s, moves, compatible, owned=True)['item'] == 213
    assert tm_shop.choose(s, moves, compatible, owned=False) is None


def test_never_buys_duplicate_stock_or_replaces_hms(shop_data):
    moves, compatible = shop_data
    s = shopper(items=((213, 1), (224, 1), (229, 1)))
    assert tm_shop.choose(s, moves, compatible, owned=False) is None
    hms = live(partner(moves=[15, 19, 57, 70]))
    assert tm_shop.choose(replace(s, party=(hms,)), moves, compatible, owned=True) is None
    known = live(partner(moves=[57, 58, 85, 94]))
    assert tm_shop.choose(replace(s, party=(known,)), moves, compatible, owned=True) is None


def test_plan_cannot_drift_to_another_party_member(shop_data):
    moves, compatible = shop_data
    s = shopper()
    plan = tm_shop.choose(s, moves, compatible, owned=False)
    assert tm_shop.valid_plan(s, plan, moves, compatible)
    other = replace(s.party[0], nick='Different')
    assert not tm_shop.valid_plan(replace(s, party=(other,)), plan, moves, compatible)
    assert not tm_shop.valid_plan(replace(s, money=0), plan, moves, compatible)


def test_shopping_protects_limited_tms_even_when_raising_funds():
    s = shopper(items=((213, 1), (224, 2), (ITEMS['NUGGET'], 1)))
    assert ShoppingController.sale_index(s) == 2
    assert ShoppingController.fund_index(s) == 2
    limited_only = replace(s, items=s.items[:2])
    assert ShoppingController.sale_index(limited_only) is None
    assert ShoppingController.fund_index(limited_only) is None
    assert ShoppingController.sale_index(replace(s, items=((201, 1),))) == 0


def crowded_bag():
    keys = ('BICYCLE', 'TOWN_MAP', 'HELIX_FOSSIL', 'S_S_TICKET', 'POKE_FLUTE',
            'SILPH_SCOPE', 'COIN_CASE', 'OLD_ROD', 'GOOD_ROD', 'HM01', 'HM02', 'HM03')
    return (tuple((ITEMS[name], 1) for name in keys)
            + tuple((item, 1) for item in (206, 211, 221, 224, 234, 245))
            + ((ITEMS['POKE_BALL'], 15), (ITEMS['SUPER_POTION'], 3)))


def test_full_story_bag_routes_to_sell_one_tm_then_resumes():
    from pokesim.policies.pickups import Pickups
    s = shopper(items=crowded_bag(), hall_of_fame_count=0, map=MAPS['SAFFRON_CITY'])
    goal = Goal('silph', 'Get the Card Key', 'Continue the story')
    shop = ShoppingController()
    def plan(state):
        return shop.plan(state, goal, None, requested_goal=goal.key, healing=False,
                         in_league=False, has_pokedex=True)
    assert not Pickups.has_space(s, ITEMS['CARD_KEY'])
    assert plan(s).goal.key == 'restock'
    index = shop._sale_choice(s)
    item, quantity = s.items[index]
    assert item in tm_shop.LIMITED
    assert tm_shop.PRICES[item] * quantity == min(tm_shop.PRICES[mid] * qty for mid, qty in s.items if mid in tm_shop.LIMITED)
    after = replace(s, items=s.items[:index] + s.items[index + 1:])
    assert shop._sale_choice(after) is None
    assert plan(after).goal.key == 'silph'
    assert Pickups.has_space(after, ITEMS['CARD_KEY'])
    assert all(entry in after.items for entry in s.items if entry[0] not in tm_shop.LIMITED)


@pytest.mark.parametrize('surplus', [ITEMS['NUGGET'], ITEMS['X_ATTACK'], 201])
def test_full_bag_sells_ordinary_surplus_before_limited_tms(surplus):
    bag = crowded_bag()
    s = shopper(items=bag[:12] + ((surplus, 1),) + bag[13:])
    assert ShoppingController.sale_index(s) == 12


def test_champion_tm_purchase_keeps_last_bag_slot_free(shop_data):
    moves, compatible = shop_data
    s = shopper(items=tuple((item, 1) for item in range(1, 19)))
    plan = tm_shop.choose(s, moves, compatible, owned=False)
    assert plan and tm_shop.valid_plan(s, plan, moves, compatible)
    crowded = replace(s, items=s.items + ((ITEMS['SUPER_POTION'], 1),))
    assert tm_shop.choose(crowded, moves, compatible, owned=False) is None
    assert not tm_shop.valid_plan(crowded, plan, moves, compatible)
    owned = replace(crowded, items=crowded.items + ((plan['item'], 1),))
    assert tm_shop.choose(owned, moves, compatible, owned=True)
    assert tm_shop.valid_plan(owned, plan, moves, compatible)


def test_policy_routes_to_counter_then_uses_owned_tm(shop_data):
    policy = StrategicPolicy(1)
    recorder = Recorder.on(policy)
    policy.tm_moves, policy.tm_compatible = shop_data
    goal = Goal('collect_plan', 'Plan', 'Choose a project')
    s = shopper(map=MAPS['CELADON_CITY'])
    new_goal, action = policy._tm_development(s, goal, False)
    assert new_goal.key == 'buy_tm' and new_goal.targets == (tm_shop.COUNTER,) and action is None
    item = policy.tm_plan['item']
    # The plan survives travel while the ordinary collection goal is rebuilt.
    new_goal, _ = policy._tm_development(replace(s, frame=s.frame + 20), goal, False)
    assert new_goal.key == 'buy_tm'
    policy.on_restore()
    recorder = Recorder.on(policy)
    goal, action = policy._tm_development(replace(s, items=((item, 1),)), goal, False)
    assert goal.key == 'teach_tm' and action[0] == PRESS
    assert recorder.last.kind == 'use_item' and recorder.last.item == item and recorder.last.target == 0


def test_tm_trips_wait_for_healing_league_and_new_entry_projects(shop_data):
    policy = StrategicPolicy(1)
    policy.tm_moves, policy.tm_compatible = shop_data
    goal = Goal('collect_plan', 'Plan', 'Choose a project')
    s = shopper()
    assert policy._tm_development(s, goal, True) == (goal, None)
    policy.heal.latched = True
    assert policy._tm_development(s, goal, False) == (goal, None)
    policy.heal.latched = False
    # A project for a new entry is a higher tier than any move.
    policy.collection.project = {'method': 'grass', 'species': 1, 'key': 'grass:1'}
    hunt = Goal('collect_catch', 'Catch', 'Catch a new entry')
    assert policy._tm_development(s, hunt, False) == (hunt, None)
    assert policy.tm_plan is None


def project_pick(policy, key, tier, value, frames):
    from pokesim.planning.arbiter import Candidate
    policy.collection.project = {'method': 'train', 'key': key}
    pick = Candidate(key, tier, value, frames, goal='collection training')
    policy.collection.weighed = (key, pick, {key: pick})


def test_a_tm_purchase_is_worth_the_move_it_gives(shop_data):
    from pokesim.planning import values
    from pokesim.planning.arbiter import Tier
    policy = StrategicPolicy(1)
    policy.tm_moves, policy.tm_compatible = shop_data
    plan = tm_shop.choose(shopper(), *shop_data, owned=False)
    upgrade = tm_shop.projected_upgrade(shopper().party[0], plan['item'], *shop_data)
    assert (plan['before'], plan['after']) == (upgrade['before'], upgrade['after'])
    candidate = policy.purchase_candidate(plan)
    assert candidate.value == values.move_gain(plan['before'], plan['after'])
    assert candidate.value == values.LEVEL_100 * upgrade['gain'] / upgrade['before'] > 0
    assert (candidate.tier, candidate.expected_frames, candidate.interrupt_frames) == (Tier.UPGRADE, TM_TRIP_FRAMES, 0)
    # Leaving a project under way costs the walk back to it.
    policy.collection.project = {'method': 'train', 'key': 'train:a:50'}
    assert policy.purchase_candidate(plan).interrupt_frames == TM_TRIP_FRAMES
    supply = policy.purchase_candidate({'item': ITEMS['PP_UP'], 'supply': True})
    assert (supply.tier, supply.value) == (Tier.FILLER, values.SMALL)


def test_a_tm_trip_cuts_into_training_only_when_the_move_is_worth_more(shop_data):
    from pokesim.planning.arbiter import Tier
    s = shopper()
    goal = Goal('collect_train', 'Train', 'Train a partner')
    slow = StrategicPolicy(1)
    slow.tm_moves, slow.tm_compatible = shop_data
    project_pick(slow, 'train:a:50', Tier.UPGRADE, 0.001, 10 ** 6)
    assert slow._tm_development(s, goal, False)[0].key == 'buy_tm'
    quick = StrategicPolicy(1)
    quick.tm_moves, quick.tm_compatible = shop_data
    project_pick(quick, 'train:a:50', Tier.UPGRADE, 0.5, 1000)
    assert quick._tm_development(s, goal, False) == (goal, None)
    assert quick.tm_plan is None


def test_no_tm_timer_remains(shop_data):
    policy = StrategicPolicy(1)
    policy.tm_moves, policy.tm_compatible = shop_data
    assert not any(name.startswith('tm_') and name.endswith('_after') for name in vars(policy))
    goal = Goal('collect_plan', 'Plan', 'Choose a project')
    s = shopper()
    assert policy._tm_development(s, goal, False)[0].key == 'buy_tm'
    item = policy.tm_plan['item']
    # The bought TM is taught on the same frame, with no wait.
    Recorder.on(policy)
    taught, action = policy._tm_development(replace(s, items=((item, 1),)), goal, False)
    assert taught.key == 'teach_tm' and action[0] == PRESS
    # A failed teach is not retried until the party or the bag changes.
    again, action = policy._tm_development(replace(s, items=((item, 1),)), goal, False)
    assert again.key != 'teach_tm' and action is None


@pytest.fixture
def purchase_fixture(tmp_path, monkeypatch, shop_data):
    with closing(Store(tmp_path)) as store:
        store.set(ACTIVITY, {'started_at': 123, 'available': True})
        before = shopper()
        policy = StrategicPolicy(1)
        policy.tm_moves, policy.tm_compatible = shop_data
        policy.tm_plan = tm_shop.choose(before, *shop_data, owned=False)
        policy.goal = Goal('buy_tm', 'Buy a TM', 'Improve coverage')
        item = policy.tm_plan['item']
        memory, clone_memory = bytearray(65536), bytearray(65536)
        from pokesim.ram import W_CUR_MAP, W_X, W_Y
        memory[W_CUR_MAP], memory[W_X], memory[W_Y] = tm_shop.COUNTER
        expected = replace(before, money=before.money - tm_shop.PRICES[item], items=before.items + ((item, 1),))
        monkeypatch.setattr(tm_purchase, 'read_snapshot', lambda mem, frame: before if mem is memory else expected)
        clone = SimpleNamespace(memory=clone_memory, load_state=lambda _: None,
                                save_state=lambda stream: stream.write(b'purchased-state'), stop=lambda **_: None)
        source = store.write_checkpoint(b'source', {'frame': before.frame, 'policy_state': {}, 'run_memory': {}})
        emu = SimpleNamespace(store=store, policy=policy, isolated_ram=True, paused=False, manual_mode=False,
                              pb=SimpleNamespace(memory=memory), frame=before.frame,
                              _autosave=lambda: None, _state_bytes=lambda: b'source', _boot=lambda: clone,
                              _load_state_file=lambda _: None, input_epoch=0)
        yield emu, before, item, clone_memory, source


def bought(store, item):
    return next(row['bought'] for row in status(store)['items'] if row['id'] == item)


def test_purchase_commits_money_bag_journal_and_counter_together(purchase_fixture):
    emu, before, item, memory, _ = purchase_fixture
    result = tm_purchase.purchase(emu)
    assert result['decision'] == 'COMMIT'
    assert bought(emu.store, item) == 1
    assert len(emu.store.events()) == 1
    assert emu.store.get(BARRIER) == result['id']
    assert emu.store.latest_state().read_bytes() == b'purchased-state'
    from pokesim.ram import W_MONEY, W_NUM_BAG_ITEMS, W_BAG_ITEMS, bcd
    assert bcd(memory[W_MONEY:W_MONEY + 3]) == before.money - tm_shop.PRICES[item]
    assert memory[W_NUM_BAG_ITEMS] == len(before.items) + 1
    offset = W_BAG_ITEMS + len(before.items) * 2
    assert memory[offset:offset + 3] == bytes((item, 1, 255))
    assert recover_storage(emu.store) is None
    assert tm_purchase.purchase(emu) is None
    assert bought(emu.store, item) == 1


def test_failed_commit_leaves_source_and_statistics_untouched(purchase_fixture):
    import sqlite3
    emu, _, item, _, source = purchase_fixture
    emu.store.db.execute("CREATE TRIGGER reject_purchase BEFORE INSERT ON events "
                         "BEGIN SELECT RAISE(ABORT, 'journal failed')" + chr(59) + ' END')
    with pytest.raises(sqlite3.IntegrityError, match='journal failed'):
        tm_purchase.purchase(emu)
    assert emu.store.get(BARRIER) is None
    assert emu.store.get(PENDING)['decision'] is None
    assert emu.store.latest_state() == source
    assert bought(emu.store, item) == 0
    assert recover_storage(emu.store) is None


def test_interrupted_publication_recovers_without_another_charge(purchase_fixture, monkeypatch):
    emu, _, item, _, _ = purchase_fixture
    original = tm_purchase.recover_storage
    monkeypatch.setattr(tm_purchase, 'recover_storage', lambda _: (_ for _ in ()).throw(OSError('disk failure')))
    with pytest.raises(OSError, match='disk failure'):
        tm_purchase.purchase(emu)
    assert emu.stopping and emu.fatal_error
    assert emu.store.get(PENDING)['phase'] == 'committed'
    assert bought(emu.store, item) == 1
    monkeypatch.setattr(tm_purchase, 'recover_storage', original)
    path = recover_storage(emu.store)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == emu.store.get(PENDING)['sha256']
    assert recover_storage(emu.store) is None
    assert bought(emu.store, item) == 1
    assert len(emu.store.events()) == 1


@pytest.mark.parametrize('change', ['manual', 'paused', 'trade', 'preparation', 'wrong_counter', 'battle', 'menu', 'moving', 'cash', 'recipient'])
def test_purchase_rechecks_safe_point_and_current_recipient(purchase_fixture, monkeypatch, change):
    emu, before, item, _, source = purchase_fixture
    if change == 'manual':
        emu.manual_mode = True
    elif change == 'paused':
        emu.paused = True
    elif change == 'trade':
        emu.store.set('trade_hold', 'transaction')
    elif change == 'preparation':
        emu.store.set('interaction_preparation', {'phase': 'travelling'})
    elif change == 'moving':
        emu.pb.memory[0xcfc5] = 1
    else:
        changes = {'wrong_counter': {'x': 5}, 'battle': {'in_battle': 1}, 'menu': {'textbox': True},
                   'cash': {'money': 0}, 'recipient': {'party': (replace(before.party[0], nick='Other'),)}}
        monkeypatch.setattr(tm_purchase, 'read_snapshot', lambda *_: replace(before, **changes[change]))
    assert tm_purchase.purchase(emu) is None
    assert emu.store.latest_state() == source
    assert bought(emu.store, item) == 0


def test_headless_run_sells_at_the_counter_as_the_application_does(purchase_fixture):
    import json
    from pokesim.adapter import Gen1Adapter
    from pokesim.ram import W_CUR_MAP, W_X, W_Y
    emu, before, item, sold, _ = purchase_fixture
    plan = emu.policy.tm_plan
    tm_purchase.purchase(emu)
    # The application's sale ends the trip, so the headless sale starts from the same one.
    emu.policy.tm_plan = plan
    memory, resumed = emu.pb.memory, []
    run = SimpleNamespace(policy=emu.policy, pb=emu.pb, frame=before.frame, resume=resumed.append,
                          store=emu.store, step_tracker=SimpleNamespace(flush=lambda **_: None),
                          manifest=lambda: {'policy_state': emu.policy.state_dict(), 'run_memory': {}})
    Gen1Adapter.after_step(object.__new__(Gen1Adapter), run, before)
    # The same bytes as the application's sale, past the position the fixture stands on.
    memory[W_CUR_MAP] = memory[W_X] = memory[W_Y] = 0
    assert memory == sold
    # The policy takes back its own state through JSON, as from the sale's save, and then the trip is over.
    emu.policy.tm_plan, after = plan, emu.policy.tm_plan
    assert resumed == [json.loads(json.dumps(run.manifest()))] and after is None


def test_headless_run_leaves_the_counter_alone_without_a_trip_or_a_sale(purchase_fixture, monkeypatch):
    from pokesim.adapter import Gen1Adapter
    emu, before, *_ = purchase_fixture
    untouched, resumed = bytes(emu.pb.memory), []
    run = SimpleNamespace(policy=emu.policy, pb=emu.pb, frame=before.frame, resume=resumed.append, manifest=dict,
                          store=emu.store, step_tracker=SimpleNamespace(flush=lambda **_: None))
    monkeypatch.setattr(tm_purchase, 'read_snapshot', lambda *_: replace(before, money=0))
    Gen1Adapter.after_step(object.__new__(Gen1Adapter), run, before)
    emu.policy.tm_plan = None
    Gen1Adapter.after_step(object.__new__(Gen1Adapter), run, before)
    assert bytes(emu.pb.memory) == untouched and not resumed


def test_headless_policy_reads_the_cartridge_tm_tables(monkeypatch, shop_data, tmp_path):
    from types import SimpleNamespace
    from pokesim.adapter import Gen1Adapter
    from pokesim.invariants import Invariants
    from pokesim.planning import cost
    rom = tmp_path / 'cartridge.gb'
    rom.write_bytes(b'cartridge')
    monkeypatch.setattr(cost, 'wild_odds', lambda *_: {})
    monkeypatch.setattr(tm_shop, 'cartridge_data', lambda raw: shop_data if raw == b'cartridge' else ({}, {}))
    adapter = object.__new__(Gen1Adapter)
    adapter.rom, adapter.version = rom, 'red'
    policy = adapter.new_policy(SimpleNamespace(store=SimpleNamespace(), invariants=Invariants(1)), 1)
    assert (policy.tm_moves, policy.tm_compatible) == shop_data


def test_future_natural_move_is_saved_and_trip_survives_local_recovery(shop_data):
    pikachu = live(partner('PIKACHU', level=35, moves=[84, 0, 0, 0]))
    assert tm_shop.improvement(pikachu, 225, {225: 87}, {pikachu.species: {225}}) is None
    policy = StrategicPolicy(1)
    policy.tm_moves, policy.tm_compatible = shop_data
    s = shopper()
    goal = Goal('collect_plan', 'Plan', 'Choose a project')
    policy._tm_development(s, goal, False)
    planned = policy.tm_plan.copy()
    policy._recover(s)
    assert policy.tm_plan == planned
    # The trip is dropped once it spent three times its expected frames without the item.
    for frame in range(s.frame + 120, s.frame + 3 * TM_TRIP_FRAMES, 120):
        policy._tm_development(replace(s, frame=frame), goal, False)
        assert policy.tm_plan == planned
    after, _ = policy._tm_development(replace(s, frame=s.frame + 3 * TM_TRIP_FRAMES), goal, False)
    # That item stands down on the monitor's backoff, and the next best purchase goes at once.
    monitor = policy.collection.director.monitor
    assert monitor.standing_down(f'tm:{planned["item"]}', policy.clock)
    assert after.key == 'buy_tm' and policy.tm_plan['item'] != planned['item']


def test_tm_trip_is_not_overridden_by_collection_or_ground_pickups(shop_data, monkeypatch):
    policy = StrategicPolicy(1)
    policy.tm_moves, policy.tm_compatible = shop_data
    policy.goal = Goal('collect_plan', 'Plan', 'Choose a project')
    s = shopper(items=((ITEMS['POKE_BALL'], 20), (ITEMS['FULL_RESTORE'], 10)),
                party=(live(partner(moves=[57, 105, 33, 0])),))
    def unexpected(*args, **kwargs):
        raise AssertionError('A TM trip should keep its own destination')
    monkeypatch.setattr(policy.collection, 'pick', unexpected)
    monkeypatch.setattr(policy.pickups, 'pick', unexpected)
    action = policy._overworld(s, bytearray(65536))
    assert policy.goal.key == 'buy_tm'
    assert action[0].button is None


def test_reset_keeps_verified_cartridge_capability_but_discards_shopping_plan(shop_data):
    policy = StrategicPolicy(1)
    policy.tm_moves, policy.tm_compatible = shop_data
    policy.tm_plan = {'item': 213}
    policy.reset()
    assert (policy.tm_moves, policy.tm_compatible) == shop_data
    assert policy.tm_plan is None


def test_a_ground_tm_is_fetched_where_a_purchase_is_made_when_its_move_clears_the_teach_bar():
    from pokesim.planning import values
    from pokesim.planning.arbiter import Tier
    from pokesim.strategy_data import DATA
    starmie = live(partner(moves=[57, 105, 33, 0]))
    moves, compatible = {214: 59}, {starmie.species: {214}}
    # The Pokémon Mansion's Blizzard ball, still on the ground. The counter sells TM14 too, and the purse
    # covers it.
    place = (MAPS['POKEMON_MANSION_B1F'], 4, 'TEXT_POKEMONMANSIONB1F_TM_BLIZZARD')
    ball = DATA['toggle_objects'].index(list(place[:2]))
    s = shopper(party=(starmie,), hidden_objects=bytes(32))
    assert tm_shop.choose(s, moves, compatible, owned=False)['item'] == 214
    plan = tm_shop.ground(s, moves, compatible)
    upgrade = tm_shop.projected_upgrade(starmie, 214, moves, compatible)
    assert plan == {'item': 214, 'target': 0, 'signature': tm_shop.signature(starmie),
                    'before': upgrade['before'], 'after': upgrade['after'], 'ground': place}
    # It is free, so an empty purse still fetches it.
    broke = replace(s, money=0)
    assert tm_shop.ground(broke, moves, compatible) == plan and tm_shop.valid_plan(broke, plan, moves, compatible)
    hidden = bytearray(32)
    hidden[ball // 8] |= 1 << (ball % 8)
    gone = replace(s, hidden_objects=bytes(hidden))
    held = replace(gone, items=((214, 1),))
    # Picked up, it is in the bag and the teach takes it from there. A ball gone some other way ends it.
    assert tm_shop.ground(gone, moves, compatible) is None and tm_shop.ground(held, moves, compatible) is None
    assert tm_shop.valid_plan(held, plan, moves, compatible) and not tm_shop.valid_plan(gone, plan, moves, compatible)
    # No fetch for a partner that cannot learn it, a move under the bar, a full bag, a TM standing down, or a
    # run with no TM tables.
    assert tm_shop.ground(s, moves, {}) is None
    assert tm_shop.ground(replace(s, party=(live(partner(moves=[57, 105, 59, 0])),)), moves, compatible) is None
    full = replace(s, items=tuple((item, 1) for item in range(1, tm_shop.PURCHASE_BAG_LIMIT + 1)))
    assert tm_shop.ground(full, moves, compatible) is None
    assert tm_shop.ground(s, moves, compatible, skip={214}) is None
    assert tm_shop.ground(s, {}, {}) is None
    # The policy offers it where it offers a purchase, before the purchase, as an upgrade worth the move.
    policy = StrategicPolicy(1)
    policy.tm_moves, policy.tm_compatible = moves, compatible
    goal = Goal('collect_plan', 'Plan', 'Choose a project')
    fetch, action = policy._tm_development(s, goal, False)
    assert (fetch.key, fetch.interact, action, policy.tm_plan) == ('fetch_tm', True, None, plan)
    assert {target[0] for target in fetch.targets} == {place[0]}
    candidate = policy.purchase_candidate(plan)
    assert (candidate.key, candidate.tier, candidate.value) == (
        'fetch_tm', Tier.UPGRADE, values.move_gain(plan['before'], plan['after']))
    # The trip goes on until the TM is in the bag, and then it is taught.
    assert policy._tm_development(s, goal, False)[0].key == 'fetch_tm'
    Recorder.on(policy)
    taught, action = policy._tm_development(held, goal, False)
    assert taught.key == 'teach_tm' and action[0] == PRESS and policy.tm_plan is None


def test_a_ball_left_on_the_ss_anne_is_gone_once_the_ship_sails():
    from test_strategy import flags
    place = (MAPS['SS_ANNE_B1F_ROOMS'], 9, 'TEXT_SSANNEB1FROOMS_TM_REST')
    docked = shopper(hidden_objects=bytes(32))
    sailed = replace(docked, event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_SS_ANNE_LEFT'))
    assert tm_shop.on_ground(docked, place) and not tm_shop.on_ground(sailed, place)
    # A ball on land stays there after the ship sails.
    assert tm_shop.on_ground(sailed, (MAPS['POKEMON_MANSION_B1F'], 4, 'TEXT_POKEMONMANSIONB1F_TM_BLIZZARD'))


def test_the_watch_marks_a_move_a_party_member_learns():
    from pokesim.events import RunMemory
    from pokesim.scenarios import Gen1Watch, matches
    watch = Gen1Watch(SimpleNamespace(memory=RunMemory(), policy=SimpleNamespace(collection={})))
    sandslash, kangaskhan = live(partner('SANDSLASH', moves=[10, 70, 15, 163])), live(partner('KANGASKHAN'))
    look = lambda *party: watch.learned_marks(state(party=party))  # noqa: E731
    assert look(sandslash, kangaskhan) == []
    taught = replace(sandslash, moves=(10, 70, 89, 163))
    [(kind, detail, _)] = look(taught, kangaskhan)
    assert (kind, detail) == ('learned', 'EARTHQUAKE') and matches('learned:EARTHQUAKE', kind, detail)
    assert look(taught, kangaskhan) == []
    # A new member brings its moves, and a swap moves them, so neither is a move learned.
    assert look(taught, kangaskhan, live(partner('STARMIE'))) == []
    assert look(live(partner('STARMIE')), taught, kangaskhan) == []


def test_greedy_projection_can_prefer_level_50_over_level_100():
    low = live(partner('STARMIE', level=50))
    high = live(partner('BUTTERFREE', level=100))
    moves, compatible = {229: 94}, {low.species: {229}, high.species: {229}}
    # The previous current-level weighting picked Butterfree here.
    assert (tm_shop.improvement(high, 229, moves, compatible)
            > tm_shop.improvement(low, 229, moves, compatible) * 0.5)
    s = shopper(party=(high, low), items=((229, 1),))
    assert tm_shop.choose(s, moves, compatible, owned=True)['target'] == 1
    assert tm_shop.choose(replace(s, items=()), moves, compatible, owned=False)['target'] == 1


def test_projection_normalizes_level_and_training_but_keeps_actual_dvs():
    moves, compatible = {229: 94}, {152: {229}}
    unfinished = live(partner(level=50, stat_exp=[0] * 5))
    mature = live(partner(level=100))
    early = tm_shop.projected_upgrade(unfinished, 229, moves, compatible)
    late = tm_shop.projected_upgrade(mature, 229, moves, compatible)
    assert early and late
    assert (early['before'], early['after']) == (late['before'], late['after'])
    weak_special = live(partner(level=100, dvs=[11, 13, 14, 9, 0]))
    weaker = tm_shop.projected_upgrade(weak_special, 229, moves, compatible)
    assert weaker['gain'] < late['gain']
    assert tm_shop.choose(shopper(party=(weak_special, unfinished), items=((229, 1),)),
                          moves, compatible, owned=True)['target'] == 1


def test_mature_ranking_still_refuses_low_levels_unknown_dvs_and_natural_moves():
    moves, compatible = {229: 94}, {152: {229}}
    s = shopper(party=(live(partner(level=49)),), items=((229, 1),))
    assert tm_shop.choose(s, moves, compatible, owned=True) is None
    assert tm_shop.choose(replace(s, party=(live(partner(level=50)),)), moves, compatible, owned=True)
    assert tm_shop.choose(replace(s, party=(replace(s.party[0], level=100, dvs=()),)),
                          moves, compatible, owned=True) is None
    slowbro = live(partner('SLOWBRO', level=50))
    assert tm_shop.projected_upgrade(slowbro, 229, moves, {slowbro.species: {229}}) is None


def test_greedy_choice_reassesses_after_one_tm_is_taught():
    first = live(partner('STARMIE', level=50))
    second = live(partner('BUTTERFREE', level=100))
    moves, compatible = {229: 94}, {first.species: {229}, second.species: {229}}
    s = shopper(party=(first, second), items=((229, 2),))
    assert tm_shop.choose(s, moves, compatible, owned=True)['target'] == 0
    taught = replace(first, moves=(33, 94, 0, 0))
    after = replace(s, party=(taught, second), items=((229, 1),))
    assert tm_shop.choose(after, moves, compatible, owned=True)['target'] == 1


THUNDERBOLT, THUNDER = 224, 225
ELECTRIC = {THUNDERBOLT: 85, THUNDER: 87}
# The Yellow post_game Haunter's Lick, Confuse Ray, Night Shade and Hypnosis.
HAUNTER_MOVES = [122, 109, 101, 95]


def test_a_purchase_saves_for_the_better_tm_for_the_same_slot_within_one_league_win(monkeypatch):
    from pokesim.battle_power import best_replacement
    from pokesim.policies.battle import HM_MOVES
    s = shopper(party=(live(partner('HAUNTER', level=53, moves=HAUNTER_MOVES)),))
    compatible = {s.party[0].species: {THUNDERBOLT, THUNDER}}
    # Both replace the same move, and Thunderbolt gains more.
    assert best_replacement(s.party[0], ELECTRIC[THUNDERBOLT], HM_MOVES) == best_replacement(
        s.party[0], ELECTRIC[THUNDER], HM_MOVES)
    bolt, thunder = (tm_shop.projected_upgrade(s.party[0], item, ELECTRIC, compatible) for item in (THUNDERBOLT, THUNDER))
    assert bolt['gain'] > thunder['gain']
    # Thunder is in reach and Thunderbolt is one League win away, ₽29,799, so the purse waits for Thunderbolt.
    waiting = replace(s, money=tm_shop.PRICES[THUNDER] + tm_shop.RESERVE)
    assert waiting.money + 29799 >= tm_shop.PRICES[THUNDERBOLT] + tm_shop.RESERVE
    assert tm_shop.choose(waiting, ELECTRIC, compatible, owned=False) is None
    ready = replace(s, money=tm_shop.PRICES[THUNDERBOLT] + tm_shop.RESERVE)
    assert tm_shop.choose(ready, ELECTRIC, compatible, owned=False)['item'] == THUNDERBOLT
    # A Thunderbolt standing down is not on sale, and past the bound in wins the cheaper TM is bought.
    assert tm_shop.choose(waiting, ELECTRIC, compatible, owned=False, skip=(THUNDERBOLT,))['item'] == THUNDER
    monkeypatch.setattr(tm_shop, 'SAVE_WINS', 0)
    assert tm_shop.choose(waiting, ELECTRIC, compatible, owned=False)['item'] == THUNDER


def test_a_better_tm_for_another_partner_does_not_hold_a_purchase():
    haunter = live(partner('HAUNTER', level=53, moves=HAUNTER_MOVES))
    gengar = live(partner('GENGAR', level=60, moves=HAUNTER_MOVES))
    compatible = {haunter.species: {THUNDER}, gengar.species: {THUNDERBOLT}}
    s = shopper(party=(haunter, gengar), money=tm_shop.PRICES[THUNDER] + tm_shop.RESERVE)
    assert tm_shop.projected_upgrade(gengar, THUNDERBOLT, ELECTRIC, compatible)
    plan = tm_shop.choose(s, ELECTRIC, compatible, owned=False)
    assert (plan['item'], plan['target']) == (THUNDER, 0)


PLAN = Goal('collect_plan', 'Plan', 'Choose a project')


def on_trip(shop_data):
    """A policy two steps into a TM trip, with the frames the second step counted."""
    policy = StrategicPolicy(1)
    policy.tm_moves, policy.tm_compatible = shop_data
    s = shopper()
    policy._tm_development(s, PLAN, False)
    policy._tm_development(replace(s, frame=s.frame + 120), PLAN, False)
    assert policy.collection.director.monitor.spent(f"tm:{policy.tm_plan['item']}") == 120
    return policy


def application_load(tmp_path, monkeypatch, shop_data, policy_state):
    """A new application emulator after its checkpoint loader read ``policy_state`` from a saved manifest."""
    import json
    from unittest.mock import Mock
    from pokesim import config
    from pokesim.emulator import Emulator
    from pokesim.play_clock import PlayClock
    from test_events import snap
    path = tmp_path / 'checkpoint.state'
    path.write_bytes(b'checkpoint')
    emu = Emulator.__new__(Emulator)
    emu.pb, emu.store, emu.rom_sha1 = Mock(), Store(tmp_path), 'test-rom'
    emu.play_clock, emu.input_epoch, emu.frame = PlayClock(), 0, 0
    emu.policy = StrategicPolicy(1)
    emu.policy.tm_moves, emu.policy.tm_compatible = shop_data
    metadata = {'rom_sha1': emu.rom_sha1, 'pyboy_version': '2.7.0', 'policy': config.POLICY,
                'policy_state': json.loads(json.dumps(policy_state)), 'run_memory': {}}
    monkeypatch.setattr(emu.store, 'checkpoint_metadata', lambda _: metadata)
    monkeypatch.setattr('pokesim.emulator.read_snapshot', lambda *_: snap())
    with closing(emu.store):
        emu._load_state_file(path)
    return emu.policy


def test_a_trip_under_way_goes_on_after_the_application_loads_its_save(tmp_path, monkeypatch, shop_data):
    policy = on_trip(shop_data)
    plan = policy.tm_plan
    loaded = application_load(tmp_path, monkeypatch, shop_data, policy.state_dict())
    # The same item for the same partner, whose signature compares as the cartridge reads it.
    assert loaded.tm_plan == plan
    assert loaded.tm_plan['signature'] == tm_shop.signature(shopper().party[plan['target']])
    # The save keeps the 120 frames spent, and the first step after the load adds none, since the time
    # before the save is not this run's.
    monitor, key = loaded.collection.director.monitor, f"tm:{plan['item']}"
    s = replace(shopper(), frame=shopper().frame + 5000)
    assert loaded._tm_development(s, PLAN, False)[0].key == 'buy_tm'
    assert loaded.tm_plan == plan and monitor.spent(key) == 120
    loaded._tm_development(replace(s, frame=s.frame + 60), PLAN, False)
    assert monitor.spent(key) == 180


def test_a_trip_under_way_goes_on_after_a_headless_resume(shop_data):
    import json
    from unittest.mock import Mock
    from pokesim.runtime.headless import HeadlessRun
    policy = on_trip(shop_data)
    run = HeadlessRun.__new__(HeadlessRun)
    run.pb, run.adapter, run.policy = Mock(), Mock(), StrategicPolicy(1)
    run.resume(json.loads(json.dumps({'policy_state': policy.state_dict()})))
    run.policy.on_restore()
    assert run.policy.tm_plan == policy.tm_plan and run.policy.tm_frame is None


def test_a_rewind_to_a_trip_that_has_since_stood_down_leaves_it_aside(shop_data):
    """The retry table outlives a rewind, so a save from before the trip stood down must not start it again."""
    import json
    policy = on_trip(shop_data)
    plan, saved = policy.tm_plan, json.loads(json.dumps(policy.state_dict()))
    monitor, key = policy.collection.director.monitor, f"tm:{plan['item']}"
    monitor.stand_down(key, policy.clock)
    policy.load_state_dict(saved)
    assert policy.tm_plan == plan and monitor.standing_down(key, policy.clock)
    s = replace(shopper(), frame=shopper().frame + 5000)
    goal, _ = policy._tm_development(s, PLAN, False)
    # The next best purchase may go instead, as after a stand-down without a load.
    assert (policy.tm_plan or {}).get('item') != plan['item'] and goal.title != policy._buy_goal(s, plan).title


def test_an_older_save_without_a_trip_starts_none(shop_data):
    policy = on_trip(shop_data)
    older = {key: value for key, value in policy.state_dict().items() if key != 'tm_plan'}
    policy.load_state_dict(older)
    assert policy.tm_plan is None
    unreadable = on_trip(shop_data)
    unreadable.load_state_dict({})
    assert unreadable.tm_plan is None


def test_a_paid_trip_never_starts_again_from_its_result(purchase_fixture, tmp_path, monkeypatch, shop_data):
    emu, before, item, _, _ = purchase_fixture
    # The save the sale starts from carries the trip under way.
    emu.store.write_checkpoint(b'source', {'frame': before.frame, 'policy_state': emu.policy.state_dict(),
                                           'run_memory': {}})
    assert emu.store.checkpoint_metadata(emu.store.latest_state())['policy_state']['tm_plan']
    tm_purchase.purchase(emu)
    assert emu.policy.tm_plan is None
    # The paid result is a save too, so loading it later must not start the trip again.
    result = emu.store.checkpoint_metadata(emu.store.latest_state())['policy_state']
    assert result['tm_plan'] is None
    later = tmp_path / 'later'
    later.mkdir()
    assert application_load(later, monkeypatch, shop_data, result).tm_plan is None
