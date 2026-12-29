"""The bot's own jobs in the queue: which work is one, the order, and what stays when nothing can be ranked."""
import json
import random
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.gen2 import jobs as gen2_jobs
from pokesim.gen2 import postgame as gen2_postgame
from pokesim.planning import jobs as record
from pokesim.planning.arbiter import Candidate, Tier
from pokesim.policies import jobs as gen1_jobs
from pokesim.policies.collection import MAPS
from pokesim.runtime.jobs import Jobs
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
    return [(row['title'], row['state']) for row in jobs.view(policy, SNAPSHOT)['jobs']]


def test_the_running_job_leads_and_three_follow():
    policy, jobs = FakePolicy(), Jobs(Kept())
    policy.now, policy.ranked = record.Now(TRAIN, '2 of 8'), (CATCH, TRAIN, BETTER, RACE, record.better('Mew', 151))
    jobs.tick(policy, SNAPSHOT)
    assert shown(jobs, policy) == [('Train Eevee to level 50', 'running'), ('Catch Abra', 'next'),
                                   ('Get a better Ditto', 'next'), ('Run the marathon', 'next')]
    assert jobs.view(policy, SNAPSHOT)['jobs'][0]['note'] == '2 of 8'
    # The page never gets the key, which tells a Pokémon's DVs.
    assert 'key' not in json.dumps(jobs.view(policy, SNAPSHOT)['jobs'])


def test_the_last_ranking_stands_in_the_league_and_after_a_restart():
    store, policy = Kept(), FakePolicy()
    jobs = Jobs(store)
    policy.ranked = (CATCH, BETTER)
    jobs.tick(policy, SNAPSHOT)
    # The list goes into the store with a save of the game and has no write of its own.
    assert not store
    jobs.flush()
    policy.now, policy.ranked = record.Now(), None
    again = Jobs(store)
    for run in (jobs, again):
        run.tick(policy, SNAPSHOT)
        assert shown(run, policy) == [('Catch Abra', 'next'), ('Get a better Ditto', 'next')]
    policy.done = {CATCH.subject}
    assert shown(again, policy) == [('Get a better Ditto', 'next')]
    policy.done = {CATCH.subject, BETTER.subject}
    assert shown(again, policy) == []


def test_only_a_new_pick_or_a_new_job_reads_the_ranking_again():
    policy, jobs, asked, pick = FakePolicy(), Jobs(Kept()), [], [None]
    policy.bot_jobs = lambda snapshot: asked.append(1) or ()
    policy.bot_pick = lambda: pick[0]
    jobs.tick(policy, SNAPSHOT)
    assert asked == []
    pick[0] = [TRAIN]
    jobs.tick(policy, SimpleNamespace(in_battle=True, valid=True))
    assert asked == []
    for _ in range(3):
        jobs.tick(policy, SNAPSHOT)
    assert len(asked) == 1
    pick[0] = [TRAIN]
    jobs.tick(policy, SNAPSHOT)
    assert len(asked) == 2
    policy.now = record.Now(TRAIN)
    jobs.tick(policy, SNAPSHOT)
    policy.now = record.Now()
    jobs.tick(policy, SNAPSHOT)
    assert len(asked) == 3


def test_the_story_hides_the_jobs_and_a_new_game_drops_them():
    store, policy = Kept(), FakePolicy()
    jobs = Jobs(store)
    policy.ranked = (CATCH,)
    jobs.tick(policy, SNAPSHOT)
    policy.story = {'title': record.CHAMPION, 'note': '3 of 8 badges'}
    assert jobs.view(policy, SNAPSHOT) == {'story': policy.story, 'jobs': []}
    policy.story = None
    jobs.new_game()
    assert shown(jobs, policy) == []
    assert record.KEY in {domain.key for domain in restarted(1)}


def test_one_species_found_in_two_places_is_one_job():
    assert record.distinct([CATCH, None, record.catch('Abra', 63, False), BETTER]) == (CATCH, BETTER)


ABRA, KADABRA, EEVEE = 148, 38, 102


@pytest.mark.parametrize('project,title', [
    ({'method': 'grass', 'species': ABRA}, 'Catch Abra'),
    ({'method': 'gift', 'species': EEVEE}, 'Get another Eevee'),
    ({'method': 'grass', 'species': EEVEE, 'needed_capture': True}, 'Catch an Eevee for a trade'),
    ({'method': 'surf', 'species': EEVEE, 'dv_hunt': True}, 'Get a better Eevee'),
    ({'method': 'surf', 'species': EEVEE, 'shiny': True}, 'Hunt a shiny Eevee'),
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
def test_gen1_lists_the_jobs_of_the_draw_it_picked_from_and_never_draws_again(make, monkeypatch):
    policy, state = gen1_policy(make)
    collection = policy.collection
    collection._visits_ready = lambda draw: []
    rows, _ = collection.catalogue(state, policy.nav, policy.rng)
    assert gen1_jobs.ranked(policy, state) is None
    start = collection.pick(state, policy.nav, policy.rng, SimpleNamespace(key='collection'))[2]
    assert collection.ranking is None
    start()
    monkeypatch.setattr(type(collection), 'offers', None)
    found = gen1_jobs.ranked(policy, state)
    assert found[0].subject == gen1_jobs.job(collection.project, state.owned).subject
    wanted = dict.fromkeys(row['params']['species'] for row in rows if row['feasible'] and row['kind'] in gen1_jobs.CAUGHT)
    caught = [job.species for job in found if job.kind in ('catch', 'better', 'shiny')]
    assert caught and caught == list(wanted)[:len(caught)]


def test_a_money_run_with_no_named_job_shows_the_next_catch():
    policy, jobs = FakePolicy(), Jobs(Kept())
    policy.now, policy.ranked = record.Now(note=record.EARNING), (TRAIN, BETTER, CATCH)
    jobs.tick(policy, SNAPSHOT)
    assert shown(jobs, policy) == [('Get a better Ditto', 'running'), ('Train Eevee to level 50', 'next'),
                                   ('Catch Abra', 'next')]
    assert jobs.view(policy, SNAPSHOT)['jobs'][0]['note'] == 'Earning money for it'


def test_gen1_a_league_run_shows_the_job_it_earns_money_for():
    policy, state = gen1_policy()
    policy.collection.project = {'method': 'rematch', 'serves': {'method': 'grass', 'species': ABRA}}
    found = gen1_jobs.now(policy, replace(state, map=MAPS['LANCES_ROOM']))
    assert (found.job.title, found.note) == ('Catch Abra', record.EARNING)
    # A run an older save started names no goal.
    policy.collection.project = {'method': 'rematch'}
    assert gen1_jobs.now(policy, state) == record.Now()
    policy.collection.project = None
    assert gen1_jobs.now(policy, replace(state, map=MAPS['LANCES_ROOM'])) == record.Now()


def test_gen1_the_running_project_is_the_job_unless_a_request_runs():
    policy, state = gen1_policy()
    policy.collection.project = {'method': 'grass', 'species': ABRA}
    assert gen1_jobs.now(policy, state) == record.Now(gen1_jobs.job(policy.collection.project, state.owned))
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
    policy.goal = policy.collection_goal = SimpleNamespace(key='collection_hunt', label='Search', species=16, trip=None)
    policy.ladder_record = 'hunt'
    found = gen2_jobs.now(policy, state, 'day')
    assert (found.job.kind, found.job.species, found.note) == ('better', 16, None)
    state.owned.discard(16)
    assert gen2_jobs.now(policy, state, 'day').job.kind == 'catch'
    state.owned.add(16)
    policy.demand = {16: 1}
    assert gen2_jobs.now(policy, state, 'day').job.title.endswith(' for a trade')
    policy.demand, policy.collection['prerequisites'] = {}, [16]
    assert gen2_jobs.now(policy, state, 'day').job.title.endswith(' to evolve or breed')
    policy.ladder_record, policy.collection['breeding'] = 'breed', {'target': 16}
    assert gen2_jobs.now(policy, state, 'day').job.title.startswith('Breed a ')
    policy.ladder_record = 'postgame'
    policy.collection['postgame'] = {'activity': {'kind': 'train', 'species': 16, 'identity': [4321, [0, 8, 8, 8, 8]],
                                                  'level_goal': 40}}
    training = gen2_jobs.now(policy, state, 'day').job
    assert (training.kind, training.level) == ('train', 40) and not gen2_jobs.met(state, training)
    assert gen2_jobs.met(snapshot([lead()], [mon(16, level=40)]), training)
    policy.ladder_record = 'super_rod'
    assert gen2_jobs.now(policy, state, 'day') == record.Now()


def test_gen2_the_league_and_the_tower_are_no_job(data):
    policy, state = gen2_policy(data), snapshot([lead()])
    policy.collection['funding'] = 4
    assert gen2_jobs.now(policy, state, 'day') == record.Now(note=record.EARNING)
    policy.collection.clear()
    policy.collection['tower'] = {'phase': 1}
    assert gen2_jobs.now(policy, state, 'day') == record.Now()
    policy.in_league = lambda snapshot: True
    assert gen2_jobs.ranked(policy, state, 'day') is None


def test_gen2_lists_what_the_last_decision_weighed_and_then_the_postgame(data, monkeypatch):
    policy, state = gen2_policy(data), snapshot([lead()], [mon(16, level=33)])
    policy.collection_asked, policy.collection_offers = None, []
    assert gen2_jobs.ranked(policy, state, 'day') is None
    better = {'kind': 'quality', 'species': 16, 'row': {'map': 5}}
    train = {'kind': 'train', 'species': 16, 'identity': [4321, [0, 8, 8, 8, 8]], 'level_goal': 40}
    monkeypatch.setattr(gen2_postgame, 'offers', lambda *args: {'train': train, 'quality': better})
    monkeypatch.setattr(gen2_postgame, 'candidate', lambda policy, snapshot, row: Candidate(
        row['kind'], Tier.FILLER, 2 if row is better else 1, 1))
    monkeypatch.setattr(gen2_postgame, 'quality_chance', lambda *args: (1, 1))
    assert gen2_postgame.choose(policy, state, clock(), 'day') is better
    assert policy.postgame_ranking == [better, train]
    state.owned.discard(19)
    goal = SimpleNamespace(key='collection_hunt', label='Search', species=19, trip=None)
    policy.collection_offers = [SimpleNamespace(source='hunt', goal=goal, candidate=Candidate('hunt', Tier.PROGRESS, 1, 1))]
    monkeypatch.setattr(gen2_postgame, 'offers', None)
    assert [job.kind for job in gen2_jobs.ranked(policy, state, 'day')] == ['catch', 'better', 'train']
    policy.collection_asked = 'request:a'
    assert gen2_jobs.ranked(policy, state, 'day') is None


def test_gen2_red_is_a_job_between_the_champion_and_him(data):
    policy, state = gen2_policy(data), snapshot([lead()])
    policy.completed, state.badges = {'champion': 1}, 0x3FF
    assert gen2_jobs.story(policy, state) is None
    found = gen2_jobs.now(policy, state, 'day')
    assert (found.job.title, found.note) == ('Beat Red', '2 of 8 Kanto badges')
    policy.completed = {}
    assert gen2_jobs.now(policy, state, 'day') == record.Now()
    assert gen2_jobs.story(policy, state) == {'title': 'Become Champion', 'note': '8 of 8 badges'}
