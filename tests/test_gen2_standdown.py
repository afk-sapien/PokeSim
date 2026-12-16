"""Hunts and training that cannot progress stand down, and a reload does not forget it."""
from types import SimpleNamespace

from pokesim.gen2 import collection, training
from pokesim.gen2.menus import ChangeBox, Release, Use
from pokesim.gen2.standdown import (DECISION_FRAMES, STAND_DOWN, TRAINING_DECISIONS, carry_over, hunt_key, migrate,
                                    pc_key, search_expected, stalled_objectives, standing_down, team_key, train_key)
from pokesim.runtime.supervision import Tables


class Policy:
    def __init__(self, goal, *, blocked=(), spare=None):
        self.collection, self.decisions, self.clock, self.menu = {}, 1000, 1000, None
        self.monitor_tables = Tables(clock=lambda: self.clock)
        self.goal = SimpleNamespace(key=goal)
        self.data = SimpleNamespace(items={'SUPER_ROD': 61, 'EXP_SHARE': 57})
        self.blocked, self.spare = list(blocked), spare

    def allowed(self, task, snapshot):
        return task not in self.blocked

    def release_target(self, snapshot):
        return self.spare


def mon(name, *, box=None, position=0, trainer_id=1, dvs=(1, 2, 3, 4, 5), species=40):
    return SimpleNamespace(name=name, box=box, position=position, trainer_id=trainer_id, dvs=dvs, species=species,
                           moves=(), held_item=0, level=50, egg=False)


def test_a_refused_rod_drops_the_hunt_and_stands_it_down():
    policy = Policy('collection_fish', blocked=[Use(61)])
    policy.collection['target'] = {'species': 223, 'method': 'super rod'}
    assert collection.arrive(policy, SimpleNamespace()) == 'wait'
    assert policy.menu is None and policy.collection['target'] is None
    assert standing_down(policy, hunt_key(223))
    policy.clock += STAND_DOWN
    assert not standing_down(policy, hunt_key(223))


def test_a_rod_the_game_accepts_is_used():
    policy = Policy('collection_fish')
    policy.collection['target'] = {'species': 223, 'method': 'super rod'}
    assert collection.arrive(policy, SimpleNamespace()) == 'wait'
    assert policy.menu == Use(61)


def full_party(stored):
    party = tuple(mon(f'p{i}', trainer_id=100 + i) for i in range(6))
    return SimpleNamespace(party=party, stored=(stored,), active_box=0, box_counts=(20,) * 14)


def test_training_with_full_storage_releases_a_spare_first():
    wanted = mon('Wigglytuff', box=4, position=2)
    spare = mon('spare', box=7, position=3, trainer_id=9)
    policy = Policy('collection_train_pc', spare=spare)
    policy.collection['training'] = {'identity': training.identity(wanted)}
    view = full_party(wanted)
    assert training.arrive(policy, view) == 'a'
    assert policy.menu == ChangeBox(7)
    view.active_box = 7
    assert training.arrive(policy, view) == 'a'
    assert isinstance(policy.menu, Release) and (policy.menu.box, policy.menu.position) == (7, 3)


def test_training_that_cannot_make_room_stands_down():
    wanted = mon('Wigglytuff', box=4, position=2)
    policy = Policy('collection_train_pc')
    policy.collection['training'] = {'identity': training.identity(wanted)}
    assert training.arrive(policy, full_party(wanted)) == 'b'
    assert policy.collection['training'] is None
    assert standing_down(policy, train_key(training.identity(wanted)))


def test_a_reload_keeps_the_stalled_hunt_and_training_standing_down():
    stuck = Policy('collection_train_pc')
    stuck.collection['target'] = {'species': 201}
    stuck.collection['training'] = {'identity': [5, [1, 2, 3, 4, 5]]}
    stuck.monitor_tables['stood_down'] = {hunt_key(223): 900}
    stalled = stalled_objectives(stuck)
    # The reload rewinds the save but keeps the monitor's tables, and the PlayClock runs on.
    restored = Policy(None)
    restored.monitor_tables, restored.decisions, restored.clock = stuck.monitor_tables, 400, 1200
    restored.collection = {'target': {'species': 201}, 'training': {'identity': [5, [1, 2, 3, 4, 5]]}}
    carry_over(restored, stalled)
    assert restored.collection['target'] is None and restored.collection['training'] is None
    for key in (hunt_key(201), train_key([5, [1, 2, 3, 4, 5]]), hunt_key(223)):
        assert standing_down(restored, key)
    # The earlier stand-down keeps its time.
    assert restored.monitor_tables['stood_down'][hunt_key(223)] == 900


def test_a_reload_during_team_assembly_stands_the_team_down():
    stuck = Policy('collection_activity_team')
    stuck.collection['activity_team'] = ['a', 'b']
    stuck.monitor_tables['progress_frames'] = {pc_key(['a', 'b']): 3}
    restored = Policy(None)
    restored.monitor_tables = stuck.monitor_tables
    restored.collection = {'activity_team': ['a', 'b']}
    carry_over(restored, stalled_objectives(stuck))
    assert 'activity_team' not in restored.collection
    assert pc_key(['a', 'b']) not in restored.monitor_tables['progress_frames']
    assert standing_down(restored, team_key(['a', 'b']))


def test_training_stands_down_after_three_trips_without_experience_and_gains_reset_the_count():
    trainee = SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4, 5), experience=1000)
    policy = Policy('collection_train')
    policy.collection['training'] = {'identity': training.identity(trainee)}
    view = SimpleNamespace(party=(trainee,), in_battle=0)
    budget = 3 * TRAINING_DECISIONS
    for _ in range(budget - 1):
        policy.decisions += 1
        training.observe(policy, view)
    gained = SimpleNamespace(party=(SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4, 5), experience=1100),),
                             in_battle=0)
    training.observe(policy, gained)
    assert policy.collection['training'] and not policy.monitor_tables['progress_frames']
    for _ in range(budget):
        policy.decisions += 1
        training.observe(policy, gained)
    assert policy.collection['training'] is None
    # The trip had gained experience, so it waits the base time only.
    assert standing_down(policy, train_key(training.identity(trainee)))
    assert not policy.monitor_tables['stand_downs']


def test_a_better_dv_hunt_is_budgeted_per_catch():
    policy = Policy('collection_hunt')
    activity = {'kind': 'quality', 'species': 40, 'row': {'chance': 50}, 'caught': 0,
                'expected': search_expected(50)}
    policy.collection['postgame'] = {'activity': activity}
    budget = round(3 * search_expected(50))
    for _ in range(budget - 1):
        collection.observe_search(policy, SimpleNamespace())
    activity['caught'] = 1
    collection.observe_search(policy, SimpleNamespace())
    assert not standing_down(policy, hunt_key(40))
    for _ in range(budget):
        collection.observe_search(policy, SimpleNamespace())
    assert standing_down(policy, hunt_key(40))


def test_the_catch_battle_does_not_spend_a_better_dv_hunt_budget():
    policy = Policy('collection_hunt')
    activity = {'kind': 'quality', 'species': 55, 'row': {'chance': 50}, 'caught': 0,
                'expected': search_expected(50)}
    policy.collection['postgame'] = {'activity': activity}
    budget = round(3 * search_expected(50))
    for _ in range(budget - 1):
        collection.observe_search(policy, SimpleNamespace(in_battle=1, enemy_species=60))
    # A dozen balls at a Golduck at full health is more than the whole search was expected to take.
    for _ in range(2 * budget):
        collection.observe_search(policy, SimpleNamespace(in_battle=1, enemy_species=55))
    assert not standing_down(policy, hunt_key(55))
    collection.observe_search(policy, SimpleNamespace(in_battle=0, enemy_species=0))
    assert standing_down(policy, hunt_key(55))


def test_battles_on_the_way_do_not_spend_a_hunt_budget():
    policy = Policy('collection_fish')
    activity = {'kind': 'quality', 'species': 118, 'row': {'chance': 70, 'map': 835}, 'caught': 0,
                'expected': search_expected(70)}
    policy.collection['postgame'] = {'activity': activity}
    budget = round(3 * search_expected(70))
    for _ in range(budget - 1):
        collection.observe_search(policy, SimpleNamespace(map=835, in_battle=0))
    # Cave battles in Room 1 on the way back from the PC are travel, not the search.
    for _ in range(2 * budget):
        collection.observe_search(policy, SimpleNamespace(map=834, in_battle=1, enemy_species=95))
    assert not standing_down(policy, hunt_key(118))
    collection.observe_search(policy, SimpleNamespace(map=835, in_battle=1, enemy_species=129))
    assert standing_down(policy, hunt_key(118))
    policy = Policy('collection_hunt')
    policy.collection['target'] = {'species': 147, 'map': 50, 'chance': 10, 'expected': search_expected(10)}
    for _ in range(2 * round(3 * search_expected(10))):
        collection.observe_search(policy, SimpleNamespace(map=49, in_battle=1, enemy_species=20))
    assert not standing_down(policy, hunt_key(147))


def test_each_search_read_charges_its_frames_to_the_running_hunt():
    """Each read that spends a hunt's budget hands invariants.spare the PlayClock frames since the last
    read, at most READ_FRAMES, with the running goal's key, its pace in frames from one wild battle on its map
    to the next and the hunt's record, as Collection.charged does in Red, Blue and Yellow. The first read
    after a start charges nothing, and so does a read that spends nothing. Every kind of search takes the
    pace of its encounter row (collection.pace)."""
    from pokesim.planning.cost import FRAMES_PER_BATTLE
    from pokesim.progress_events import READ_FRAMES
    policy = Policy('collection_hunt')
    row = {'species': 147, 'map': 50, 'chance': 10, 'expected': search_expected(10)}
    policy.collection['target'] = row
    collection.observe_search(policy, SimpleNamespace(map=50))
    assert policy.charged is None
    policy.clock += 60
    collection.observe_search(policy, SimpleNamespace(map=50))
    assert policy.charged == (60, hunt_key(147), FRAMES_PER_BATTLE, row)
    policy.clock += 10 * READ_FRAMES
    collection.observe_search(policy, SimpleNamespace(map=50))
    assert policy.charged[0] == READ_FRAMES
    policy.clock += 60
    collection.observe_search(policy, SimpleNamespace(map=49, in_battle=1, enemy_species=20))
    assert policy.charged is None
    activity = {'kind': 'quality', 'species': 40, 'row': {'chance': 50}, 'caught': 0, 'expected': 9}
    policy.collection['postgame'] = {'activity': activity}
    policy.clock += 60
    collection.observe_search(policy, SimpleNamespace())
    assert policy.charged == (60, 'quality', FRAMES_PER_BATTLE, activity)
    activity = {'kind': 'shiny', 'row': {'map': 50}}
    policy.collection['postgame'] = {'activity': activity}
    policy.clock += 60
    collection.observe_search(policy, SimpleNamespace())
    assert policy.charged == (60, 'shiny', FRAMES_PER_BATTLE, activity)


def test_a_pokedex_target_that_spared_its_cap_stands_down():
    """A Pokédex hunt's target that invariants.spare marked capped stands down at the next read, as at its
    budget, so the ladder drops it (standing_down)."""
    policy = Policy('collection_hunt')
    policy.collection['target'] = {'species': 147, 'map': 50, 'chance': 10, 'expected': search_expected(10)}
    collection.observe_search(policy, SimpleNamespace(map=50))
    assert not standing_down(policy, hunt_key(147))
    policy.collection['target']['capped'] = True
    collection.observe_search(policy, SimpleNamespace(map=50))
    assert standing_down(policy, hunt_key(147))


def test_an_older_save_moves_its_counts_onto_the_monitor():
    policy = Policy(None)
    policy.collection = {'carrier_decisions': {'61': 500}, 'activity_team': ['a'], 'activity_blocked': 5,
                         'postgame': {'activity': {'kind': 'shiny', 'unavailable_steps': 4}},
                         'stood_down': {hunt_key(40): 900}, 'stand_downs': {hunt_key(40): 2}}
    policy.clock = 50000
    migrate(policy, 1000)
    tables = policy.monitor_tables
    assert tables['progress_frames'] == {pc_key(['a']): 5} and tables['stand_downs'] == {hunt_key(40): 2}
    # The save stood 100 decisions after the stand-down, so it keeps the wait it had left, in frames.
    assert tables['stood_down'] == {hunt_key(40): 50000 - 100 * DECISION_FRAMES}
    assert 'stood_down' not in policy.collection and 'progress_frames' not in policy.collection
    assert 'carrier_decisions' not in policy.collection and 'activity_blocked' not in policy.collection
    assert 'unavailable_steps' not in policy.collection['postgame']['activity']
    # An adventure that has tables already keeps its own, as a reload to an older save does.
    policy.collection['stood_down'] = {hunt_key(41): 999}
    migrate(policy, 1000)
    assert hunt_key(41) not in tables['stood_down'] and 'stood_down' not in policy.collection
