"""The bot's own jobs in the queue: which work is one, the order, and what stays when nothing can be ranked."""
import json
import random
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.gen2 import jobs as gen2_jobs
from pokesim.planning import jobs as record
from pokesim.policies import jobs as gen1_jobs
from pokesim.policies.collection import MAPS
from pokesim.runtime.jobs import APART, Jobs
from pokesim.state.domains import restarted
from red_postgame import full_postgame, postgame
from test_gen2_postgame import clock, expedition, lead, mon, snapshot
from tests.fake_requests import FakePolicy

SNAPSHOT = SimpleNamespace(in_battle=False, valid=True)
TRAIN = record.train('Eevee', 133, 50, 'key')
CATCH = record.catch('Abra', 63, False)
BETTER = record.better('Ditto', 132)
RACE = record.marathon()


class Kept(dict):
    def set(self, key, value):
        self[key] = json.loads(json.dumps(value))


def shown(jobs, policy):
    view = jobs.view(policy, SNAPSHOT)
    return [(row['title'], row['state']) for row in view['jobs']], view['why']


def test_the_running_job_leads_and_three_follow():
    policy, jobs = FakePolicy(), Jobs(Kept())
    policy.now, policy.ranked = record.Now(TRAIN, 'Heal the party'), (CATCH, TRAIN, BETTER, RACE, record.better('Mew', 151))
    jobs.tick(policy, SNAPSHOT, 0)
    assert shown(jobs, policy) == ([('Train Eevee to level 50', 'running'), ('Catch Abra', 'next'),
                                    ('Get a better Ditto', 'next'), ('Run the marathon', 'next')], None)
    assert jobs.view(policy, SNAPSHOT)['jobs'][0]['note'] == 'Heal the party'
    # The page never gets the key, which tells a Pokémon's DVs.
    assert 'key' not in json.dumps(jobs.view(policy, SNAPSHOT)['jobs'])


def test_the_last_ranking_stands_in_the_league_and_after_a_restart():
    store, policy = Kept(), FakePolicy()
    jobs = Jobs(store)
    policy.ranked = (CATCH, BETTER)
    jobs.tick(policy, SNAPSHOT, 0)
    policy.now, policy.ranked = record.Now(why=record.AFTER_LEAGUE), None
    again = Jobs(store)
    for run in (jobs, again):
        run.tick(policy, SNAPSHOT, APART)
        assert shown(run, policy) == ([('Catch Abra', 'next'), ('Get a better Ditto', 'next')], record.AFTER_LEAGUE)
    policy.done = {CATCH.subject}
    assert shown(again, policy)[0] == [('Get a better Ditto', 'next')]
    policy.done = {CATCH.subject, BETTER.subject}
    assert shown(again, policy) == ([], None)


def test_a_new_job_asks_for_a_new_ranking_and_two_are_never_close():
    policy, jobs, asked = FakePolicy(), Jobs(Kept()), []
    policy.bot_jobs = lambda snapshot: asked.append(1) or ()
    jobs.tick(policy, SNAPSHOT, 0)
    jobs.tick(policy, SNAPSHOT, APART * 5)
    assert len(asked) == 1
    policy.now = record.Now(TRAIN)
    jobs.tick(policy, SNAPSHOT, APART * 5 + 1)
    policy.now = record.Now(CATCH)
    jobs.tick(policy, SNAPSHOT, APART * 5 + 2)
    assert len(asked) == 2
    jobs.tick(policy, SNAPSHOT, APART * 6 + 1)
    assert len(asked) == 3
    jobs.tick(policy, SimpleNamespace(in_battle=True, valid=True), APART * 90)
    assert len(asked) == 3


def test_the_story_hides_the_jobs_and_a_new_game_drops_them():
    store, policy = Kept(), FakePolicy()
    jobs = Jobs(store)
    policy.ranked = (CATCH,)
    jobs.tick(policy, SNAPSHOT, 0)
    policy.story = {'title': record.CHAMPION, 'note': '3 of 8 badges'}
    assert jobs.view(policy, SNAPSHOT) == {'story': policy.story, 'jobs': [], 'why': None}
    policy.story = None
    jobs.new_game()
    assert shown(jobs, policy) == ([], None)
    assert record.KEY in {domain.key for domain in restarted(1)}


def test_one_species_found_in_two_places_is_one_job():
    assert record.distinct([CATCH, None, record.catch('Abra', 63, False), BETTER]) == (CATCH, BETTER)


ABRA, KADABRA, EEVEE = 148, 38, 102


@pytest.mark.parametrize('project,title', [
    ({'method': 'grass', 'species': ABRA}, 'Catch Abra'),
    ({'method': 'gift', 'species': EEVEE}, 'Catch another Eevee'),
    ({'method': 'surf', 'species': EEVEE, 'dv_hunt': True}, 'Get a better Eevee'),
    ({'method': 'train', 'parent': ABRA, 'target_level': 40, 'trainee_key': 'k'}, 'Train Abra to level 40'),
    ({'method': 'day_care', 'parent': ABRA, 'trainee_key': 'k'}, 'Train Abra to level 100'),
    ({'method': 'evolve', 'parent': ABRA, 'species': KADABRA}, 'Evolve Abra into Kadabra'),
    ({'method': 'marathon'}, 'Run the marathon'),
    *(({'method': method}, None) for method in ('rematch', 'trainer', 'explore', 'rod', 'amber', 'return_fossil')),
])
def test_gen1_only_long_goals_are_jobs(project, title):
    found = gen1_jobs.job(project, {133})
    assert (found and found.title) == title


def gen1_policy(make=postgame, **extra):
    collection, state, nav = make()
    return SimpleNamespace(collection=collection, nav=nav, rng=random.Random(3), goal=None, goal_offer=None, requests=None,
                           **extra), state


@pytest.mark.parametrize('make', [postgame, full_postgame], ids=['postgame', 'full'])
def test_gen1_ranks_the_jobs_as_the_draw_does_and_changes_nothing(make):
    policy, state = gen1_policy(make)
    policy.collection.director.monitor.stood_down()
    before, saved = policy.rng.getstate(), deepcopy(policy.collection.state_dict())
    found = gen1_jobs.ranked(policy, state)
    assert policy.rng.getstate() == before and policy.collection.state_dict() == saved
    rows, _ = policy.collection.catalogue(state, policy.nav, policy.rng)
    wanted = dict.fromkeys(row['params']['species'] for row in rows if row['feasible'] and row['kind'] in gen1_jobs.CAUGHT)
    caught = [job.species for job in found if job.kind in ('catch', 'better')]
    assert caught and caught == list(wanted)[:len(caught)]


def test_gen1_a_league_run_is_no_job_and_says_so():
    policy, state = gen1_policy()
    policy.collection.project = {'method': 'rematch'}
    assert gen1_jobs.now(policy, state) == record.Now(why=record.AFTER_LEAGUE)
    policy.collection.project = None
    assert gen1_jobs.now(policy, replace(state, map=MAPS['LANCES_ROOM'])).why == record.AFTER_LEAGUE
    assert gen1_jobs.ranked(policy, replace(state, map=MAPS['LANCES_ROOM'])) is None


def test_gen1_an_errand_is_a_note_on_the_job_it_serves():
    policy, state = gen1_policy()
    policy.collection.project = {'method': 'grass', 'species': ABRA}
    policy.goal = SimpleNamespace(title='Heal the party')
    policy.goal_offer = SimpleNamespace(goal=policy.goal, kind='heal')
    assert gen1_jobs.now(policy, state).note == 'Heal the party'
    policy.goal_offer.kind = 'collection'
    assert gen1_jobs.now(policy, state).note is None
    policy.requests = SimpleNamespace(active=object())
    assert gen1_jobs.now(policy, state) == record.Now()


def test_gen1_the_story_is_one_entry_until_the_champion():
    policy, state = gen1_policy()
    assert gen1_jobs.story(policy, state) is None
    policy.collection.completed_champion = False
    assert gen1_jobs.story(policy, replace(state, badges=0b111)) == {'title': 'Become Champion', 'note': '3 of 8 badges'}


def gen2_policy(data, **fields):
    policy = expedition(data)
    vars(policy).update(completed={'champion': 1, 'red': 1}, requests=None, in_league=lambda snapshot: False,
                        ladder_record=None, collection_goal=None, **fields)
    return policy


def test_gen2_reads_the_job_of_the_rung_that_runs(data):
    policy, state = gen2_policy(data), snapshot([lead()], [mon(16, level=33)])
    goal = policy.goal = policy.collection_goal = SimpleNamespace(key='collection_hunt', label='Search', species=16, trip=None)
    policy.ladder_record = 'hunt'
    found = gen2_jobs.now(policy, state, 'day')
    assert (found.job.kind, found.job.species, found.note) == ('better', 16, None)
    state.owned.discard(16)
    assert gen2_jobs.now(policy, state, 'day').job.kind == 'catch'
    policy.goal = SimpleNamespace(key='heal', label='Restore the team', trip=None)
    assert gen2_jobs.now(policy, state, 'day').note == 'Restore the team'
    policy.goal, policy.ladder_record = goal, 'postgame'
    policy.collection['postgame'] = {'activity': {'kind': 'train', 'species': 16, 'identity': [4321, [0, 8, 8, 8, 8]],
                                                  'level_goal': 40}}
    training = gen2_jobs.now(policy, state, 'day').job
    assert (training.kind, training.level) == ('train', 40) and not gen2_jobs.met(state, training)
    assert gen2_jobs.met(snapshot([lead()], [mon(16, level=40)]), training)
    policy.ladder_record = 'super_rod'
    assert gen2_jobs.now(policy, state, 'day') == record.Now(why='Starts after this: Search')


def test_gen2_the_league_and_the_tower_say_what_the_jobs_wait_for(data):
    policy, state = gen2_policy(data), snapshot([lead()])
    policy.collection['funding'] = 4
    assert gen2_jobs.now(policy, state, 'day').why == record.AFTER_LEAGUE
    policy.collection.clear()
    policy.collection['tower'] = {'phase': 1}
    assert gen2_jobs.now(policy, state, 'day').why == gen2_jobs.AFTER_TOWER
    policy.in_league = lambda snapshot: True
    assert gen2_jobs.ranked(policy, state, clock(), None, 'day') is None


def test_gen2_red_is_a_job_between_the_champion_and_him(data):
    policy, state = gen2_policy(data), snapshot([lead()])
    policy.completed, state.badges = {'champion': 1}, 0x3FF
    assert gen2_jobs.story(policy, state) is None
    found = gen2_jobs.now(policy, state, 'day')
    assert (found.job.title, found.note) == ('Beat Red', '2 of 8 Kanto badges')
    policy.completed = {}
    assert gen2_jobs.now(policy, state, 'day') == record.Now()
    assert gen2_jobs.story(policy, state) == {'title': 'Become Champion', 'note': '8 of 8 badges'}
