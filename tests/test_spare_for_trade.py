"""An in-game trade that came back for a species already owned takes only a copy a release would let go, the first to
go first (pcvalue.spares). Without one it waits, and one more copy is hunted for it."""
from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokesim.gen2 import npc_trades
from pokesim.gen2.collection import own_wanted
from pokesim.gen2.policy import Goal, Policy
from pokesim.pcvalue import Entry, rate, releases, spares
from pokesim.policies.collection import Draw
from pokesim.policies.storage import StorageController
from pokesim.ram import StoredMon
from test_strategy import mon as member
from test_trade_partner_catch import ASKED, GIVEN, draw, partner_catches, postgame, sid, stored

BEST = {'dvs': (9, 9, 9, 9, 9)}
PLAIN = {'dvs': (4, 4, 4, 4, 4), 'level': 9}
POOR = {'dvs': (0, 0, 0, 0, 0), 'level': 9}
SHINY = {'dvs': (10, 10, 10, 10, 10)}
TOP = {'dvs': (0, 0, 0, 0, 0), 'level': 100}
WORKED = {'dvs': (4, 4, 4, 4, 4), 'level': 50, 'stat_exp': (30000,) * 5}

# (the copies held, the free box slots, the place of the one handed over or None, whether another is hunted)
CASES = {
    'the last copy': ([BEST], 1, None, True),
    'two copies, one may go': ([BEST, PLAIN], 1, 1, False),
    'two copies, the first may go': ([PLAIN, BEST], 1, 0, False),
    'two copies, both stay': ([BEST, TOP], 1, None, True),
    'two copies, the spare is trade stock and the boxes have room': ([BEST, PLAIN], 15, None, False),
    'the last shiny and a plain one': ([SHINY, PLAIN], 1, 1, False),
    'nothing may go, and the better plain copy stays': ([BEST, WORKED], 1, 1, False),
    'nothing may go, and only one copy is plain': ([SHINY, WORKED], 1, None, True),
}


@pytest.mark.parametrize('fields, others, given', [
    ({}, 0, True), ({'level': 100}, 0, False), ({'locked': True}, 0, False), ({'role': True}, 0, False),
    ({'dvs': SHINY['dvs']}, 0, False), ({'dvs': (15,) * 5}, 0, False), ({'slot': None}, 0, False), ({}, 1, False)])
def test_with_nothing_to_release_a_trade_takes_the_lower_of_two_plain_copies(fields, others, given):
    lower = Entry((0, 0), (16, 0), 'Pidgey', 50, dvs=WORKED['dvs'], stat_exp=WORKED['stat_exp'], record='lower')
    best = Entry((0, 1), (16, 0), 'Pidgey', 20, dvs=(12,) * 5, record='best')
    # A spare of another species may still go, so the trade waits for the release.
    spare = [Entry((0, 2 + place), (19, 0), 'Rattata', 5 + 40 * place, dvs=(place,) * 5) for place in range(2 * others)]
    found = spares(rate([replace(lower, **fields), best, *spare]), 16, 1)
    assert found == ['lower'] if given else 'lower' not in found
    assert spares(rate([lower]), 16, 1) == []


@pytest.fixture(params=CASES.values(), ids=CASES)
def case(request):
    return request.param


# Gen II: Kim gives an Aerodactyl for a Chansey.
CHANSEY, AERODACTYL = 113, 142
MEM = SimpleNamespace(memory=b'')


def chansey(position, *, box=0, dvs, level=20, species=CHANSEY, stat_exp=(0,) * 5):
    return SimpleNamespace(species=species, level=level, box=box, position=position, held_item=0, moves=(1,), gender='Female',
                           egg=False, trainer_id=1, dvs=dvs, experience=level ** 3, stat_exp=stat_exp, name='CHANSEY',
                           nickname='CHANSEY', caught=0, hp=50, max_hp=50, status=0, pp=(35,), happiness=70)


def gen2(data, monkeypatch, copies, free=1, *, owned=True):
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.person = lambda snapshot, key, label, *rest: Goal(key, label, 'ROUTE_29', 1, 1)
    policy.storage_goal = lambda snapshot: Goal('storage', 'PC', 'GOLDENROD_POKECENTER_1F', 1, 1, 'up')
    policy.returned = {AERODACTYL}
    snapshot = SimpleNamespace(
        party=tuple(chansey(i, box=None, species=155, dvs=PLAIN['dvs']) for i in range(2)),
        stored=tuple(chansey(i, **row) for i, row in enumerate(copies)),
        owned=frozenset(range(1, 252)) - (set() if owned else {AERODACTYL}), event=lambda name: True, items=(),
        pockets={'items': [], 'balls': []}, active_box=0, box_counts=(20 - free,) + (20,) * 13, map=1, in_battle=0,
        money=0)
    return policy, snapshot


def given(policy, snapshot):
    """The place of the copy the errand's stop at the PC takes, or None without an errand."""
    goal = npc_trades.journey(policy, snapshot, MEM, Goal)
    if goal is None:
        return None
    policy.goal = goal
    assert npc_trades.arrive(policy, snapshot) == 'a'
    return next(place for place, mon in enumerate(snapshot.stored) if mon.position == policy.menu.slot)


def test_a_returned_gen2_trade_takes_a_spare_or_hunts_one(data, monkeypatch, case):
    copies, free, place, hunted = case
    policy, snapshot = gen2(data, monkeypatch, copies, free)
    assert given(policy, snapshot) == place
    assert (CHANSEY in npc_trades.requests(policy, snapshot, b'')) == hunted
    # A plain copy counts for the hunt and for its battle.
    assert own_wanted(policy, snapshot, CHANSEY) == hunted
    assert policy._missing_carrier(snapshot, CHANSEY) == hunted


def test_a_gen2_catch_for_a_returned_trade_is_given_when_it_is_the_spare_and_else_the_hunt_rests(data, monkeypatch):
    for caught, place in ((PLAIN, 1), (TOP, None)):
        policy, snapshot = gen2(data, monkeypatch, [BEST])
        assert CHANSEY in npc_trades.requests(policy, snapshot, b'')
        snapshot.stored = tuple(chansey(i, **row) for i, row in enumerate([BEST, caught]))
        assert CHANSEY not in npc_trades.requests(policy, snapshot, b'')
        assert given(policy, snapshot) == place
        policy.clock += 10 ** 7
        assert (CHANSEY in npc_trades.requests(policy, snapshot, b'')) == (place is None)


def test_a_gen2_trade_for_a_first_entry_takes_the_last_copy_and_hunts_one_without(data, monkeypatch):
    policy, snapshot = gen2(data, monkeypatch, [BEST], owned=False)
    assert given(policy, snapshot) == 0
    snapshot.stored = ()
    assert CHANSEY in npc_trades.requests(policy, snapshot, b'')


def test_a_gen2_trade_under_way_gives_the_copy_it_withdrew(data, monkeypatch):
    policy, snapshot = gen2(data, monkeypatch, [BEST, PLAIN])
    # Its own claim must not take the copy away from it.
    assert given(policy, snapshot) == 1 and given(policy, snapshot) == 1
    taken = chansey(2, **PLAIN, box=None)
    snapshot.party, snapshot.stored = (*snapshot.party, taken), snapshot.stored[:1]
    policy.goal = npc_trades.journey(policy, snapshot, MEM, Goal)
    assert policy.goal.key == 'collection_npc_trade' and npc_trades.arrive(policy, snapshot) == 'a'
    assert snapshot.party[policy.menu.slot] is taken
    snapshot.stored = ()
    assert npc_trades.journey(policy, snapshot, MEM, Goal) is None


def test_the_last_gen2_copy_waits_without_a_rating(data, monkeypatch):
    policy, snapshot = gen2(data, monkeypatch, [BEST])
    policy.pc_rated = None
    assert given(policy, snapshot) is None


# Gen I: the Route 2 house gives a Mr. Mime for an Abra.
OTHERS = tuple(member(species=sid(number), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=300, max_hp=300)
               for number in (9, 6, 3, 68))


def gen1(copies, free=1, *, owned=True):
    rows = tuple(StoredMon(1, i, sid(ASKED), row.get('level', 20), '', (33,), row.get('level', 20) ** 3, row['dvs'], row.get('stat_exp', (0,) * 5),
                           trainer_id=1) for i, row in enumerate(copies))
    snapshot = postgame(OTHERS)
    return replace(snapshot, stored_details=rows, stored_pokemon=stored(*rows), active_box=1,
                   box_counts=(20, 20 - free) + (20,) * 10, owned=snapshot.owned | ({GIVEN} if owned else set()))


def trades(options, projects):
    return [projects[option.key] for option in options if projects[option.key]['method'] == 'trade']


def test_a_returned_gen1_trade_takes_a_spare_or_hunts_one(case):
    copies, free, place, hunted = case
    snapshot = gen1(copies, free)
    c, options, projects, _ = draw(snapshot)
    found = trades(options, projects)
    assert [project['event_return'] for project in found] == ([] if place is None else ['trade_1'])
    hunts = [project for project in partner_catches(options, projects) if project.get('partner')]
    assert bool(hunts) == hunted
    for project in found:
        # The project keeps the copy it was drawn with, in the PC and in the party.
        assert c.trade_candidate(snapshot, project)['position'] == place
        taken = member(species=sid(ASKED), level=9, trainer_id=1, dvs=copies[place]['dvs'])
        left = tuple(row for row in snapshot.stored_details if row.position != place)
        out = replace(snapshot, party=(*snapshot.party, taken), stored_details=left, stored_pokemon=stored(*left))
        assert c.trade_candidate(out, project)['party_index'] == len(OTHERS)


def test_a_gen1_catch_for_a_returned_trade_is_given_when_it_is_the_spare_and_else_the_hunt_rests():
    for caught, place in ((PLAIN, 1), (TOP, None)):
        snapshot = gen1([BEST], free=2)
        c, options, projects, _ = draw(snapshot)
        c.project = next(project for project in partner_catches(options, projects) if project.get('partner'))
        # The battle keeps a plain copy.
        battle = replace(snapshot, in_battle=1, battle_type=0)
        assert c.repeat_target(sid(ASKED), c.project['map'], battle, PLAIN['dvs']) == sid(ASKED)
        c._end_project(c.project, True)
        snapshot = gen1([BEST, caught])
        [source] = [row for row in c.sources()[sid(GIVEN)] if row['method'] == 'trade']
        offer = Draw(snapshot, Mock(), None, partial(StorageController.rated, snapshot, None, {}, c))
        mon = c._trade_give(offer, sid(GIVEN), source)
        assert (mon and mon['position']) == place
        for later in (0, 10 ** 7):
            c.clock += later
            wanted = c.partners_wanted(offer, c.sources(), lambda *_: True)
            assert (sid(ASKED) in wanted) == bool(later and place is None)


def test_a_gen1_trade_for_a_first_entry_takes_the_last_copy_and_hunts_one_without():
    _, options, projects, _ = draw(gen1([BEST], owned=False))
    assert len(trades(options, projects)) == 1
    _, options, projects, _ = draw(gen1([], owned=False))
    assert [project for project in partner_catches(options, projects) if project.get('partner')]


@pytest.mark.parametrize('copies', [[BEST, PLAIN, POOR], [POOR, BEST, PLAIN]], ids=['the last', 'the first'])
def test_of_two_spares_both_generations_take_the_one_a_release_takes_first(data, monkeypatch, copies):
    place = copies.index(POOR)
    policy, snapshot = gen2(data, monkeypatch, copies)
    [first] = releases(policy.pc_rated(snapshot), 1)
    assert first.entry.slot == (0, place) and given(policy, snapshot) == place
    snapshot = gen1(copies)
    c, options, projects, _ = draw(snapshot)
    [first] = releases(StorageController.rated(snapshot, None, {}, c), 1)
    [project] = trades(options, projects)
    assert first.entry.slot == (1, place) and c.trade_candidate(snapshot, project)['position'] == place
