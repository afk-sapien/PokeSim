"""A shown object stands on its tile, whatever its sprite, and a hidden or collected one does not.

A route walks round a shown item ball where it can. Where the ball is the only way on, as the Rare Candy on
Pokémon Tower 6F is between the stairs up from 5F and the stairs to 7F, the walk picks it up, once per bag.
"""
from collections import deque

import pytest

from pokecore.gen1 import W_FACING
from pokesim.policies.menus import tap
from pokesim.policies.navigation import DATA, DIRS, FACING, MAPS, WORLD, Navigator
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.strategy_data import ITEMS
from test_collection import state
from test_events import snap
from test_yellow_start import run_yellow

TOWER = MAPS['POKEMON_TOWER_6F']
# The 6F Rare Candy ball sits in a one-tile corridor, the only way from the stairs up to the stairs on.
BALL = (TOWER, 6, 8)
ABOVE, BELOW = (TOWER, 6, 7), (TOWER, 6, 9)
# The 5F stairs arrive here.
STAIRS = (TOWER, 18, 9)


def hidden(*objects):
    flags = bytearray(32)
    for m, obj_id in objects:
        index = DATA['toggle_objects'].index([m, obj_id])
        flags[index // 8] |= 1 << (index % 8)
    return bytes(flags)


def steps_onto(nav, tile):
    m, x, y = tile
    return {dr for dr, (dx, dy) in DIRS.items() if (dr, tile) in nav.neighbors((m, x - dx, y - dy), 0)}


def story(m, flags):
    nav = Navigator()
    nav.update_story(snap(map=m, hidden_objects=flags))
    return nav


@pytest.mark.parametrize('name, sprite', [('POKEMON_TOWER_6F', 'SPRITE_POKE_BALL'), ('OAKS_LAB', 'SPRITE_BLUE'),
                                          ('OAKS_LAB', 'SPRITE_OAK')])
def test_an_object_blocks_while_shown_and_not_once_hidden(name, sprite):
    m = MAPS[name]
    obj_id, (x, y) = next((i, o[:2]) for i, o in enumerate(WORLD[m]['objects'])
                          if o[2] == sprite and o[3] == 'STAY' and [m, i] in DATA['toggle_objects'])
    assert steps_onto(story(m, bytes(32)), (m, x, y)) == set()
    assert steps_onto(story(m, hidden((m, obj_id))), (m, x, y))


ON_DOORS = '''
from pokesim.policies.navigation import MAPS, WORLD
names = {m: name for name, m in MAPS.items()}
found = sorted((names[m], o[0], o[1], o[2]) for m, world in WORLD.items() for o in world['objects']
               if (o[0], o[1]) in {(w[0], w[1]) for w in world['warps']})
# The rival walks down to the player from (36, 8) or (37, 8), the test below. Oak is only shown in the scene
# after the Champion falls, which walks the player on to the Hall of Fame and hides him. A new one needs the
# same look before Navigator may walk into its door.
assert found == [('CHAMPIONS_ROOM', 3, 7, 'SPRITE_OAK'), ('SS_ANNE_2F', 36, 4, 'SPRITE_BLUE')], found
'''


def test_the_people_who_stand_on_doors_are_the_two_a_script_moves():
    exec(ON_DOORS, {})


def test_the_people_who_stand_on_doors_are_the_same_in_yellow():
    run_yellow(ON_DOORS)


def test_a_person_standing_on_a_door_does_not_wall_it():
    # The S.S. Anne rival stays on the captain's door after he wins the fight there, and walks down for another
    # one when the player comes back. Counting him as a wall left no way to the captain, and Cut was never had.
    ship, captain = MAPS['SS_ANNE_2F'], MAPS['SS_ANNE_CAPTAINS_ROOM']
    nav = story(ship, bytes(32))
    inside = next(nav._warp(ship, w) for w in WORLD[ship]['warps'] if w[2] == captain)
    assert nav.route((ship, 36, 8), [inside], 0) == 'up'
    # His script starts on these two tiles, and there is no way to the door round them.
    doorstep, script = (ship, 36, 5), {(ship, 36, 8), (ship, 37, 8)}
    ways_in = [(ship, w[0], w[1]) for w in WORLD[ship]['warps'] if w[2] != captain]
    assert doorstep in reach(nav, ship, ways_in)
    assert doorstep not in reach(nav, ship, ways_in, script)


@pytest.mark.parametrize('moved, walled', [(True, True), (False, False)])
def test_a_boulder_pushed_onto_a_ladder_is_a_wall(moved, walled):
    m = MAPS['SEAFOAM_ISLANDS_1F']
    ladder = (25, 3)
    assert ladder in {tuple(w[:2]) for w in WORLD[m]['warps']}
    places = [tuple(o[:2]) for o in WORLD[m]['objects']]
    assert ladder not in places
    nav = story(m, bytes(32))
    nav.live_map, nav.live_positions = m, [ladder, *places[1:]] if moved else places
    steps = {direction for direction, *_ in nav.neighbors((m, 26, 3), 0)}
    assert ('left' not in steps) is walled


def test_a_route_walks_round_a_shown_ball_where_it_can():
    # The Mt. Moon 1F Rare Candy ball stands in open floor.
    m = MAPS['MT_MOON_1F']
    x, y = next(o[:2] for o in WORLD[m]['objects'] if o[4] == 'TEXT_MTMOON1F_RARE_CANDY')
    left, right = (m, x - 1, y), (m, x + 1, y)
    nav = story(m, bytes(32))
    assert nav.route(left, [right], 0) is not None
    assert (m, x, y) not in {target for _, _, target in nav.path}
    assert nav.ball_route(left, [right], 0, lambda tile, obj: True) is None


def test_the_only_way_on_is_through_the_ball_until_it_is_picked_up():
    nav = story(TOWER, bytes(32))
    assert nav.route(ABOVE, [BELOW], 0) is None
    everything = lambda tile, obj: True
    assert nav.ball_route(ABOVE, [BELOW], 0, everything) == ('down', BALL)
    direction, ball = nav.ball_route(STAIRS, [BELOW], 0, everything)
    assert ball == BALL and direction in DIRS
    assert nav.ball_route(ABOVE, [BELOW], 0, lambda tile, obj: tile != BALL) is None
    collected = story(TOWER, hidden((TOWER, 3)))
    assert collected.route(ABOVE, [BELOW], 0) == 'down'
    assert [target for _, _, target in collected.path] == [BALL, BELOW]


def full_bag(*extra):
    """A bag with all 20 entries taken: ``extra`` and then other items, none a Rare Candy."""
    others = [i for name, i in sorted(ITEMS.items()) if name not in ('RARE_CANDY', 'NO_ITEM') and 0 < i < 0x53]
    taken = {item for item, _ in extra}
    return tuple(extra) + tuple((i, 1) for i in others if i not in taken)[:20 - len(extra)]


def walk(at=ABOVE, items=((ITEMS['POKE_BALL'], 10),), facing='down', policy=None):
    """The walk's move toward BELOW, from ``at`` with ``items`` in the bag, and its policy."""
    policy = policy or StrategicPolicy(42)
    s = state(map=TOWER, x=at[1], y=at[2], frame=1000, items=items, hidden_objects=bytes(32))
    policy.nav.update_story(s)
    mem = bytearray(65536)
    mem[W_FACING] = FACING[facing]
    goal = Goal('fuji', 'Rescue Mr. Fuji', 'Reach the top of the Tower', (BELOW,))
    return policy._ball_in_the_way(s, mem, goal), policy


def test_the_walk_faces_the_ball_then_presses_a_once():
    action, policy = walk(facing='left')
    assert action == tap('down', 4, 12) and not policy.ball_presses
    action, policy = walk(policy=policy)
    assert action == tap('a') and policy.mode == 'picking up a ball in the way'
    assert policy.ball_presses == {BALL: ((ITEMS['POKE_BALL'], 10),)}


def test_the_walk_from_the_stairs_heads_for_the_ball():
    action, policy = walk(at=STAIRS)
    assert action is not None and action != tap('a') and policy.mode == 'picking up a ball in the way'


def test_a_full_bag_presses_nothing_and_the_ball_opens_once_the_bag_has_room():
    bag = full_bag()
    assert len(bag) == 20
    action, policy = walk(items=bag)
    assert action is None and not policy.ball_presses
    # A Rare Candy already in the bag stacks, so a full bag still takes this ball.
    action, _ = walk(items=full_bag((ITEMS['RARE_CANDY'], 3)))
    assert action == tap('a')
    action, _ = walk(items=bag[:19])
    assert action == tap('a')


def test_a_ball_a_press_left_in_place_stays_shut_until_the_bag_changes():
    """The bag reads as having room, yet the press left the ball shown: no second press with that bag."""
    bag = ((ITEMS['POKE_BALL'], 10),)
    action, policy = walk(items=bag, policy=None)
    assert action == tap('a')
    action, policy = walk(items=bag, policy=policy)
    assert action is None
    action, policy = walk(items=((ITEMS['POKE_BALL'], 9),), policy=policy)
    assert action == tap('a')


def test_the_guided_walk_picks_up_the_ball_where_it_had_no_route():
    policy = StrategicPolicy(42)
    policy.goal = Goal('buy_tm', 'Buy a move', 'Reach the shop', (BELOW,))
    where = state(map=TOWER, x=ABOVE[1], y=ABOVE[2], frame=1000, hidden_objects=bytes(32))
    mem = bytearray(65536)
    mem[W_FACING] = FACING['down']
    action = policy._overworld(where, mem)
    assert policy.mode == 'picking up a ball in the way' and action == tap('a')


def reach(nav, m, starts, shut=()):
    seen = set(starts)
    queue = deque(starts)
    while queue:
        p = queue.popleft()
        for _, q in nav.neighbors(p, 0):
            if q[0] == m and q not in seen and q not in shut:
                seen.add(q)
                queue.append(q)
    return seen


def things(world, tiles, stay):
    """Each warp, object and sign the player can use from these tiles."""
    near = {(x + dx, y + dy) for x, y in tiles for dx, dy in DIRS.values()}
    return ({('warp', w[0], w[1]) for w in world['warps'] if (w[0], w[1]) in tiles | near}
            | {('object', x, y) for x, y in stay if (x, y) in near}
            | {('sign', b[0], b[1]) for b in world['backgrounds'] if (b[0], b[1]) in near})


@pytest.mark.parametrize('can_cut, can_surf', [(False, False), (True, True)])
def test_the_tower_ball_is_the_only_ball_oak_or_blue_that_joins_two_regions(can_cut, can_surf):
    """A region is what one entry reaches, a warp or a side with a connection. An object joins two when
    picking it up lets an entry reach a warp, object or sign it could not before. Only the 6F Rare Candy does,
    so it is the one place the walk has to pick up a ball (Navigator.ball_route)."""
    joining = []
    for m, world in WORLD.items():
        stay = {(o[0], o[1]) for o in world['objects'] if o[3] == 'STAY'}
        gates = [(o[0], o[1]) for o in world['objects']
                 if o[3] == 'STAY' and o[2] in ('SPRITE_POKE_BALL', 'SPRITE_OAK', 'SPRITE_BLUE')]
        if not gates:
            continue
        sides = {c[0] for c in world['connections']}
        edge = [(x, y) for y in range(world['height']) for x in range(world['width'])
                if ((x == 0 and 'west' in sides) or (x == world['width'] - 1 and 'east' in sides)
                    or (y == 0 and 'north' in sides) or (y == world['height'] - 1 and 'south' in sides))
                and world['tiles'][y][x] in world['passable']]
        starts = [(m, x, y) for x, y in [tuple(w[:2]) for w in world['warps']] + edge if (x, y) not in stay]

        def regions(cleared):
            nav = Navigator()
            nav.can_cut, nav.can_surf, nav.cleared_objects = can_cut, can_surf, cleared
            found = {}
            for start in starts:
                if start not in found:
                    tiles = reach(nav, m, [start])
                    found.update(dict.fromkeys(tiles, {p[1:] for p in tiles}))
            return found

        shut = regions(set())
        for x, y in gates:
            opened = regions({(m, x, y)})
            if any(things(world, opened[s], stay - {(x, y)}) - things(world, shut[s], stay) for s in starts):
                joining.append((m, x, y))
    assert joining == [BALL]
