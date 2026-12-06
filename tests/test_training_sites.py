"""Every map a training or hunting walk can head for has wild Pokémon in the cartridge's table, within reach."""
import os
from types import SimpleNamespace

import pytest


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    from pokesim.gen2.data import GameData
    return GameData.load(directory, request.param)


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
                           items=(), event=lambda name: False)


def at_mr_pokemons_house(data, *party):
    """Where a Gold run stood for hours once the Exp. Share errand ended (#359), with every Johto badge."""
    mid = data.map_ids['MR_POKEMONS_HOUSE']
    door = data.maps[mid]['warps'][0]
    return SimpleNamespace(map=mid, x=door['x'], y=door['y'], badges=0xFF, party=party, stored=(), items=())


def mid_jump_outside_silver_cave(data, *party):
    """Halfway down the left ledge at (21, 20) outside the Silver Cave Pokémon Center.

    In a ledge jump the coordinates read the wall tile jumped over until the player lands. A Crystal
    postgame run found no route to Mt. Silver from there, ended training, and stood down one trainee
    after another (#376).
    """
    mid = data.map_ids['SILVER_CAVE_OUTSIDE']
    entry = data.maps[mid]
    assert entry['collision'][20 * entry['width'] + 21] == 0xA1
    return SimpleNamespace(map=mid, x=20, y=20, badges=0xFF, party=party, stored=(), items=(), objects=())


def in_the_silver_cave_center(data, *party):
    """On the door mat of the Pokémon Center outside Mt. Silver, where a postgame training stint starts
    after each heal."""
    mid = data.map_ids['SILVER_CAVE_POKECENTER_1F']
    door = data.maps[mid]['warps'][0]
    return SimpleNamespace(map=mid, x=door['x'], y=door['y'], badges=0xFF, party=party, stored=(), items=(),
                           objects=())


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


def test_a_room_2_walk_from_the_silver_cave_center_reaches_an_encounter_tile(data):
    """A trainee over the Room 2 line walks Room 2 (note 2.2). From the Pokémon Center the walk aims at a
    floor tile of Room 2 it has a route to, through Room 1."""
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    policy = policy_for(data)
    snapshot = in_the_silver_cave_center(data, mon(60))
    room = data.map_ids['SILVER_CAVE_ROOM_2']
    points = training.walk_points(policy, snapshot, room)
    assert points
    goal = training.walk_goal(policy, snapshot, Goal, lambda: 'Train', map_name='SILVER_CAVE_ROOM_2')
    assert goal.map_name == 'SILVER_CAVE_ROOM_2' and (goal.x, goal.y) in {point[:2] for point in points}
    route = policy.nav.regions.route(snapshot, room, [(goal.x, goal.y)], cut=True, surf=True)
    assert route and data.map_ids[training.SITE] in {step[1][0] for step in route}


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
    # Standing each pick down walks the picker through every fallback it can return from here: at most both rooms,
    # then SITES others.
    while (place := training.site(policy, snapshot, dict(project), trainee)) is not None:
        assert place not in seen and len(seen) < 2 + training.SITES
        seen.append(place)
        mid = data.map_ids[place]
        assert rows(data, place), place
        assert training.walk_points(policy, snapshot, mid), place
        stand_down(policy, site_key(mid, training.identity(trainee)))
    assert seen and 'SILVER_CAVE_ROOM_3' not in seen
    if project:
        assert seen[0] == 'VICTORY_ROAD'
    assert training.site(policy_for(data), snapshot, dict(project), mon(100)) is None


def test_a_trainee_walks_room_2_from_its_line_and_room_1_below_it(data):
    """Note 2.2: the trainee's own level picks the room, whatever the party's best. Room 2 from its line, its top
    wild level plus LEAD_MARGIN, and Room 1 below it. Room 2 standing down for the trainee sends it back to Room 1."""
    from pokesim.gen2 import training
    from pokesim.gen2.standdown import site_key, stand_down
    policy = policy_for(data)
    room_2 = data.map_ids['SILVER_CAVE_ROOM_2']
    line = training.wild_levels(policy)[room_2] + training.LEAD_MARGIN
    best = mon(100, trainer_id=9)
    for level, room in ((line, 'SILVER_CAVE_ROOM_2'), (line - 1, training.SITE)):
        trainee = mon(level)
        assert training.site(policy, in_the_silver_cave_center(data, trainee, best), {}, trainee) == room
    trainee = mon(line)
    stand_down(policy, site_key(room_2, training.identity(trainee)))
    assert training.site(policy, in_the_silver_cave_center(data, trainee, best), {}, trainee) == training.SITE


@pytest.mark.parametrize('level', [30, 52])
def test_the_fallback_skips_room_3_and_picks_the_highest_wild_level_the_trainee_outlevels(data, level):
    """G5: with Room 1 and Room 2 standing down for the trainee, the fallback never walks Room 3, and it orders the
    rest by the trainee's level, not the party's best."""
    from pokesim.gen2 import training
    from pokesim.gen2.standdown import site_key, stand_down
    policy = policy_for(data)
    trainee = mon(level)
    snapshot = in_the_silver_cave_center(data, trainee, mon(100, trainer_id=9))
    rooms = {data.map_ids[name] for name in (training.SITE, 'SILVER_CAVE_ROOM_2', 'SILVER_CAVE_ROOM_3')}
    for name in (training.SITE, 'SILVER_CAVE_ROOM_2'):
        stand_down(policy, site_key(data.map_ids[name], training.identity(trainee)))
    place = training.site(policy, snapshot, {}, trainee)
    top = training.wild_levels(policy)
    outlevelled = [top[mid] for mid in top
                   if mid not in rooms and top[mid] <= level and training.walk_points(policy, snapshot, mid)]
    assert place != 'SILVER_CAVE_ROOM_3' and top[data.map_ids[place]] == max(outlevelled)


def walker(level, trainer_id=1, held=0):
    """A party member the training journey can walk with, unhurt and holding ``held``."""
    row = mon(level, trainer_id)
    for name, value in dict(gender='Male', hp=100, max_hp=100, status=0, pp=(35, 15, 0, 0), held_item=held,
                            friendship=70, stat_exp=(0,) * 5, box=None, position=0).items():
        setattr(row, name, value)
    return row


def test_a_move_to_room_2_starts_a_stint_without_room_1s_experience(data):
    """G4: experience in Room 1 says nothing of Room 2. A trainee that crosses the Room 2 line and then goes a whole
    stint there without experience stands Room 2 down for itself alone, and walks Room 1 again."""
    from pokesim.gen2 import kinds, training
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import site_key, standing_down
    policy = policy_for(data)
    policy.storage_goal = lambda snapshot: Goal('storage', 'PC', 'GOLDENROD_POKECENTER_1F', 1, 1, 'up')
    policy.release_target = lambda snapshot: None
    room_1, room_2 = data.map_ids[training.SITE], data.map_ids['SILVER_CAVE_ROOM_2']
    line = training.wild_levels(policy)[room_2] + training.LEAD_MARGIN
    trainee = walker(line - 1, held=data.items['EXP_SHARE'])
    snapshot = in_the_silver_cave_center(data, trainee)
    for name, value in dict(pockets={'items': [], 'balls': []}, daycare=(None, None), egg_ready=False,
                            owned=set(range(1, 252)), money=50000, box_counts=(5,) * 14, active_box=0, can_catch=True,
                            hall_of_fame_count=3, event=lambda name: True).items():
        setattr(snapshot, name, value)
    key = training.identity(trainee)
    policy.collection['training'] = kinds.project({'identity': key, 'target': trainee.species, 'item': None,
                                                   'species': trainee.species, 'terminal': True, 'level_goal': 100})
    clock = SimpleNamespace(byte=lambda name: 1 if name == 'wTimeOfDay' else 0, memory=None)

    def plan():
        policy.goal = training.journey(policy, snapshot, clock, Goal, terminal=True)
        return policy.goal

    assert plan().map_name == training.SITE
    training.observe(policy, snapshot)
    policy.decisions += 1
    trainee.experience += 500
    training.observe(policy, snapshot)
    assert policy.collection['training'].get('gained')
    trainee.level = line
    assert plan().map_name == 'SILVER_CAVE_ROOM_2'
    assert not policy.collection['training'].get('gained')
    for _ in range(20000):
        if policy.collection['training'] is None:
            break
        policy.decisions += 1
        training.observe(policy, snapshot)
    assert policy.collection['training'] is None
    assert standing_down(policy, site_key(room_2, key)) and not standing_down(policy, site_key(room_1, key))
    assert training.site(policy, snapshot, {}, trainee) == training.SITE
    other = mon(line, trainer_id=2)
    assert training.site(policy, in_the_silver_cave_center(data, other), {}, other) == 'SILVER_CAVE_ROOM_2'


def test_a_stint_without_experience_fails_its_site_for_its_trainee_only(data):
    """G4: the stand-down names the trainee, so the next trainee may still take the same walk."""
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
    key = site_key(road, training.identity(first))
    assert standing_down(policy, key)
    assert policy.monitor_tables[STAND_DOWNS][key] == 1
    assert training.site(policy, snapshot, {'map': 'VICTORY_ROAD'}, first) not in {None, 'VICTORY_ROAD'}
    assert training.site(policy, snapshot, {'map': 'VICTORY_ROAD'}, second) == 'VICTORY_ROAD'


def test_a_stint_that_gained_keeps_its_site(data):
    from pokesim.gen2 import training
    from pokesim.gen2.standdown import site_key, standing_down
    policy = policy_for(data)
    identity = [1, [0] * 5]
    project = {'site': 'VICTORY_ROAD', 'gained': True, 'identity': identity}
    training.site_failed(policy, project)
    assert not standing_down(policy, site_key(data.map_ids['VICTORY_ROAD'], identity))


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
    assert not standing_down(policy, site_key(data.map_ids['VICTORY_ROAD'], training.identity(trainee)))


def test_a_reload_for_lack_of_progress_fails_the_site_of_a_stint_without_experience(data):
    """A walk with no route ends in a reload, and that reload counts as a failed attempt at the site."""
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import site_key, stalled_objectives, train_key
    policy = policy_for(data)
    policy.goal = Goal('collection_train', 'Train', 'VICTORY_ROAD', 1, 1)
    identity = [1, [0] * 5]
    policy.collection['training'] = {'identity': identity, 'site': 'VICTORY_ROAD'}
    keys = set(stalled_objectives(policy)['keys'])
    assert {train_key(identity), site_key(data.map_ids['VICTORY_ROAD'], identity)} <= keys
    policy.collection['training']['gained'] = True
    assert site_key(data.map_ids['VICTORY_ROAD'], identity) not in stalled_objectives(policy)['keys']


@pytest.mark.parametrize('room', ['SILVER_CAVE_ROOM_1', 'SILVER_CAVE_ROOM_2'])
def test_a_trainee_mid_jump_keeps_its_site(data, room):
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    policy = policy_for(data)
    line = training.wild_levels(policy)[data.map_ids['SILVER_CAVE_ROOM_2']] + training.LEAD_MARGIN
    trainee = mon(line if room == 'SILVER_CAVE_ROOM_2' else line - 1)
    snapshot = mid_jump_outside_silver_cave(data, trainee)
    assert training.site(policy, snapshot, {}, trainee) == room
    goal = training.walk_goal(policy, snapshot, Goal, lambda: 'Train', map_name=room)
    assert goal is not None and goal.map_name == room
    # Once landed, the walk judges the route again.
    landed = mid_jump_outside_silver_cave(data, trainee)
    landed.x = 19
    assert training.walk_points(policy, landed, data.map_ids[room])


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
