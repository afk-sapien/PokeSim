"""A second gift, reward, traded Pokémon or one of a species with no wild source goes last, and one that would stay
goes only beside a level 100 that is as rare (pcvalue.scarce). A legendary never goes."""
from dataclasses import replace

import pytest

from pokesim import pcvalue
from pokesim.pcvalue import farewell, incoming, queue, rate, verdict
from test_covered_release import SHINY, TRAINED, Pc
from test_release_origins import BY_DEX, stored
from test_release_origins import snapshot as gen1_snapshot

HARD = [{'origin': 'gift'}, {'origin': 'reward'}, {'origin': 'traded'}, {'hard': True}]


def pair(kind, level, one_in, second=(90, 20), **fields):
    pc = Pc(hard={16: 2} if kind.get('hard') else {})
    pc.add(level, 60, one_in)
    return pc, pc.add(second[0], 50, second[1], **{**({} if kind.get('hard') else kind), **fields})


@pytest.mark.parametrize('kind', HARD)
@pytest.mark.parametrize('level, one_in, second, goes', [
    (100, 20, (90, 20), True), (100, 21, (100, 20), True), (99, 60, (90, 20), False), (100, 19, (90, 20), False)])
def test_a_second_one_that_would_stay_goes_only_beside_a_level_100_as_rare(kind, level, one_in, second, goes):
    pc, double = pair(kind, level, one_in, second)
    row = next(row for row in rate(pc.rows, pc.inputs) if row.entry is double)
    assert row.covered == goes
    if goes:
        assert pc.going() == [double]
        assert pcvalue.remember({}, row) == {'16:0': 1 / second[1]}
        assert farewell(rate(pc.rows, pc.inputs), row).startswith('Another has its level and is as rare. Score ')


@pytest.mark.parametrize('kind', HARD)
def test_it_goes_after_every_wild_one_and_only_below_five_free_places(kind):
    pc, double = pair(kind, 100, 60)
    pc.add(5, 70, 5000, dex=19, stat_exp=())
    for index in range(6):
        pc.add(3, 20, 2 + index, dex=19, stat_exp=())
    pc.add(100, 60, 90, dex=21)
    pc.add(100, 55, 80, dex=21)
    pc.add(5, 70, 6000, dex=23, stat_exp=())
    pc.add(80, 60, 50, dex=23)
    pc.add(70, 61, 60, dex=23)
    gone = pc.going()
    assert gone[-1] == double and len(gone) == 9
    rated = rate(pc.rows, pc.inputs)
    row = next(row for row in rated if row.entry is double)
    assert not pcvalue.refill_takes(row, 5, rated) and pcvalue.refill_takes(row, 4, rated)
    assert queue(rated)[-1] is row and pcvalue.releases(rated, 9)[-1] is row


@pytest.mark.parametrize('kind', HARD)
@pytest.mark.parametrize('extra', [{}, {'stat_exp': ()}, {'friend': True}, {'friend': True, 'stat_exp': ()}])
def test_without_a_level_100_it_goes_last_of_all_beside_a_better_one(kind, extra):
    pc, double = pair(kind, 60, 60, (50, 10), **extra)
    pc.add(44, 0, 6, dex=21, dvs=SHINY, stat_exp=())
    shiny = pc.add(44, 0, 4, dex=21, dvs=(8, 15, 10, 10, 10), stat_exp=())
    pc.add(100, 60, 60, dex=19)
    friend = pc.add(3, 20, 3, dex=19, stat_exp=(), friend=True)
    assert pc.going() == [friend, shiny, double]
    rated = rate(pc.rows, pc.inputs)
    row = next(row for row in rated if row.entry is double)
    assert row.last and row.describe().startswith('Goes only when nothing else can. ')
    # No visit takes it at five free places, and it is no reason to call a PC full.
    assert not pcvalue.refill_takes(row, 5, rated) and pcvalue.refill_takes(row, 4, rated)
    assert pcvalue.releases(rated, 5, kept=0) == [] and pcvalue.stocked(rated)(row)
    assert not pcvalue.deadlocked(rate([pc.rows[0], double], pc.inputs), 0)


@pytest.mark.parametrize('kind', HARD)
@pytest.mark.parametrize('better', [{'locked': True}, {'friend': True}, {'dvs': SHINY}, {'role': True}])
def test_without_a_better_plain_one_that_stays_it_never_goes(kind, better):
    pc = Pc(hard={16: 2} if kind.get('hard') else {})
    pc.add(60, 60, 500, stat_exp=(), **better)
    second = pc.add(50, 50, 20, stat_exp=(), **({} if kind.get('hard') else kind))
    row = next(row for row in rate(pc.rows, pc.inputs) if row.entry is second)
    assert (row.status, row.reason) == ('floor', pcvalue.NO_BETTER) and second not in pc.going()


def test_one_as_rare_is_better_only_with_at_least_its_level():
    for level, goes in ((50, True), (49, False)):
        pc = Pc()
        pc.add(level, 60, 20, stat_exp=(), experience=9)
        second = pc.add(50, 50, 20, stat_exp=(), origin='gift')
        first = replace(pc.rows[0], origin='gift')
        pc.rows[0] = first
        assert (second in pc.going()) == goes


def test_trades_and_catches_see_the_ones_that_stay_as_before():
    pc = Pc(hard={16: 2})
    pc.add(60, 60, 60, stat_exp=(), locked=True)
    second = pc.add(50, 50, 20, stat_exp=())
    rated = rate(pc.rows, pc.inputs)
    assert not pcvalue.may_go(rated[1]) and pcvalue.gives(rated[1])
    met = verdict(rate([*pc.rows, incoming(16, '#16', 5, dvs=pc.dvs(40, 10))], pc.inputs))
    assert not met.keep and met.reason == pcvalue.SPARE and second in pc.rows


@pytest.mark.parametrize('leaving', [{'locked': True}, {'friend': True}, {'requested': 'release'}, {'stock': True, 'trade': True},
                                     {'role': True}, {'dvs': SHINY}])
def test_a_level_100_that_may_leave_or_is_shiny_covers_none(leaving):
    pc = Pc(hard={16: 2})
    pc.add(20, 66, 200, stat_exp=())
    copy = pc.add(100, 60, 60)
    pc.add(100, 61, 70, **leaving)
    assert copy not in pc.going()


@pytest.mark.parametrize('held', [{'locked': True}, {'role': True}])
def test_a_locked_one_or_a_plans_stays(held):
    pc, double = pair({'origin': 'gift'}, 100, 60, **held)
    assert pc.going() == []


def test_one_a_linked_game_or_a_missing_entry_needs_stays():
    pc, double = pair({'hard': True}, 100, 60)
    assert not any(row.covered for row in rate(pc.rows, replace(pc.inputs, demand={16: 1})))


@pytest.mark.parametrize('dex', sorted(pcvalue.LEGENDARY_DEX))
@pytest.mark.parametrize('origin', ['legendary', 'reward'])
@pytest.mark.parametrize('second', [{}, {'stat_exp': ()}, {'dvs': SHINY}, {'friend': True, 'stat_exp': ()}, {'stock': True, 'stat_exp': ()}])
def test_a_legendary_never_goes(dex, origin, second):
    pc = Pc(hard={dex: 2})
    pc.add(100, 60, 5000, dex=dex, origin=origin)
    pc.add(100, 50, 4, dex=dex, origin=origin)
    pc.add(5, 40, 2, dex=dex, origin=origin, **second)
    assert pc.going() == [] and not any(map(pcvalue.may_go, rate(pc.rows, pc.inputs)))
    # The owner may still ask for it.
    pc.rows[2] = replace(pc.rows[2], requested='release')
    assert pc.going()[:1] == [pc.rows[2]]


def test_a_second_legendary_is_offered_and_refused_as_before():
    pc = Pc()
    pc.add(50, 60, 60, dex=144, origin='legendary')
    second = pc.add(50, 50, 4, dex=144, origin='legendary', stat_exp=())
    rated = rate(pc.rows, pc.inputs)
    assert [row.entry for row in rated if pcvalue.gives(row)] == [second]
    met = lambda one_in: verdict(rate([*pc.rows, incoming(144, '#144', 50, dvs=pc.dvs(40, one_in))], pc.inputs))  # noqa: E731
    assert met(3).reason == pcvalue.SPARE and met(200).keep


@pytest.mark.parametrize('generation', [1, 2])
def test_both_generations_follow_the_rule(generation, monkeypatch):
    best, plain, fields = (14, 15, 15, 15, 14), (9,) * 5, {'stat_exp': TRAINED}
    if generation == 1:
        from pokesim.policies.strategic import StrategicPolicy
        from pokesim.policies.team import release_note, release_target

        def rated(dex, level):
            view = gen1_snapshot([stored(0, dex, level=level, dvs=best, **fields), stored(1, dex, level=80, dvs=plain, **fields)],
                                 box_counts=(20,) * 11 + (15,))
            # A visit under way ends at the reserve once only this kind is left.
            gifts = frozenset({BY_DEX[133]})
            if dex == 133:
                assert release_target(view, gifts=gifts) == (0, 1) and release_note()[2]
                assert release_note()[0][1].startswith('Another' if level == 100 else 'Goes only')
            policy = StrategicPolicy(7)
            return policy.pc_rated(view)
        gift, legendary = 133, 144
    else:
        from pokesim.gen2.release import release_rated
        from test_gen2_storage_ledger import PARTY, Policy, mon, snapshot
        monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
        policy = Policy()
        policy.data.encounters = [{'species': 16}]

        def rated(dex, level):
            return release_rated(policy, snapshot([mon(0, species=dex, level=level, dvs=best, **fields),
                                                   mon(1, species=dex, level=80, dvs=plain, **fields)], PARTY))
        gift, legendary = 133, 249
    going = lambda dex, level: [row.entry.slot for row in queue(rated(dex, level)) if row.covered]  # noqa: E731
    assert going(gift, 100) == [(0, 1)] and going(gift, 99) == []
    assert [row.last for row in queue(rated(gift, 99))] == [True]
    assert going(legendary, 100) == [] == queue(rated(legendary, 100))
