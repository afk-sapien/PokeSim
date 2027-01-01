from types import SimpleNamespace

from pokecore.identity import family
import pytest

from pokesim.gen2.turns import Turns
from pokesim.planning.jobs import SHINY
from pokesim.planning.rotation import Work

ORDINARY = (0, 8, 8, 8, 8)
PERFECT = (15,) * 5


def mon(species, *, box=0, position=0, level=30, dvs=ORDINARY, **extra):
    fields = dict(species=species, name=str(species), gender='Male', egg=False, box=box, position=position, trainer_id=4321,
                  dvs=dvs, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0), level=level, friendship=70, held_item=0,
                  experience=30000, stat_exp=(0,) * 5, shiny=False)
    fields.update(extra)
    return SimpleNamespace(**fields)


def lead():
    return mon(157, box=None, dvs=PERFECT, moves=(57, 15, 53, 0), level=100, trainer_id=1)


def snapshot(party, stored=()):
    return SimpleNamespace(frame=60000, party=tuple(party), stored=tuple(stored), daycare=(None, None), owned=set(range(1, 252)),
                           box_counts=(5,) * 14, active_box=0, map=1, x=1, y=1, items=(), can_catch=True, badges=0xFFFF,
                           hall_of_fame_count=3, pockets={'balls': [(5, 20)]}, event=lambda name: True)


def clock():
    return SimpleNamespace(byte=lambda name: {'wTimeOfDay': 1}.get(name, 0), memory=None)


def expedition(data, decisions=1000):
    return SimpleNamespace(data=data, collection={}, monitor_tables={}, demand={}, decisions=decisions,
                           clock=decisions, completed={'champion': 1}, turns=Turns(),
                           returned=set(), no_room=lambda snapshot: False, memory=None, goal=None)


def row(mid, species=16, method='grass'):
    return {'map': mid, 'method': method, 'species': species, 'time': 'any', 'chance': 30}


def test_training_takes_the_best_copy_toward_level_100(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    best = mon(16, position=0, level=34, dvs=PERFECT)
    state = snapshot([lead()], [best, mon(16, position=1, level=50)])
    assert postgame.trainee(policy, state) == {'kind': 'train', 'identity': [4321, list(PERFECT)], 'species': 16,
                                               'level_goal': 100}


def test_a_species_with_no_copy_at_level_100_trains_first_and_spare_copies_after_it(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    done, spare = mon(16, position=0, level=100, trainer_id=99), mon(16, position=1, level=90)
    missing = mon(19, position=2, level=5, experience=100)
    assert postgame.trainee(policy, snapshot([lead()], [done, spare, missing]))['species'] == 19
    assert postgame.trainee(policy, snapshot([lead()], [done, spare]))['identity'] == postgame.ident(spare)
    assert postgame.trainee(policy, snapshot([lead()], [done])) is None


def test_a_party_copy_trains_before_a_boxed_one_only_a_little_stronger(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    near, boxed = (0, 14, 14, 14, 14), (0, 15, 15, 15, 15)
    party = mon(156, box=None, level=20, dvs=near, experience=8000)
    stored = [mon(156, level=22, dvs=boxed, experience=10000), mon(155, position=1, level=5, experience=150)]
    assert postgame.potential(data, party) * (1 + postgame.MIN_UPGRADE) >= postgame.potential(data, stored[0])
    assert postgame.trainee(policy, snapshot([lead(), party], stored)) == {
        'kind': 'train', 'identity': [4321, list(near)], 'species': 156, 'level_goal': 100}
    weak = mon(156, box=None, level=20, dvs=ORDINARY, experience=8000, trainer_id=7)
    assert postgame.potential(data, weak) * (1 + postgame.MIN_UPGRADE) < postgame.potential(data, stored[0])
    assert postgame.trainee(policy, snapshot([lead(), weak], stored))['identity'] != [7, list(ORDINARY)]


def test_a_better_copy_is_hunted_only_of_a_species_whose_best_can_improve(data, monkeypatch):
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [row(5)], 19: [row(6, 19)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    state = snapshot([lead()], [mon(16), mon(19, position=1, dvs=PERFECT)])
    hunt = postgame.quality(policy, state, 'day')
    assert hunt['kind'] == 'quality' and hunt['species'] == 16 and hunt['row']['map'] == 5
    # A species still missing from the Pokédex is collection work, never a postgame hunt.
    state.owned = state.owned - {16}
    assert postgame.quality(policy, state, 'day') is None


def test_the_likelier_better_copy_is_hunted_first_and_a_rare_one_every_fifth_turn(data, monkeypatch):
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {
        species: [dict(row(5, species), chance=chance)] for species, chance in ((16, 90), (19, 5), (21, 30))})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy, hunted = expedition(data), []
    # The best Pidgey is so good that only one copy in some thousand beats it.
    state = snapshot([lead()], [mon(16, dvs=(15, 15, 15, 15, 14)), mon(19, position=1), mon(21, position=2)])
    for _ in range(5):
        activity = postgame.quality(policy, state, 'day')
        policy.collection['postgame'] = {'activity': activity, 'finished': 0}
        goal = SimpleNamespace(key='collection_hunt', map_name='ROUTE_29', trip=None, species=activity['species'])
        policy.turns.rotation.begin(policy.turns.work(policy, state, postgame.BETTER, 'postgame', goal))
        policy.turns.rotation.stopped = True
        hunted.append(activity['species'])
    assert hunted == [21, 19, 21, 19, 16]
    assert policy.turns.rotation.likely == 0


def test_a_search_that_spared_its_cap_is_done(data, monkeypatch):
    """invariants.spare marks the search's record capped."""
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [dict(row(5, 16), chance=30)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    policy.decisions = 1000
    state = snapshot([lead()], [mon(16, dvs=(0, 12, 12, 12, 12))])
    hunt = postgame.quality(policy, state, 'day')
    postgame.state(policy)['activity'] = hunt
    assert not postgame.done(policy, state, hunt, 'day')
    hunt['capped'] = True
    assert postgame.done(policy, state, hunt, 'day')


def test_a_better_dv_hunt_ends_at_its_first_better_copy(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    first = mon(16)
    hunt = {'kind': 'quality', 'species': 16, 'row': row(5), 'started': 1000, 'seen': [postgame.ident(first)], 'caught': 0}
    postgame.state(policy)['activity'] = hunt
    caught = [mon(16, position=1, trainer_id=99)]
    assert not postgame.done(policy, snapshot([lead()], [first] + caught), hunt, 'day')
    assert hunt['caught'] == 1
    caught.append(mon(16, position=2, dvs=(0, 12, 12, 12, 12)))
    assert postgame.done(policy, snapshot([lead()], [first] + caught), hunt, 'day') and hunt['caught'] == 2
    postgame.finish(policy)
    assert postgame.state(policy) == {'activity': None, 'finished': 1}


def test_a_hunt_for_unown_rates_each_letter_by_itself(data, monkeypatch):
    from pokesim.gen2 import postgame
    from pokesim.pcvalue import group
    plain_a, best_a, best_z = (0,) * 5, (15, 9, 9, 9, 9), (14, 15, 15, 15, 14)
    assert [group(201, dvs)[1] for dvs in (plain_a, best_a, best_z)] == [1, 1, 26]
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {201: [row(5, 201)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    monkeypatch.setattr('pokesim.gen2.collection.wanted', lambda *args: False)
    policy = expedition(data)
    held = [mon(201, dvs=plain_a), mon(201, position=1, dvs=best_z)]
    # The good Z is no bar for an A.
    hunt = postgame.quality(policy, snapshot([lead()], held), 'day')
    assert 0.1 < postgame.kept_chance(hunt['tail']) < 0.2
    postgame.state(policy)['activity'] = hunt
    held.append(mon(201, position=2, dvs=best_a))
    assert postgame.done(policy, snapshot([lead()], held), hunt, 'day') and hunt['better']
    # One in 20 of all copies is as rare as a better A must be, but hardly any of them is an A.
    kept = postgame.kept_chance(postgame.best_tail(policy, snapshot([lead()], held), 201))
    assert kept < 0.01 < postgame.tail(data, held[-1]) / 2


def test_a_shiny_search_counts_encounters_without_a_cap_and_keeps_its_count_on_reload(data):
    import json
    from pokesim.gen2 import postgame
    policy = expedition(data)
    session = {'kind': 'shiny', 'species': 16, 'row': row(5, None), 'started': 1000, 'shinies': 0}
    postgame.state(policy)['activity'] = session
    view = snapshot([lead()], [mon(16)])
    view.map = 5
    for encounter in range(1, 151):
        view.in_battle = 0
        postgame.observe(policy, view)
        view.in_battle = 1
        for _ in range(10):
            postgame.observe(policy, view)
        assert session['encounters'] == encounter
        assert not postgame.done(policy, view, session, 'day')
    policy.collection = json.loads(json.dumps(policy.collection))
    postgame.observe(policy, view)
    assert postgame.state(policy)['activity']['encounters'] == 150
    postgame.finish(policy)
    assert postgame.state(policy)['finished'] == 1 and 'shiny_break' not in postgame.state(policy)


def test_older_saves_drop_the_rotation_state(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    policy.collection['postgame'] = {'activity': None, 'recent': ['train', 'shiny'], 'searches': {}, 'shiny_break': 2,
                                     'shiny_maps': []}
    data_ = postgame.state(policy)
    assert data_ == {'activity': None, 'finished': 2}


def test_each_shiny_search_battle_counts_as_progress_and_a_dry_map_stands_down(data):
    from pokesim.gen2 import collection, postgame
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import monitor, standing_down
    policy = expedition(data)
    session = {'kind': 'shiny', 'row': row(5, None), 'started': 1000, 'shinies': 0, 'maps': 0}
    postgame.state(policy)['activity'] = session
    policy.goal = Goal('collection_hunt', 'Search for a shiny in Route 29', 'ROUTE_29', 1, 1)
    view = snapshot([lead()])
    view.map, view.in_battle = 5, 0
    for _ in range(200):
        collection.observe_search(policy, view)
    session['encounters'] = 1
    collection.observe_search(policy, view)
    assert monitor(policy).spent('shiny:5') == 0
    # With no battle met for three times the decisions one is expected to take, the map stands down.
    calls = 0
    while not standing_down(policy, 'shiny:5') and calls < 1000:
        collection.observe_search(policy, view)
        calls += 1
    assert calls == round(3 * postgame.search_expected(100))


def test_shiny_searches_stop_on_a_shiny_and_have_no_time_limit(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    session = {'kind': 'shiny', 'row': row(5, None), 'started': 1000, 'shinies': 0}
    postgame.state(policy)['activity'] = session
    view = snapshot([lead()], [mon(16)])
    policy.decisions += 100000
    view.frame += 10 * 60 * 60 * 60
    assert not postgame.done(policy, view, session, 'day')
    view.stored += (mon(16, position=1, shiny=True),)
    assert postgame.done(policy, view, session, 'day')


def test_the_shiny_hunt_gives_each_plain_species_a_turn_of_its_own(data, monkeypatch):
    from pokesim.gen2 import jobs, postgame
    policy = expedition(data)
    policy.nav = SimpleNamespace(walk=lambda snapshot, target: [1, 2])
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {
        16: [row(5)], 19: [dict(row(6, 19), chance=60)], 21: [row(5, 21)], 23: [row(5, 23)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    # A shiny is held of the third, and none at all of the fourth.
    view = snapshot([lead()], [mon(16), mon(19, position=1), mon(21, position=2), mon(21, position=3, shiny=True)])
    offers = lambda: postgame.shiny(policy, view, 'day')
    first = offers()
    assert (first['species'], first['row']['map'], first['row']['species'], first['shinies']) == (19, 6, None, 1)
    assert jobs.activity(policy, first).title == f'Hunt a shiny {data.species[19]["name"]}'
    policy.turns.rotation.begin(Work(SHINY, family(19)))
    assert offers()['species'] == 16
    policy.turns.rotation.begin(Work(SHINY, family(16)))
    assert offers()['species'] == 19
    # A map with no battle stands down for every species in it.
    postgame.stand_down(policy, 'shiny:6')
    assert offers()['species'] == 16


RARE = (0, 15, 15, 15, 14)
SHINY_DVS = (0, 10, 10, 10, 10)


def found_beside_a_trained_one(species, level, position, dvs=RARE, **extra):
    """A rarer copy found at a low ``level`` and the one at level 100 it took the lead from."""
    return [mon(species, position=position, level=100, trainer_id=99),
            mon(species, position=position + 1, level=level, dvs=dvs, experience=level ** 3, **extra)]


def test_a_species_is_not_hunted_again_until_its_new_best_copy_is_trained(data, monkeypatch):
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {
        16: [dict(row(5), chance=90)], 19: [row(6, 19)], 21: [row(7, 21)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    policy.nav = SimpleNamespace(walk=lambda snapshot, target: [1, 2])
    stored = [*found_beside_a_trained_one(16, 12, 0), mon(19, position=2), mon(21, position=3)]

    def hunted(stored, turns=4):
        policy.turns, found = Turns(), {postgame.BETTER: [], SHINY: []}
        for kind, species in found.items():
            for _ in range(turns):
                offer = postgame.quality if kind == postgame.BETTER else postgame.shiny
                species.append(offer(policy, snapshot([lead()], stored), 'day')['species'])
                policy.turns.rotation.begin(Work(kind, family(species[-1])))
        return found
    assert all(set(species) == {19, 21} for species in hunted(stored).values())
    # Trained, it is hunted like any other.
    stored[1].level = 100
    assert all(set(species) == {16, 19, 21} for species in hunted(stored).values())
    stored[1].level = 12
    # With nothing else to hunt it is hunted all the same.
    assert all(set(species) == {16} for species in hunted(stored[:2]).values())
    # One that cannot train now holds nothing up.
    postgame.stand_down(policy, postgame.train_key(postgame.ident(stored[1])))
    assert all(16 in species for species in hunted(stored).values())


def test_a_short_pc_trains_the_new_best_copies_first_the_nearest_to_100_before_the_rest(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    stored = [*found_beside_a_trained_one(16, 60, 0), *found_beside_a_trained_one(21, 80, 2), mon(19, position=4, level=95)]
    view = snapshot([lead()], stored)
    assert postgame.trainee(policy, view)['species'] == 19
    view.box_counts = (20,) * 13 + (16,)
    assert postgame.trainee(policy, view)['identity'] == postgame.ident(stored[3])
    # The best copy trains, also when another below 100 could grow stronger.
    strong = mon(21, position=5, level=99, dvs=(15, 13, 13, 13, 13), trainer_id=5)
    assert postgame.potential(data, strong) > postgame.potential(data, stored[3])
    assert postgame.trainee(policy, snapshot([lead()], stored[2:4] + [strong]))['identity'] == postgame.ident(stored[3])
    stored[3].level = 100
    assert postgame.trainee(policy, view)['identity'] == postgame.ident(stored[1])


def test_a_short_pc_trains_a_shiny_that_frees_no_place_only_every_third_turn(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    stored = [*found_beside_a_trained_one(16, 60, 0), *found_beside_a_trained_one(21, 80, 2, SHINY_DVS, shiny=True)]
    view = snapshot([lead()], stored)
    view.box_counts = (20,) * 13 + (16,)
    trained = []
    for _ in range(6):
        trained.append(postgame.trainee(policy, view)['species'])
        policy.turns.rotation.begin(Work(postgame.TRAIN, family(trained[-1])))
        policy.turns.rotation.stopped = True
    assert trained == [16, 16, 21] * 2


def trained_in_turn(policy, view, turns):
    from pokesim.gen2 import postgame
    trained = []
    for _ in range(turns):
        trained.append(postgame.trainee(policy, view)['species'])
        policy.turns.rotation.begin(Work(postgame.TRAIN, family(trained[-1])))
        policy.turns.rotation.stopped = True
    return trained


@pytest.mark.parametrize('short', [False, True])
def test_the_only_copy_of_a_stage_trains_after_the_others_and_still_gets_its_turn(data, short):
    """It evolves away and leaves the game without one, while a Pidgeotto at level 100 is there already."""
    from pokesim.planning.rotation import STAGE_TRAINING
    kept = [mon(17, level=100), mon(16, position=1, level=5), mon(19, position=2), mon(41, position=5),
            *found_beside_a_trained_one(21, 80, 3)]
    view = snapshot([lead()], kept)
    if short:
        view.box_counts = (20,) * 13 + (16,)
    trained = trained_in_turn(expedition(data), view, 2 * STAGE_TRAINING)
    assert 16 not in trained[:STAGE_TRAINING - 1] and trained[STAGE_TRAINING - 1] == 16
    assert {19, 41} & set(trained[:3])


@pytest.mark.parametrize('change', [
    lambda kept: kept[1:], lambda kept: [*kept, mon(16, position=3, level=4)]], ids=['next stage missing', 'second copy'])
def test_a_copy_whose_evolution_leaves_no_hole_trains_first(data, change):
    kept = [mon(17, level=100), mon(16, position=1, level=5), mon(20, position=2, level=100), mon(20, position=4, level=70)]
    assert trained_in_turn(expedition(data), snapshot([lead()], change(kept)), 1) == [16]


def test_an_older_shiny_session_ends_and_a_finished_count_stays(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    policy.collection['postgame'] = {'activity': {'kind': 'shiny', 'row': row(5, None)}, 'searches': {'16': 2},
                                     'shiny_maps': [5], 'finished': 7}
    assert postgame.state(policy) == {'activity': None, 'finished': 7}


def test_shiny_outings_ignore_trainers_and_unrelated_wild_battles(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    session = {'kind': 'shiny', 'row': row(5, None), 'started': 1000, 'shinies': 0}
    postgame.state(policy)['activity'] = session
    view = snapshot([lead()])
    for map_id, battle, target in [(5, 2, None), (6, 1, None), (5, 0, None), (5, 1, row(5))]:
        view.map, view.in_battle = map_id, battle
        policy.collection['target'] = target
        # A Pokédex hunt that holds the plan finds the outing suspended (policy.story).
        session['suspended'] = target is not None
        postgame.observe(policy, view)
    assert session.get('encounters', 0) == 0


def test_a_better_copy_hunt_opens_only_when_the_battle_keeps_a_perfect_copy(data, monkeypatch):
    # Only an upgrade may take the last box slot (pcvalue.reserve_allows). The one Pidgey held is in the
    # party and may not go, so no catch is an upgrade.
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [row(5)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    party = [mon(157 + 3 * index, box=None, position=index, dvs=PERFECT, moves=(57, 15, 53, 0), level=100,
                 trainer_id=1) for index in range(5)] + [mon(16, box=None, position=5)]
    full = snapshot(party)
    full.box_counts = (19,) + (20,) * 13
    assert postgame.quality(policy, full, 'day') is None
    room = snapshot([lead()], [mon(16)])
    assert postgame.quality(policy, room, 'day')['species'] == 16


def test_the_bots_shiny_hunt_runs_at_the_last_place_only_when_something_could_go_after_it(data, monkeypatch):
    from pokesim import pcvalue
    from pokesim.gen2 import kinds, postgame
    policy = expedition(data)
    monkeypatch.setattr(postgame, 'hunt_balls', lambda *args: 20)
    monkeypatch.setattr(kinds, 'no_ball', lambda *args: False)
    monkeypatch.setattr(postgame, 'shiny', lambda *args: {'kind': 'shiny'})
    view = snapshot([lead()] * 6, [mon(16)])
    only = pcvalue.Entry((0, 0), (16, 0), 'Pidgey', 5, dvs=(8,) * 5)
    arrival = pcvalue.Entry((0, 1), (16, 0), 'Pidgey', 5, dvs=(1,) * 5, friend=1)
    under_way = {kind: {'kind': kind, 'species': 16, 'row': row(5), 'started': 1000, 'shinies': 0, 'seen': [], 'caught': 0}
                 for kind in ('shiny', 'quality')}
    for free, rows, runs in ((1, [only], False), (1, [only, arrival], True), (0, [only, arrival], False)):
        rated = pcvalue.rate(rows)
        policy.pc_rated = lambda snapshot, extra=(), rated=rated: rated
        view.box_counts = (20 - free,) + (20,) * 13
        assert bool(postgame.offer(policy, view, 'day', 'shiny')) is runs
        assert postgame.offer(policy, view, 'day', 'quality') is None
        assert postgame.done(policy, view, under_way['shiny'], 'day') is not runs
        assert postgame.done(policy, view, under_way['quality'], 'day')


def test_the_last_place_is_for_a_missing_entry_and_every_other_hunt_waits(data, monkeypatch):
    from pokesim import pcvalue
    from pokesim.gen2 import kinds, postgame, release
    policy = expedition(data)
    policy.pc_rated = lambda snapshot, extra=(): pcvalue.rate([pcvalue.Entry((0, 0), (16, 0), 'Pidgey', 5, dvs=(8,) * 5), *extra])
    monkeypatch.setattr(postgame, 'hunt_balls', lambda *args: 20)
    monkeypatch.setattr(kinds, 'no_ball', lambda *args: False)
    view = snapshot([lead()] * 6, [mon(16)])
    for free, hunts, entry in ((2, True, True), (1, False, True), (0, False, False)):
        view.box_counts = (20 - free,) + (20,) * 13
        assert postgame.hunting(policy, view) is hunts
        assert release.full(policy, view, takes_last=True) is not entry
    view.box_counts = (19,) + (20,) * 13
    better = {'kind': 'quality', 'species': 16, 'row': row(5), 'started': 1000}
    assert postgame.done(policy, view, better, 'day')


def test_postgame_work_steps_aside_for_a_pokedex_hunt(data, monkeypatch):
    from pokesim.gen2 import breeding, postgame, training
    from pokesim.gen2.policy import Goal
    policy = expedition(data)
    postgame.state(policy)['activity'] = {'kind': 'shiny', 'row': row(1, None), 'started': 1000, 'shinies': 0}
    state = snapshot([lead()], [mon(16)])
    assert postgame.shiny_session(policy, state)
    policy.collection['target'] = row(7, 251)
    # The hunt's goal holds the plan, so policy.story suspends the search.
    postgame.state(policy)['activity']['suspended'] = True
    assert not postgame.shiny_session(policy, state) and postgame.quality_species(policy) is None
    monkeypatch.setattr(breeding, 'hatching', lambda *args: None)
    project = {'identity': postgame.ident(state.stored[0]), 'target': 16, 'item': None, 'species': 16,
               'terminal': True, 'level_goal': 40, 'postgame': True}
    policy.collection['training'] = project
    assert training.journey(policy, state, clock(), Goal) is None and policy.collection['training'] is project


def test_a_higher_priority_errand_suspends_hunt_battle_rules(data):
    from pokesim.gen2 import postgame
    from pokesim.gen2.policy import Policy
    policy = Policy(data)
    view = snapshot([lead()])
    view.map = data.map_ids['POKECENTER_2F']
    for kind in ('quality', 'shiny'):
        activity = {'kind': kind, 'species': 16, 'row': row(view.map), 'started': 0, 'shinies': 0}
        postgame.state(policy)['activity'] = activity
        assert postgame.quality_species(policy) == 16 if kind == 'quality' else postgame.shiny_session(policy, view)
        assert policy.journey(view, clock()).key == 'return_from_cable'
        assert postgame.quality_species(policy) is None
        assert not postgame.shiny_session(policy, view)


def test_a_stalled_search_stands_down_across_a_reload(data):
    from pokesim.gen2 import postgame
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import carry_over, stalled_objectives, standing_down
    session = {'kind': 'shiny', 'row': row(5, None), 'started': 1000, 'shinies': 0}
    policy = expedition(data)
    postgame.state(policy)['activity'] = dict(session)
    policy.goal = Goal('collection_hunt', 'Search for a shiny in Route 29', 'ROUTE_29', 1, 1)
    stalled = stalled_objectives(policy)
    assert stalled['keys'] == ['shiny:5']
    restored = expedition(data)
    postgame.state(restored)['activity'] = dict(session)
    carry_over(restored, stalled)
    assert postgame.state(restored)['activity'] is None and standing_down(restored, 'shiny:5')


def test_unloaded_encounter_tiles_get_a_bounded_retry(data, monkeypatch):
    from pokesim.gen2 import collection, postgame
    from pokesim.gen2.policy import Goal
    policy = expedition(data)
    view = snapshot([lead()])
    view.map, view.x, view.y = data.map_ids['ROUTE_29'], 2, 3
    activity = {'kind': 'shiny', 'row': row(view.map, None), 'started': 0, 'shinies': 0}
    postgame.state(policy)['activity'] = activity
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **kwargs: [])
    for _ in range(20):
        wait = collection.hunt(policy, view, Goal, target=activity['row'])
        # A goal marked as a wait lets the Bicycle loan start while the map loads (policy/story.py).
        assert wait.key == 'collection_wait' and wait.waits
        assert postgame.state(policy)['activity'] is activity
    assert collection.hunt(policy, view, Goal, target=activity['row']) is None
    assert postgame.state(policy)['activity'] is None


def test_both_hunts_take_the_grass_the_bot_already_stands_in(data, monkeypatch):
    """The region router answers an empty route for a patch in the region the player is in."""
    from pokesim.gen2 import collection, postgame
    from pokesim.gen2.routes import Regions
    mid = data.map_ids['ROUTE_29']
    entry = data.maps[mid]
    grass = [(x, y, None) for y in range(entry['height']) for x in range(entry['width'])
             if entry['collision'][y * entry['width'] + x] in (0x10, 0x14, 0x18, 0x1C)]
    policy = expedition(data)
    policy.nav = SimpleNamespace(regions=Regions(data), walk=lambda snapshot, target: [] if target == snapshot.map else None)
    view = snapshot([lead()], [mon(16)])
    view.map, (view.x, view.y, _) = mid, grass[0]
    assert policy.nav.regions.route(view, mid, [point[:2] for point in grass], cut=True, surf=True) == []
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **kwargs: grass)
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [row(mid)]})
    assert postgame.reachable(policy, view, [row(mid)])['map'] == mid
    assert postgame.shiny(policy, view, 0)['row']['map'] == mid
