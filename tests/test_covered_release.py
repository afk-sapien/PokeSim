"""A copy goes first when one single copy that stays has at least its level and is at least as rare (pcvalue.cover)."""
import json
import random
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim import pcvalue
from pokesim.pcvalue import Entry, Inputs, incoming, queue, rate
from pokesim.trade.worth import POINTS, covered_offers, given, trained_doubles
from shortcut_fakes import Recorder
from test_release_origins import snapshot as gen1_snapshot
from test_release_origins import stored

SHINY = (10, 10, 10, 10, 10)
PERFECT = (15,) * 5
TRAINED = (30000,) * 5


class Pc:
    """Copies written as level, DV sum and "one in N", the way the plan's review writes them."""
    def __init__(self, **inputs):
        self.shares, self.rows = {}, []
        self.inputs = Inputs(rarity=lambda dex, dvs: self.shares.get(tuple(dvs)), **inputs)

    def dvs(self, total, one_in):
        found = next(dvs for first in range(16) for second in range(16) for third in range(16) for fourth in range(16)
                     if 0 <= total - (first + second + third + fourth) <= 15
                     and (dvs := (first, second, third, fourth, total - (first + second + third + fourth))) not in self.shares)
        self.shares[found] = 1 / one_in
        return found

    def add(self, level, total, one_in, dex=16, dvs=None, stat_exp=TRAINED, **fields):
        if dvs is None:
            dvs = self.dvs(total, one_in)
        self.shares[dvs] = 1 / one_in
        place = len(self.rows)
        self.rows.append(Entry((place // 20, place % 20), (dex, 0), f'#{dex}', level, dvs=dvs, stat_exp=stat_exp, **fields))
        return self.rows[-1]

    def going(self, **inputs):
        """What a full PC lets go, one at a time with a new rating after each."""
        left, gone = list(self.rows), []
        while (line := pcvalue.lowest(rate(left, replace(self.inputs, **inputs)), 1)):
            gone.append(line[0].entry)
            left.remove(line[0].entry)
        return gone


def test_a_pointless_level_100_double_goes_and_the_rarer_low_copy_stays():
    pc = Pc()
    pc.add(30, 50, 4, dvs=SHINY)
    pc.add(12, 71, 3121, stat_exp=())
    pc.add(100, 60, 50, dex=19)
    double = pc.add(100, 55, 20, dex=19)
    spare = pc.add(5, 20, 2, dex=21, stat_exp=())
    pc.add(4, 60, 90, dex=21, stat_exp=())
    assert pc.going() == [double, spare]


def test_a_level_100_double_waits_for_every_copy_of_less_use():
    pc = Pc()
    pc.add(4, 60, 90, dex=21, stat_exp=())
    plain = [pc.add(3, 20, 2 + index, dex=21, stat_exp=()) for index in range(6)]
    doubles = {}
    for dex, one_in in ((19, 50), (23, 5), (27, 20)):
        pc.add(100, 60, 500, dex=dex)
        doubles[one_in] = pc.add(100, 55, one_in, dex=dex)
    pc.add(90, 60, 400, dex=29)
    low = pc.add(80, 55, 300, dex=29)
    pc.add(5, 60, 5000, dex=32, stat_exp=())
    pc.add(100, 55, 20, dex=32)
    second = pc.add(90, 50, 30, dex=32)
    friend = pc.add(3, 20, 3, dex=19, stat_exp=(), friend=True)
    asked = pc.add(3, 20, 2, dex=23, stat_exp=(), requested='release')
    gone = pc.going()
    # Two of the six plain spares are more than the trade stock holds.
    assert gone[0] == asked and set(gone[1:3]) < set(plain)
    assert gone[3:7] == [low, doubles[5], doubles[20], doubles[50]]
    assert set(gone[7:11]) == set(plain) - set(gone[1:3]) and gone[11:] == [second]
    assert pc.going(no_place=True) == [*gone, friend]
    rated = rate(pc.rows, pc.inputs)
    assert [row.entry for row in queue(rated)][:7] == gone[:7]
    assert [row.entry for row in pcvalue.releases(rated, 7)][3:] == gone[3:7]


def test_a_spare_that_nothing_covers_waits_for_the_level_100_doubles(monkeypatch):
    monkeypatch.setattr(pcvalue, 'TRADE_STOCK', 0)
    pc = Pc()
    pc.add(5, 60, 1000, stat_exp=())
    high = pc.add(99, 58, 500, stat_exp=(19800,) * 5)
    rare = pc.add(6, 55, 100, stat_exp=())
    common = pc.add(6, 50, 99, stat_exp=())
    pc.add(98, 60, 3000, dex=21)
    # As high and rare as can be, but the other one has both.
    beaten = pc.add(97, 59, 2000, dex=21, stat_exp=())
    pc.add(100, 60, 50, dex=19)
    double = pc.add(100, 55, 20, dex=19)
    gone = pc.going()
    assert set(gone[:2]) == {common, beaten} and gone[2] == double and set(gone[3:]) == {high, rare}


@pytest.mark.parametrize('level', [31, 60])
def test_a_spare_of_a_species_no_wild_one_becomes_waits_for_the_covered_copies(level, monkeypatch):
    monkeypatch.setattr(pcvalue, 'TRADE_STOCK', 0)
    pc = Pc(hard={16: 2, 21: 1})
    pc.add(100, 60, 500)
    rare = pc.add(level, 20, 3, stat_exp=())
    pc.add(100, 60, 500, dex=19)
    double = pc.add(100, 55, 20, dex=19)
    pc.add(5, 60, 90, dex=21, stat_exp=())
    low = pc.add(4, 20, 2, dex=21, stat_exp=())
    assert pc.going() == [low, double, rare]


def test_a_copy_of_a_plan_covers_no_other_one():
    pc = Pc()
    pc.add(100, 60, 500, role=True)
    pc.add(100, 55, 60)
    assert rate(pc.rows, pc.inputs)[0].reason == 'Best copy' and pc.going() == []


def test_a_friend_gets_a_trained_copy_only_when_one_as_rare_stays():
    pc = Pc()
    pc.add(5, 60, 5000, stat_exp=())
    pc.add(100, 63, 127)
    pc.add(90, 57, 546)
    assert trained_doubles(rate(pc.rows, pc.inputs)) == set()
    pc.add(90, 64, 126)
    assert trained_doubles(rate(pc.rows, pc.inputs)) == {(1, 4)}


@pytest.mark.parametrize('order', [1, -1])
def test_of_two_equal_copies_the_trained_one_stays(order):
    pc = Pc()
    untrained = pc.add(100, 60, 60, stat_exp=())
    pc.add(100, 55, 60)
    pc.rows = pc.rows[::order]
    assert pc.going() == [untrained]


def test_a_trade_gives_no_covered_copy():
    pc = Pc()
    pc.add(100, 60, 500, stat_exp=())
    pc.add(100, 55, 50, stat_exp=())
    pc.add(100, 50, 20)
    pc.add(90, 50, 40)
    pc.add(40, 50, 7, dex=19)
    spare = pc.add(3, 20, 2, stat_exp=())
    pc.add(5, 60, 60, dex=19)
    rated = rate(pc.rows, pc.inputs)
    assert sum(row.covered for row in rated) == 3
    assert [row.entry for row in rated if pcvalue.gives(row)] == [spare]
    assert [row.entry for row in filter(pcvalue.stocked(rated), rated)] == [spare]
    assert given(rated) == {(1, 6)}
    # A trained second below level 100 goes to a friend as before, and a level 100 one does not.
    assert trained_doubles(rated) == {(1, 4)}


def test_a_linked_game_is_offered_the_covered_copies_at_level_100_or_one_in_100():
    pc = Pc()
    pc.add(100, 60, 500)
    pc.add(100, 55, 5)
    pc.add(90, 54, 100)
    pc.add(90, 53, 99)
    assert covered_offers(rate(pc.rows, pc.inputs)) == {(1, 2), (1, 3)}


@pytest.mark.parametrize('seed', range(30))
def test_no_copy_goes_back_and_forth_between_two_games(seed):
    rng, pc = random.Random(seed), Pc()
    for _ in range(24):
        pc.add(rng.choice((5, 60, 100, 100)), rng.randrange(20, 60), rng.choice((2, 20, 21, 60, 100, 300, 5000)),
               dex=rng.choice((16, 19)), stat_exp=rng.choice(((), TRAINED)))
    games, seen = [pc.rows[::2], pc.rows[1::2]], [set(), set()]

    def moves():
        for side in (0, 1):
            offered = covered_offers(rate(games[side], pc.inputs))
            for entry in games[side]:
                new = incoming(entry.dex, entry.name, entry.level, dvs=entry.dvs, stat_exp=entry.stat_exp)
                found = pcvalue.verdict(rate([*games[1 - side], new], pc.inputs))
                if (entry.slot[0] + 1, entry.slot[1] + 1) in offered and found.keep and POINTS.get(found.reason):
                    yield side, entry

    while (move := next(moves(), None)):
        side, entry = move
        seen[side].add(entry.dvs)
        assert entry.dvs not in seen[1 - side]
        games[side].remove(entry)
        games[1 - side].append(entry)


def test_a_shiny_covers_no_plain_copy():
    pc = Pc()
    pc.add(100, 50, 4, dvs=SHINY)
    plain = pc.add(100, 55, 3)
    assert [(row.entry, row.yields) for row in queue(rate(pc.rows, pc.inputs))] == [(plain, True)]
    better = pc.add(100, 56, 9)
    assert [row.entry for row in queue(rate(pc.rows, pc.inputs))] == [plain] and pc.going() == [plain, better]


def test_a_plain_copy_beside_a_level_100_shiny_goes_once_nothing_else_may_the_most_common_first():
    pc = Pc()
    plain = {}
    for dex, one_in, level in ((16, 300, 100), (19, 20, 100), (21, 80, 40)):
        pc.add(100, 50, 4, dex=dex, dvs=SHINY)
        plain[dex] = pc.add(level, 60, one_in, dex=dex)
    pc.add(100, 60, 50, dex=23)
    double = pc.add(100, 55, 5, dex=23)
    kept = pc.add(5, 20, 3, dex=23, friend=True)
    assert pc.going() == [double, plain[19], plain[21], plain[16]]
    assert pc.going(no_place=True) == [double, plain[19], plain[21], plain[16], kept]
    rated = rate([row for row in pc.rows if row not in (double, kept)], pc.inputs)
    # One at a time, only below five free places, never in a trade, and with the shiny named as what stays.
    row, = queue(rated)
    assert row.entry == plain[19] and not pcvalue.gives(row) and not given(rated) and not trained_doubles(rated)
    assert pcvalue.refill_takes(row, 4, rated) and not pcvalue.refill_takes(row, 5, rated) and pcvalue.stocked(rated)(row)
    assert row.describe().startswith('Goes only when nothing else can.')
    assert pcvalue.farewell(rated, row).endswith('one at Lv 100 stays')
    # A new copy, and a rating taken over from the one before, choose as a fresh rating does.
    new = incoming(23, '#23', 5, dvs=pc.dvs(70, 900))
    for extra in ([], [new]):
        fresh = rate([*(row.entry for row in rated), *extra], pc.inputs)
        assert list(rated.adding(extra)) == list(fresh)
        assert list(rate([row.entry for row in fresh], pc.inputs, rated)) == list(fresh)
    assert list(rate(pc.rows, pc.inputs, rated)) == list(rate(pc.rows, pc.inputs))


@pytest.mark.parametrize('fields, inputs', [
    ({'dvs': PERFECT}, {}), ({'locked': True}, {}), ({'role': True}, {}), ({'stock': True, 'trade': True}, {}),
    ({'origin': 'gift'}, {}), ({'origin': 'reward'}, {}), ({'origin': 'traded'}, {}), ({}, {'hard': {16: 2}}),
    ({}, {'focus': frozenset({16})}), ({}, {'demand': {16: 1}})])
def test_the_last_resort_takes_no_protected_copy(fields, inputs):
    pc = Pc(**inputs)
    pc.add(100, 50, 4, dvs=SHINY)
    pc.add(100, 55, 30, **fields)
    assert pc.going() == []


@pytest.mark.parametrize('one_in, goes', [(1000, True), (1001, False)])
def test_the_last_resort_takes_no_copy_rarer_than_one_in_1000(one_in, goes):
    pc = Pc()
    pc.add(100, 50, 4, dvs=SHINY)
    copy = pc.add(100, 65, one_in)
    assert pc.going() == [copy] * goes


def test_with_no_place_for_a_swap_one_rarer_copy_goes_after_the_others():
    pc = Pc()
    copies = {}
    for dex, one_in in ((16, 5000), (19, 2000), (21, 50)):
        pc.add(100, 50, 4, dex=dex, dvs=SHINY)
        copies[one_in] = pc.add(100, 60, one_in, dex=dex)
    pc.add(100, 60, 50, dex=23)
    double = pc.add(100, 55, 5, dex=23)
    assert pc.going() == [double, copies[50]]
    assert pc.going(no_place=True)[:3] == [double, copies[50], copies[2000]]
    # A rating taken over from the one before drops the copy once a place is free again.
    left = [row for row in pc.rows if row not in (double, copies[50])]
    full = rate(left, replace(pc.inputs, no_place=True))
    assert [row.entry for row in queue(full)] == [copies[2000]] and queue(rate(left, pc.inputs, full)) == []


@pytest.mark.parametrize('generation', [1, 2])
def test_a_full_party_and_full_boxes_leave_no_place_for_a_swap(generation, monkeypatch):
    rows = [dict(level=100, dvs=SHINY, stat_exp=TRAINED), dict(level=100, dvs=(14, 15, 15, 15, 14), stat_exp=TRAINED)]
    if generation == 1:
        from pokesim.policies.strategic import StrategicPolicy
        from test_strategy import mon as member
        boxed = [stored(index, **row) for index, row in enumerate(rows)]
        going = lambda size, free: queue(StrategicPolicy(7).pc_rated(gen1_snapshot(  # noqa: E731
            boxed, party=(member(),) * size, box_counts=(20,) * 11 + (20 - free,))))
    else:
        from pokesim.gen2.release import release_rated
        from test_gen2_storage_ledger import PARTY, Policy, mon, snapshot
        monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
        policy = Policy()
        policy.data.encounters = [{'species': 16}]

        def going(size, free):
            view = snapshot([mon(index, **row) for index, row in enumerate(rows)], (PARTY * 2)[:size])
            view.box_counts = (20,) * 13 + (20 - free,)
            return queue(release_rated(policy, view))
    assert [row.entry.slot for row in going(6, 0)] == [(0, 1)]
    assert going(6, 1) == going(5, 0) == []


def test_the_last_resort_takes_no_legendary_and_never_the_shiny():
    pc = Pc()
    pc.add(100, 50, 4, dex=150, dvs=SHINY)
    pc.add(100, 55, 30, dex=150)
    pc.add(100, 50, 4, dex=19, dvs=(6, 10, 10, 10, 10))
    pc.add(100, 50, 4, dex=16, dvs=(7, 10, 10, 10, 10), locked=True)
    pc.add(100, 55, 30, dex=16)
    assert pc.going() == []


@pytest.mark.parametrize('seed', range(40))
def test_no_copy_of_the_last_resort_goes_in_a_circle(seed):
    rng, pc = random.Random(seed), Pc()
    for dex in (16, 19, 21):
        pc.add(rng.choice((60, 100)), 50, 5, dex=dex, dvs=SHINY)
        for _ in range(rng.randrange(1, 5)):
            pc.add(rng.choice((5, 40, 100, 100)), rng.randrange(20, 60), rng.choice((2, 5, 21, 60, 300)), dex=dex,
                   stat_exp=rng.choice(((), TRAINED)))
    left, memory = list(pc.rows), {}
    while (rows := queue(rate(left, replace(pc.inputs, let_go=memory)))):
        row = rows[0]
        memory = pcvalue.remember(memory, row)
        left.remove(row.entry)
        if row.yields:
            again(pc, row.entry, left, memory)
            same = [entry for entry in left if entry.dex == row.entry.dex]
            assert any(pcvalue.shiny(entry) and entry.level == 100 for entry in same)
            if len(same) == 1:
                # One twice as rare as it and as the shiny is an improvement.
                better = incoming(row.entry.dex, row.entry.name, 5, dvs=pc.dvs(65, max(2 / row.rarity, 10)))
                assert pcvalue.worth(rate([*left, better], replace(pc.inputs, let_go=memory))).keep
    shinies = [entry for entry in left if pcvalue.shiny(entry)]
    assert len(shinies) == 3
    assert not any(entry.dex == one.dex and entry is not one for one in shinies if one.level == 100 for entry in left)


@pytest.mark.parametrize('generation', [1, 2])
def test_a_shiny_covers_no_plain_copy_in_either_generation(generation, monkeypatch):
    if generation == 1:
        from pokesim.policies.strategic import StrategicPolicy
        rated = lambda copies: StrategicPolicy(7).pc_rated(gen1_snapshot(  # noqa: E731
            [stored(index, level=100, **fields) for index, fields in enumerate(copies)], box_counts=(20,) * 12))
    else:
        from pokesim.gen2.release import release_rated
        from test_gen2_storage_ledger import PARTY, Policy, mon, snapshot
        monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
        policy = Policy()
        policy.data.encounters = [{'species': 16}]
        rated = lambda copies: release_rated(policy, snapshot(  # noqa: E731
            [mon(index, level=100, **fields) for index, fields in enumerate(copies)], PARTY))
    shiny, plain = {'dvs': SHINY, 'stat_exp': TRAINED}, {'dvs': (9,) * 5, 'stat_exp': TRAINED}
    assert [row.entry.slot for row in queue(rated([shiny, plain])) if row.yields] == [(0, 1)]
    going = queue(rated([shiny, plain, {'dvs': (14, 15, 15, 15, 14), 'stat_exp': TRAINED}]))
    assert [(row.entry.slot, row.covered) for row in going] == [((0, 1), True)]


def test_a_box_change_or_a_held_item_puts_no_level_100_double_first(monkeypatch):
    from pokesim.gen2 import ledger
    from test_gen2_storage_ledger import BERRY, PARTY, Policy, mon, snapshot
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    monkeypatch.setattr(pcvalue, 'TRADE_STOCK', 0)
    policy = Policy()
    policy.data.encounters = [{'species': 16}, {'species': 19}]
    policy.data.item_attributes[BERRY]['price'] = 9000
    level_100 = {'level': 100, 'stat_exp': TRAINED}
    best, common = {'dvs': (14, 15, 15, 15, 14), **level_100}, mon(1, dvs=(4,) * 5, **level_100)
    rarer, plain = mon(3, species=19, dvs=(9,) * 5, **level_100), mon(4, box=1, held_item=BERRY)
    common.box = 1
    # Of the three that may go, only the rarer double is in the open box.
    view = snapshot([mon(0, **best), common, mon(2, species=19, **best), rarer, plain], PARTY)
    units = sorted(ledger.box_units(policy, view), key=lambda unit: unit.value)
    assert [unit.detail for unit in units if unit.action == 'release'] == [plain, common, rarer]


# A trained second of a level 90 one that won a League run stays home, whether the PC lets it go or not.
@pytest.mark.parametrize('wins', [0, 1])
def test_a_covered_league_winner_is_left_out_of_gen2_trades(wins, monkeypatch):
    from pokesim.gen2 import league, trading
    from pokesim.gen2.release import release_rated
    from test_gen2_storage_ledger import PARTY, Policy, mon, snapshot
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = Policy()
    policy.data.encounters = [{'species': 16}]
    view = snapshot([mon(0, level=100, dvs=(14, 15, 15, 15, 14)), mon(1, level=90, dvs=(9,) * 5, stat_exp=TRAINED),
                     mon(2, level=100, dvs=(9,) * 5, stat_exp=TRAINED)], PARTY)
    policy.pc_rated = lambda snapshot: release_rated(policy, snapshot)
    assert [row.covered for row in policy.pc_rated(view) if row.entry.slot] == [False, True, True]
    monkeypatch.setattr(league, 'apply', lambda payload, store, data: {'storage': {'pokemon': [
        {'box': 1, 'position': place, 'elite_four_wins': wins} for place in (1, 2, 3)]}})
    gives, trained, covered, _ = trading._given(SimpleNamespace(policy=policy, store=None, data=None), {}, view)
    assert (gives, trained, covered) == ((set(),) * 3 if wins else ({(1, 2), (1, 3)}, {(1, 2)}, {(1, 3)}))


def test_a_covered_copy_goes_before_the_trade_stock():
    pc = Pc()
    pc.add(4, 60, 90, dex=21, stat_exp=())
    spare = pc.add(5, 20, 2, dex=21, stat_exp=())
    pc.add(100, 60, 50, dex=19)
    double = pc.add(100, 55, 40, dex=19)
    rated = rate(pc.rows, pc.inputs)
    assert [row.entry for row in queue(rated)] == [double, spare]
    assert [row.entry for row in pcvalue.releases(rated, 2)] == [double, spare]
    # It is not caught again, so a refill above the reserve takes it too.
    assert pcvalue.refill_takes(next(row for row in rated if row.entry is double), 6, rated)


# A linked game asks for a second Pidgey, or Pidgeotto and Pidgeot both miss from the Pokédex.
@pytest.mark.parametrize('wanted', [{'demand': {16: 1}}, {'evolutions': {16: (17,), 17: (18,)}, 'owned': frozenset({16})}])
def test_a_copy_held_for_a_linked_game_or_a_missing_entry_stays(wanted):
    pc = Pc()
    pc.add(100, 60, 50)
    held = pc.add(100, 55, 20)
    assert pc.going() == [held]
    assert not any(row.covered for row in rate(pc.rows, replace(pc.inputs, **wanted)))
    third = pc.add(100, 50, 10)
    assert [row.entry for row in rate(pc.rows, replace(pc.inputs, **wanted)) if row.covered] == [third]


def test_two_level_100_copies_do_not_both_go_beside_a_low_keeper():
    pc = Pc()
    pc.add(20, 66, 200, stat_exp=())
    rarer, common = pc.add(100, 60, 60), pc.add(100, 58, 58)
    rated = rate(pc.rows, pc.inputs)
    assert [row.entry for row in pcvalue.lowest(rated, 2)] == [common] and pc.going() == [common]
    # The more trained one is no reason to let the rarer one go.
    pc.rows[2] = replace(common, stat_exp=(60000,) * 5)
    assert pc.going() == [pc.rows[2]] and rarer in pc.rows


def test_equal_twins_do_not_cover_each_other_away():
    pc = Pc()
    first = pc.add(100, 60, 60)
    pc.rows.append(replace(first, slot=(1, 0)))
    pc.rows.append(replace(first, slot=(1, 1)))
    assert len(pcvalue.lowest(rate(pc.rows, pc.inputs), 3)) == len(pc.going()) == 2


@pytest.mark.parametrize('leaving', [{'locked': True}, {'friend': True}, {'requested': 'release'},
                                     {'stock': True, 'trade': True}, {'role': True}])
def test_a_copy_that_may_leave_is_not_the_one_that_stays(leaving):
    pc = Pc()
    pc.add(20, 66, 200, stat_exp=())
    copy = pc.add(100, 60, 60)
    pc.add(100, 61, 70, **leaving)
    assert copy not in pc.going()


@pytest.mark.parametrize('kind', [
    {'dvs': SHINY}, {'dvs': PERFECT}, {'locked': True}, {'role': True}, {'stock': True}, {'stock': True, 'trade': True}])
@pytest.mark.parametrize('stat_exp', [TRAINED, ()])
def test_a_protected_level_100_is_never_covered(kind, stat_exp):
    pc = Pc()
    pc.add(100, 60, 500)
    copy = pc.add(100, 55, 20, **{'stat_exp': stat_exp, **kind})
    assert not rate(pc.rows, pc.inputs)[1].covered and copy not in pc.going()


def test_rarity_decides_and_not_the_dv_sum_and_the_level_must_match():
    pc = Pc()
    pc.add(100, 49, 50)
    higher_sum = pc.add(100, 70, 49)
    assert pc.going() == [higher_sum]
    pc = Pc()
    pc.add(90, 60, 50)
    pc.add(100, 55, 20)
    assert pc.going() == []


def test_a_plan_protects_its_copy_and_does_not_make_it_the_best():
    pc = Pc()
    best, mine = pc.add(50, 60, 500), pc.add(60, 40, 4, role=True)
    rated = {row.entry: row for row in rate(pc.rows, pc.inputs)}
    assert rated[best].reason == 'Best copy' and rated[mine].reason == 'Plan role'
    assert all(row.status == 'floor' for row in rated.values())


def again(pc, gone, left, memory):
    """The copy let go, met wild, hatched and offered in a trade."""
    rated = rate(left, replace(pc.inputs, let_go=memory))
    for level in (5, gone.level):
        for stat_exp in ((), gone.stat_exp):
            new = incoming(gone.dex, gone.name, level, dvs=gone.dvs, stat_exp=stat_exp)
            assert not pcvalue.worth(rated.adding((new,))).keep and not pcvalue.verdict(rate([*left, new], rated.inputs)).keep


@pytest.mark.parametrize('seed', range(40))
def test_no_covered_copy_goes_in_a_circle(seed):
    rng, pc = random.Random(seed), Pc(demand={19: seed % 3})
    for _ in range(rng.randrange(6, 30)):
        pc.add(rng.choice((5, 40, 70, 100, 100)), rng.randrange(20, 60), rng.choice((2, 5, 20, 21, 60, 300)),
               dex=rng.choice((16, 19, 21)), stat_exp=rng.choice(((), TRAINED)), origin=rng.choice(('caught', 'caught', 'gift', 'traded')),
               role=rng.random() < 0.1, locked=rng.random() < 0.1, friend=rng.random() < 0.1)
    left, memory = list(pc.rows), {}
    while True:
        rated = rate(left, replace(pc.inputs, let_go=memory))
        row = next((row for row in queue(rated) if row.covered), None)
        if row is None:
            break
        assert any(other is not row and other.entry.group == row.entry.group and not pcvalue.may_go(other)
                   and other.entry.level >= row.entry.level and other.rarity <= row.rarity for other in rated)
        memory = pcvalue.remember(memory, row)
        left.remove(row.entry)
        again(pc, row.entry, left, memory)


def test_the_bar_of_a_copy_let_go_outlives_the_one_that_covered_it():
    pc = Pc()
    top = pc.add(100, 60, 60)
    pc.add(100, 55, 50)
    low = pc.add(5, 20, 2, stat_exp=())
    memory = pcvalue.remember({}, rate(pc.rows, pc.inputs)[1])
    assert memory == {'16:0': 1 / 50}
    table = replace(pc.inputs, let_go=memory)
    assert top not in (left := [low])
    met = lambda one_in, **fields: pcvalue.worth(rate(  # noqa: E731
        [*left, incoming(16, '#16', 5, dvs=pc.dvs(40, one_in), **fields)], table)).keep
    # One as rare may come back, since none as rare is left, and a trained arrival keeps to the same bar.
    assert not met(49) and met(50) and not met(48, stat_exp=TRAINED)
    # While one as rare is held it must be rarer than that one, as without the bar.
    left.append(top)
    assert not met(61) and not met(118) and met(120)
    left.remove(top)
    # The rarest there is does not close the species.
    assert pcvalue.worth(rate([low, incoming(16, '#16', 5, dvs=pc.dvs(41, 65536))], replace(table, let_go={'16:0': 1 / 65536}))).keep
    # Another species, a short one and one with no copy left are not held back.
    assert pcvalue.worth(rate([incoming(16, '#16', 5, dvs=pc.dvs(40, 3))], table)).keep
    assert pcvalue.worth(rate([*left, incoming(16, '#16', 5, dvs=pc.dvs(40, 3))], replace(table, demand={16: 1}))).keep


def test_only_the_bots_own_covered_release_is_remembered():
    pc = Pc()
    pc.add(20, 60, 60, stat_exp=())
    pc.add(50, 55, 50, stat_exp=())
    pc.add(10, 30, 3, requested='release')
    assert [pcvalue.remember({}, row) for row in rate(pc.rows, pc.inputs)] == [{}] * 3


def test_a_rating_reused_after_a_release_equals_a_fresh_one():
    pc = Pc()
    for one_in in (60, 50, 2):
        pc.add(100, 50, one_in)
        pc.add(100, 50, one_in, dex=19)
    after = replace(pc.inputs, let_go={'16:0': 1 / 50})
    assert list(rate(pc.rows, after, rate(pc.rows, pc.inputs))) == list(rate(pc.rows, after))


def test_a_catch_is_not_refused_for_a_covered_release():
    pc = Pc()
    pc.add(100, 60, 500)
    pc.add(100, 55, 400)
    pc.add(5, 20, 2, dex=19, stat_exp=())
    new = incoming(19, '#19', 5, dvs=pc.dvs(40, 20))
    assert pcvalue.verdict(rate([*pc.rows, new], pc.inputs), needed=1).keep


def test_a_gen1_release_leaves_its_rarity_in_the_save():
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.trade.worth import Receiver, shipped
    policy = StrategicPolicy(7)
    copies = [stored(0, level=100, dvs=(14, 15, 15, 15, 14)), stored(1, level=100, dvs=(9, 9, 9, 9, 9))]
    s = gen1_snapshot(copies, box_counts=(20,) * 12)
    assert policy._release_target(s) == (0, 1)
    Recorder.on(policy)
    policy._request(s, ('release', 1), 'Make room')
    gone = policy.collection.let_go
    assert list(gone) == ['16:0']
    state = json.loads(json.dumps(policy.state_dict()))
    again = StrategicPolicy(7)
    again.load_state_dict(state)
    assert again.collection.let_go == gone == again.pc_rated(s).inputs.let_go
    # The trade score reads the same bar, and a save from an older version has none.
    assert Receiver({'pc': json.loads(json.dumps(shipped(again.pc_rated(s), lambda dex: None)))}).inputs.let_go == gone
    del state['collection']['let_go']
    again.load_state_dict(state)
    assert again.collection.let_go == {}


def test_a_gen2_release_leaves_its_rarity_in_the_save(monkeypatch):
    from pokesim.gen2.menus import Release
    from pokesim.gen2.postgame import best_tail
    from pokesim.gen2.release import note_let_go, release_rated
    from test_gen2_storage_ledger import PARTY, Policy, mon, snapshot
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = Policy()
    policy.data.encounters = [{'species': 16}]
    best, double = mon(0, level=100, dvs=(14, 15, 15, 15, 14)), mon(1, level=100, dvs=(9, 9, 9, 9, 9))
    view = snapshot([best, double], PARTY)
    assert [row.entry.slot for row in queue(release_rated(policy, view)) if row.covered] == [(0, 1)]
    menu = Release(0, 1, [16, 4321, [9] * 5])
    view.tiles = ['Which PKMN?']
    note_let_go(policy, view, menu)
    assert 'let_go' not in policy.collection
    view.tiles = ['Release  ?']
    note_let_go(policy, view, menu)
    gone = policy.collection['let_go']
    assert list(gone) == ['16:0'] and release_rated(policy, view).inputs.let_go == gone
    # A hunt looks for one as rare once none is left, for a rarer one while one is, and for any without a copy.
    tail = lambda *stored: best_tail(policy, SimpleNamespace(party=(), stored=stored), 16)  # noqa: E731
    assert tail(mon(2)) == 2 * gone['16:0'] and tail(best, mon(2)) == 6 / 65536 and tail() == 1
