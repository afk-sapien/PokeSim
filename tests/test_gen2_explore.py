"""A Gold, Silver or Crystal run also battles trainers it passed by and picks berries (gen2/explore.py)."""
import copy
from dataclasses import replace
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pokecore.gen2.scripts import COMMANDS, command
from pokesim.gen2 import explore
from pokesim.gen2.policy import Goal
from pokesim.runtime.supervision import Tables
from test_gen2_less_waiting import expedition, lead, snapshot

HOUR = 60 * 3600
TRAINERS = {'NEAR': 0x4000, 'FAR': 0x4010, 'GONE': 0x4020}
# What the tree gives.
BERRY = 173


class Rom:
    """The first bytes of each script, and the trees picked today."""

    def __init__(self, picked=0):
        self.picked = picked
        self.scripts = {0x4000: b'\x01\x00', 0x4010: b'\x02\x00', 0x4020: b'\x03\x00', 0x4030: bytes([command('gold', 'fruittree'), 10]),
                        0x5009: bytes([BERRY])}

    def __getitem__(self, place):
        return self.scripts[place[1].start]


@pytest.fixture
def world(monkeypatch):
    def person(script, kind='OBJECTTYPE_TRAINER', event='-1'):
        return {'script': script, 'kind': kind, 'event': event}
    maps = {1: {'constant': 'HERE', 'objects': [person('NearFruitTree', 'OBJECTTYPE_SCRIPT')]},
            2: {'constant': 'THERE', 'objects': [person('NEAR'), person('GONE', event='HIDDEN')]},
            3: {'constant': 'AWAY', 'objects': [person('FAR')]},
            4: {'constant': 'FAST_SHIP_B1F', 'objects': [person('NEAR')]}}
    data = SimpleNamespace(game='gold', maps=maps, events={'BEAT_NEAR': 1, 'BEAT_FAR': 2, 'BEAT_GONE': 3, 'HIDDEN': 4},
                           map_ids={entry['constant']: mid for mid, entry in maps.items()},
                           symbols={**{name: (3, place) for name, place in TRAINERS.items()}, 'NearFruitTree': (3, 0x4030),
                                    'FruitTreeItems': (3, 0x5000)})
    policy, state = expedition(data), snapshot([lead()])
    run = SimpleNamespace(policy=policy, state=state, set={'HIDDEN'}, blocked=set())
    state.event, state.pockets = run.set.__contains__, {'items': []}
    policy.nav = SimpleNamespace(walk=lambda snapshot, mid: None if mid in run.blocked else [0] * mid)
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 1, 1)
    policy.reachable_path = lambda *args: []
    run.today = 16
    run.mem = SimpleNamespace(memory=Rom(), byte=lambda name, place=0: (
        run.today if name == 'wDailyFlags1' else run.mem.memory.picked.to_bytes(4, 'little')[place]))
    run.go = lambda: explore.journey(policy, state, run.mem, Goal)
    return run


def test_the_nearest_berry_or_trainer_comes_first_and_stays_the_goal_until_it_is_done(world):
    assert world.go().map_name == 'HERE'
    world.mem.memory.picked = 1 << 9
    assert world.go().map_name == 'THERE'
    # Another one got nearer.
    world.mem.memory.picked = 0
    assert world.go().map_name == 'THERE'
    world.set.add('BEAT_NEAR')
    assert world.go().map_name == 'HERE'


def test_a_beaten_a_hidden_and_a_sailing_trainer_are_left_out(world):
    world.mem.memory.picked = 1 << 9
    world.set.update({'BEAT_NEAR', 'BEAT_FAR'})
    assert world.go() is None


def test_every_tree_is_ripe_again_the_next_day(world):
    world.mem.memory.picked = 1 << 9
    assert world.go().map_name == 'THERE'
    world.policy.collection['explore'], world.today = None, 0
    assert world.go().map_name == 'HERE'


def test_berries_leave_room_in_the_bag(world):
    world.state.pockets['items'] = [(item, 1) for item in range(explore.POCKET - explore.SPARE + 1)]
    assert world.go().map_name == 'THERE'


@pytest.mark.parametrize('held, place', [(1, 'HERE'), (98, 'HERE'), (99, 'THERE')])
def test_a_berry_of_a_kind_in_the_bag_needs_no_room(world, held, place):
    # The Items pocket of a Gold game held 18 or 19 of its 20 kinds for 40 hours, so no berry was ever picked.
    world.state.pockets['items'] = [(BERRY, held), *((item, 1) for item in range(1, explore.POCKET))]
    assert world.go().map_name == place


def test_a_place_with_no_way_there_is_passed_over(world):
    world.blocked.update({1, 2})
    assert world.go().map_name == 'AWAY'


def test_one_that_never_ends_stands_down_after_a_turn_of_game_time_and_for_about_a_day(world):
    policy = world.policy
    policy.monitor_tables, policy.clock = Tables(), 5000
    began, goal = policy.clock, world.go()
    while goal.map_name == 'HERE' and policy.clock < 2 * explore.TURN:
        policy.clock += 600
        goal = world.go()
    assert goal.map_name == 'THERE' and explore.TURN <= policy.clock - began <= explore.TURN + 1200
    policy.collection['explore'] = None
    policy.clock += 23 * HOUR
    assert world.go().map_name == 'THERE'
    policy.collection['explore'] = None
    policy.clock += HOUR
    assert world.go().map_name == 'HERE'


def cartridge(real_data):
    """The banked reads of the real cartridge."""
    rom = Path(os.environ.get('GEN2_CARTRIDGE_DIR', '')) / f'{real_data.game}.gbc'
    if not os.environ.get('GEN2_CARTRIDGE_DIR') or not rom.exists():
        pytest.skip('Set GEN2_CARTRIDGE_DIR to read a real cartridge')
    raw = rom.read_bytes()

    class Banks:
        def __getitem__(self, place):
            bank, part = place
            at = (bank - 1) * 0x4000
            return raw[at + part.start:at + part.stop]
    return Banks()


def test_every_cartridge_has_its_29_berry_trees(real_data):
    # Gold and Silver never picked a berry, since the command has another number in Crystal.
    trees = {tree: berry for *_, tree, berry in explore._people(real_data, cartridge(real_data)) if tree is not None}
    assert len(trees) == 29
    assert all(real_data.item_names[berry].lower().endswith(('apricorn', 'berry')) for berry in trees.values())
    # Violet City's tree, the ninth.
    assert trees[8] == real_data.items['PRZCUREBERRY']


def test_the_script_commands_have_the_numbers_of_the_cartridge(real_data):
    memory, (bank, table) = cartridge(real_data), real_data.symbols['ScriptCommandTable']
    for name in COMMANDS:
        at = table + 2 * command(real_data.game, name)
        assert int.from_bytes(memory[bank, at:at + 2], 'little') == real_data.symbols[f'Script_{name}'][1], name


def walker(real_data, items=(), start='CELADON_POKECENTER_1F'):
    """A policy, and a snapshot of a player whose lead knows Cut and Surf, with the maps as the items leave them."""
    from pokecore.gen2.maps import event_changes
    from pokesim.gen2.policy import Policy
    from test_gen2_field_cure import snapshot as standing
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    here = standing(real_data, start, [], status=0)
    here = replace(here, items=tuple((real_data.items[name], 1) for name in items), badges=0xFFFF,
                   party=(replace(here.party[0], moves=(57, 15)), *here.party[1:]))
    for mid, grid in event_changes(real_data, here).items():
        policy.nav.regions.observe(mid, grid)
    return policy, here


def way_to(real_data, policy, here, place, script):
    goal = policy.person(here, 'collection_explore', 'Battle', place, script)
    return goal, policy.reachable_path(here, real_data.map_ids[place], (goal.x, goal.y))


BIKERS = ['TrainerBikerRiley', 'TrainerBikerJoel', 'TrainerBikerGlenn', 'TrainerBikerCharles']


@pytest.mark.parametrize('script', BIKERS)
def test_a_trainer_of_cycling_road_is_met_by_bicycle_only_and_from_where_a_rider_stays(real_data, script):
    from pokecore.gen2.maps import DIRS
    policy, here = walker(real_data, ['BICYCLE'])
    goal, way = way_to(real_data, policy, here, 'ROUTE_17', script)
    assert way
    # The trainer, or water, is on the tile below.
    entry = real_data.maps[real_data.map_ids['ROUTE_17']]
    person = next(obj for obj in entry['objects'] if obj['script'] == script)
    below = goal.x + DIRS['down'][0], goal.y + DIRS['down'][1]
    assert below == (person['x'], person['y']) or entry['collision'][below[1] * entry['width'] + below[0]] == 0x29
    assert goal.face == ('down' if below == (person['x'], person['y']) else 'up')
    assert way_to(real_data, *walker(real_data), 'ROUTE_17', script)[1] is None


def test_a_swimmer_with_a_rock_below_is_met_from_another_side(real_data):
    policy, here = walker(real_data, start='OLIVINE_POKECENTER_1F')
    assert way_to(real_data, policy, here, 'ROUTE_41', 'TrainerSwimmerfDenise')[1]


def test_a_rider_leaves_cycling_road_at_both_ends_and_never_surfs_there(real_data):
    policy, here = walker(real_data, ['BICYCLE'], start='ROUTE_17')
    rider = replace(here, x=3, y=40)
    for place in ('CELADON_CITY', 'FUCHSIA_CITY'):
        assert policy.reachable_path(rider, real_data.map_ids[place], (20, 20)) or policy.nav.regions.route(
            rider, real_data.map_ids[place], [(x, y) for x in range(30) for y in range(20)], cut=True, surf=True)
    assert policy.nav.local(rider, [(5, 40)], surf=True) is None


def test_presses_on_cycling_road_leave_no_time_to_roll_back(real_data):
    policy, _ = walker(real_data)
    reads = SimpleNamespace(ui=SimpleNamespace(movement_state=1, facing='up'))
    policy.held_tiles = lambda *args: 0
    def press(place, button):
        action = policy._press(SimpleNamespace(map=real_data.map_ids[place]), None, [button], reads, 1)
        return action.hold, action.gap
    assert press('ROUTE_17', 'up') == (16, 0)
    # A longer press rides two tiles sideways, and a rider went past the way up for ever.
    assert press('ROUTE_17', 'left') == press('ROUTE_17', 'down') == (8, 0)
    assert press('ROUTE_18', 'up') == (8, 8) and press('ROUTE_18', 'left') == (16, 16)


def test_a_reload_keeps_the_time_one_trainer_took(world):
    policy = world.policy
    policy.monitor_tables, policy.clock = Tables(), 5000
    world.go()
    saved = copy.deepcopy(policy.collection)
    for _ in range(30 * 6):
        policy.clock += 600
        assert world.go().map_name == 'HERE'
    # The store keeps the monitor's tables and the clock, and the save takes the rest back.
    policy.collection, began = saved, policy.clock
    while world.go().map_name == 'HERE' and policy.clock - began < explore.TURN:
        policy.clock += 600
    assert policy.clock - began <= 8 * 3600
