"""Ice sliding, the region graph on ice maps and the attempt recorded when no route exists."""
import os
from types import SimpleNamespace

import pytest

from pokecore.gen2 import maps as ice
from pokecore.gen2 import memory_map as ice_memory
from pokesim.gen2.data import GameData
from pokesim.gen2.navigation import Navigator
from pokesim.gen2.policy import Policy
from tools.check_gen2_ice import reachable

ICE, DOOR, WALL, FLOOR = 0x23, 0x72, 0x07, 0x00
ROOM, HALL = 1, 2


def synthetic():
    """An open ice room where the door at (3, 2) can only be reached when something stops a slide above it."""
    permissions = [0] * 256
    permissions[WALL] = 7
    room = [ICE] * 48
    room[0 * 8 + 7] = DOOR
    room[2 * 8 + 3] = DOOR
    hall = [FLOOR] * 16
    hall[0] = DOOR
    maps = {
        ROOM: dict(constant='TEST_ICE_ROOM', width=8, height=6, collision=room, objects=[], connections=[],
                   warps=[dict(x=7, y=0, map=HALL, warp=1), dict(x=3, y=2, map=HALL, warp=1)]),
        HALL: dict(constant='TEST_HALL', width=4, height=4, collision=hall, objects=[], connections=[],
                   warps=[dict(x=0, y=0, map=ROOM, warp=1)]),
    }
    return SimpleNamespace(maps=maps, permissions=permissions, events={}, items={}, map_ids={'TEST_ICE_ROOM': ROOM})


def snapshot(x, y, mid=ROOM):
    return SimpleNamespace(map=mid, x=x, y=y, badges=0, party=[], objects=(), frame=0, in_battle=False,
                           event=lambda name: False)


def test_the_region_graph_knows_an_unreachable_door_until_a_stopper_appears():
    data = synthetic()
    navigator = Navigator(data)
    start = snapshot(7, 0)
    assert navigator.regions.route(start, ROOM, [(3, 2)]) is None
    navigator.regions.observe_solids(ROOM, {(2, 0)})
    assert navigator.regions.route(start, ROOM, [(3, 2)]) is not None
    navigator.regions.observe_solids(ROOM, set())
    assert navigator.regions.route(start, ROOM, [(3, 2)]) is None


def test_the_step_planner_slides_the_way_the_game_does():
    navigator = Navigator(synthetic())
    navigator.regions.observe_solids(ROOM, {(2, 0)})
    assert navigator.local(snapshot(7, 0), [(3, 2)]) == ['left', 'down']
    navigator.regions.observe_solids(ROOM, set())
    assert navigator.local(snapshot(7, 0), [(3, 2)]) is None


def test_passing_over_a_target_does_not_stop_the_slide():
    navigator = Navigator(synthetic())
    # (4, 0) lies on the way along the top row. A slide cannot end there without a stopper.
    assert navigator.local(snapshot(7, 0), [(4, 0)]) is None


def test_a_warp_event_on_plain_ice_is_not_a_wall():
    data = synthetic()
    data.maps[ROOM]['warps'].append(dict(x=4, y=0, map=HALL, warp=1))
    navigator = Navigator(data)
    assert navigator.local(snapshot(7, 0), [(0, 0)]) == ['left']


def test_the_offline_check_matches_the_region_graph():
    data = synthetic()
    assert (3, 2) not in reachable(data, ROOM, (7, 0))
    assert (3, 2) in reachable(data, ROOM, (7, 0), {(2, 0)})


def test_exploring_leaves_by_the_way_out_the_region_graph_offers():
    navigator = Navigator(synthetic())
    assert navigator.explore(snapshot(0, 0)) == ['right']


def test_exploring_a_pocket_with_no_exit_offers_no_move():
    pocket = synthetic()
    pocket.maps[ROOM]['warps'] = [dict(x=3, y=2, map=HALL, warp=1)]
    assert Navigator(pocket).explore(snapshot(0, 0)) is None


def test_a_policy_with_no_route_records_the_attempt_without_a_reload():
    pocket = synthetic()
    pocket.maps[ROOM]['warps'] = [dict(x=3, y=2, map=HALL, warp=1)]
    pocket.map_ids['TEST_HALL'] = HALL
    policy = Policy.__new__(Policy)
    policy.data = pocket
    policy.nav, policy.stranded, policy.unreachable_waits = Navigator(pocket), 0, 0
    policy.collection, policy.decisions, policy.failure = {}, 0, None
    policy.monitor_tables, policy.clock, policy.completed = {}, 0, {}
    policy.goal = SimpleNamespace(key='far_door', label='Reach the far door', map_name='TEST_HALL', x=0, y=0)
    where = SimpleNamespace(**vars(snapshot(0, 0)), map_name='Test Ice Room')
    # The ice pocket has no way out, so the first turn with no route records the attempt.
    assert policy.stranded_action(where, None, False).button is None
    assert policy.no_route_waiting(policy.goal) and policy.take_failure() is None and policy.stranded == 0


TURNING = ice_memory.symbols('silver')['wPlayerTurningDirection']


class Wram:
    """Work RAM holding the bytes a test sets, zero elsewhere."""

    def __init__(self, values):
        self.values = values

    def __getitem__(self, key):
        bank, span = key
        return bytes(self.values.get((bank, address), 0) for address in range(span.start, span.stop))


@pytest.mark.parametrize('tile, turning, button', [
    (ICE, 0x83, None), (ICE, 0x82, None),
    # A slide that stopped, a step on plain floor and the game's $f0 are no slide.
    (ICE, 0, 'left'), (FLOOR, 0x83, 'left'), (ICE, 0xF0, 'left'),
], ids=['sliding_right', 'sliding_left', 'stopped', 'floor', 'f0'])
def test_a_walk_waits_out_a_slide(tile, turning, button):
    """The game holds the d-pad to a slide's direction until the player stops (CheckStandingOnIce). In Silver's
    Ice Path B2F a left press read mid-slide, a tile before a ball, outlasted the stop there and slid the
    player back across the row, about 180,000 frames over."""
    from pokesim.gen2.policy.navigation import NavigationPart
    from pokesim.runtime.policy import Action
    grid = [tile] * 48
    host = object.__new__(NavigationPart)
    host.data = SimpleNamespace(maps={ROOM: dict(width=8, height=6, collision=grid, warps=[])}, game='silver',
                                items={})
    host.nav = SimpleNamespace(collision=lambda snapshot, memory: grid, issued=lambda *args: None, blocked={})
    host.interaction = None
    memory = Wram({TURNING: turning})
    at = SimpleNamespace(**vars(snapshot(6, 4)), items=[])
    assert host.walk(at, memory, ['left']) == (Action(None, 0, 8) if button is None else Action(button, 16, 16))


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real(request):
    cartridges, directory = os.environ.get('GEN2_CARTRIDGE_DIR'), os.environ.get('GEN2_DATA_DIR')
    if not cartridges or not directory:
        pytest.skip('Set GEN2_CARTRIDGE_DIR and GEN2_DATA_DIR to local Gen II files')
    return GameData.load(directory, request.param)


def test_every_ice_map_can_be_crossed_once_its_puzzle_is_solved(real):
    """The Ice Path's far exits are only reachable when the boulders sit on the lower floor."""
    ids = {entry['constant']: mid for mid, entry in real.maps.items()}
    mahogany, blackthorn = ids['ICE_PATH_B2F_MAHOGANY_SIDE'], ids['ICE_PATH_B2F_BLACKTHORN_SIDE']
    entry = real.maps[mahogany]
    landing, exit_door = (17, 1), (9, 11)
    boulders = {(obj['x'], obj['y']) for obj in entry['objects'] if obj['sprite'] == 'SPRITE_BOULDER'}
    assert exit_door not in reachable(real, mahogany, landing)
    assert exit_door in reachable(real, mahogany, landing, boulders)
    assert real.maps[blackthorn]['warps']


def test_the_pocket_beside_the_ice_path_exit_routes_back_out(real):
    ids = {entry['constant']: mid for mid, entry in real.maps.items()}
    mahogany, upper = ids['ICE_PATH_B2F_MAHOGANY_SIDE'], ids['ICE_PATH_B1F']
    navigator = Navigator(real)
    navigator.regions.observe_solids(mahogany, set())
    route = navigator.regions.route(snapshot(17, 1, mahogany), upper, [(17, 3)])
    assert route is not None
