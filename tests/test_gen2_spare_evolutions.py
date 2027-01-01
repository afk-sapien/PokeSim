"""A Gold, Silver or Crystal run also evolves Pokémon it has to spare, for the sight of it (gen2/training.py)."""
import pytest

from pokesim import pcvalue
from pokesim.gen2 import training
from pokesim.gen2.policy import Goal
from test_gen2_less_waiting import clock, expedition, lead, mon, snapshot

PIDGEY, PIDGEOTTO, GLOOM = 16, 17, 44


def held(data, *mons, items=(), inputs=pcvalue.Inputs(), **changes):
    """The policy and the game of a run with ``mons`` in the PC. ``changes`` go to the entry of the first one."""
    policy, state = expedition(data), snapshot([lead()], mons)
    state.items = items
    entries = [pcvalue.Entry(None if row.box is None else (row.box, row.position), (row.species, 0), row.name, row.level,
                             row.experience, row.dvs, row.stat_exp, record=row, **(changes if row is mons[0] else {}))
               for row in state.party + state.stored]
    policy.pc_rated = lambda snapshot: pcvalue.rate(entries, inputs)
    return policy, state


def two(species=PIDGEY, **first):
    """A copy and the better one that stays."""
    return mon(species, position=0, **{'dvs': (8,) * 5, **first}), mon(species, position=1, dvs=(13,) * 5, level=40)


def evolving(policy, state):
    return [(row[2], row[3]) for row in training.projects(policy, state, 'day', spare=True)]


def test_a_spare_evolves_though_its_entry_is_owned(data):
    copy, best = two(level=15)
    policy, state = held(data, copy, best)
    assert not training.projects(policy, state, 'day')
    assert (PIDGEY, training.identity(copy)) in evolving(policy, state)


@pytest.mark.parametrize('changes', [{'locked': True}, {'role': True}, {'friend': True}, {'requested': 'release'}])
def test_a_pokemon_somebody_counts_on_does_not_evolve(data, changes):
    copy, best = two(level=15)
    policy, state = held(data, copy, best, **changes)
    assert (PIDGEY, training.identity(copy)) not in evolving(policy, state)


def test_a_copy_for_a_linked_game_stays_unless_the_evolution_brings_an_entry(data):
    wished = pcvalue.Inputs(demand={PIDGEY: 1})
    copy, best = two(level=15, dvs=(5,) * 5)
    policy, state = held(data, copy, best, inputs=wished)
    assert (PIDGEY, training.identity(copy)) not in evolving(policy, state)
    state.owned = frozenset(state.owned) - {PIDGEOTTO}
    assert (PIDGEY, training.identity(copy)) in [(row[2], row[3]) for row in training.projects(policy, state, 'day')]
    # One more than the linked game needs may evolve.
    policy, state = held(data, copy, best, mon(PIDGEY, position=2, dvs=(7,) * 5), inputs=wished)
    assert (PIDGEY, training.identity(copy)) in evolving(policy, state)


def test_the_last_copy_and_a_shiny_do_not_evolve(data):
    assert not evolving(*held(data, mon(PIDGEY, level=15)))
    copy, best = two(level=15, shiny=True)
    assert (PIDGEY, training.identity(copy)) not in evolving(*held(data, copy, best))


def test_the_last_stone_of_its_kind_stays_in_the_bag(data):
    copy, best = two(GLOOM)
    stone = data.items['SUN_STONE']
    assert not evolving(*held(data, copy, best, items=((stone, 1),)))
    assert (GLOOM, training.identity(copy)) in evolving(*held(data, copy, best, items=((stone, 2),)))


def test_the_best_copy_evolves_only_while_the_pc_would_keep_it(data):
    copy, best = two(level=15)
    assert (PIDGEY, training.identity(best)) in evolving(*held(data, copy, best))
    better = [mon(PIDGEOTTO, position=place, dvs=(15,) * 5, level=60) for place in (2, 3)]
    assert (PIDGEY, training.identity(best)) not in evolving(*held(data, copy, best, *better))


@pytest.mark.parametrize('kept,reason,status', [
    ({'level': 100}, pcvalue.BEST, 'floor'), ({'level': 50, 'stat_exp': (65535,) * 5}, '', 'spare')])
def test_the_level_100_copy_stays_as_it_is_and_a_trained_second_evolves(data, kept, reason, status):
    copy, best = two(GLOOM, dvs=(5,) * 5, **kept)
    policy, state = held(data, copy, best, mon(GLOOM, position=2, dvs=(4,) * 5), items=((data.items['SUN_STONE'], 2),))
    row = policy.pc_rated(state)[1]
    assert (row.status, row.reason) == (status, reason)
    evolves = [identity for _, identity in evolving(policy, state)]
    assert (training.identity(copy) in evolves) is (status == 'spare')
    assert training.identity(state.stored[2]) in evolves


def test_only_an_evolving_turn_takes_a_spare_and_it_stays_the_project(data, monkeypatch):
    copy, best = two(level=15)
    policy, state = held(data, copy, best)
    monkeypatch.setattr(training, 'site', lambda *args: 'ROUTE_29')
    monkeypatch.setattr(training, 'walk_goal', lambda *args, **kwargs: None)
    policy.storage_goal = lambda snapshot: Goal('storage', 'Storage', 'ROUTE_29', 1, 1)
    assert training.journey(policy, state, clock(), Goal, hatch=False) is None
    assert training.journey(policy, state, clock(), Goal, hatch=False, spare=True) is not None
    project = dict(policy.collection['training'])
    assert project['spare'] and project['species'] == PIDGEY
    assert training.journey(policy, state, clock(), Goal, hatch=False, spare=True) is not None
    assert policy.collection['training']['identity'] == project['identity']
