"""What a Red, Blue or Yellow run does after the Champion: its own work in turns, short visits first, and a League run
only for money the next job needs (docs/design/goal-queue.md section 7)."""
import json
import math
import random
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokesim.pcvalue import rate
from pokesim.planning import cost, jobs, queue, rotation
from pokesim.planning.arbiter import Tier
from pokesim.planning.monitor import STAND_DOWNS
from pokesim.planning.rotation import TURN
from pokesim.policies import collection, marathon
from pokesim.policies.collection import (MAPS, REPEATABLE, UNRATED, VISIT_LOOK, WORLD, Collection, budget_key, turn_kind,
                                         visits)
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.strategy_data import EVENTS, ITEMS, SPECIES
from red_postgame import postgame as champion_run
from test_collection import sid, state
from test_gen1_requests import ask, hunt as request
from test_level100_priority import waited
from test_strategy import flags, mon

PLAN = Goal('collect_plan', 'Plan', 'Plan')
SHINY = (15, 10, 10, 10, 10)
PERFECT = (15, 15, 15, 15, 15)
COMMON = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
TAUROS = replace(COMMON, species=sid(128), level=90, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0))
RODS = ('OLD_ROD', 'GOOD_ROD', 'SUPER_ROD')
# The museum's scientist has an Old Amber again.
FOSSIL = {'fossil': {'dex': 142, 'item': 'OLD_AMBER', 'room': MAPS['MUSEUM_1F']}}


def postgame(party):
    return state(map=MAPS['ROUTE_1'], money=100000, hall_of_fame_count=1, owned=frozenset(range(1, 152)),
                 items=tuple((ITEMS[item], 10) for item in ('POKE_BALL', *RODS)), party=party)


def anywhere():
    """A navigator that has seen every map and finds all of them ten tiles away."""
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    return nav


def draw(party, skipped=None):
    snapshot = postgame(party)
    c = Collection()
    c.observe(snapshot)
    return c.offers(snapshot, anywhere(), random.Random(0), skipped)


def hunts(party, skipped=None):
    species = {member.species for member in party}
    projects = draw(party, skipped)[1]
    return [project for project in projects.values() if project.get('dv_hunt') and project['species'] in species]


def done(money=999999, party=(COMMON,), balls=50, rods=RODS):
    """A run with every entry, every credit and every event."""
    snapshot = state(map=MAPS['ROUTE_1'], money=money, hall_of_fame_count=1, owned=frozenset(range(1, 152)), party=party,
                     items=((ITEMS['POKE_BALL'], balls),) * bool(balls) + tuple((ITEMS[rod], 1) for rod in rods),
                     event_flags=flags(*(event for event in EVENTS
                                         if event not in ('EVENT_GAVE_FOSSIL_TO_LAB', 'EVENT_IN_SAFARI_ZONE'))))
    c = Collection()
    c.fair_dvs = lambda: True
    c.next_marathon = math.inf
    c.milestones = {'level_100': list(range(1, 152))}
    c.observe(snapshot)
    c.completed_champion = True
    return c, snapshot, anywhere()


def offered(c, snapshot, nav):
    options, projects, _, _ = c.offers(snapshot, nav, random.Random(0))
    return options, [projects[option.key] for option in options]


def begin(c, snapshot, nav):
    """Start what the run picks now."""
    picked = c.pick(snapshot, nav, random.Random(0), PLAN)
    if picked[2] is not None:
        picked[2]()
    return c.project


def later(c, snapshot, frames=60, **changes):
    """The game ``frames`` on, as the run reads it."""
    snapshot = replace(snapshot, frame=snapshot.frame + frames, in_battle=changes.pop('in_battle', 0))
    c.observe(snapshot, **changes)
    return snapshot


def play_turn(c, snapshot, nav):
    """The project of the run's next turn, which it plays to its end, and the game after it."""
    project = dict(begin(c, snapshot, nav))
    c.rotation.charge(TURN)
    if project['method'] == 'safari_visit':
        # The game ends a paid entry.
        later(c, replace(snapshot, event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_IN_SAFARI_ZONE')))
    return project, later(c, snapshot)


def test_the_kinds_take_turns_and_so_do_the_species_inside_them():
    c, snapshot, nav = done(party=(COMMON, TAUROS))
    # Empty boxes, so the Safari Zone has room for the spares it is visited for.
    snapshot = replace(snapshot, box_counts=(0,) * 12)
    kinds, subjects = [], []
    for _ in range(16):
        project, snapshot = play_turn(c, snapshot, nav)
        kinds.append(turn_kind(project))
        subjects.append(project.get('species'))
    every = {jobs.SHINY, jobs.TRAIN, jobs.BETTER, jobs.SAFARI}
    assert all(set(kinds[start:start + 4]) == every for start in range(0, 16, 4))
    assert all(now != then for now, then in zip(kinds, kinds[1:]))
    for kind in (jobs.SHINY, jobs.BETTER):
        assert len({species for species, each in zip(subjects, kinds) if each == kind}) == 4


def test_a_missing_entry_and_a_missing_credit_go_first_inside_their_kind():
    c, snapshot, nav = done(party=(COMMON, TAUROS, replace(TAUROS, species=sid(115))))
    c.milestones = {'level_100': [number for number in range(1, 152) if number != 115]}
    missing = replace(snapshot, owned=snapshot.owned - {19})
    projects = offered(c, missing, nav)[1]
    first = {}
    for project in projects:
        first.setdefault(turn_kind(project), project)
    assert projects[0]['species'] == sid(19) == first[jobs.CATCH]['species']
    assert first[jobs.TRAIN]['parent'] == sid(115) and first[jobs.TRAIN]['mastery_needed']


def test_a_turn_ends_between_two_casts_with_no_stand_down_and_the_hunt_starts_whole_again():
    c, snapshot, nav = done()
    project = begin(c, snapshot, nav)
    key, whole = c.project_key, c.remaining
    snapshot = later(c, snapshot)
    assert c.remaining == whole - 60
    c.rotation.charge(TURN)
    # An angler is in the middle of a cast each time the run is read.
    snapshot = later(c, snapshot, settling=True)
    assert begin(c, replace(snapshot, in_battle=1), nav) is project
    assert turn_kind(begin(c, snapshot, nav)) != turn_kind(project)
    assert not c.director.outcomes and not c.director.waiting(key, c.clock) and not c.director.monitor.rows(STAND_DOWNS)
    assert not c.director.monitor.spent(budget_key(project))


def test_a_climb_to_level_100_ends_with_its_turn_and_no_stand_down_and_goes_on_at_the_next():
    trainee = replace(TAUROS, level=20, experience=10000)
    c, snapshot, nav = done(party=(trainee, COMMON))
    waited(c, jobs.TRAIN)
    project = begin(c, snapshot, nav)
    assert (project['method'], project['target_level']) == ('train', 100)
    key = c.project_key
    c.rotation.charge(TURN - 60)
    snapshot = later(c, snapshot, 0)
    assert begin(c, snapshot, nav) is project
    snapshot = later(c, snapshot)
    assert begin(c, snapshot, nav)['method'] != 'train'
    assert not c.director.outcomes and not c.director.waiting(key, c.clock)
    c.rotation.charge(TURN)
    waited(c, jobs.TRAIN)
    assert begin(c, replace(snapshot, party=(replace(trainee, level=30), COMMON)), nav)['initial_level'] == 30


def test_a_catch_with_an_end_of_its_own_goes_on_with_what_it_spent():
    c, snapshot, nav = done()
    snapshot = replace(snapshot, owned=snapshot.owned - {19})
    project = begin(c, snapshot, nav)
    assert project['species'] == sid(19) and not project.get('limit')
    snapshot = later(c, snapshot)
    left = c.remaining
    c.rotation.charge(TURN)
    snapshot = later(c, snapshot)
    assert begin(c, snapshot, nav)['key'] != project['key']
    c.rotation.charge(TURN)
    waited(c, jobs.CATCH)
    assert begin(c, snapshot, nav)['key'] == project['key'] and c.remaining == left - 60


def test_a_marathon_runs_to_its_own_end():
    c, snapshot, nav = done()
    c._start(snapshot, nav, {**marathon.candidate(), 'key': 'race'}, None, None)
    c.rotation.charge(TURN)
    assert begin(c, later(c, snapshot), nav)['key'] == 'race'


def test_a_visit_interrupts_a_turn_which_goes_on_with_the_time_it_had_left():
    c, snapshot, nav = done()
    turn = begin(c, snapshot, nav)
    snapshot = later(c, snapshot)
    turns, spent, left = c.rotation.turns, c.rotation.spent, c.remaining
    c.returned_events = dict(FOSSIL)
    visit = begin(c, snapshot, nav)
    assert visit['method'] == 'return_fossil' and c.paused['project'] is turn
    snapshot = later(c, snapshot)
    # The visit has no turn of its own, and nothing interrupts it.
    assert (c.rotation.turns, c.rotation.spent) == (turns, spent)
    assert begin(c, snapshot, nav) is visit
    c.returned_events = {}
    c._end_project(visit, True)
    assert begin(c, snapshot, nav) is turn
    assert (c.rotation.turns, c.rotation.spent, c.remaining) == (turns, spent, left)


def test_a_trainee_known_by_its_species_is_found_in_the_box_a_visit_left_it_in():
    from test_duplicates import stored
    c, snapshot, _ = done()
    c.project = {'method': 'train', 'parent': sid(128), 'family': [sid(128)], 'box': 10, 'target_level': 40, 'key': 'train:128:40'}
    kept = replace(stored(0, species=sid(128)), box=3)

    def view(*copies):
        return replace(snapshot, party=snapshot.party[:1], stored_details=copies, box_counts=(10,) * 12,
                       stored_pokemon=tuple((copy.box, copy.species, copy.level, copy.nick) for copy in copies))
    assert snapshot.party[0].species != sid(128)
    assert c.goal(view(kept)).key == 'party_collection' and c.project['box'] == 3
    assert c.goal(view(replace(kept, species=sid(16)))) is None


def test_a_turn_looks_for_a_visit_only_now_and_then():
    c, snapshot, nav = done()
    turn = begin(c, snapshot, nav)
    begin(c, snapshot, nav)
    c.returned_events = dict(FOSSIL)
    assert begin(c, snapshot, nav) is turn
    c.clock += VISIT_LOOK
    assert begin(c, snapshot, nav)['method'] == 'return_fossil'


def test_a_visit_interrupts_a_requests_hunt_which_is_taken_up_again():
    c, snapshot, nav = champion_run()
    snapshot = replace(snapshot, items=snapshot.items + tuple((ITEMS[rod], 1) for rod in RODS))
    nav.distance_lookup = lambda *args: lambda targets: 10 if targets else None
    asked = ask(c, request())
    c._visits_ready = lambda draw: []
    begin(c, snapshot, nav)
    key = c.project_key
    assert c.project['request'] == 'h'
    del c._visits_ready
    c.returned_events, c.look_again = dict(FOSSIL), 0
    visit = begin(c, snapshot, nav)
    assert visits(visit) and not visit.get('request') and not c.director.waiting(key, c.clock)
    c.returned_events = {}
    c._end_project(visit, True)
    c._visits_ready = lambda draw: []
    assert begin(c, snapshot, nav)['request'] == asked.running == 'h' and c.project_key == key


@pytest.mark.parametrize('level, cut', [(18, True), (19, False)])
def test_no_visit_cuts_into_a_requested_training_with_one_level_to_go(level, cut):
    c, snapshot, nav = done()
    asked = ask(c, queue.Request('t', queue.TRAIN, {'key': 'a key', 'level': 20, 'evolve': False}, label='Train'))
    c._start(snapshot, nav, {'method': 'train', 'parent': sid(16), 'target_level': 20, 'initial_level': 17, 'request': 't', 'key': 't'},
             None, None)
    asked.run('t')
    asked.reached('t', level)
    c.returned_events, c.look_again = dict(FOSSIL), 0
    assert (c._pick_visit(snapshot, nav) is not None) is cut


@pytest.mark.parametrize('running', ['marathon', 'battle', 'legendary'])
def test_no_visit_interrupts_a_marathon_a_battle_or_a_legendary(running):
    c, snapshot, nav = done()
    project = {'marathon': {**marathon.candidate(), 'key': 'race'},
               'legendary': {'method': 'static', 'species': sid(150), 'legendary': True, 'key': 'mewtwo'}}.get(running)
    if project is None:
        begin(c, snapshot, nav)
    else:
        c._start(snapshot, nav, project, None, None)
    c.returned_events, c.look_again = dict(FOSSIL), 0
    assert c._pick_visit(replace(snapshot, in_battle=int(running == 'battle')), nav) is None


def test_visits_go_before_turns_and_the_one_that_waited_longest_goes_first():
    c, snapshot, nav = done(rods=RODS[:2])
    first = offered(c, snapshot, nav)[1]
    assert [project['method'] for project in first if visits(project)] == ['rod'] and visits(first[0])
    c.clock += 1000
    c.returned_events = dict(FOSSIL)
    assert [project['method'] for project in offered(c, snapshot, nav)[1][:2]] == ['rod', 'return_fossil']
    c.visits_since = {}
    c.returned_events, snapshot = dict(FOSSIL), replace(snapshot, items=snapshot.items + ((ITEMS['SUPER_ROD'], 1),))
    offered(c, snapshot, nav)
    c.clock += 1000
    without = replace(snapshot, items=snapshot.items[:-1])
    assert [project['method'] for project in offered(c, without, nav)[1][:2]] == ['return_fossil', 'rod']


def test_a_league_run_earns_money_only_for_the_job_whose_turn_is_next():
    c, snapshot, nav = done(money=100, balls=0, party=(COMMON, TAUROS))
    waited(c, jobs.TRAIN)
    assert [project['method'] for project in offered(c, snapshot, nav)[1]] == ['train']
    waited(c, jobs.BETTER)
    options, projects = offered(c, snapshot, nav)
    assert projects[0]['method'] == 'rematch' and options[0].tier == Tier.UPKEEP
    assert projects[0]['serves']['method'] in REPEATABLE and projects[0]['serves']['dv_hunt']
    # Funded, the same hunt needs no run.
    c, snapshot, nav = done(money=200000)
    assert not [project for project in offered(c, snapshot, nav)[1] if project['method'] == 'rematch']


def test_at_the_money_cap_with_everything_done_a_run_never_enters_the_league():
    c, snapshot, nav = done(party=(COMMON, TAUROS))
    for _ in range(6):
        project, snapshot = play_turn(c, snapshot, nav)
        assert project.get('shiny') or project.get('dv_hunt') or project['method'] in ('train', 'safari_visit')


def test_the_rotation_and_the_waiting_visits_survive_a_save_and_an_older_save_starts_anew():
    c, snapshot, nav = done(rods=RODS[:2])
    offered(c, snapshot, nav)
    c._start(snapshot, nav, offered(c, snapshot, nav)[1][-1], None, None)
    c.rotation.charge(500)
    saved = json.loads(json.dumps(c.state_dict()))
    again = Collection()
    again.load(saved)
    assert again.rotation.to_dict() == c.rotation.to_dict() and again.rotation.spent == 500
    assert again.visits_since == c.visits_since and again.visits_since
    older = {key: value for key, value in saved.items() if key not in ('rotation', 'visits_since')}
    old = Collection()
    old.load({**older, 'hunt_turns': {'train:1': 4}, 'quality_searches': {'16': 3}})
    assert old.rotation.turns == 0 and old.visits_since == {} and 'quality_searches' not in old.state_dict()


def test_a_copy_below_level_80_trains_though_a_hunt_for_its_species_is_open():
    # A species that lives outside the Safari Zone, whose better copies a visit brings.
    trainee = replace(COMMON, species=sid(16), level=50, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0))
    projects = draw((trainee,))[1].values()
    assert [project['parent'] for project in projects if project['method'] == 'train'] == [trainee.species]
    assert [project for project in projects if project.get('dv_hunt') and project['species'] == trainee.species]


def found_beside_a_trained_one(species, level, **changes):
    """The copy at level 100 and a rarer one, found at a low ``level``, that took the lead."""
    old = replace(COMMON, species=sid(species), trainer_id=5)
    return old, replace(old, level=level, trainer_id=6, dvs=(15, 15, 15, 15, 14), moves=(33, 0, 0, 0), pp=(35, 0, 0, 0),
                        experience=level ** 3, **changes)


def coming(kind, party, free=240, waited=128):
    """The species of the next turns of ``kind`` with ``free`` box slots. ``waited`` is the one with no turn so far."""
    c, snapshot, nav = done(party=party)
    c.milestones = {'level_100': [number for number in range(1, 152) if number != 128]}
    # A copy rarer than one in 1,000 is due, as the best one here asks for.
    c.rotation.turns, c.rotation.likely = 2, rotation.RARE_AFTER
    c.rotation.last = {f'{kind}:{species}': 1 for species in SPECIES if species != sid(waited)}
    full = (240 - free) // 20
    counts = (20,) * full + ((240 - free) % 20,) * (full < 12) + (0,) * (11 - full)
    projects = offered(c, replace(snapshot, box_counts=counts), nav)[1]
    return [project.get('parent') or project['species'] for project in projects if turn_kind(project) == kind]


@pytest.mark.parametrize('kind', [jobs.SHINY, jobs.BETTER])
def test_a_species_is_hunted_after_all_others_until_its_new_best_copy_is_trained(kind):
    old, new = found_beside_a_trained_one(16, 20)
    assert coming(kind, (COMMON, old, new), waited=16)[-1] == sid(16)
    # Trained, it is hunted like any other, and so is one whose best copy cannot train.
    for lead in (replace(new, level=100), replace(new, moves=(45, 0, 0, 0))):
        assert coming(kind, (COMMON, old, lead), waited=16)[0] == sid(16)


def test_a_short_pc_trains_the_new_best_copies_first_the_nearest_to_100_before_the_rest():
    party = (COMMON, *found_beside_a_trained_one(16, 60), *found_beside_a_trained_one(19, 80), TAUROS)
    assert coming(jobs.TRAIN, party, free=4) == [sid(19), sid(16), sid(128)]
    assert coming(jobs.TRAIN, party, free=5)[0] == sid(128)


def test_the_new_best_copy_trains_and_not_a_stronger_one_below_level_100(monkeypatch):
    old, new = found_beside_a_trained_one(16, 20)
    other = replace(new, level=90, trainer_id=7, dvs=(1, 15, 3, 5, 7), experience=90 ** 3)
    monkeypatch.setattr(collection, 'potential_power', lambda mon: 900 if mon['level'] == 90 else 500)
    assert [project['initial_level'] for project in draw((COMMON, old, new, other))[1].values()
            if project['method'] == 'train'] == [20]


@pytest.mark.parametrize('fair', [True, False])
def test_a_shiny_is_hunted_only_where_one_can_appear_and_none_is_held(fair):
    c, snapshot, nav = done(party=(COMMON, replace(COMMON, species=sid(16), dvs=SHINY)))
    c.fair_dvs = lambda: fair
    shinies = [project for project in offered(c, snapshot, nav)[1] if project.get('shiny')]
    assert shinies and sid(16) not in {project['species'] for project in shinies}
    assert fair or {project['method'] for project in shinies} == {'fish'}


def test_at_the_last_place_a_shiny_is_hunted_and_no_better_copy(monkeypatch):
    c, snapshot, nav = done(party=(COMMON, replace(COMMON, species=sid(16))))
    c.fair_dvs = lambda: True
    c.pc_rated = lambda *args, **kwargs: rate([])
    snapshot = replace(snapshot, party=(*snapshot.party, *[COMMON] * 4), box_counts=(19,) + (20,) * 11)
    for goes, found in ((True, {True}), (False, set())):
        monkeypatch.setattr('pokesim.pcvalue.Rating.goes_when_full', goes)
        assert {bool(project.get('shiny')) for project in offered(c, snapshot, nav)[1]
                if project.get('dv_hunt') or project.get('shiny')} == found


@pytest.mark.parametrize('locked', [False, True])
def test_a_better_copy_is_hunted_at_the_last_place_only_when_the_one_it_beats_can_go(monkeypatch, locked):
    from pokesim import pcvalue
    c, snapshot, nav = done(party=(COMMON, replace(COMMON, species=sid(16))))
    c.fair_dvs = lambda: True
    held = pcvalue.Entry((0, 1), (16, 0), 'Pidgey', 5, dvs=COMMON.dvs, locked=locked)
    c.pc_rated = lambda *args, **kwargs: rate([held])
    monkeypatch.setattr('pokesim.pcvalue.Rating.goes_when_full', False)
    full = replace(snapshot, party=(*snapshot.party, *[COMMON] * 4), box_counts=(19,) + (20,) * 11)
    for free, runs in ((1, not locked), (0, False)):
        view = replace(full, box_counts=(20 - free,) + (20,) * 11)
        assert {project['species'] for project in offered(c, view, nav)[1] if project.get('dv_hunt')} == ({sid(16)} if runs else set())
        # One met that is no better stays in the wild, so the last place is still there.
        assert not collection.improves(view, sid(16), (0,) * 5, lambda extra: rate([held]).adding(extra))


def hunt(key, species, **changes):
    return {'key': key, 'method': 'grass', 'map': MAPS['ROUTE_1'], 'species': sid(species), 'dv_hunt': True,
            'repeat': True, 'initial_count': 1, 'catch_goal': 1, **changes}


def weighed(candidates, tails, party=(COMMON,)):
    """What a draw of ``candidates`` offers, the projects by key and why each other was refused."""
    view = SimpleNamespace(s=postgame(party), nav=None, candidates=list(candidates), best_tails=tails, bars={}, skipped={},
                           travel={project['key']: 10 for project in candidates}, labels={}, unfunded=[], rated=lambda: [])
    options, projects, _, _ = Collection()._weigh(view, False, None)
    return options, projects, {key: why for key, (_, why, _) in view.skipped.items()}


def test_a_hunt_without_a_rating_runs_only_when_no_copy_is_held_and_ratings_can_be_read(monkeypatch):
    pidgey = replace(COMMON, species=sid(16))
    assert weighed([hunt('hunt', 16)], {}, (pidgey,))[::2] == ([], {'hunt': UNRATED})
    assert [option.key for option in weighed([hunt('hunt', 16)], {})[0]] == ['hunt']
    monkeypatch.setattr(collection, 'rating_problem', lambda: 'no cartridge')
    assert weighed([hunt('hunt', 16)], {})[::2] == ([], {'hunt': UNRATED})


def test_the_likelier_better_copy_is_hunted_first_and_one_rarer_than_one_in_1000_last():
    # The rare one is the nearest, and a species with no copy left is found at once.
    hunts_ = [hunt('rare', 19), hunt('likely', 16), hunt('some', 21)]
    options, projects, _ = weighed(hunts_, {sid(19): 0.1, sid(16): 20, sid(21): 1})
    assert [option.key for option in options] == ['likely', 'some', 'rare']
    assert [collection.turn(projects[key]).rare for key in ('likely', 'some', 'rare')] == [False, False, True]


def test_two_sources_under_one_key_are_each_judged_by_their_own_odds(monkeypatch):
    # Two rods on one map share a key.
    each = {'SUPER_ROD': 5000, 'GOOD_ROD': 20000}
    monkeypatch.setattr(cost, 'catch_frames', lambda *args, rod=None, **kw: cost.FRAMES_PER_CATCH + each[rod])
    good, bad = (hunt('pond', 16, rod=rod) for rod in ('SUPER_ROD', 'GOOD_ROD'))
    for pair in ((good, bad), (bad, good)):
        options, projects, _ = weighed([dict(project) for project in pair], {sid(16): 0.2})
        assert [option.key for option in options] == ['pond'] and projects['pond']['rod'] == 'SUPER_ROD'


def test_a_hunt_at_its_limit_ends_after_the_battle_it_is_in():
    c, snapshot, nav = done()
    begin(c, snapshot, nav)
    c.remaining = 0
    snapshot = later(c, snapshot, in_battle=1)
    assert c.project is not None
    later(c, snapshot)
    assert c.project is None


def test_a_shiny_hunt_ends_on_a_shiny_and_not_on_another_catch():
    c, snapshot, nav = done()
    pidgey = replace(COMMON, species=sid(16))
    project = {'method': 'grass', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True, 'initial_count': 0,
               'catch_goal': 1, 'shiny': True, 'aim': 'shiny', 'limit': 100000, 'key': 'shiny'}
    c._start(snapshot, nav, project, None, None)
    c.observe(replace(snapshot, frame=60, party=(COMMON, pidgey)), caught=sid(16))
    assert c.project is not None
    c.observe(replace(snapshot, frame=120, party=(COMMON, pidgey, replace(pidgey, dvs=SHINY))), caught=sid(16))
    assert c.project is None


def test_an_adventure_is_finished_when_nothing_is_missing_and_no_visit_waits():
    c, snapshot, nav = done(party=(COMMON, TAUROS))

    def finished(at=snapshot):
        offered(c, at, nav)
        return c.finished, c.only_filler
    assert finished() == (True, True)
    assert finished(replace(snapshot, owned=snapshot.owned - {19})) == (False, False)
    c.returned_events = dict(FOSSIL)
    assert finished() == (False, False)
    c.returned_events, c.milestones = {}, {'level_100': list(range(1, 151))}
    # The entry 151 can earn no credit here, so the turns are filler though the adventure is not finished.
    assert finished() == (False, True)
    c.milestones = {'level_100': list(range(1, 152))}
    c.set_demand({150: 1})
    assert finished() == (False, True)
