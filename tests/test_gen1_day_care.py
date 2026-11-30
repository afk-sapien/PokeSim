"""The Gen I Day Care copy: the snapshot reads it (pokesim/ram.py), the journal shows the levels it walks and
its return (pokesim/events.py), and only the return counts as progress, as a trained copy's level does.
docs/design/finished-adventures.md section 3.2."""
from types import SimpleNamespace

import pytest

from pokecore.formulas import experience_at
from pokecore.gen1 import W_DAY_CARE_IN_USE, W_DAY_CARE_MON, W_DAY_CARE_MON_NAME
from pokesim import progress_events, statistics, yellow
from pokesim.events import HIGH, MINIMAL, NORMAL, RunMemory, diff
from pokesim.invariants import REPEAT_LIMIT, Invariants, Quiet, count, stored_repeats
from pokesim.progress_events import mon_identity
from pokesim.ram import PartyMon, Snapshot, StoredMon, read_day_care
from pokesim.state import journal
from pokesim.store import Store

CHANSEY, OT = 0x28, 100    # Chansey's internal id, FAST growth, Pokédex 113
DVS = (10, 1, 2, 3, 4)


def memory(level, experience, *, in_use=True, species=CHANSEY):
    """Red-layout RAM holding one Day Care record left at box level ``level``."""
    mem = bytearray(65536)
    block = bytearray(33)
    block[0], block[3], block[8] = species, level, 33        # species, box level, Tackle
    block[12:14] = OT.to_bytes(2, 'big')
    block[14:17] = experience.to_bytes(3, 'big')
    block[27:29] = bytes([0x12, 0x34])
    mem[W_DAY_CARE_MON:W_DAY_CARE_MON + 33] = block
    mem[W_DAY_CARE_MON_NAME:W_DAY_CARE_MON_NAME + 11] = bytes([0x80, 0x50]).ljust(11, b'\x50')
    mem[W_DAY_CARE_IN_USE] = int(in_use)
    return mem


def shifted(red):
    """The same bytes where Yellow keeps them, one byte below Red in this window."""
    mem = yellow.YellowMemory(bytearray(65536))
    for address in range(W_DAY_CARE_IN_USE, W_DAY_CARE_MON + 33):
        mem[address] = red[address]
    assert mem.raw[W_DAY_CARE_IN_USE - 1] == red[W_DAY_CARE_IN_USE]
    return mem


@pytest.mark.parametrize('layout', [bytearray, shifted], ids=['red', 'yellow'])
def test_the_copy_reads_at_the_level_its_experience_reached_with_its_fee(layout):
    mon, fee = read_day_care(layout(memory(30, experience_at(45, 'FAST') + 5)))
    assert (mon.species, mon.level, mon.experience, mon.trainer_id, mon.dvs, mon.nick) == (
        CHANSEY, 45, experience_at(45, 'FAST') + 5, OT, DVS, 'A')
    assert mon.moves == (33, 0, 0, 0) and mon.max_pp[0] == 35 and mon.box is None
    # 100, plus 100 for each of the 15 levels walked past the box level of 30.
    assert fee == 1600


def test_the_copy_stops_at_level_100_and_an_empty_day_care_reads_none():
    mon, fee = read_day_care(memory(30, 10 ** 7))
    assert mon.level == 100 and fee == 7100
    # A withdrawn copy's bytes stay, and only the in-use flag says the Day Care is empty.
    assert read_day_care(memory(30, 10 ** 7, in_use=False)) == (None, 0)
    assert read_day_care(memory(30, 10 ** 7, species=0)) == (None, 0)


def snap(daycare=None, party=(), **kw):
    lead = PartyMon(0x99, 20, 20, 60, 'BULBASAUR', dvs=(9, 9, 9, 9, 9), trainer_id=OT)
    base = dict(frame=0, map=1, x=5, y=5, badges=0xFF, party=(lead, *party), owned=frozenset({1}),
                seen=frozenset({1}), money=30000, items=(), in_battle=0, battle_type=0, enemy_species=0,
                enemy_level=0, opponent=0, player_name='RED', rival_name='BLUE', playtime=(900, 5, 0),
                textbox=False, start_menu=False, box_counts=(0,) * 12, daycare=daycare)
    base.update(kw)
    return Snapshot(**base)


def inside(level, dvs=DVS, nick='CHANSEY'):
    return StoredMon(box=None, position=0, species=CHANSEY, level=level, nick=nick, moves=(33, 0, 0, 0),
                     experience=experience_at(level, 'FAST'), dvs=dvs, stat_exp=(0,) * 5, trainer_id=OT)


def party_copy(level, dvs=DVS):
    return PartyMon(CHANSEY, 200, 200, level, 'CHANSEY', dvs=dvs, trainer_id=OT)


def test_each_walked_level_writes_a_day_care_row_with_no_progress():
    mem = RunMemory(seen_maps={1})
    evs = diff(snap(inside(44)), snap(inside(45)), mem)
    assert [(ev.type, ev.title, ev.priority) for ev in evs] == [
        ('day_care', 'Chansey grew to level 45 at the Day Care', MINIMAL)]
    assert evs[0].species == 113 and not evs[0].progress and evs[0].identity is None and evs[0].score is None
    assert [ev.priority for ev in diff(snap(inside(49)), snap(inside(50)), mem)] == [NORMAL]


def test_another_copy_a_deposit_and_an_answer_of_no_write_nothing():
    mem = RunMemory(seen_maps={1})
    assert diff(snap(inside(44, dvs=(1, 1, 1, 1, 1))), snap(inside(60)), mem) == []
    assert diff(snap(party=(party_copy(44),)), snap(inside(44)), mem) == []
    # A refused fee or an answer of no leaves the copy inside, so every read holds it.
    assert diff(snap(inside(100)), snap(inside(100)), mem) == []


def test_the_return_writes_the_level_row_a_trained_copy_writes_once():
    """The cartridge empties the Day Care before the copy reaches the party, with the return text between."""
    mem = RunMemory(seen_maps={1})
    evs = diff(snap(inside(100)), snap(), mem)
    assert [(ev.type, ev.title, ev.priority) for ev in evs] == [
        ('level', 'Chansey came back from the Day Care at level 100', HIGH)]
    assert evs[0].identity == mon_identity(OT, DVS, 113) and evs[0].score == 100 and evs[0].species == 113
    assert evs[0].still(snap()) and not evs[0].still(snap(inside(100)))
    # The party copy that arrives on the next read has no earlier copy, so it writes no second row.
    assert diff(snap(), snap(party=(party_copy(100),)), mem) == []


def store_with(tmp_path, events):
    store = Store(tmp_path)
    with store.transaction() as db:
        for ev in events:
            progress_events.entry(store, db, ev)
    return store


def walked(level):
    return diff(snap(inside(level - 1)), snap(inside(level)), RunMemory(seen_maps={1}))


def test_walked_rows_write_no_progress_row_and_the_return_writes_its_level_row(tmp_path):
    store = store_with(tmp_path, [ev for level in range(45, 101) for ev in walked(level)])
    with store.reading() as db:
        assert db.execute('SELECT COUNT(*) FROM progress_events').fetchone()[0] == 0
        assert journal.durable_progress(db, 0) == []
    store_with(tmp_path, diff(snap(inside(100)), snap(), RunMemory(seen_maps={1})))
    with store.reading() as db:
        assert [tuple(row) for row in db.execute('SELECT kind, identity, score FROM progress_events')] == [
            ('level', mon_identity(OT, DVS, 113), 100)]


REMATCH, MARATHON = '3:rematch:LORELEIS_ROOM', '6:marathon:route'


def test_twenty_dry_rematch_picks_with_a_walked_level_between_each_trip_pick_repeat(tmp_path):
    store = Store(tmp_path)
    worker = SimpleNamespace(store=store, goal_watch=progress_events.GoalWatch(), policy=SimpleNamespace(),
                             play_clock=SimpleNamespace(frames=0), invariants=Invariants(1))
    reading = SimpleNamespace(party=snap().party, in_battle=0, valid=True, started=True, money=999999)
    for level in range(61, 81):
        for key in (REMATCH, MARATHON):
            worker.play_clock.frames += 60
            count(worker, reading)
            worker.goal_watch.observe(store, key)
        with store.transaction() as db:
            for ev in walked(level):
                progress_events.entry(store, db, ev)
    report = worker.invariants.report()
    assert report['pick_repeat'] == [19, 'rematch'] and 19 > REPEAT_LIMIT
    assert list(report['tripped']) == ['pick_repeat']
    with store.reading() as db:
        assert stored_repeats(db) == [20, 'rematch']


def test_walked_levels_end_no_quiet_stretch():
    quiet = Quiet(1)
    assert not quiet.durable(snap(inside(60)))
    assert not any(quiet.durable(snap(inside(level))) for level in range(61, 101))


def test_the_copy_is_counted_and_shown_but_never_offered_from_the_boxes():
    reading = snap(inside(70), daycare_fee=4100)
    assert statistics.collection(reading)['held'] == 2
    shown = reading.to_dict()
    assert shown['daycare'] == {**{name: getattr(inside(70), name) for name in (
        'species', 'level', 'nick', 'moves', 'experience', 'dvs', 'stat_exp', 'trainer_id', 'hp', 'status', 'pp',
        'max_pp', 'types')}, 'name': 'Chansey', 'fee': 4100}
    assert shown['storage']['pokemon'] == [] and reading.storage_entries() == []
    assert snap().to_dict()['daycare'] is None
