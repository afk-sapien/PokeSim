"""An in-game trade that came back for a species already owned takes only a copy a release would let go, the first to
go first (pcvalue.spares). Without one it waits, and nothing is hunted for it."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.gen2 import npc_trades
from pokesim.gen2.policy import Goal, Policy
from pokesim.pcvalue import releases
from pokesim.policies.storage import StorageController
from pokesim.ram import StoredMon
from test_strategy import mon as member
from test_trade_partner_catch import ASKED, GIVEN, draw, partner_catches, postgame, sid, stored

BEST = {'dvs': (9, 9, 9, 9, 9)}
PLAIN = {'dvs': (4, 4, 4, 4, 4), 'level': 9}
POOR = {'dvs': (0, 0, 0, 0, 0), 'level': 9}
SHINY = {'dvs': (10, 10, 10, 10, 10)}
TOP = {'dvs': (0, 0, 0, 0, 0), 'level': 100}

# (the copies held, the free box slots, the place of the one handed over or None)
CASES = {
    'the last copy': ([BEST], 1, None),
    'two copies, one may go': ([BEST, PLAIN], 1, 1),
    'two copies, the first may go': ([PLAIN, BEST], 1, 0),
    'two copies, both stay': ([BEST, TOP], 1, None),
    'two copies, the spare is trade stock and the boxes have room': ([BEST, PLAIN], 15, None),
    'the last shiny and a plain one': ([SHINY, PLAIN], 1, 1),
}


@pytest.fixture(params=CASES.values(), ids=CASES)
def case(request):
    return request.param


# Gen II: Kim gives an Aerodactyl for a Chansey.
CHANSEY, AERODACTYL = 113, 142
MEM = SimpleNamespace(memory=b'')


def chansey(position, *, box=0, dvs, level=20, species=CHANSEY):
    return SimpleNamespace(species=species, level=level, box=box, position=position, held_item=0, moves=(1,), gender='Female',
                           egg=False, trainer_id=1, dvs=dvs, experience=level ** 3, stat_exp=(0,) * 5, name='CHANSEY',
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


def test_a_returned_gen2_trade_takes_a_spare_or_waits_with_no_hunt(data, monkeypatch, case):
    copies, free, place = case
    policy, snapshot = gen2(data, monkeypatch, copies, free)
    assert given(policy, snapshot) == place
    assert CHANSEY not in npc_trades.requests(policy, snapshot, b'')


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
    rows = tuple(StoredMon(1, i, sid(ASKED), row.get('level', 20), '', (33,), row.get('level', 20) ** 3, row['dvs'], (0,) * 5,
                           trainer_id=1) for i, row in enumerate(copies))
    snapshot = postgame(OTHERS)
    return replace(snapshot, stored_details=rows, stored_pokemon=stored(*rows), active_box=1,
                   box_counts=(20, 20 - free) + (20,) * 10, owned=snapshot.owned | ({GIVEN} if owned else set()))


def trades(options, projects):
    return [projects[option.key] for option in options if projects[option.key]['method'] == 'trade']


def test_a_returned_gen1_trade_takes_a_spare_or_waits_with_no_hunt(case):
    copies, free, place = case
    snapshot = gen1(copies, free)
    c, options, projects, _ = draw(snapshot)
    found = trades(options, projects)
    assert [project['event_return'] for project in found] == ([] if place is None else ['trade_1'])
    assert not [project for project in partner_catches(options, projects) if project.get('partner')]
    for project in found:
        # The project keeps the copy it was drawn with, in the PC and in the party.
        assert c.trade_candidate(snapshot, project)['position'] == place
        taken = member(species=sid(ASKED), level=9, trainer_id=1, dvs=copies[place]['dvs'])
        left = tuple(row for row in snapshot.stored_details if row.position != place)
        out = replace(snapshot, party=(*snapshot.party, taken), stored_details=left, stored_pokemon=stored(*left))
        assert c.trade_candidate(out, project)['party_index'] == len(OTHERS)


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
