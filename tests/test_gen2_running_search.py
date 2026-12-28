"""A postgame search or a person's hunt can hold the plan while a Pokédex hunt target stays kept."""
from types import SimpleNamespace

import pytest

from pokesim import invariants
from pokesim.gen2 import collection, postgame
from pokesim.gen2.collection import Rungs
from pokesim.gen2.standdown import hunt_count, hunt_key, monitor, search_expected
from pokesim.planning import values
from pokesim.planning.arbiter import Tier
from pokesim.runtime.supervision import Tables

# The Pokédex hunt keeps a Dratini target on map 50.
KEPT = {'species': 147, 'map': 50, 'method': 'grass', 'chance': 10, 'time': 'any', 'expected': search_expected(10)}
# The better-DV search counts at its site, Pidgey's grass on map 5.
PIDGEY = hunt_count(16, {'map': 5, 'method': 'grass'})
SEARCH_KEYS = [('quality', PIDGEY), ('shiny', 'shiny:5')]


def policy():
    owner = SimpleNamespace(collection={'target': dict(KEPT)}, decisions=1000, clock=1000, menu=None, completed={},
                            goal=SimpleNamespace(key='collection_hunt'), data=SimpleNamespace(map_ids={}))
    owner.monitor_tables = Tables(clock=lambda: owner.clock)
    return owner


def search(kind, **run):
    return {'kind': kind, 'species': 16, 'row': {'map': 5, 'method': 'grass', 'species': 16, 'chance': 30, 'time': 'any'},
            'started': 0, 'shinies': 0, 'caught': 0, 'encounters': 0, 'maps': 0, 'expected': search_expected(30), **run}


def goal(label):
    return SimpleNamespace(key='collection_hunt', label=label, map_name='HERE', x=1, y=1, face=None)


@pytest.mark.parametrize('kind, key', SEARCH_KEYS)
def test_a_running_search_spends_its_own_budget_while_a_hunt_target_is_kept(kind, key):
    owner = policy()
    owner.collection['postgame'] = {'activity': search(kind)}
    for _ in range(10):
        collection.observe_search(owner, SimpleNamespace(map=5, in_battle=0))
    assert monitor(owner).spent(key) == 10
    assert monitor(owner).spent(hunt_count(147, KEPT)) == 0


@pytest.mark.parametrize('kind, key', SEARCH_KEYS)
def test_a_battle_on_the_running_search_map_spends_it_while_a_hunt_target_is_kept(kind, key):
    # A Rattata on the search's own map is the search, though it is away from the kept target's map.
    owner = policy()
    owner.collection['postgame'] = {'activity': search(kind)}
    for _ in range(10):
        collection.observe_search(owner, SimpleNamespace(map=5, in_battle=1, enemy_species=19))
    assert monitor(owner).spent(key) == 10


def test_the_readers_follow_the_search_that_holds_the_plan():
    owner = policy()
    here = SimpleNamespace(map=5)
    for kind in ('quality', 'shiny'):
        owner.collection['postgame'] = {'activity': search(kind)}
        row = owner.collection['postgame']['activity']['row']
        assert collection.active_target(owner) is row
        assert postgame.quality_species(owner) == (16 if kind == 'quality' else None)
        assert postgame.shiny_session(owner, here) == (kind == 'shiny')
        # Once other work holds the plan, policy.story suspends the search and the kept target is the hunt.
        owner.collection['postgame']['activity']['suspended'] = True
        assert collection.active_target(owner) is owner.collection['target']
        assert postgame.quality_species(owner) is None
        assert not postgame.shiny_session(owner, here)


def test_a_persons_hunt_spends_no_budget_of_the_kept_target_and_never_caps_itself():
    owner = policy()
    owner.collection['request'] = {'kind': 'request.hunt', 'request': 'a', 'species': 16, 'suspended': False,
                                   'row': {'map': 5, 'method': 'grass', 'species': 16, 'chance': 1, 'time': 'any'}}
    for _ in range(20_000):
        collection.observe_search(owner, SimpleNamespace(map=5, in_battle=0))
    assert collection.active_target(owner) is owner.collection['request']['row']
    assert monitor(owner).spent(hunt_count(147, KEPT)) == 0 and monitor(owner).stood_down() == {}
    assert not owner.collection['request'].get('capped')


def test_the_postgame_rung_runs_its_search_with_the_hunt_target_kept():
    owner = policy()
    owner.collection['postgame'] = {'activity': search('quality', suspended=True)}

    def resume():
        # As postgame.own and kinds.Activity.goal do: the build's own copy, and its goal resumes the search.
        owner.collection['postgame'] = {'activity': {**owner.collection['postgame']['activity'], 'suspended': False}}
        return goal('Search for better Pidgey')

    rungs = Rungs(owner, SimpleNamespace(map=5))
    rungs.offer('hunt', Tier.FILLER, values.NEW_ENTRY, 0, lambda: goal('Catch Dratini'))
    rungs.offer('postgame', Tier.RACE, values.SMALL, 0, resume)
    pick = rungs.decision().pick
    assert pick.source == 'postgame'
    pick.commit()
    assert owner.collection['target'] == KEPT
    assert not owner.collection['postgame']['activity']['suspended']
    collection.observe_search(owner, SimpleNamespace(map=5, in_battle=0))
    assert monitor(owner).spent(PIDGEY) == 1
    assert monitor(owner).spent(hunt_count(147, KEPT)) == 0


def test_a_capped_hunt_target_stands_down_once_while_its_goal_runs():
    # Each step the capped hunt goal still runs reads the search again. A second stand-down would write a
    # new time, which invariants.stand_downs counts as one more.
    owner = policy()
    owner.collection['target'] = {**KEPT, 'capped': True}
    seen, counted = {}, []
    for step in range(3):
        owner.clock = 1000 + 32 * step
        collection.observe_search(owner, SimpleNamespace(map=50, in_battle=0))
        counted += invariants.stand_downs(2, owner, seen)
    assert counted == [hunt_key(147)]
    assert monitor(owner).stood_down() == {hunt_key(147): 1000}
