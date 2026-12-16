"""Every goal a lead-owning journey returns names who owns the party's lead (policy/state.py Goal.lead).

The level reorder (Policy.level_lead) should learn who holds the lead from the goal it runs, not from key
lists kept beside each journey. Each owning journey stamps its goals at its exit: 'roam' for the roaming
beasts, 'static' for the static legendary quest, 'tower' for a prepared Battle Tower challenge and 'train'
for a training step. A goal no journey owns keeps None, the default rule.

Each walk drives one journey through every return that hands back a goal. A guard per journey checks that
the walk ran each of those returns, so a return added later fails its guard until a walk step or a skip
with its reason covers it.
"""
import ast
from collections import Counter
import inspect
import os
import sys
import textwrap
from types import SimpleNamespace

import pytest

from pokesim.gen2 import collection, quests, tower, training


def load(game):
    from pokesim.gen2.data import GameData
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, game)


@pytest.fixture(scope='module', params=['gold', 'crystal'])
def real_data(request):
    return load(request.param)


@pytest.fixture(scope='module')
def crystal():
    return load('crystal')


def mon(data, species, trainer, level=50, moves=(1, 0, 0, 0)):
    return SimpleNamespace(species=species, dex=species, level=level, moves=moves, pp=(10,) * len(moves), egg=False,
                           box=None, stats=(200, 100, 100, 100, 100, 100), trainer_id=trainer,
                           dvs=(trainer % 16, 0, 0, 0, 0), name=data.species[species]['name'], held_item=0, hp=200)


def boxed(row, position=0):
    row.box, row.position = 0, position
    return row


class Blank:
    """Raw memory that reads as zeros in every bank."""

    def __getitem__(self, index):
        return bytes(index[1].stop - index[1].start)


def nav():
    """Navigation that reaches every map in three maps and every tile it is asked about."""
    return SimpleNamespace(walk=lambda snapshot, target: [None] * 3, visits={},
                           local=lambda snapshot, targets, memory, surf=False: list(targets),
                           regions=SimpleNamespace(cleared_rocks={}, route=lambda snapshot, mid, targets, cut=False,
                                                   surf=False: list(targets)))


class Training:
    """The training journey, standing in: a training goal, or with ``menu`` set only that menu and no goal."""

    def __init__(self, monkeypatch):
        self.menu = None
        monkeypatch.setattr(training, 'begin', lambda policy, project, snapshot=None: project)
        monkeypatch.setattr(training, 'journey', self.journey)
        # The walk is built by the real training.walk_goal, which owns its lead, on one grass tile.
        monkeypatch.setattr(training, 'walk_points', lambda policy, snapshot, mid: [(2, 2, 0)])

    def journey(self, policy, snapshot, mem, Goal, *, terminal=False):
        if self.menu is not None:
            policy.menu = self.menu
            return None
        return training.walk_goal(policy, snapshot, Goal, lambda: 'Train the lead', map_name='ROUTE_36')


def step(steps, name, goal, key, owner, trip=None):
    """Record that the walk step ``name`` reached the goal ``key``, carrying ``trip``, and that ``owner`` owns its lead."""
    assert goal is not None and goal.key == key, f'walk step {name} reached {goal and goal.key}, not {key}'
    assert (goal.trip and goal.trip.key) == trip, f'walk step {name} carries {goal.trip and goal.trip.key}, not {trip}'
    steps.append((name, goal, owner))


def wrong_owners(steps):
    """(step, key, owner wanted, lead found) for each goal or trip whose lead is not its owner."""
    return [(name, part.key, owner, getattr(part, 'lead', None)) for name, goal, owner in steps
            for part in (goal, goal.trip) if part is not None and getattr(part, 'lead', None) != owner]


def value_returns(fn, after=None):
    """Each return of ``fn`` that hands back a value, as {label: line}, past the first line that holds ``after``.

    Nested functions are left out. A label is the function's name and the return's first source line, with
    its count when that line repeats."""
    lines, first = inspect.getsourcelines(fn)
    source = textwrap.dedent(''.join(lines))
    rows = source.splitlines()
    start = next(number for number, row in enumerate(rows, 1) if after in row) if after else 0
    found = []

    def visit(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            if (isinstance(child, ast.Return) and child.value is not None and child.lineno > start
                    and not (isinstance(child.value, ast.Constant) and child.value.value is None)):
                found.append((child.lineno, rows[child.lineno - 1].strip()))
            visit(child)

    visit(ast.parse(source).body[0])
    counts, seen, labels = Counter(text for _, text in found), Counter(), {}
    for line, text in sorted(found):
        seen[text] += 1
        labels[f'{fn.__name__}: {text}' + (f' #{seen[text]}' if counts[text] > 1 else '')] = line + first - 1
    return labels


def walked_returns(run, *targets):
    """Run ``run`` and give the returns of ``targets`` that hand back a value and never ran, as {label: line}.

    A target is a function, or a (function, marker) pair whose returns count only past the marker's line.
    Line events are kept for the targets' own frames, recursive calls included."""
    wanted, codes = {}, set()
    for target in targets:
        fn, after = target if isinstance(target, tuple) else (target, None)
        codes.add(fn.__code__)
        wanted.update({label: (fn.__code__, line) for label, line in value_returns(fn, after).items()})
    ran = set()

    def local(frame, event, arg):
        if event == 'line':
            ran.add((frame.f_code, frame.f_lineno))
        return local

    def tracer(frame, event, arg):
        return local if frame.f_code in codes else None

    previous = sys.gettrace()
    sys.settrace(tracer)
    try:
        run()
    finally:
        sys.settrace(previous)
    return {label: line for label, (code, line) in wanted.items() if (code, line) not in ran}


def unexplained(missing, skips):
    """The returns that never ran and no skip names, and the skips that name no such return or more than one.

    A skip key is a piece of the return's label."""
    loose = sorted(f'{label} (line {line})' for label, line in missing.items() if not any(part in label for part in skips))
    stale = sorted(part for part in skips if sum(part in label for label in missing) != 1)
    return loose, stale


# The legendary quest, with every static legendary owned and fought and every step before them done.
EVENTS = frozenset({'EVENT_RELEASED_THE_BEASTS', 'EVENT_GOT_MASTER_BALL_FROM_ELM', 'EVENT_GOT_TM08_ROCK_SMASH',
                    'EVENT_KOJI_ALLOWS_YOU_PASSAGE_TO_TIN_TOWER', 'EVENT_BEAT_SAGE_GAKU', 'EVENT_BEAT_SAGE_MASA',
                    'EVENT_BEAT_SAGE_KOJI', 'EVENT_FOUGHT_SUICUNE', 'EVENT_FOUGHT_LUGIA', 'EVENT_FOUGHT_HO_OH',
                    'EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER', 'EVENT_FOREST_IS_RESTLESS'})
OWNED = frozenset({243, 244, 245, 249, 250, 251})


def quest(data, drop=(), **fields):
    """A Policy on real data and a snapshot at the quest's end, with Raikou roaming Route 36. ``drop`` names the
    events not set, and ``fields`` replace the snapshot's."""
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(data)
    policy.nav = nav()
    policy.person = lambda snapshot, key, label, map_name, script: Goal(key, label, map_name, 9, 9, 'up')
    policy.storage_goal = lambda snapshot: Goal('collection_box', 'Use the PC', 'CHERRYGROVE_POKECENTER_1F', 1, 1)
    policy.returned = set()
    events = EVENTS - set(drop)
    snapshot = SimpleNamespace(party=[mon(data, 160, 1)], stored=[], box_counts=[0] * 14,
                               map=data.map_ids['CHERRYGROVE_CITY'], x=5, y=5, active_box=0, owned=set(OWNED),
                               roamers=({'species': 243, 'map': data.map_ids['ROUTE_36'], 'level': 40},),
                               can_catch=True, money=100000,
                               pockets={'balls': [(data.items['ULTRA_BALL'], 20)], 'items': []},
                               items=[(data.items['RAINBOW_WING'], 1), (data.items['SILVER_WING'], 1)]
                               + ([(data.items['GS_BALL'], 1)] if data.game == 'crystal' else []),
                               event=lambda name: name in events, badges=0xffff)
    for name, value in fields.items():
        setattr(snapshot, name, value)
    if snapshot.stored:
        snapshot.box_counts = [len(snapshot.stored)] + [0] * 13
    return policy, snapshot


def roam_walk(data, monkeypatch):
    """roamers() through the withdraw and lead swap setups, the search on the beast's map and toward it, and the
    lead's training."""
    from pokesim.gen2.policy import Goal
    steps, choice = [], {}
    monkeypatch.setattr(quests, 'roam_lead', lambda policy, snapshot, wanted: choice.get('lead'))
    monkeypatch.setattr(collection, 'encounter_points',
                        lambda policy, snapshot, mid, method, rare=False: [(3, 4, None), (6, 7, None)])
    Training(monkeypatch)

    def roamers(policy, snapshot):
        return quests.roamers(policy, snapshot, Goal, returned={243})

    sleeper = boxed(mon(data, 96, 20))
    choice['lead'] = (sleeper, 1)
    policy, snapshot = quest(data, stored=[sleeper])
    step(steps, 'roam withdraw', roamers(policy, snapshot), 'collection_activity_team', 'roam', 'collection_roam_shift')
    sleeper = mon(data, 96, 20)
    choice['lead'] = (sleeper, 1)
    policy, snapshot = quest(data, party=[mon(data, 160, 1), sleeper])
    step(steps, 'roam lead swap', roamers(policy, snapshot), 'collection_roam_lead', 'roam', 'collection_roam_shift')
    choice['lead'] = None
    policy, snapshot = quest(data, map=data.map_ids['ROUTE_36'])
    step(steps, 'roam hunt', roamers(policy, snapshot), 'collection_roam_hunt', 'roam')
    policy, snapshot = quest(data)
    step(steps, 'roam shift', roamers(policy, snapshot), 'collection_roam_shift', 'roam')
    trainee = mon(data, 96, 20, level=30)
    choice['lead'] = (trainee, 50)
    policy, snapshot = quest(data, party=[mon(data, 160, 1), trainee])
    policy.memory = Blank()
    step(steps, 'roam lead training', roamers(policy, snapshot), 'collection_train', 'train')
    return steps


def legends_walk(data, monkeypatch):
    """legends() through each return past the quest mark (quests.py, policy.legend_decision), each static setup
    and trip, the roamers and their training, and Celebi's trip before the mark."""
    from pokesim.gen2.policy import Goal
    crystal = data.game == 'crystal'
    steps, chance, choice = [], {}, {}
    monkeypatch.setattr(quests, 'sleep_chance', lambda policy, mon, species, level: chance.get(mon.species, 0.0))
    monkeypatch.setattr(quests, 'roam_lead', lambda policy, snapshot, wanted: choice.get('lead'))
    monkeypatch.setattr(quests, 'roam_search', lambda policy, snapshot, wanted, Goal:
                        Goal('collection_roam_shift', 'Search', 'ROUTE_36', 1, 1))
    monkeypatch.setattr(quests, 'make_room', lambda *args, **kwargs: None)
    monkeypatch.setattr(quests, 'holds_the_beasts', lambda policy, snapshot: True)
    Training(monkeypatch)

    def legends(policy, snapshot, returned=frozenset({243})):
        return quests.legends(policy, snapshot, Goal, returned=returned)

    if crystal:
        policy, snapshot = quest(data)
        policy.memory = Blank()
        step(steps, 'celebi trip', legends(policy, snapshot, {251}), 'legend_celebi', None)
    policy, snapshot = quest(data, can_catch=False)
    policy.no_room = lambda snapshot: False
    step(steps, 'box room', legends(policy, snapshot), 'collection_box', 'static')
    policy, snapshot = quest(data, drop={'EVENT_GOT_MASTER_BALL_FROM_ELM'})
    step(steps, 'master ball', legends(policy, snapshot), 'gift_master_ball', 'static')
    if not crystal:
        policy, snapshot = quest(data, drop={'EVENT_RELEASED_THE_BEASTS', 'EVENT_GOT_TM08_ROCK_SMASH'})
        step(steps, 'rock smash', legends(policy, snapshot), 'rock_smash', 'static')
        policy, snapshot = quest(data, drop={'EVENT_RELEASED_THE_BEASTS'}, party=[mon(data, 160, 1, moves=(249, 0, 0, 0))])
        step(steps, 'release rock', legends(policy, snapshot), 'collection_release_rock', 'static')
        policy, snapshot = quest(data, drop={'EVENT_RELEASED_THE_BEASTS'}, map=data.map_ids['BURNED_TOWER_B1F'])
        step(steps, 'release beasts', legends(policy, snapshot), 'release_beasts', 'static')
    policy, snapshot = quest(data, items=[(data.items['RAINBOW_WING'], 1)])
    step(steps, 'pewter wing', legends(policy, snapshot), 'pewter_wing', 'static')
    if crystal:
        trial = {'EVENT_FOUGHT_SUICUNE', 'EVENT_KOJI_ALLOWS_YOU_PASSAGE_TO_TIN_TOWER'}
        policy, snapshot = quest(data, drop=trial, map=data.map_ids['ECRUTEAK_TIN_TOWER_ENTRANCE'], x=5, y=7)
        step(steps, 'clear bell', legends(policy, snapshot), 'clear_bell', 'static')
        policy, snapshot = quest(data, drop=trial | {'EVENT_BEAT_SAGE_GAKU'})
        step(steps, 'sage', legends(policy, snapshot), 'sage_gaku', 'static')
        policy, snapshot = quest(data, drop={'EVENT_FOUGHT_SUICUNE'})
        step(steps, 'suicune trip', legends(policy, snapshot, {245}), 'legend_suicune', 'static')
    policy, snapshot = quest(data, drop={'EVENT_FOUGHT_LUGIA'})
    step(steps, 'lugia trip', legends(policy, snapshot, {249}), 'legend_lugia', 'static')
    chance[40] = 0.9
    policy, snapshot = quest(data, drop={'EVENT_FOUGHT_LUGIA'}, party=[mon(data, 160, 1), mon(data, 40, 20)])
    step(steps, 'static lead swap', legends(policy, snapshot, {249}), 'collection_static_lead', 'static', 'legend_lugia')
    policy, snapshot = quest(data, drop={'EVENT_FOUGHT_LUGIA'}, stored=[boxed(mon(data, 40, 20))])
    step(steps, 'static withdraw', legends(policy, snapshot, {249}), 'collection_activity_team', 'static', 'legend_lugia')
    chance.clear()
    if crystal:
        policy, snapshot = quest(data, owned=set(OWNED - {250}), items=[(data.items['SILVER_WING'], 1)])
        step(steps, 'rainbow wing', legends(policy, snapshot), 'rainbow_wing', 'static')
    policy, snapshot = quest(data, drop={'EVENT_FOUGHT_HO_OH'})
    step(steps, 'ho-oh trip', legends(policy, snapshot, {250}), 'legend_ho_oh', 'static')
    policy, snapshot = quest(data)
    step(steps, 'roamers', legends(policy, snapshot), 'collection_roam_shift', 'roam')
    trainee = mon(data, 96, 20, level=30)
    choice['lead'] = (trainee, 50)
    policy, snapshot = quest(data, party=[mon(data, 160, 1), trainee])
    policy.memory = Blank()
    step(steps, 'roamer lead training', legends(policy, snapshot), 'collection_train', 'train')
    return steps


# The Tower's collection steps before a challenge is chosen, all done.
TOWER_EVENTS = frozenset({'EVENT_GOT_TM29_PSYCHIC', 'EVENT_VICTORY_ROAD_TM_EARTHQUAKE', 'EVENT_GOT_TM36_SLUDGE_BOMB',
                          'EVENT_FOUND_LEFTOVERS_IN_CELADON_CAFE'})


def tower_walk(data, monkeypatch):
    """tower.journey through the collection steps before a challenge, the battle rooms, the return, the
    partner's training, the travel, and each step of a prepared challenge."""
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2.teams import key
    steps, fakes = [], {'prize': None, 'room': None}
    monkeypatch.setattr(tower, 'prize_room', lambda policy, snapshot: fakes['prize'])
    monkeypatch.setattr(tower, 'make_room', lambda *args, **kwargs: fakes['room'])
    monkeypatch.setattr(tower, 'no_room', lambda policy, snapshot, wanted: False)
    stand_in = Training(monkeypatch)
    items = data.items
    # A species that learns Toxic and Psychic, so the Toxic and move steps can both run.
    species = min(dex for dex, row in data.species.items() if {92, 94} <= set(row['machines']))

    def copy(row, box=None, position=None):
        return SimpleNamespace(**{**vars(row), 'box': box, 'position': position})

    def run(state, party, stored=(), held=(), map_name='OLIVINE_POKECENTER_1F', drop=()):
        """tower.journey's goal for copies of ``party`` and of ``stored`` in the first box, holding ``held``."""
        policy = Policy(data, seed=1, starter='cyndaquil')
        policy.memory, policy.clock, policy.sp = Blank(), 1000, 1
        policy.person = lambda snapshot, key, label, map_name, script: Goal(key, label, map_name, 9, 9, 'up')
        policy.storage_goal = lambda snapshot: Goal('collection_box', 'Use the PC', 'OLIVINE_POKECENTER_1F', 1, 1)
        if state is not None:
            policy.collection['tower'] = state
        events = TOWER_EVENTS - set(drop)
        stored = [copy(row, 0, position) for position, row in enumerate(stored)]
        snapshot = SimpleNamespace(map=data.map_ids[map_name], party=[copy(row) for row in party], stored=stored,
                                   items=list(held),
                                   pockets={'items': list(held), 'balls': []}, x=9, y=2, frame=1, active_box=0,
                                   box_counts=[len(stored)] + [0] * 13, event=lambda name: name in events)
        return tower.journey(policy, snapshot, Goal)

    def prepared(partners, original, **changes):
        return {'team': [key(row) for row in partners], 'original': [key(row) for row in original], 'cap': 50,
                'entered': False, 'returning': False, 'trained': True, 'preparation_center': True,
                'previous_training': None, **changes}

    # Three partners, and a fourth Pokémon that is on the adventure team with the first partner.
    a, b, c, spare = (mon(data, species, trainer, moves=(33,)) for trainer in (1, 2, 3, 4))
    fakes['prize'] = Goal('make_room', 'Free an Items entry', 'GOLDENROD_DEPT_STORE_5F', 1, 1)
    step(steps, 'prize room before', run(None, [a, b, c]), 'make_room', None)
    fakes['prize'] = None
    step(steps, 'machine', run(None, [a, b, c], drop={'EVENT_GOT_TM29_PSYCHIC'}), 'tower_machine', None)
    fakes['room'] = Goal('make_room', 'Free an Items entry', 'GOLDENROD_DEPT_STORE_5F', 1, 1)
    step(steps, 'leftovers room', run(None, [a, b, c], drop={'EVENT_FOUND_LEFTOVERS_IN_CELADON_CAFE'}), 'make_room', None)
    fakes['room'] = None
    step(steps, 'leftovers collect', run(None, [a, b, c], drop={'EVENT_FOUND_LEFTOVERS_IN_CELADON_CAFE'}),
         'tower_leftovers', None)
    step(steps, 'berry collect', run(None, [a, b, c]), 'tower_berry', None)

    original = [a, spare]
    step(steps, 'battle', run(prepared([a, b, c], original, entered=True), [a, b, c], [spare],
                              map_name='BATTLE_TOWER_BATTLE_ROOM'), 'tower_battle', 'tower')
    step(steps, 'return', run(prepared([a, b, c], original, entered=True, returning=True), [a, b, c], [spare]),
         'collection_activity_team', None)
    b.level = 40
    unprepared = prepared([a, b, c], original, trained=False, preparation_center=False)
    step(steps, 'partner training', run(dict(unprepared), [a, b, c], [spare], map_name='CHERRYGROVE_CITY'),
         'collection_train', 'train')
    stand_in.menu = 'menu'
    step(steps, 'partner training menu', run(dict(unprepared), [a, b, c], [spare], map_name='CHERRYGROVE_CITY'),
         'tower_training_menu', 'train')
    stand_in.menu, b.level = None, 50
    travel = prepared([a, b, c], original, preparation_center=False)
    step(steps, 'original team', run(dict(travel), [a, b, c], [spare], map_name='CHERRYGROVE_CITY'),
         'collection_activity_team', None)
    step(steps, 'travel', run(dict(travel), original, [b, c], map_name='CHERRYGROVE_CITY'), 'tower_travel', None)
    step(steps, 'tower team', run(dict(travel), original, [b, c]), 'collection_activity_team', 'tower')

    ghost = mon(data, species, 9, moves=(33,))
    step(steps, 'partner gone', run(prepared([a, b, ghost], original), [a, b, c], [spare]),
         'collection_activity_team', None)
    a.level = 60
    step(steps, 'over cap', run(prepared([a, b, c], original), [a, b, c], [spare]), 'collection_activity_team', None)
    a.level = 50
    a.moves = (105, 33)
    step(steps, 'toxic', run(prepared([a, b, c], original), [a, b, c], [spare], [(items['TM06'], 1)]),
         'tower_toxic', 'tower')
    a.moves = (33,)
    step(steps, 'move', run(prepared([a, b, c], original), [a, b, c], [spare], [(items['TM29'], 1)]),
         'tower_move', 'tower')
    b.stats = (250, 150, 150, 150, 150, 150)
    step(steps, 'lead', run(prepared([a, b, c], original), [a, b, c], [spare]), 'tower_lead', 'tower')
    b.stats = a.stats
    step(steps, 'leftovers equip', run(prepared([a, b, c], original), [a, b, c], [spare], [(items['LEFTOVERS'], 1)]),
         'tower_leftovers', 'tower')
    step(steps, 'berry equip', run(prepared([a, b, c], original), [a, b, c], [spare], [(items['PRZCUREBERRY'], 1)]),
         'tower_berry', 'tower')
    a.held_item = b.held_item = items['LEFTOVERS']
    step(steps, 'duplicate item', run(prepared([a, b, c], original), [a, b, c], [spare]), 'tower_items', 'tower')
    a.held_item = b.held_item = 0
    fakes['prize'] = False
    step(steps, 'prize unpaid', run(prepared([a, b, c], original), [a, b, c], [spare]),
         'collection_activity_team', None)
    fakes['prize'] = Goal('make_room', 'Free an Items entry', 'GOLDENROD_DEPT_STORE_5F', 1, 1)
    step(steps, 'prize room', run(prepared([a, b, c], original), [a, b, c], [spare]), 'make_room', 'tower')
    fakes['prize'] = None
    step(steps, 'enter', run(prepared([a, b, c], original), [a, b, c], [spare]), 'tower_enter', 'tower')
    return steps


def test_every_roam_search_goal_owns_the_lead(real_data, monkeypatch):
    """The withdraw and lead swap setups, their trips and both searches name 'roam'. The lead's training names 'train'."""
    wrong = wrong_owners(roam_walk(real_data, monkeypatch))
    assert not wrong, f'goals without their lead owner, as (step, key, owner, lead): {wrong}'


def test_every_static_quest_goal_owns_the_lead(real_data, monkeypatch):
    """Each goal legends() returns past the quest mark names 'static', its setups' trips too. The roamers keep
    'roam', their training keeps 'train', and Celebi's trip before the mark keeps None."""
    wrong = wrong_owners(legends_walk(real_data, monkeypatch))
    assert not wrong, f'goals without their lead owner, as (step, key, owner, lead): {wrong}'


def test_every_prepared_tower_goal_owns_the_lead(crystal, monkeypatch):
    """Each goal of a prepared challenge names 'tower', and the partner's training 'train'. The steps before the
    preparation center and the return keep None."""
    wrong = wrong_owners(tower_walk(crystal, monkeypatch))
    assert not wrong, f'goals without their lead owner, as (step, key, owner, lead): {wrong}'


# Returns a walk cannot reach, by a piece of their label, each with its reason.
ROAM_SKIPS = {}
LEGEND_SKIPS = {
    'gold': {
        "'clear_bell'": 'Only Crystal has the Tin Tower trial',
        "'sage_'": 'Only Crystal has the Tin Tower trial',
        "'legend_suicune'": 'Only Crystal keeps Suicune in the Tin Tower',
        '245, Goal, trip': 'Only Crystal keeps Suicune in the Tin Tower',
        "'rainbow_wing'": 'Only Crystal gives the Rainbow Wing for the three beasts',
        "return 'no_rock_smash'": 'The walk can smash the rock; test_gen2_ultra_reserve meets one no one can',
    },
    'crystal': {
        "return 'rock_smash'": 'Crystal releases the beasts in its story',
        "return 'collection_release_rock'": 'Crystal releases the beasts in its story',
        "return 'no_rock_smash'": 'Crystal releases the beasts in its story',
        "Goal('collection_release_rock'": 'Crystal releases the beasts in its story',
        "return 'release_beasts'": 'Crystal releases the beasts in its story',
        "Goal('release_beasts'": 'Crystal releases the beasts in its story',
    },
}
TOWER_SKIPS = {}


def test_the_roam_walk_runs_every_return(real_data, monkeypatch):
    missing = walked_returns(lambda: roam_walk(real_data, monkeypatch), quests.roamers, quests.prepare_lead,
                             quests.roam_search)
    assert unexplained(missing, ROAM_SKIPS) == ([], [])


def test_the_static_walk_runs_every_return(real_data, monkeypatch):
    # The quest takes each person step through one return, so the walk runs every gate that names a step too.
    missing = walked_returns(lambda: legends_walk(real_data, monkeypatch), quests.static_quest, quests.static_lead,
                             quests.static_gate)
    assert unexplained(missing, LEGEND_SKIPS[real_data.game]) == ([], [])


def test_the_tower_walk_runs_every_return(crystal, monkeypatch):
    missing = walked_returns(lambda: tower_walk(crystal, monkeypatch), tower.journey)
    assert unexplained(missing, TOWER_SKIPS) == ([], [])
