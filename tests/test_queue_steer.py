"""A person skips a turn, moves one up and asks for a marathon (docs/design/goal-queue.md)."""
import json
import random
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokecore.identity import family
from pokesim.gen2 import collection as gen2_collection
from pokesim.gen2 import marathon as johto
from pokesim.gen2 import postgame as gen2_postgame
from pokesim.gen2 import requests as gen2_requests
from pokesim.gen2.policy import Goal
from pokesim.planning import jobs as record
from pokesim.planning import queue as q
from pokesim.planning.jobs import BETTER, MARATHON, SHINY, TRAIN
from pokesim.policies import marathon, requests
from pokesim.policies.collection import turn_kind
from pokesim.runtime.jobs import Jobs
from pokesim.runtime.requests import Requests
from pokesim.runtime.trace import QueueHost
from red_postgame import PLAN
from red_postgame import postgame as red
from test_gen1_requests import ask, hunt, step
from test_gen2_marathon import at, journal
from test_gen2_requests import adventure
from test_gen2_turns import Run
from test_rotation_gen1 import COMMON, TAUROS, done
from tests.fake_requests import FakePolicy
from tests.fake_requests import hunt as hunt_row

SNAPSHOT = SimpleNamespace(in_battle=False, valid=True)


class Kept(dict):
    def set(self, key, value):
        self[key] = json.loads(json.dumps(value))


def job(make, *args):
    found = make(*args)
    return replace(found, turn=f'{found.kind}:{found.species}')


ABRA, DITTO, MEW = job(record.shiny, 'Abra', 63), job(record.better, 'Ditto', 132), job(record.shiny, 'Mew', 151)
EEVEE, RACE = job(record.train, 'Eevee', 133, 50, 'key'), job(record.marathon)


@pytest.fixture
def listed():
    """(policy, jobs) while a shiny hunt runs and three jobs follow."""
    policy, jobs = FakePolicy(), Jobs(Kept())
    policy.now, policy.ranked = record.Now(ABRA), (ABRA, EEVEE, DITTO, MEW)
    jobs.tick(policy, SNAPSHOT)
    return policy, jobs


def titles(policy, jobs):
    return [row['title'] for row in jobs.view(policy, SNAPSHOT)['jobs']]


def do(policy, jobs, op, wanted):
    change = jobs.change(policy, SNAPSHOT, op, wanted.id)
    jobs.steer(change)
    return change


def test_each_row_says_what_a_person_can_do_with_it(listed):
    policy, jobs = listed
    rows = jobs.view(policy, SNAPSHOT)['jobs']
    assert [(row['skip'], row['up']) for row in rows] == [(True, False), (True, False), (True, True), (True, True)]
    policy.now = record.Now(ABRA, record.EARNING)
    jobs.tick(policy, SNAPSHOT)
    assert not jobs.view(policy, SNAPSHOT)['jobs'][0]['skip']
    with pytest.raises(ValueError, match=record.FIXED):
        jobs.change(policy, SNAPSHOT, 'skip', ABRA.id)


def test_moving_a_job_up_passes_the_one_before_it(listed):
    policy, jobs = listed
    assert do(policy, jobs, 'up', MEW) == {'op': record.LEAD, 'turns': [EEVEE.turn, MEW.turn, DITTO.turn]}
    assert titles(policy, jobs)[1:] == [EEVEE.title, MEW.title, DITTO.title]
    do(policy, jobs, 'up', MEW)
    assert titles(policy, jobs)[1:] == [MEW.title, EEVEE.title, DITTO.title]
    with pytest.raises(ValueError, match=record.NEXT):
        jobs.change(policy, SNAPSHOT, 'up', MEW.id)
    with pytest.raises(ValueError, match=record.GONE):
        jobs.change(policy, SNAPSHOT, 'up', 'shiny-1-0')


def test_a_skipped_job_goes_to_the_end_and_a_running_one_shows_that_it_stops(listed):
    policy, jobs = listed
    assert do(policy, jobs, 'skip', EEVEE) == {'op': record.SKIP, 'turn': EEVEE.turn}
    assert titles(policy, jobs) == [ABRA.title, DITTO.title, MEW.title, EEVEE.title]
    do(policy, jobs, 'skip', ABRA)
    first = jobs.view(policy, SNAPSHOT)['jobs'][0]
    assert (first['title'], first['state'], first['skip']) == (ABRA.title, 'leaving', False)
    policy.now, policy.ranked = record.Now(DITTO), (DITTO, MEW, EEVEE, ABRA)
    jobs.tick(policy, SNAPSHOT)
    assert jobs.view(policy, SNAPSHOT)['jobs'][0]['state'] == 'running'


def test_an_older_store_lists_jobs_that_cannot_be_steered():
    store = Kept()
    store.set(record.KEY, [{name: value for name, value in EEVEE.to_dict().items() if name != 'turn'}])
    assert Jobs(store).view(FakePolicy(), SNAPSHOT)['jobs'][0]['skip'] is False


def test_an_edit_of_the_turns_is_a_trace_input_like_one_of_the_requests():
    steered = []
    host = QueueHost()
    host.policy = SimpleNamespace(requests=Requests(), steer=steered.append)
    host.play_clock = SimpleNamespace(frames=5)
    changes = [{'op': record.SKIP, 'turn': 'shiny:63'}, {'op': record.LEAD, 'turns': ['train:133']}]
    host.take_queue([(0, changes[0]), (1, changes[1])])
    host.feed_queue()
    host.feed_queue()
    assert steered == changes


# ---- requests ----

def test_a_skipped_request_goes_behind_the_others_and_keeps_its_count():
    asked = Requests()
    for row in (hunt_row('a', success='any'), hunt_row('b', species=7), hunt_row('c', species=1)):
        asked.edit({'op': 'add', 'request': row})
    asked.run('a')
    for clock in range(0, 601, 60):
        asked.tick(clock)
    asked.saw()
    asked.edit({'op': 'skip', 'id': 'a', 'version': 3}, 600)
    assert asked.running is None and [row.id for row in asked] == ['b', 'c', 'a'] and asked.queue.version == 4
    behind = asked.queue.requests[-1]
    # Its two hours count on, so skipping gives a plain hunt no new time.
    assert (behind.spent, behind.seen, behind.began) == (600, 1, (0, 0)) and behind.rests == 600 + q.REST
    asked.run('b')
    assert not asked.resting


def test_a_shiny_hunt_at_its_limit_goes_to_the_back_and_keeps_its_count():
    asked = Requests()
    for row in (hunt_row('a', encounters=1), hunt_row('b', species=7)):
        asked.edit({'op': 'add', 'request': row})
    asked.run('a')
    asked.saw()
    asked.tick(60)
    assert [(row.id, row.seen) for row in asked] == [('b', 0), ('a', 1)] and asked.queue.ended == ()


# ---- Red, Blue and Yellow ----

def shown(c, s, nav):
    c.choose(s, nav, random.Random(0), PLAN)
    return c.project


def test_gen1_a_skipped_turn_gives_way_to_another_kind():
    c, s, nav = done(party=(TAUROS, COMMON))
    kinds = []
    for frame in range(6):
        c.observe(replace(s, frame=frame))
        project = shown(c, s, nav)
        kinds.append(turn_kind(project))
        c.rotation.steer({'op': record.SKIP, 'turn': c.rotation.name})
    assert all(now != then for now, then in zip(kinds, kinds[1:])) and set(kinds) >= {SHINY, TRAIN, BETTER}


def test_gen1_what_was_moved_up_is_the_next_turn():
    c, s, nav = done(party=(TAUROS, COMMON))
    first = turn_kind(shown(c, s, nav))
    from pokesim.policies.collection import turn
    later = [turn(project) for project in c.ranking if turn_kind(project) != first][-1]
    c.rotation.steer({'op': record.LEAD, 'turns': [later.name]})
    c.rotation.steer({'op': record.SKIP, 'turn': c.rotation.name})
    shown(c, s, nav)
    assert c.rotation.name == later.name


def test_gen1_a_skipped_marathon_is_called_off():
    c, s, nav = done()
    c.project = None
    race = {**marathon.candidate(), 'key': 'marathon'}
    c._start(s, nav, race, None, None)
    assert c.rotation.kind == MARATHON
    c.rotation.steer({'op': record.SKIP, 'turn': c.rotation.name})
    shown(c, s, nav)
    assert c.rotation.kind != MARATHON and c.marathon_records['last']['finished'] is False


def ready(s):
    return replace(s, saffron_open=True)


def test_gen1_a_marathon_request_runs_and_ends_as_done_at_the_finish():
    c, s, nav = red()
    s, nav.can_cut = ready(s), True
    race = q.Request('m', q.MARATHON, {}, 'Run the marathon', hours=None)
    asked = ask(c, race, hunt())
    step(c, s)
    goal = c.choose(s, nav, random.Random(3), PLAN)
    assert goal.key == 'collect_marathon' and asked.running == 'm' and not asked.keys
    c.project['checkpoint'] = len(marathon.COURSE)
    c._end_project(c.project, True)
    assert [(row.request.id, row.how) for row in asked.queue.ended] == [('m', q.DONE)]
    assert c.marathon_records['completed'] == 1


@pytest.mark.parametrize('saffron, cut, why', [(False, True, 'Saffron'), (True, False, 'Cut')])
def test_gen1_a_marathon_that_cannot_start_waits_with_the_reason(saffron, cut, why):
    c, s, nav = red()
    s, nav.can_cut = replace(s, saffron_open=saffron), cut
    asked = ask(c, q.Request('m', q.MARATHON, {}, 'Run the marathon', hours=None))
    step(c, s)
    c.choose(s, nav, random.Random(3), PLAN)
    assert why in asked.waits['m']


def test_gen1_a_marathon_request_that_runs_out_of_time_is_tried_again_later():
    c, s, nav = red()
    s, nav.can_cut = ready(s), True
    asked = ask(c, q.Request('m', q.MARATHON, {}, 'Run the marathon', hours=None))
    step(c, s)
    c.choose(s, nav, random.Random(3), PLAN)
    c.remaining = 0
    assert c._out_of_time(c.project, s)
    c._end_project(c.project, False)
    c.choose(s, nav, random.Random(3), PLAN)
    assert asked.waits['m'] == q.STUCK and len(asked) == 1


def test_gen1_every_kind_of_request_has_an_offer():
    assert requests.OFFERS.keys() == {q.HUNT, q.TRAIN, q.EVOLVE, q.MARATHON}


# ---- Gold, Silver and Crystal ----

@pytest.fixture
def run(data, monkeypatch):
    return Run(data, monkeypatch)


def test_gen2_a_skipped_turn_gives_way_to_another_kind(run):
    run.open = {SHINY: 16, TRAIN: 19, BETTER: 21}
    kinds = []
    for _ in range(7):
        kinds.append(run.decide())
        run.policy.turns.rotation.steer({'op': record.SKIP, 'turn': run.policy.turns.rotation.name})
    assert set(kinds[:3]) == {SHINY, TRAIN, BETTER} and all(now != then for now, then in zip(kinds, kinds[1:]))


def test_gen2_a_turn_is_skipped_only_after_the_battle(run):
    run.open = {SHINY: 16, TRAIN: 19}
    first = run.decide()
    run.policy.turns.rotation.steer({'op': record.SKIP, 'turn': run.policy.turns.rotation.name})
    run.state.in_battle = 1
    assert run.decide() == first
    run.state.in_battle = 0
    assert run.decide() != first


def test_gen2_what_was_moved_up_is_the_next_turn(run):
    run.open = {SHINY: 16, TRAIN: 19, BETTER: 21}
    run.decide()
    last = run.policy.turns.coming[-1]
    assert last.turn == f'{last.kind}:{family(last.species)}'
    run.policy.turns.rotation.steer({'op': record.LEAD, 'turns': [last.turn]})
    run.policy.turns.rotation.steer({'op': record.SKIP, 'turn': run.policy.turns.rotation.name})
    assert run.decide() == last.kind


def test_gen2_a_skipped_marathon_is_called_off(run):
    run.open = {MARATHON: 16}
    assert run.decide() == MARATHON
    race = gen2_postgame.state(run.policy)['activity']
    race.update(johto.candidate(SimpleNamespace(frame=0)))
    run.open = {TRAIN: 19}
    run.policy.turns.rotation.steer({'op': record.SKIP, 'turn': run.policy.turns.rotation.name})
    assert run.decide() == TRAIN
    assert johto.records(run.policy)['records']['last']['finished'] is False


RACE_ROW = {'id': 'm', 'kind': 'marathon', 'label': 'Run the marathon', 'hours': None, 'target': {}}


@pytest.fixture(params=[('champion',), ('champion', 'red')], ids=['before Red', 'after Red'])
def racer(request, data, monkeypatch):
    """(policy, decide) of a Champion whose queue asks for a marathon and then a hunt."""
    policy, state, mem = adventure(data, rows=(RACE_ROW,))
    policy.completed = dict.fromkeys(request.param, 1)
    policy.no_route_waiting = lambda goal: False
    monkeypatch.setattr(johto, 'closed', lambda policy, snapshot: None)
    # Short visits go before a marathon that has not started and never into one.
    visits = []
    monkeypatch.setattr(gen2_collection, 'short_work', lambda *args: visits.append(johto.race(policy)))

    def decide():
        gen2_requests.suspend(policy, state)
        plan = gen2_collection.journey if 'red' in policy.completed else gen2_requests.before_red
        goal = plan(policy, state, mem, Goal)
        assert not any(visits)
        return goal, policy.requests
    return policy, decide


def test_gen2_a_marathon_request_runs_to_its_end_and_is_done(racer, data):
    policy, decide = racer
    goal, asked = decide()
    assert goal.key == 'collection_marathon' and asked.running == 'm'
    # A request added later and moved to the front does not cut into the race.
    asked.edit({'op': 'add', 'request': hunt_row('h', species=16, success='any')})
    asked.edit({'op': 'move', 'id': 'h', 'place': 0})
    frame = 4000
    for point in johto.course(data).points:
        goal, _ = decide()
        assert goal.key == 'collection_marathon' and asked.running == 'm'
        frame += 600
        gen2_postgame.observe(policy, at(point, frame))
    assert [(row.request.id, row.how) for row in asked.queue.ended] == [('m', q.DONE)]
    assert [row['title'] for row in journal(johto.take_events(policy))][-1] == 'Johto Marathon finished!'
    assert decide()[0].key != 'collection_marathon'


@pytest.mark.parametrize('op', ['cancel', 'skip'])
def test_gen2_a_marathon_request_that_leaves_ends_the_race(racer, op):
    policy, decide = racer
    _, asked = decide()
    asked.edit({'op': op, 'id': 'm'}, 100)
    decide()
    assert johto.race(policy) is None and asked.running is None
    assert johto.records(policy)['records']['last']['finished'] is False


def test_gen2_a_marathon_that_ran_out_of_time_is_tried_again_later(racer, data):
    policy, decide = racer
    _, asked = decide()
    race = johto.race(policy)
    gen2_postgame.observe(policy, at(johto.course(data).points[0], race['started_frame'] + marathon.BUDGET))
    assert johto.race(policy) is None
    decide()
    assert asked.waits == {'m': q.STUCK} and len(asked) == 1


def test_gen2_a_marathon_that_cannot_start_waits_with_the_reason(data):
    policy, state, mem = adventure(data, rows=(RACE_ROW,))
    policy.completed = {'champion': 1, 'red': 1}
    gen2_collection.journey(policy, state, mem, Goal)
    assert policy.requests.waits['m'] in ('Needs a Pokémon that knows Cut', 'Sudowoodo blocks Route 36')
