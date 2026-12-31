"""Which presses lead through a door. In most buildings only one that faces off the map does (Navigator._directed_warp)."""
import pytest

from pokesim.policies.navigation import ARRIVAL_WARP_TILES, DIRS, Navigator
from pokesim.strategy_data import MAPS, WORLD

AGATHA, LANCE = MAPS['AGATHAS_ROOM'], MAPS['LANCES_ROOM']


def leads(nav, pos, target):
    return [direction for direction, q in nav.neighbors(pos, 0) if q[0] == target]


@pytest.mark.parametrize('x', [4, 5])
def test_agathas_doorway_leads_on_only_by_facing_off_the_map(x):
    nav = Navigator()
    assert leads(nav, (AGATHA, x, 0), LANCE) == ['up']
    # A step from one half of the doorway to the other stays in the room.
    other = 9 - x
    assert ('right' if x == 4 else 'left', (AGATHA, other, 0)) in nav.neighbors((AGATHA, x, 0), 0)


@pytest.mark.parametrize('x', [4, 5])
def test_the_walk_from_agatha_to_lance_presses_no_wrong_way(x):
    nav = Navigator()
    goals = [q for square in (4, 5) for d, q in nav.neighbors((AGATHA, square, 0), 0) if q[0] == LANCE]
    pos, pressed = (AGATHA, x, 2), []
    while pos[0] == AGATHA and len(pressed) < 6:
        pressed.append(nav.route(pos, goals, 0))
        # The cartridge leaves this doorway only by a press up, any other one there meets a wall.
        pos = (LANCE, 0, 0) if pos[2] == 0 and pressed[-1] == 'up' else dict(nav.neighbors(pos, 0))[pressed[-1]]
    assert pos[0] == LANCE and len([d for d in pressed if d != 'up']) <= 1


def test_a_door_square_the_player_stands_on_leads_nowhere_by_a_wall_beside_it():
    nav = Navigator()
    town, inside = MAPS['CINNABAR_ISLAND'], MAPS['POKEMON_MANSION_1F']
    assert leads(nav, (town, 6, 4), inside) == ['up']
    # On the door only the wall tile the cartridge lists as a carpet for that facing counts, here the one on the left.
    assert leads(nav, (town, 6, 3), inside) == ['left']


def test_every_door_tile_warps_a_step_from_any_side_and_no_door_lost_its_way_in():
    nav = Navigator()
    for m, world in WORLD.items():
        for warp in world['warps']:
            goal = nav._warp(m, warp)
            under = nav._tile(world, *warp[:2])
            if goal and under in ARRIVAL_WARP_TILES.get(world['tileset'], ()):
                assert all(nav._directed_warp(m, warp, direction) for direction in DIRS)


def test_a_late_reading_at_a_door_is_neither_learned_nor_kept():
    nav = Navigator()
    door = AGATHA, 4, 0
    nav.observe(door, 0)
    nav.issued(door, 'left', 0)
    nav.observe((LANCE, 21, 16), 24)
    assert not nav.edges
    nav.load_state_dict({'visits': [], 'edges': [[list(door), 'left', [LANCE, 21, 16]], [list(door), 'up', [LANCE, 19, 16]]]})
    assert nav.edges == {door: {'up': (LANCE, 19, 16)}}


def test_a_fall_through_a_hole_is_still_learned():
    nav = Navigator()
    top, below = MAPS['VICTORY_ROAD_3F'], MAPS['VICTORY_ROAD_2F']
    nav.observe((top, 23, 15), 0)
    nav.issued((top, 23, 15), 'down', 0)
    nav.observe((below, 22, 16), 24)
    assert nav.edges == {(top, 23, 15): {'down': (below, 22, 16)}}
