"""Generation-specific contracts and optional real-cartridge regression checks."""
from dataclasses import replace
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from battle_fakes import fight, reading
from pokesim.cartridges import by_version, validate_starter, unpack
from pokesim.gen2.data import GameData, constants, number
from pokesim.gen2.navigation import Navigator
from pokecore.gen2.ram import calculated_stats, experience_at, experience_progress
from pokesim.gen2.sprites import portrait
from pokesim.gen2.web import Reference
from pokesim.play_clock import PlayClock
from pokesim.runtime.game_loop import GEN2_WAIT
from pokesim.runtime.policy import PolicyContext
from pokesim.runtime.supervision import Supervisor


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
def test_cartridge_starters_are_generation_specific(version):
    assert by_version(version).generation == 2
    for starter in ('random', 'chikorita', 'cyndaquil', 'totodile'):
        validate_starter(starter, version)
    with pytest.raises(ValueError):
        validate_starter('squirtle', version)
    with pytest.raises(ValueError):
        validate_starter('totodile', 'red')


@pytest.mark.parametrize('game,species,price', [('gold', 27, 700), ('silver', 23, 700), ('crystal', 202, 1500)])
def test_game_corner_prizes_follow_cartridge_versions(game, species, price):
    from pokesim.gen2.gamecorner import prizes
    assert (species, price, 'GOLDENROD') in prizes(game)
    assert (137, 5555 if game == 'crystal' else 9999, 'CELADON') in prizes(game)


@pytest.mark.parametrize('coins,money,target,button', [
    (0, 20000, 100, 'a'), (0, 20000, 5555, 'down'),
    (9500, 20000, 9999, 'a'), (9950, 20000, 9999, 'b'),
    (100, 20000, 100, 'b'), (0, 999, 100, 'b')])
def test_game_corner_coin_menu_respects_price_balance_and_case_capacity(coins, money, target, button):
    from pokesim.gen2.gamecorner import Coins
    rows = [''] * 18
    rows[6], rows[8], rows[10], rows[12] = '▶ 50 :  ¥1000', ' 500 : ¥10000', 'CANCEL', '┌'
    snapshot = SimpleNamespace(coins=coins, money=money, text='\n'.join(rows), tiles=rows)
    assert Coins(target).step(snapshot, None) == button


def test_game_corner_prize_stops_after_native_receipt():
    from pokesim.gen2.gamecorner import Prize
    snapshot = SimpleNamespace(owned={137}, text='CANCEL', tiles=[''] * 18)
    menu = Prize(137)
    assert menu.step(snapshot, None) == 'b'
    snapshot.text = ''
    assert menu.step(snapshot, None) is None


def test_game_corner_waits_for_earned_money(real_data):
    from pokesim.gen2.gamecorner import journey
    snapshot = SimpleNamespace(owned=set(), coins=0, money=0, hall_of_fame_count=2,
                               items=((real_data.items['COIN_CASE'], 1),))
    policy = SimpleNamespace(data=real_data, collection={})
    assert journey(policy, snapshot, None) is None
    assert policy.collection['funding'] == 3


def test_game_corner_funding_starts_the_league_run_in_the_same_decision(real_data, monkeypatch):
    # A Crystal replay alternated between the Tohjo Falls Moon Stone and League funding after every
    # Hall of Fame entry, because the Game Corner asked for funding and then let a later goal through.
    from pokesim.gen2 import celebi, contest, npc_trades, quests, ruins, tower
    from pokesim.gen2 import breeding
    from pokesim.gen2.collection import journey
    from pokesim.gen2.gamecorner import prizes
    from pokesim.gen2.policy import Goal, Policy
    for module in (ruins, tower, celebi, contest, breeding, npc_trades):
        monkeypatch.setattr(module, 'journey', lambda *args, **kwargs: None)
    monkeypatch.setattr(npc_trades, 'plan', lambda *args: (set(), []))
    monkeypatch.setattr(quests, 'gifts', lambda *args: None)
    monkeypatch.setattr(quests, 'trade_items', lambda *args: None)
    from pokesim.planning.arbiter import Tier
    policy = Policy(real_data)
    policy.person = lambda snapshot, key, *args: Goal(key, key, 'NEW_BARK_TOWN', 0, 0)
    prize = prizes(real_data.game)[-1][0]
    snapshot = SimpleNamespace(map=real_data.map_ids['NEW_BARK_TOWN'], can_catch=True, box_counts=(5,) * 14,
        hall_of_fame_count=11, money=32980, coins=0, items=((real_data.items['COIN_CASE'], 1),),
        pockets={'balls': [(real_data.items['POKE_BALL'], 14)]}, daycare=(None, None), party=(), stored=(),
        owned=set(range(1, 252)) - {prize}, event=lambda name: name != 'EVENT_WILLS_ROOM_ENTRANCE_CLOSED')
    policy.collection['funding'] = 11
    assert journey(policy, snapshot, None, Goal).key == 'funds_will'
    assert policy.collection['funding'] == 12
    # The League run is the collection's only offer, as upkeep from funding, and no rung's pick stands.
    [offered] = policy.collection_offers
    assert (offered.source, offered.candidate.tier) == ('funding', Tier.UPKEEP)
    assert policy.ladder_rung == 'funding' and policy.ladder_pick is None
    assert journey(policy, snapshot, None, Goal).key == 'funds_will'


def test_game_corner_menu_survives_policy_reload(real_data):
    from pokesim.gen2.gamecorner import Coins
    from pokesim.gen2.policy import Policy
    first = Policy(real_data)
    first.menu = Coins(5555)
    second = Policy(real_data)
    second.load_state_dict(first.state_dict())
    assert second.menu == first.menu


def test_constant_parser_accounts_for_item_holes_and_hm_aliases(tmp_path):
    source = tmp_path / 'constants.asm'
    source.write_text('const_def $bf\nadd_tm DYNAMICPUNCH\nconst ITEM_C0\nadd_tm HEADBUTT\nadd_hm CUT\n', encoding='utf-8')
    result = constants(source)
    assert result['TM01'] == result['TM_DYNAMICPUNCH'] == 191
    assert result['TM02'] == 193
    assert result['HM01'] == result['HM_CUT'] == 194


def test_integer_expression_parser_rejects_code():
    assert number('$10 | %11') == 19
    with pytest.raises(ValueError):
        number('__import__("os").system("exit")')


@pytest.mark.parametrize('growth,total', [('FAST', 800000), ('MEDIUM_FAST', 1000000),
                                          ('MEDIUM_SLOW', 1059860), ('SLOW', 1250000)])
def test_experience_curves(growth, total):
    assert experience_at(100, growth) == total
    assert experience_progress(total, 100, growth)['percent'] == 100
    assert experience_progress(total, 100, growth)['remaining'] == 0


def test_generation_two_special_stats_share_dv_and_training():
    stats = calculated_stats([100, 100, 100, 100, 120, 80], 100, (15,) * 5, (65535,) * 5)
    assert stats == (403, 298, 298, 298, 338, 258)


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real_data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


def test_real_reference_has_all_species_correct_types_and_versioned_encounters(real_data):
    data = real_data
    assert len(data.species) == len(data.moves) == 251
    assert data.type_names[9] == 'Steel'
    assert data.type_names[27] == 'Dark'
    assert data.species[208]['front_symbol'] == 'SteelixFrontpic'
    assert data.items['HM_CUT'] == data.items['HM01']
    reference = json.loads(Reference(data).json(data.game))
    assert reference['count'] == 251
    assert reference['entries'][154]['hms'] == ['Cut']
    assert reference['entries'][18]['locations']
    by = {entry['name']: entry for entry in reference['entries']}
    # Read more uses Red's link targets with the Johto name and number.
    assert by['Celebi']['links']['serebii'] == 'https://www.serebii.net/pokedex/251.shtml'
    assert by['Mr.Mime']['links']['bulbapedia'] == 'https://bulbapedia.bulbagarden.net/wiki/Mr.%20Mime_(Pok%C3%A9mon)'
    places = lambda name, method: [place for place in by[name]['locations'] if place['method'] == method]
    assert places('Eevee', 'gift')[0]['detail'] == 'Bill’s Eevee'
    assert places('Lugia', 'static')[0]['map_name'] == 'Whirl Islands chamber'
    assert places('Onix', 'trade') == [{'map': data.map_ids['VIOLET_KYLES_HOUSE'], 'map_name': "Violet Kyle's House",
                                        'method': 'trade', 'method_label': 'In-game trade', 'level_range': None,
                                        'gives': 'Bellsprout', 'detail': 'Kyle trades it'}]
    assert places('Abra' if data.game == 'crystal' else 'Eevee', 'prize')[0]['method_label'] == 'Game Corner prize'
    fishing = places('Magikarp', 'fish')
    assert {place['rod'] for place in fishing} == {'Old Rod', 'Good Rod', 'Super Rod'}
    assert all(place['method_label'] == 'Fishing' for place in fishing)
    assert data.matchups[(data.types['DARK'], data.types['PSYCHIC_TYPE'])] == 2


def test_full_box_gift_preserves_existing_native_names(real_data):
    from collections import defaultdict
    from pokecore.gen2.ram import Memory, read_snapshot
    from pokesim.gen2.rewards import gift
    class BankedMemory:
        def __init__(self):
            self.banks = defaultdict(lambda: bytearray(65536))

        def __getitem__(self, key):
            bank, address = key if isinstance(key, tuple) else (0, key)
            return self.banks[bank][address]

        def __setitem__(self, key, value):
            bank, address = key if isinstance(key, tuple) else (0, key)
            self.banks[bank][address] = value

    memory = BankedMemory()
    mem = Memory(memory, real_data)
    for slot in range(19):
        gift(memory, real_data, 161, str(slot), 1, slot)
    before = read_snapshot(memory, real_data)
    for slot, mon in enumerate(before.stored):
        assert mon.nick == real_data.text(mem.read('sBox2MonNicknames', 11, slot * 11))
    originals = mem.read('sBox2MonOTs', 19 * 11)
    gift(memory, real_data, 151, 'final slot', 1, 19)
    after = read_snapshot(memory, real_data)
    assert after.stored[:-1] == before.stored
    assert after.stored[-1].species == 151
    assert mem.read('sBox2MonOTs', 19 * 11) == originals
    assert real_data.text(mem.read('sBox2MonOTs', 11, 19 * 11)) == 'POKESIM'


def test_all_cartridge_portraits_decode(real_data):
    directory = os.environ.get('GEN2_CARTRIDGE_DIR')
    if not directory:
        pytest.skip('Set GEN2_CARTRIDGE_DIR to private extracted cartridges')
    raw = (Path(directory) / (real_data.game + '.gbc')).read_bytes()
    assert unpack(raw) == raw
    for dex in range(1, 252):
        image = Image.open(io.BytesIO(portrait(raw, real_data, dex)))
        assert image.size == (56, 56)
        assert image.getbbox() is not None


def test_item_menu_matches_cut_without_spending_fury_cutter():
    from pokesim.gen2.menus import choose
    rows = (' 49▶FURY CUTTER   ', ' H1 CUT           ')
    assert choose(rows, 'CUT', exact=True) == 'down'


def test_routes_can_reenter_a_map_through_a_different_component():
    from types import SimpleNamespace
    from pokesim.gen2.routes import Regions
    maps = {
        1: {'width': 5, 'height': 3, 'collision': [0, 0, 7, 0, 0, 0, 0x72, 7, 0x72, 0, 0, 0, 7, 0, 0],
            'connections': [], 'objects': [], 'warps': [{'x': 1, 'y': 1, 'map': 2, 'warp': 1},
                                         {'x': 3, 'y': 1, 'map': 2, 'warp': 2}]},
        2: {'width': 3, 'height': 3, 'collision': [0, 0, 0, 0x72, 0, 0x72, 0, 0, 0],
            'connections': [], 'objects': [], 'warps': [{'x': 0, 'y': 1, 'map': 1, 'warp': 1},
                                         {'x': 2, 'y': 1, 'map': 1, 'warp': 2}]},
    }
    permissions = [0] * 256
    permissions[7] = 15
    routes = Regions(SimpleNamespace(maps=maps, permissions=permissions))
    result = routes.route(SimpleNamespace(map=1, x=0, y=1), 1, [(4, 1)])
    assert [edge[1][0] for edge in result] == [2, 1]
    assert result[-1][1][1] != result[0][0][1]


def test_battle_selects_an_available_move_after_disable(real_data):
    from types import SimpleNamespace
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, starter='cyndaquil')
    mon = SimpleNamespace(species=156, level=25, egg=False, moves=(15, 43, 108, 52), pp=(30, 30, 20, 20), stats=(90, 60, 50, 70, 70, 60))
    snapshot = SimpleNamespace(text='Disabled!', tiles=('Disabled!',), party=[mon], in_battle=2,
                               enemy_species=39, enemy_level=25, enemy_hp=60, badges=0, owned=set(), can_catch=True, pockets={'balls': []})
    values = {'wCurBattleMon': 0, 'wMenuCursorY': 4, 'wPlayerDisableCount': 72, 'wDisabledMove': 52}
    assert fight(policy, snapshot, SimpleNamespace(byte=lambda name: values.get(name, 0))).button == 'up'


def test_level_up_replacement_preserves_hm_moves(real_data):
    from types import SimpleNamespace
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, starter='cyndaquil')
    mon = SimpleNamespace(species=156, level=25, egg=False, moves=(15, 43, 108, 52), pp=(30, 30, 20, 20), stats=(90, 60, 50, 70, 70, 60))
    snapshot = SimpleNamespace(text='Which move should be forgotten?\n▶CUT\nLEER\nSMOKESCREEN\nEMBER',
                               tiles=(), party=[mon], in_battle=2, enemy_species=39, enemy_level=25, enemy_hp=60,
                               badges=0, owned=set(),
                               can_catch=True, pockets={'balls': []})
    values = {'wCurBattleMon': 0, 'wMenuCursorY': 1}
    started = []
    # The Core shortcut is tried first. When it is refused, the move list is answered directly.
    policy.battle_task = lambda task, snapshot, mem: started.append(task)
    assert fight(policy, snapshot, SimpleNamespace(byte=lambda name: values.get(name, 0))).button == 'down'
    assert type(started[0]).__name__ == 'Learn' and started[0].forget in (1, 2, 3)
    assert policy.learn_slot(SimpleNamespace(moves=(15, 57, 70, 148))) == 'keep'


def test_hm_pack_label_ignores_decorative_tiles():
    from pokesim.gen2.menus import choose
    rows = ('ヂヅデド H4 STRENGTH    ', '       ▶CANCEL      ')
    assert choose(rows, 'STRENGTH', exact=True) == 'up'


def test_policy_checkpoint_retains_active_menu(real_data):
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.menus import Teach
    policy = Policy(real_data, starter='totodile')
    policy.menu = Teach(70, 0, 23)
    policy.learning = True
    policy.interaction = (263, 4, 3)
    restored = Policy(real_data, starter='cyndaquil')
    restored.load_state_dict(json.loads(json.dumps(policy.state_dict())))
    restored.on_restore()
    assert restored.menu == policy.menu
    assert restored.interaction == policy.interaction
    assert restored.learning


def test_each_errand_saves_its_own_state_under_the_save_version(real_data):
    from pokesim.gen2.policy import SAVE_VERSION, Policy
    policy = Policy(real_data, seed=3, starter='totodile')
    policy.heal.map = 263
    policy.shop.purchase, policy.shop.location, policy.shop.held = (4, 20), (1030, 'Clerk', 4), True
    state = json.loads(json.dumps(policy.state_dict()))
    assert state['version'] == SAVE_VERSION
    assert state['errands'] == {'heal': {'map': 263},
                                'shop': {'purchase': [4, 20], 'location': [1030, 'Clerk', 4], 'held': True}}
    assert not {'healing_map', 'shopping', 'shop_location'} & set(state)
    restored = Policy(real_data, starter='cyndaquil')
    restored.load_state_dict(state)
    assert (restored.starter, restored.rng.random()) == ('totodile', policy.rng.random())
    assert restored.heal.map == 263
    assert (restored.shop.purchase, restored.shop.location, restored.shop.held) == ((4, 20), (1030, 'Clerk', 4), True)


def test_a_version_1_save_loads_its_errands_from_the_flat_keys(real_data):
    from pokesim.gen2.policy import Policy
    state = {key: value for key, value in Policy(real_data, starter='totodile').state_dict().items()
             if key not in {'version', 'errands'}}
    state.update(healing_map=263, shopping=[4, 20], shop_location=[1030, 'Clerk', 4])
    restored = Policy(real_data, starter='cyndaquil')
    restored.load_state_dict(state)
    assert restored.starter == 'totodile' and restored.heal.map == 263
    assert (restored.shop.purchase, restored.shop.location) == ((4, 20), (1030, 'Clerk', 4))
    # A save from a later build is not read, so the policy starts afresh.
    later = Policy(real_data, starter='cyndaquil')
    later.load_state_dict({**state, 'version': 99})
    assert later.starter == 'cyndaquil' and later.heal.map is None and later.completed == {}


def test_a_capture_replays_with_the_stand_downs_that_were_still_waiting(real_data):
    # A capture keeps only the policy's save. Its replay starts with no tables, on its own clock 840 frames
    # ahead of the play clock the live run counted on.
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.standdown import hunt_key, stand_down, standing_down
    from pokesim.runtime.supervision import Tables
    live = Policy(real_data, seed=3, starter='totodile')
    live.clock = 500_000
    stand_down(live, hunt_key(201))
    until = stand_down(live, hunt_key(201))
    live.clock += 600
    state = json.loads(json.dumps(live.state_dict()))
    replay = Policy(real_data, starter='totodile')
    start = live.clock + 840
    replay.monitor_tables = Tables(clock=lambda: start)
    replay.load_state_dict(state)
    left = until - live.clock
    for clock, waiting in ((start, True), (start + left - 1, True), (start + left, False)):
        replay.clock = clock
        assert standing_down(replay, hunt_key(201)) is waiting
    # A reload keeps the adventure's own tables, which are newer than the save's.
    reload = Policy(real_data, starter='totodile')
    reload.monitor_tables['stood_down'] = {hunt_key(152): 1}
    reload.load_state_dict(state)
    assert reload.monitor_tables['stood_down'] == {hunt_key(152): 1}


def test_a_refused_hunt_stays_stood_down_through_a_stall_reload(real_data, monkeypatch):
    # The stand-down is kept in the monitor's tables (runtime/supervision.Tables), in the adventure store
    # and not in the save. A stall reload brings back the save's target, and the next decision drops it
    # again, even once the battle would keep the catch, until the stand-down's wait runs out.
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.standdown import hunt_key, standing_down
    policy = Policy(real_data, seed=3, starter='totodile')
    policy.clock = 500_000
    policy.no_room = lambda snapshot: False
    view = SimpleNamespace(owned=frozenset(range(1, 252)), party=(), stored=(), items=(), pockets={'balls': ((5, 10),)})
    row = next(row for row in real_data.encounters if row['species'] == 16 and row['time'] in {'any', 'day'})
    policy.collection['prerequisites'] = [16]
    policy.collection['target'] = {**row, 'started': 0}
    save = json.loads(json.dumps(policy.state_dict()))
    refused = {16}
    monkeypatch.setattr(collection, 'hunt_refused', lambda policy, snapshot, species, keeps=None: species in refused)
    monkeypatch.setattr(collection, 'hunt', lambda policy, snapshot, Goal: 'walk')
    assert collection.pokedex_hunt(policy, view, None, 'day') is None
    assert policy.collection['target'] is None and standing_down(policy, hunt_key(16))
    policy.load_state_dict(save)
    assert policy.collection['target']['species'] == 16
    refused.clear()
    assert collection.pokedex_hunt(policy, view, None, 'day') is None
    assert policy.collection['target'] is None and standing_down(policy, hunt_key(16))


def test_lighthouse_route_does_not_walk_across_a_hole(real_data):
    from pokesim.gen2.routes import Regions
    source = real_data.map_ids['OLIVINE_LIGHTHOUSE_4F']
    target = real_data.map_ids['OLIVINE_LIGHTHOUSE_6F']
    route = Regions(real_data).route(SimpleNamespace(map=source, x=13, y=3), target, [(8, 9)], cut=True, surf=True)
    assert route
    assert len(route) >= 4
    assert route[-1][1][0] == target


def test_strength_plan_can_move_a_blocking_stone():
    from pokesim.gen2.puzzles import push_plan
    grid = [7] * 35
    for y in range(1, 4):
        for x in range(1, 6):
            grid[y * 7 + x] = 0
    grid[2 * 7 + 5] = 0x60
    permissions = [0] * 256
    permissions[7] = 15
    plan = push_plan(grid, 7, 5, permissions, (1, 2), [(3, 2), (4, 2)], 0, (5, 2))
    assert plan
    positions = [(3, 2), (4, 2)]
    directions = {'up': (0, -1), 'down': (0, 1), 'left': (-1, 0), 'right': (1, 0)}
    moved_blocker = False
    for stand, direction in plan:
        dx, dy = directions[direction]
        stone = (stand[0] + dx, stand[1] + dy)
        index = positions.index(stone)
        moved_blocker |= index == 1
        positions[index] = (stone[0] + dx, stone[1] + dy)
    assert moved_blocker
    assert positions[0] == (5, 2)


def test_fishing_and_tree_encounters_are_versioned_reference_data(real_data):
    methods = {row['method'] for row in real_data.encounters}
    assert {'old rod', 'good rod', 'super rod', 'headbutt', 'rock smash'} <= methods
    olivine = real_data.map_ids['OLIVINE_CITY']
    assert any(row['map'] == olivine and row['species'] == 98 and row['method'] == 'good rod'
               for row in real_data.encounters)


def test_menu_labels_ignore_background_beside_dialogue_and_pack():
    from pokesim.gen2.menus import choose
    assert choose(('  ザザザ│▶Weak person │', 'ぷザザ  │ Anybody     │'), 'Anybody', exact=True) == 'down'
    assert choose(('グギガゲゴ   FULL RESTORE', '       ▶CANCEL'), 'FULL RESTORE', exact=True) == 'up'


def test_kanto_objectives_use_scripts_available_in_every_version(real_data):
    from pathlib import Path
    import re
    from pokesim.gen2 import kanto
    text = Path(kanto.__file__).read_text(encoding='utf-8')
    for event in re.findall(r"snapshot.event\('([^']+)'\)", text):
        assert event in real_data.events
    for name, script in re.findall(r"'([A-Z][A-Z_0-9]+)', '([A-Za-z0-9_]+)'\)", text):
        assert name in real_data.map_ids
        assert any(obj['script'] == script for obj in real_data.maps[real_data.map_ids[name]]['objects'])


def test_cave_exit_cannot_teleport_to_the_other_side_of_the_mountain(real_data):
    from pokesim.gen2.routes import Regions
    regions = Regions(real_data)
    route44 = real_data.map_ids['ROUTE_44']
    route = regions.route(SimpleNamespace(map=route44, x=56, y=8), real_data.map_ids['ELMS_LAB'],
                          [(5, 3)], cut=True, surf=True)
    assert route
    assert route[0][1][0] != real_data.map_ids['ICE_PATH_1F']
    memberships = regions.memberships(route44, (56, 7), True, True)
    assert memberships == regions.memberships(route44, (56, 8), True, True)


def test_visible_person_is_not_removed_by_stale_object_fallback():
    data = SimpleNamespace(maps={1: {'width': 3, 'height': 1, 'collision': [0, 0, 0],
                                     'objects': [], 'warps': []}}, permissions=[0] * 256)
    snapshot = SimpleNamespace(map=1, x=0, y=0, badges=0, party=[], objects=[(1, 1, 0)])
    assert Navigator(data).local(snapshot, [(2, 0)]) is None


def test_pokedex_number_is_not_mistaken_for_a_tm_menu(real_data):
    from pokesim.gen2.policy import Policy
    rows = [''] * 18
    rows[8] = '    161'
    rows[3] = 'SENTRET'
    rows[7] = 'HT  2 07'
    policy = Policy(real_data)
    policy.needed_move = lambda snapshot: 57
    snapshot = SimpleNamespace(text='\n'.join(rows), tiles=rows, party=[], in_battle=1,
                               enemy_species=161, enemy_level=5, enemy_hp=20, owned=set(), can_catch=True,
                               pockets={'balls': [(1, 5)], 'key': []})
    action = fight(policy, snapshot, SimpleNamespace(byte=lambda name: 3))
    assert action.button == 'a'


def test_radio_can_open_when_the_pokegear_icon_is_not_text():
    from pokesim.gen2.menus import Radio
    rows = ('│▶PACK   │', '│   GEAR │', '│ SAVE   │')
    snapshot = SimpleNamespace(text='\n'.join(rows), tiles=rows)
    assert Radio().step(snapshot, None) == 'down'


def test_snorlax_blocks_its_whole_footprint_until_the_battle(real_data):
    from pokecore.gen2.maps import travel_collision
    mid = real_data.map_ids['VERMILION_CITY']
    entry = real_data.maps[mid]
    original = list(entry['collision'])
    before = travel_collision(real_data, SimpleNamespace(event=lambda event: False), mid, original)
    for x, y in ((34, 8), (35, 8), (34, 9), (35, 9)):
        assert before[y * entry['width'] + x] == 7
    after = travel_collision(real_data, SimpleNamespace(event=lambda event: True), mid, original)
    assert after == original


@pytest.mark.parametrize('species,item,result', [(64, None, 65), (67, None, 68), (75, None, 76),
    (93, None, 94), (61, 'KINGS_ROCK', 186), (79, 'KINGS_ROCK', 199), (95, 'METAL_COAT', 208),
    (123, 'METAL_COAT', 212), (117, 'DRAGON_SCALE', 230), (137, 'UP_GRADE', 233),
    (64, 'EVERSTONE', 64), (95, None, 95)])
def test_gen2_trade_evolution_requirements(real_data, species, item, result):
    from pokesim.gen2.cable_verification import evolved_species
    assert evolved_species(bytes([species, real_data.items[item] if item else 0])) == result


def test_a_gen2_exchange_is_checked_by_cores_trade_rules(monkeypatch):
    # The app kept its own copy of core's evolution, friendship and received checks, free to drift from it.
    from pokecore import trade
    from pokesim.gen2 import cable_verification as verification
    row = {'struct': bytes(48), 'nickname': b'A', 'trainer': b'B'}
    snapshot = SimpleNamespace(step_count=0, happiness_cycle=0, party=[SimpleNamespace(egg=False)] * 2)
    calls = []

    def received(*args, **kwargs):
        raise LookupError('core checked the received Pokemon')

    monkeypatch.setattr(verification, 'party', lambda pb, data: [row, row])
    monkeypatch.setattr(verification, 'read_snapshot', lambda *args: snapshot)
    monkeypatch.setattr(verification, 'gen2_untraded_party', lambda *args, **kwargs: calls.append(kwargs) or [row])
    monkeypatch.setattr(verification, 'verify_gen2_received', received)
    side = SimpleNamespace(pb=SimpleNamespace(memory=None), data=SimpleNamespace(species={}, text=str), frame=0)
    with pytest.raises(LookupError, match='core checked'):
        verification.verify_exchange(side, [row, row], row, 1, snapshot)
    assert calls == [{'friendship_step': False, 'eggs': [False, False]}]
    assert verification.evolved_species is trade.gen2_evolved_species


def test_battle_transition_graphics_do_not_open_the_pack(real_data):
    from pokesim.gen2.policy import Policy
    rows = [''] * 18
    rows[0] = 'ぐげござじずぜぞだちづでど'
    rows[12] = '┌──────────────────┐'
    policy = Policy(real_data)
    policy.needed_move = lambda snapshot: 57
    snapshot = SimpleNamespace(text='\n'.join(rows), tiles=rows, party=[], in_battle=2,
                               enemy_species=161, enemy_level=5, enemy_hp=20, owned=set(), can_catch=True,
                               pockets={'balls': [(1, 5)], 'key': []})
    action = fight(policy, snapshot, SimpleNamespace(byte=lambda name: 1))
    assert action.button == 'b' and action.gap >= 48


def test_walk_routes_do_not_treat_the_magnet_train_as_a_door(real_data):
    nav = Navigator(real_data)
    goldenrod = real_data.map_ids['GOLDENROD_MAGNET_TRAIN_STATION']
    saffron = real_data.map_ids['SAFFRON_MAGNET_TRAIN_STATION']
    assert saffron not in {mid for mid, _, _ in nav.edges(goldenrod)}


def test_level_goals_credit_ancestors_without_crediting_siblings(real_data):
    from pokesim.gen2.tracking import level_credit
    assert level_credit(real_data, 157) == {155, 156, 157}
    assert level_credit(real_data, 196) == {133, 196}
    assert 197 not in level_credit(real_data, 196)
    assert level_credit(real_data, 95) == {95}


def test_training_uses_matching_time_for_eevee(real_data):
    from pokesim.gen2.training import projects
    mon = SimpleNamespace(species=133, egg=False, level=20, experience=8000, friendship=220,
                          box=None, trainer_id=1, dvs=(10, 10, 10, 10, 10))
    snapshot, policy = SimpleNamespace(items=[], party=(mon,), stored=(), owned={133}), SimpleNamespace(data=real_data)
    assert {row[4] for row in projects(policy, snapshot, 'day')} == {196}
    assert {row[4] for row in projects(policy, snapshot, 'night')} == {197}


def test_leaf_stone_evolves_a_peer_request_when_the_only_copy_is_a_kept_veteran(real_data):
    from pokesim.gen2.training import projects
    stone = real_data.items['LEAF_STONE']

    def mon(species, box, stat_exp, level=40):
        return SimpleNamespace(species=species, egg=False, level=level, experience=100000, friendship=70,
                               box=box, trainer_id=1, dvs=(9, 9, 9, 9, 9), shiny=False, held_item=0,
                               stat_exp=(stat_exp,) * 5, position=0)
    veteran, seed = mon(103, 6, 18000), mon(102, 14, 0, level=23)
    snapshot = SimpleNamespace(items=[(stone, 1)], party=(), stored=(veteran, seed), owned={102, 103})
    policy = SimpleNamespace(data=real_data)
    # Without a request the owned entry needs no stone.
    assert not projects(policy, snapshot, 'day')
    # Peers ask for Exeggutor, and the only copy here is a trained partner automatic trading keeps.
    rows = projects(policy, snapshot, 'day', {103: 2})
    assert [(row[4], row[5]) for row in rows] == [(103, stone)]
    # A spare copy can travel instead, so the stone stays in the bag.
    spare = mon(103, 7, 0)
    snapshot.stored = (veteran, seed, spare)
    assert not projects(policy, snapshot, 'day', {103: 2})
    # The stone is kept for this cartridge's own missing Vileplume.
    snapshot.stored = (veteran, seed, mon(44, 3, 0, level=30))
    assert {row[4] for row in projects(policy, snapshot, 'day', {103: 2})} == {45}


def test_a_stone_for_a_peer_goes_only_to_a_copy_that_could_travel_once_evolved(real_data):
    from pokesim.gen2.item_sources import item_needs
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import journey, projects
    stone = real_data.items['THUNDERSTONE']

    def mon(species, box, stat_exp, level=100):
        return SimpleNamespace(species=species, egg=False, level=level, experience=1000000, friendship=70,
                               box=box, trainer_id=1, dvs=(9, 9, 9, 9, 9), shiny=False, held_item=0,
                               stat_exp=(stat_exp,) * 5, position=0, moves=())
    # Peers ask for Raichu, and the only Raichu here is a veteran automatic trading keeps. So is the
    # Pikachu, whose stat experience stays through evolution, so its Raichu could never travel either.
    raichu, pikachu = mon(26, 3, 65535), mon(25, 4, 65535)
    snapshot = SimpleNamespace(items=[(stone, 1)], party=(), stored=(raichu, pikachu), owned=frozenset({25, 26}))
    assert not projects(SimpleNamespace(data=real_data), snapshot, 'day', {26: 2})
    assert item_needs(_item_policy(real_data, {26: 2}), SimpleNamespace(**{**vars(snapshot), 'items': ()})) == {}
    # A Pikachu that could travel gets the stone, and the bag lacks one until it is there.
    fresh = mon(25, 4, 0, level=20)
    snapshot.stored = (raichu, fresh)
    assert [(row[4], row[5]) for row in projects(SimpleNamespace(data=real_data), snapshot, 'day', {26: 2})] == [(26, stone)]
    assert item_needs(_item_policy(real_data, {26: 2}), SimpleNamespace(**{**vars(snapshot), 'items': ()})) == {stone: 1}
    # A stone project kept from before is dropped once its trainee's Raichu could not travel.
    policy = SimpleNamespace(data=real_data, demand={26: 2}, monitor_tables={}, clock=0, decisions=0,
                             collection={'training': {'identity': [1, [9, 9, 9, 9, 9]], 'species': 25,
                                                      'target': 26, 'item': stone}})
    snapshot.stored = (raichu, pikachu)
    snapshot.map, snapshot.x, snapshot.y = real_data.map_ids['GOLDENROD_CITY'], 1, 1
    assert journey(policy, snapshot, SimpleNamespace(byte=lambda name: 1), Goal) is None
    assert policy.collection['training'] is None


def _clefs(real_data):
    """A Silver party lead, a Clefable that could travel and a boxed Clefairy that could travel, with a
    Moon Stone in the bag."""
    def mon(species, box, level, dvs):
        return SimpleNamespace(species=species, egg=False, level=level, experience=100000, friendship=70,
                               box=box, trainer_id=13132, dvs=dvs, shiny=False, held_item=0,
                               stat_exp=(0,) * 5, position=0, moves=())
    lead = mon(157, None, 100, (9, 9, 9, 9, 9))
    clefable, clefairy = mon(36, None, 8, (1, 12, 14, 14, 11)), mon(35, 11, 30, (3, 14, 8, 7, 15))
    return lead, clefable, clefairy, real_data.items['MOON_STONE']


def test_a_stone_for_a_peer_sees_a_party_copy_the_peer_store_would_box(real_data):
    from pokesim.gen2.training import kept_projects, projects
    lead, clefable, clefairy, stone = _clefs(real_data)
    policy = SimpleNamespace(data=real_data, demand={36: 1}, monitor_tables={}, clock=0, decisions=0, returned=frozenset(),
                             collection={'training': {'identity': [13132, [1, 12, 14, 14, 11]], 'species': 36,
                                                      'target': 36, 'postgame': True}})
    # Raikou still roams, so a roaming search's sleeper is kept (breeding.hatch_spares).
    roamers = ({'species': 243, 'map': real_data.map_ids['CHERRYGROVE_CITY']},)

    def view(party, stored):
        return SimpleNamespace(items=[(stone, 1)], party=party, stored=stored, owned=frozenset({35, 36, 157}),
                               roamers=roamers, event=lambda flag: False)
    # A peer asks for Clefable. A Silver run withdrew its Clefable to train, and the Clefable in the
    # party started a Moon Stone project for the Clefairy, which dropped the training. The peer store
    # then boxed the Clefable, and the boxed copy ended the stone project, so training withdrew it
    # again, every minute for hours. The peer store boxes this Clefable, so the answer is the same
    # with it in the party and in the box.
    boxed_clefable = SimpleNamespace(**{**vars(clefable), 'box': 12, 'position': 4})
    party, boxed = view((lead, clefable), (clefairy,)), view((lead,), (clefairy, boxed_clefable))
    assert projects(policy, party, 'day', {36: 1}) == projects(policy, boxed, 'day', {36: 1}) == []
    # Training puts the Clefable in the lead. Once another goal drops the training, the level reorder
    # moves the level 100 lead back in front and the peer store boxes the Clefable, so it counts too.
    assert projects(policy, view((clefable, lead), (clefairy,)), 'day', {36: 1}) == []
    # Within 5 levels of the rest the Clefable keeps the lead, the peer store keeps it, and the stone
    # project starts.
    close = SimpleNamespace(**{**vars(lead), 'level': 12})
    assert [(row[4], row[5]) for row in projects(policy, view((clefable, close), (clefairy,)), 'day', {36: 1})] \
        == [(36, stone)]
    # The kept answer follows the peer store: once a plan keeps the Clefable, the stone project starts.
    assert kept_projects(policy, party, 'day') == []
    policy.collection['roam_lead'] = [13132, [1, 12, 14, 14, 11]]
    assert [(row[4], row[5]) for row in kept_projects(policy, party, 'day')] == [(36, stone)]


def test_a_stone_for_a_peer_still_starts_beside_a_lead_the_peer_store_keeps(real_data):
    from pokesim.gen2.training import projects
    _, clefable, clefairy, stone = _clefs(real_data)
    policy = SimpleNamespace(data=real_data, demand={36: 1}, monitor_tables={}, clock=0, decisions=0, collection={})
    snapshot = SimpleNamespace(items=[(stone, 1)], party=(clefable,), stored=(clefairy,), owned=frozenset({35, 36}))
    # The peer store never boxes the party lead, so a lead Clefable never reaches the peer, and the
    # Clefairy gets the stone.
    assert [(row[4], row[5]) for row in projects(policy, snapshot, 'day', {36: 1})] == [(36, stone)]


def test_real_move_and_machine_names_do_not_shift_at_alias_constants(real_data):
    assert real_data.moves[19]['name'] == 'Fly'
    assert real_data.items['HM02'] == real_data.items['HM_FLY'] == 244
    assert real_data.items['TM23'] == real_data.items['TM_IRON_TAIL']
    assert real_data.item_names[real_data.items['EXP_SHARE']].upper() == 'EXP.SHARE'


def test_pack_labels_match_the_cartridge_poke_accent():
    from pokesim.gen2.menus import choose
    assert choose(('▶POKé BALL', ' CANCEL'), 'POKÉ BALL', exact=True) == 'a'


def started(policy):
    """Report a Core battle shortcut by what it asks for, since fake memory cannot drive it."""
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    return policy


def test_battle_switch_submenu_without_a_shortcut_is_closed(real_data):
    from pokesim.gen2.policy import Policy
    rows = ('▷ MOPTAX', '│ SWITCH│', '│ STATS │', '│▶CANCEL│')
    snapshot = SimpleNamespace(text='\n'.join(rows), tiles=rows, party=[], in_battle=2,
                               enemy_species=161, enemy_level=5, enemy_hp=20, owned=set(), can_catch=True, pockets={'balls': [], 'key': []})
    policy = Policy(real_data)
    policy.needed_move = lambda snapshot: 57
    assert fight(policy, snapshot, SimpleNamespace(byte=lambda name: 0)).button == 'b'


def test_refused_switch_text_is_closed(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    policy.needed_move = lambda snapshot: 57
    snapshot = SimpleNamespace(text='There is no will to battle!', tiles=(), party=[], in_battle=2,
                               enemy_species=161, enemy_level=5, enemy_hp=20, owned=set(), can_catch=True, pockets={'balls': []})
    assert fight(policy, snapshot, SimpleNamespace(byte=lambda name: 0)).button == 'b'


def test_tyrogue_training_selects_the_actual_stat_branch(real_data):
    from pokesim.gen2.training import projects
    mon = SimpleNamespace(species=236, egg=False, level=19, experience=6859, friendship=70,
                          box=None, trainer_id=1, dvs=(10,) * 5, stat_exp=(0,) * 5)
    snapshot, policy = SimpleNamespace(items=[], party=(mon,), stored=(), owned={236}), SimpleNamespace(data=real_data)
    assert {row[4] for row in projects(policy, snapshot, 'day')} == {237}
    mon.dvs = (10, 15, 0, 10, 10)
    assert {row[4] for row in projects(policy, snapshot, 'day')} == {106}
    mon.dvs = (10, 0, 15, 10, 10)
    assert {row[4] for row in projects(policy, snapshot, 'day')} == {107}


def test_breeding_observes_baby_groups_gender_and_related_dvs(real_data):
    from pokecore.gen2.breeding import offspring
    def mon(species, gender, defense, special):
        return SimpleNamespace(species=species, gender=gender, egg=False, dvs=(0, 0, defense, 0, special))
    ditto = mon(132, 'Genderless', 3, 4)
    pikachu = mon(25, 'Male', 2, 4)
    assert offspring(real_data, ditto, pikachu) == {172}
    assert not offspring(real_data, ditto, mon(25, 'Female', 3, 12))
    assert not offspring(real_data, ditto, mon(172, 'Female', 2, 4))
    assert not offspring(real_data, ditto, mon(30, 'Female', 2, 4))
    assert not offspring(real_data, ditto, mon(132, 'Genderless', 2, 4))
    assert offspring(real_data, mon(39, 'Female', 3, 4), pikachu) == {174}
    assert not offspring(real_data, mon(39, 'Male', 3, 4), pikachu)


def test_tree_rarity_uses_facing_coordinates_and_trainer_id():
    from pokesim.gen2.collection import tree_score
    assert tree_score(4, 8, 0) == 3
    assert tree_score(4, 8, 12343) == 0


def test_victory_road_guards_block_remote_routes_until_story_flags(real_data):
    from pokecore.gen2.maps import travel_collision
    mid = real_data.map_ids['VICTORY_ROAD_GATE']
    entry = real_data.maps[mid]
    snapshot = SimpleNamespace(event=lambda name: False)
    grid = travel_collision(real_data, snapshot, mid, entry['collision'])
    assert grid[5 * entry['width'] + 7] == grid[5 * entry['width'] + 12] == 7
    snapshot.event = lambda name: True
    assert travel_collision(real_data, snapshot, mid, entry['collision']) == entry['collision']


def test_gen2_league_records_survive_evolution_and_replayed_return_trades(real_data, tmp_path):
    from pokesim.gen2 import league
    from pokesim.store import Store
    mon = {'species': 95, 'nick': 'ONIX', 'trainer_id': 123, 'dvs': [7, 3, 9, 5, 7], 'egg': False}
    party_mon = SimpleNamespace(egg=False, to_dict=lambda **_: dict(mon))
    source, target = Store(tmp_path / 'source'), Store(tmp_path / 'target')
    try:
        snapshot = SimpleNamespace(hall_of_fame_count=1, party=(party_mon,), stored=())
        league.record(source, real_data, snapshot)
        league.record(source, real_data, snapshot)
        incoming = league.export(source, real_data, mon)
        evolved = {**mon, 'species': 208, 'nick': 'STEELIX'}
        assert league.validate(incoming, real_data, evolved) == incoming
        with target.lock, target.db:
            league.merge(target.db, incoming)
            league.merge(target.db, incoming)
        payload = league.apply({'party': [evolved]}, target, real_data)
        assert payload['party'][0]['elite_four_wins'] == 1
        with pytest.raises(ValueError):
            league.validate({**incoming, 'counts': {'bad': -1}})
        with pytest.raises(ValueError):
            league.validate(incoming, real_data, {**evolved, 'trainer_id': 456})
    finally:
        source.close()
        target.close()


def test_gen2_league_does_not_merge_twins_with_different_nicknames(real_data):
    from pokesim.gen2 import league
    value = {'partners': {}}
    first = {'species': 95, 'nick': 'ROCK', 'trainer_id': 123, 'dvs': [7, 3, 9, 5, 7]}
    keys = league.resolve(real_data, value, [first, {**first, 'nick': 'STONE'}])
    assert keys[0] != keys[1]
    assert not any(row['ambiguous'] for row in value['partners'].values())
    keys = league.resolve(real_data, value, [first, first])
    assert value['partners'][keys[0]]['ambiguous']


def test_fighting_type_move_is_not_the_fight_command_menu(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    mon = SimpleNamespace(species=157, level=100, egg=False, hp=300, moves=(15, 53, 70, 249),
                          pp=(30, 0, 12, 15), stats=(350, 250, 220, 280, 310, 260))
    snapshot = SimpleNamespace(text='TYPE/FIGHTING\nCUT\nFLAMETHROWER\nSTRENGTH\n▶ROCK SMASH',
                               tiles=(), party=[mon], in_battle=1, enemy_species=74, enemy_level=100, enemy_hp=250,
                               badges=65535,
                               owned={74}, can_catch=True, pockets={'balls': []})
    mem = SimpleNamespace(byte=lambda name: 4 if name == 'wMenuCursorY' else 0)
    assert fight(policy, snapshot, mem).button == 'a'


def test_missed_legendary_retry_only_changes_unloaded_encounter_flags(real_data):
    from pokesim.gen2.legendary import Recovery
    class BankedMemory:
        def __init__(self):
            self.raw = bytearray(65536)

        def __getitem__(self, key):
            return self.raw[key[1] if isinstance(key, tuple) else key]

        def __setitem__(self, key, value):
            self.raw[key[1] if isinstance(key, tuple) else key] = value

    memory = BankedMemory()
    _, base = real_data.symbols['wEventFlags']
    flags = ('EVENT_FOUGHT_LUGIA', 'EVENT_WHIRL_ISLAND_LUGIA_CHAMBER_LUGIA')
    for flag in flags:
        index = real_data.events[flag]
        memory.raw[base + index // 8] |= 1 << (index % 8)
    memory.raw[real_data.symbols['wMoney'][1]] = 123
    before = bytes(memory.raw)
    snapshot = SimpleNamespace(data=real_data, frame=1, valid=True, started=True, in_battle=False,
        map=real_data.map_ids['WHIRL_ISLAND_LUGIA_CHAMBER'], owned=set(), tiles=('',) * 18,
        event=lambda name: bool(memory.raw[base + real_data.events[name] // 8] & (1 << (real_data.events[name] % 8))))
    recovery = Recovery({'pending': {'249': 0}, 'attempts': {'249': 1}})
    assert recovery.observe(snapshot, memory, 1) == []
    assert bytes(memory.raw) == before
    snapshot.map = real_data.map_ids['ECRUTEAK_CITY']
    snapshot.owned = {249}
    assert recovery.observe(snapshot, memory, 1) == []
    assert bytes(memory.raw) == before
    snapshot.owned = set()
    recovery.pending['249'] = 0
    assert recovery.observe(snapshot, memory, 1) == [249]
    expected = bytearray(before)
    for flag in flags:
        index = real_data.events[flag]
        expected[base + index // 8] &= ~(1 << (index % 8))
    assert memory.raw == expected


def test_burned_tower_fall_finishes_the_beast_scene_before_supply_trips(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    snapshot = SimpleNamespace(map=real_data.map_ids['BURNED_TOWER_B1F'], event=lambda name: False)
    assert policy.heal.offer(policy, snapshot) == (None, None)
    assert policy.shop.offer(policy, snapshot) == (None, None)


def test_postgame_restocking_reaches_a_mart_beyond_the_local_map_limit(real_data):
    from pokesim.gen2.policy import Policy, Goal
    policy = Policy(real_data)
    policy.completed.update(red=1, ice_path=1)
    mart = real_data.map_ids['VIOLET_MART']
    policy.travel_region = lambda snapshot: real_data.maps[mart]['region']
    policy.nav.walk = lambda snapshot, target: [(None, target, None, None)] * 6 if target == mart else None
    policy.nav.regions.route = lambda snapshot, target, *args, **kwargs: [(None, (target, 0), None, 'warp')] * 6
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 1, 1)
    snapshot = SimpleNamespace(map=real_data.map_ids['SILVER_CAVE_ROOM_2'], items=(), party=(),
        pockets={'balls': ()}, money=20000, can_catch=True, badges=65535, hall_of_fame_count=1,
        event=lambda name: True, owned=set())
    assert policy.shop.offer(policy, snapshot)[0].map_name == 'VIOLET_MART'


def test_restocking_skips_medicine_a_full_items_pocket_cannot_take(real_data):
    # The purchase shortcut refuses a pocket with no free entry, so a trip for medicine with 20 other
    # items in the bag only repeated the refused purchase.
    from pokesim.gen2.policy import Policy, Goal
    policy = Policy(real_data)
    policy.completed.update(ice_path=1)
    hyper = real_data.items['HYPER_POTION']
    mart = next(mid for mid, entry in real_data.maps.items() if any(hyper in shop['items'] for shop in entry['shops']))
    policy.travel_region = lambda snapshot: real_data.maps[mart]['region']
    policy.nav.walk = lambda snapshot, target: [(None, target, None, None)] * 6 if target == mart else None
    policy.nav.regions.route = lambda snapshot, target, *args, **kwargs: [(None, (target, 0), None, 'warp')] * 6
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 1, 1)
    medicine = {real_data.items[name] for name in ('FULL_RESTORE', 'MAX_POTION', 'HYPER_POTION', 'REVIVE')}
    others = [item for item in real_data.items.values() if item not in medicine
              and real_data.item_attributes.get(item, {}).get('pocket') == 'ITEM'][:20]
    snapshot = SimpleNamespace(map=real_data.map_ids['SILVER_CAVE_ROOM_2'], party=(), money=20000, can_catch=False,
        badges=65535, hall_of_fame_count=1, event=lambda name: True, owned=set())
    snapshot.items = tuple((item, 1) for item in others[:19])
    snapshot.pockets = {'items': snapshot.items, 'balls': ()}
    goal, _ = policy.shop.offer(policy, snapshot)
    assert goal is not None and goal.map_name == real_data.maps[mart]['constant']
    snapshot.items = tuple((item, 1) for item in others)
    snapshot.pockets = {'items': snapshot.items, 'balls': ()}
    assert policy.shop.offer(policy, snapshot) == (None, None)


def test_restock_does_not_walk_to_a_mart_through_ice_path(real_data):
    # Shopping is off inside Ice Path. The Blackthorn Mart is three maps from Route 44 through the
    # cave, nearer than Ecruteak's, but the trip was dropped at the cave mouth, the Radio Card goal
    # walked back out, and the mart won again.
    from pokesim.gen2.policy import Policy, Goal
    policy = Policy(real_data)
    policy.completed.update(ice_path=1)
    ids = real_data.map_ids
    blackthorn, ecruteak = ids['BLACKTHORN_MART'], ids['ECRUTEAK_MART']
    policy.shop.location = (blackthorn, 'BlackthornMartClerkScript', real_data.items['POKE_BALL'])
    policy.travel_region = lambda snapshot: real_data.maps[blackthorn]['region']
    cave = [(None, (ids['ICE_PATH_1F'], 0), None, 'warp'), (None, (blackthorn, 0), None, 'warp')]
    policy.nav.regions.route = lambda snapshot, target, *args, **kwargs: (
        cave if target == blackthorn else [(None, (target, 0), None, 'warp')] * 9)
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 1, 1)
    snapshot = SimpleNamespace(map=ids['ROUTE_44'], x=56, y=8, items=(), party=(), owned=set(),
        pockets={'balls': ()}, money=18000, can_catch=True, badges=255, hall_of_fame_count=1,
        event=lambda name: True)
    assert len(policy.nav.walk(snapshot, blackthorn)) < len(policy.nav.walk(snapshot, ecruteak))
    goal, _ = policy.shop.offer(policy, snapshot)
    assert goal is not None and goal.map_name != 'BLACKTHORN_MART'


def test_a_ledge_hop_keeps_the_shop_already_chosen(real_data):
    # The walk from Route 38 to Olivine Mart drops three ledges on Route 39 at x=12. In each hop the
    # coordinates read the wall tile between two ledges, which is in no region, so no route could be
    # judged. The shop was dropped for that decision and picked again on landing, three times, and
    # the gate counted the cut walk on gold/badges_4 as 1216 frames of waste.
    from pokesim.gen2.policy import Policy, Goal
    policy = Policy(real_data)
    # The tile in front of the Olivine Mart clerk, which the gate run walked to.
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 3, 3)
    ids = real_data.map_ids
    snapshot = SimpleNamespace(map=ids['ROUTE_39'], x=12, y=24, items=(), party=(), owned=set(),
        pockets={'balls': ((real_data.items['POKE_BALL'], 3),)}, money=10356, can_catch=True, badges=15,
        hall_of_fame_count=0, event=lambda name: True)
    landed, commit = policy.shop.offer(policy, snapshot)
    assert landed is not None and landed.map_name == 'OLIVINE_MART'
    # The shop is chosen when the trip is picked.
    commit()
    chosen = policy.shop.location, policy.shop.purchase
    hop = SimpleNamespace(**{**vars(snapshot), 'y': 25})
    assert policy.nav.regions.between(hop, True, True)
    goal, commit = policy.shop.offer(policy, hop)
    assert goal is not None and goal.map_name == 'OLIVINE_MART'
    assert commit is None and (policy.shop.location, policy.shop.purchase) == chosen


@pytest.mark.parametrize('owned,expected', [({243, 245, 249, 250}, ('BLACKTHORN_MART', 'ULTRA_BALL')),
                                             ({243, 244, 245, 249, 250}, None)])
def test_restock_prefers_ultra_balls_while_a_legendary_is_uncaught(real_data, owned, expected):
    from pokesim.gen2.policy import Policy, Goal
    policy = Policy(real_data)
    policy.completed.update(red=1, ice_path=1)
    policy.collection['phase'] = 'legends'
    ids = real_data.map_ids
    near, far = ids['ECRUTEAK_MART'], ids['BLACKTHORN_MART']
    policy.travel_region = lambda snapshot: real_data.maps[near]['region']
    policy.nav.walk = lambda snapshot, target: ([(None, target, None, None)] * (1 if target == near else 3)
                                                if target in {near, far} else None)
    policy.nav.regions.route = lambda snapshot, target, *args, **kwargs: [(None, (target, 0), None, 'warp')] * (1 if target == near else 3)
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 1, 1)
    # Twenty Great Balls already meet the legendary ball count; only Ultra Balls are worth the walk.
    snapshot = SimpleNamespace(map=ids['ECRUTEAK_CITY'], items=(), party=(), owned=owned,
        pockets={'balls': [(real_data.items['GREAT_BALL'], 20)]}, money=30000, can_catch=True,
        badges=65535, hall_of_fame_count=1, event=lambda name: True)
    goal, commit = policy.shop.offer(policy, snapshot)
    if expected is None:
        assert goal is None
        return
    assert goal.map_name == expected[0]
    commit()
    assert policy.shop.purchase == (real_data.items[expected[1]], 20)


def test_a_ball_buy_the_breeding_funds_cut_short_ends_the_ball_trips(real_data, monkeypatch):
    # Gold badges_4 seed 8 (#957): with a Day Care pairing waiting on 3,000 money, the Olivine Mart buy
    # stopped at two Great Balls, under the hunt floor. The shop then walked to Ecruteak Mart for the Poké
    # Balls the money past the funds still bought, a cure bought there took the purse under 3,000, and a
    # third ball buy spent the funds anyway.
    from pokesim.gen2 import breeding, ledger, standdown
    from pokesim.gen2.policy import Policy, Goal
    policy = Policy(real_data)
    ids, items = real_data.map_ids, real_data.items
    olivine, ecruteak = ids['OLIVINE_MART'], ids['ECRUTEAK_MART']
    poke, great = items['POKE_BALL'], items['GREAT_BALL']
    assert all(poke not in shop['items'] for shop in real_data.maps[olivine]['shops'])
    assert any(poke in shop['items'] for shop in real_data.maps[ecruteak]['shops'])
    policy.travel_region = lambda snapshot: real_data.maps[olivine]['region']
    # Ecruteak Mart is a walk the trip is still worth (NEARBY_MAPS).
    policy.nav.walk = lambda snapshot, target: ([(None, target, None, None)] * (1 if target == olivine else 4)
                                                if target in {olivine, ecruteak} else None)
    policy.nav.regions.route = lambda snapshot, target, *args, **kwargs: (
        [(None, (target, 0), None, 'warp')] * (1 if target == olivine else 4))
    policy.nav.regions.between = lambda snapshot, cut, surf: False
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 1, 1)
    monkeypatch.setattr(breeding, 'pairings', lambda policy, snapshot: [('pair',)])
    monkeypatch.setattr(standdown, 'standing_down', lambda policy, key: False)
    snapshot = SimpleNamespace(map=ids['OLIVINE_CITY'], items=(), party=(), owned=set(), daycare=(None, None),
        pockets={'balls': ((poke, 1),), 'items': ()}, money=4620, can_catch=True, badges=15,
        hall_of_fame_count=0, event=lambda name: True)
    goal, commit = policy.shop.offer(policy, snapshot)
    assert goal.map_name == 'OLIVINE_MART'
    commit()
    # The funds cut the buy to two Great Balls, which leaves the hunt floor unmet.
    assert policy.shop.purchase == (great, 2)
    # On the walk there the trip keeps its shop.
    goal, _ = policy.shop.offer(policy, snapshot)
    assert goal is not None and goal.map_name == 'OLIVINE_MART'
    snapshot.money, snapshot.pockets = 3420, {'balls': ((poke, 1), (great, 2)), 'items': ()}
    assert ledger.hunt_balls(policy, snapshot) < ledger.HUNT_BALLS
    # The trip is over: no walk to another mart for cheaper balls, and no ball buy once the purse is under
    # the funds while the pairing still waits.
    assert policy.shop.offer(policy, snapshot) == (None, None)
    snapshot.money = 2820
    assert policy.shop.offer(policy, snapshot) == (None, None)
    # Once the pairing has started, the floor is bought back.
    policy.collection['breeding'] = {'target': 1}
    goal, _ = policy.shop.offer(policy, snapshot)
    assert goal is not None and goal.map_name == 'OLIVINE_MART'


def test_a_ball_buy_the_breeding_funds_cut_short_in_the_story_does_not_end_ball_buys_until_red(real_data, monkeypatch):
    """Astra 1, 0.7.16 review. #958's ``Shop.held`` ends the ball trips until the pairing stops waiting. Before Red
    no breeding project starts (kanto.journey runs the collection only once Red is beaten), so a pairing found
    in the story waits all story. Money past the funds must buy balls again, or a story catch such as a
    field move partner has no ball to throw."""
    from pokesim.gen2 import breeding, ledger, standdown
    from pokesim.gen2.policy import Policy, Goal
    policy = Policy(real_data)
    ids, items = real_data.map_ids, real_data.items
    olivine, ecruteak = ids['OLIVINE_MART'], ids['ECRUTEAK_MART']
    poke, great = items['POKE_BALL'], items['GREAT_BALL']
    policy.travel_region = lambda snapshot: real_data.maps[olivine]['region']
    policy.nav.walk = lambda snapshot, target: ([(None, target, None, None)] * (1 if target == olivine else 4)
                                                if target in {olivine, ecruteak} else None)
    policy.nav.regions.route = lambda snapshot, target, *args, **kwargs: (
        [(None, (target, 0), None, 'warp')] * (1 if target == olivine else 4))
    policy.nav.regions.between = lambda snapshot, cut, surf: False
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 1, 1)
    monkeypatch.setattr(breeding, 'pairings', lambda policy, snapshot: [('pair',)])
    monkeypatch.setattr(standdown, 'standing_down', lambda policy, key: False)
    snapshot = SimpleNamespace(map=ids['OLIVINE_CITY'], items=(), party=(), owned=set(), daycare=(None, None),
        pockets={'balls': ((poke, 1),), 'items': ()}, money=4620, can_catch=True, badges=15,
        hall_of_fame_count=0, event=lambda name: True)
    _, commit = policy.shop.offer(policy, snapshot)
    commit()
    assert policy.shop.purchase == (great, 2) and policy.shop.held
    snapshot.money, snapshot.pockets = 3420, {'balls': ((poke, 1), (great, 2)), 'items': ()}
    assert policy.shop.offer(policy, snapshot) == (None, None)
    # The story earns 20,000 and throws every ball. The pairing still waits, since breeding runs after Red.
    snapshot.money, snapshot.pockets = 23420, {'balls': (), 'items': ()}
    assert 'red' not in policy.completed and ledger.pairing_waits(policy, snapshot)
    assert ledger.buy_reserve(policy, snapshot, 'balls') == ledger.BREEDING_FUNDS
    goal, _ = policy.shop.offer(policy, snapshot)
    assert goal is not None and goal.key == 'buy_balls'


def test_ultra_ball_top_up_waits_for_the_legendary_floor_outside_legendary_work(real_data):
    from pokesim.gen2.ledger import BALL_STOCK, supplies
    from pokesim.gen2.policy import Policy, Goal
    from pokesim.gen2.quests import ULTRA_STOCK
    policy = Policy(real_data)
    ultra = real_data.items['ULTRA_BALL']
    # Lugia and Ho-Oh are still to catch, and the story is the work: a top-up is not worth a trip.
    snapshot = SimpleNamespace(map=real_data.map_ids['ROUTE_10_SOUTH'], items=(), party=(), owned=set(),
        pockets={'balls': [(ultra, 17)], 'items': ()}, money=4511, can_catch=True, badges=0x3cff,
        hall_of_fame_count=1, event=lambda name: False)
    policy.goal = Goal('power_plant', 'Investigate the Power Plant theft', 'POWER_PLANT', 1, 1)
    assert 'ultras' not in [row[0] for row in supplies(policy, snapshot)]
    # Under the floor the legendary trip waits for, the stock is filled.
    snapshot.pockets, snapshot.money = {'balls': [(ultra, ULTRA_STOCK - 1)], 'items': ()}, 20000
    assert ('ultras', ('ULTRA_BALL',), BALL_STOCK - ULTRA_STOCK + 1) in supplies(policy, snapshot)
    # With a legendary as the goal, the stock is filled before it.
    snapshot.pockets = {'balls': [(ultra, 17)], 'items': ()}
    policy.goal = Goal('snorlax', 'Wake Snorlax', 'ROUTE_11', 1, 1)
    assert ('ultras', ('ULTRA_BALL',), 3) in supplies(policy, snapshot)


def test_capture_weakening_rejects_a_lethal_lead_move(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, starter='chikorita')
    lead = SimpleNamespace(species=154, level=57, moves=(34, 15, 0, 0), pp=(15, 30, 0, 0), stats=(191, 110, 110, 100, 100, 100))
    helper = SimpleNamespace(species=16, level=14, moves=(33, 0, 0, 0), pp=(30, 0, 0, 0), stats=(35, 20, 18, 25, 18, 18))
    snapshot = SimpleNamespace(party=(lead, helper), enemy_species=98, enemy_hp=47, enemy_max_hp=47,
                               pockets={'balls': [(real_data.items['POKE_BALL'], 2)]})
    mem = SimpleNamespace(byte=lambda name: 0, word=lambda name: 40)
    assert reading(policy, mem).capture_move(snapshot) is None
    assert reading(policy, mem).capture_move(snapshot, slot=1) == 0
    snapshot.enemy_hp = 15
    assert reading(policy, mem).capture_move(snapshot, slot=1) is None


def test_ditto_capture_intent_survives_transform_into_an_owned_species(real_data):
    from pokesim.gen2.policy import Policy
    policy = started(Policy(real_data))
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    policy.collection['prerequisites'] = [132]
    snapshot = SimpleNamespace(party=(), stored=(), text='FIGHT', tiles=(), map=real_data.map_ids['ROUTE_36'],
        in_battle=1, enemy_species=157, enemy_level=40, enemy_hp=100, owned={132, 157}, can_catch=True,
        badges=65535, money=10000, box_counts=(0,) * 14, bug_contest=False,
        pockets={'balls': [(real_data.items['POKE_BALL'], 20)]})
    mem = SimpleNamespace(byte=lambda name: 8 if name == 'wEnemySubStatus5' else 1, read=lambda name, size: bytes(size))
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['POKE_BALL'])


@pytest.mark.parametrize('field,value', [('wEnemySubStatus5', 128), ('wPlayerWrapCount', 2)])
def test_trapped_partner_does_not_retry_an_impossible_switch(real_data, field, value):
    from pokesim.gen2.policy import Policy
    policy = started(Policy(real_data))
    policy.needed_move = lambda snapshot: 0
    policy.move_score = lambda move, mon, target: int(mon.species != 160)
    policy.remedy = lambda *args, **kwargs: False
    mons = tuple(SimpleNamespace(species=sid, hp=50, egg=False, moves=(15,), pp=(30,)) for sid in (160, 118))
    snapshot = SimpleNamespace(party=mons, stored=(), text='FIGHT', tiles=(),
        map=real_data.map_ids['SILVER_CAVE_ROOM_2'], in_battle=1, enemy_species=200, enemy_level=45, enemy_hp=120,
        owned={200}, pockets={'balls': ()})
    mem = SimpleNamespace(byte=lambda name: value if name == field else int(name in {'wMenuCursorX', 'wMenuCursorY'}))
    assert fight(policy, snapshot, mem).button == ('Attack', 0)


def test_roamer_capture_does_not_spend_its_turn_switching_to_a_helper(real_data):
    from pokesim.gen2.policy import Policy
    policy = started(Policy(real_data))
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda snapshot, slot=None: None if slot is None else 0
    policy.move_score = lambda *args: 1
    policy.remedy = lambda *args, **kwargs: False
    mon = SimpleNamespace(species=160, egg=False, hp=300, max_hp=300, level=100, moves=(33,), pp=(30,))
    snapshot = SimpleNamespace(party=(mon, mon), stored=(), text='FIGHT', tiles=(),
        map=real_data.map_ids['ROUTE_36'], in_battle=1, enemy_species=243, enemy_hp=140,
        enemy_max_hp=140, enemy_level=40, owned=set(), can_catch=True, badges=65535, money=10000,
        box_counts=(0,) * 14, bug_contest=False, pockets={'balls': [(real_data.items['ULTRA_BALL'], 20)]})
    mem = SimpleNamespace(byte=lambda name: 1 if name in {'wMenuCursorX', 'wMenuCursorY'} else 0)
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['ULTRA_BALL'])


def test_slow_capture_partner_throws_a_ball_before_the_roamer_flees(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    helper = SimpleNamespace(species=118, level=20, status=0, moves=(64, 0, 0, 0),
        pp=(35, 0, 0, 0), stats=(48, 30, 25, 30, 25, 25))
    snapshot = SimpleNamespace(party=(helper,), enemy_species=244, enemy_hp=145, enemy_max_hp=145,
        pockets={'balls': [(real_data.items['ULTRA_BALL'], 20)]})
    mem = SimpleNamespace(byte=lambda name: 0, word=lambda name: 100)
    assert reading(policy, mem).capture_move(snapshot) is None


def test_faster_roamer_lead_traps_then_sleeps_and_never_paralyzes(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    # Gengar with Thunder Wave, Mean Look, Hypnosis and Night Shade, faster than Entei.
    lead = SimpleNamespace(species=94, level=40, status=0, moves=(86, 212, 95, 101),
        pp=(20, 5, 20, 15), stats=(120, 60, 60, 110, 120, 80))
    snapshot = SimpleNamespace(party=(lead,), enemy_species=244, enemy_hp=150, enemy_max_hp=150,
        pockets={'balls': [(real_data.items['ULTRA_BALL'], 20)]})
    memory = {'wEnemyMonSpeed': 97}
    mem = SimpleNamespace(byte=lambda name: memory.get(name, 0), word=lambda name: memory.get(name, 0))
    assert reading(policy, mem).capture_move(snapshot) == 1
    memory['wPlayerSubStatus5'] = 128
    assert reading(policy, mem).capture_move(snapshot) == 2
    memory['wEnemyMonStatus'] = 3
    assert reading(policy, mem).capture_move(snapshot) is None
    # Without a sleep move the lead throws balls rather than paralyzing or hitting the beast.
    memory['wEnemyMonStatus'] = 0
    lead.pp = (20, 5, 0, 15)
    assert reading(policy, mem).capture_move(snapshot) is None


def test_catch_never_picks_a_move_the_foe_has_disabled(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    # Bellossom with Absorb, Stun Spore, Sleep Powder and Solarbeam against a wild Psyduck, which knows Disable.
    def bellossom():
        return SimpleNamespace(species=182, level=60, hp=200, egg=False, status=0, moves=(71, 78, 79, 76),
            pp=(20, 28, 15, 10), stats=(200, 120, 120, 70, 130, 130))
    snapshot = SimpleNamespace(party=(bellossom(), bellossom()), enemy_species=54, enemy_hp=44, enemy_max_hp=44,
        pockets={'balls': [(real_data.items['POKE_BALL'], 55)]})
    memory = {}
    mem = SimpleNamespace(byte=lambda name: memory.get(name, 0), word=lambda name: memory.get(name, 0))
    assert reading(policy, mem).capture_move(snapshot) == 1
    # With Stun Spore disabled the game only says "Disabled!" and the turn never passes, so sleep it instead.
    memory['wDisabledMove'], memory['wPlayerDisableCount'] = 78, 3
    assert reading(policy, mem).capture_move(snapshot) == 2
    # The member on the bench still has Stun Spore.
    assert reading(policy, mem).capture_move(snapshot, slot=1) == 1
    # Absorb drains and Solarbeam charges, so with both status moves barred nothing weakens it.
    snapshot.party[0].pp = (20, 28, 0, 10)
    assert reading(policy, mem).capture_move(snapshot) is None
    # Disable wears off, and Stun Spore is back.
    memory['wPlayerDisableCount'] = 0
    assert reading(policy, mem).capture_move(snapshot) == 1


def test_false_swipe_never_weakens_a_ghost(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    # A Scyther with False Swipe and Leer. False Swipe is a Normal move, so a Ghost takes nothing from it.
    lead = SimpleNamespace(species=123, level=30, status=0, moves=(206, 43, 0, 0), pp=(40, 30, 0, 0),
        stats=(90, 70, 50, 70, 40, 50))
    snapshot = SimpleNamespace(party=(lead,), enemy_species=92, enemy_hp=40, enemy_max_hp=40,
        pockets={'balls': [(real_data.items['POKE_BALL'], 20)]})
    mem = SimpleNamespace(byte=lambda name: 0, word=lambda name: 40)
    assert reading(policy, mem).capture_move(snapshot) is None
    # A Rattata takes the swipe, so the Scyther still uses it there.
    snapshot.enemy_species = 19
    assert reading(policy, mem).capture_move(snapshot) == 0


def test_a_paralyzed_lead_still_sleeps_a_beast_its_mean_look_holds(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    # Gengar outran Raikou and Mean Looked it, then Thundershock paralyzed it and quartered its speed.
    lead = SimpleNamespace(species=94, level=40, status=64, moves=(212, 95, 101, 0),
        pp=(4, 20, 15, 0), stats=(120, 60, 60, 110, 120, 80))
    snapshot = SimpleNamespace(party=(lead,), enemy_species=243, enemy_hp=150, enemy_max_hp=150,
        pockets={'balls': [(real_data.items['ULTRA_BALL'], 20)]})
    memory = {'wEnemyMonSpeed': 97}
    mem = SimpleNamespace(byte=lambda name: memory.get(name, 0), word=lambda name: memory.get(name, 0))
    # Untrapped, the beast flees before the slower lead moves, so the lead throws.
    assert reading(policy, mem).capture_move(snapshot) is None
    # Trapped, the beast cannot flee, so the lead puts it to sleep.
    memory['wPlayerSubStatus5'] = 128
    assert reading(policy, mem).capture_move(snapshot) == 1


def test_a_disabled_normal_move_does_not_save_the_low_pp_moves(real_data):
    from pokesim.gen2.policy import Policy
    policy = started(Policy(real_data))
    scores = {33: 30, 52: 40, 55: 35}
    policy.move_score = lambda move, mon, target: scores[move]
    # Tackle, Ember with 3 PP left and Water Gun, in a trainer battle.
    mon = SimpleNamespace(moves=(33, 52, 55, 0), pp=(30, 3, 20, 0))
    snapshot = SimpleNamespace(in_battle=2, enemy_hp=100)
    memory = {}
    mem = SimpleNamespace(byte=lambda name: memory.get(name, 0))
    # Tackle can do the work, so the last Embers are kept.
    assert reading(policy, mem).move_choice(snapshot, mon, None, None) == 2
    # With Tackle disabled nothing Normal can, so Ember is used.
    memory['wDisabledMove'], memory['wPlayerDisableCount'] = 33, 3
    assert reading(policy, mem).move_choice(snapshot, mon, None, None) == 1


def test_roamer_lead_is_the_cheapest_sleeper_that_outspeeds_the_beasts(real_data):
    from pokesim.gen2.quests import roam_lead, roamer_speed
    from pokecore.gen2.ram import calculated_stats, experience_at
    policy = SimpleNamespace(data=real_data, memory=None)
    def mon(species, level, moves, box=None):
        return SimpleNamespace(species=species, level=level, moves=moves, pp=tuple(10 if m else 0 for m in moves),
            egg=False, box=box, dvs=(15,) * 5, stat_exp=(0,) * 5,
            experience=experience_at(level, real_data.species[species]['growth']))
    feraligatr = mon(160, 100, (57, 0, 0, 0))
    gengar = mon(94, 30, (122, 109, 101, 95), box=2)
    drowzee = mon(96, 30, (95, 1, 0, 0), box=2)
    wanted = [{'species': 244, 'level': 40, 'map': 0}]
    snapshot = SimpleNamespace(party=(feraligatr,), stored=(gengar, drowzee))
    chosen, level = roam_lead(policy, snapshot, wanted)
    assert chosen is gengar
    assert calculated_stats(real_data.species[94]['stats'], level, gengar.dvs, gengar.stat_exp)[3] > roamer_speed(policy, 244, 40)
    assert calculated_stats(real_data.species[94]['stats'], level - 1, gengar.dvs, gengar.stat_exp)[3] <= roamer_speed(policy, 244, 40)
    assert roam_lead(policy, SimpleNamespace(party=(feraligatr,), stored=()), wanted) is None


@pytest.mark.parametrize('species,throw', [(185, True), (143, True), (19, False)])
def test_last_balls_are_available_for_one_time_encounters(real_data, species, throw):
    from pokesim.gen2.policy import Policy
    policy = started(Policy(real_data))
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    snapshot = SimpleNamespace(party=(), stored=(), text='FIGHT', tiles=(), map=real_data.map_ids['ROUTE_36'],
        in_battle=1, enemy_species=species, enemy_level=40, enemy_hp=100, owned=set(), can_catch=True, badges=4,
        money=0, box_counts=(0,) * 14, bug_contest=False,
        pockets={'balls': [(real_data.items['POKE_BALL'], 1)]})
    button = fight(policy, snapshot, SimpleNamespace(byte=lambda name: 1)).button
    assert button == (('Throw', real_data.items['POKE_BALL']) if throw else 'a')


def test_slot_machine_leaves_when_the_prize_budget_is_reached():
    from pokesim.gen2.gamecorner import Slots
    rows = [''] * 18
    rows[12], rows[13], rows[14], rows[15] = '┌', '▶YES', 'Play again?', 'NO'
    snapshot = SimpleNamespace(coins=9999, text='\n'.join(rows), tiles=rows)
    assert Slots(9999).step(snapshot, SimpleNamespace(byte=lambda name: 1)) == 'down'


def test_full_party_makes_room_before_togepi_gift(real_data):
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data, starter='cyndaquil')
    policy.storage_goal = lambda snapshot: Goal('storage', 'PC', 'VIOLET_POKECENTER_1F', 9, 2, 'up')
    snapshot = SimpleNamespace(frame=100, badges=1, party=[None] * 6, map=real_data.map_ids['VIOLET_POKECENTER_1F'],
                               hall_of_fame_count=0, event=lambda flag: flag != 'EVENT_GOT_TOGEPI_EGG_FROM_ELMS_AIDE')
    assert policy.journey(snapshot, None).key == 'collection_gift_room'


def test_replacement_field_partner_request_survives_checkpoint(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, starter='cyndaquil')
    policy.partner_move = 57
    restored = Policy(real_data, starter='cyndaquil')
    restored.load_state_dict(policy.state_dict())
    snapshot = SimpleNamespace(badges=65535, party=[SimpleNamespace(species=157, egg=False)])
    assert restored.needed_move(snapshot) == 57
    snapshot.party.append(SimpleNamespace(species=98, egg=False))
    assert restored.needed_move(snapshot) == 127
    assert restored.partner_move is None


def test_grandfather_selects_the_requested_partner():
    from pokesim.gen2.menus import ShowPartner
    menu = ShowPartner(3, 'reward')
    snapshot = SimpleNamespace(text='CANCEL 45/45', tiles=(), event=lambda flag: False, party=(SimpleNamespace(),) * 4)
    assert menu.step(snapshot, SimpleNamespace(byte=lambda name: 1)) == 'down'
    assert menu.step(snapshot, SimpleNamespace(byte=lambda name: 4)) == 'a'
    snapshot.event = lambda flag: True
    assert menu.step(snapshot, None) == 'b'


def test_interrupted_preparation_aborts_instead_of_waiting_on_a_paused_worker():
    from pokesim.gen2.preparation import begin
    state = {'id': 'exchange', 'trade_key': 'partner', 'phase': 'travelling'}
    emu = SimpleNamespace(store=SimpleNamespace(get=lambda key: state), preparation=None)
    with pytest.raises(ValueError, match='interrupted'):
        begin(emu, 'partner', 'exchange')
    emu.preparation = object()
    assert begin(emu, 'partner', 'exchange') == state
    with pytest.raises(ValueError, match='another Pokémon'):
        begin(emu, 'another', 'exchange')
    state['phase'] = 'ready'
    emu.preparation = None
    assert begin(emu, 'partner', 'exchange') == state


def test_repeat_mew_requires_walking_then_a_later_win(tmp_path, monkeypatch):
    from pokesim import config, rewards
    from pokesim.gen2.steps import RETURNS, deliver, observe_mew, ready, status
    from pokesim.store import Store
    monkeypatch.setattr(config, 'MEW_EVENT', True, raising=False)
    monkeypatch.setattr(config, 'MEW_RETURN_STEPS', 10)
    store = Store(tmp_path)

    def claim():
        with store.reading() as db:
            return ready(db)
    try:
        rewards.initialize(store, 2)
        snapshot = SimpleNamespace(valid=True, started=True, hall_of_fame_count=2, owned={151})
        observe_mew(store, snapshot, 100)
        assert store.get(RETURNS)['next_at'] == 110
        observe_mew(store, snapshot, 109)
        assert not claim()
        observe_mew(store, snapshot, 110)
        assert not claim()
        rewards.earn(store, 3, enabled=False)
        observe_mew(store, snapshot, 111)
        assert claim()['key'] == '1' and status(store)['league_required']
        with store.transaction() as db:
            deliver(db, '1', 112, frame=40, seed='mew-seed', reward_id='gift')
        assert not claim()
        assert store.get(RETURNS)['next_at'] == 122
        assert status(store)['delivered'] == 1
        # A reload from before the gift opens the claim again with its seed, and the clock walks on.
        assert rewards.rewound(store, {'play_clock': {'frames': 10}}) == [('mew', '1')]
        assert claim()['seed'] == 'mew-seed'
        with store.transaction() as db:
            deliver(db, '1', 115, frame=50, seed='mew-seed', reasons='Already held')
        assert store.get(RETURNS)['next_at'] == 122
        monkeypatch.setattr(config, 'MEW_RETURN_STEPS', 0)
        observe_mew(store, snapshot, 200)
        assert not claim()
        monkeypatch.setattr(config, 'MEW_RETURN_STEPS', 10)
        observe_mew(store, snapshot, 200)
        assert store.get(RETURNS)['next_at'] == 210
    finally:
        store.close()


def test_time_capsule_rejects_eggs_johto_moves_and_mail(real_data):
    from pokesim.gen2.timecapsule import compatible
    mon = SimpleNamespace(egg=False, species=95, moves=(20, 88, 106, 99), held_item=0)
    assert compatible(mon, real_data)
    for change in ({'egg': True}, {'species': 152}, {'moves': (166, 0, 0, 0)},
                   {'held_item': real_data.items['FLOWER_MAIL']}):
        assert not compatible(SimpleNamespace(**(vars(mon) | change)), real_data)
    assert compatible(SimpleNamespace(**(vars(mon) | {'held_item': real_data.items['METAL_COAT']})), real_data)


def test_trade_evolution_item_replacement_requires_an_explicit_request(real_data):
    from pokesim.gen2.cable_verification import available_trade_item
    coat, berry = real_data.items['METAL_COAT'], real_data.items['BITTER_BERRY']
    inventory = {coat: 1}
    assert available_trade_item(real_data, 123, berry, inventory) is None
    assert available_trade_item(real_data, 123, berry, inventory, replace_held=True) == coat
    assert available_trade_item(real_data, 123, coat, inventory, replace_held=True) is None
    assert available_trade_item(real_data, 123, berry, {}, replace_held=True) is None
    assert inventory == {coat: 1}


def test_kings_rock_stays_in_the_bag_while_an_evolved_copy_can_travel(real_data):
    from pokesim.gen2.cable_verification import available_trade_item
    rock = real_data.items['KINGS_ROCK']
    inventory = {rock: 1}
    # Each cartridge has one King's Rock. Spending it on a second Slowking left Politoed unreachable.
    assert available_trade_item(real_data, 79, 0, inventory) == rock
    assert available_trade_item(real_data, 79, 0, inventory, held_species={79, 199}) is None
    assert available_trade_item(real_data, 61, 0, inventory, held_species={61, 199}) == rock
    assert available_trade_item(real_data, 61, 0, inventory, held_species={61, 186}) is None


def test_trade_preparation_closes_the_pc_after_link_closed_text(real_data, monkeypatch):
    import time
    from pokesim.gen2 import preparation
    monkeypatch.setattr(preparation, 'update_world', lambda *args: None)
    policy = SimpleNamespace(in_league=lambda snapshot: False,
        nav=SimpleNamespace(observe=lambda snapshot: None, regions=SimpleNamespace(observe=lambda *args: None)),
        collision=lambda *args: [])
    policy.nav.collision = lambda *args: []
    emu = SimpleNamespace(policy=policy, data=real_data, frame=0, pb=SimpleNamespace(memory={}))
    controller = preparation.Preparation(emu, {'started_frame': 0})
    snapshot = SimpleNamespace(in_battle=False, map=real_data.map_ids['VIOLET_POKECENTER_1F'], x=3, y=3,
        party=(), active_box=0, box_counts=(0,), text='TURN OFF\nLink closed…')
    assert controller.advance(snapshot).button == 'b'


def test_trade_preparation_heals_poison_before_freezing_the_source(real_data, monkeypatch):
    import time
    from pokesim.gen2 import preparation
    monkeypatch.setattr(preparation, 'update_world', lambda *args: None)
    monkeypatch.setattr(preparation, 'current_screen', lambda *args: 'overworld')
    monkeypatch.setattr(preparation, 'Memory', lambda *args: SimpleNamespace(
        byte=lambda name: 4 if name == 'wPlayerDirection' else 0))
    policy = SimpleNamespace(in_league=lambda snapshot: False,
        heal=SimpleNamespace(offer=lambda policy, snapshot: (SimpleNamespace(map_name='VIOLET_POKECENTER_1F', x=3, y=3), None)),
        nav=SimpleNamespace(observe=lambda snapshot: None, collision=lambda *args: [],
            toward=lambda *args, **kwargs: [], regions=SimpleNamespace(observe=lambda *args: None)))
    emu = SimpleNamespace(policy=policy, data=real_data, frame=0, pb=SimpleNamespace(memory={}))
    controller = preparation.Preparation(emu, {'started_frame': 0})
    snapshot = SimpleNamespace(in_battle=False, map=real_data.map_ids['VIOLET_POKECENTER_1F'], x=3, y=3,
        text='', tiles=[''] * 18, badges=65535, active_box=0, box_counts=(0,),
        party=(SimpleNamespace(species=25, hp=20, status=8, egg=False, moves=()),))
    assert controller.advance(snapshot).button == 'a'
    assert controller.state.get('phase') != 'ready'


def test_time_capsule_preparation_heals_before_depositing_the_last_pokemon_that_can_battle(real_data, monkeypatch):
    # Live Crystal: the lead had fainted and the only other member could not enter the Time Capsule.
    # The game refuses that deposit, so the PC opened and closed until the preparation deadline.
    import time
    from pokesim.gen2 import preparation, timecapsule
    from pokesim.gen2.menus import Storage
    monkeypatch.setattr(preparation, 'update_world', lambda *args: None)
    monkeypatch.setattr(preparation, 'current_screen', lambda *args: 'overworld')
    monkeypatch.setattr(preparation, 'Memory', lambda *args: SimpleNamespace(
        byte=lambda name: 4 if name == 'wPlayerDirection' else 0))
    offer = SimpleNamespace(species=27, box=3, position=1, hp=20, egg=False, status=0, moves=(10,))
    monkeypatch.setattr(preparation, 'selected', lambda *args: ('box', 1, offer))
    monkeypatch.setattr(timecapsule, 'compatible', lambda mon, data: mon.species != 143)
    center = real_data.map_ids['PEWTER_POKECENTER_1F']
    spot = {'at': (9, 1)}

    def toward(snapshot, target, points, memory, surf=False):
        return [] if points[0] == spot['at'] else ['walk']

    policy = SimpleNamespace(in_league=lambda snapshot: False, mode=None,
        heal=SimpleNamespace(offer=lambda policy, snapshot: (SimpleNamespace(map_name='PEWTER_POKECENTER_1F', x=5, y=2), None)),
        walk=lambda snapshot, memory, path: SimpleNamespace(button='down'),
        nav=SimpleNamespace(observe=lambda snapshot: None, collision=lambda *args: [],
            toward=toward, regions=SimpleNamespace(observe=lambda *args: None,
                route=lambda snapshot, mid, points, **kwargs: [] if mid == center else None)))
    emu = SimpleNamespace(policy=policy, data=real_data, frame=0, pb=SimpleNamespace(memory={}))
    state = {'started_frame': 0, 'trade_key': 'k', 'manual': True,
             'time_capsule': True}
    controller = preparation.Preparation(emu, state)
    controller.center = (center, (9, 1))
    party = (SimpleNamespace(species=3, hp=0, egg=False, status=0, moves=(22,)),
             SimpleNamespace(species=143, hp=233, egg=False, status=0, moves=(156,)))
    snapshot = SimpleNamespace(in_battle=False, map=center, x=5, y=4, text='', tiles=[''] * 18, badges=0,
                               party=party, stored=(offer,), active_box=0, box_counts=(19,) + (20,) * 13)
    assert controller.advance(snapshot).button == 'down'
    assert controller.menu is None and policy.mode == 'Heal the party before the Cable Club exchange'
    spot['at'] = None
    # One step away from the PC, the trainer keeps walking to the nurse instead of turning back.
    assert controller.advance(snapshot).button == 'down'
    assert policy.mode == 'Heal the party before the Cable Club exchange'
    # Once the nurse has revived the lead, the incompatible member goes to the PC as before.
    healed = (SimpleNamespace(**{**vars(party[0]), 'hp': 150}), party[1])
    snapshot.party = healed
    assert controller.advance(snapshot).button == 'down'
    assert policy.mode == 'Prepare the Cable Club exchange'
    # The PC is chosen again from wherever the nurse was.
    assert controller.center[0] == center
    spot['at'] = controller.center[1]
    assert controller.advance(snapshot).button == 'a'
    assert controller.menu == Storage('DEPOSIT', 1, 2)


def test_a_time_capsule_deposit_ahead_of_a_copy_followed_by_its_slot_moves_the_slot_up(real_data, monkeypatch):
    # A copy picked by a stamped key is followed by its party slot. Chikorita cannot enter the Time
    # Capsule, so it goes to the PC and Pikachu moves from slot 1 to slot 0.
    from pokesim.gen2 import preparation, timecapsule
    from pokesim.gen2.menus import Storage
    monkeypatch.setattr(preparation, 'update_world', lambda *args: None)
    monkeypatch.setattr(preparation, 'current_screen', lambda *args: 'overworld')
    monkeypatch.setattr(preparation, 'Memory', lambda *args: SimpleNamespace(
        byte=lambda name: 4 if name == 'wPlayerDirection' else 0))
    monkeypatch.setattr(timecapsule, 'compatible', lambda mon, data: mon.species != 152)
    pikachu = SimpleNamespace(species=25, hp=40, egg=False, status=0, moves=(84,), held_item=0)
    chikorita = SimpleNamespace(species=152, hp=30, egg=False, status=0, moves=(33,), held_item=0)

    def selected(snapshot, preferences, key, copies=None, slot=None):
        if snapshot.party[slot:slot + 1] != (pikachu,):
            raise ValueError('The selected Pokémon left its party slot')
        return 'party', slot, pikachu

    monkeypatch.setattr(preparation, 'selected', selected)
    center = real_data.map_ids['PEWTER_POKECENTER_1F']
    policy = SimpleNamespace(in_league=lambda snapshot: False, mode=None,
        walk=lambda snapshot, memory, path: SimpleNamespace(button='down'),
        nav=SimpleNamespace(observe=lambda snapshot: None, collision=lambda *args: [],
            toward=lambda snapshot, target, points, memory, surf=False: [] if target == center else ['walk'],
            regions=SimpleNamespace(observe=lambda *args: None)))
    emu = SimpleNamespace(policy=policy, data=real_data, frame=0, pb=SimpleNamespace(memory={}),
                          store=SimpleNamespace(set=lambda *args: None))
    state = {'started_frame': 0, 'trade_key': 'k', 'manual': True, 'time_capsule': True, 'slot': 1}
    controller = preparation.Preparation(emu, state)
    controller.center = (center, (9, 1))
    snapshot = SimpleNamespace(in_battle=False, map=center, x=9, y=2, text='', tiles=[''] * 18, badges=0,
                               party=(chikorita, pikachu), stored=(), active_box=0, box_counts=(5,) * 14)
    assert controller.advance(snapshot).button == 'a'
    assert controller.menu == Storage('DEPOSIT', 0, 2)
    monkeypatch.setattr(Storage, 'step', lambda self, snapshot, mem: None)
    snapshot.party = (pikachu,)
    assert controller.advance(snapshot).button == 'down'
    assert state['slot'] == 0 and policy.mode == 'Prepare the Cable Club exchange'


def test_time_capsule_conversion_matches_retail_exchange(real_data):
    from pokesim.gen2.timecapsule_conversion import to_gen1, to_gen2
    old = bytes.fromhex('85002306001515ff9621000051a1001c0a0410061e052f065603d2a6f728230000110024000d001b0027000f')
    modern = bytes.fromhex('5f0014586a630d3b008c6100000000000000000000804f140f1e144600a158210000004200420027006e00350022002c')
    row = {'struct': modern, 'nickname': b'\x50' * 11, 'trainer': b'\x50' * 11}
    result = to_gen1(row, real_data)
    assert result['struct'].hex() == '220042000005040014586a630d3b008c6100000000000000000000804f140f1e142100420027006e00350022'
    result = to_gen2({**row, 'struct': old}, real_data)['struct']
    assert result[0:8] == bytes.fromhex('81ad9621000051a1')
    assert result[27:33] == bytes.fromhex('460000001100')
    assert result[34:] == bytes.fromhex('00230024000d001b0027000d000f')


def test_tower_team_has_three_distinct_legal_species():
    from pokesim.gen2.tower import select_team
    def mon(species, level, strength, egg=False):
        return SimpleNamespace(species=species, level=level, stats=(strength,) * 6, egg=egg)
    snapshot = SimpleNamespace(party=(mon(150, 30, 200), mon(25, 30, 90), mon(25, 30, 100)),
        stored=(mon(26, 30, 80), mon(81, 29, 70), mon(250, 20, 150), mon(82, 30, 100, True)))
    cap, team = select_team(snapshot)
    assert cap == 30
    assert [m.species for m in team] == [25, 26, 81]


def test_time_capsule_team_restoration_takes_priority_over_story(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    from pokesim.gen2.teams import key
    original = SimpleNamespace(box=0, position=0, trainer_id=1, dvs=[1, 2, 3, 4], species=16,
                               to_dict=lambda **_: {'trainer_id': 1, 'dvs': [1, 2, 3, 4]})
    policy.collection['time_capsule_restore'] = [key(original)]
    from pokesim.gen2.policy import Goal
    policy.storage_goal = lambda _: Goal('pc', 'PC', 'NEW_BARK_TOWN', 1, 1, 'up')
    snapshot = SimpleNamespace(frame=100, badges=0, hall_of_fame_count=0, event=lambda flag: False, party=(),
                               stored=(original,), map=real_data.map_ids['NEW_BARK_TOWN'])
    goal = policy.journey(snapshot, None)
    assert goal.key == 'collection_activity_team'


def test_daycare_selects_the_requested_parent_on_gender_list():
    from pokesim.gen2.menus import DayCare
    menu = DayCare(0, 3)
    snapshot = SimpleNamespace(daycare=(None, None), text='CANCEL\nChoose a POKéMON.', tiles=(), party=(SimpleNamespace(),) * 4)
    assert menu.step(snapshot, SimpleNamespace(byte=lambda name: 1)) == 'down'
    assert menu.step(snapshot, SimpleNamespace(byte=lambda name: 4)) == 'a'


def test_time_capsule_waits_for_bill_and_next_day():
    from pokesim.gen2.timecapsule import unlocked
    snapshot = SimpleNamespace(started=True, event=lambda name: True)
    assert not unlocked(snapshot, SimpleNamespace(byte=lambda name: 0))
    snapshot.event = lambda name: False
    assert not unlocked(snapshot, SimpleNamespace(byte=lambda name: 8))
    assert unlocked(snapshot, SimpleNamespace(byte=lambda name: 0))
    assert not unlocked(None, None)


def test_celebi_quest_respects_the_overnight_wait(real_data):
    if real_data.game != 'crystal':
        return
    from pokesim.gen2.celebi import journey
    from pokesim.gen2.policy import Policy, Goal
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    memory = {}
    class Ram:
        def __getitem__(self, key):
            bank, address = key
            return bytes(memory.get((bank, i), 0) for i in range(address.start, address.stop))
    policy.memory = Ram()
    policy.person = lambda snapshot, key, label, room, script: Goal(key, label, room, 3, 3, 'up')
    bank, address = real_data.symbols['wDailyFlags1']
    memory[bank, address] = 1
    flags = {'EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER', 'EVENT_CAN_GIVE_GS_BALL_TO_KURT', 'EVENT_GAVE_GS_BALL_TO_KURT'}
    snapshot = SimpleNamespace(owned=set(), event=flags.__contains__, map=real_data.map_ids['KURTS_HOUSE'],
                               x=3, y=3, objects=())
    assert journey(policy, snapshot, Goal) is None
    memory[bank, address] = 0
    assert journey(policy, snapshot, Goal).key == 'celebi_kurt'
    flags.add('EVENT_FOREST_IS_RESTLESS')
    snapshot.items = ()
    assert journey(policy, snapshot, Goal).key == 'celebi_kurt_returns'
    snapshot.items = ((real_data.items['GS_BALL'], 1),)
    snapshot.can_catch = True
    goal = journey(policy, snapshot, Goal)
    assert (goal.map_name, goal.x, goal.y, goal.face) == ('ILEX_FOREST', 8, 23, 'up')


def test_time_capsule_preserves_league_counts_across_return_trade(real_data):
    from pokesim.gen2 import league
    from pokecore.gen2.ram import decode_mon
    from pokesim.gen2.timecapsule_conversion import to_gen1
    from pokesim.gen2.timecapsule_records import to_gen1 as old_record, to_gen2 as new_record
    from pokesim.gen2.views import mon_view
    from pokesim.trade.preferences import signature as identity
    raw = bytes.fromhex('5f0014586a630d3b008c6100000000000000000000804f140f1e144600a158210000004200420027006e00350022002c')
    row = {'struct': raw, 'nickname': b'\x8e\x8d\x88\x97' + b'\x50' * 7, 'trainer': b'\x50' * 11}
    mon = mon_view(decode_mon(raw, row['nickname'], real_data))
    signature, name = league.signature(real_data, mon)
    record = {'key': identity(mon), 'version': 'gen2-1', 'individual': 'a' * 24, 'signature': signature,
              'names': [name], 'counts': {'b' * 32: 3}, 'ambiguous': False, 'incomplete': False}
    encoded = {key: value.hex() for key, value in row.items()}
    converted = old_record(record, encoded, real_data)
    assert converted['counts'] == record['counts']
    encoded_old = {key: value.hex() for key, value in to_gen1(row, real_data).items()}
    returned = new_record(converted, encoded_old, real_data)
    league.validate(returned, real_data, mon)
    assert returned['counts'] == record['counts']
    assert returned['signature'] == signature


def test_contest_uses_park_balls_and_runs_from_low_scores():
    from pokesim.gen2.contest import control
    # Every contest species already has a wild table, so only the score decides.
    data = SimpleNamespace(encounters=[{'species': species} for species in range(1, 252)])
    policy = SimpleNamespace(collection={'contest': {'entered': True}}, data=data)
    snapshot = SimpleNamespace(in_battle=1, text='FIGHT POKéMON PACK RUN', tiles=())
    values = {'wEnemyMonSpecies': 123, 'wEnemyMonMaxHP': 55, 'wEnemyMonHP': 55,
              'wContestMonSpecies': 0, 'wParkBallsRemaining': 20, 'wMenuCursorX': 1, 'wMenuCursorY': 1,
              'wStatusFlags2': 4}
    mem = SimpleNamespace(byte=lambda name: values.get(name, 0),
                          word=lambda name: values.get(name, 40), read=lambda name, size: bytes([0xff, 0xff]))
    assert control(policy, snapshot, mem) == 'down'
    values['wMenuCursorY'] = 2
    assert control(policy, snapshot, mem) == 'a'
    values['wParkBallsRemaining'] = 0
    assert control(policy, snapshot, mem) == 'right'
    values['wMenuCursorX'] = 2
    assert control(policy, snapshot, mem) == 'a'


def test_planned_contest_does_not_override_an_unrelated_wild_battle():
    from pokesim.gen2.contest import control
    policy = SimpleNamespace(collection={'contest': {'entered': False}})
    snapshot = SimpleNamespace(in_battle=1, text='CELEBI FIGHT POKéMON PACK RUN', tiles=())
    assert control(policy, snapshot, SimpleNamespace(byte=lambda name: 0)) is None


def test_contest_respects_days_and_completed_daily_entry(real_data):
    from pokesim.gen2.contest import journey
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data, starter='cyndaquil')
    memory = {}
    class Ram:
        def __getitem__(self, key):
            bank, address = key
            return bytes(memory.get((bank, i), 0) for i in range(address.start, address.stop))
    policy.memory = Ram()
    snapshot = SimpleNamespace(owned=set(), items=(), pockets={}, can_catch=True,
        map=real_data.map_ids['GOLDENROD_CITY'], x=20, y=20)
    assert journey(policy, snapshot, Goal) is None
    memory[tuple(real_data.symbols['wCurDay'])] = 2
    assert journey(policy, snapshot, Goal).key == 'contest_enter'
    policy.collection.pop('contest')
    memory[tuple(real_data.symbols['wDailyFlags1'])] = 2
    assert journey(policy, snapshot, Goal) is None


def test_active_tower_preempts_campaign_field_partner_recruitment(real_data, monkeypatch):
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2 import tower
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    policy.collection['tower'] = {'entered': False}
    expected = Goal('tower_enter', 'Tower', 'BATTLE_TOWER_1F', 7, 7, 'up')
    monkeypatch.setattr(tower, 'journey', lambda *args: expected)
    snapshot = SimpleNamespace(frame=100, badges=0, hall_of_fame_count=0, event=lambda flag: False,
                               map=real_data.map_ids['SILVER_CAVE_POKECENTER_1F'])
    assert policy.journey(snapshot, None) == expected


def test_tower_prepares_near_entrance_before_removing_field_partners(real_data):
    if real_data.game != 'crystal':
        return
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2.tower import journey
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    policy.memory = None
    policy.collection['tower'] = {'team': ['target'], 'original': [], 'cap': 30,
                                  'entered': False, 'returning': False}
    snapshot = SimpleNamespace(map=real_data.map_ids['SILVER_CAVE_POKECENTER_1F'], party=(), stored=())
    goal = journey(policy, snapshot, Goal)
    assert goal.map_name == 'OLIVINE_POKECENTER_1F'
    assert goal.key == 'tower_travel'
    # The walk is travel, so the battle stance runs it past plain wild battles.
    from pokesim.planning.stance import TRAVEL
    assert goal.kind == TRAVEL
    assert 'activity_team' not in policy.collection


def test_fixed_damage_moves_beat_weak_attacks_and_respect_immunity(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    dragonair = SimpleNamespace(species=148, level=30, stats=(88, 60, 50, 50, 50, 50))
    enemy = SimpleNamespace(enemy_species=73, enemy_level=30)
    assert policy.move_score(82, dragonair, enemy) == 40
    assert policy.move_score(82, dragonair, enemy) > policy.move_score(21, dragonair, enemy)
    assert policy.move_score(69, dragonair, enemy) == 30
    assert policy.move_score(69, dragonair, SimpleNamespace(enemy_species=94, enemy_level=30)) == 0


@pytest.mark.parametrize('result,entered,expected', [(1, 1, 0), (1, 4, 3), (0, 7, 7)])
def test_tower_win_count_excludes_the_opponent_that_defeated_the_player(real_data, monkeypatch, result, entered, expected):
    if real_data.game != 'crystal':
        return
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    policy.memory = None
    policy.collection['tower'] = {'entered': True, 'returning': False, 'cap': 30, 'original': []}
    values = {'sNrOfBeatenBattleTowerTrainers': entered, 'wBattleResult': result}
    monkeypatch.setattr(tower, 'Memory', lambda *args: SimpleNamespace(byte=lambda name: values[name]))
    snapshot = SimpleNamespace(map=real_data.map_ids['BATTLE_TOWER_1F'], party=(), frame=100)
    assert tower.journey(policy, snapshot, Goal) is None
    assert policy.collection['tower_result']['wins'] == expected


def test_weekly_red_reset_does_not_interrupt_completed_collection(real_data, monkeypatch):
    from pokesim.gen2 import kanto, collection
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    policy.completed['red'] = 10
    false_events = {'EVENT_TRAINERS_IN_CERULEAN_GYM', 'EVENT_VIRIDIAN_GYM_BLUE', 'EVENT_RED_IN_MT_SILVER'}
    snapshot = SimpleNamespace(map=real_data.map_ids['NEW_BARK_TOWN'], badges=65535, frame=100,
                               event=lambda name: name not in false_events)
    expected = Goal('collection', 'Collect', 'NEW_BARK_TOWN', 1, 1)
    monkeypatch.setattr(collection, 'journey', lambda *args: expected)
    assert kanto.journey(policy, snapshot, SimpleNamespace(byte=lambda name: 10), Goal) == expected


def test_daycare_cost_accounts_for_unapplied_levels(real_data):
    from pokecore.gen2.breeding import retrieval_cost
    parent = SimpleNamespace(species=220, level=21, experience=29816)
    assert retrieval_cost(real_data, SimpleNamespace(daycare=(parent, None))) == 800
    assert retrieval_cost(real_data, SimpleNamespace(daycare=(None, None))) == 0


def test_tyrogue_branches_need_viable_stats_not_just_spare_copies(real_data):
    from pokecore.gen2.breeding import branch_parents
    hitmonlee = SimpleNamespace(species=236, level=5, dvs=(8, 15, 0, 0, 0), stat_exp=(0,) * 5)
    hitmontop = SimpleNamespace(species=236, level=5, dvs=(0,) * 5, stat_exp=(0,) * 5)
    snapshot = SimpleNamespace(party=(hitmonlee, hitmonlee), stored=())
    assert not branch_parents(real_data, snapshot, 236, {106, 237})
    snapshot.party = (hitmonlee, hitmontop)
    assert branch_parents(real_data, snapshot, 236, {106, 237})


def test_trade_item_quests_use_versioned_cartridge_objects(real_data):
    from pokesim.gen2.quests import trade_items
    from pokesim.gen2.policy import Goal
    finished = set()
    def person(snapshot, key, label, area, script):
        assert any(obj['script'] == script for obj in real_data.maps[real_data.map_ids[area]]['objects'])
        return area
    policy = SimpleNamespace(person=person, data=real_data, monitor_tables={}, clock=0)
    snapshot = SimpleNamespace(map=real_data.map_ids['NEW_BARK_TOWN'], items=(), pockets={},
                               event=lambda name: name in finished)
    for flag, area in [('EVENT_GOT_UP_GRADE', 'SILPH_CO_1F'),
                       ('EVENT_GOT_KINGS_ROCK_IN_SLOWPOKE_WELL', 'SLOWPOKE_WELL_B2F'),
                       ('EVENT_MOUNT_MORTAR_2F_INSIDE_DRAGON_SCALE', 'MOUNT_MORTAR_2F_INSIDE')]:
        assert trade_items(policy, snapshot, Goal) == area
        finished.add(flag)
    assert trade_items(policy, snapshot, Goal) is None


def test_slowking_branch_breeds_another_slowpoke(real_data):
    from pokesim.gen2.breeding import journey
    from pokesim.gen2.policy import Goal
    slowbro = SimpleNamespace(species=80, moves=(33,), egg=False, box=None, gender='Female', trainer_id=1,
                              dvs=(0, 2, 4, 6, 8), level=40)
    ditto = SimpleNamespace(species=132, moves=(144,), egg=False, box=None, gender='Genderless', trainer_id=1,
                            dvs=(0, 1, 3, 5, 7), level=30)
    snapshot = SimpleNamespace(party=(slowbro, slowbro, ditto), stored=(), daycare=(None, None),
                               owned={79, 80, 132}, money=10000, egg_ready=False)
    policy = SimpleNamespace(data=real_data, collection={}, monitor_tables={}, clock=0, demand={},
                             person=lambda *args: 'deposit')
    assert journey(policy, snapshot, Goal) == 'deposit'
    assert policy.collection['breeding']['target'] == 79
    assert policy.collection['breeding']['duplicate']


def test_level_100_chansey_breeds_a_partner_that_can_evolve(real_data):
    from pokesim.gen2.breeding import journey
    from pokesim.gen2.policy import Goal
    chansey = SimpleNamespace(species=113, moves=(1,), egg=False, box=None, gender='Female',
        trainer_id=1, dvs=(0, 2, 4, 6, 8), level=100)
    ditto = SimpleNamespace(species=132, moves=(144,), egg=False, box=None, gender='Genderless',
        trainer_id=1, dvs=(0, 1, 3, 5, 7), level=20)
    snapshot = SimpleNamespace(party=(chansey, chansey, ditto), stored=(), daycare=(None, None),
        owned={113, 132}, money=10000, egg_ready=False)
    policy = SimpleNamespace(data=real_data, collection={}, monitor_tables={}, clock=0, demand={},
                             person=lambda *args: 'deposit')
    assert journey(policy, snapshot, Goal) == 'deposit'
    assert policy.collection['breeding']['target'] == 113
    assert policy.collection['breeding']['duplicate']


def test_full_pc_box_does_not_interrupt_an_active_league_attempt(real_data):
    from pokesim.gen2.collection import journey
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    policy.collection['funding'] = 2
    policy.person = lambda snapshot, key, *args: key
    snapshot = SimpleNamespace(map=real_data.map_ids['KOGAS_ROOM'], can_catch=False,
        box_counts=(20, 0), hall_of_fame_count=1, money=10000, daycare=(), party=(), stored=(),
        owned={152, 155, 158}, event=lambda name: name != 'EVENT_BEAT_ELITE_4_KOGA')
    assert journey(policy, snapshot, None, Goal) == 'funds_koga'


def test_collection_recovers_parents_that_were_traded_away(real_data):
    from pokesim.gen2.collection import prerequisites, wanted
    snapshot = SimpleNamespace(party=(), stored=(), daycare=(),
        owned=set(range(1, 252)) - {174, 182, 197, 242})
    policy = SimpleNamespace(data=real_data, demand={})
    needs = prerequisites(policy, snapshot)
    assert {39, 40, 44, 113, 132, 133} <= needs
    policy.collection = {'prerequisites': needs}
    assert wanted(policy, snapshot, 39)
    snapshot.party = (SimpleNamespace(species=39, level=20, egg=False),)
    assert not wanted(policy, snapshot, 39)
    assert not {39, 40} & prerequisites(policy, snapshot)


def test_training_can_replace_an_owned_intermediate_needed_for_a_missing_evolution(real_data):
    from pokesim.gen2.training import projects
    mareep = SimpleNamespace(species=179, level=14, experience=2000, egg=False,
        box=None, trainer_id=1, dvs=(5,) * 5)
    snapshot = SimpleNamespace(party=(mareep,), stored=(), items=(), owned=set(range(1, 252)) - {181})
    assert {row[4] for row in projects(SimpleNamespace(data=real_data), snapshot, 'day')} == {180}


def test_level_100_partners_can_still_use_evolution_stones(real_data):
    from pokesim.gen2.training import projects, journey
    from pokesim.gen2.policy import Goal
    mon = SimpleNamespace(species=44, name='Gloom', level=100, experience=1000000, egg=False,
        box=None, trainer_id=1, dvs=(5,) * 5, held_item=0)
    snapshot = SimpleNamespace(party=(mon,), stored=(), owned=set(range(1, 252)) - {182},
        items=((real_data.items['SUN_STONE'], 1), (real_data.items['EXP_SHARE'], 1)),
        map=real_data.map_ids['GOLDENROD_CITY'], x=1, y=1)
    policy = SimpleNamespace(data=real_data, collection={}, monitor_tables={}, clock=0)
    assert {row[4] for row in projects(policy, snapshot, 'day')} == {182}
    assert journey(policy, snapshot, SimpleNamespace(byte=lambda name: 1), Goal).key == 'collection_evolve_item'


def test_pending_eggs_hatch_before_recalculating_breeding_pairs(real_data, monkeypatch):
    from pokesim.gen2 import breeding
    from pokesim.gen2.policy import Goal
    monkeypatch.setattr(breeding, 'offspring', lambda *args: pytest.fail('Pending eggs do not need new pair searches'))
    policy = SimpleNamespace(data=real_data, collection={})
    snapshot = SimpleNamespace(daycare=(None, None), party=(SimpleNamespace(egg=True),),
        map=real_data.map_ids['GOLDENROD_CITY'], x=20, y=10)
    assert breeding.journey(policy, snapshot, Goal).key == 'collection_hatch'
    assert policy.collection.get('breeding') is None



def test_pre_evolutions_match_a_scan_of_the_species_table(real_data):
    from pokecore.gen2.breeding import _pre_evolutions
    previous = _pre_evolutions(real_data)
    for species in real_data.species:
        scanned = next((sid for sid, row in real_data.species.items()
                        if any(evo['species'] == species for evo in row['evolutions'])), None)
        assert previous.get(species) == scanned
    assert _pre_evolutions(real_data) is previous


def test_breeding_pair_search_is_reused_until_the_collection_changes(real_data, monkeypatch):
    from pokesim.gen2 import breeding
    def mon(species, gender, dvs, box=None):
        return SimpleNamespace(species=species, moves=(33,), egg=False, box=box, gender=gender,
            trainer_id=1, dvs=dvs, level=20, experience=8000, stat_exp=(0,) * 5, position=0)
    lead = mon(155, 'Male', (0, 2, 4, 6, 8))
    ditto, pikachu = mon(132, 'Genderless', (0, 1, 3, 5, 7)), mon(25, 'Male', (0, 2, 4, 6, 8), box=0)
    snapshot = SimpleNamespace(party=(lead, ditto), stored=(pikachu,), daycare=(None, None), owned={25, 132, 155})
    policy = SimpleNamespace(data=real_data, collection={}, demand={})
    calls = []
    real_offspring = breeding.offspring
    monkeypatch.setattr(breeding, 'offspring', lambda *args: calls.append(args) or real_offspring(*args))
    first = breeding.pairings(policy, snapshot)
    assert [row[0] for row in first] == [172] and len(calls) == 1
    assert breeding.pairings(policy, SimpleNamespace(**vars(snapshot))) == first and len(calls) == 1
    snapshot.owned = snapshot.owned | {172}
    assert breeding.pairings(policy, snapshot) == [] and len(calls) == 2
    policy.demand[172] = 1
    assert [row[0] for row in breeding.pairings(policy, snapshot)] == [172] and len(calls) == 3
    snapshot.stored = ()
    assert breeding.pairings(policy, snapshot) == [] and len(calls) == 3
    # The cartridge adds experience to each Day Care parent on every step, and the kept search outlasts it.
    from dataclasses import replace
    from pokecore.gen2.ram import Mon
    parent = Mon(25, 'PIKACHU', 20, 50, 50, 0, 0, (33, 0, 0, 0), (35, 0, 0, 0), (35, 0, 0, 0),
                 (50, 30, 30, 30, 30, 30), 8000, (0, 2, 4, 6, 8), (0,) * 5, 1, 70, data=real_data)
    snapshot.daycare = (parent, None)
    searched = breeding.pairings(policy, snapshot)
    assert [row[0] for row in searched] == [172] and len(calls) == 4
    snapshot.daycare = (replace(parent, experience=8001), None)
    assert breeding.pairings(policy, snapshot) is searched and len(calls) == 4


def whole_mon(data, species, *, level=30, dvs=(10, 9, 8, 7, 6), moves=(33, 0, 0, 0), box=None, egg=False,
              trainer_id=1, stat_exp=(0,) * 5):
    from pokecore.gen2.ram import Mon
    return Mon(species, 'NAME', level, 50, 60, 0, 0, moves, (35, 0, 0, 0), (35, 0, 0, 0), (60, 30, 30, 30, 30, 30),
               30000, dvs, stat_exp, trainer_id, 70, egg=egg, box=box, data=data)


def view_collection(data):
    """A lead, a Ditto, a boxed Pikachu, a boxed Tyrogue and an Eevee in the Day Care."""
    party = (whole_mon(data, 155, level=100, moves=(57, 15, 53, 0)), whole_mon(data, 132, dvs=(0, 1, 3, 5, 7)))
    stored = (whole_mon(data, 25, dvs=(0, 2, 4, 6, 8), box=0),
              whole_mon(data, 236, level=19, box=1, stat_exp=(100,) * 5))
    return SimpleNamespace(party=party, stored=stored, daycare=(whole_mon(data, 133, dvs=(3,) * 5), None),
                           owned={25, 132, 133, 155, 236})


def search_again(data, snapshot, where, slot, demand=None, **changes):
    """Whether changing ``changes`` on one Pokémon after a search makes pairings search again."""
    from pokesim.gen2 import breeding
    policy = SimpleNamespace(data=data, collection={}, demand=dict(demand or {}))
    first = breeding.pairings(policy, snapshot)
    group = list(getattr(snapshot, where))
    group[slot] = replace(group[slot], **changes)
    return breeding.pairings(policy, SimpleNamespace(**{**vars(snapshot), where: tuple(group)})) is not first


@pytest.mark.parametrize('where, slot', [('party', 0), ('party', 1), ('stored', 0), ('stored', 1), ('daycare', 0)])
@pytest.mark.parametrize('changes', [dict(hp=10), dict(pp=(30, 0, 0, 0)), dict(status=8), dict(experience=30001),
                                     dict(friendship=71), dict(stats=(61, 31, 30, 30, 30, 30))])
def test_the_pair_search_is_kept_when_a_field_it_does_not_read_changes(real_data, where, slot, changes):
    assert not search_again(real_data, view_collection(real_data), where, slot, **changes)


@pytest.mark.parametrize('changes', [dict(box=3), dict(moves=(45, 0, 0, 0)), dict(level=31)])
def test_the_pair_search_is_kept_across_a_box_number_a_plain_move_or_a_level_under_100(real_data, changes):
    assert not search_again(real_data, view_collection(real_data), 'stored', 0, **changes)


@pytest.mark.parametrize('where, slot, changes', [
    ('stored', 0, dict(species=26)), ('stored', 0, dict(egg=True)), ('stored', 0, dict(box=None)),
    ('stored', 0, dict(moves=(33, 57, 0, 0))), ('stored', 0, dict(dvs=(1, 2, 4, 6, 8))),
    ('stored', 0, dict(trainer_id=2)), ('stored', 0, dict(level=100)), ('party', 0, dict(level=99)),
    ('party', 1, dict(dvs=(1, 1, 3, 5, 7))), ('stored', 1, dict(level=20)), ('stored', 1, dict(stat_exp=(101,) * 5)),
    ('daycare', 0, dict(dvs=(4, 3, 3, 3, 3))), ('daycare', 0, dict(moves=(33, 57, 0, 0)))])
def test_the_pair_search_runs_again_when_a_field_of_its_view_changes(real_data, where, slot, changes):
    assert search_again(real_data, view_collection(real_data), where, slot, **changes)


def test_under_demand_the_pair_search_counts_every_field(real_data):
    """A hatch for demand asks the PC rating, which reads every field, so the whole party and PC count."""
    collection = view_collection(real_data)
    assert search_again(real_data, collection, 'stored', 0, demand={172: 1}, hp=10)
    assert search_again(real_data, collection, 'party', 0, demand={172: 1}, experience=30001)
    assert not search_again(real_data, collection, 'stored', 0, demand={172: 0}, hp=10)


def test_the_pair_search_gives_the_same_answer_on_objects_that_hold_only_its_view(real_data):
    """The guard for the view: a search that read any other field fails here on a missing attribute, and one that
    read a box number, a plain move or a level other than 100 gives another answer."""
    import random
    from pokecore.gen2.breeding import TYROGUE
    from pokesim.gen2 import breeding
    from pokesim.planning.ledger import FIELD_MOVES
    rng = random.Random(7)
    kinds = [132, 132, 236, 236, 133, 25, 172, 29, 32, 43, 60, 175, 143, 131]
    kinds += rng.sample([species for species in real_data.species if 1 <= species <= 251], 30)

    def made(index, species):
        return whole_mon(real_data, species, level=rng.choice([5, 20, 50, 99, 100]),
                         dvs=tuple(rng.randrange(16) for _ in range(5)),
                         moves=tuple(rng.sample([33, 45, 52, 57, 15, 70, 148, 0], 4)),
                         box=None if index < 7 else rng.randrange(14), egg=rng.random() < 0.1,
                         trainer_id=rng.choice([1, 2]), stat_exp=tuple(rng.randrange(5000) for _ in range(5)))
    mons = [made(index, species) for index, species in enumerate(kinds)]
    owned = set(rng.sample(range(1, 252), 150)) | set(kinds[:6])

    def only_view(mon):
        # Gender is the species' ratio against two DVs, so the view holds it as the search reads it.
        fields = dict(species=mon.species, egg=mon.egg, box=None if mon.box is None else 0,
                      moves=tuple(sorted(FIELD_MOVES.intersection(mon.moves))), dvs=mon.dvs,
                      trainer_id=mon.trainer_id, level=99 if mon.level < 100 else 100, gender=mon.gender)
        if mon.species == TYROGUE:
            fields.update(level=mon.level, stat_exp=mon.stat_exp)
        return SimpleNamespace(**fields)

    def collection(convert):
        return SimpleNamespace(party=tuple(map(convert, mons[:6])), stored=tuple(map(convert, mons[7:])),
                               daycare=(convert(mons[6]), None), owned=owned, box_counts=(5,) * 14)
    whole = breeding.pairings(SimpleNamespace(data=real_data, collection={}, demand={}), collection(lambda mon: mon))
    assert len(whole) > 20
    assert breeding.pairings(SimpleNamespace(data=real_data, collection={}, demand={}), collection(only_view)) == whole


def breeding_mons():
    """Rhyhorn and Slowpoke from one trainer that share all five DVs, plus a Dratini."""
    dvs = (1, 0, 10, 12, 11)
    def mon(species, gender, moves=(33,), **extra):
        return SimpleNamespace(species=species, gender=gender, moves=moves, egg=False, box=None,
                               trainer_id=7726, dvs=extra.pop('dvs', dvs), level=extra.pop('level', 30), **extra)
    return mon(111, 'Female'), mon(79, 'Female'), mon(147, 'Male', dvs=(3, 15, 4, 2, 6))


def test_day_care_parents_with_matching_dvs_are_told_apart_by_species(real_data, monkeypatch):
    from pokesim.gen2 import breeding
    from pokesim.gen2.training import identity
    rhyhorn, slowpoke, dratini = breeding_mons()
    assert identity(rhyhorn) == identity(slowpoke)
    lead = SimpleNamespace(species=157, egg=False, trainer_id=2, dvs=(1,) * 5, moves=(15,))
    snapshot = SimpleNamespace(party=(lead, rhyhorn, slowpoke, dratini), stored=(), daycare=(None, None))
    legacy = {'target': 79, 'parents': [identity(slowpoke), identity(dratini)]}
    project = breeding.recorded_species(real_data, snapshot, legacy)
    assert project['species'] == [79, 147]
    monkeypatch.setattr(breeding, 'DayCare', lambda *args: args)
    policy = SimpleNamespace(goal=SimpleNamespace(key='collection_breed_leave_0'), collection={'breeding': project})
    assert breeding.arrive(policy, snapshot) == 'a'
    assert policy.menu == (0, 2)
    snapshot.party = (lead, rhyhorn, dratini)
    assert breeding.recorded_species(real_data, snapshot, legacy) is None


def test_day_care_pair_that_cannot_make_the_target_starts_over(real_data):
    from pokesim.gen2.breeding import journey
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import identity
    rhyhorn, _, dratini = breeding_mons()
    project = {'target': 79, 'parents': [identity(rhyhorn), identity(dratini)], 'species': [111, 147]}
    snapshot = SimpleNamespace(party=(), stored=(), daycare=(rhyhorn, dratini), egg_ready=False,
                               owned=set(range(1, 252)) - {79}, money=0)
    policy = SimpleNamespace(data=real_data, collection={'breeding': project}, demand={})
    assert journey(policy, snapshot, Goal) is None
    assert policy.collection['breeding'] is None


def test_breeding_deposits_keep_the_only_field_move_partner(real_data):
    from pokesim.gen2.breeding import make_room, spare_slots
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import identity
    def mon(species, level, moves, egg=False):
        return SimpleNamespace(species=species, level=level, moves=moves, egg=egg, trainer_id=1, dvs=(species % 16,) * 5)
    lead = mon(157, 50, (53, 15, 0, 0))
    wartortle = mon(8, 20, (55, 127, 0, 0))
    furret, sneasel = mon(162, 35, (33, 0, 0, 0)), mon(215, 25, (98, 0, 0, 0))
    project = {'target': 215, 'parents': [identity(sneasel), [2, [0] * 5]], 'species': [215, 132],
               'duplicate': True, 'existing': [identity(sneasel)]}
    snapshot = SimpleNamespace(party=(lead, wartortle, furret, sneasel), owned={215}, event=lambda flag: False)
    policy = SimpleNamespace(data=real_data, collection={})
    assert spare_slots(policy, snapshot, project) == [2]
    snapshot.party = (lead, wartortle, furret, sneasel, mon(215, 5, (0,) * 4, egg=True))
    assert spare_slots(policy, snapshot, project) == [3, 2]
    snapshot.party = (lead, wartortle) + tuple(mon(215, 5, (0,) * 4, egg=True) for _ in range(4))
    snapshot.map, snapshot.x, snapshot.y = real_data.map_ids['GOLDENROD_CITY'], 5, 5
    policy = SimpleNamespace(data=real_data, collection={})
    assert make_room(policy, snapshot, Goal, 'Make room', project).key == 'collection_hatch'


def test_imported_legends_do_not_require_the_local_wing_quest(monkeypatch):
    from pokesim.gen2 import celebi
    from pokesim.gen2.quests import legends
    monkeypatch.setattr(celebi, 'journey', lambda *args: None)
    snapshot = SimpleNamespace(owned={243, 244, 245, 249, 250})
    assert legends(SimpleNamespace(collection={}), snapshot, None) is None


def test_pokedex_hunt_asks_each_species_once_and_skips_a_table_nobody_is_hunted_on(monkeypatch):
    from pokesim.gen2 import collection
    rows = [{'species': species, 'time': 'any', 'map': 1, 'method': 'grass', 'chance': 10} for species in (16, 16, 19, 16, 19)]
    asked = []
    monkeypatch.setattr(collection, 'hunt_wanted', lambda policy, snapshot: lambda species: asked.append(species))
    monkeypatch.setattr(collection, 'usable', lambda *args: pytest.fail('a row was walked'))
    policy = SimpleNamespace(data=SimpleNamespace(encounters=rows), collection={}, no_room=lambda snapshot: False,
                             monitor_tables={})
    assert collection.pokedex_hunt(policy, SimpleNamespace(items=()), None, 'day') is None
    assert sorted(asked) == [16, 19]


@pytest.mark.parametrize('kept', [None, 129])
@pytest.mark.parametrize('searched', [125, None])
def test_a_postgame_searchs_menu_tasks_name_the_species_it_searches(real_data, monkeypatch, searched, kept):
    # A better-copy search walks its own row and a shiny session takes any species. The Pokédex target
    # kept in the collection is another hunt, or none, and names none of their menu tasks.
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Goal
    from pokesim.invariants import menu_task
    mid = real_data.map_ids['ROUTE_10_NORTH']
    target = kept and {'map': mid, 'species': kept, 'method': 'old rod', 'time': 'any'}
    regions = SimpleNamespace(route=lambda *args, **kwargs: [((mid, 0), (mid, 1), [], 'warp')],
        memberships=lambda *args: {1}, between=lambda *args: False)
    policy = SimpleNamespace(data=real_data, collection={'target': target}, memory=None, monitor_tables={}, clock=0,
        nav=SimpleNamespace(local=lambda *args, **kwargs: None, regions=regions, visits={}),
        menu='Use 61', task_key=lambda menu: (menu,))
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **kwargs: [(1, 1, None)])
    row = {'map': mid, 'species': searched, 'method': 'grass', 'time': 'day', 'started': 0}
    policy.goal = collection.hunt(policy, SimpleNamespace(map=mid, x=11, y=2), Goal, target=row, label='Search')
    assert policy.goal.key == 'collection_hunt'
    assert menu_task(policy) == ('Use 61', ('Use 61', f'hunt:{searched}') if searched else ('Use 61',))


def test_encounter_search_can_leave_and_reenter_a_disconnected_map(real_data, monkeypatch):
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Goal
    mid = real_data.map_ids['ROUTE_10_NORTH']
    state = {'target': {'map': mid, 'species': 125, 'method': 'grass', 'time': 'day'}}
    regions = SimpleNamespace(route=lambda *args, **kwargs: [((mid, 0), (mid, 1), [], 'warp')],
        memberships=lambda *args: {1}, between=lambda *args: False)
    policy = SimpleNamespace(data=real_data, collection=state, memory=None,
        nav=SimpleNamespace(local=lambda *args, **kwargs: None, regions=regions, visits={}))
    snapshot = SimpleNamespace(map=mid, x=11, y=2)
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **kwargs: [(1, 1, None)])
    goal = collection.hunt(policy, snapshot, Goal)
    assert (goal.key, goal.x, goal.y) == ('collection_hunt', 1, 1)
    assert state['target']['species'] == 125


def test_a_hunt_with_no_reachable_tile_on_another_map_waits_where_the_player_stands(real_data, monkeypatch):
    # The wait names the player's own map and tile. The target map paired with the player's x and y
    # named a tile there that nothing chose.
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Goal
    here, there = real_data.map_ids['ROUTE_29'], real_data.map_ids['ROUTE_10_NORTH']
    state = {'target': {'map': there, 'species': 125, 'method': 'grass', 'time': 'day'}}
    regions = SimpleNamespace(route=lambda *args, **kwargs: None, memberships=lambda *args, **kwargs: set(),
                              between=lambda *args: False)
    policy = SimpleNamespace(data=real_data, collection=state, memory=None, monitor_tables={}, clock=0,
                             nav=SimpleNamespace(regions=regions, visits={}))
    snapshot = SimpleNamespace(map=here, x=40, y=9)
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **kwargs: [(1, 1, None)])
    goal = collection.hunt(policy, snapshot, Goal)
    assert (goal.key, goal.map_name, goal.x, goal.y) == ('collection_wait', 'ROUTE_29', 40, 9)
    assert state['target'] is None


def test_roamer_search_steps_toward_a_neighbour_of_the_beasts_route(real_data, monkeypatch):
    from pokesim.gen2 import collection
    from pokesim.gen2.quests import roamers
    from pokesim.gen2.policy import Goal
    ids = real_data.map_ids
    policy = SimpleNamespace(data=real_data, collection={}, decisions=0, memory=None,
        nav=SimpleNamespace(walk=lambda snapshot, end: [None] * (1 if end == ids['ROUTE_36'] else 5),
                            local=lambda *args, **kwargs: ['left'], visits={},
                            regions=SimpleNamespace(route=lambda *args, **kwargs: [])))
    snapshot = SimpleNamespace(map=ids['VIOLET_CITY'], x=1, y=8, badges=0, owned=set(), party=(), stored=(),
        roamers=[{'species': 243, 'level': 40, 'map': ids['ROUTE_37']}])
    monkeypatch.setattr(collection, 'encounter_points', lambda *args: [(58, 8, None), (57, 8, None)])
    goal = roamers(policy, snapshot, Goal)
    # Route 36 neighbours the beast's Route 37 and is the nearest such route.
    assert (goal.key, goal.map_name) == ('collection_roam_shift', 'ROUTE_36')
    snapshot.map, snapshot.x = ids['ROUTE_36'], 58
    snapshot.roamers[0]['map'] = snapshot.map
    goal = roamers(policy, snapshot, Goal)
    assert (goal.key, goal.map_name, goal.x, goal.y) == ('collection_roam_hunt', 'ROUTE_36', 57, 8)


def test_tower_training_does_not_finish_during_held_item_transfer(real_data, monkeypatch):
    if real_data.game != 'crystal':
        return
    from pokesim.gen2 import tower, training
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    policy.memory = None
    policy.menu = object()
    mon = SimpleNamespace(species=101, level=23, trainer_id=1, dvs=(0,) * 5,
                           to_dict=lambda **_: {'trainer_id': 1, 'dvs': [0] * 5})
    state = policy.collection['tower'] = {'team': [tower.key(mon)], 'original': [], 'cap': 30,
        'entered': False, 'returning': False, 'previous_training': None}
    snapshot = SimpleNamespace(map=real_data.map_ids['SILVER_CAVE_POKECENTER_1F'], party=(mon,), stored=(), x=9, y=2)
    monkeypatch.setattr(training, 'journey', lambda *args: None)
    assert tower.journey(policy, snapshot, Goal).key == 'tower_training_menu'
    assert not state.get('trained')


def test_training_stops_at_requested_tower_cap(real_data):
    from pokesim.gen2.training import journey
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    mon = SimpleNamespace(species=101, level=30, trainer_id=1, dvs=(0,) * 5,
                           held_item=real_data.items['EXP_SHARE'])
    policy.collection['training'] = {'identity': [1, [0] * 5], 'target': 101, 'species': 101,
                                     'terminal': True, 'level_goal': 30}
    snapshot = SimpleNamespace(party=(mon,), stored=(), items=())
    assert journey(policy, snapshot, SimpleNamespace(byte=lambda name: 1), Goal) is None
    assert policy.collection['training'] is None


def test_idle_training_yields_to_new_collection_opportunities(real_data):
    from pokesim.gen2.training import journey
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    mon = SimpleNamespace(species=184, level=40, trainer_id=1, dvs=(0,) * 5,
                           held_item=real_data.items['EXP_SHARE'], egg=False)
    policy.collection['training'] = {'identity': [1, [0] * 5], 'target': 184, 'species': 184,
                                     'terminal': True, 'item': None}
    snapshot = SimpleNamespace(party=(mon,), stored=(), items=(), owned={184})
    assert journey(policy, snapshot, SimpleNamespace(byte=lambda name: 1), Goal) is None
    assert policy.collection['training'] is None


def test_checkpoint_clock_export_preserves_elapsed_days(real_data):
    import struct
    from pokecore.gen2.clock import boot
    from pokesim.gen2.cable_verification import checkpoint_clock
    from tools.verify_cartridge import advance
    directory = os.environ.get('GEN2_CARTRIDGE_DIR')
    if not directory:
        pytest.skip('Set GEN2_CARTRIDGE_DIR to private extracted cartridges')
    rom = (Path(directory) / (real_data.game + '.gbc')).read_bytes()
    pb = boot(io.BytesIO(rom), sound=False)
    try:
        state = io.BytesIO()
        pb.save_state(state)
        raw = state.getvalue()
        changed = advance(raw, 48, rom)
        # Only the base timestamp near the end of the format 15 body changes. A section after the body stays.
        base = len(pb.state_body(raw)) - 48
        assert raw[:base] == changed[:base]
        assert raw[base + 8:] == changed[base + 8:]
        clock = checkpoint_clock(rom, changed)
        assert len(clock) == 10
        assert struct.unpack('d', clock[:8])[0] == struct.unpack('d', raw[base:base + 8])[0] - 48 * 3600
    finally:
        pb.stop(save=False)


@pytest.mark.parametrize('steps,cycle,gain', [(2, 0, 1), (2, 1, 0), (253, 0, 0)])
def test_cable_verification_allows_only_native_walking_friendship(steps, cycle, gain):
    from pokesim.gen2.cable_verification import untraded_party
    raw = bytearray(48)
    raw[27] = 172
    row = {'struct': bytes(raw), 'nickname': b'PARTNER', 'trainer': b'OWNER'}
    source = SimpleNamespace(step_count=250, happiness_cycle=1, party=[SimpleNamespace(egg=False)] * 2)
    current = SimpleNamespace(step_count=steps, happiness_cycle=cycle)
    expected = untraded_party([row, row], 1, source, current)
    assert expected[0]['struct'][27] == 172 + gain
    assert expected[0]['struct'][:27] == row['struct'][:27]
    assert expected[0]['struct'][28:] == row['struct'][28:]
    assert expected[0]['nickname'] == row['nickname']


def test_training_waits_for_transient_collision_map(real_data, monkeypatch):
    from pokesim.gen2 import collection, kinds, training
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    mon = SimpleNamespace(species=101, level=20, trainer_id=1, dvs=(0,) * 5,
                           held_item=real_data.items['EXP_SHARE'], box=None)
    policy.collection['training'] = kinds.project({'identity': [1, [0] * 5], 'target': 101, 'species': 101,
                                                   'terminal': True, 'level_goal': 30, 'item': None})
    snapshot = SimpleNamespace(party=(mon,), stored=(), items=(), map=real_data.map_ids['SILVER_CAVE_ROOM_1'], x=11, y=32)
    monkeypatch.setattr(collection, 'encounter_points', lambda *args: [])
    goal = training.journey(policy, snapshot, SimpleNamespace(byte=lambda name: 1), Goal)
    assert goal.key == 'collection_train'
    assert (goal.x, goal.y) == (11, 32)


def test_slowpoke_well_boulder_uses_the_reachable_side(real_data):
    from pokesim.gen2.quests import trade_items
    from pokesim.gen2.policy import Goal
    well = real_data.map_ids['SLOWPOKE_WELL_B1F']
    index = next(i for i, obj in enumerate(real_data.maps[well]['objects'], 1) if obj['sprite'] == 'SPRITE_BOULDER')
    events = {'EVENT_GOT_UP_GRADE'}
    reachable = set()
    nav = SimpleNamespace(objects={}, local=lambda snapshot, points, *args, **kwargs: [] if points[0] in reachable else None)
    policy = SimpleNamespace(data=real_data, nav=nav, memory=None, person=lambda *args: 'visit', monitor_tables={}, clock=0)
    snapshot = SimpleNamespace(map=well, objects=((index, 3, 2),), items=(), pockets={},
                               event=lambda name: name in events)
    goal = trade_items(policy, snapshot, Goal)
    assert goal.face == 'left' and goal.x == 4
    reachable.add((7, 11))
    assert trade_items(policy, snapshot, Goal) == 'visit'
    events.add('EVENT_GOT_KINGS_ROCK_IN_SLOWPOKE_WELL')
    goal = trade_items(policy, snapshot, Goal)
    assert goal.face == 'right' and goal.x == 2
    reachable.add((17, 15))
    assert trade_items(policy, snapshot, Goal) == 'visit'


def test_tower_strength_preparation_preserves_the_active_menu(real_data):
    if real_data.game != 'crystal':
        return
    from pokesim.gen2 import tower
    from pokesim.gen2.menus import Teach
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    policy.memory = None
    mon = SimpleNamespace(species=99, level=50, moves=(23, 57, 182, 250), stats=(138, 160, 120, 90, 60, 65),
                           held_item=0, trainer_id=1, dvs=[0] * 5, to_dict=lambda **_: {'trainer_id': 1, 'dvs': [0] * 5})
    policy.collection['tower'] = {'team': [tower.key(mon)], 'original': [], 'cap': 50,
                                  'entered': False, 'returning': False, 'trained': True, 'preparation_center': True}
    snapshot = SimpleNamespace(map=real_data.map_ids['OLIVINE_POKECENTER_1F'], party=(mon,),
                               items=((real_data.items['HM04'], 1),), x=9, y=2)
    assert tower.journey(policy, snapshot, Goal).key == 'tower_move'
    menu = policy.menu
    assert isinstance(menu, Teach) and menu.move == 70
    assert tower.journey(policy, snapshot, Goal).key == 'tower_move'
    assert policy.menu is menu


def test_item_approach_can_cross_an_internal_cave_warp(real_data):
    from dataclasses import dataclass
    from pokesim.gen2.policy import Policy
    @dataclass
    class Position:
        map: int
        x: int = 5
        y: int = 4
        badges: int = 65535
        party: tuple = ()
        objects: tuple = ()
        def event(self, name):
            return False
    policy = Policy(real_data)
    policy.memory = None
    snapshot = Position(real_data.map_ids['MR_PSYCHICS_HOUSE'])
    goal = policy.person(snapshot, 'earthquake', 'Collect Earthquake', 'VICTORY_ROAD', 'VictoryRoadTMEarthquake')
    mid = real_data.map_ids[goal.map_name]
    assert (goal.x, goal.y) != (3, 29)
    assert policy.nav.regions.route(snapshot, mid, [(goal.x, goal.y)], cut=True, surf=True) is not None
    snapshot = Position(mid, 13, 6)
    goal = policy.person(snapshot, 'earthquake', 'Collect Earthquake', 'VICTORY_ROAD', 'VictoryRoadTMEarthquake')
    assert (goal.x, goal.y) != (3, 29)
    assert policy.nav.regions.route(snapshot, mid, [(goal.x, goal.y)], cut=True, surf=True) is not None


def test_tower_recovers_only_when_healing_can_outpace_damage(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    mon = SimpleNamespace(species=249, level=70, moves=(105, 57, 19, 94), pp=(20, 15, 15, 10))
    snapshot = SimpleNamespace(enemy_species=19, enemy_level=50, enemy_hp=150)
    values = {'wBattleMonHP': 100, 'wBattleMonMaxHP': 300}
    moves = bytearray([33, 0, 0, 0])
    mem = SimpleNamespace(byte=lambda name: 0, word=lambda name: values.get(name, 30), read=lambda *args: bytes(moves))
    assert reading(policy, mem).recovery_move(snapshot, mon, [(40, 1)]) == 0
    disabled = SimpleNamespace(byte=lambda name: {'wPlayerDisableCount': 1, 'wDisabledMove': 105}.get(name, 0))
    assert reading(policy, disabled).recovery_move(snapshot, mon,[(40, 1)]) is None
    assert reading(policy, mem).recovery_move(snapshot, mon, [(200, 1)]) is None
    values['wEnemyMonAttack'] = 999
    snapshot.enemy_level = 100
    moves[0] = 38
    assert reading(policy, mem).recovery_move(snapshot, mon, [(40, 1)]) is None
    values['wBattleMonHP'] = 290
    assert reading(policy, mem).recovery_move(snapshot, mon, [(40, 1)]) is None


def test_exp_share_goes_to_training_partner_after_storage_retrieval(real_data):
    from pokesim.gen2.training import arrive
    from pokesim.gen2.menus import Give
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    partner = SimpleNamespace(trainer_id=1, dvs=(1,) * 5, box=None, held_item=0)
    holder = SimpleNamespace(trainer_id=1, dvs=(2,) * 5, box=None, held_item=0)
    policy.collection.update(training={'identity': [1, [1] * 5]}, share_holder=[1, [2] * 5])
    policy.goal = Goal('collection_equip', 'Equip the training partner', 'OLIVINE_POKECENTER_1F', 5, 6)
    assert arrive(policy, SimpleNamespace(party=(partner, holder), stored=(), items=(), frame=0)) == 'wait'
    assert isinstance(policy.menu, Give)
    assert policy.menu.slot == 0
    # Once the game refused the swap, the plan waits instead of starting it again at once.
    policy.blocked[policy.task_key(policy.menu)], policy.menu = 3600, None
    snapshot = SimpleNamespace(party=(partner, holder), stored=(), items=(), frame=0)
    assert arrive(policy, snapshot) == 'wait' and policy.menu is None


def test_the_exp_share_fetch_withdraws_the_copy_that_holds_it(real_data):
    """Issue #113: copies alike in trainer and DVs, one boxed with the Exp. Share and one in the party. The
    party copy answered to the holder's identity, so each PC visit ended the fetch and the plan sent it back."""
    from pokesim.gen2.training import arrive
    from pokesim.gen2.menus import ChangeBox, Storage
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    dvs = (8, 9, 6, 6, 6)
    lead = SimpleNamespace(trainer_id=2, dvs=(3,) * 5, box=None, held_item=0)
    twin = SimpleNamespace(trainer_id=1, dvs=dvs, box=None, held_item=0)
    holder = SimpleNamespace(trainer_id=1, dvs=dvs, box=9, position=0, held_item=real_data.items['EXP_SHARE'])
    policy.collection.update(training={'identity': [1, list(dvs)]}, share_holder=[1, list(dvs)])
    policy.goal = Goal('collection_train_pc', 'Retrieve Exp. Share from storage', 'CHERRYGROVE_POKECENTER_1F', 3, 3)
    snapshot = SimpleNamespace(party=(lead, twin), stored=(holder,), items=(), active_box=0, box_counts=[0] * 14,
                               frame=0)
    assert arrive(policy, snapshot) == 'a'
    assert isinstance(policy.menu, ChangeBox) and policy.menu.box == 9
    assert policy.collection['share_holder'] == [1, list(dvs)]
    snapshot.active_box, policy.menu = 9, None
    assert arrive(policy, snapshot) == 'a'
    assert isinstance(policy.menu, Storage) and (policy.menu.operation, policy.menu.slot) == ('WITHDRAW', 0)
    # Once the holder is in the party the fetch is done.
    holder.box, policy.menu = None, None
    assert arrive(policy, SimpleNamespace(party=(lead, twin, holder), stored=(), items=(), frame=0)) == 'b'
    assert 'share_holder' not in policy.collection


def test_tower_attack_replacement_keeps_recover(real_data):
    from pokesim.gen2.menus import Teach
    menu = Teach(89, 0, replace_move=240)
    snapshot = SimpleNamespace(data=real_data, party=(SimpleNamespace(moves=(105, 56, 240, 129)),))
    machine = menu.build(snapshot)
    assert machine.item == real_data.items['TM_EARTHQUAKE'] and machine.forget_move == 2


def test_tower_teaches_psychic_to_the_stronger_special_attacker(real_data):
    if real_data.game != 'crystal':
        return
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    policy.memory = None
    lugia = SimpleNamespace(species=249, level=70, moves=(105, 56, 240, 129), stats=(245, 151, 195, 170, 133, 235),
        held_item=0, trainer_id=1, dvs=[1] * 5, to_dict=lambda **_: {'trainer_id': 1, 'dvs': [1] * 5})
    espeon = SimpleNamespace(species=196, level=70, moves=(33, 98, 44, 36), stats=(220, 125, 123, 208, 220, 179),
        held_item=0, trainer_id=1, dvs=[2] * 5, to_dict=lambda **_: {'trainer_id': 1, 'dvs': [2] * 5})
    policy.collection['tower'] = {'team': [tower.key(lugia), tower.key(espeon)], 'original': [], 'cap': 70,
        'entered': False, 'returning': False, 'trained': True, 'preparation_center': True}
    snapshot = SimpleNamespace(map=real_data.map_ids['OLIVINE_POKECENTER_1F'], party=(lugia, espeon),
        items=((real_data.items['TM29'], 1),), x=9, y=2)
    assert tower.journey(policy, snapshot, Goal).key == 'tower_move'
    assert policy.menu.move == 94 and policy.menu.slot == 1


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
def test_box_change_opens_the_pc_and_runs_the_core_shortcut(monkeypatch, version):
    from pokesim.gen2 import menus
    screens = iter(['overworld', 'pc'])
    monkeypatch.setattr(menus, 'current_screen', lambda memory, version: next(screens))
    menu = menus.ChangeBox(3)
    snapshot = SimpleNamespace(active_box=0, data=SimpleNamespace(game=version), in_battle=False)
    mem = SimpleNamespace(memory=None)
    assert menu.step(snapshot, mem) == 'a'
    monkeypatch.setattr(menus.CoreChangeBox, 'step', lambda self, memory, ui: 'down')
    assert menu.step(snapshot, mem) == 'down'
    assert isinstance(menu.machine, menus.CoreChangeBox) and menu.machine.box == 3
    assert menus.ChangeBox(0).finished(snapshot)


def test_psychic_tm_selection_uses_machine_number(real_data):
    from pokesim.gen2.menus import Teach
    snapshot = SimpleNamespace(data=real_data, party=(SimpleNamespace(moves=(33, 0, 0, 0)),))
    machine = Teach(94, 0).build(snapshot)
    assert machine.item == real_data.items['TM29'] and machine.forget_move is None


def test_tower_toxic_targets_healthy_bulky_opponents(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    mon = SimpleNamespace(moves=(105, 92, 89, 70), pp=(20, 10, 10, 15))
    snapshot = SimpleNamespace(enemy_species=143, enemy_hp=365)
    mem = SimpleNamespace(byte=lambda name: 0)
    options = [(0, 1), (60, 2)]
    assert reading(policy, mem).poison_move(snapshot, mon, options) == 1
    snapshot.enemy_species = 208
    assert reading(policy, mem).poison_move(snapshot, mon, options) is None
    snapshot.enemy_species = 89
    assert reading(policy, mem).poison_move(snapshot, mon, options) is None
    snapshot.enemy_species, snapshot.enemy_hp = 143, 60
    assert reading(policy, mem).poison_move(snapshot, mon, options) is None
    snapshot.enemy_hp = 365
    assert reading(policy, SimpleNamespace(byte=lambda name: 8)).poison_move(snapshot, mon, options) is None
    assert reading(policy, mem).poison_move(snapshot, mon, [(60, 2)]) is None


def test_tower_trains_an_evolution_to_cover_shared_weaknesses(real_data):
    from pokecore.gen2.ram import calculated_stats
    from pokesim.gen2.tower import forecast, select_team
    mons = []
    for species, level, moves in [(249, 70, (105, 92, 89, 70)), (196, 70, (94, 247, 44, 36)),
                                  (169, 70, (141, 17, 44, 19)), (247, 53, (44, 157, 37, 242))]:
        dvs, training = (8,) * 5, (5000,) * 5
        mons.append(SimpleNamespace(data=real_data, species=species, level=level, moves=moves, egg=False,
            dvs=dvs, stat_exp=training, stats=calculated_stats(real_data.species[species]['stats'], level, dvs, training)))
    cap, team = select_team(SimpleNamespace(party=tuple(mons), stored=(), items=()))
    assert cap == 70
    assert {mon.species for mon in team} == {249, 196, 247}
    assert forecast(mons[-1], cap).species == 248
    assert mons[-1].species == 247 and mons[-1].level == 53


def test_recover_can_outpace_damage_between_two_fifths_and_half_hp(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    mon = SimpleNamespace(species=249, level=70, moves=(105, 92, 89, 70), pp=(20, 10, 10, 15))
    snapshot = SimpleNamespace(enemy_species=143, enemy_level=70, enemy_hp=365)
    values = {'wBattleMonHP': 100, 'wBattleMonMaxHP': 245, 'wBattleMonDefense': 205, 'wEnemyMonAttack': 217}
    mem = SimpleNamespace(byte=lambda name: 0, word=lambda name: values.get(name, 30), read=lambda *args: bytes([157, 0, 0, 0]))
    assert reading(policy, mem).recovery_move(snapshot, mon, [(50, 2)]) == 0


def test_tower_switches_away_from_a_lethal_fighting_matchup(real_data):
    from pokesim.gen2.policy import Policy
    from pokecore.gen2.ram import calculated_stats
    policy = Policy(real_data)
    party = []
    for species, moves in [(248, (89, 157, 37, 242)), (249, (105, 92, 89, 70)), (196, (94, 247, 44, 36))]:
        stats = calculated_stats(real_data.species[species]['stats'], 70, (8,) * 5, (5000,) * 5)
        party.append(SimpleNamespace(species=species, level=70, moves=moves, pp=(10,) * 4, hp=stats[0], stats=stats, egg=False,
                                     status=0))
    snapshot = SimpleNamespace(enemy_species=68, enemy_level=70, enemy_hp=230, party=party)
    stats = {'wEnemyMonMaxHP': 230, 'wEnemyMonAttack': 250, 'wEnemyMonDefense': 170,
             'wEnemyMonSpeed': 140, 'wEnemyMonSpclAtk': 110, 'wEnemyMonSpclDef': 160}
    mem = SimpleNamespace(byte=lambda name: 0, word=stats.__getitem__, read=lambda *args: bytes([238, 0, 0, 0]))
    assert reading(policy, mem).tower_switch(snapshot, 0) == 2
    assert reading(policy, mem).tower_switch(snapshot, 2) is None
    snapshot.enemy_hp = 40
    party[0].stats = (*party[0].stats[:3], 150, *party[0].stats[4:])
    assert reading(policy, mem).tower_switch(snapshot, 0) is None
    party[0].status = 64
    assert reading(policy, mem).tower_switch(snapshot, 0) == 2
    party[1].hp = party[2].hp = 1
    assert reading(policy, mem).tower_switch(snapshot, 0) is None


def test_boxed_tower_partner_with_an_hm_can_breed_its_missing_baby(real_data):
    from pokesim.gen2.breeding import journey
    from pokesim.gen2.policy import Goal
    magmar = SimpleNamespace(species=126, moves=(70, 94, 53, 7), egg=False, box=0, gender='Male',
        trainer_id=1, dvs=(0, 2, 4, 6, 8), level=30)
    ditto = SimpleNamespace(species=132, moves=(144,), egg=False, box=1, gender='Genderless',
        trainer_id=1, dvs=(0, 1, 3, 5, 7), level=30)
    lead = SimpleNamespace(species=157, moves=(33,), egg=False, box=None, trainer_id=2, dvs=(1,) * 5, level=40)
    snapshot = SimpleNamespace(party=(lead,), stored=(magmar, ditto), daycare=(None, None),
        owned={126, 132, 157}, money=10000, egg_ready=False)
    policy = SimpleNamespace(data=real_data, collection={}, monitor_tables={}, clock=0, demand={},
        storage_goal=lambda snapshot: Goal('pc', 'Use the PC', 'OLIVINE_POKECENTER_1F', 9, 2, 'up'))
    assert journey(policy, snapshot, Goal).key == 'collection_breed_pc'
    assert policy.collection['breeding']['target'] == 240


def test_tower_uses_poison_against_counter_and_recovery(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    attacker = SimpleNamespace(species=248, level=70, moves=(89, 157, 37, 242), pp=(10,) * 4,
        hp=268, stats=(268, 250, 205, 150, 190, 190), egg=False, status=0)
    lugia = SimpleNamespace(species=249, level=70, moves=(105, 92, 89, 70), pp=(20, 10, 10, 15),
        hp=245, stats=(245, 143, 205, 170, 145, 234), egg=False, status=0)
    snapshot = SimpleNamespace(enemy_species=242, enemy_level=70, enemy_hp=495, party=(attacker, lugia))
    stats = {'wEnemyMonMaxHP': 495, 'wEnemyMonAttack': 77, 'wEnemyMonDefense': 80,
             'wEnemyMonSpeed': 143, 'wEnemyMonSpclAtk': 166, 'wEnemyMonSpclDef': 250}
    status = [0]
    mem = SimpleNamespace(byte=lambda name: status[0], word=stats.__getitem__, read=lambda *args: bytes([68, 135, 247, 85]))
    assert reading(policy, mem).tower_switch(snapshot, 0) == 1
    status[0] = 8
    assert reading(policy, mem).recovery_move(snapshot, lugia, [(15, 2)]) == 0


def test_tower_damage_estimate_uses_the_opponents_actual_defense(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    mon = SimpleNamespace(species=248, level=70, stats=(268, 250, 205, 150, 190, 190))
    snapshot = SimpleNamespace(enemy_species=242, enemy_level=70, enemy_hp=495)
    values = {'wEnemyMonDefense': 80, 'wEnemyMonSpclDef': 250}
    observed = reading(policy, SimpleNamespace(word=values.__getitem__)).battle_target(snapshot)
    assert policy.move_score(157, mon, observed) < policy.move_score(157, mon, snapshot) / 2


def test_burn_reduces_physical_but_not_special_attack_estimates(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    mon = SimpleNamespace(species=248, level=70, stats=(268, 250, 205, 150, 190, 190), status=0)
    target = SimpleNamespace(enemy_species=242, enemy_level=70, enemy_hp=495)
    physical = policy.move_score(157, mon, target)
    special = policy.move_score(242, mon, target)
    mon.status = 16
    assert policy.move_score(157, mon, target) < physical * 0.6
    assert policy.move_score(242, mon, target) == special


def test_tower_leads_with_its_poison_and_recovery_partner(real_data):
    if real_data.game != 'crystal':
        return
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2.menus import Lead
    policy = Policy(real_data)
    policy.memory = None
    party = []
    for index, (species, moves, stats) in enumerate([
        (248, (89, 157, 37, 242), (268, 250, 205, 150, 190, 190)),
        (249, (105, 92, 89, 70), (245, 143, 205, 170, 145, 234)),
        (196, (94, 247, 44, 36), (212, 150, 140, 194, 215, 166))]):
        party.append(SimpleNamespace(species=species, level=70, moves=moves, stats=stats, held_item=0,
            trainer_id=1, dvs=(index,) * 5, to_dict=lambda index=index, **_: {'trainer_id': 1, 'dvs': [index] * 5}))
    policy.collection['tower'] = {'team': [tower.key(mon) for mon in party], 'original': [], 'cap': 70,
        'entered': False, 'returning': False, 'trained': True, 'preparation_center': True}
    snapshot = SimpleNamespace(map=real_data.map_ids['OLIVINE_POKECENTER_1F'], party=tuple(party), items=(), x=9, y=2)
    assert tower.journey(policy, snapshot, Goal).key == 'tower_lead'
    assert isinstance(policy.menu, Lead) and policy.menu.slot == 1


class _Blank:
    """Raw memory that reads as zeros in every bank."""

    def __getitem__(self, index):
        return bytes(index[1].stop - index[1].start)


def test_tower_berry_respects_native_daily_flags_and_bag_capacity(real_data, monkeypatch):
    if real_data.game != 'crystal':
        return
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal
    values = {'wDailyFlags1': 16, 'wFruitTreeFlags': 0}
    monkeypatch.setattr(tower, 'Memory', lambda *args: SimpleNamespace(byte=lambda name, *args: values[name]))
    # Save memory reads as zeros, so no won prize is owed.
    policy = SimpleNamespace(data=real_data, collection={}, monitor_tables={}, decisions=0, clock=0,
                             memory=_Blank(), person=lambda *args: 'berry')
    snapshot = SimpleNamespace(event=lambda name: True, items=(), pockets={'items': ()}, party=(), stored=())
    assert tower.journey(policy, snapshot, Goal) == 'berry'
    values['wFruitTreeFlags'] = 1
    assert tower.journey(policy, snapshot, Goal) is None
    values['wDailyFlags1'] = 0
    assert tower.journey(policy, snapshot, Goal) == 'berry'
    snapshot.pockets['items'] = tuple(range(20))
    assert tower.journey(policy, snapshot, Goal) is None


def test_storage_goal_survives_a_cable_room_with_no_known_route(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, starter='cyndaquil')
    cable = real_data.map_ids['POKECENTER_2F']
    snapshot = SimpleNamespace(map=cable, frame=100, badges=1, party=[None], x=0, y=0)
    goal = policy.storage_goal(snapshot)
    assert goal.key == 'return_from_cable'
    assert goal.map_name == 'POKECENTER_2F'


def test_storage_goal_keeps_its_pick_across_the_rock_tunnel_warp(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, starter='cyndaquil')
    policy.completed = {'kanto': 1}
    tunnel = SimpleNamespace(map=real_data.map_ids['ROCK_TUNNEL_1F'], frame=100, badges=16, party=[None], x=11, y=25)
    route = SimpleNamespace(map=real_data.map_ids['ROUTE_10_SOUTH'], frame=100, badges=16, party=[None], x=6, y=1)
    picks = [policy.storage_goal(snapshot).map_name for snapshot in (route, tunnel, route, tunnel)]
    # Lavender and the Route 10 Center tie from Route 10, and both tie with Cerulean from inside the tunnel.
    assert len(set(picks)) == 1
    assert picks[0] in ('LAVENDER_POKECENTER_1F', 'ROUTE_10_POKECENTER_1F')


def test_storage_places_are_found_again_only_when_the_walk_could_change(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, starter='cyndaquil')
    policy.completed = {'kanto': 1}
    asked, places = [], policy.storage_places
    policy.storage_places = lambda snapshot, region: asked.append(snapshot.map) or places(snapshot, region)
    route = SimpleNamespace(map=real_data.map_ids['ROUTE_10_SOUTH'], frame=100, badges=16, party=[None], x=6, y=1)
    first = policy.storage_goal(route)
    assert policy.storage_goal(route) == first and len(asked) == 1
    policy.nav.failed_edges[(route.map, real_data.map_ids['ROUTE_10_POKECENTER_1F'])] = 1
    policy.storage_goal(route)
    assert len(asked) == 2


def test_encounter_points_are_found_again_only_when_the_tiles_or_the_rocks_change(real_data, monkeypatch):
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, starter='cyndaquil')
    asked, find = [], collection._encounter_points
    monkeypatch.setattr(collection, '_encounter_points', lambda *args: asked.append(args[1]) or find(*args))
    mid, away = real_data.map_ids['ROUTE_29'], SimpleNamespace(map=real_data.map_ids['NEW_BARK_TOWN'])
    first = collection.encounter_points(policy, away, mid, 'grass')
    first.clear()
    assert collection.encounter_points(policy, away, mid, 'grass') and len(asked) == 1
    # Seen tiles and smashed rocks are replaced, never edited (routes.py), so a new value is a new key.
    tiles = list(real_data.maps[mid]['collision'])
    policy.nav.regions.live[mid] = tiles
    collection.encounter_points(policy, away, mid, 'grass')
    assert len(asked) == 1
    policy.nav.regions.live[mid] = [0xFF, *tiles[1:]]
    collection.encounter_points(policy, away, mid, 'grass')
    policy.nav.regions.cleared_rocks[mid] = {1}
    collection.encounter_points(policy, away, mid, 'grass')
    assert len(asked) == 3


def _clock_policy(real_data, day, daily=0):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, starter='cyndaquil')
    policy.collection = {}
    mem = SimpleNamespace(byte=lambda name: {'wCurDay': day, 'wDailyFlags1': daily}.get(name, 0))
    snapshot = SimpleNamespace(owned=set(), items=[], party=[], stored=[], can_catch=True, box_counts=[0] * 14)
    return policy, snapshot, mem


def test_idle_collection_says_it_is_waiting_for_a_contest_day(real_data):
    from pokesim.gen2.contest import CONTEST_SPECIES, targets, waiting_for_day
    policy, snapshot, mem = _clock_policy(real_data, day=1)
    assert waiting_for_day(policy, snapshot, mem) == 'the Bug-Catching Contest waits for Tuesday'
    policy, snapshot, mem = _clock_policy(real_data, day=5)
    assert waiting_for_day(policy, snapshot, mem) == 'the Bug-Catching Contest waits for Saturday'
    policy, snapshot, mem = _clock_policy(real_data, day=2)
    assert waiting_for_day(policy, snapshot, mem) is None
    # Entered already: the next contest is two days away, or three from Saturday, never tomorrow.
    for day, after in ((2, 'Thursday'), (4, 'Saturday'), (6, 'Tuesday')):
        policy, snapshot, mem = _clock_policy(real_data, day=day, daily=2)
        assert waiting_for_day(policy, snapshot, mem) == (
            f"the Bug-Catching Contest waits for {after}, as today's was entered")
    # Sun Stones already in the bag and every contest-only species owned mean there is nothing to wait for.
    policy, snapshot, mem = _clock_policy(real_data, day=1)
    snapshot.owned = {182, 192}
    assert 'Tuesday' in (waiting_for_day(policy, snapshot, mem) or '') or not targets(policy, snapshot)
    snapshot.owned = {182, 192, *CONTEST_SPECIES}
    assert waiting_for_day(policy, snapshot, mem) is None


def test_idle_collection_says_which_time_of_day_it_needs(real_data):
    from pokesim.gen2 import collection
    policy, snapshot, mem = _clock_policy(real_data, day=2)
    policy.data = SimpleNamespace(**{**vars(policy.data), 'encounters': [{'species': 41, 'time': 'night'}]})
    snapshot.owned = {182, 192}
    policy.demand = {}
    original = collection.wanted
    collection.wanted = lambda policy, snapshot, species: species != collection.LAPRAS
    try:
        day, night = (collection.named_wait(policy, snapshot, mem, time) for time in ('day', 'night'))
        assert collection.waiting_label(snapshot, day) == 'Walk the grass while Zubat waits for night'
        assert collection.waiting_label(snapshot, night) == 'Walk the grass until a trade or a return brings new collection work'
    finally:
        collection.wanted = original


def _person_fixture(blockers):
    """A 5x3 room with Jasmine at (2, 1) and living people standing on the given tiles."""
    from dataclasses import dataclass, field
    from pokesim.gen2.policy import Policy

    @dataclass(frozen=True)
    class Snap:
        map: int = 1
        x: int = 4
        y: int = 2
        badges: int = 0
        party: tuple = ()
        frame: int = 0
        objects: tuple = field(default_factory=tuple)

        def event(self, name):
            return False

    objects = [{'script': 'Jasmine', 'event': -1, 'x': 2, 'y': 1, 'sprite': 'SPRITE_JASMINE'}]
    live = [(1, 2, 1)]
    for index, (x, y) in enumerate(blockers, 2):
        objects.append({'script': f'Person{index}', 'event': -1, 'x': x, 'y': y, 'sprite': 'SPRITE_MONSTER'})
        live.append((index, x, y))
    data = SimpleNamespace(
        maps={1: {'width': 5, 'height': 3, 'collision': [0] * 15, 'objects': objects, 'warps': [], 'connections': []}},
        map_ids={'ROOM': 1}, events={}, permissions=[0] * 256)
    policy = Policy.__new__(Policy)
    policy.data, policy.memory, policy.nav = data, None, Navigator(data)
    return policy, Snap(objects=tuple(live))


def test_person_goal_skips_tiles_occupied_by_other_people():
    policy, snapshot = _person_fixture([(3, 1)])
    assert policy.nav.local(snapshot, [(3, 1)]) is None
    assert policy.nav.regions.route(snapshot, 1, [(3, 1)]) == []
    assert policy.reachable_path(snapshot, 1, (3, 1)) is None
    goal = policy.person(snapshot, 'amphy', 'Help', 'ROOM', 'Jasmine')
    assert (goal.x, goal.y) != (3, 1)
    assert policy.nav.local(snapshot, [(goal.x, goal.y)]) is not None


def test_person_goal_fails_over_when_the_nearest_side_is_blocked_and_keeps_open_sides():
    policy, snapshot = _person_fixture([])
    nearest = policy.person(snapshot, 'amphy', 'Help', 'ROOM', 'Jasmine')
    assert (nearest.x, nearest.y) in {(3, 1), (2, 2)}
    policy, snapshot = _person_fixture([(3, 1), (2, 2)])
    goal = policy.person(snapshot, 'amphy', 'Help', 'ROOM', 'Jasmine')
    assert (goal.x, goal.y) in {(1, 1), (2, 0)}
    assert policy.nav.local(snapshot, [(goal.x, goal.y)]) is not None


def test_real_lighthouse_jasmine_is_reached_while_amphy_blocks_the_near_side():
    """Needs private files: set GEN2_CARTRIDGE_DIR, GEN2_DATA_DIR and GEN2_PERSON_STATE (a Gold savestate
    taken at Olivine Lighthouse 6F with Amphy beside Jasmine, plus a matching .policy.json). Never commit them."""
    import json
    from pokecore.gen2.clock import boot, lock_clock
    from pokesim.gen2.policy import Policy
    from pokecore.gen2.ram import read_snapshot
    cartridges, data_dir, state = (os.environ.get(name) for name in ('GEN2_CARTRIDGE_DIR', 'GEN2_DATA_DIR', 'GEN2_PERSON_STATE'))
    if not (cartridges and data_dir and state) or not Path(state).is_file() or not (Path(cartridges) / 'gold.gbc').is_file():
        pytest.skip('Set GEN2_CARTRIDGE_DIR, GEN2_DATA_DIR and GEN2_PERSON_STATE to private local files')
    data = GameData.load(data_dir, 'gold')
    pb = boot(str(Path(cartridges) / 'gold.gbc'), sound=False)
    lock_clock(pb, True)
    with open(state, 'rb') as source:
        pb.load_state(source)
    policy = Policy(data, seed=1, starter='cyndaquil')
    metadata = Path(state).with_suffix('.policy.json')
    if metadata.is_file():
        policy.load_state_dict(json.loads(metadata.read_text(encoding='utf-8')))
    frame = 0
    for _ in range(30):
        snapshot = read_snapshot(pb.memory, data, frame)
        action, = policy.step(PolicyContext(snapshot, policy.clock, pb.memory))
        if action.button:
            pb.button_press(action.button)
        if action.hold > 0:
            pb.tick(action.hold, True)
        if action.button:
            pb.button_release(action.button)
        gap = action.frames(GEN2_WAIT) - action.hold
        if gap > 0:
            pb.tick(gap, True)
        frame += action.frames(GEN2_WAIT)
    assert policy.unreachable_waits == 0
    assert (read_snapshot(pb.memory, data, frame).x, read_snapshot(pb.memory, data, frame).y) != (9, 13)


def test_a_sale_skips_a_shop_whose_clerk_has_left(real_data, monkeypatch):
    # Clearing the Rocket hideout sets EVENT_TEAM_ROCKET_BASE_POPULATION, which hides Mahogany Mart's
    # pharmacist for good; talking to his empty counter used to stall the sale forever.
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data, starter='cyndaquil')
    mart = real_data.map_ids['MAHOGANY_MART_1F']
    entry = real_data.maps[mart]
    flags = {'EVENT_GAVE_MYSTERY_EGG_TO_ELM', 'EVENT_TEAM_ROCKET_BASE_POPULATION', 'EVENT_CLEARED_ROCKET_HIDEOUT'}
    snapshot = SimpleNamespace(map=mart, x=3, y=4, money=121, badges=0xFFFF, party=[], pockets={'balls': ()},
                               items=((real_data.items['TM31'], 1),), event=lambda name: name in flags)
    pharmacist, granny = entry['shops']
    assert not policy.clerk_present(snapshot, entry, pharmacist)
    assert policy.clerk_present(snapshot, entry, granny)
    chosen = []
    monkeypatch.setattr(policy.nav.regions, 'route', lambda snap, mid, *args, **kwargs: [] if mid == mart else None)
    monkeypatch.setattr(policy, 'person', lambda snap, key, label, name, script: chosen.append(script)
                        or Goal(key, script, name, 3, 3, 'left'))
    goal, _ = policy.shop.offer(policy, snapshot)
    assert (goal.key, goal.label) == ('sell_supplies', granny['script'])
    assert pharmacist['script'] not in chosen
    # Before the hideout falls the pharmacist runs the shop, so both counters stay open.
    flags.discard('EVENT_TEAM_ROCKET_BASE_POPULATION')
    assert policy.clerk_present(snapshot, entry, pharmacist)


def test_the_pharmacist_stops_selling_once_the_player_helps_lance(real_data):
    # During the hideout the pharmacist stays on the map but only talks about Lance. Asking him for
    # balls looped between the restock and the hideout passwords forever (#240).
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, starter='cyndaquil')
    entry = real_data.maps[real_data.map_ids['MAHOGANY_MART_1F']]
    flags = {'EVENT_GAVE_MYSTERY_EGG_TO_ELM'}
    snapshot = SimpleNamespace(event=lambda name: name in flags)
    pharmacist = next(shop for shop in entry['shops'] if shop['script'] == 'MahoganyMart1FPharmacistScript')
    assert policy.clerk_present(snapshot, entry, pharmacist)
    flags.update({'EVENT_DECIDED_TO_HELP_LANCE', 'EVENT_UNCOVERED_STAIRCASE_IN_MAHOGANY_MART'})
    assert not policy.clerk_present(snapshot, entry, pharmacist)


def test_static_legendary_is_slept_then_chipped_and_never_paralyzed(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    # Wigglytuff with Thunder Wave, Sing and Tackle against Lugia.
    lead = SimpleNamespace(species=40, level=54, hp=219, egg=False, status=0, moves=(86, 47, 33, 0),
        pp=(20, 15, 35, 0), stats=(219, 95, 54, 62, 94, 67))
    snapshot = SimpleNamespace(party=(lead,), enemy_species=249, enemy_hp=141, enemy_max_hp=141,
        pockets={'balls': [(real_data.items['ULTRA_BALL'], 20)]})
    memory = {}
    mem = SimpleNamespace(byte=lambda name: memory.get(name, 0), word=lambda name: memory.get(name, 120),
                          read=lambda name, size: memory.get(name, (0,) * size))
    assert reading(policy, mem).capture_move(snapshot) == 1
    # Asleep, it cannot Recover, so a weak hit with no KO risk brings it toward half HP.
    memory['wEnemyMonStatus'] = 3
    assert reading(policy, mem).capture_move(snapshot) == 2
    # With one or two sleep turns left, a ball beats another chip.
    memory['wEnemyMonStatus'] = 2
    assert reading(policy, mem).capture_move(snapshot) is None
    memory['wEnemyMonStatus'] = 3
    snapshot.enemy_hp = 70
    assert reading(policy, mem).capture_move(snapshot) is None
    # Awake again: sleep it again before anything else, even below half HP.
    memory['wEnemyMonStatus'] = 0
    assert reading(policy, mem).capture_move(snapshot) == 1
    # Safeguard blocks sleep, and a 3/256 throw is mostly a wasted ball: chip or stall until it drops.
    memory['wEnemyScreens'] = 4
    snapshot.enemy_hp = 141
    assert reading(policy, mem).capture_move(snapshot) == 2
    # Lugia casts Safeguard again as it ends, so Disable it while it is the last move used.
    lead.moves, lead.pp = (86, 47, 33, 50), (20, 15, 35, 20)
    memory['wLastEnemyMove'] = 219  # Safeguard
    assert reading(policy, mem).capture_move(snapshot) == 3
    memory['wEnemyDisableCount'] = 4
    assert reading(policy, mem).capture_move(snapshot) == 2
    # With no sleeper left, an awake Lugia Recovers any chip: throw.
    memory['wEnemyScreens'], lead.pp = 0, (20, 0, 35, 20)
    memory['wEnemyMonMoves'] = (177, 219, 16, 105)  # Aeroblast, Safeguard, Gust, Recover
    assert reading(policy, mem).capture_move(snapshot) is None


def test_static_legendary_awake_brings_in_the_sleeper(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    policy.needed_move = lambda snapshot: 0
    policy.remedy = lambda *args, **kwargs: False
    feraligatr = SimpleNamespace(species=160, level=100, hp=363, max_hp=363, egg=False, status=0,
        moves=(57, 250, 15, 70), pp=(15, 15, 30, 15), stats=(363, 284, 272, 234, 238, 246))
    wigglytuff = SimpleNamespace(species=40, level=54, hp=219, max_hp=219, egg=False, status=0,
        moves=(47, 50, 33, 3), pp=(15, 20, 35, 10), stats=(219, 95, 54, 62, 94, 67))
    snapshot = SimpleNamespace(party=(feraligatr, wigglytuff), stored=(), text='FIGHT', tiles=(),
        map=real_data.map_ids['WHIRL_ISLAND_LUGIA_CHAMBER'], in_battle=1, enemy_species=249, enemy_hp=60,
        enemy_max_hp=141, enemy_level=40, owned=set(), can_catch=True, badges=65535, money=10000,
        roamers=(), box_counts=(0,) * 14, bug_contest=False,
        pockets={'balls': [(real_data.items['ULTRA_BALL'], 20)]})
    memory = {}
    mem = SimpleNamespace(byte=lambda name: memory.get(name, 0), word=lambda name: 120,
                          read=lambda name, size: memory.get(name, (0,) * size))
    started(policy)
    assert fight(policy, snapshot, mem).button == ('Send', 1)
    # Once it sleeps, no switch to a chipper: switching would spend a sleep turn.
    memory['wEnemyMonStatus'], snapshot.enemy_hp = 5, 141
    assert fight(policy, snapshot, mem).button[0] != 'Send'


def test_static_legendary_awake_keeps_out_a_sleeper_that_cannot_land_sleep(real_data, monkeypatch):
    from pokesim.gen2 import quests
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    policy.needed_move = lambda snapshot: 0
    policy.remedy = lambda *args, **kwargs: False
    feraligatr = SimpleNamespace(species=160, level=100, hp=363, max_hp=363, egg=False, status=0,
        moves=(57, 250, 15, 70), pp=(15, 15, 30, 15), stats=(363, 284, 272, 234, 238, 246))
    wigglytuff = SimpleNamespace(species=40, level=54, hp=219, max_hp=219, egg=False, status=0,
        moves=(47, 50, 33, 3), pp=(15, 20, 35, 10), stats=(219, 95, 54, 62, 94, 67))
    snapshot = SimpleNamespace(party=(feraligatr, wigglytuff), stored=(), text='FIGHT', tiles=(),
        map=real_data.map_ids['WHIRL_ISLAND_LUGIA_CHAMBER'], in_battle=1, enemy_species=249, enemy_hp=60,
        enemy_max_hp=141, enemy_level=40, owned=set(), can_catch=True, badges=65535, money=10000,
        roamers=(), box_counts=(0,) * 14, bug_contest=False,
        pockets={'balls': [(real_data.items['ULTRA_BALL'], 20)]})
    memory = {}
    mem = SimpleNamespace(byte=lambda name: memory.get(name, 0), word=lambda name: 120,
                          read=lambda name, size: memory.get(name, (0,) * size))
    started(policy)
    # A sleeper that faints before it can land sleep would only spend a turn and a Pokémon.
    odds = {'chance': 0.0}
    monkeypatch.setattr(quests, 'sleep_chance', lambda policy, mon, species, level: odds['chance'])
    assert fight(policy, snapshot, mem).button[0] != 'Send'
    odds['chance'] = 0.4
    assert fight(policy, snapshot, mem).button == ('Send', 1)


def test_master_ball_waits_for_the_roaming_beasts(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    roamer = {'species': 244, 'level': 40, 'map': real_data.map_ids['ROUTE_36']}
    snapshot = SimpleNamespace(enemy_species=249, owned={249}, roamers=(roamer,))
    assert 'MASTER BALL' not in policy.ball_labels(snapshot)
    snapshot.owned = {244}
    assert policy.ball_labels(snapshot)[-1] == 'MASTER BALL'
    snapshot.enemy_species = 244
    assert policy.ball_labels(snapshot)[0] == 'MASTER BALL'


def test_static_lead_is_the_sleeper_most_likely_to_land_sleep(real_data, monkeypatch):
    # The tower module keeps the teams.key it finds when first imported, so it is imported before the patch.
    from pokesim.gen2 import teams, tower  # noqa: F401
    from pokesim.gen2.quests import static_lead, static_level
    from pokesim.gen2.policy import Policy, Goal
    monkeypatch.setattr(teams, 'key', lambda mon: mon.name)
    policy = Policy(real_data)
    def mon(species, level, moves, stats, box=None):
        return SimpleNamespace(species=species, level=level, moves=moves, pp=tuple(10 if m else 0 for m in moves),
            egg=False, box=box, stats=stats, trainer_id=1, dvs=(level, 0, 0, 0), name=real_data.species[species]['name'],
            held_item=0, hp=stats[0])
    feraligatr = mon(160, 100, (57, 250, 15, 70), (363, 284, 272, 234, 238, 246))
    gloom = mon(44, 21, (71, 79, 77, 78), (59, 37, 37, 25, 44, 40), box=7)
    wigglytuff = mon(40, 54, (47, 50, 111, 3), (219, 95, 54, 62, 94, 67), box=10)
    snapshot = SimpleNamespace(party=[feraligatr], stored=[gloom, wigglytuff], map=real_data.map_ids['CIANWOOD_CITY'],
                               x=1, y=1, active_box=0, event=lambda flag: False)
    policy.storage_goal = lambda snapshot: Goal('storage', 'PC', 'CIANWOOD_POKECENTER_1F', 3, 1, 'up')
    assert static_level(real_data, 249) == (40 if real_data.game == 'silver' else 70 if real_data.game == 'gold' else 60)
    goal = static_lead(policy, snapshot, 249, Goal)
    assert goal.key == 'collection_activity_team'
    assert policy.collection['activity_team'] == ['Feraligatr', 'Wigglytuff']
    # Once it is in the party the sleeper moves to the front.
    snapshot.party, snapshot.stored = [feraligatr, wigglytuff], [gloom]
    wigglytuff.box = None
    assert static_lead(policy, snapshot, 249, Goal).key == 'collection_static_lead'
    snapshot.party = [wigglytuff, feraligatr]
    assert static_lead(policy, snapshot, 249, Goal) is None


def chaotic_escape(real_data, monkeypatch):
    """Chaotic Escape: a level 100 lead and a much lower sleeper for Lugia, with every box full. The PC goal
    stands in for the walk to the nearest PC, and every Pokémon in the boxes may go."""
    # The tower module keeps the teams.key it finds when first imported, so it is imported before the patch.
    from pokesim.gen2 import teams, tower  # noqa: F401
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2.release import BOX_CAPACITY
    monkeypatch.setattr(teams, 'key', lambda mon: mon.name)
    policy = Policy(real_data)

    def mon(species, level, moves, stats):
        return SimpleNamespace(species=species, level=level, moves=moves, pp=tuple(10 if m else 0 for m in moves),
                               egg=False, box=None, stats=stats, trainer_id=level, dvs=(level, 0, 0, 0),
                               name=real_data.species[species]['name'], held_item=0, hp=stats[0])
    leader = mon(160, 100, (57, 250, 15, 70), (363, 284, 272, 234, 238, 246))
    sleeper = mon(40, 54, (47, 50, 111, 3), (219, 95, 54, 62, 94, 67))
    snapshot = SimpleNamespace(party=[leader, sleeper], stored=[], map=real_data.map_ids['CHERRYGROVE_CITY'],
                               x=1, y=1, active_box=0, owned=frozenset({251}), can_catch=True, bug_contest=False,
                               box_counts=(BOX_CAPACITY,) * 14)
    policy.storage_target = lambda snapshot: object()
    policy.storage_goal = lambda snapshot: Goal('storage', 'PC', 'CHERRYGROVE_POKECENTER_1F', 3, 1, 'up')
    return policy, snapshot, leader, sleeper


def test_the_static_sleeper_keeps_the_lead_through_a_box_release(real_data, monkeypatch):
    from pokesim.gen2 import collection
    from pokesim.gen2.menus import Lead
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import legends, static_lead
    from pokesim.gen2.release import BOX_CAPACITY
    policy, snapshot, leader, sleeper = chaotic_escape(real_data, monkeypatch)
    assert static_lead(policy, snapshot, 249, Goal).key == 'collection_static_lead'
    assert policy.menu == Lead(1, (54, (54, 0, 0, 0)))
    snapshot.party = [sleeper, leader]
    # The release visit takes over the goal, and the level reorder used to put the level 100 lead back each step.
    policy.goal = policy.release_goal(snapshot, None)
    assert policy.goal.key == 'collection_release'
    assert policy.level_lead(snapshot) is None
    # So does the box goal once a catch has nowhere to go and a box has room.
    snapshot.can_catch, snapshot.box_counts = False, (BOX_CAPACITY,) * 13 + (BOX_CAPACITY - 1,)
    policy.goal = collection.holds(policy, snapshot, None, Goal)
    assert policy.goal.key == 'collection_box'
    assert policy.level_lead(snapshot) is None
    # A later quest step under its own goal keeps the sleeper too.
    policy.goal = legends(policy, snapshot, Goal)
    assert policy.goal.key == 'collection_box'
    assert policy.level_lead(snapshot) is None
    # The same step built bare, with no owner, reorders.
    step = policy.goal
    policy.goal = Goal(step.key, step.label, step.map_name, step.x, step.y, step.face)
    assert policy.level_lead(snapshot) == Lead(1, (100, (100, 0, 0, 0)))


@pytest.mark.parametrize('errand', ['release', 'box'])
def test_a_pc_errand_and_the_static_lead_step_reorder_the_party_once_between_them(real_data, monkeypatch, errand):
    """Two goals that take turns may not each reorder the party in turn. Chaotic Escape's release visit put
    the level 100 lead back in front at each step, and the static lead step put the sleeper back at the next."""
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import static_lead
    from pokesim.gen2.release import BOX_CAPACITY
    policy, snapshot, leader, sleeper = chaotic_escape(real_data, monkeypatch)
    if errand == 'box':
        snapshot.can_catch, snapshot.box_counts = False, (BOX_CAPACITY,) * 13 + (BOX_CAPACITY - 1,)
    reorders = 0

    def move(slot):
        nonlocal reorders
        reorders += 1
        party = list(snapshot.party)
        party[0], party[slot] = party[slot], party[0]
        snapshot.party = party
    for _ in range(4):
        policy.menu = None
        policy.goal = static_lead(policy, snapshot, 249, Goal)
        if policy.goal is not None:
            move(policy.menu.slot)
        policy.goal = (policy.release_goal(snapshot, None) if errand == 'release'
                       else collection.holds(policy, snapshot, None, Goal))
        assert policy.goal.key == f'collection_{errand}'
        lead = policy.level_lead(snapshot)
        if lead is not None:
            move(lead.slot)
    assert reorders <= 1 and snapshot.party[0] is sleeper


def test_a_pokemon_of_another_family_with_the_sleepers_trainer_and_dvs_is_not_the_sleeper(real_data, monkeypatch):
    # One trainer's Pokémon of two families can share DVs (runtime.ledger.pokemon_key), as a Day Care
    # offspring and its Ditto parent.
    from pokesim.gen2 import teams, tower  # noqa: F401
    from pokesim.gen2.menus import Lead
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2.quests import static_lead
    monkeypatch.setattr(teams, 'key', lambda mon: mon.name)
    policy = Policy(real_data)

    def mon(species, level, moves, stats):
        return SimpleNamespace(species=species, dex=species, level=level, moves=moves,
                               pp=tuple(10 if m else 0 for m in moves), egg=False, box=None, stats=stats,
                               trainer_id=54, dvs=(54, 0, 0, 0), name=real_data.species[species]['name'],
                               held_item=0, hp=stats[0])
    leader = mon(160, 100, (57, 250, 15, 70), (363, 284, 272, 234, 238, 246))
    leader.trainer_id, leader.dvs = 100, (100, 0, 0, 0)
    sleeper = mon(40, 54, (47, 50, 111, 3), (219, 95, 54, 62, 94, 67))
    snapshot = SimpleNamespace(party=[leader, sleeper], stored=[], map=real_data.map_ids['CHERRYGROVE_CITY'],
                               x=1, y=1, active_box=0)
    assert static_lead(policy, snapshot, 249, Goal).key == 'collection_static_lead'
    # The release visit keeps whoever leads, as policy/storage.py builds it (Goal.lead).
    policy.goal = Goal('collection_release', 'Make room in storage', 'CHERRYGROVE_POKECENTER_1F', 3, 1, 'up', lead='keep')
    snapshot.party = [sleeper, leader]
    assert policy.level_lead(snapshot) is None
    # The sleeper left in the release and a Ditto with its trainer and DVs leads. The quest picks its sleeper by
    # sleep chance, so it never takes the Ditto for one, and a goal with no lead of its own reorders by level.
    snapshot.party = [mon(132, 54, (144, 0, 0, 0), (169, 100, 100, 100, 100, 100)), leader]
    assert static_lead(policy, snapshot, 249, Goal) is None
    policy.goal = Goal('walk', 'Walk', 'CHERRYGROVE_CITY', 1, 1)
    assert policy.level_lead(snapshot) == Lead(1, (100, (100, 0, 0, 0)))


@pytest.mark.parametrize('quest', ['static', 'roam'])
def test_a_refused_lead_reorder_hands_the_quest_on(real_data, quest):
    """The legendary and roamer quests set a Lead the game had just refused, so it was refused again each
    decision until the run failed. Now the quest goes on and the reorder waits (MenuPart.allowed)."""
    from pokecore.gen2.ram import experience_at
    from pokesim.gen2.menus import Lead
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2.quests import prepare_lead, static_lead
    policy = Policy(real_data)

    def mon(species, moves, stats):
        return SimpleNamespace(species=species, level=100, moves=moves, pp=tuple(10 if m else 0 for m in moves),
                               egg=False, box=None, stats=stats, trainer_id=species, dvs=(15,) * 5, stat_exp=(0,) * 5,
                               experience=experience_at(100, real_data.species[species]['growth']),
                               name=real_data.species[species]['name'], held_item=0, hp=stats[0])
    # Only Gengar knows Hypnosis, and at level 100 it outruns Entei.
    party = [mon(160, (57, 0, 0, 0), (363, 284, 272, 234, 238, 246)), mon(94, (95, 122, 0, 0), (323, 251, 240, 319, 393, 273))]
    snapshot = SimpleNamespace(party=party, stored=[], map=real_data.map_ids['CHERRYGROVE_CITY'], x=1, y=1, active_box=0)

    def lead():
        if quest == 'static':
            return static_lead(policy, snapshot, 249, Goal)
        return prepare_lead(policy, snapshot, [{'species': 244, 'level': 40, 'map': 0}], Goal)
    task = Lead(1, (94, (15,) * 5))
    policy.blocked[task.key()] = policy.clock + 100
    assert lead() is None and policy.menu is None
    policy.blocked.clear()
    assert lead().key == f'collection_{quest}_lead' and policy.menu == task


def test_wild_carriers_are_hunted_for_the_kings_rock_once_the_bag_has_none(real_data):
    from pokesim.gen2.collection import item_hunts, wanted
    rock, scale = real_data.items['KINGS_ROCK'], real_data.items['DRAGON_SCALE']

    def mon(species, item=0, box=0):
        return SimpleNamespace(species=species, held_item=item, egg=False, box=box, position=0, dvs=(1, 2, 3, 4, 5))

    stored = (mon(61), mon(79), mon(117), mon(199), mon(230))
    owned = frozenset({60, 61, 62, 79, 80, 116, 117, 199, 230})
    snapshot = SimpleNamespace(party=(), stored=stored, items=(), owned=owned)
    policy = SimpleNamespace(data=real_data, demand={}, collection={})
    # The cartridge's only King's Rock went to Slowking, so Politoed needs a wild Poliwhirl's.
    assert item_hunts(policy, snapshot) == {61: rock}
    assert wanted(policy, snapshot, 61) and not wanted(policy, snapshot, 79)
    with_rock = SimpleNamespace(party=(), stored=stored, items=((rock, 1),), owned=owned)
    assert item_hunts(policy, with_rock) == {}
    carrier = SimpleNamespace(party=(), stored=(*stored, mon(61, rock)), items=(), owned=owned)
    assert item_hunts(policy, carrier) == {}
    # A peer asking for Kingdra, with none here to send, starts a Dragon Scale hunt too.
    asked = SimpleNamespace(data=real_data, demand={230: 1}, collection={})
    no_kingdra = SimpleNamespace(party=(), stored=stored[:4], items=(), owned=owned)
    assert item_hunts(asked, no_kingdra) == {61: rock, 117: scale}


def test_item_hunts_are_worked_out_again_only_when_an_input_changes(real_data, monkeypatch):
    from pokesim.gen2 import collection
    rock = real_data.items['KINGS_ROCK']
    stored = tuple(SimpleNamespace(species=species, held_item=0, egg=False, box=0, position=0, dvs=(1, 2, 3, 4, 5))
                   for species in (61, 79, 117, 199, 230))
    snapshot = SimpleNamespace(party=(), stored=stored, items=(), owned=frozenset({60, 61, 62, 79, 80, 116, 117, 199, 230}))
    policy = SimpleNamespace(data=real_data, demand={}, collection={})
    asked, work = [], collection._item_hunts
    monkeypatch.setattr(collection, '_item_hunts', lambda *args: asked.append(1) or work(*args))
    # Each caller gets its own copy, so clearing one leaves the kept answer whole.
    collection.item_hunts(policy, snapshot).clear()
    assert collection.item_hunts(policy, snapshot) == {61: rock} and len(asked) == 1
    # The demand is a dict the policy edits in place, so the key holds a copy and sees the edit.
    policy.demand[230] = 1
    collection.item_hunts(policy, snapshot)
    assert len(asked) == 2


def test_a_carrier_hunt_stands_down_after_its_decision_budget(real_data):
    from pokesim.gen2.collection import observe_search, target_expected
    from pokesim.gen2.standdown import MOST_DECISIONS, STAND_DOWN, hunt_count, hunt_key, standing_down

    def mon(species):
        return SimpleNamespace(species=species, held_item=0, egg=False, box=0, position=0, dvs=(1, 2, 3, 4, 5))

    stored = (mon(61), mon(79), mon(117), mon(199), mon(230))
    owned = frozenset({60, 61, 62, 79, 80, 116, 117, 199, 230})
    target = {'species': 61, 'map': 7, 'chance': 90}
    # Nine carriers in ten battles holding the item 2% of the time is about 56 battles to expect,
    # so three times that at 75 decisions a battle. A rare carrier is capped at two game hours.
    hunt = SimpleNamespace(key='collection_hunt')
    policy = SimpleNamespace(data=real_data, demand={}, decisions=0, clock=0, collection={'target': dict(target)},
                             monitor_tables={}, goal=hunt)
    snapshot = SimpleNamespace(party=(), stored=stored, items=(), owned=owned)
    assert round(3 * target_expected(policy, snapshot, target)) == 12500
    assert 3 * target_expected(policy, snapshot, {**target, 'chance': 10}) > MOST_DECISIONS
    budget = 12500

    def step(times=1):
        for _ in range(times):
            policy.decisions += 1
            observe_search(policy, snapshot)

    # Decisions add up across target restarts at the same site. None count without a carrier target, or
    # while training runs first with the target kept.
    step(budget // 2)
    policy.collection['target'] = None
    step(100)
    policy.collection['target'] = dict(target)
    policy.goal = SimpleNamespace(key='collection_train')
    step(100)
    policy.goal = hunt
    step(budget // 2 - 1)
    assert policy.monitor_tables['progress_frames'] == {hunt_count(61, target): budget - 1}
    assert not standing_down(policy, hunt_key(61))
    step()
    assert standing_down(policy, hunt_key(61)) and policy.monitor_tables['progress_frames'] == {}
    policy.clock += STAND_DOWN
    assert not standing_down(policy, hunt_key(61))


def test_a_peer_requested_evolution_is_boxed_so_it_can_be_offered(real_data):
    from pokesim.gen2.collection import peer_store, peer_store_arrive, peer_store_slots
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.menus import Storage

    def mon(species, slot, stat_exp=0, moves=(33,), item=0):
        return SimpleNamespace(species=species, name=real_data.species[species]['name'], egg=False, moves=moves,
                               held_item=item, level=23 + slot, trainer_id=1000 + slot, dvs=(slot, 8, 9, 10, 11),
                               stat_exp=(stat_exp,) * 5, box=None)

    # Ho-Oh leads; Exeggutor was just evolved with a Leaf Stone for a peer; Alakazam arrived over
    # the cable; Machamp is trained and Gyarados is the active training partner.
    party = (mon(250, 0), mon(103, 1), mon(65, 2), mon(68, 3, stat_exp=30000), mon(160, 4), mon(130, 5))
    snapshot = SimpleNamespace(party=party, stored=(), box_counts=[20, 3] + [0] * 12, active_box=0,
                               map=real_data.map_ids['VIOLET_POKECENTER_1F'], x=3, y=3, event=lambda flag: False)
    goal = Goal('storage', 'PC', 'VIOLET_POKECENTER_1F', 1, 1, 'up')
    policy = SimpleNamespace(data=real_data, demand={103: 2, 250: 1}, decisions=0, clock=0, monitor_tables={},
                             storage_goal=lambda s: goal,
                             collection={'training': {'identity': [1005, [5, 8, 9, 10, 11]]}})
    assert peer_store_slots(policy, snapshot) == [1, 2]
    policy.collection['training']['identity'] = [1002, [2, 8, 9, 10, 11]]
    party = party[:5] + (mon(65, 5),)
    snapshot.party = party
    # Alakazam in training stays; the other cable arrival in the last slot goes instead.
    assert peer_store_slots(policy, snapshot) == [1, 5]
    assert peer_store(policy, snapshot, Goal).label == 'Store Exeggutor where a peer trade can reach it'
    # The open box is full, so the trip changes to one with room first, then deposits.
    assert peer_store_arrive(policy, snapshot) == 'a' and policy.menu.box == 1
    snapshot.active_box = 1
    assert peer_store_arrive(policy, snapshot) == 'a'
    assert isinstance(policy.menu, Storage) and policy.menu.operation == 'DEPOSIT'
    # Nothing to store when no peer asks and no cable evolution is in the party.
    policy.demand = {}
    assert peer_store_slots(policy, SimpleNamespace(**{**vars(snapshot), 'party': party[:2]})) == []


class _ItemMemory:
    """Named WRAM bytes for item source planning, zero unless set."""

    def __init__(self, data, **values):
        self.data, self.values = data, values

    def read(self, name, size=1, offset=0):
        raw = self.values.get(name, b'')
        raw = bytes(raw) if not isinstance(raw, int) else bytes([raw])
        return (raw + bytes(offset + size))[offset:offset + size]

    def byte(self, name, offset=0):
        return self.read(name, 1, offset)[0]


def _item_mon(species, *, box=0, moves=(), item=0):
    return SimpleNamespace(species=species, egg=False, box=box, position=0, shiny=False, dvs=(1, 2, 3, 4, 5),
                           held_item=item, stat_exp=(0,) * 5, level=40, moves=moves)


def _item_policy(data, demand=None):
    from pokesim.gen2.policy import Goal

    def person(snapshot, key, label, map_name, script):
        return Goal(key, label, map_name, 0, 0)
    return SimpleNamespace(data=data, demand=demand or {}, collection={}, monitor_tables={}, decisions=0, clock=0,
                           person=person,
                           storage_goal=lambda snapshot: Goal('storage', 'PC', 'SILVER_CAVE_POKECENTER_1F', 9, 2, 'up'),
                           nav=SimpleNamespace(route=lambda start, end: [], walk=lambda snapshot, end: []))


def test_item_needs_count_stones_for_missing_and_requested_evolutions(real_data):
    from pokesim.gen2.item_sources import item_needs
    leaf = real_data.items['LEAF_STONE']
    # Exeggutor is owned, but a peer asks for one and no stored Exeggutor could travel.
    held = (_item_mon(102), _item_mon(103, box=None))
    snapshot = SimpleNamespace(party=held[1:], stored=held[:1], items=(), owned=frozenset({102, 103}))
    assert item_needs(_item_policy(real_data, {103: 1}), snapshot) == {leaf: 1}
    assert item_needs(_item_policy(real_data), snapshot) == {}
    stocked = SimpleNamespace(party=held[1:], stored=held[:1], items=((leaf, 1),), owned=frozenset({102, 103}))
    assert item_needs(_item_policy(real_data, {103: 1}), stocked) == {}
    # A missing Pokédex entry needs a stone without any request, one per evolution still missing.
    eevee = SimpleNamespace(party=(), stored=(_item_mon(133),), items=(), owned=frozenset({133, 135}))
    assert item_needs(_item_policy(real_data), eevee) == {real_data.items['WATER_STONE']: 1, real_data.items['FIRE_STONE']: 1}


def test_crystal_phone_trainers_are_registered_waited_for_and_visited_for_a_stone(real_data):
    from pokesim.gen2 import item_sources
    from pokesim.gen2.policy import Goal
    leaf = real_data.items['LEAF_STONE']
    snapshot = SimpleNamespace(party=(_item_mon(103, box=None),), stored=(_item_mon(102),), items=(), pockets={},
                               owned=frozenset({102, 103}),
                               event=lambda name: name == 'EVENT_BEAT_PICNICKER_GINA', map=0, objects=())
    policy = _item_policy(real_data, {103: 1})
    if real_data.game != 'crystal':
        # Gold and Silver phone trainers never find items, so no phone plan exists.
        assert item_sources.phones(policy, snapshot, _ItemMemory(real_data, wPhoneList=[1, 4]), Goal) is None
        return
    mem = _ItemMemory(real_data, wPhoneList=[1, 4])
    goal = item_sources.phones(policy, snapshot, mem, Goal)
    assert (goal.key, goal.map_name) == ('collection_phone_register', 'ROUTE_34') and 'Gina' in goal.label
    assert item_sources.pickups(policy, snapshot, mem, Goal) is None
    registered = _ItemMemory(real_data, wPhoneList=[1, 4, 21])
    goal = item_sources.phones(policy, snapshot, registered, Goal)
    assert goal.key == 'collection_phone_wait' and goal.map_name == 'SILVER_CAVE_POKECENTER_1F'
    # Gina's call set today's Leaf Stone flag, so she is visited before any other work.
    called = _ItemMemory(real_data, wPhoneList=[1, 4, 21], wDailyPhoneItemFlags=[1 << 3])
    goal = item_sources.pickups(policy, snapshot, called, Goal)
    assert (goal.key, goal.map_name) == ('collection_phone_gift', 'ROUTE_34') and 'LEAF STONE' in goal.label.upper()
    rematch = _ItemMemory(real_data, wPhoneList=[1, 4, 21], wDailyRematchFlags=[0, 1 << 4])
    assert item_sources.pickups(policy, snapshot, rematch, Goal).key == 'collection_phone_gift'
    # A bag with the stone stops the plan.
    stocked = SimpleNamespace(**{**vars(snapshot), 'items': ((leaf, 1),)})
    assert item_sources.pickups(policy, stocked, called, Goal) is None
    assert item_sources.phones(policy, stocked, registered, Goal) is None


def test_phone_waits_and_full_phone_lists_stand_down_instead_of_looping(real_data):
    if real_data.game != 'crystal':
        pytest.skip('Phone trainers give stones only in Crystal')
    from pokesim.gen2 import item_sources
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import STAND_DOWN
    snapshot = SimpleNamespace(party=(_item_mon(103, box=None),), stored=(_item_mon(102),), items=(), pockets={},
                               owned=frozenset({102, 103}), event=lambda name: True, map=0, objects=())
    policy = _item_policy(real_data, {103: 1})
    registered = _ItemMemory(real_data, wPhoneList=[1, 4, 21])
    while policy.decisions < item_sources.WAIT_DECISIONS:
        wait = item_sources.phones(policy, snapshot, registered, Goal)
        # The wait says so, so the Bicycle loan may start while it waits (policy/story.py).
        assert wait.key == 'collection_phone_wait' and wait.waits
        policy.decisions += 500
    assert item_sources.phones(policy, snapshot, registered, Goal) is None
    policy.clock += STAND_DOWN
    assert item_sources.phones(policy, snapshot, registered, Goal).key == 'collection_phone_wait'
    full = _ItemMemory(real_data, wPhoneList=list(range(1, 11)))
    fresh = _item_policy(real_data, {103: 1})
    assert item_sources.phones(fresh, snapshot, full, Goal) is None
    assert 'phone:LEAF_STONE' in fresh.monitor_tables['stood_down']


def test_a_short_turn_at_another_item_step_keeps_the_first_steps_count():
    from pokesim.gen2.item_sources import GAP, REGISTER_DECISIONS, _limited
    policy = SimpleNamespace(collection={}, decisions=0)
    limited = False
    for decision in range(REGISTER_DECISIONS + 3):
        policy.decisions = decision
        if decision == 3000:
            _limited(policy, 'pickup:MOON_STONE', 8000)
            continue
        limited = _limited(policy, 'register:LEAF_STONE', REGISTER_DECISIONS) or limited
    assert limited, 'one decision away, far under the gap, started the count over'
    # A step left alone past the gap drops out, since it would start over anyway.
    policy.decisions += GAP + 1
    _limited(policy, 'register:LEAF_STONE', REGISTER_DECISIONS)
    assert list(policy.collection['item_sources']) == ['register:LEAF_STONE']


def test_a_phone_wait_keeps_its_budget_through_other_work_and_stands_down_for_no_call(real_data):
    """A Crystal wait by the phone sat in a Pokémon Center for hours: a rematch the caller asked for
    started its count over, and so did every reload."""
    if real_data.game != 'crystal':
        pytest.skip('Phone trainers give stones only in Crystal')
    from pokesim.gen2 import item_sources
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import monitor
    from pokesim.planning import decide
    snapshot = SimpleNamespace(party=(_item_mon(103, box=None),), stored=(_item_mon(102),), items=(), pockets={},
                               owned=frozenset({102, 103}), event=lambda name: True, map=0, objects=())
    policy = _item_policy(real_data, {103: 1})
    registered = _ItemMemory(real_data, wPhoneList=[1, 4, 21])
    rematch = _ItemMemory(real_data, wPhoneList=[1, 4, 21], wDailyRematchFlags=[0, 1 << 4])
    half = item_sources.WAIT_DECISIONS // 2
    for _ in range(half // 100):
        assert item_sources.phones(policy, snapshot, registered, Goal).key == 'collection_phone_wait'
        policy.decisions += 100
    # Gina asks for a rematch, and her pickup step runs for a while before the wait comes back.
    assert item_sources.pickups(policy, snapshot, rematch, Goal).key == 'collection_phone_gift'
    policy.decisions += 500
    spent = monitor(policy).spent(item_sources.wait_key('LEAF_STONE'))
    assert item_sources.phones(policy, snapshot, registered, Goal).key == 'collection_phone_wait'
    assert monitor(policy).spent(item_sources.wait_key('LEAF_STONE')) == spent + 600
    while item_sources.phones(policy, snapshot, registered, Goal) is not None:
        policy.decisions += 100
        assert policy.decisions <= half + item_sources.WAIT_DECISIONS
    assert policy.decisions <= item_sources.WAIT_DECISIONS + 1000
    # The stand-down says why, which the goal catalogue shows while it waits.
    assert monitor(policy).failure('phone:LEAF_STONE', policy.clock) == decide.NO_CALL.kind
    assert decide.FAILURES[decide.NO_CALL.kind] is decide.NO_CALL
    # A stone that comes leaves no wait behind for the next one needed.
    other = _item_policy(real_data, {103: 1})
    item_sources.phones(other, snapshot, registered, Goal)
    other.decisions += 100
    item_sources.phones(other, snapshot, registered, Goal)
    assert monitor(other).spent(item_sources.wait_key('LEAF_STONE')) == 101
    stocked = SimpleNamespace(**{**vars(snapshot), 'items': ((real_data.items['LEAF_STONE'], 1),)})
    assert item_sources.phones(other, stocked, registered, Goal) is None
    assert monitor(other).spent(item_sources.wait_key('LEAF_STONE')) == 0


def test_a_phone_wait_by_the_pc_is_a_wait_not_a_frozen_screen(real_data):
    """Standing by the PC for a call looked like a frozen screen: recoveries every 30 seconds, a reload
    after 30 game minutes that rewound the call timer, and a stall report at two game hours."""
    from pokesim.gen2.emulator import Emulator
    from pokesim.gen2.policy import Goal, Policy
    center = 'VIOLET_POKECENTER_1F'
    policy = Policy(real_data)
    policy.goal = Goal('collection_phone_wait', 'Wait by the phone for Alan to find a FIRE STONE', center, 5, 3, 'up')
    here = SimpleNamespace(map=real_data.map_ids[center], x=5, y=3, in_battle=0, valid=True, started=True)
    walking = SimpleNamespace(**{**vars(here), 'x': 4})
    assert policy.waiting(here) and policy.idle(here)
    assert policy.waiting(walking) and not policy.idle(walking)
    assert not policy.waiting(SimpleNamespace(**{**vars(here), 'map': real_data.map_ids['VIOLET_CITY']}))
    reloads, recoveries = [], []
    policy.recover = recoveries.append

    def guard(goal_key):
        policy.goal = replace(policy.goal, key=goal_key)
        emu = SimpleNamespace(paused=False, manual_mode=False, preparation=None, store=SimpleNamespace(get=lambda key: None),
                              snapshot=here, frame=10 ** 6, last_reload_frame=0, policy=policy, failure_streak=0,
                              invalid_frame=None, battle_frame=None, stuck_frame=0, screen_frame=0, progress_frame=0,
                              play_clock=PlayClock(), progress_exempt=0, stall=SimpleNamespace(frame=5), waiting=False)
        emu._unstick = lambda since, why: reloads.append(why)
        emu._check_stall = lambda: None
        Emulator._check_guards(emu)
        return emu
    emu = guard('collection_phone_wait')
    assert not reloads and not recoveries and emu.waiting and emu.stall.frame is None
    # A headless run, as the replays play, holds the same wait.
    from pokesim.gen2.adapter import SCREEN_FRAMES, Gen2Adapter
    adapter = Gen2Adapter.__new__(Gen2Adapter)
    adapter.screen_key, adapter.screen_frame = None, 0
    run = SimpleNamespace(policy=policy, frame=0)
    shown = SimpleNamespace(**{**vars(here), 'tiles': ('',) * 18})
    for run.frame in range(0, 4 * SCREEN_FRAMES, 24):
        adapter.after_step(run, shown)
    assert not recoveries
    # Any other goal standing that long still reloads as stuck, and a headless run backs out.
    emu = guard('collection_phone_register')
    assert reloads == ['stuck'] and not emu.waiting
    for run.frame in range(4 * SCREEN_FRAMES, 6 * SCREEN_FRAMES, 24):
        adapter.after_step(run, shown)
    assert recoveries


def test_phone_number_prompt_is_accepted_only_while_registering(real_data):
    from pokesim.gen2 import item_sources
    from pokesim.gen2.policy import Goal
    tiles = ['' for _ in range(18)]
    tiles[7], tiles[8] = '│▶YES│', '│ NO │'
    prompt = SimpleNamespace(tiles=tiles, text='Can I get your number? YES NO')
    policy = SimpleNamespace(goal=Goal('collection_phone_register', 'Get Gina’s number', 'ROUTE_34', 0, 0))
    assert item_sources.answer(policy, prompt) == 'a'
    policy.goal = Goal('collection_wait', 'Walk', 'ROUTE_34', 0, 0)
    assert item_sources.answer(policy, prompt) is None


def test_mt_moon_square_moon_stone_waits_for_monday_night_and_smashes_the_rock(real_data):
    from pokesim.gen2 import item_sources
    from pokesim.gen2.policy import Goal
    square = real_data.map_ids['MOUNT_MOON_SQUARE']
    clefairy = _item_mon(35, box=None, moves=(249,))
    events = set()
    snapshot = SimpleNamespace(party=(clefairy,), stored=(), items=(), pockets={}, owned=frozenset({35}), map=0,
                               objects=(), event=lambda name: name in events)
    policy = _item_policy(real_data)
    monday_night = _ItemMemory(real_data, wCurDay=1, wTimeOfDay=2)
    goal = item_sources.pickups(policy, snapshot, monday_night, Goal)
    assert (goal.key, goal.map_name, goal.x, goal.y) == ('collection_square', 'MOUNT_MOON_SQUARE', 7, 11)
    assert item_sources.pickups(policy, snapshot, _ItemMemory(real_data, wCurDay=2, wTimeOfDay=2), Goal) is None
    assert item_sources.pickups(policy, snapshot, _ItemMemory(real_data, wCurDay=1, wTimeOfDay=1), Goal) is None
    # The dance uncovered the rock: smash it, then pick up the stone, both from below.
    danced = _ItemMemory(real_data, wCurDay=1, wTimeOfDay=2, wDailyFlags2=1)
    there = SimpleNamespace(**{**vars(snapshot), 'map': square, 'objects': ((3, 7, 7),)})
    goal = item_sources.pickups(policy, there, danced, Goal)
    assert (goal.key, goal.x, goal.y, goal.face) == ('collection_square_rock', 7, 8, 'up')
    smashed = SimpleNamespace(**{**vars(there), 'objects': ()})
    assert item_sources.pickups(policy, smashed, danced, Goal).key == 'collection_square_stone'
    events.add('EVENT_MOUNT_MOON_SQUARE_HIDDEN_MOON_STONE')
    assert item_sources.pickups(policy, smashed, danced, Goal) is None
    # Without Rock Smash the stone cannot be reached, so the square is not visited.
    plain = SimpleNamespace(**{**vars(snapshot), 'party': (_item_mon(35, box=None),)})
    assert item_sources.pickups(policy, plain, monday_night, Goal) is None


def test_contest_runs_for_a_sun_stone_a_peer_needs(real_data):
    from pokesim.gen2.contest import needs_sun_stone
    snapshot = SimpleNamespace(party=(), stored=(_item_mon(44),), items=(), owned=frozenset({44, 45, 182, 191, 192}))
    assert not needs_sun_stone(_item_policy(real_data), snapshot)
    assert needs_sun_stone(_item_policy(real_data, {182: 1}), snapshot)


def shiny_battle(real_data, species, *, in_battle=1, shiny=True, owned=None, money=10000, balls=(('POKE_BALL', 5),)):
    return SimpleNamespace(party=(), stored=(), text='FIGHT', tiles=(), map=real_data.map_ids['ROUTE_36'],
        in_battle=in_battle, enemy_species=species, enemy_shiny=shiny, owned={species} if owned is None else owned,
        can_catch=True, badges=4, money=money, enemy_hp=40, enemy_max_hp=40, enemy_level=20, roamers=(),
        event=lambda name: False, bug_contest=False, box_counts=(0,) * 14,
        pockets={'balls': [(real_data.items[name], count) for name, count in balls]})


@pytest.mark.parametrize('species,money,balls', [(130, 10000, (('POKE_BALL', 5),)), (19, 0, (('POKE_BALL', 1),))])
def test_a_shiny_wild_mon_is_caught_even_when_owned_or_low_on_money(real_data, species, money, balls):
    from pokesim.gen2.policy import Policy
    policy = started(Policy(real_data))
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    snapshot = shiny_battle(real_data, species, money=money, balls=balls)
    button = fight(policy, snapshot, SimpleNamespace(byte=lambda name: 1)).button
    assert button == ('Throw', real_data.items['POKE_BALL'])
    snapshot.enemy_shiny = False
    assert fight(policy, snapshot, SimpleNamespace(byte=lambda name: 1)).button != ('Throw', real_data.items['POKE_BALL'])


def test_a_shiny_trainer_mon_is_not_a_catch_target(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    assert policy.wild_shiny(shiny_battle(real_data, 130))
    assert not policy.wild_shiny(shiny_battle(real_data, 130, in_battle=2))
    assert not policy.wild_shiny(SimpleNamespace(in_battle=1))


def test_master_ball_is_a_last_resort_for_a_shiny(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    legends = {243, 244, 245, 249, 250}
    snapshot = SimpleNamespace(enemy_species=130, owned={130} | legends, roamers=(), in_battle=1, enemy_shiny=False,
                               event=lambda name: False, pockets={'balls': ()})
    assert 'MASTER BALL' not in policy.ball_labels(snapshot)
    snapshot.enemy_shiny = True
    assert policy.ball_labels(snapshot)[-1] == 'MASTER BALL'


def test_a_shiny_leaves_the_master_ball_to_a_legend_still_to_catch(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    legends = {243, 244, 245, 249, 250}
    roamer = {'species': 244, 'level': 40, 'map': real_data.map_ids['ROUTE_36']}
    fought = set()
    snapshot = SimpleNamespace(enemy_species=130, owned={130} | legends - {244}, roamers=(roamer,), in_battle=1,
                               enemy_shiny=True, event=lambda name: name in fought)
    # A roaming beast is still wanted.
    assert 'MASTER BALL' not in policy.ball_labels(snapshot)
    # Lugia is still waiting in its chamber.
    snapshot.owned = {130} | legends - {249}
    assert 'MASTER BALL' not in policy.ball_labels(snapshot)
    # Lugia was fought and knocked out, so nothing is left to keep it for.
    fought.add('EVENT_FOUGHT_LUGIA')
    assert policy.ball_labels(snapshot)[-1] == 'MASTER BALL'
    # A shiny static legend still leaves it to the roaming beasts.
    snapshot.enemy_species, snapshot.owned = 249, {130} | legends - {244, 249}
    assert 'MASTER BALL' not in policy.ball_labels(snapshot)


@pytest.mark.parametrize('battle_type', [7, 9, 11, 12])
def test_scripted_uncatchable_shiny_does_not_retry_forbidden_escape(real_data, battle_type):
    from pokesim.gen2.policy import Policy
    policy = started(Policy(real_data))
    policy.needed_move = lambda snapshot: 0
    policy.remedy = lambda *args, **kwargs: False
    snapshot = shiny_battle(real_data, 130, balls=())
    snapshot.party = (_shiny_lead(),)
    mem = SimpleNamespace(byte=lambda name: battle_type if name == 'wBattleType' else 0,
                          word=lambda name: 0, read=lambda name, size: bytes(size))
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    assert policy.shiny_missed == 'no balls'


@pytest.fixture
def route_31_walk(real_data, monkeypatch):
    """Route 31 has a reachable tile, since these snapshots carry no position to route from."""
    from pokesim.gen2 import training
    route = real_data.map_ids['ROUTE_31']
    monkeypatch.setattr(training, 'walk_points', lambda policy, snapshot, mid: [(10, 10, 0)] if mid == route else [])


def test_first_gym_waits_for_a_level_fourteen_partner(real_data, route_31_walk):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    mon = SimpleNamespace(level=9, egg=False, moves=(TACKLE,))
    snapshot = SimpleNamespace(map=real_data.map_ids['VIOLET_GYM'], frame=1000, badges=0, hall_of_fame_count=0,
                               party=(mon,), event=lambda name: True)
    goal = policy.journey(snapshot, None)
    assert goal.key == 'collection_train'
    assert goal.map_name == 'ROUTE_31'
    mon.level = 14
    assert policy.journey(snapshot, None).key == 'zephyr'
    mon.egg = True
    assert policy.journey(snapshot, None).key == 'collection_train'


TACKLE, GROWL, HARDEN = 33, 45, 106


def boss_bar(policy, key):
    """The level the best fighter trains to before the boss goal ``key``, its loss bar (planning/readiness.py)."""
    from pokesim.gen2.readiness import BOSS_TABLE, aces
    from pokesim.planning.league import plain
    from pokesim.planning.readiness import loss_bar
    return loss_bar(plain(BOSS_TABLE.row(key), aces(policy.data)), policy.losses)


def test_a_pokemon_with_no_damaging_move_is_no_fighter_for_falkner(real_data, route_31_walk):
    from pokesim.gen2.policy import Policy
    from pokesim.planning.losses import best_level
    policy = Policy(real_data)
    # The Gold party: Chikorita 13 plus a Metapod that knows only Harden is not ready for Falkner.
    # The Metapod is no fighter at any level, and an egg never is, so only Chikorita counts.
    chikorita = SimpleNamespace(level=13, egg=False, moves=(TACKLE, 0, 0, 0))
    metapod = SimpleNamespace(level=20, egg=False, moves=(HARDEN, 0, 0, 0))
    egg = SimpleNamespace(level=20, egg=True, moves=(TACKLE, 0, 0, 0))
    snapshot = SimpleNamespace(map=real_data.map_ids['VIOLET_GYM'], frame=1000, badges=0, hall_of_fame_count=0,
                               party=(chikorita, metapod, egg), event=lambda name: True)
    assert best_level(snapshot.party, policy.move_power) == 13
    assert policy.journey(snapshot, None).key == 'collection_train'
    chikorita.level = 14
    assert policy.journey(snapshot, None).key == 'zephyr'


def test_a_loss_to_falkner_raises_the_level_the_team_trains_to(real_data, route_31_walk):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    # Like the Gold save at Violet Gym: a Chikorita, a bench at Lv 3 to 5 and a Metapod with only
    # Harden, which went in at Lv 12 and lost. Here Chikorita meets the floor and still loses.
    party = tuple(SimpleNamespace(level=level, egg=False, hp=0, moves=(TACKLE,)) for level in (14, 5, 4, 3, 3))
    party += (SimpleNamespace(level=7, egg=False, hp=0, moves=(HARDEN,)),)
    snapshot = SimpleNamespace(map=real_data.map_ids['VIOLET_GYM'], frame=1000, badges=0, hall_of_fame_count=0,
                               party=party, event=lambda name: True)
    policy.goal = policy.journey(snapshot, None)
    assert policy.goal.key == 'zephyr'
    policy.note_boss_loss(snapshot)
    goal = policy.journey(snapshot, None)
    assert goal.key == 'collection_train' and goal.map_name == 'ROUTE_31'
    assert boss_bar(policy, 'zephyr') == 16
    # Each loss raises the bar again, up to ten levels over Falkner's Lv 9 Pidgeotto.
    for level in (16, 18, 20):
        party[0].level = level
        policy.note_boss_loss(snapshot)
    assert boss_bar(policy, 'zephyr') == 19
    assert policy.journey(snapshot, None).key == 'zephyr'
    # A blackout on the way to the gym is no loss to Falkner.
    other = Policy(real_data)
    other.goal = policy.goal
    other.note_boss_loss(SimpleNamespace(map=real_data.map_ids['ROUTE_32'], party=party))
    assert boss_bar(other, 'zephyr') == 14
    # A reload into the battle leaves no goal yet, and a loss there still counts against Falkner.
    other.goal = None
    other.note_boss_loss(snapshot)
    assert boss_bar(other, 'zephyr') == 19


def test_a_boss_loss_outlives_the_reload_in_the_store(real_data, tmp_path):
    from pokesim.gen2.policy import Policy
    from pokesim.store import Store
    store = Store(tmp_path)
    policy = Policy(real_data)
    store.attach(policy, 2)
    party = (SimpleNamespace(level=15, egg=False, hp=0, moves=(TACKLE,)),)
    policy.goal = SimpleNamespace(key='zephyr', map_name='VIOLET_GYM')
    policy.note_boss_loss(SimpleNamespace(map=real_data.map_ids['VIOLET_GYM'], party=party))
    # The reload builds a new policy, which reads the loss back from the adventure's store.
    reloaded = Policy(real_data)
    store.attach(reloaded, 2)
    assert boss_bar(reloaded, 'zephyr') == 17
    # The Elite Four and Lance share one bar, and a loss inside the League counts in any room.
    reloaded.goal = SimpleNamespace(key='league_karen', map_name='KARENS_ROOM')
    reloaded.note_boss_loss(SimpleNamespace(map=real_data.map_ids['LANCES_ROOM'], party=(
        SimpleNamespace(level=47, egg=False, hp=0, moves=(TACKLE,)),)))
    assert boss_bar(reloaded, 'league_will') == boss_bar(reloaded, 'league_lance') == 49
    store.close()


def test_a_stall_reload_inside_a_boss_battle_counts_as_a_loss_and_the_team_trains(real_data, tmp_path):
    # Gold at Azalea Gym ran out of attacks with no one fainted, so the guard reloaded a battle that
    # only ran long. Without a loss noted the reload went straight back into the same fight.
    from pokesim.gen2.emulator import Emulator
    from pokesim.gen2.policy import Policy
    from pokesim.store import Store
    store = Store(tmp_path)
    policy = Policy(real_data)
    store.attach(policy, 2)
    policy.goal = SimpleNamespace(key='zephyr', map_name='VIOLET_GYM')
    party = (SimpleNamespace(level=15, egg=False, hp=10, moves=(TACKLE,)),)
    battle = SimpleNamespace(map=real_data.map_ids['VIOLET_GYM'], map_name='Violet Gym', valid=True, started=True,
                             in_battle=2, trainer_class=27, party=party, frame=1000, badges=0, event=lambda name: True)
    loaded = []
    saves = SimpleNamespace(autosaves=lambda: [Path('auto-v1-1.state')], state_path=lambda name: None,
                            checkpoint_metadata=lambda path: {'frame': 1, 'settled': True})
    emu = SimpleNamespace(supervisor=Supervisor(), snapshot=battle, store=saves, frame=100000, reloads=0, last_reload=0,
                          play_clock=PlayClock(), adventure_seed=7, policy=policy, _behind_barrier=lambda metadata: False, _load_state_file=loaded.append,
                          _tick=lambda frames: None, _reset_watch=lambda: None, _event=lambda event, snapshot: None,
                          _state_bytes=lambda: b'', _clock_reading=lambda: None)
    Emulator._unstick(emu, 100000, 'battle never ended')
    assert loaded and boss_bar(policy, 'zephyr') == 17
    # The reload builds a new policy from the store, and its next goal trains before Falkner.
    reloaded = Policy(real_data)
    store.attach(reloaded, 2)
    outside = SimpleNamespace(map=real_data.map_ids['VIOLET_CITY'], x=1, y=8, frame=1000, badges=0, party=party,
                              event=lambda name: True)
    goal = reloaded.boss_training(outside, policy.goal)
    assert goal.key == 'collection_train' and goal.map_name == 'ROUTE_31'
    # A stall in a battle with a trainer outside the boss's room is no loss.
    other = Policy(real_data)
    other.goal = policy.goal
    emu.policy, emu.snapshot = other, SimpleNamespace(**{**vars(battle), 'map': real_data.map_ids['ROUTE_32']})
    Emulator._unstick(emu, 100000, 'battle never ended')
    assert boss_bar(other, 'zephyr') == 14
    store.close()


def test_a_stall_reload_in_the_burned_tower_rival_battle_counts_against_the_goal_under_way(real_data):
    # Crystal at Burned Tower: Quilava fainted and a Togepi with only Growl and Charm was left against
    # the rival. The tower is no gym, so the trainer, not the room, names the boss.
    from pokesim.gen2.emulator import Emulator
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(real_data)
    goal = Goal('burned_tower', 'Explore the Burned Tower', 'BURNED_TOWER_1F', 11, 9)
    policy.goal = goal
    party = (SimpleNamespace(level=28, egg=False, hp=0, moves=(TACKLE,)),
             SimpleNamespace(level=5, egg=False, hp=20, moves=(GROWL,)))
    rival = SimpleNamespace(map=real_data.map_ids['BURNED_TOWER_1F'], map_name='Burned Tower', valid=True,
                            started=True, in_battle=2, trainer_class=9, enemy_level=22, party=party, frame=1000,
                            badges=7, event=lambda name: True)
    saves = SimpleNamespace(autosaves=lambda: [Path('auto-v1-1.state')], state_path=lambda name: None,
                            checkpoint_metadata=lambda path: {'frame': 1, 'settled': True})
    emu = SimpleNamespace(supervisor=Supervisor(), snapshot=rival, store=saves, frame=100000, reloads=0, last_reload=0,
                          play_clock=PlayClock(), adventure_seed=7, policy=policy, _behind_barrier=lambda metadata: False, _load_state_file=lambda path: None,
                          _tick=lambda frames: None, _reset_watch=lambda: None, _event=lambda event, snapshot: None,
                          _state_bytes=lambda: b'', _clock_reading=lambda: None)
    Emulator._unstick(emu, 100000, 'battle never ended')
    assert policy.losses.levels() == {'burned_tower': 28} and policy.losses.aces() == {'burned_tower': 22}
    # Next the team trains on Route 37, before Morty, the next gym, until the best fighter is Lv 30.
    outside = SimpleNamespace(map=real_data.map_ids['ECRUTEAK_CITY'], x=23, y=28, frame=1000, badges=7, party=party,
                              event=lambda name: True)
    training = policy.boss_training(outside, goal)
    assert training.key == 'collection_train' and training.map_name == 'ROUTE_37'
    party[0].level = 30
    assert policy.boss_training(outside, goal) is None
    # A stall against a Youngster on the way is no loss.
    other = Policy(real_data)
    other.goal = goal
    emu.policy, emu.snapshot = other, SimpleNamespace(**{**vars(rival), 'map': real_data.map_ids['ROUTE_37'],
                                                         'trainer_class': 22})
    Emulator._unstick(emu, 100000, 'battle never ended')
    assert other.losses.levels() == {}


def _shiny_lead():
    return SimpleNamespace(species=155, nick='CYNDAQUIL', name='CYNDAQUIL', level=40, hp=120, max_hp=120, status=0,
                           egg=False, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0), stats=(120, 60, 60, 60, 60, 60),
                           item=0, box=None, trainer_id=1, dvs=(10, 10, 10, 10),
                           experience=60000, stat_exp=(0, 0, 0, 0, 0), position=0)


@pytest.mark.parametrize('can_catch,balls,why', [
    (False, (('POKE_BALL', 5),), 'no storage space'),
    (True, (), 'no balls'),
    (True, (('MASTER_BALL', 1),), 'only the Master Ball, kept for a legendary'),
])
def test_an_uncatchable_shiny_is_run_from_not_knocked_out(real_data, can_catch, balls, why):
    """Red, Blue and Yellow run from a shiny they cannot catch. Gold, Silver and Crystal used to attack it."""
    from pokesim.gen2.policy import Policy
    policy = started(Policy(real_data))
    policy.needed_move = lambda snapshot: 0
    policy.remedy = lambda *args, **kwargs: False
    snapshot = shiny_battle(real_data, 130, balls=balls)
    # Lugia is still to catch, so the Master Ball stays reserved for it.
    snapshot.can_catch, snapshot.party = can_catch, (_shiny_lead(),)
    bytes_ = {}
    mem = SimpleNamespace(byte=lambda name: bytes_.get(name, 0), word=lambda name: 0, read=lambda name, size: bytes(size))
    assert fight(policy, snapshot, mem).button == ('Flee',)
    assert policy.shiny_missed == why
    # A Mean Look or a wrap forbids running, so the turn is fought instead.
    bytes_['wEnemySubStatus5'] = 128
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    # A plain opponent is fought as before, and no notice is due.
    bytes_.clear()
    snapshot.enemy_shiny = False
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    assert policy.shiny_missed is None


def test_a_catchable_shiny_and_a_contest_shiny_are_not_run_from(real_data):
    from pokesim.gen2.policy import Policy
    policy = started(Policy(real_data))
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    snapshot = shiny_battle(real_data, 130)
    snapshot.party = (_shiny_lead(),)
    mem = SimpleNamespace(byte=lambda name: 0, word=lambda name: 0, read=lambda name, size: bytes(size))
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['POKE_BALL'])
    assert policy.shiny_missed is None
    # Park Balls never sit in the ball pocket: the contest has its own rules and is not run from here.
    snapshot.pockets, snapshot.bug_contest = {'balls': []}, True
    assert fight(policy, snapshot, mem).button != ('Flee',)
    assert policy.shiny_missed is None


def test_a_missed_shiny_is_reported_once_per_battle_like_red_blue_and_yellow(real_data):
    from unittest.mock import Mock
    from pokesim.events import LOW
    from pokesim.gen2.emulator import Emulator
    emu = Emulator.__new__(Emulator)
    emu.data, emu.policy, emu._event = real_data, SimpleNamespace(shiny_missed='no balls'), Mock()
    snapshot = SimpleNamespace(in_battle=1, enemy_shiny=True, enemy_species=130, frame=100, enemy_hp=40,
                               battle_type=0, bug_contest=False, all_fainted=False, pockets={})

    def out(frame):
        return SimpleNamespace(in_battle=0, enemy_shiny=False, enemy_species=0, frame=frame)

    # A notice needs a watch that saw its battle begin, from a decision out of battle.
    assert not emu._report_missed_shiny(out(40))
    for _ in range(3):
        assert emu._report_missed_shiny(snapshot)
    emu._event.assert_called_once()
    event = emu._event.call_args[0][0]
    assert (event.type, event.priority) == ('shiny_missed', LOW)
    assert event.title == f"Shiny {real_data.species[130]['name']} could not be caught: no balls"
    # The battle ends, and the next uncatchable shiny gets its own notice.
    assert not emu._report_missed_shiny(out(200))
    emu.policy.shiny_missed = 'no storage space'
    assert emu._report_missed_shiny(SimpleNamespace(**{**vars(snapshot), 'frame': 300}))
    assert emu._event.call_args[0][0].title.endswith('could not be caught: no storage space')
    assert emu._event.call_count == 2
    # A shiny the policy can catch is never reported.
    emu._report_missed_shiny(out(400))
    emu.policy.shiny_missed = None
    assert not emu._report_missed_shiny(SimpleNamespace(**{**vars(snapshot), 'frame': 500}))
    assert emu._event.call_count == 2


def test_postgame_searches_flee_plain_battles_and_catch_their_species(real_data):
    """A shiny session walks a hunt goal, so the battle stance runs from ordinary wild battles to
    meet the next one sooner. A better-DV hunt catches every copy of its species, owned or not."""
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.planning.stance import HUNT
    policy = started(Policy(real_data))
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    snapshot = shiny_battle(real_data, 19, shiny=False)
    snapshot.party = (_shiny_lead(),)
    bytes_ = {}
    mem = SimpleNamespace(byte=lambda name: bytes_.get(name, 0), word=lambda name: 0, read=lambda name, size: bytes(size))
    session = {'kind': 'shiny', 'row': {'map': snapshot.map, 'method': 'grass', 'time': 'any', 'species': None},
               'started': 0, 'shinies': 0}
    policy.collection['postgame'] = {'activity': session, 'searches': {}, 'shiny_maps': []}
    # The session alone no longer runs: the goal under way decides.
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    policy.goal = Goal('postgame_hunt', 'Look for shiny Pokémon in Route 36', 'ROUTE_36', 5, 5, kind=HUNT)
    assert fight(policy, snapshot, mem).button == ('Flee',) and policy.shiny_missed is None
    # A trap that forbids running leaves the turn to be fought.
    bytes_['wEnemySubStatus5'] = 128
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    bytes_.clear()
    # A shiny met deep into a search still gets its capture attempt.
    session['encounters'] = 100
    snapshot.enemy_shiny = True
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['POKE_BALL'])
    snapshot.enemy_shiny = False
    policy.collection['postgame']['activity'] = {'kind': 'quality', 'species': 19, 'row': session['row'],
                                                 'started': 0, 'seen': [], 'caught': 0}
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['POKE_BALL'])


def test_the_walk_to_olivine_for_the_battle_tower_flees_plain_wild_battles(real_data):
    """A Crystal run spent over a third of its frames walking Victory Road to Olivine. Its Shuckle lead
    dragged each wild battle out, then the run went back to Indigo to heal and walked in again."""
    from pokesim.gen2.policy import Goal, Policy
    policy = started(Policy(real_data))
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    snapshot = shiny_battle(real_data, 19, shiny=False)
    snapshot.map, snapshot.party = real_data.map_ids['VICTORY_ROAD'], (_shiny_lead(),)
    bytes_ = {}
    mem = SimpleNamespace(byte=lambda name: bytes_.get(name, 0), word=lambda name: 0, read=lambda name, size: bytes(size))
    from pokesim.planning.stance import TRAVEL
    policy.goal = Goal('heal', 'Restore the team at a Pokémon Center', 'INDIGO_PLATEAU_POKECENTER_1F', 5, 6)
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    # The goal's kind decides, never its key.
    policy.goal = Goal('tower_travel', 'Travel to Olivine before preparing the Tower team', 'OLIVINE_POKECENTER_1F', 5, 6)
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    policy.goal = Goal('tower_travel', 'Travel to Olivine before preparing the Tower team', 'OLIVINE_POKECENTER_1F', 5, 6,
                       kind=TRAVEL)
    assert fight(policy, snapshot, mem).button == ('Flee',)
    policy.fleeing = False
    # A trap that forbids running leaves the turn to be fought.
    bytes_['wEnemySubStatus5'] = 128
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    bytes_.clear()
    # A species the run still wants, or a shiny, is caught on the way.
    snapshot.owned = set()
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['POKE_BALL'])
    snapshot.owned, snapshot.enemy_shiny = {19}, True
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['POKE_BALL'])


def _stance_battle(real_data):
    from pokesim.gen2.policy import Policy
    policy = started(Policy(real_data))
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    snapshot = shiny_battle(real_data, 19, shiny=False)
    snapshot.party = (_shiny_lead(),)
    bytes_ = {}
    mem = SimpleNamespace(byte=lambda name: bytes_.get(name, 0), word=lambda name: 0, read=lambda name, size: bytes(size))
    return policy, snapshot, mem, bytes_


@pytest.mark.parametrize('kind,button', [('story', ('Attack', 0)), ('travel', ('Flee',)),
                                         ('train', ('Attack', 0)), ('hunt', ('Flee',))])
def test_each_goal_kind_meets_a_plain_wild_battle_its_own_way(real_data, kind, button):
    """Travel and hunts run, training and the story fight while the party has HP and PP to spare."""
    from pokesim.gen2.policy import Goal
    policy, snapshot, mem, _ = _stance_battle(real_data)
    policy.goal = Goal('goal', 'A goal', 'ROUTE_37', 5, 5, kind=kind)
    assert fight(policy, snapshot, mem).button == button


def test_a_goal_whose_hp_or_pp_is_spent_runs_before_it_reaches_its_destination(real_data):
    """A walk under the heal line, or out of attack PP, runs from wild battles on its way to heal."""
    from pokesim.gen2.policy import Goal
    policy, snapshot, mem, _ = _stance_battle(real_data)
    policy.goal = Goal('heal', 'Restore the team at a Pokémon Center', 'ROUTE_36', 5, 5)
    snapshot.party = (SimpleNamespace(**{**vars(_shiny_lead()), 'hp': 72}),)
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    snapshot.party = (SimpleNamespace(**{**vars(_shiny_lead()), 'hp': 71}),)
    assert fight(policy, snapshot, mem).button == ('Flee',)
    policy.fleeing = False
    snapshot.party = (SimpleNamespace(**{**vars(_shiny_lead()), 'pp': (0, 0, 0, 0)}),)
    assert fight(policy, snapshot, mem).button == ('Flee',)
    policy.fleeing = False
    # Training spends HP and PP on purpose, so it fights until the heal walk takes over.
    policy.goal = Goal('collection_train', 'Train', 'ROUTE_36', 5, 5, kind='train')
    assert fight(policy, snapshot, mem).button == ('Attack', 0)


def test_a_spent_party_fights_the_transmitter_electrode_it_talked_to(real_data):
    """The state a Gold run stalled in: Team Rocket Base B2F, the story goal on the third Electrode, the
    party under the heal line. It ran from each Electrode and talked to it again for 300 game minutes,
    since a run leaves the Electrode in place and the game keeps the player in the room."""
    from pokesim.gen2.policy import Goal
    policy, snapshot, mem, bytes_ = _stance_battle(real_data)
    snapshot.map, snapshot.enemy_species, snapshot.owned = real_data.map_ids['TEAM_ROCKET_BASE_B2F'], 101, {101}
    snapshot.party = (SimpleNamespace(**{**vars(_shiny_lead()), 'hp': 40}),)
    policy.goal = Goal('electrode_3', 'Stop the radio transmitter', 'TEAM_ROCKET_BASE_B2F', 5, 13)
    bytes_['wBattleScriptFlags'] = 0x80
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    # A plain wild battle on a spent walk still runs.
    bytes_.clear()
    assert fight(policy, snapshot, mem).button == ('Flee',)


def test_a_hunt_runs_twice_then_fights_a_battle_it_cannot_escape(real_data):
    """Two failed run attempts in one battle and it is fought out. The next battle runs again."""
    from pokesim.gen2.policy import Goal
    from pokesim.planning.stance import HUNT
    policy, snapshot, mem, _ = _stance_battle(real_data)
    policy.goal = Goal('collection_hunt', 'Look for MON in Route 36', 'ROUTE_36', 5, 5, kind=HUNT)
    assert fight(policy, snapshot, mem).button == ('Flee',)
    policy.menu = None
    assert fight(policy, snapshot, mem).button == ('Flee',)
    policy.menu = None
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    assert (policy.flee_tries, policy.flees) == (2, {'attempts': 2, 'failures': 2})


def test_a_shiny_the_run_cannot_catch_is_run_from_whatever_the_goal(real_data):
    from pokesim.gen2.policy import Goal
    from pokesim.planning.stance import TRAIN
    policy, snapshot, mem, _ = _stance_battle(real_data)
    snapshot.enemy_shiny, snapshot.pockets = True, {'balls': []}
    policy.goal = Goal('collection_train', 'Train', 'ROUTE_36', 5, 5, kind=TRAIN)
    assert fight(policy, snapshot, mem).button == ('Flee',) and policy.shiny_missed == 'no balls'


def test_every_hunt_goal_is_a_hunt_and_the_old_flee_rules_are_gone():
    """The hunt scope lives in collection.hunt alone, and no goal key or session decides a flee."""
    import inspect
    from pokesim.gen2 import collection, policy
    assert 'kind=HUNT' in inspect.getsource(collection.hunt)
    source = inspect.getsource(policy.Policy.battle) + inspect.getsource(policy.Policy.stance_flee)
    assert "'tower_travel'" not in source and 'shiny_session' not in source
