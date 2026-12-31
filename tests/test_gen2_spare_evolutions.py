"""A Gold, Silver or Crystal run also evolves Pokémon it has to spare, for the sight of it (gen2/training.py)."""
import pytest

from pokesim import pcvalue
from pokesim.gen2 import training
from pokesim.gen2.policy import Goal
from test_gen2_less_waiting import clock, expedition, lead, mon, snapshot

PIDGEY, PIDGEOTTO, GLOOM = 16, 17, 44


@pytest.fixture(autouse=True)
def no_stock(monkeypatch):
    monkeypatch.setattr(pcvalue, 'TRADE_STOCK', 0)


def held(data, *mons, items=(), **changes):
    """The policy and the game of a run with ``mons`` in the PC. ``changes`` go to the entry of the first one."""
    policy, state = expedition(data), snapshot([lead()], mons)
    state.items = items
    entries = [pcvalue.Entry(None if row.box is None else (row.box, row.position), (row.species, 0), row.name, row.level,
                             row.experience, row.dvs, row.stat_exp, record=row, **(changes if row is mons[0] else {}))
               for row in state.party + state.stored]
    policy.pc_rated = lambda snapshot: pcvalue.rate(entries)
    return policy, state


def two(species=PIDGEY, **first):
    """A copy and the better one that stays."""
    return mon(species, position=0, **first), mon(species, position=1, dvs=(13,) * 5, level=40)


def evolving(policy, state):
    return [(row[2], row[3]) for row in training.projects(policy, state, 'day', spare=True)]


def test_a_spare_evolves_though_its_entry_is_owned(data):
    copy, best = two(level=15)
    policy, state = held(data, copy, best)
    assert not training.projects(policy, state, 'day')
    assert (PIDGEY, training.identity(copy)) in evolving(policy, state)


def test_a_better_copy_that_took_the_last_place_lets_the_old_one_go_before_any_spare_evolves(data, monkeypatch):
    from pokesim.gen2.release import last_place
    old, new = two(level=15, dvs=(5,) * 5)
    policy, state = held(data, old, new)
    before = policy.pc_rated(state)
    # The catch rule lets the new one in because the old one may go.
    pair = [next(row.entry for row in before if row.entry.record is mon) for mon in (old, new)]
    assert pcvalue.reserve_allows(pcvalue.rate(pair), pcvalue.UPGRADE_RESERVE)
    state.party, state.box_counts = state.party * 6, (20,) * 14
    assert last_place(policy, state) and not evolving(policy, state)
    # With nothing to release, a spare evolution may be what lets a copy go.
    monkeypatch.setattr(training, 'may_go', lambda row: False)
    assert evolving(policy, state)


@pytest.mark.parametrize('changes', [{'locked': True}, {'role': True}, {'friend': True}, {'requested': 'release'}])
def test_a_pokemon_somebody_counts_on_does_not_evolve(data, changes):
    copy, best = two(level=15)
    policy, state = held(data, copy, best, **changes)
    assert (PIDGEY, training.identity(copy)) not in evolving(policy, state)


def test_the_last_plain_spares_stay_for_trades_unless_the_evolution_brings_an_entry(data, monkeypatch):
    monkeypatch.setattr(pcvalue, 'TRADE_STOCK', 1)
    copy, best = two(level=15, dvs=(5,) * 5)
    policy, state = held(data, copy, best)
    assert (PIDGEY, training.identity(copy)) not in evolving(policy, state)
    state.owned = frozenset(state.owned) - {PIDGEOTTO}
    assert (PIDGEY, training.identity(copy)) in [(row[2], row[3]) for row in training.projects(policy, state, 'day')]
    # With one more spare the trades keep enough.
    policy, state = held(data, copy, best, mon(PIDGEY, position=2, dvs=(4,) * 5))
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
    ({'level': 100}, pcvalue.LEVEL_100, 'floor'), ({'level': 50, 'stat_exp': (65535,) * 5}, 'Trained', 'floor'),
    # The best copy has its level and is as rare, so it covers this one.
    ({'level': 40, 'stat_exp': (65535,) * 5}, 'Trained', 'spare')])
def test_the_level_100_or_trained_copy_evolves_only_when_another_covers_it(data, kept, reason, status):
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
