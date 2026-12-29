"""A finished Gen II run hunts. It enters the League only for money its work needs, and the Tower once."""
import json

import pytest

from pokesim.gen2 import collection, kinds, marathon, postgame
from pokesim.gen2.collection import journey
from pokesim.gen2.policy import Goal
from pokesim.gen2.standdown import hunt_key, stand_down, standing_down
from pokesim.planning.arbiter import Candidate, Tier
from test_gen2_less_waiting import clock, expedition, mon, snapshot, stub_activities

SEARCH = {'kind': 'shiny', 'row': {'map': 5, 'method': 'grass', 'species': None, 'time': 'any', 'chance': 100},
          'shinies': 0}


@pytest.fixture
def finished(data, monkeypatch):
    """A run with the story, the Pokédex, the Tower and the training done, and its patrols."""
    journey_of_postgame = postgame.journey
    # The Tower would start a challenge whenever it is asked.
    patrols = stub_activities(monkeypatch, **{'tower.journey': Goal('tower_berry', 'Tower', 'VIOLET_CITY', 1, 1)})
    monkeypatch.setattr(postgame, 'journey', journey_of_postgame)
    monkeypatch.setattr(postgame, 'trainee', lambda *args: None)
    monkeypatch.setattr(postgame, 'quality', lambda *args: None)
    monkeypatch.setattr(postgame, 'shiny', lambda *args: dict(SEARCH))
    monkeypatch.setattr(kinds.Shiny, 'step', lambda *args: Goal('postgame_shiny', 'Hunt a shiny', 'ROUTE_29', 1, 1))
    policy = expedition(data)
    policy.completed = {'tower': 1, 'champion': 1, 'red': 1}
    policy.person = lambda snapshot, key, label, *where: Goal(key, label, where[0], 0, 0)
    state = snapshot([mon(157 + place, box=None, position=place, level=100) for place in range(6)])
    state.money, state.hall_of_fame_count = 999999, 180
    state.event = lambda name: name != 'EVENT_WILLS_ROOM_ENTRANCE_CLOSED'
    return policy, state, patrols


def test_at_the_money_cap_with_everything_done_a_run_hunts(finished):
    policy, state, patrols = finished
    assert journey(policy, state, clock(), Goal).key == 'postgame_shiny' and not patrols
    assert not {'funding', 'tower'} & {offered.goal for offered in policy.ladder_offers}
    assert 'funding' not in policy.collection


def test_at_the_money_cap_with_no_hunt_a_run_walks_the_grass_and_never_enters_the_league(finished, monkeypatch):
    policy, state, patrols = finished
    monkeypatch.setattr(postgame, 'shiny', lambda *args: None)
    assert journey(policy, state, clock(), Goal).key == 'collection_idle' and patrols
    assert 'funding' not in policy.collection


def test_with_every_search_standing_down_the_one_that_stood_longest_comes_back(finished, monkeypatch):
    policy, state, patrols = finished
    searches = {species: {**SEARCH, 'kind': 'quality', 'species': species} for species in (16, 19)}
    for clock_frame, species in ((900, 19), (950, 16)):
        policy.clock = clock_frame
        stand_down(policy, hunt_key(species))
    policy.clock = 1000
    monkeypatch.setattr(postgame, 'shiny', lambda *args: None)
    monkeypatch.setattr(postgame, 'quality', lambda *args: next(
        (row for species, row in searches.items() if not standing_down(policy, hunt_key(species))), None))
    monkeypatch.setattr(postgame, 'candidate', lambda policy, snapshot, activity: Candidate(activity['kind'], Tier.FILLER, 1, 1))
    monkeypatch.setattr(postgame, 'quality_chance', lambda *args: (1, 1))
    assert postgame.choose(policy, state, clock(), 'day')['species'] == 19
    assert standing_down(policy, hunt_key(16)) and not patrols


def test_with_nothing_to_search_or_train_a_marathon_comes_before_its_turn(finished, monkeypatch):
    policy, state, _ = finished
    monkeypatch.setattr(postgame, 'shiny', lambda *args: None)
    monkeypatch.setattr(marathon, 'eligible', lambda *args, early=False: early)
    monkeypatch.setattr(marathon, 'candidate', lambda snapshot: {'kind': 'marathon'})
    assert postgame.choose(policy, state, clock(), 'day') == {'kind': 'marathon'}


def test_without_balls_or_money_a_run_earns_the_money_and_then_stops(finished):
    policy, state, patrols = finished
    state.pockets, state.money = {'balls': []}, 0
    goal = journey(policy, state, clock(), Goal)
    assert goal.key == 'funds_will' and policy.collection['phase'] == 'funding' and not patrols
    assert policy.collection['funding'] == 181
    policy.in_league = lambda snapshot: True
    state.event = lambda name: not name.startswith(('EVENT_BEAT_ELITE_4_', 'EVENT_BEAT_CHAMPION')) or name.endswith('WILL')
    assert journey(policy, state, clock(), Goal).key == 'funds_koga'
    # The win pays for balls, so no second run starts.
    policy.in_league = lambda snapshot: False
    state.hall_of_fame_count, state.money, state.pockets = 181, 200000, {'balls': [(5, 20)]}
    assert journey(policy, state, clock(), Goal).key == 'postgame_shiny' and 'funding' not in policy.collection


def test_a_run_an_older_save_started_for_its_own_sake_ends_as_one_for_money(real_data, monkeypatch):
    from types import SimpleNamespace

    from pokesim.gen2.policy import Policy
    saved = Policy(real_data, starter='cyndaquil')
    saved.collection['league_loop'] = 181
    loaded = Policy(real_data, starter='cyndaquil')
    loaded.load_state_dict(json.loads(json.dumps(saved.state_dict())))
    assert loaded.collection['funding'] == 181 and 'league_loop' not in loaded.collection
    monkeypatch.setattr(collection, 'league_funding', lambda *args: 'challenge')
    monkeypatch.setattr(loaded, 'in_league', lambda snapshot: True)
    assert collection.funding_run(loaded, SimpleNamespace(hall_of_fame_count=180), Goal) == 'challenge'
    assert collection.funding_run(loaded, SimpleNamespace(hall_of_fame_count=181), Goal) is None
    assert 'funding' not in loaded.collection and 'league_entered' not in loaded.collection
