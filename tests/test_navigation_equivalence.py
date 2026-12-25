"""Navigation caches must preserve ordered graph semantics and mutation behavior."""
from copy import deepcopy
import os
from pathlib import Path
import random
from types import ModuleType, SimpleNamespace

import pytest

from pokesim.policies import navigation as navigation

ROOM, FIELD, LIFT, COAST = 10001, 10002, 10003, 10004
PUBLIC_STATE = (
    'visits', 'edges', 'blocked', 'failures', 'attempt', 'last_pos', 'path', 'target',
    'use_world', 'cleared_objects', 'tile_overrides', 'can_surf', 'can_cut',
    'story_blocks', 'closed_passages', 'live_map', 'live_positions',
)


@pytest.fixture
def terrain(monkeypatch):
    def world(symbol, width, height, tileset='OVERWORLD'):
        return {'symbol': symbol, 'width': width, 'height': height, 'tileset': tileset,
            'tiles': [[0 for _ in range(width)] for _ in range(height)], 'passable': [0, 7, 44],
            'warps': [], 'connections': [], 'objects': [], 'inactive_warps': [],
            'opened_tiles': [], 'locked_doors': [], 'forced_moves': []}
    worlds = {
        ROOM: world('TEST_ROOM', 5, 5, 'MART'),
        FIELD: world('TEST_FIELD', 7, 6),
        LIFT: world('TEST_LIFT', 3, 3),
        COAST: world('TEST_COAST', 3, 6),
    }
    worlds[ROOM]['warps'] = [[1, 4, FIELD, 0]]
    worlds[FIELD]['warps'] = [[2, 2, ROOM, 0], [4, 2, LIFT, 0]]
    worlds[LIFT]['warps'] = [[1, 1, FIELD, 1]]
    worlds[FIELD]['connections'] = [['east', COAST, 0]]
    worlds[FIELD]['objects'] = [[1, 1, 'SPRITE_SCIENTIST', 'STAY', 'TEST_BLOCKER'],
        [5, 2, 'SPRITE_POKE_BALL', 'STAY', 'TEST_ITEM'], [0, 4, 'SPRITE_NPC', 'WALK', 'TEST_ROAMER']]
    worlds[FIELD]['tiles'][0][3] = 9
    worlds[FIELD]['tiles'][1][3] = 0x3d
    worlds[FIELD]['tiles'][1][5] = 7
    worlds[FIELD]['tiles'][3][3] = 44
    worlds[FIELD]['tiles'][4][3] = 55
    # The doorway sits on an overworld door tile, so it warps from any side as a real door does.
    worlds[FIELD]['tiles'][2][2] = 0x1B
    worlds[FIELD]['passable'] = [0, 7, 44, 0x1B]
    worlds[COAST]['tiles'][1][0] = 0x14
    worlds[FIELD]['opened_tiles'] = [['TEST_GATE_OPEN', 3, 0, 0]]
    worlds[FIELD]['locked_doors'] = [[4, 4, 'TEST_DOOR_OPEN']]
    mapping = {**navigation.MAPS, 'TEST_ROOM': ROOM, 'TEST_FIELD': FIELD,
               'TEST_LIFT': LIFT, 'TEST_COAST': COAST}
    values = {'WORLD': worlds, 'MAPS': mapping, 'OPTIONAL_LIFTS': {LIFT},
        'FORCED': {(FIELD, 4, 4): (FIELD, 5, 4)}, 'LEDGES': {('down', 44, 55)},
        'PAIR_COLLISIONS': {('OVERWORLD', 0, 7)},
        'DATA': {**navigation.DATA, 'toggle_objects': [[FIELD, 0]]},
        'event_set': lambda flags, name: name in flags}
    for name, value in values.items():
        monkeypatch.setattr(navigation, name, value)
    return values


def clone(nav, cls=None):
    other = (cls or navigation.Navigator)()
    for field in PUBLIC_STATE:
        setattr(other, field, deepcopy(getattr(nav, field)))
    return other


def positions(worlds):
    return [(m, x, y) for m, world in worlds.items()
            for y in range(world['height']) for x in range(world['width'])]


def assert_graph_parity(nav, worlds, frame, cls=None):
    reference = clone(nav, cls)
    cached = nav._search_neighbors(frame)
    for position in positions(worlds):
        expected = list(reference.neighbors(position, frame))
        assert list(nav.neighbors(position, frame)) == expected, position
        assert list(cached(position)) == expected, position
        assert list(cached(position)) == expected, position


def assert_route_parity(nav, frame, cls=None):
    journeys = [((FIELD, 0, 0), [(ROOM, 3, 2)]), ((ROOM, 2, 4), [(FIELD, 6, 5)]),
        ((FIELD, 0, 3), [(COAST, 2, 3)]), ((FIELD, 5, 5), [(LIFT, 1, 1)]),
        ((COAST, 2, 5), [(FIELD, 0, 0)]), ((FIELD, 0, 0), [(FIELD, 2, 0), (FIELD, 0, 2)])]
    for source, goals in journeys:
        reference = clone(nav, cls)
        assert nav.route(source, goals, frame) == reference.route(source, goals, frame)
        assert list(nav.path) == list(reference.path)
        # A warm lookup and an advanced path position must preserve tie breaking.
        reference = clone(nav, cls)
        assert nav.route(source, goals, frame) == reference.route(source, goals, frame)
        assert list(nav.path) == list(reference.path)
        if nav.path:
            advanced = nav.path[0][2]
            reference = clone(nav, cls)
            assert nav.route(advanced, goals, frame) == reference.route(advanced, goals, frame)
            assert list(nav.path) == list(reference.path)


def assert_distance_parity(nav, frame, cls=None):
    for source in ((ROOM, 0, 0), (FIELD, 0, 0), (COAST, 1, 1)):
        for limit in (0, 1, 7, 60000):
            reference = clone(nav, cls)
            actual = nav.distance_lookup(source, frame, limit)
            expected = reference.distance_lookup(source, frame, limit)
            for goals in ([], [source], [(ROOM, 3, 2)], [(FIELD, 6, 5)],
                          [(LIFT, 1, 1)], [(COAST, 2, 3)], [(FIELD, 0, 1), (ROOM, 0, 0)]):
                assert actual(goals) == expected(goals), (source, limit, goals)


def mutations(nav):
    yield 'surf', lambda: setattr(nav, 'can_surf', True)
    yield 'cut', lambda: setattr(nav, 'can_cut', True)
    yield 'story block add', lambda: nav.story_blocks.add((FIELD, 2, 0))
    yield 'story block remove', lambda: nav.story_blocks.clear()
    yield 'tile override add', lambda: nav.tile_overrides.update({(FIELD, 3, 0): 0})
    yield 'tile override replace', lambda: nav.tile_overrides.update({(FIELD, 3, 0): 9})
    yield 'tile override remove', lambda: nav.tile_overrides.clear()
    yield 'closed passage add', lambda: nav.closed_passages.add((FIELD, 2, 1))
    yield 'closed passage remove', lambda: nav.closed_passages.clear()
    yield 'clear static object', lambda: nav.cleared_objects.add((FIELD, 1, 1))
    yield 'restore static object', lambda: nav.cleared_objects.clear()
    yield 'live map', lambda: setattr(nav, 'live_map', FIELD)
    yield 'live positions', lambda: nav.live_positions.append((2, 1))
    yield 'live position mutate', lambda: nav.live_positions.__setitem__(0, (2, 0))
    yield 'live map change', lambda: setattr(nav, 'live_map', ROOM)
    yield 'observed edge add', lambda: nav.edges.setdefault((FIELD, 0, 0), {}).update({'right': (FIELD, 6, 5)})
    yield 'nested observed edge edit', lambda: nav.edges[(FIELD, 0, 0)].update({'right': (FIELD, 2, 0)})
    yield 'observed edge delete', lambda: nav.edges[(FIELD, 0, 0)].clear()
    yield 'block add', lambda: nav.blocked.update({((FIELD, 0, 0), 'down'): 100})
    yield 'block replacement', lambda: nav.blocked.update({((FIELD, 0, 0), 'down'): 40})
    yield 'block clear', lambda: nav.blocked.clear()
    yield 'geometry off', lambda: setattr(nav, 'use_world', False)
    yield 'geometry on', lambda: setattr(nav, 'use_world', True)
    yield 'surf off', lambda: setattr(nav, 'can_surf', False)
    yield 'cut off', lambda: setattr(nav, 'can_cut', False)


def test_warm_neighbors_and_routes_match_fresh_state_after_mutations(terrain):
    nav = navigation.Navigator()
    assert_graph_parity(nav, terrain['WORLD'], 20)
    assert_route_parity(nav, 20)
    for label, mutate in mutations(nav):
        mutate()
        try:
            assert_graph_parity(nav, terrain['WORLD'], 20)
            assert_route_parity(nav, 20)
            assert_distance_parity(nav, 20)
        except AssertionError as error:
            raise AssertionError('Navigation changed after ' + label) from error


def test_directed_exit_warp_and_optional_lift_order(terrain):
    nav = navigation.Navigator()
    lateral = list(nav.neighbors((ROOM, 2, 4), 0))
    assert ('left', (ROOM, 1, 4)) in lateral
    assert ('left', (FIELD, 2, 2)) not in lateral
    assert ('down', (FIELD, 2, 2)) in list(nav.neighbors((ROOM, 1, 4), 0))
    assert ('right', (LIFT, 1, 1)) not in list(nav.neighbors((FIELD, 3, 2), 0))
    nav.edges[(FIELD, 3, 2)] = {'right': (LIFT, 1, 1)}
    assert all(direction != 'right' for direction, _ in nav.neighbors((FIELD, 3, 2), 0))
    nav.edges[(FIELD, 2, 1)] = {'down': (FIELD, 2, 2)}
    assert ('down', (ROOM, 1, 4)) in list(nav.neighbors((FIELD, 2, 1), 0))
    nav.edges[(ROOM, 1, 4)] = {'down': (FIELD, 1, 4)}
    assert ('down', (FIELD, 2, 2)) in list(nav.neighbors((ROOM, 1, 4), 0))


def test_ladders_and_observed_directions_do_not_gain_inverse_edges(terrain):
    nav = navigation.Navigator()
    nav.use_world = False
    nav.edges[(FIELD, 0, 0)] = {'up': (ROOM, 1, 4), 'down': (FIELD, 0, 1), 'right': (COAST, 0, 0)}
    assert list(nav.neighbors((FIELD, 0, 0), 0)) == [
        ('down', (FIELD, 0, 1)), ('right', (COAST, 0, 0)), ('up', (ROOM, 1, 4))]
    assert list(nav.neighbors((ROOM, 1, 4), 0)) == []
    nav.use_world = True
    nav.story_blocks.add((COAST, 0, 0))
    assert all(direction != 'right' for direction, _ in nav.neighbors((FIELD, 0, 0), 0))


def test_block_expiration_changes_routes_without_mutating_the_block_map(terrain):
    nav = navigation.Navigator()
    source = (FIELD, 0, 0)
    nav.blocked[(source, 'down')] = 40
    for frame in (0, 39, 40, 41, 0, 40):
        values = list(nav.neighbors(source, frame))
        assert (('down', (FIELD, 0, 1)) in values) == (frame >= 40)
        assert_graph_parity(nav, terrain['WORLD'], frame)
        assert_route_parity(nav, frame)


def test_capabilities_and_static_objects_change_actual_edges(terrain):
    nav = navigation.Navigator()
    assert ('right', (COAST, 0, 1)) not in nav.neighbors((FIELD, 6, 1), 0)
    nav.can_surf = True
    assert ('right', (COAST, 0, 1)) in nav.neighbors((FIELD, 6, 1), 0)
    assert ('right', (FIELD, 3, 1)) not in nav.neighbors((FIELD, 2, 1), 0)
    nav.can_cut = True
    assert ('right', (FIELD, 3, 1)) in nav.neighbors((FIELD, 2, 1), 0)
    assert ('down', (FIELD, 1, 1)) not in nav.neighbors((FIELD, 1, 0), 0)
    nav.live_map, nav.live_positions = FIELD, [(2, 1)]
    assert ('down', (FIELD, 1, 1)) in nav.neighbors((FIELD, 1, 0), 0)
    assert ('down', (FIELD, 2, 1)) not in nav.neighbors((FIELD, 2, 0), 0)
    nav.cleared_objects.add((FIELD, 1, 1))
    assert ('down', (FIELD, 2, 1)) in nav.neighbors((FIELD, 2, 0), 0)
    # A shown item ball stands on its tile like any object, and a collected one does not.
    assert ('right', (FIELD, 5, 2)) not in nav.neighbors((FIELD, 4, 2), 0)
    nav.cleared_objects.add((FIELD, 5, 2))
    assert ('right', (FIELD, 5, 2)) in nav.neighbors((FIELD, 4, 2), 0)


def test_a_step_seen_through_a_cut_tree_needs_cut_again(terrain):
    # Yellow's Route 2 walk paced between two trees it had cut before, after no partner knew Cut.
    nav = navigation.Navigator()
    nav.edges[(FIELD, 2, 1)] = {'right': (FIELD, 3, 1)}
    nav.edges[(FIELD, 3, 1)] = {'left': (FIELD, 2, 1), 'right': (FIELD, 4, 1)}
    assert ('right', (FIELD, 3, 1)) not in nav.neighbors((FIELD, 2, 1), 0)
    assert ('left', (FIELD, 2, 1)) in nav.neighbors((FIELD, 3, 1), 0)
    nav.can_cut = True
    assert ('right', (FIELD, 3, 1)) in nav.neighbors((FIELD, 2, 1), 0)
    assert_graph_parity(nav, terrain['WORLD'], 0)


def test_a_step_seen_on_water_needs_surf_again(terrain):
    # A step seen while surfing stays in the edges after the Surf carrier leaves the party.
    nav = navigation.Navigator()
    nav.edges[(FIELD, 6, 1)] = {'right': (COAST, 0, 1)}
    nav.edges[(COAST, 1, 1)] = {'left': (COAST, 0, 1)}
    assert ('right', (COAST, 0, 1)) not in nav.neighbors((FIELD, 6, 1), 0)
    assert ('left', (COAST, 0, 1)) not in nav.neighbors((COAST, 1, 1), 0)
    nav.can_surf = True
    assert ('right', (COAST, 0, 1)) in nav.neighbors((FIELD, 6, 1), 0)
    assert ('left', (COAST, 0, 1)) in nav.neighbors((COAST, 1, 1), 0)
    assert_graph_parity(nav, terrain['WORLD'], 0)


def test_a_step_seen_onto_a_water_tile_the_land_passes_needs_no_surf(terrain):
    # Vermilion Dock walks on a tile Surf also reads as water, and the S.S. Anne is past it.
    terrain['WORLD'][COAST]['passable'].append(0x14)
    nav = navigation.Navigator()
    nav.edges[(COAST, 1, 1)] = {'left': (COAST, 0, 1)}
    assert ('left', (COAST, 0, 1)) in nav.neighbors((COAST, 1, 1), 0)
    assert_graph_parity(nav, terrain['WORLD'], 0)


def test_geometry_mutation_and_world_replacement_never_return_stale_neighbors(terrain, monkeypatch):
    nav = navigation.Navigator()
    source = (ROOM, 0, 0)
    assert ('right', (ROOM, 1, 0)) in nav.neighbors(source, 0)
    terrain['WORLD'][ROOM]['tiles'][0][1] = 9
    assert ('right', (ROOM, 1, 0)) not in nav.neighbors(source, 0)
    replacement = deepcopy(terrain['WORLD'])
    replacement[ROOM]['tiles'][0][1] = 0
    monkeypatch.setattr(navigation, 'WORLD', replacement)
    assert ('right', (ROOM, 1, 0)) in nav.neighbors(source, 0)
    assert_graph_parity(nav, replacement, 0)


def test_story_updates_and_restore_invalidate_cached_terrain(terrain):
    nav = navigation.Navigator()
    snapshot = SimpleNamespace(map=FIELD, party=[SimpleNamespace(moves=())], badges=0,
        event_flags=frozenset(), hidden_objects=b'\0', saffron_open=True, items=[])
    nav.update_story(snapshot)
    assert ('right', (FIELD, 3, 0)) not in nav.neighbors((FIELD, 2, 0), 0)
    snapshot.event_flags = frozenset({'TEST_GATE_OPEN', 'TEST_DOOR_OPEN'})
    snapshot.hidden_objects = b'\1'
    snapshot.party = [SimpleNamespace(moves=(15, 57, 70))]
    snapshot.badges = 18
    nav.update_story(snapshot)
    assert ('right', (FIELD, 3, 0)) in nav.neighbors((FIELD, 2, 0), 0)
    assert nav.can_cut and nav.can_surf
    assert (FIELD, 1, 1) in nav.cleared_objects
    assert_graph_parity(nav, terrain['WORLD'], 0)
    nav.edges[(ROOM, 0, 0)] = {'right': (ROOM, 4, 4)}
    nav.blocked[((ROOM, 0, 0), 'right')] = 100
    saved = nav.state_dict()
    nav.restore()
    assert ('right', (ROOM, 4, 4)) in nav.neighbors((ROOM, 0, 0), 0)
    nav.edges[(ROOM, 0, 0)]['right'] = (COAST, 2, 3)
    nav.load_state_dict(saved)
    assert ('right', (ROOM, 4, 4)) in nav.neighbors((ROOM, 0, 0), 0)
    assert_graph_parity(nav, terrain['WORLD'], 0)


def test_a_story_change_drops_only_the_maps_that_read_its_squares(terrain):
    """A cleared object, tile override, story block or closed passage on one map keeps the cached
    neighbours of every map whose squares never read that map, so a picked-up item or a walk through
    the League does not work out the whole graph again."""
    nav = navigation.Navigator()
    worlds = terrain['WORLD']
    # A step seen from the field's east edge onto the coast reads the coast's tile and passages.
    nav.edges[(FIELD, 6, 3)] = {'right': (COAST, 0, 3)}
    changes = [
        # The field's connection and its observed step read the coast. Nothing else reaches it.
        (lambda: nav.tile_overrides.update({(COAST, 0, 3): 0x14}), COAST, {ROOM, LIFT}),
        (lambda: nav.closed_passages.add((COAST, 0, 3)), COAST, {ROOM, LIFT}),
        # The coast has no way into the field or the room.
        (lambda: nav.cleared_objects.add((FIELD, 1, 1)), FIELD, {COAST}),
        (lambda: nav.story_blocks.add((ROOM, 1, 1)), ROOM, {LIFT, COAST}),
        (lambda: nav.tile_overrides.clear(), COAST, {ROOM, LIFT}),
    ]
    assert_graph_parity(nav, worlds, 0)
    for change, changed, kept in changes:
        before = dict(nav._neighbor_cache)
        change()
        nav._search_neighbors(0)
        assert changed not in nav._neighbor_cache
        assert all(nav._neighbor_cache.get(m) is before[m] for m in kept)
        assert_graph_parity(nav, worlds, 0)
        assert_route_parity(nav, 0)
        assert_distance_parity(nav, 0)


def test_observation_failures_and_new_edges_invalidate_routes(terrain):
    nav = navigation.Navigator()
    source = (ROOM, 0, 0)
    for issued, observed in ((0, 21), (30, 51)):
        nav.issued(source, 'right', issued)
        nav.observe(source, observed)
    assert all(direction != 'right' for direction, _ in nav.neighbors(source, 51))
    nav.issued(source, 'right', 60)
    nav.observe((ROOM, 2, 0), 81)
    assert ('right', (ROOM, 2, 0)) in nav.neighbors(source, 81)
    assert not nav.blocked
    assert_route_parity(nav, 81)


def test_pre_optimization_baseline_qualification(terrain):
    """Optional local oracle, supplied outside the repository during optimization."""
    path = os.environ.get('POKESIM_NAVIGATION_BASELINE')
    if not path:
        pytest.skip('Set POKESIM_NAVIGATION_BASELINE to the pre-change module for differential qualification')
    baseline = ModuleType('pokesim.policies._baseline_navigation')
    baseline.__package__ = 'pokesim.policies'
    exec(compile(Path(path).read_text(encoding='utf-8'), path, 'exec'), baseline.__dict__)
    baseline.__dict__.update(terrain)
    nav = navigation.Navigator()
    for label, mutate in [('initial', lambda: None), *list(mutations(nav))]:
        mutate()
        for frame in (0, 20, 40, 101):
            try:
                assert_graph_parity(nav, terrain['WORLD'], frame, baseline.Navigator)
                assert_route_parity(nav, frame, baseline.Navigator)
                assert_distance_parity(nav, frame, baseline.Navigator)
            except AssertionError as error:
                raise AssertionError('Pre-change baseline mismatch after ' + label) from error


def test_cached_geometry_mutations_preserve_ordered_edges_and_routes(terrain):
    nav = navigation.Navigator()
    worlds = terrain['WORLD']
    edits = [
        lambda: worlds[ROOM]['tiles'][0].__setitem__(1, 9),
        lambda: worlds[ROOM]['passable'].append(9),
        lambda: worlds[FIELD]['objects'][0].__setitem__(0, 2),
        lambda: worlds[FIELD]['objects'][0].__setitem__(3, 'WALK'),
        lambda: worlds[FIELD]['warps'][0].__setitem__(0, 3),
        lambda: worlds[FIELD]['warps'].append([3, 2, COAST, 0]),
        lambda: worlds[COAST]['warps'].append([1, 1, FIELD, 0]),
        lambda: worlds[FIELD]['inactive_warps'].append([3, 2]),
        lambda: worlds[FIELD]['inactive_warps'].clear(),
        lambda: worlds[FIELD]['connections'][0].__setitem__(2, 1),
        lambda: worlds[ROOM].__setitem__('tileset', 'OVERWORLD'),
        lambda: worlds[ROOM]['warps'][0].__setitem__(2, -1),
        lambda: terrain['FORCED'].update({(FIELD, 4, 4): (COAST, 2, 2)}),
        lambda: terrain['OPTIONAL_LIFTS'].clear(),
        lambda: terrain['LEDGES'].clear(),
        lambda: terrain['PAIR_COLLISIONS'].clear(),
    ]
    assert_graph_parity(nav, worlds, 0)
    for edit in edits:
        edit()
        assert_graph_parity(nav, worlds, 0)
        assert_route_parity(nav, 0)
        assert_distance_parity(nav, 0)


def test_observed_doorway_geometry_stays_current_when_inference_disabled(terrain):
    nav = navigation.Navigator()
    nav.use_world = False
    source = (FIELD, 2, 1)
    nav.edges[source] = {'down': (FIELD, 2, 2)}
    assert nav._search_neighbors(0)(source) == (('down', (ROOM, 1, 4)),)
    terrain['WORLD'][ROOM]['warps'][0][:2] = [3, 4]
    assert nav._search_neighbors(0)(source) == (('down', (ROOM, 3, 4)),)
    assert_graph_parity(nav, terrain['WORLD'], 0)


def test_live_memory_updates_invalidate_cached_npc_positions(terrain):
    nav = navigation.Navigator()
    assert_graph_parity(nav, terrain['WORLD'], 0)
    memory = bytearray(65536)
    memory[0xC215], memory[0xC214] = 6, 5
    nav.update_live(SimpleNamespace(map=FIELD), memory)
    assert ('down', (FIELD, 2, 1)) not in nav._search_neighbors(0)((FIELD, 2, 0))
    memory[0xC215], memory[0xC214] = 7, 6
    nav.update_live(SimpleNamespace(map=FIELD), memory)
    assert ('down', (FIELD, 2, 1)) in nav._search_neighbors(0)((FIELD, 2, 0))
    assert_graph_parity(nav, terrain['WORLD'], 0)


def test_every_edge_edit_advances_its_map_stamp(terrain):
    import pickle
    nav = navigation.Navigator()
    edits = [
        lambda: nav.edges.__setitem__((FIELD, 0, 0), {'right': (FIELD, 1, 0)}),
        lambda: nav.edges[(FIELD, 0, 0)].__setitem__('down', (FIELD, 0, 1)),
        lambda: nav.edges.setdefault((FIELD, 0, 0), {}).__setitem__('up', None),
        lambda: nav.edges[(FIELD, 0, 0)].pop('up'),
        lambda: nav.edges[(FIELD, 0, 0)].update({'left': (FIELD, 0, 0)}),
        lambda: nav.edges[(FIELD, 0, 0)].clear(),
        lambda: nav.edges.pop((FIELD, 0, 0)),
        lambda: nav.edges.update({(FIELD, 1, 1): {'up': (FIELD, 1, 0)}}),
        lambda: nav.edges.clear(),
    ]
    for edit in edits:
        before = (nav.edges.version, nav.edges.map_versions.get(FIELD))
        edit()
        assert nav.edges.version != before[0] and nav.edges.map_versions[FIELD] != before[1]
        assert ROOM not in nav.edges.map_versions
    nav.edges[(ROOM, 0, 0)] = {'right': (ROOM, 1, 0)}
    for copied in (deepcopy(nav.edges), pickle.loads(pickle.dumps(nav.edges))):
        assert copied == nav.edges and isinstance(copied, navigation.EdgeMap)
        copied[(ROOM, 0, 0)]['right'] = (ROOM, 0, 1)
        assert nav.edges[(ROOM, 0, 0)] == {'right': (ROOM, 1, 0)}
    nav.edges = {(ROOM, 0, 0): {'down': (ROOM, 0, 1)}}
    assert isinstance(nav.edges, navigation.EdgeMap)
    assert_graph_parity(nav, terrain['WORLD'], 0)


def test_unchanged_edges_are_not_regrouped_between_searches(terrain):
    nav = navigation.Navigator()
    nav.edges.update({(FIELD, x, y): {'right': (FIELD, x + 1, y)} for x in range(6) for y in range(6)})
    nav._search_neighbors(0)
    rekeyed = []
    signatures = nav._map_signatures
    class Recording(dict):
        def __setitem__(self, key, value):
            rekeyed.append(key)
            super().__setitem__(key, value)
    nav._map_signatures = Recording(signatures)
    nav._search_neighbors(0)
    assert rekeyed == []
    nav.edges[(FIELD, 0, 0)]['down'] = (FIELD, 0, 1)
    nav._search_neighbors(0)
    assert rekeyed == [FIELD]


def test_a_person_walking_about_keeps_the_maps_squares(terrain):
    # Only a standing object is a wall, so a walker's steps change no square's neighbours.
    nav = navigation.Navigator()
    nav.live_map, nav.live_positions = FIELD, [(1, 1), (5, 2), (0, 4)]
    nav._search_neighbors(0)((FIELD, 0, 4))
    kept, generation = nav._neighbor_cache[FIELD], nav._graph_generation
    nav.live_positions = [(1, 1), (5, 2), (0, 5)]
    assert_graph_parity(nav, terrain['WORLD'], 0)
    assert nav._neighbor_cache[FIELD] is kept and nav._graph_generation == generation
    nav.live_positions = [(2, 1), (5, 2), (0, 5)]
    assert_graph_parity(nav, terrain['WORLD'], 0)
    assert nav._neighbor_cache[FIELD] is not kept and nav._graph_generation > generation


def test_walking_onto_a_map_and_off_it_keeps_its_squares(terrain):
    # The same objects stand on a map whether the player is there or not, unless one was seen elsewhere.
    nav = navigation.Navigator()
    assert_graph_parity(nav, terrain['WORLD'], 0)
    kept, generation = nav._neighbor_cache[FIELD], nav._graph_generation
    for live, seen in ((FIELD, [(1, 1), (5, 2), (0, 5)]), (ROOM, []), (FIELD, [(1, 1), (5, 2)])):
        nav.live_map, nav.live_positions = live, seen
        assert_graph_parity(nav, terrain['WORLD'], 0)
        assert nav._neighbor_cache[FIELD] is kept and nav._graph_generation == generation
    # One who stands elsewhere drops the squares, and so does leaving the map again.
    for live, seen in ((FIELD, [(2, 1), (5, 2)]), (ROOM, [])):
        kept = nav._neighbor_cache[FIELD]
        nav.live_map, nav.live_positions = live, seen
        assert_graph_parity(nav, terrain['WORLD'], 0)
        assert nav._neighbor_cache[FIELD] is not kept


def test_an_object_that_came_back_from_afar_is_counted_before_the_player_arrives(terrain):
    # The object is back before the visit, and the player then sees it stand where the other one does.
    # What stands is the same as while it was gone, and the squares worked out in between are not.
    nav = navigation.Navigator()
    nav.cleared_objects.add((FIELD, 1, 1))
    assert_graph_parity(nav, terrain['WORLD'], 0)
    nav.cleared_objects.clear()
    assert_graph_parity(nav, terrain['WORLD'], 0)
    nav.live_map, nav.live_positions = FIELD, [(5, 2), (5, 2)]
    assert_graph_parity(nav, terrain['WORLD'], 0)


@pytest.mark.parametrize('seed', range(4))
def test_random_visits_and_changes_on_the_real_maps_match_a_fresh_navigator(seed):
    draw = random.Random(seed)
    maps = [navigation.MAPS[name] for name in ('PALLET_TOWN', 'OAKS_LAB', 'VICTORY_ROAD_1F',
                                               'VICTORY_ROAD_2F', 'VICTORY_ROAD_3F')]
    worlds = {m: navigation.WORLD[m] for m in maps}
    squares = positions(worlds)
    objects = [(m, o[0], o[1]) for m in maps for o in worlds[m]['objects']]
    nav, frame = navigation.Navigator(), 0

    def homes(m):
        return [(o[0], o[1]) for o in worlds[m]['objects']]

    def arrive():
        nav.live_map = draw.choice(maps)
        nav.live_positions = homes(nav.live_map)

    def leave():
        nav.live_map, nav.live_positions = draw.choice([None, navigation.MAPS['ROUTE_1']]), []

    def move():
        if nav.live_map in worlds:
            _, x, y = draw.choice([square for square in squares if square[0] == nav.live_map])
            nav.live_positions[draw.randrange(len(nav.live_positions))] = x, y

    def put_back():
        if nav.live_map in worlds:
            nav.live_positions = homes(nav.live_map)

    def toggle(kept, square):
        kept.symmetric_difference_update({square})

    changes = {
        'arrive': arrive, 'leave': leave, 'move': move, 'put back': put_back,
        'object cleared or back': lambda: toggle(nav.cleared_objects, draw.choice(objects)),
        'story block': lambda: toggle(nav.story_blocks, draw.choice(squares)),
        'step blocked': lambda: nav.blocked.__setitem__((draw.choice(squares), draw.choice(list(navigation.DIRS))),
                                                        frame + draw.randrange(1, 6)),
        'time passes': lambda: None,
    }
    seen = []
    for _ in range(80):
        frame += 1
        name = draw.choice(list(changes))
        changes[name]()
        seen.append(name)
        # Two changes can come between searches.
        if draw.random() < 0.25:
            continue
        cached, fresh = nav._search_neighbors(frame), clone(nav)._search_neighbors(frame)
        for square in squares:
            assert cached(square) == fresh(square), (square, seen[-6:])


def test_rewriting_a_known_edge_keeps_its_stamp(terrain):
    nav = navigation.Navigator()
    nav.edges[(FIELD, 0, 0)] = {'right': (FIELD, 1, 0)}
    before = (nav.edges.version, nav.edges.map_versions[FIELD])
    nav.edges[(FIELD, 0, 0)]['right'] = (FIELD, 1, 0)
    nav.edges[(FIELD, 0, 0)].setdefault('right', (FIELD, 0, 1))
    assert (nav.edges.version, nav.edges.map_versions[FIELD]) == before
    nav.edges[(FIELD, 0, 0)]['right'] = (FIELD, 0, 1)
    assert nav.edges.map_versions[FIELD] != before[1]


@pytest.mark.parametrize('compiled', [False, True])
def test_unreachable_goal_is_searched_again_only_after_the_graph_changes(terrain, monkeypatch, compiled):
    from pokesim.policies import navigation_numba
    if not compiled:
        monkeypatch.setattr(navigation_numba, 'kernel', lambda: None)
    elif navigation_numba.kernel() is None:
        pytest.skip('numba is not installed')
    nav = navigation.Navigator()
    expansions = []
    if compiled:
        # The compiled search keeps its own expansions, so its calls are counted instead.
        route = navigation_numba.SearchGraph.route
        def counting_route(graph, *args):
            expansions.append(args[0])
            return route(graph, *args)
        monkeypatch.setattr(navigation_numba.SearchGraph, 'route', counting_route)
    else:
        search = nav._search_neighbors
        def counting(frame):
            neighbors = search(frame)
            def count(pos):
                expansions.append(pos)
                return neighbors(pos)
            return count
        monkeypatch.setattr(nav, '_search_neighbors', counting)
    source, goal = (ROOM, 0, 0), [(ROOM, 9, 9)]
    assert nav.route(source, goal, 0) is None
    searched = len(expansions)
    assert searched and nav.route(source, goal, 10) is None
    assert len(expansions) == searched
    # A different start, a new block and a new edge each search again and agree with a fresh navigator.
    cases = ((lambda: None, (ROOM, 1, 1)),
             (lambda: nav.blocked.__setitem__(((ROOM, 1, 1), 'right'), 100), (ROOM, 1, 1)),
             (lambda: nav.edges.__setitem__((ROOM, 4, 4), {'right': (ROOM, 9, 9)}), (ROOM, 1, 1)))
    for change, start in cases:
        change()
        expansions.clear()
        expected = clone(nav).route(start, goal, 20)
        assert nav.route(start, goal, 20) == expected
        assert expansions
    assert expected is not None
