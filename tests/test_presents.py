"""A game that made no trade for a game day gives a linked one a present: its oldest plain arrival, or one it caught."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.gen2 import presents as gen2, release
from pokesim.gen2.collection import defer, own_wanted
from pokesim.gen2.jobs import of
from pokesim.gen2.release import PRESENT, holds, plan_partners
from pokesim.pcvalue import FROM_FRIEND, TRAINED_STAT_EXP, Entry, Inputs, rate
from pokesim.trade.presents import DAY, HELD, due, holding, kept_back, left_over, offered, travels, wanted, watched
from test_spare_for_trade import BEST, CHANSEY, PLAIN, SHINY, chansey, gen2 as game

NEVER = lambda record: False  # noqa: E731
PIDGEY, RATTATA = (16, 0), (19, 0)
KEPT = Entry((0, 0), PIDGEY, 'Pidgey', 40, dvs=(12,) * 5, record='kept')
ARRIVAL = Entry((0, 1), PIDGEY, 'Pidgey', 20, dvs=(4,) * 5, friend=2, record='newer')
OLDER = Entry((0, 2), RATTATA, 'Rattata', 20, dvs=(4,) * 5, friend=1, record='older')
OTHER = Entry((0, 3), RATTATA, 'Rattata', 40, dvs=(12,) * 5, record='other')
SPARE = Entry((0, 4), PIDGEY, 'Pidgey', 21, dvs=(5,) * 5, record='spare')
LINE = {16: (17,), 17: (18,), 18: ()}
WAITED = {'newest': 'a', 'since': 0, 'tried': None, 'copy': None}


def friend(place):
    return {'state': 'friend', 'place': place}


def test_the_wait_starts_again_with_each_arrival_and_drops_the_held_copy():
    first = watched(None, {}, 100)
    assert first == {'newest': None, 'since': 100, 'tried': None, 'copy': None} and watched(first, {}, 900) is first
    held = {**first, 'tried': 200, 'copy': 'pidgey'}
    after = watched(held, {'a': friend(1), 'b': friend(2), 'c': {'state': 'locked'}}, 300)
    assert after == {'newest': 'b', 'since': 300, 'tried': 200, 'copy': None}
    assert not due(after, 299 + DAY) and due(after, 300 + DAY) and not due(None, DAY)


def test_the_oldest_plain_arrival_goes_first_after_a_day_without_a_trade():
    rated = rate([KEPT, ARRIVAL, OLDER, OTHER])
    assert offered(rated, WAITED, DAY, NEVER) == {(1, 3): 1, (1, 2): 2}
    assert offered(rated, WAITED, DAY - 1, NEVER) == {} == offered(rated, None, DAY, NEVER)


def test_no_arrival_travels_while_the_game_has_anything_else_to_give():
    assert offered(rate([KEPT, ARRIVAL, SPARE]), WAITED, DAY, NEVER) == {}


def test_a_trained_spare_that_no_gen2_trade_takes_holds_no_present_back():
    policy = SimpleNamespace(clock=DAY, collection={PRESENT: WAITED})
    for stat_exp, places in ((19999, {}), (20000, {(1, 2): 1})):
        rated = rate([KEPT, ARRIVAL, replace(SPARE, stat_exp=(stat_exp, 0, 0, 0, 0))])
        assert gen2.offered(policy, rated) == places
        assert not wanted(rated, WAITED, 2 * DAY) and wanted(rated, WAITED, 2 * DAY, gen2.takes) is bool(places)


@pytest.mark.parametrize('fields', [
    {'locked': True}, {'requested': True}, {'role': True}, {'dvs': SHINY['dvs']}, {'dvs': (15,) * 5}, {'slot': None},
    {'egg': True}, {'origin': 'legendary'}, {'dvs': (13,) * 5}, {'level': 100}])
def test_an_arrival_worth_keeping_or_asked_for_stays(fields):
    rated = rate([KEPT, replace(ARRIVAL, **fields)])
    assert not any(map(travels, rated)) and offered(rated, WAITED, DAY, NEVER) == {}


@pytest.mark.parametrize('inputs, fields, goes', [
    (Inputs(), {}, True), (Inputs(demand={16: 1}), {}, True),
    # The best copy covers one missing stage, so a second missing one needs the arrival.
    (Inputs(evolutions=LINE, owned=frozenset({16, 17})), {}, True), (Inputs(evolutions=LINE, owned=frozenset({16})), {}, False),
    (Inputs(), {'stat_exp': (TRAINED_STAT_EXP, 0, 0, 0, 0)}, False)])
def test_an_arrival_the_game_would_keep_for_itself_stays_and_delays_no_catch(inputs, fields, goes):
    best = replace(KEPT, stat_exp=(TRAINED_STAT_EXP * 2, 0, 0, 0, 0))
    rated = rate([best, replace(ARRIVAL, **fields)], inputs)
    assert rated[1].reason == FROM_FRIEND and rated[1].status == 'floor'
    assert offered(rated, WAITED, DAY, NEVER) == ({(1, 2): 1} if goes else {})
    assert wanted(rated, WAITED, DAY) is not goes


def test_an_arrival_no_gen2_trade_takes_delays_no_catch():
    policy = SimpleNamespace(clock=DAY, collection={PRESENT: WAITED})
    rated = rate([KEPT, replace(ARRIVAL, stat_exp=(20000, 0, 0, 0, 0))])
    assert gen2.offered(policy, rated) == {} and wanted(rated, WAITED, DAY, gen2.takes)
    assert offered(rated, WAITED, DAY, NEVER) == {(1, 2): 1}


@pytest.mark.parametrize('boxes, party, others, stays', [
    ((20, 20), 6, [], False), ((20, 19), 6, [], True), ((20, 20), 5, [], True), ((20, 20), 6, [OTHER, replace(OTHER, slot=(0, 5))], True)])
def test_a_held_present_goes_when_the_pc_has_no_place_and_nothing_else_may_go(boxes, party, others, stays):
    snapshot = SimpleNamespace(box_counts=boxes, party=(None,) * party)
    held = {**WAITED, 'tried': DAY, 'copy': 'spare'}
    rated = rate([KEPT, replace(SPARE, role=True), *others])
    assert holding(held, DAY + 1, snapshot, lambda: rated) == (held if stays else {**held, 'copy': None})
    assert holding(held, DAY + HELD, SimpleNamespace(box_counts=(0,), party=()), lambda: rated)['copy'] is None


def test_the_only_copy_never_travels():
    row, = rate([ARRIVAL])
    assert row.reason != FROM_FRIEND and not travels(row)


def test_a_catch_is_wanted_once_a_day_and_only_when_no_arrival_can_go():
    alone, arrived = rate([KEPT]), rate([KEPT, ARRIVAL])
    assert wanted(alone, WAITED, DAY) and not wanted(alone, WAITED, DAY - 1)
    assert not wanted(alone, {**WAITED, 'tried': DAY}, 2 * DAY - 1) and wanted(alone, {**WAITED, 'tried': DAY}, 2 * DAY)
    assert not wanted(alone, {**WAITED, 'copy': 'pidgey'}, DAY) and not wanted(rate([KEPT, SPARE]), WAITED, DAY)
    # An arrival no linked game may take must not end the trades for good.
    assert not wanted(arrived, WAITED, 2 * DAY - 1) and wanted(arrived, WAITED, 2 * DAY)


def test_the_held_copy_is_offered_and_the_better_one_stays():
    rated = rate([KEPT, replace(SPARE, role=True)])
    assert offered(rated, {**WAITED, 'copy': 'x'}, DAY, lambda record: record == 'spare') == {(1, 5): 1}
    assert left_over(rate([KEPT, SPARE]), 16) == 'spare' and left_over(rate([KEPT]), 16) is None


def named(rows, saved=WAITED, clock=DAY, room=5, **options):
    return kept_back(rate(rows), saved, clock, room, str, **options)


def test_the_next_copy_the_pc_would_let_go_is_held_after_a_day_without_a_trade():
    assert named([KEPT, SPARE]) == {**WAITED, 'copy': 'spare', 'tried': DAY, 'spare': True}
    assert named([KEPT, SPARE], clock=DAY - 1) is WAITED and named([KEPT]) is WAITED
    # An arrival that can travel goes first, for a day.
    assert named([KEPT, SPARE, OLDER, OTHER]) is WAITED
    assert named([KEPT, SPARE, OLDER, OTHER], clock=2 * DAY)['copy'] == 'spare'
    held = {**WAITED, 'copy': 'caught'}
    assert named([KEPT, SPARE], held) is held


@pytest.mark.parametrize('fields', [
    {'locked': True}, {'requested': True}, {'role': True}, {'dvs': SHINY['dvs']}, {'dvs': (15,) * 5}, {'slot': None},
    {'egg': True}, {'origin': 'legendary'}, {'stat_exp': (TRAINED_STAT_EXP, 0, 0, 0, 0)}])
def test_a_copy_no_present_may_be_is_not_held_back(fields):
    # A perfect one covers the other, which may be held then.
    assert named([KEPT, replace(SPARE, **fields)])['copy'] != 'spare'


def test_a_species_a_linked_game_asks_for_is_held_back_first():
    pair = [KEPT, SPARE, OTHER, replace(OTHER, slot=(0, 5), level=21, dvs=(5,) * 5, record='rattata')]
    first = named(pair)['copy']
    assert {first, named(pair, demand={16})['copy'], named(pair, demand={19})['copy']} == {'spare', 'rattata'}
    assert named(pair, demand={16})['copy'] == 'spare' and named(pair, demand={19})['copy'] == 'rattata'


def test_a_copy_held_back_gives_way_at_the_last_place_and_is_held_only_once():
    snapshot, alone = SimpleNamespace(box_counts=(20, 19), party=(None,) * 6), rate([KEPT, replace(SPARE, role=True)])
    held = {**WAITED, 'tried': DAY, 'copy': 'spare', 'spare': True}
    assert holding(held, DAY + 1, snapshot, lambda: alone, 2) is held
    gone = {**held, 'copy': None, 'spare': False, 'left': 'spare'}
    assert holding(held, DAY + 1, snapshot, lambda: alone, 1) == gone == holding(held, DAY + HELD, snapshot, lambda: alone, 9)
    assert named([KEPT, SPARE], gone, 2 * DAY) is gone
    # While another copy may go the place comes back without it. A caught present keeps its own rule.
    assert holding(held, DAY + 1, snapshot, lambda: rate([KEPT, replace(SPARE, role=True), replace(SPARE, slot=(0, 6))]), 1) is held
    caught = {**held, 'spare': False}
    assert holding(caught, DAY + 1, snapshot, lambda: alone, 1) is caught
    assert named([KEPT, SPARE], room=1) is WAITED


def test_a_gen2_game_holds_a_copy_it_would_release_and_hunts_none(data, monkeypatch):  # noqa: F811
    from pokesim.gen2 import npc_trades
    policy, snapshot = hunting(data, monkeypatch, [BEST, PLAIN], free=3)
    assert policy.release_target(snapshot) is not None
    assert CHANSEY not in npc_trades.requests(policy, snapshot, b'')
    held = plan_partners(policy.collection)
    assert [holds(held, mon) for mon in snapshot.stored] == [False, True]
    assert gen2.offered(policy, policy.pc_rated(snapshot)) == {(1, 2): 1} and policy.release_target(snapshot) is None
    # A catch takes the last place but one, so the copy may go again at once and stays an ordinary spare.
    snapshot.box_counts = (19,) + (20,) * 13
    snapshot.party *= 3
    npc_trades.requests(policy, snapshot, b'')
    assert not policy.collection[PRESENT]['copy'] and policy.release_target(snapshot) is not None
    snapshot.box_counts = (17,) + (20,) * 13
    npc_trades.requests(policy, snapshot, b'')
    assert not policy.collection[PRESENT]['copy']


def hunting(data, monkeypatch, copies, species=CHANSEY, free=2):  # noqa: F811
    policy, snapshot = game(data, monkeypatch, copies, free)
    policy.returned, policy.peers = set(), 1
    snapshot.can_catch, snapshot.hall_of_fame_count = True, 1
    monkeypatch.setattr(gen2, 'common', lambda policy, snapshot: species)
    policy.collection[PRESENT], policy.clock = dict(WAITED, newest=None), DAY
    return policy, snapshot


def test_a_gen2_game_hunts_a_present_as_an_errand_and_holds_what_it_leaves(data, monkeypatch):  # noqa: F811
    from pokesim.gen2 import npc_trades
    from types import SimpleNamespace
    policy, snapshot = hunting(data, monkeypatch, [BEST])
    assert CHANSEY in npc_trades.requests(policy, snapshot, b'') and own_wanted(policy, snapshot, CHANSEY)
    assert policy._missing_carrier(snapshot, CHANSEY)
    assert of(policy, snapshot, 'hunt', SimpleNamespace(species=CHANSEY)) is None
    snapshot.stored = tuple(chansey(i, **row) for i, row in enumerate([BEST, PLAIN]))
    assert CHANSEY not in npc_trades.requests(policy, snapshot, b'')
    assert policy.present_caught == CHANSEY and policy.collection[PRESENT]['copy']
    held = plan_partners(policy.collection)
    assert [holds(held, mon) for mon in snapshot.stored] == [False, True]
    assert gen2.offered(policy, policy.pc_rated(snapshot)) == {(1, 2): 1}
    # Nothing traded it for two days, so it is an ordinary spare again.
    for later, kept in ((2 * DAY - 1, True), (2 * DAY, False)):
        policy.clock = DAY + later
        npc_trades.requests(policy, snapshot, b'')
        assert bool(policy.collection[PRESENT]['copy']) is kept


@pytest.mark.parametrize('change', [
    lambda policy, snapshot: setattr(policy, 'peers', 0), lambda policy, snapshot: setattr(policy, 'clock', DAY - 1),
    lambda policy, snapshot: (setattr(snapshot, 'box_counts', (20,) * 14), setattr(snapshot, 'party', snapshot.party * 3)),
    lambda policy, snapshot: setattr(snapshot, 'can_catch', False),
    lambda policy, snapshot: setattr(snapshot, 'hall_of_fame_count', 0)])
def test_a_gen2_game_hunts_none_without_a_linked_one_the_wait_or_room(data, monkeypatch, change):  # noqa: F811
    from pokesim.gen2 import npc_trades
    policy, snapshot = hunting(data, monkeypatch, [BEST])
    change(policy, snapshot)
    assert CHANSEY not in npc_trades.requests(policy, snapshot, b'')


def test_a_common_present_can_go_through_the_time_capsule_when_all_its_kin_there_can():
    from types import SimpleNamespace
    def rows(mid, species, chances, level=5):  # noqa: E306
        return [{'map': mid, 'species': species, 'level': level, 'time': time, 'chance': chance, 'method': 'grass'}
                for time, chance in zip(gen2.TIMES, chances)]
    data = SimpleNamespace(species={16: {'learnset': [[1, 33], [9, 189]]}, 161: {'learnset': [[1, 33]]}})
    places = gen2.common_places(data, [*rows(1, 16, (30, 60, 30)), *rows(2, 16, (90, 90, 0)), *rows(3, 16, (30, 30, 30), 9)])
    assert places == {(1, 30): True, (3, 30): False}
    assert gen2.common_places(data, rows(1, 161, (40, 40, 40))) == {(1, 40): False}


TANGELA, PIDGEY, RATTATA = 114, 16, 19


def picking(monkeypatch, saved=None, leaves=lambda species, level: False):
    """A game with Tangela beside it, Pidgey on the next map and Rattata on the last, all common in the grass."""
    from collections import Counter
    from pokesim.gen2 import collection, postgame
    near = {TANGELA: 1, PIDGEY: 2, RATTATA: 3}
    monkeypatch.setattr(postgame, 'huntable', lambda policy, snapshot: {
        species: [{'map': mid, 'species': species, 'level': 30, 'time': time, 'chance': 40, 'method': 'grass'}
                  for time in gen2.TIMES] for species, mid in near.items()})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: True)
    monkeypatch.setattr(collection, 'held_counts', lambda policy, snapshot: Counter(near.keys()))
    monkeypatch.setattr(gen2, 'crosses', lambda data, row: True)
    policy = SimpleNamespace(data=None, returned=set(), partners={}, demand={}, collection={PRESENT: saved or {}},
                             nav=SimpleNamespace(walk=lambda snapshot, mid: [0] * mid),
                             leaves_wild=lambda snapshot, species, level: leaves(species, level))
    return policy, SimpleNamespace(owned=set(near), party=(), pockets={'balls': ()})


def test_a_present_is_no_species_the_battle_would_leave(monkeypatch):
    assert gen2.common(*picking(monkeypatch)) == TANGELA
    assert gen2.common(*picking(monkeypatch, leaves=lambda species, level: species == TANGELA and level == 30)) == PIDGEY
    policy, snapshot = picking(monkeypatch)
    defer(policy, snapshot, TANGELA)
    assert gen2.common(policy, snapshot) == PIDGEY
    assert gen2.common(*picking(monkeypatch, leaves=lambda species, level: True)) is None


def test_the_hunt_after_a_failed_one_takes_another_species_when_there_is_one(monkeypatch):
    policy, snapshot = picking(monkeypatch, {'missed': TANGELA})
    assert gen2.common(policy, snapshot) == PIDGEY
    policy.leaves_wild = lambda snapshot, species, level: species != TANGELA
    assert gen2.common(policy, snapshot) == TANGELA


def test_a_hunt_whose_foe_was_left_in_battle_ends_at_once(data, monkeypatch):  # noqa: F811
    from pokesim.gen2 import npc_trades
    policy, snapshot = hunting(data, monkeypatch, [BEST])
    assert CHANSEY in npc_trades.requests(policy, snapshot, b'')
    defer(policy, snapshot, CHANSEY)
    assert CHANSEY not in npc_trades.requests(policy, snapshot, b'')
    assert policy.collection[PRESENT]['missed'] == CHANSEY and policy.collection[PRESENT]['species'] is None


@pytest.mark.parametrize('shut', [False, True])
def test_the_battle_gives_a_present_the_last_place_its_hunt_may_take(data, monkeypatch, shut):  # noqa: F811
    policy, snapshot = hunting(data, monkeypatch, [BEST, BEST], free=1)
    monkeypatch.setattr(release, 'shiny_full', lambda policy, snapshot: shut)
    monkeypatch.setattr(gen2, 'shiny_full', lambda policy, snapshot: shut)
    snapshot.party, plain = snapshot.party * 3, dict(dvs=(1, 1, 1, 1, 1))
    assert release.room(policy, snapshot) == 1 and not release.reserve_allows(policy, snapshot, CHANSEY, **plain)
    policy.collection[PRESENT]['species'] = CHANSEY
    assert release.reserve_allows(policy, snapshot, CHANSEY, **plain) is not shut


def test_only_the_time_of_its_own_turns_counts_for_a_hunt(data, monkeypatch):  # noqa: F811
    from pokesim.gen2 import npc_trades
    policy, snapshot = hunting(data, monkeypatch, [BEST])

    def hunted(later, target=None):
        policy.clock, policy.collection['target'] = DAY + later, target and {'species': target}
        return CHANSEY in npc_trades.requests(policy, snapshot, b'')
    hour = gen2.HUNT
    assert hunted(0) and hunted(3 * hour) and hunted(3 * hour, TANGELA) and hunted(4 * hour, CHANSEY)
    # Half an hour of its own, then another turn, then the other half.
    assert hunted(4.5 * hour) and hunted(9 * hour, CHANSEY) and hunted(9.4 * hour, CHANSEY)
    assert not hunted(9.5 * hour, CHANSEY)


def test_a_hunt_that_never_gets_its_turn_ends_after_a_day(data, monkeypatch):  # noqa: F811
    from pokesim.gen2 import npc_trades
    policy, snapshot = hunting(data, monkeypatch, [BEST])
    npc_trades.requests(policy, snapshot, b'')
    policy.clock = 2 * DAY - 1
    assert CHANSEY in npc_trades.requests(policy, snapshot, b'')
    policy.clock = 2 * DAY
    assert CHANSEY not in npc_trades.requests(policy, snapshot, b'')


def test_a_hunt_that_finds_nothing_ends_after_an_hour_and_rests_a_day(data, monkeypatch):  # noqa: F811
    from pokesim.gen2 import npc_trades
    policy, snapshot = hunting(data, monkeypatch, [BEST])
    assert CHANSEY in npc_trades.requests(policy, snapshot, b'')
    policy.collection['target'] = {'species': CHANSEY}
    npc_trades.requests(policy, snapshot, b'')
    for later, hunted in ((gen2.HUNT, False), (DAY - 1, False), (DAY, True)):
        policy.clock = DAY + later
        npc_trades.requests(policy, snapshot, b'')
        # The step after the one that ended a hunt may start the next.
        assert (CHANSEY in npc_trades.requests(policy, snapshot, b'')) == hunted
