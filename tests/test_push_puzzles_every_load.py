"""Every Strength puzzle the policies carry, from every load state its flags allow.

A case starts on one entry of the floor, with one combination of the puzzle's flags set and every boulder without
a toggle on its load square, and plays the policy's own pushes to the end. An entry in a pocket that no boulder
can be pushed from asks for no push, or for the floor reset where the policy has one. An independent search over
every push sequence found no flag that a pocket entry can set.
"""
import itertools
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.gen2 import quests, ruins
from pokesim.gen2.navigation import DIRS as GEN2_DIRS
from pokesim.gen2.policy.state import Goal
from pokesim.gen2.policy.story import BLACKTHORN_GYM_HOLES, CIANWOOD_GYM_PUSHES, ICE_PATH_HOLES, StoryPart
from pokesim.gen2.puzzles import push_plan
from pokesim.policies.gates import BOULDER_SWITCHES
from pokesim.policies.navigation import DIRS, SEAFOAM_HOLES, Navigator
from pokesim.policies.puzzles import BoulderPlanner, seafoam_current_task
from pokesim.strategy_data import DATA, MAPS, WORLD
from test_collection import state
from test_strategy import flags, mon

FIRST = 'EVENT_SEAFOAM4_BOULDER1_DOWN_HOLE'
SECOND = 'EVENT_SEAFOAM4_BOULDER2_DOWN_HOLE'
SWITCHES = {(MAPS[name], x, y): flag for name, flag, x, y in BOULDER_SWITCHES}
VR3_HOLE = (MAPS['VICTORY_ROAD_3F'], 23, 15)
VR1 = 'EVENT_VICTORY_ROAD_1_BOULDER_ON_SWITCH'
VR2_1 = 'EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH1'
VR2_2 = 'EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH2'
VR3_1 = 'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH1'
VR3_2 = 'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2'
# The square outside the first floor's entrance, the goal of a trip back south.
SOUTH = ((MAPS['ROUTE_23'], 4, 31),)


def toggle(room, name):
    """The toggle bit and object index of the object whose name ends in ``name``."""
    index = next(i for i, obj in enumerate(WORLD[room]['objects']) if obj[4].endswith(name))
    return DATA['toggle_objects'].index([room, index]), index


def entries(room):
    return sorted({tuple(warp[:2]) for warp in WORLD[room]['warps']})


def play(room, entry, done, hide, pick, limit=600):
    """Push as ``pick`` asks from ``entry`` until it asks for no push. Returns (flags set, how it ended)."""
    done = set(done)
    hidden = bytearray(64)
    for bit in hide:
        hidden[bit // 8] |= 1 << (bit % 8)
    objects = WORLD[room]['objects']
    nav = Navigator()
    nav.live_map = room
    nav.live_positions = [tuple(obj[:2]) for obj in objects]
    planner = BoulderPlanner()
    s = state(map=room, x=entry[0], y=entry[1], party=(mon(moves=(57, 70)),), event_flags=flags(*done),
              hidden_objects=bytes(hidden))
    for _ in range(limit):
        nav.update_story(s)
        direction = pick(planner, s, nav)
        if direction is None:
            return done, 'no push'
        dx, dy = DIRS[direction]
        dest = s.x + dx, s.y + dy
        if (room, *dest) in SEAFOAM_HOLES or (room, *dest) == VR3_HOLE:
            return done, 'walked into a hole'
        shown = [i for i, obj in enumerate(objects) if (room, obj[0], obj[1]) not in nav.cleared_objects]
        index = next((i for i in shown if nav.live_positions[i] == dest and objects[i][2] == 'SPRITE_BOULDER'), None)
        if index is not None:
            ahead = dest[0] + dx, dest[1] + dy
            if ahead in [nav.live_positions[i] for i in shown if i != index]:
                return done, 'pushed into another object'
            nav.live_positions[index] = ahead
            here = (room, *ahead)
            if here in SEAFOAM_HOLES or here == VR3_HOLE:
                done.add({(3, 16): FIRST, (6, 16): SECOND}.get(ahead, VR3_2))
                bit = DATA['toggle_objects'].index([room, index])
                hidden[bit // 8] |= 1 << (bit % 8)
            elif here in SWITCHES:
                done.add(SWITCHES[here])
        s = replace(s, x=dest[0], y=dest[1], frame=s.frame + 32, event_flags=flags(*done),
                    hidden_objects=bytes(hidden))
    return done, 'step limit'


def current_pick(planner, s, nav):
    """The current floor's hook: the task's boulder, routed by the planner."""
    task = seafoam_current_task(s, nav)
    return planner.route(s, nav, task) if task else None


def test_the_current_floor_fills_both_holes_from_every_load_state():
    """The two entries that reach the boulders fill both holes from every flag combination, with the boulder
    that fell hidden or back on the floor and the boulders from the floor above hidden or shown."""
    room = MAPS['SEAFOAM_ISLANDS_B3F']
    fell = {FIRST: toggle(room, 'BOULDER2')[0], SECOND: toggle(room, 'BOULDER3')[0]}
    above = [toggle(room, name)[0] for name in ('BOULDER5', 'BOULDER6')]
    reach = {(5, 12), (8, 6)}
    wrong = []
    for entry in entries(room):
        for start in ((), (FIRST,), (SECOND,), (FIRST, SECOND)):
            for fallen_shown, above_shown in itertools.product((False, True), repeat=2):
                hide = ([] if fallen_shown else [fell[flag] for flag in start]) + ([] if above_shown else above)
                done, ended = play(room, entry, start, hide, current_pick)
                want = {FIRST, SECOND} if entry in reach else set(start)
                if done != want or ended != 'no push':
                    wrong.append((entry, start, fallen_shown, above_shown, sorted(done), ended))
    assert wrong == []


def switch_pick(planner, s, nav):
    """The switch puzzle's hook: a push onto an open switch, else a push that opens a way toward the goal."""
    return planner.switch_push(s, nav)[1] or planner.exit_push(s, nav, SOUTH)[1]


# The switches each entry reaches, as the independent search over every push sequence found them. The second
# floor's second switch takes the boulder that falls through the third floor's hole, so it counts only once
# that hole is filled. The other second-floor entries are pockets.
SWITCH_REACH = {
    'VICTORY_ROAD_1F': {(1, 1): {VR1}, (8, 17): {VR1}, (9, 17): {VR1}},
    'VICTORY_ROAD_2F': {(0, 8): {VR2_1, VR2_2}, (1, 1): {VR2_1, VR2_2}, (23, 7): {VR2_2}, (22, 16): {VR2_2}},
    'VICTORY_ROAD_3F': {(2, 0): {VR3_1, VR3_2}, (23, 7): {VR3_1, VR3_2}, (26, 8): {VR3_1, VR3_2},
                        (27, 15): {VR3_1, VR3_2}},
}


@pytest.mark.parametrize('name', list(SWITCH_REACH))
def test_each_switch_floor_sets_every_switch_its_entry_reaches(name):
    """From every entry, and on the second floor the square the hole drops onto, with every combination of the
    floor's switches set (and on the second floor the third floor's hole), the run sets every switch the entry
    reaches. The east corridor of the third floor with its hole filled needs the push that opens a way first."""
    room = MAPS[name]
    mine = [flag for floor, flag, _, _ in BOULDER_SWITCHES if floor == name]
    relevant = list(dict.fromkeys(mine + ([VR3_2] if name == 'VICTORY_ROAD_2F' else [])))
    dropped = toggle(MAPS['VICTORY_ROAD_2F'], 'BOULDER3')[0]
    fallen = toggle(MAPS['VICTORY_ROAD_3F'], 'BOULDER4')[0]
    starts = entries(room) + ([(22, 16)] if name == 'VICTORY_ROAD_2F' else [])
    wrong = []
    for entry in starts:
        for combo in itertools.product((False, True), repeat=len(relevant)):
            start = {flag for flag, on in zip(relevant, combo) if on}
            done, ended = play(room, entry, start, [fallen] if VR3_2 in start else [dropped], switch_pick)
            reach = SWITCH_REACH[name].get(entry, set())
            if VR3_2 not in start:
                reach = reach - {VR2_2}
            if done != start | reach or ended != 'no push':
                wrong.append((entry, sorted(start), sorted(done), ended))
    assert wrong == []


def blockers(data, entry, done):
    """Squares of the floor's people and other fixed objects, without the ones a set flag hides."""
    return [(obj['x'], obj['y']) for obj in entry['objects']
            if obj['sprite'] != 'SPRITE_BOULDER' and obj['kind'] != 'OBJECTTYPE_ITEMBALL'
            and not (obj['event'] in data.events and obj['event'] in done)]


def push(data, entry, player, positions, goal, done=()):
    """Make the push ``goal`` asks for and return the square the player ends on. The push must be one the player
    can walk to from ``player`` and make, with the floor's boulders at ``positions`` (object index: square)."""
    dx, dy = GEN2_DIRS[goal.face]
    stone = (goal.x + dx, goal.y + dy)
    index = next(i for i, point in positions.items() if point == stone)
    order = sorted(positions)
    ahead = (stone[0] + dx, stone[1] + dy)
    plan = push_plan(list(entry['collision']), entry['width'], entry['height'], data.permissions, player,
                     tuple(positions[i] for i in order), order.index(index), ahead,
                     obstacles=blockers(data, entry, done))
    assert plan == [((goal.x, goal.y), goal.face)], (player, goal)
    positions[index] = ahead
    return stone


class Floor:
    """The parts of the Generation II policy that its hole puzzles read."""
    boulder = StoryPart.boulder
    reset_puzzle_goal = StoryPart.reset_puzzle_goal

    def __init__(self, data):
        self.data = data
        self.nav = SimpleNamespace(objects={}, collision=lambda snapshot, memory: list(
            data.maps[snapshot.map]['collision']))
        self.puzzle_cache, self.resetting_puzzle = {}, None

    def stage(self, goal):
        return goal

    def story_place(self, place, title, key=None):
        return Goal(key or place, title, '', 0, 0)


def fill_holes(data, name, holes, prefix, start, done):
    """Play the story's hole order on ``name`` from ``start``. Returns (flags set, how it ended)."""
    floor, room = Floor(data), data.map_ids[name]
    entry = data.maps[room]
    known = floor.nav.objects.setdefault(room, {})
    openings = {(entry['warps'][warp - 1]['x'], entry['warps'][warp - 1]['y']) for _, warp in holes}
    done, player = set(done), start
    for _ in range(100):
        snapshot = SimpleNamespace(map=room, x=player[0], y=player[1], event=done.__contains__)
        goal = None
        for number, warp in holes:
            if prefix + str(number) not in done:
                goal = floor.boulder(snapshot, SimpleNamespace(memory=None), name, prefix + str(number), warp)
                if goal:
                    break
        if goal is None:
            return done, 'done'
        if goal.key.startswith('reset_'):
            return done, goal.key
        positions = {index: known.get(index, (obj['x'], obj['y'])) for index, obj in enumerate(entry['objects'], 1)
                     if obj['sprite'] == 'SPRITE_BOULDER' and obj['event'] not in done}
        player = push(data, entry, player, positions, goal, done)
        known.update(positions)
        fell = [index for index, point in positions.items() if point in openings]
        assert len(fell) <= 1
        for index in fell:
            assert entry['objects'][index - 1]['event'] == goal.key[len('push_'):]
            done.add(goal.key[len('push_'):])
    return done, 'step limit'


# Entries that no boulder can be pushed from. The policy asks for the floor reset there.
HOLE_POCKETS = {'ICE_PATH_B1F': {7, 8}}


@pytest.mark.parametrize('name, holes, prefix', [
    ('ICE_PATH_B1F', ICE_PATH_HOLES, 'EVENT_BOULDER_IN_ICE_PATH_'),
    ('BLACKTHORN_GYM_2F', BLACKTHORN_GYM_HOLES, 'EVENT_BOULDER_IN_BLACKTHORN_GYM_'),
])
def test_each_hole_floor_fills_every_hole_from_every_load_state(real_data, name, holes, prefix):
    entry = real_data.maps[real_data.map_ids[name]]
    events = [prefix + str(number) for number, _ in holes]
    openings = {warp for _, warp in holes}
    wrong = []
    for number, warp in enumerate(entry['warps'], 1):
        if number in openings:
            continue
        for combo in itertools.product((False, True), repeat=len(events)):
            start = {event for event, on in zip(events, combo) if on}
            done, ended = fill_holes(real_data, name, holes, prefix, (warp['x'], warp['y']), start)
            if number in HOLE_POCKETS.get(name, ()) and start != set(events):
                ok = done == start and ended.startswith('reset_')
            else:
                ok = done == set(events) and ended == 'done'
            if not ok:
                wrong.append((number, sorted(start), sorted(done), ended))
    assert wrong == []


def boulders(data, entry):
    return {index: (obj['x'], obj['y']) for index, obj in enumerate(entry['objects'], 1)
            if obj['sprite'] == 'SPRITE_BOULDER'}


def test_the_cianwood_pushes_open_the_gym_from_every_entry(real_data):
    """The gym puts its boulders back on every visit, so each visit starts from the load squares."""
    entry = real_data.maps[real_data.map_ids['CIANWOOD_GYM']]
    for warp in entry['warps']:
        positions, player = boulders(real_data, entry), (warp['x'], warp['y'])
        loads = dict(positions)
        while True:
            # The story's pick: the first push whose boulder is still on its load square.
            asked = next((Goal('push', '', 'CIANWOOD_GYM', *stand, face) for point, stand, face in CIANWOOD_GYM_PUSHES
                          if positions[next(i for i, p in loads.items() if p == point)] == point), None)
            if asked is None:
                break
            player = push(real_data, entry, player, positions, asked)


def test_the_union_cave_passage_opens_from_its_push_square(real_data):
    """The walk to the push square may cross other floors, so the pushes start on it."""
    cave = real_data.map_ids['UNION_CAVE_B1F']
    entry = real_data.maps[cave]
    positions = boulders(real_data, entry)
    policy = SimpleNamespace(data=real_data, nav=SimpleNamespace(objects={cave: positions}))
    snapshot = SimpleNamespace(map=cave, objects=[], event=lambda name: 'OMANYTE' not in name)
    goal = ruins.journey(policy, snapshot, Goal)
    player, pushes = (goal.x, goal.y), 0
    while goal.key == 'push_alph_passage':
        player, pushes = push(real_data, entry, player, positions, goal), pushes + 1
        goal = ruins.journey(policy, snapshot, Goal)
    assert pushes and goal.key == 'alph_omanyte'


def test_the_union_cave_goal_writes_nothing_on_the_map(real_data):
    """The goal list asks for the goal without a decision, so asking must leave the known objects alone."""
    cave = real_data.map_ids['UNION_CAVE_B1F']
    policy = SimpleNamespace(data=real_data, nav=SimpleNamespace(objects={}))
    seen = boulders(real_data, real_data.maps[cave])
    snapshot = SimpleNamespace(map=cave, objects=[(index, x + 1, y) for index, (x, y) in seen.items()],
                               event=lambda name: 'OMANYTE' not in name)
    assert ruins.journey(policy, snapshot, Goal).key == 'push_alph_passage'
    assert policy.nav.objects == {}


@pytest.mark.parametrize('leaving', [(7, 11), (17, 15)])
def test_the_well_boulder_opens_each_way_out_from_its_push_square(real_data, leaving):
    """The boulder goes back to its place on every visit. With the way out shut, the pushes open it. Strength
    comes after the well is cleared, and the script that clears it sends the Rockets, Kurt and the Slowpokes
    away together, so the well has one load state."""
    well = real_data.map_ids['SLOWPOKE_WELL_B1F']
    entry = real_data.maps[well]
    done = {'EVENT_SLOWPOKE_WELL_ROCKETS', 'EVENT_SLOWPOKE_WELL_KURT', 'EVENT_SLOWPOKE_WELL_SLOWPOKES'}
    positions = boulders(real_data, entry)
    policy = SimpleNamespace(data=real_data, memory=None, nav=SimpleNamespace(
        objects={well: positions}, local=lambda *args, **kwargs: None))
    snapshot = SimpleNamespace(map=well, objects=[])
    goal = quests.well_boulder(policy, snapshot, Goal, leaving)
    player, pushes = (goal.x, goal.y), 0
    while goal is not None:
        player, pushes = push(real_data, entry, player, positions, goal, done), pushes + 1
        goal = quests.well_boulder(policy, snapshot, Goal, leaving)
    assert pushes
