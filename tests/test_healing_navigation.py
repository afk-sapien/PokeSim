"""Healing routes avoid disconnected observations and unnecessary dungeon puzzles."""
from dataclasses import replace
from unittest.mock import Mock

import pytest

from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import healing_goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.strategy_data import DATA, MAPS, WORLD
from test_events import snap
from test_strategy import mon


def test_unrelated_map_change_is_not_learned_as_a_walk():
    nav = Navigator()
    source = (MAPS['VICTORY_ROAD_2F'], 7, 11)
    target = (MAPS['LAVENDER_TOWN'], 3, 6)
    nav.issued(source, 'right', 0)
    nav.observe(target, 60)
    assert source not in nav.edges
    assert nav.attempt is None


def test_saved_disconnected_walk_is_removed_without_losing_real_steps():
    nav = Navigator()
    source = (MAPS['VICTORY_ROAD_2F'], 7, 11)
    target = (MAPS['LAVENDER_TOWN'], 3, 6)
    neighbor = (source[0], 6, 11)
    nav.load_state_dict({'edges': [[source, 'right', target], [source, 'left', neighbor]],
                         'visits': [[source, 12]]})
    assert nav.edges[source] == {'left': neighbor}
    assert nav.visits[source] == 12
    assert all(destination != target for _, destination in nav.neighbors(source, 0))


@pytest.mark.parametrize('source, direction, target', [
    ((MAPS['VICTORY_ROAD_2F'], 28, 8), 'right', (MAPS['ROUTE_23'], 14, 31)),
    ((MAPS['ROUTE_23'], 10, 0), 'up', (MAPS['INDIGO_PLATEAU'], 10, 17)),
    ((MAPS['POKEMON_MANSION_3F'], 16, 13), 'down', (MAPS['POKEMON_MANSION_1F'], 16, 14)),
    ((MAPS['VICTORY_ROAD_3F'], 23, 14), 'down', (MAPS['VICTORY_ROAD_2F'], 22, 16)),
])
def test_real_exits_connections_and_scripted_falls_remain_learned(source, direction, target):
    nav = Navigator()
    nav.issued(source, direction, 0)
    nav.observe(target, 60)
    assert nav.edges[source][direction] == target
    restored = Navigator()
    restored.load_state_dict(nav.state_dict())
    assert restored.edges[source][direction] == target


def test_healing_uses_reachable_victory_road_exit_before_resetting_puzzles(monkeypatch):
    policy = StrategicPolicy(7)
    state = snap(map=MAPS['VICTORY_ROAD_3F'], x=26, y=11, frame=1000,
                 badges=255, party=(mon(level=100, hp=10, moves=(57, 70, 33)),))
    policy.nav.update_story(state)
    policy.nav.live_map = state.map
    policy.nav.live_positions = [tuple(obj[:2]) for obj in WORLD[state.map]['objects']]
    monkeypatch.setattr(policy.boulders, 'route', Mock(
        side_effect=AssertionError('A reachable healing exit must precede puzzle work')))
    action = policy._overworld(state, bytearray(65536))[0]
    assert action.button in ('up', 'down', 'left', 'right')
    assert policy.goal.key == 'heal'
    assert policy.nav.path[-1][2] == (MAPS['INDIGO_PLATEAU_LOBBY'], 7, 7)


def test_healing_does_not_skip_current_puzzle_for_a_closed_remote_gate(monkeypatch):
    policy = StrategicPolicy(7)
    state = snap(map=MAPS['VICTORY_ROAD_3F'], x=23, y=7, frame=1000,
                 badges=255, party=(mon(level=100, hp=10, moves=(57, 70, 33)),))
    policy.nav.update_story(state)
    policy.nav.live_map = state.map
    policy.nav.live_positions = [tuple(obj[:2]) for obj in WORLD[state.map]['objects']]
    targets = healing_goal(state).targets
    assert policy.nav.route((state.map, state.x, state.y), targets, state.frame) is not None
    assert policy.nav.open_route(state, targets) is None
    puzzle = Mock(return_value='left')
    monkeypatch.setattr(policy.boulders, 'route', puzzle)
    memory = bytearray(65536)
    memory[0xD728] = 1
    assert policy._overworld(state, memory)[0].button == 'left'
    # Every loose boulder is planned against every open switch of the floor.
    assert puzzle.called


def test_open_route_rechecks_remote_switches_after_a_map_change():
    from dataclasses import replace
    from test_strategy import flags
    nav = Navigator()
    state = snap(map=MAPS['ROUTE_23'], x=9, y=93, frame=1000,
                 badges=255, party=(mon(moves=(57, 70, 33)),), event_flags=flags(
                     'EVENT_VICTORY_ROAD_1_BOULDER_ON_SWITCH',
                     'EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH1',
                     'EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH2',
                     'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH1',
                     'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2'))
    targets = ((MAPS['INDIGO_PLATEAU_LOBBY'], 7, 7),)
    assert nav.open_route(state, targets) is not None
    closed = replace(state, event_flags=flags())
    assert nav.open_route(closed, targets) is None


def test_route_23_takes_the_open_route_south_instead_of_a_closed_victory_road():
    # A Red postgame save walked into Victory Road 1F and straight back out for 90 minutes: from
    # Route 23 the Indigo Plateau looked nearer past unsolved switches, and inside only open gates count.
    policy = StrategicPolicy(7)
    state = snap(map=MAPS['ROUTE_23'], x=4, y=33, frame=1000,
                 badges=255, party=(mon(level=100, hp=10, moves=(57, 70, 33)),))
    targets = healing_goal(state).targets
    policy.nav.update_story(state)
    assert policy.nav.route((state.map, state.x, state.y), targets, state.frame) is not None
    assert policy.nav.path[-1][2][0] == MAPS['INDIGO_PLATEAU_LOBBY']
    policy.nav.path.clear()
    for _ in range(3):
        action = policy._overworld(state, bytearray(65536))[0]
        assert policy.goal.key == 'heal'
        assert action.button in ('up', 'down', 'left', 'right')
        assert policy.nav.path[-1][2][0] != MAPS['INDIGO_PLATEAU_LOBBY']
        assert all(q[0] not in (MAPS['VICTORY_ROAD_1F'], MAPS['VICTORY_ROAD_2F'], MAPS['VICTORY_ROAD_3F'])
                   for _, _, q in policy.nav.path)


def test_learned_walk_does_not_pass_through_a_boulder_that_moved_back():
    nav = Navigator()
    state = snap(map=MAPS['VICTORY_ROAD_2F'], x=22, y=16)
    nav.update_story(state)
    nav.live_map = state.map
    nav.live_positions = [tuple(obj[:2]) for obj in WORLD[state.map]['objects']]
    rock = next(i for i, obj in enumerate(WORLD[state.map]['objects'])
                if obj[4].endswith('BOULDER3'))
    nav.live_positions[rock] = (23, 16)
    source, target = (state.map, 22, 16), (state.map, 23, 16)
    nav.edges[source] = {'right': target}
    assert ('right', target) not in nav.neighbors(source, state.frame)
    assert nav.route(source, (target,), state.frame) is None
    nav.live_positions[rock] = (22, 15)
    assert ('right', target) in nav.neighbors(source, state.frame)
    assert nav.route(source, (target,), state.frame) == 'right'


def test_a_nurse_on_open_floor_is_approached_directly_and_a_center_nurse_across_her_counter():
    from pokesim.policies.progression import healing_goal
    from pokesim.strategy_data import MAPS, WORLD
    from test_events import snap
    silph = MAPS['SILPH_CO_9F']
    nurse = next(o for o in WORLD[silph]['objects'] if o[2] == 'SPRITE_NURSE')
    center = MAPS['VIRIDIAN_POKECENTER']
    desk = next(o for o in WORLD[center]['objects'] if o[2] == 'SPRITE_NURSE')
    for here in (silph, center):
        targets = healing_goal(snap(map=here)).targets
        assert [t for t in targets if t[0] == silph] == [(silph, nurse[0], nurse[1] + 1)]
        assert [t for t in targets if t[0] == center] == [(center, desk[0], desk[1] + 2)]


def hurt(place, x, y):
    # The guard before Silph Co. has left, as he has whenever a run is inside.
    guard = next(i for i, (m, obj) in enumerate(DATA['toggle_objects'])
                 if m == MAPS['SAFFRON_CITY'] and WORLD[m]['objects'][obj][4] == 'TEXT_SAFFRONCITY_ROCKET8')
    hidden = bytearray(32)
    hidden[guard // 8] |= 1 << guard % 8
    return snap(map=place, x=x, y=y, frame=1000, badges=255, party=(mon(level=30, hp=1),),
                hidden_objects=bytes(hidden))


def heal_step(policy, state):
    """One step of a hurt party, and the Center its walk ends at."""
    policy.nav.update_story(state)
    policy._overworld(state, bytearray(65536))
    assert policy.goal.key == 'heal'
    return policy.nav.path[-1][2][0] if policy.nav.path else None


def test_a_heal_leaves_a_floor_whose_nurse_is_walled_off():
    # Red stood in the east of Silph Co. 9F. The heal named the nurse behind the locked doors alone and
    # stood down four times in a row.
    state = hurt(MAPS['SILPH_CO_9F'], 21, 11)
    assert heal_step(StrategicPolicy(7), state) == MAPS['SAFFRON_POKECENTER']


def test_a_started_heal_keeps_its_center_while_it_stays_reachable():
    # Pewter and Mt. Moon are equally far from the middle of Route 3, so one step aside made the other nearer.
    route, pewter, moon = (MAPS[n] for n in ('ROUTE_3', 'PEWTER_POKECENTER', 'MT_MOON_POKECENTER'))
    west, east = hurt(route, 25, 6), hurt(route, 26, 6)
    assert heal_step(StrategicPolicy(7), west) == pewter
    assert heal_step(StrategicPolicy(7), east) == moon
    for start, aside, center in ((west, east, pewter), (east, west, moon)):
        policy = StrategicPolicy(7)
        assert heal_step(policy, start) == center
        for state in (aside, start, aside):
            policy.nav.path.clear()
            assert heal_step(policy, state) == center


def test_a_heal_on_its_path_asks_for_no_second_search():
    policy, state = StrategicPolicy(7), hurt(MAPS['ROUTE_3'], 25, 6)
    assert heal_step(policy, state) == MAPS['PEWTER_POKECENTER']
    policy.nav._opened = Mock(side_effect=AssertionError('The path already leads to the Center'))
    goal, _ = policy.heal.offer(policy, state)
    assert goal.targets == (policy.nav.path[-1][2],)


def test_a_started_heal_takes_another_center_once_the_way_to_its_own_is_shut():
    silph = MAPS['SILPH_CO_9F']
    policy = StrategicPolicy(7)
    assert heal_step(policy, hurt(silph, 3, 17)) == silph
    assert policy.heal.center == (silph, 3, 15)
    # The party falls back behind the locked doors.
    assert heal_step(policy, hurt(silph, 21, 11)) == MAPS['SAFFRON_POKECENTER']


def test_a_person_before_the_nurse_does_not_send_a_started_heal_to_another_town():
    center = MAPS['VIRIDIAN_POKECENTER']
    policy, state = StrategicPolicy(7), hurt(center, 3, 4)
    assert heal_step(policy, state) == center
    # Two failed steps close both ways to the tile before her for ten seconds.
    policy.nav.blocked.update({((center, 3, 4), 'up'): 1600, ((center, 2, 3), 'right'): 1600})
    policy.nav.path.clear()
    assert heal_step(policy, state) is None


def shut_entrance():
    """A hurt party before Pewter's Center, with the step into the door shut until frame 1640 by a person."""
    pewter = MAPS['PEWTER_POKECENTER']
    policy, state = StrategicPolicy(7), hurt(MAPS['PEWTER_CITY'], 13, 26)
    assert heal_step(policy, state) == pewter
    policy.nav.blocked[(state.map, state.x, state.y), 'up'] = 1640
    policy.nav.path.clear()
    return policy, replace(state, frame=1040), pewter


def test_a_heal_walks_again_as_soon_as_the_person_in_its_way_has_moved():
    # The walk stood down for a game minute and more, long after the way was open again.
    policy, state, pewter = shut_entrance()
    start = policy.clock
    assert heal_step(policy, state) is None and policy.mode == 'no route'
    policy.clock = start + 599
    assert policy.no_route_waiting(policy.goal)
    policy.clock = start + 600
    assert heal_step(policy, replace(state, frame=1640)) == pewter


def test_a_center_with_no_open_way_is_searched_for_once():
    policy, state, _ = shut_entrance()
    center = policy.heal.center
    assert policy.nav.still_reaches(state, center)
    opened = policy.nav._open_navigation
    searches = []
    route, start = opened.route, opened.nearest_start
    opened.route = lambda *args: searches.append('route') or route(*args)
    opened.nearest_start = lambda *args: searches.append('timed') or start(*args)
    for frame in (1060, 1080, 1100):
        assert policy.nav.still_reaches(replace(state, frame=frame), center)
    assert not searches
    # The answer is asked for again once the party moves or a block ends.
    assert policy.nav.still_reaches(replace(state, y=27, frame=1120), center) and searches
    searches.clear()
    assert policy.nav.still_reaches(replace(state, y=27, frame=1640), center) and searches == ['route']


def test_a_flight_that_lands_by_another_center_ends_the_walk_to_the_first():
    route, pewter, moon = (MAPS[n] for n in ('ROUTE_3', 'PEWTER_POKECENTER', 'MT_MOON_POKECENTER'))
    policy = StrategicPolicy(7)
    assert heal_step(policy, hurt(route, 25, 6)) == pewter
    started = []
    policy._start_shortcut = lambda s, move, key, reason, done: started.append(done) or 'flying'
    policy.heal.center = policy.nav.path[-1][2]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr('pokesim.policies.strategic.flight.destination', lambda *args: 0)
        patch.setattr('pokesim.policies.strategic.flight.flyer', lambda s: 0)
        assert policy._fly(hurt(route, 25, 6), policy.goal) == 'flying'
    started[0](Mock(completed=True), None)
    policy.nav.path.clear()
    assert heal_step(policy, hurt(route, 26, 6)) == moon


def test_a_heal_is_never_aimed_only_at_a_place_with_no_route():
    nurses = {m for m, w in WORLD.items() if any(o[2] == 'SPRITE_NURSE' for o in w['objects'])}
    everywhere = healing_goal(snap(map=MAPS['PALLET_TOWN'])).targets
    assert {m for m, _, _ in everywhere} == nurses
    for place in sorted(nurses):
        world = WORLD[place]
        left = {(place, x, y) for y, row in enumerate(world['tiles']) for x, tile in enumerate(row)
                if tile in world['passable']}
        while left:
            pos = min(left)
            state = hurt(*pos)
            policy = StrategicPolicy(7)
            policy.nav.update_story(state)
            policy.heal.latched = True
            goal, _ = policy.heal.offer(policy, state)
            nearest = policy.nav.distance_lookup(pos, state.frame)
            if nearest(everywhere) is not None:
                assert nearest(goal.targets) is not None, (world['name'], pos)
            # One start serves the whole room it stands in.
            room, seen = [pos], {pos}
            while room:
                for _, q in policy.nav.neighbors(room.pop(), state.frame):
                    if q in left and q not in seen:
                        seen.add(q)
                        room.append(q)
            left -= seen


def test_the_silph_nurse_is_not_a_heal_target_once_the_building_is_freed():
    from pokesim.policies.progression import healing_goal
    from pokesim.strategy_data import MAPS
    from test_events import snap
    from test_strategy import flags
    silph = MAPS['SILPH_CO_9F']
    freed = healing_goal(snap(map=silph, event_flags=flags('EVENT_BEAT_SILPH_CO_GIOVANNI')))
    assert freed.targets and all(m != silph for m, _, _ in freed.targets)

