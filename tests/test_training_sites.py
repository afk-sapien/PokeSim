"""Every map a training or hunting walk can head for has wild Pokémon in the cartridge's table, within reach."""
from types import SimpleNamespace

import pytest


def test_wild_levels_are_read_again_once_the_wild_table_is_replaced():
    from pokesim.gen2.training import wild_levels

    def row(mid, level, method='grass'):
        return {'map': mid, 'level': level, 'method': method}
    policy = SimpleNamespace(data=SimpleNamespace(encounters=[row(1, 4), row(1, 7), row(2, 3), row(3, 30, 'surf')]))
    assert wild_levels(policy) == {1: 7, 2: 3}
    assert wild_levels(policy) is wild_levels(policy)
    # A cartridge's own table replaces the bundle's. Another policy keeps its own answer.
    policy.data.encounters = [row(1, 4), row(2, 9)]
    assert wild_levels(policy) == {1: 4, 2: 9}
    assert wild_levels(SimpleNamespace(data=SimpleNamespace(encounters=[row(5, 12)]))) == {5: 12}
    assert wild_levels(policy) == {1: 4, 2: 9}


def mon(level, trainer_id=1, experience=1000, moves=(15, 57, 0, 0)):
    """A party member. It knows Cut and Surf unless ``moves`` says otherwise, since a walk past a tree or
    across water needs one that does."""
    return SimpleNamespace(species=155, level=level, egg=False, trainer_id=trainer_id, dvs=(level % 16,) * 5,
                           experience=experience, name='MON', moves=moves)


def outside_the_route_32_center(data, *party):
    """Where a Gold run blacked out to after losing to the rival in Azalea Town, with the Zephyr and Hive
    Badges and the Sudowoodo still on Route 36."""
    return SimpleNamespace(data=data, map=data.map_ids['ROUTE_32'], x=11, y=74, badges=3, party=party, stored=(),
                           items=(), event=lambda name: False, event_flags=b'', in_battle=0)


def at_mr_pokemons_house(data, *party):
    """Where a Gold run stood for hours once the Exp. Share errand ended (#359), with every Johto badge."""
    mid = data.map_ids['MR_POKEMONS_HOUSE']
    door = data.maps[mid]['warps'][0]
    return SimpleNamespace(map=mid, x=door['x'], y=door['y'], badges=0xFF, party=party, stored=(), items=(),
                           in_battle=0)


def mid_jump_outside_silver_cave(data, *party):
    """Halfway down the left ledge at (21, 20) outside the Silver Cave Pokémon Center.

    In a ledge jump the coordinates read the wall tile jumped over until the player lands. A Crystal
    postgame run found no route to Mt. Silver from there, ended training, and stood down one trainee
    after another (#376).
    """
    mid = data.map_ids['SILVER_CAVE_OUTSIDE']
    entry = data.maps[mid]
    assert entry['collision'][20 * entry['width'] + 21] == 0xA1
    return SimpleNamespace(map=mid, x=20, y=20, badges=0xFF, party=party, stored=(), items=(), objects=(),
                           in_battle=0)


def policy_for(data):
    from pokesim.gen2.policy import Policy
    policy = Policy(data)
    policy.memory = None
    return policy


def rows(data, name):
    mid = data.map_ids[name]
    return [row for row in data.encounters if row['map'] == mid and row['method'] == 'grass']


def test_named_training_maps_have_wild_tables(data):
    from pokesim.gen2.collection import PATROL_MAP
    from pokesim.gen2.readiness import BOSS_TABLE
    from pokesim.gen2.training import SITE
    for name in (SITE, PATROL_MAP, *(row.training for row in BOSS_TABLE.rows)):
        assert rows(data, name), name


def test_a_victory_road_walk_aims_at_floor_it_can_reach(data):
    """Victory Road's top left corner is cave floor outside its walls. A walk once aimed there, found no
    route and stood in Mr. Pokémon's House while each trainee in turn gained nothing."""
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    policy = policy_for(data)
    snapshot = at_mr_pokemons_house(data, mon(56))
    road = data.map_ids['VICTORY_ROAD']
    points = training.walk_points(policy, snapshot, road)
    assert points and (0, 0) not in {point[:2] for point in points}
    goal = training.walk_goal(policy, snapshot, Goal, lambda: 'Train', map_name='VICTORY_ROAD')
    assert goal.map_name == 'VICTORY_ROAD' and (goal.x, goal.y) in {point[:2] for point in points}
    route = policy.nav.regions.route(snapshot, road, [(goal.x, goal.y)], cut=True, surf=True)
    assert route


def test_a_map_past_a_cut_tree_is_out_of_reach_until_a_party_member_knows_cut(data):
    """That Gold run planned training on Route 34. The Hive Badge alone opened the tree in Ilex Forest to
    the training walk, but the walk itself needs a party member that knows Cut as well. It found no route,
    stepped onto the Pokémon Center stairs looking for one, and went up and down them until it stalled."""
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.world import update
    policy = policy_for(data)
    route_34 = data.map_ids['ROUTE_34']
    snapshot = outside_the_route_32_center(data, mon(20, moves=(33, 52, 0, 0)))
    update(policy.nav.regions, snapshot)
    assert policy.nav.toward(snapshot, route_34, [(14, 4)]) is None
    assert training.walk_points(policy, snapshot, route_34) == []
    assert training.walk_goal(policy, snapshot, Goal, lambda: 'Train', map_name='ROUTE_34') is None
    cutter = outside_the_route_32_center(data, mon(20, moves=(33, 15, 0, 0)))
    assert training.walk_points(policy, cutter, route_34)


@pytest.mark.parametrize('project', [{'map': 'VICTORY_ROAD'}, {}])
@pytest.mark.parametrize('level', [5, 20, 40, 60, 99])
def test_every_site_the_picker_returns_has_a_wild_table_and_a_reachable_tile(data, project, level):
    from pokesim.gen2 import training
    from pokesim.gen2.standdown import site_key, stand_down
    policy = policy_for(data)
    trainee = mon(level)
    snapshot = at_mr_pokemons_house(data, trainee)
    seen = []
    # Standing each pick down walks the picker through every fallback it can return from here.
    while (place := training.site(policy, snapshot, dict(project), trainee)) is not None:
        assert place not in seen and len(seen) <= training.SITES
        seen.append(place)
        mid = data.map_ids[place]
        assert rows(data, place), place
        assert training.walk_points(policy, snapshot, mid), place
        stand_down(policy, site_key(mid))
    assert seen
    if project:
        assert seen[0] == 'VICTORY_ROAD'
    assert training.site(policy_for(data), snapshot, dict(project), mon(100)) is None


def test_a_stint_without_experience_fails_its_site_for_the_next_trainee(data):
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import STAND_DOWNS, site_key, standing_down
    policy = policy_for(data)
    first, second = mon(30, trainer_id=1), mon(28, trainer_id=2)
    snapshot = at_mr_pokemons_house(data, first, second)
    road = data.map_ids['VICTORY_ROAD']
    project = {'map': 'VICTORY_ROAD', 'identity': training.identity(first)}
    assert training.site(policy, snapshot, project, first) == 'VICTORY_ROAD'
    project['site'] = 'VICTORY_ROAD'
    policy.collection['training'] = project
    policy.goal = Goal('collection_train', 'Train', 'VICTORY_ROAD', 1, 1)
    for _ in range(20000):
        if policy.collection['training'] is None:
            break
        policy.decisions += 1
        training.observe(policy, snapshot)
    assert policy.collection['training'] is None
    key = site_key(road)
    assert standing_down(policy, key)
    assert policy.monitor_tables[STAND_DOWNS][key] == 1
    # The next trainee does not take the same walk.
    assert training.site(policy, snapshot, {'map': 'VICTORY_ROAD'}, second) not in {None, 'VICTORY_ROAD'}


def test_a_stint_that_gained_keeps_its_site(data):
    from pokesim.gen2 import training
    from pokesim.gen2.standdown import site_key, standing_down
    policy = policy_for(data)
    project = {'site': 'VICTORY_ROAD', 'gained': True}
    training.site_failed(policy, project)
    assert not standing_down(policy, site_key(data.map_ids['VICTORY_ROAD']))


def test_a_stint_split_by_a_break_is_one_stint(data):
    """A heal between two halves of one stint keeps the first half's experience, so the second half never
    counts as a stint without experience."""
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import site_key, standing_down
    policy = policy_for(data)
    trainee = mon(30)
    project = {'map': 'VICTORY_ROAD', 'site': 'VICTORY_ROAD', 'identity': training.identity(trainee)}
    policy.collection['training'] = project
    train, heal = Goal('collection_train', 'Train', 'VICTORY_ROAD', 1, 1), Goal('heal', 'Heal', None, 1, 1)
    policy.goal = train
    training.observe(policy, at_mr_pokemons_house(data, trainee))
    policy.decisions += 1
    training.observe(policy, at_mr_pokemons_house(data, mon(30, experience=1500)))
    policy.goal = heal
    for _ in range(50):
        policy.decisions += 1
        training.observe(policy, at_mr_pokemons_house(data, mon(30, experience=1500)))
    policy.goal = train
    for _ in range(20000):
        if policy.collection['training'] is None:
            break
        policy.decisions += 1
        training.observe(policy, at_mr_pokemons_house(data, mon(30, experience=1500)))
    assert not standing_down(policy, site_key(data.map_ids['VICTORY_ROAD']))


def test_a_reload_for_lack_of_progress_fails_the_site_of_a_stint_without_experience(data):
    """A walk with no route ends in a reload, and that reload counts as a failed attempt at the site."""
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import site_key, stalled_objectives, train_key
    policy = policy_for(data)
    policy.goal = Goal('collection_train', 'Train', 'VICTORY_ROAD', 1, 1)
    identity = [1, [0] * 5]
    policy.collection['training'] = {'identity': identity, 'site': 'VICTORY_ROAD'}
    keys = set(stalled_objectives(policy)['keys'])
    assert {train_key(identity), site_key(data.map_ids['VICTORY_ROAD'])} <= keys
    policy.collection['training']['gained'] = True
    assert site_key(data.map_ids['VICTORY_ROAD']) not in stalled_objectives(policy)['keys']


def test_a_trainee_mid_jump_keeps_its_site(data):
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    policy = policy_for(data)
    trainee = mon(60)
    snapshot = mid_jump_outside_silver_cave(data, trainee)
    assert training.site(policy, snapshot, {}, trainee) == training.SITE
    goal = training.walk_goal(policy, snapshot, Goal, lambda: 'Train')
    assert goal is not None and goal.map_name == training.SITE
    # Once landed, the walk judges the route again.
    landed = mid_jump_outside_silver_cave(data, trainee)
    landed.x = 19
    assert training.walk_points(policy, landed, data.map_ids[training.SITE])


def on_the_silver_cave_shelf(data, *party):
    """On the shelf below the ladder of the first Silver Cave room, which has no encounter tile. The only ways
    off it are the ladder and the ledge hop down to the cave floor."""
    return SimpleNamespace(map=data.map_ids['SILVER_CAVE_ROOM_1'], x=10, y=16, badges=0xFF, party=party, stored=(),
                           items=(), objects=(), in_battle=0, frame=0, event_flags=b'')


def region(policy, mid, x, y):
    return policy.nav.regions.memberships(mid, (x, y), True, True)


def test_a_shelf_without_encounter_tiles_trains_on_the_floor_its_ledge_leads_to(data):
    """A Silver run stood here on a walk to train, was told to wait for the map to load, and backed out of
    the wait again and again."""
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    policy = policy_for(data)
    snapshot = on_the_silver_cave_shelf(data, mon(60))
    points = training.walk_points(policy, snapshot, snapshot.map)
    assert points
    regions = {frozenset(region(policy, snapshot.map, x, y)) for x, y, _ in points}
    assert len(regions) == 1 and regions != {frozenset(region(policy, snapshot.map, 10, 16))}
    goal = training.walk_goal(policy, snapshot, Goal, lambda: 'Train')
    assert goal.label == 'Train' and (goal.x, goal.y) in {point[:2] for point in points}


def walk_to_train(data, policy, snapshot):
    """Walk the training goal's own steps to the first encounter tile and return the ledge hops on the way, as
    (x, y, direction). A step the cartridge refuses fails the test."""
    from pokesim.gen2 import training
    from pokesim.gen2.navigation import DIRS, OPPOSITE, WALLS, blocked_side
    from pokesim.gen2.policy import Goal
    entry, hops = data.maps[snapshot.map], []
    tiles = {point[:2] for point in training.walk_points(policy, snapshot, snapshot.map)}
    for _ in range(100):
        if (snapshot.x, snapshot.y) in tiles:
            return hops
        goal = training.walk_goal(policy, snapshot, Goal, lambda: 'Train', map_name=entry['constant'])
        assert goal.label == 'Train' and (goal.x, goal.y) in tiles
        path = policy.nav.toward(snapshot, snapshot.map, [(goal.x, goal.y)], surf=True)
        assert path, (snapshot.x, snapshot.y)
        button, (dx, dy) = path[0], DIRS[path[0]]
        here = entry['collision'][snapshot.y * entry['width'] + snapshot.x]
        hop = here & 0xF0 == 0xA0 and button in WALLS[here & 7]
        if hop:
            hops.append((snapshot.x, snapshot.y, button))
        x, y = snapshot.x + dx * (1 + hop), snapshot.y + dy * (1 + hop)
        there = entry['collision'][y * entry['width'] + x]
        assert policy.nav.passable(there) and (x, y) not in {row[1:] for row in snapshot.objects}
        assert hop or not blocked_side(here, button) and not blocked_side(there, OPPOSITE[button])
        snapshot.x, snapshot.y = x, y
    raise AssertionError('No encounter tile reached')


def test_the_walk_off_the_shelf_hops_the_ledge_and_reaches_a_tile(data):
    policy = policy_for(data)
    snapshot = on_the_silver_cave_shelf(data, mon(60))
    assert walk_to_train(data, policy, snapshot) == [(10, 16, 'down')]
    assert region(policy, snapshot.map, snapshot.x, snapshot.y) != region(policy, snapshot.map, 10, 16)


@pytest.mark.parametrize('y', [15, 16])
def test_a_person_on_one_ledge_tile_sends_the_walk_over_the_next(data, y):
    """Two ledge tiles of Route 45 hop down to the same grass, and a Hiker can stand on the first. The walk
    knew only that one, found no route and paced between two tiles."""
    policy = policy_for(data)
    snapshot = on_the_silver_cave_shelf(data, mon(60))
    snapshot.map, snapshot.x, snapshot.y = data.map_ids['ROUTE_45'], 11, y
    snapshot.objects = ((1, 10, 16),)
    assert walk_to_train(data, policy, snapshot) == [(11, 16, 'down')]
    # With the first one free, the walk takes it as before.
    snapshot.x, snapshot.y, snapshot.objects = 10, 16, ()
    assert walk_to_train(data, policy, snapshot) == [(10, 16, 'down')]


@pytest.mark.parametrize('ledges_only', [False, True], ids=['still loading', 'no route'])
def test_the_shelf_waits_while_the_map_loads_or_no_way_leads_off_it(data, ledges_only):
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    policy = policy_for(data)
    snapshot = on_the_silver_cave_shelf(data, mon(60))
    grid = data.maps[snapshot.map]['collision']
    if ledges_only:
        # Every ledge, ladder and door is a wall. The player's own ledge tile stays, with a wall to land on.
        width = data.maps[snapshot.map]['width']
        kept = grid[16 * width + 10]
        grid = [7 if tile & 0xF0 == 0xA0 or 0x60 <= tile <= 0x7F else tile for tile in grid]
        grid[16 * width + 10], grid[18 * width + 10] = kept, 7
    else:
        grid = [7] * len(grid)
    policy.nav.regions.observe(snapshot.map, grid)
    assert training.walk_points(policy, snapshot, snapshot.map) == []
    goal = training.walk_goal(policy, snapshot, Goal, lambda: 'Train')
    assert goal.label == 'Wait for the training map to finish loading' and (goal.x, goal.y) == (10, 16)


def test_ground_with_encounter_tiles_of_its_own_never_trains_past_a_ledge(data):
    from pokesim.gen2 import training
    from pokesim.gen2.collection import encounter_points
    policy = policy_for(data)
    snapshot = on_the_silver_cave_shelf(data, mon(60))
    for mid in training.wild_levels(policy):
        snapshot.map, own = mid, {}
        for point in encounter_points(policy, snapshot, mid, 'grass'):
            for label in region(policy, mid, *point[:2]):
                own.setdefault(label, []).append(point)
        for points in own.values():
            snapshot.x, snapshot.y, _ = points[0]
            assert training.walk_points(policy, snapshot, mid) == points, data.maps[mid]['constant']


def test_a_hunt_mid_jump_aims_at_a_tile_instead_of_giving_up(data):
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import SITE
    policy = policy_for(data)
    snapshot = mid_jump_outside_silver_cave(data, mon(60, moves=()))
    # A search of the grass here, and one of the cave floor beyond.
    for name in ('SILVER_CAVE_OUTSIDE', SITE):
        goal = collection.hunt(policy, snapshot, Goal, target=dict(rows(data, name)[0], started=0), label='Search')
        assert goal is not None and goal.key == 'collection_hunt', name


def test_gen1_training_sites_have_wild_tables_and_tiles():
    """Gen 1 walks pick any reachable tile among all of a map's encounter tiles, so each site needs rows and tiles."""
    from pokesim.policies.collection import DATA, _training_tiles, evolution_training_targets, training_targets
    from pokesim.policies.progression import GYMS, training_goal
    from pokesim.strategy_data import MAPS
    for version, table in DATA['versions'].items():
        grass = {row['map'] for sources in table.values() for row in sources if row['method'] == 'grass'}
        routes = {(row[6],) if isinstance(row[6], str) else row[6] for row in GYMS}
        for place in {name for route in routes for name in route} | {'ROUTE_23', 'POKEMON_MANSION_1F'}:
            assert MAPS[place] in grass, (version, place)
            assert training_goal('x', place, '', place).targets, (version, place)
        for level in range(2, 101):
            for targets in (training_targets(version, level), evolution_training_targets(version, level)):
                for map_id in {target[0] for target in targets}:
                    assert map_id in grass and _training_tiles(map_id), (version, level, map_id)


def test_the_last_gym_trains_on_ground_as_strong_as_the_gym_before_it():
    # Route 21's wild Pokémon are about six levels below the Mansion's, so the team that had just trained for
    # Blaine there earned less per battle for Giovanni.
    from pokesim.policies.collection import DATA
    from pokesim.policies.progression import GYMS
    from pokesim.strategy_data import MAPS
    for version, table in DATA['versions'].items():
        def mean(place, table=table):
            levels = [row['level'] for sources in table.values() for row in sources
                      if row['method'] == 'grass' and row['map'] == MAPS[place]]
            return sum(levels) / len(levels)
        blaine, giovanni = (row[6] for row in GYMS[-2:])
        assert giovanni == 'POKEMON_MANSION_1F'
        assert mean(giovanni) >= mean(blaine), version
