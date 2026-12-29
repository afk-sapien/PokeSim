"""What a Red, Blue or Yellow run does once its other work is done: shinies and rare better copies in turns, and a
League run only for money a hunt or a training needs."""
import math
import random
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokesim.invariants import Repeats
from pokesim.investment import SEARCH_BUDGET
from pokesim.planning import cost
from pokesim.planning.arbiter import Tier
from pokesim.policies import collection, marathon
from pokesim.policies.collection import MAPS, REPEATABLE, UNRATED, WORLD, Collection
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.strategy_data import EVENTS, ITEMS
from test_collection import sid, state
from test_strategy import flags, mon

PLAN = Goal('collect_plan', 'Plan', 'Plan')
SHINY = (15, 10, 10, 10, 10)
PERFECT = (15, 15, 15, 15, 15)
COMMON = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)


def postgame(party):
    return state(map=MAPS['ROUTE_1'], money=100000, hall_of_fame_count=1, owned=frozenset(range(1, 152)),
                 items=tuple((ITEMS[item], 10) for item in ('POKE_BALL', 'OLD_ROD', 'GOOD_ROD', 'SUPER_ROD')),
                 party=party)


def anywhere():
    """A navigator that has seen every map and finds all of them ten tiles away."""
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    return nav


def draw(party, searches, skipped=None):
    snapshot = postgame(party)
    c = Collection()
    c.quality_searches = {str(member.species): searches for member in party}
    c.observe(snapshot)
    return c.offers(snapshot, anywhere(), random.Random(0), skipped)


def hunts(party, searches, skipped=None):
    species = {member.species for member in party}
    projects = draw(party, searches, skipped)[1]
    return [project for project in projects.values() if project.get('dv_hunt') and project['species'] in species]


def done(money=999999, party=(COMMON,), balls=50):
    """A run with every entry, every credit and every event, whose species were all searched before."""
    items = ('OLD_ROD', 1), ('GOOD_ROD', 1), ('SUPER_ROD', 1), ('POKE_BALL', balls)
    snapshot = state(map=MAPS['ROUTE_1'], money=money, hall_of_fame_count=1, owned=frozenset(range(1, 152)), party=party,
                     items=tuple((ITEMS[item], count) for item, count in items if count),
                     event_flags=flags(*(event for event in EVENTS if event != 'EVENT_GAVE_FOSSIL_TO_LAB')))
    c = Collection()
    c.fair_dvs = lambda: True
    c.next_marathon = math.inf
    c.quality_searches = {str(species): SEARCH_BUDGET for species in range(256)}
    c.milestones = {'level_100': list(range(1, 152))}
    c.observe(snapshot)
    c.completed_champion = True
    return c, snapshot, anywhere()


def offered(c, snapshot, nav):
    options, projects, _, _ = c.offers(snapshot, nav, random.Random(0))
    return options, [projects[option.key] for option in options]


def test_at_the_money_cap_with_everything_done_a_run_hunts_and_never_enters_the_league():
    below = replace(COMMON, species=sid(128), level=90)
    for party in ((COMMON,), (COMMON, below)):
        c, snapshot, nav = done(party=party)
        options, projects = offered(c, snapshot, nav)
        assert options and all(project.get('shiny') or project.get('dv_hunt') or project['method'] == 'train'
                               for project in projects)
        c.pick(snapshot, nav, random.Random(0), PLAN)[2]()
        assert c.project['method'] != 'rematch'


@pytest.mark.parametrize('fair', [True, False])
def test_a_shiny_is_hunted_only_where_one_can_appear_and_none_is_held(fair):
    c, snapshot, nav = done(party=(COMMON, replace(COMMON, species=sid(16), dvs=SHINY)))
    c.fair_dvs = lambda: fair
    shinies = [project for project in offered(c, snapshot, nav)[1] if project.get('shiny')]
    assert shinies and sid(16) not in {project['species'] for project in shinies}
    assert fair or {project['method'] for project in shinies} == {'fish'}


def turn(c, snapshot, nav):
    """The hunt the run picks now, played to its limit."""
    c.pick(snapshot, nav, random.Random(0), PLAN)[2]()
    project = dict(c.project)
    c.remaining = 0
    c.observe(replace(snapshot, frame=snapshot.frame + 60))
    assert c.project is None
    return project


def test_a_hunt_at_its_limit_goes_behind_the_others_and_keeps_its_count():
    c, snapshot, nav = done()
    seen = [turn(c, snapshot, nav) for _ in range(12)]
    subjects = [(project['species'], bool(project.get('shiny'))) for project in seen]
    assert len(set(subjects)) == 12
    again = Collection()
    again.load(c.state_dict())
    assert again.hunt_turns == c.hunt_turns and sum(c.hunt_turns.values()) == 12


def test_spare_training_takes_turns_with_the_hunts_and_a_missing_credit_goes_first():
    spare = replace(COMMON, species=sid(128), level=90, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0))
    c, snapshot, nav = done(party=(COMMON, spare))
    assert {project['method'] for project in offered(c, snapshot, nav)[1]} > {'train'}
    c._start(snapshot, nav, next(p for p in offered(c, snapshot, nav)[1] if p['method'] == 'train'), None, None)
    c.remaining = 0
    c.observe(replace(snapshot, frame=60))
    assert c.project is None and c.hunt_turns == {f'train:{sid(128)}': 1}
    # A training that ran out of time rests first.
    c.clock = 10 ** 6
    later = offered(c, replace(snapshot, frame=60), nav)[1]
    assert later and not any(project['method'] == 'train' for project in later)
    # Tauros has no level 100 credit yet.
    c.milestones = {'level_100': [number for number in range(1, 152) if number != 128]}
    assert {project['method'] for project in offered(c, replace(snapshot, frame=60), nav)[1]} == {'train'}


def hunt(key, species, **changes):
    return {'key': key, 'method': 'grass', 'map': MAPS['ROUTE_1'], 'species': sid(species), 'dv_hunt': True,
            'repeat': True, 'initial_count': 1, 'catch_goal': 1, **changes}


def long_term(candidates, tails, party=(COMMON,)):
    """What a draw of ``candidates`` with no other work offers, the projects by key and why each other was refused."""
    c = Collection()
    c._shiny_hunts = lambda draw: ()
    snapshot = postgame(party)
    travel = {project['key']: 10 for project in candidates}
    projects = {project['key']: project for project in candidates}
    view = SimpleNamespace(s=snapshot, candidates=list(candidates), travel=travel, best_tails=tails, bars={})
    priced, refused = c._priced(view, candidates), {}
    assert not c.likely_hunts(priced, projects, travel, tails, {}, refused)
    return c.long_term(view, priced, projects, refused), projects, refused


def test_a_hunt_without_a_rating_runs_only_when_no_copy_is_held_and_ratings_can_be_read(monkeypatch):
    monkeypatch.setattr(collection, 'SEARCH_BUDGET', 0)
    pidgey = replace(COMMON, species=sid(16))
    assert long_term([hunt('hunt', 16)], {}, (pidgey,))[::2] == ([], {'hunt': UNRATED})
    options, _, _ = long_term([hunt('hunt', 16)], {})
    assert [option.key for option in options] == ['hunt']
    monkeypatch.setattr(collection, 'rating_problem', lambda: 'no cartridge')
    assert long_term([hunt('hunt', 16)], {})[::2] == ([], {'hunt': UNRATED})


def test_two_sources_under_one_key_are_each_judged_by_their_own_odds(monkeypatch):
    # Two rods on one map share a key, and the draw's projects hold only the last one.
    each = {'SUPER_ROD': 5000, 'GOOD_ROD': 20000}
    monkeypatch.setattr(cost, 'catch_frames', lambda *args, rod=None, **kw: cost.FRAMES_PER_CATCH + each[rod])
    good, bad = (hunt('pond', 16, rod=rod) for rod in ('SUPER_ROD', 'GOOD_ROD'))
    for pair in ((good, bad), (bad, good)):
        options, projects, _ = long_term([dict(project) for project in pair], {sid(16): 0.2})
        assert [option.key for option in options] == ['pond'] and projects['pond']['rod'] == 'SUPER_ROD'


def test_the_marathon_comes_early_only_when_no_hunt_is_left():
    c, snapshot, nav = done()
    c.director.completed.update({str(n): 1 for n in range(4)})
    nav.can_cut, snapshot = True, replace(snapshot, saffron_open=True)
    assert not any(project['method'] == 'marathon' for project in offered(c, snapshot, nav)[1])
    c.long_term = lambda *args: []
    assert [project['method'] for project in offered(c, snapshot, nav)[1]] == ['marathon']
    # Its last run was dry, so the draw stays empty until its cooldown ends.
    c.clock, c.repeats = 5000, Repeats()
    c.repeats.dry = {option.key: 4000 for option in offered(c, snapshot, nav)[0]}
    assert c.pick(replace(snapshot, frame=700), nav, random.Random(0), PLAN) is None
    assert c.idle_until == 700 + 4000 + marathon.INTERVAL - 5000


def test_a_long_term_hunt_ends_after_the_battle_it_is_in():
    c, snapshot, nav = done()
    c.pick(snapshot, nav, random.Random(0), PLAN)[2]()
    c.remaining = 0
    c.observe(replace(snapshot, frame=60, in_battle=1))
    assert c.project is not None
    c.observe(replace(snapshot, frame=120))
    assert c.project is None and sum(c.hunt_turns.values()) == 1


def test_a_shiny_hunt_ends_on_a_shiny_and_not_on_another_catch():
    c, snapshot, nav = done()
    c.quality_searches = {}
    pidgey = replace(COMMON, species=sid(16))
    project = {'method': 'grass', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True, 'initial_count': 0,
               'catch_goal': 1, 'shiny': True, 'aim': 'shiny', 'limit': 100000, 'key': 'shiny'}
    c._start(snapshot, nav, project, None, None)
    c.observe(replace(snapshot, frame=60, party=(COMMON, pidgey)), caught=sid(16))
    assert c.project is not None
    c.observe(replace(snapshot, frame=120, party=(COMMON, pidgey, replace(pidgey, dvs=SHINY))), caught=sid(16))
    assert c.project is None and not c.hunt_turns


def test_a_league_run_earns_money_only_for_a_goal_that_needs_it():
    c, snapshot, nav = done(money=100, balls=0)
    options, projects = offered(c, snapshot, nav)
    laps = [project for project in projects if project['method'] == 'rematch']
    assert len(laps) == 1 and laps[0]['serves']['method'] in REPEATABLE
    assert next(option.tier for option, project in zip(options, projects) if project is laps[0]) == Tier.UPKEEP
    # Funded, the same hunt needs no run.
    c, snapshot, nav = done(money=200000)
    assert not [project for project in offered(c, snapshot, nav)[1] if project['method'] == 'rematch']
