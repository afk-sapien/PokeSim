"""The Gen I Day Care copy: the snapshot reads it (pokesim/ram.py), the journal shows the levels it walks and
its return (pokesim/events.py), and only the return counts as progress, as a trained copy's level does.
The planner leaves a boxed copy there and takes it back at level 100 (pokesim/policies/collection.py).
docs/design/finished-adventures.md section 3.2."""
import random
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokecore.formulas import experience_at
from pokecore.gen1 import W_DAY_CARE_IN_USE, W_DAY_CARE_MON, W_DAY_CARE_MON_NAME
from pokecore.shortcuts import DayCare
from pokesim import progress_events, statistics, tm_shop, yellow
from pokesim.events import HIGH, MINIMAL, NORMAL, RunMemory, diff
from pokesim.invariants import REPEAT_LIMIT, Invariants, Quiet, Repeats, count
from pokesim.planning import values
from pokesim.planning.arbiter import Tier
from pokesim.planning.goals import Abandon
from pokesim.policies.collection import Collection, candidate, enters_day_care
from pokesim.policies.director import RETRY
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.policies.storage import StorageController
from pokesim.policies.strategic import StrategicPolicy
from pokesim.progress_events import mon_identity
from pokesim.ram import PartyMon, Snapshot, StoredMon, read_day_care
from pokesim.screen import Screen
from pokesim.stalls import held
from pokesim.state import journal
from pokesim.store import Store
from pokesim.strategy_data import MAPS, SPECIES, WORLD
from pokesim.trade.preferences import identity
from test_collection import reloaded, sid
from test_level100_priority import individual, postgame
from test_screen import fake_mem
from test_strategy import menu
from test_teach_first import chansey, offered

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
    repeats = Repeats()
    with store.reading() as db:
        repeats.read(db, 0)
    assert repeats.worst == [20, 'rematch']


def test_walked_levels_end_no_quiet_stretch():
    quiet = Quiet(1)
    assert not quiet.durable(snap(inside(60)))
    assert not any(quiet.durable(snap(inside(level))) for level in range(61, 101))


def test_the_copy_inside_is_held_so_a_catch_while_it_walks_is_a_rise():
    """The quiet ledger keeps the most Pokémon ever held. Were the copy inside not held, the deposit would
    drop the count by one and the next catch would only bring it back, so that catch would be no progress."""
    one_boxed = (1,) + (0,) * 11
    boxed, deposited, caught = snap(box_counts=one_boxed), snap(inside(60)), snap(inside(60), box_counts=one_boxed)
    assert held(boxed) == held(deposited) == held(caught) - 1
    quiet = Quiet(1)
    assert [quiet.durable(reading) for reading in (boxed, deposited, caught)] == [False, False, True]
    # The return is no rise. It counts by the level row it writes.
    assert held(snap(inside(100))) == held(snap(box_counts=one_boxed))


def test_the_copy_is_shown_but_never_offered_from_the_boxes_or_counted_as_held():
    reading = snap(inside(70), daycare_fee=4100)
    shown = reading.to_dict()
    # The Stats page sets its own count beside the history's under one name.
    page = statistics.overview({'game': shown}, {'milestones': {'perfect_held': 0}}, {})
    assert statistics.collection(reading)['held'] == page['held'] == 1
    assert shown['daycare'] == {**{name: getattr(inside(70), name) for name in (
        'species', 'level', 'nick', 'moves', 'experience', 'dvs', 'stat_exp', 'trainer_id', 'hp', 'status', 'pp',
        'max_pp', 'types')}, 'name': 'Chansey', 'fee': 4100}
    assert shown['storage']['pokemon'] == [] and reading.storage_entries() == []
    assert snap().to_dict()['daycare'] is None


# The planner's errand. STRONG is the party's strongest, SEAT the level 100 member a full party lends.
STRONG, SEAT = individual(100, 11, 6), individual(100, 12, 9)
OTHERS = tuple(individual(70, 13 + i, dex) for i, dex in enumerate((3, 65, 68, 94)))
FULL = (STRONG, SEAT, *OTHERS)
COPY = individual(60, 1)    # a Chansey past its last learnset move, Double-Edge at 54
# A stronger boxed fighter, so the League reserve the party under 6 would bring out is not the copy.
BENCH = individual(100, 14, 59)


def as_stored(mon, box=0):
    return StoredMon(box, 0, mon.species, mon.level, mon.nick, mon.moves,
                     experience_at(mon.level, SPECIES[mon.species]['growth']), mon.dvs, (0,) * 5, mon.trainer_id)


def left(mon, level=None):
    """``mon`` at the Day Care, grown to ``level``."""
    level = mon.level if level is None else level
    return replace(as_stored(mon, None), level=level, experience=experience_at(level, SPECIES[mon.species]['growth']))


def boxed(s, *mons, active=0, bench=True):
    """``s`` with ``mons`` in the boxes in order, each in box 0 unless it is a StoredMon already, and
    BENCH after them unless ``bench`` is False."""
    rows, counts = [], [0] * 12
    for mon in mons + ((BENCH,) if bench else ()):
        row = mon if isinstance(mon, StoredMon) else as_stored(mon)
        rows.append(replace(row, position=counts[row.box]))
        counts[row.box] += 1
    return replace(s, stored_details=tuple(rows), active_box=active, box_counts=tuple(counts),
                   stored_pokemon=tuple((m.box, m.species, m.level, m.nick) for m in rows),
                   boxed_pokemon=tuple((m.species, m.level) for m in rows if m.box == active))


def planner(snapshot, machines=({}, {}), **attrs):
    c = Collection()
    c.tm_moves, c.tm_compatible = machines
    c.quality_searches = {str(mon.species): 3 for mon in snapshot.party}
    for name, value in attrs.items():
        setattr(c, name, value)
    c.observe(snapshot)
    return c


def navigator():
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    return nav


def drawn_projects(c, snapshot, seed=4):
    return list(c.offers(snapshot, navigator(), random.Random(seed))[1].values())


def errands(snapshot, **attrs):
    """The Day Care errands the collection offers for ``snapshot``."""
    return [p for p in drawn_projects(planner(snapshot, **attrs), snapshot) if p['method'] == 'day_care']


def key(mon):
    return identity(asdict(mon))


def test_a_family_with_a_copy_inside_gets_no_train_project_and_no_teach():
    blocked = chansey()
    machines = ({210: 38}, {blocked.species: frozenset({210})})
    assert [p['initial_level'] for p in offered(postgame(party=(blocked,)), machines)] == [53]
    assert offered(postgame(party=(blocked,), daycare=inside(60)), machines) == []
    trainee = individual(60, 3)
    assert [p['initial_level'] for p in offered(postgame(party=(trainee,)))] == [60]
    assert offered(postgame(party=(trainee,), daycare=inside(70))) == []
    c = planner(postgame(party=(blocked,)), machines)
    assert c.teach_plan(postgame(party=(blocked,)), asdict(blocked)) is not None
    assert c.teach_plan(postgame(party=(blocked,), daycare=inside(60)), asdict(blocked)) is None


def test_a_league_run_pays_nothing_for_a_family_whose_credit_is_walking():
    c = Collection()
    c.wild = SimpleNamespace(league_experience=400000)
    s = postgame(party=(STRONG, individual(60, 3)))
    assert c.league_gain(s) > values.SMALL
    assert c.league_gain(replace(s, daycare=inside(70))) == values.SMALL


def row(mon, **changes):
    return {**asdict(mon), 'box': 0, **changes}


def test_only_a_copy_with_nothing_left_to_learn_or_become_goes_in():
    assert enters_day_care(row(COPY))
    assert not enters_day_care(row(COPY, moves=(70, 33, 0, 0)))         # Strength, an HM move
    assert not enters_day_care(row(COPY, level=50))                     # Double-Edge comes at 54
    assert enters_day_care(row(COPY, level=50, moves=(38, 33, 0, 0)))    # unless it knows it
    assert not enters_day_care(row(COPY, level=100))
    # Every move Charmeleon learns past 34 is known, and it would still never evolve at 36.
    assert not enters_day_care(row(individual(34, 2, 5), moves=(163, 53, 83, 52)))


def test_a_boxed_copy_goes_in_after_the_champion_with_the_fee_covered_over_the_reserve():
    s = boxed(postgame(party=(STRONG,)), COPY)
    [errand] = errands(s)
    assert (errand['parent'], errand['trainee_key'], errand['seat_key'], errand['mastery_needed']) == (
        COPY.species, key(COPY), None, True)
    assert errands(replace(s, hall_of_fame_count=0)) == []
    assert errands(replace(s, money=tm_shop.RESERVE + 99)) == []
    assert len(errands(replace(s, money=tm_shop.RESERVE + 100))) == 1
    assert errands(replace(s, daycare=left(individual(60, 7)))) == []
    # A party copy is not taken from its seat, and the copy the League reserve would bring out stays.
    assert errands(postgame(party=(STRONG, COPY))) == []
    assert errands(boxed(postgame(party=(STRONG,)), COPY, bench=False)) == []


def test_a_copy_set_aside_by_a_release_request_or_a_trade_never_goes_in():
    s = boxed(postgame(party=(STRONG,)), COPY)
    assert errands(s, release_requests=lambda: {key(COPY): 'release'}) == []
    for state in ('offered', 'locked'):
        assert errands(s, trade_preferences=lambda: {key(COPY): {'state': state}}) == []


def test_a_copy_the_pc_would_let_go_once_raised_never_goes_in():
    s = postgame(party=(STRONG,))
    better = replace(individual(100, 21), dvs=(15,) * 5)
    assert errands(boxed(s, COPY)) and errands(boxed(s, COPY, better)) == []
    # The copy a trade will hand over has a plan role, which is not the trainee's own.
    held = boxed(s, COPY, better)
    c = planner(held)
    c.trade_gives = lambda snapshot: frozenset({key(COPY)})
    assert c.day_care_offer(held, {}) is not None


def test_a_copy_goes_in_when_level_100_puts_it_ahead_of_an_equal_one():
    # The equal copy is locked at a higher level, so it never goes in, and it is ahead only until this one is raised.
    s = postgame(party=(STRONG,))
    twin = replace(individual(COPY.level + 10, 21), species=COPY.species, dvs=COPY.dvs)
    locked = {key(twin): {'state': 'locked'}}
    assert [row['trainee_key'] for row in errands(boxed(s, COPY, twin), trade_preferences=lambda: locked)] == [key(COPY)]
    # One already at level 100 stays the better copy.
    assert errands(boxed(s, COPY, replace(twin, level=100)), trade_preferences=lambda: locked) == []


def test_a_full_party_lends_only_a_level_100_seat():
    s = boxed(postgame(party=FULL), COPY)
    [errand] = errands(s)
    assert (errand['seat_key'], errand['seat_family'], errand['seat_nick']) == (key(SEAT), [SEAT.species], SEAT.nick)
    assert errands(replace(s, party=(STRONG, replace(SEAT, level=99), *OTHERS))) == []


def test_a_copy_no_machine_lets_train_goes_first_then_the_slowest_then_a_family_short_of_its_credit():
    ditto = replace(individual(60, 4, 132), moves=(144, 0, 0, 0), pp=(10, 0, 0, 0))
    snorlax, clefable = individual(60, 5, 143), individual(60, 6, 36)
    s = postgame(party=(STRONG,))
    assert [e['parent'] for e in errands(boxed(s, COPY, snorlax, ditto))] == [ditto.species]
    assert [e['parent'] for e in errands(boxed(s, COPY, snorlax))] == [snorlax.species]
    # Chansey and Clefable grow alike, so the credit breaks the tie, and the box order a tie it does not.
    assert [e['parent'] for e in errands(boxed(s, COPY, clefable))] == [COPY.species]
    assert [e['parent'] for e in errands(boxed(s, COPY, clefable), milestones={'level_100': [113]})] == [
        clefable.species]


def test_the_copy_comes_back_at_100_when_the_purse_covers_its_fee_over_the_reserve():
    s = postgame(party=(STRONG,), daycare=left(COPY, 100), daycare_fee=4100)
    [errand] = errands(s)
    assert (errand['parent'], errand['trainee_key'], errand['seat_key']) == (COPY.species, key(COPY), None)
    assert errands(replace(s, daycare=left(COPY, 99))) == []
    assert errands(replace(s, money=tm_shop.RESERVE + 4099)) == []
    assert len(errands(replace(s, money=tm_shop.RESERVE + 4100))) == 1
    full = replace(s, party=FULL)
    assert [e['seat_key'] for e in errands(full)] == [key(SEAT)]
    assert errands(replace(full, party=(STRONG, replace(SEAT, level=99), *OTHERS))) == []


def moved(s, p):
    """The errand's next move, with a storage row as (species, box, position)."""
    move = Collection.day_care_move(s, p)
    if isinstance(move, tuple) and isinstance(move[1], dict):
        return move[0], (move[1]['species'], move[1]['box'], move[1]['position'])
    return move


def test_a_deposit_frees_a_seat_carries_the_copy_and_puts_the_same_seat_back():
    start = boxed(postgame(party=FULL), COPY)
    [p] = errands(start)
    assert moved(start, p) == ('deposit', 1)
    assert moved(boxed(replace(start, party=(STRONG, *OTHERS)), COPY, SEAT), p) == ('withdraw', (COPY.species, 0, 0))
    assert moved(boxed(replace(start, party=(STRONG, *OTHERS, COPY)), SEAT), p) == ('give', 5)
    waiting = boxed(replace(start, party=(STRONG, *OTHERS), daycare=left(COPY)), SEAT)
    assert moved(waiting, p) == ('withdraw', (SEAT.species, 0, 0))
    assert moved(boxed(replace(start, party=(STRONG, *OTHERS, SEAT), daycare=left(COPY))), p) is None
    # With a seat free there is nothing to put back.
    alone = boxed(postgame(party=(STRONG,)), COPY)
    [p] = errands(alone)
    assert moved(alone, p) == ('withdraw', (COPY.species, 0, 0))
    assert moved(boxed(replace(alone, party=(STRONG, COPY))), p) == ('give', 1)
    assert moved(boxed(replace(alone, daycare=left(COPY))), p) is None


def test_a_withdraw_frees_a_seat_boxes_the_copy_and_puts_the_same_seat_back():
    start = postgame(party=FULL, daycare=left(COPY, 100), daycare_fee=4100)
    [p] = errands(start)
    back = replace(COPY, level=100)
    assert moved(start, p) == ('deposit', 1)
    assert moved(boxed(replace(start, party=(STRONG, *OTHERS)), SEAT), p) == ('take', None)
    assert moved(boxed(replace(start, party=(STRONG, *OTHERS, back), daycare=None), SEAT), p) == ('deposit', 5)
    home = boxed(replace(start, party=(STRONG, *OTHERS), daycare=None), SEAT, back)
    assert moved(home, p) == ('withdraw', (SEAT.species, 0, 0))
    assert moved(boxed(replace(start, party=FULL, daycare=None), back), p) is None


def test_an_errand_that_loses_its_copy_or_its_seat_gives_up():
    start = boxed(postgame(party=FULL), COPY)
    [p] = errands(start)
    # The copy went elsewhere, or two copies match it, or another copy took the Day Care first.
    assert isinstance(Collection.day_care_move(postgame(party=FULL), p), Abandon)
    assert isinstance(Collection.day_care_move(boxed(start, COPY, COPY), p), Abandon)
    # Its lent seat comes home first, with room made by the team's own deposit rule.
    taken = boxed(replace(start, party=(STRONG, *OTHERS, COPY), daycare=left(individual(60, 7))), SEAT)
    assert moved(taken, p) == ('deposit', 5)
    assert moved(boxed(replace(taken, party=(STRONG, *OTHERS)), SEAT, COPY), p) == ('withdraw', (SEAT.species, 0, 0))
    assert isinstance(Collection.day_care_move(boxed(replace(taken, party=FULL), COPY), p), Abandon)
    # The copy waits at 100 behind a full party with no seat of the errand's to box.
    done = postgame(party=(STRONG, replace(SEAT, trainer_id=40), *OTHERS), daycare=left(COPY, 100), daycare_fee=4100)
    [w] = errands(postgame(party=FULL, daycare=left(COPY, 100), daycare_fee=4100))
    assert isinstance(Collection.day_care_move(done, w), Abandon)


def test_the_errand_runs_again_before_any_rematch_or_training_while_its_seat_is_out():
    start = boxed(postgame(party=FULL), COPY)
    c = planner(start)
    nav = navigator()
    [p] = [p for p in drawn_projects(c, start) if p['method'] == 'day_care']
    c._start(start, nav, p, None, None)
    seat_out = boxed(replace(start, party=(STRONG, *OTHERS)), COPY, SEAT)
    main = Goal('story', 'Story', 'Story')
    for seed in range(20):
        goal = c.pick(seat_out, nav, random.Random(seed), main)[0]
        assert c.project['method'] == 'day_care' and goal.key == 'party_collection'
        # A manager sets it aside, as a pin does, and the next pick takes the errand up again.
        c.abandon('A manager set the next activity', stand_down=False)
    assert c.day_care_errand['trainee_key'] == key(COPY)
    assert reloaded(c).day_care_errand == c.day_care_errand


def stood_down(start):
    """A planner whose Day Care errand, drawn and started at ``start``, stood down, with its navigator and errand."""
    c = planner(start)
    nav = navigator()
    [p] = [p for p in drawn_projects(c, start) if p['method'] == 'day_care']
    c._start(start, nav, p, None, None)
    c.abandon('No encounter, training gain, or new route in two minutes')
    assert c.director.waiting(p['key'], c.clock)
    return c, nav, p


def test_a_waiting_errand_runs_only_the_leg_that_brings_its_seat_home():
    start = boxed(postgame(party=FULL), COPY)
    c, nav, p = stood_down(start)
    main = Goal('story', 'S', 'S')
    # The copy is in the party and the seat in a box. The errand's own next move is the gift, but while it
    # waits only its return leg runs: room for the seat by the team's deposit rule, then the same seat.
    carried = boxed(replace(start, party=(STRONG, *OTHERS, COPY)), SEAT)
    assert moved(carried, p) == ('give', 5)
    goal = c.pick(carried, nav, random.Random(0), main)[0]
    leg = c.project
    assert leg is not None and leg.get('return_leg') and goal.key == 'party_collection'
    assert moved(carried, leg)[0] == 'deposit'
    # The leg stands down under its own key, and the errand keeps its own.
    assert leg['key'] != p['key'] and c.day_care_errand == p
    # Live deep Red: the copy inside, the seat boxed, and the errand waiting. The seat comes home and the leg ends.
    c, nav, p = stood_down(start)
    seat_out = boxed(replace(start, party=(STRONG, *OTHERS), daycare=left(COPY)), SEAT)
    c.pick(seat_out, nav, random.Random(0), main)
    assert c.project.get('return_leg') and moved(seat_out, c.project) == ('withdraw', (SEAT.species, 0, 0))
    assert moved(replace(start, party=FULL, daycare=left(COPY)), c.project) is None


def test_a_return_leg_that_stands_down_waits_out_its_own_stand_down():
    start = boxed(postgame(party=FULL), COPY)
    c, nav, p = stood_down(start)
    main = Goal('story', 'S', 'S')
    seat_out = boxed(replace(start, party=(STRONG, *OTHERS), daycare=left(COPY)), SEAT)
    c.pick(seat_out, nav, random.Random(0), main)
    leg = dict(c.project)
    assert leg.get('return_leg')
    c.abandon('No encounter, training gain, or new route in two minutes')
    for seed in range(20):
        c.pick(seat_out, nav, random.Random(seed), main)
        assert not (c.project and c.project['method'] == 'day_care')
    assert [o['key'] for o in c.director.outcomes].count(leg['key']) == 1
    # Once the waits run out the seat comes home again.
    c.clock = RETRY.wait(1)
    c.pick(seat_out, nav, random.Random(0), main)
    assert c.project['method'] == 'day_care' and moved(seat_out, c.project) == ('withdraw', (SEAT.species, 0, 0))


def test_with_its_seat_home_a_waiting_errand_holds_back_no_rematch_or_other_family_training():
    start = postgame(party=FULL, daycare=left(COPY, 100), daycare_fee=4100)
    c, nav, p = stood_down(start)
    methods = {q['method'] for q in drawn_projects(c, start)}
    assert {'rematch', 'train'} <= methods and 'day_care' not in methods
    # With the seat out, the party is a member short, so neither runs until it is home.
    seat_out = boxed(replace(start, party=(STRONG, *OTHERS)), SEAT)
    assert not {'rematch', 'train'} & {q['method'] for q in drawn_projects(c, seat_out)}


def test_a_seat_a_newcomer_took_comes_back_before_the_errand_ends():
    start = boxed(postgame(party=FULL), COPY)
    c = planner(start)
    nav = navigator()
    [p] = [p for p in drawn_projects(c, start) if p['method'] == 'day_care']
    c._start(start, nav, p, None, None)
    c.abandon('A manager set the next activity', stand_down=False)
    # The copy is inside and the errand was set aside before its last move, and a catch took the lent seat.
    newcomer = individual(12, 9, 19)
    gap = boxed(replace(start, party=(STRONG, *OTHERS, newcomer), daycare=left(COPY)), SEAT)
    # The team's own deposit rule makes room, here by boxing the newcomer, and then the same seat comes back.
    assert moved(gap, p) == ('deposit', 5)
    goal = c.pick(gap, nav, random.Random(0), Goal('story', 'S', 'S'))[0]
    assert c.project['method'] == 'day_care' and goal.key == 'party_collection'
    assert moved(boxed(replace(gap, party=(STRONG, *OTHERS)), SEAT, newcomer), p) == ('withdraw', (SEAT.species, 0, 0))
    assert moved(boxed(replace(gap, party=(STRONG, *OTHERS, SEAT)), newcomer), p) is None
    # An errand that lost its copy brings the seat home before it gives up.
    assert moved(boxed(replace(gap, daycare=None), SEAT), p) == ('deposit', 5)
    # One the team would box no one for gives up: each member is the strongest or the only holder of a
    # field move it keeps, Flash among them while Rock Tunnel is still ahead.
    holders = tuple(replace(mon, moves=(move, 0, 0, 0)) for mon, move in zip((*OTHERS, newcomer), (15, 19, 57, 70, 148)))
    assert isinstance(Collection.day_care_move(replace(gap, party=(STRONG, *holders), towns_visited=0), p), Abandon)


def test_after_the_errand_fifty_draws_make_no_pc_trip_for_the_copy_or_its_seat():
    start = boxed(postgame(party=FULL), COPY)
    c = planner(start)
    nav = navigator()
    [p] = [p for p in drawn_projects(c, start) if p['method'] == 'day_care']
    c._start(start, nav, p, None, None)
    after = replace(start, party=FULL, daycare=left(COPY), stored_details=(), stored_pokemon=(), boxed_pokemon=(),
                    box_counts=(0,) * 12)
    c.observe(after)
    c.pick(after, nav, random.Random(0), Goal('story', 'S', 'S'))
    assert c.day_care_errand is None
    c.project = None
    for seed in range(50):
        for project in drawn_projects(c, after, seed):
            assert project['method'] != 'day_care'
            assert project.get('trainee_key') not in (key(COPY), key(SEAT))
    assert c.day_care_errand is None


def test_the_pc_carries_out_the_errands_moves():
    pc = StorageController()
    lines = {1: ' WITHDRAW PKMN', 3: ' DEPOSIT PKMN', 5: ' RELEASE PKMN', 7: ' CHANGE BOX', 9: ' SEE YA!'}
    root = Screen(menu(lines, (0, 1), top=(0, 1)))
    start = boxed(postgame(party=FULL), COPY)
    [p] = errands(start)
    assert pc.step(start, root, 'pc', 'party_collection', p, {}).request == ('deposit', 1)
    seat_out = boxed(replace(start, party=(STRONG, *OTHERS)), COPY, SEAT)
    assert pc.step(seat_out, root, 'pc', 'party_collection', p, {}).request == ('withdraw', 0)
    # A copy in another box is opened first.
    elsewhere = boxed(replace(start, party=(STRONG, *OTHERS)), as_stored(COPY, 3), SEAT)
    assert pc.step(elsewhere, root, 'pc', 'party_collection', p, {}).request == ('change_box', 3)
    assert pc.box_target(elsewhere, 'party_collection', p, {}) == 3


def test_the_day_care_gentleman_gets_the_core_shortcut_for_the_errand():
    from shortcut_fakes import Recorder
    policy = StrategicPolicy(7)
    recorder = Recorder.on(policy)
    start = boxed(postgame(party=FULL), COPY)
    [p] = errands(start)
    policy.collection.project = p
    carried = boxed(replace(start, party=(STRONG, *OTHERS, COPY), map=MAPS['DAYCARE'], textbox=True), SEAT)
    policy.goal = policy.collection.goal(carried)
    assert policy.goal.key == 'collect_day_care'
    memory = fake_mem({14: 'I run a DAYCARE'})
    assert policy._dispatch(carried, Screen(memory), 'dialogue', memory)
    machine = recorder.started[-1]
    assert isinstance(machine, DayCare) and (machine.parent, machine.slot) == (0, 5)


def test_the_errand_is_drawn_as_a_level_100_step_only_for_a_family_short_of_its_credit():
    short = candidate({'method': 'day_care', 'mastery_needed': True}, 10, {}, False, frozenset())
    held = candidate({'method': 'day_care', 'mastery_needed': False}, 10, {}, False, frozenset())
    assert (short.tier, short.value) == (Tier.UPGRADE, values.LEVEL_100)
    assert (held.tier, held.value) == (Tier.FILLER, values.SMALL)
