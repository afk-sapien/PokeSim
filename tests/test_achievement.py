"""One answer to "did the run achieve something" for every watch (docs/design/achievement-credit.md, step 1).

Live supervision, the gate, the scenarios, quiet_unclimbed and the progress ledger each kept a copy.
These are section 5's tests 1 and 5.
"""
from contextlib import closing
import sqlite3
from types import SimpleNamespace

import pytest

from pokesim import invariants, progress_events
from pokesim.invariants import Invariants, Quiet
from pokesim.replay import rung
from pokesim.runtime.achievement import BEST_KEY, Achievements
from pokesim.runtime.ledger import KEY as LEDGER_KEY
from pokesim.runtime.supervision import KEY as LADDER_KEY, Supervisor
from pokesim.scenarios import Gen2Watch
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE
from pokesim.store import Store
from test_progress_events import held
from test_supervision import Kv


def reading(level=60, experience=1000, flags=b'\x01', badges=0x00FF, map=1, in_battle=0, fainted=False):
    """A Gen II reading with one Pokémon in the party."""
    mon = SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4), species=134, dex=134, level=level, experience=experience,
                          egg=False, friendship=0, nick='VAPOREON')
    return SimpleNamespace(valid=True, started=True, map=map, map_name='Route 1', x=5, y=5, owned=frozenset({134}),
                           badges=badges, hall_of_fame_count=3, event_flags=flags, party=(mon,), stored=(),
                           in_battle=in_battle, enemy_species=130, enemy_level=50, all_fainted=fainted)


def replay(**policy):
    """A replay run as Gen2Watch and the gate read it. Map 9 is in the League."""
    data = SimpleNamespace(species={134: {'name': 'Vaporeon'}}, events={}, maps=None)
    policy = SimpleNamespace(collection={}, demand={}, goal=None, **policy)
    return SimpleNamespace(generation=2, frame=0, data=data, policy=policy, waiting=lambda snapshot: False,
                           history={'maps': [1, 9], 'owned': [134], 'badges': 0x00FF, 'league': 3})


def test_a_flag_set_while_another_clears_is_credit(tmp_path):
    """Test 1: the number of flags set holds, so live, the gate and quiet_unclimbed gave no credit."""
    swap = reading(flags=b'\x02')
    supervisor, quiet, watch = Supervisor(), Quiet(2), Gen2Watch(replay())
    supervisor.progressed(reading(), 1, 3)
    quiet.durable(reading())
    watch.observe(reading())
    assert supervisor.progressed(swap, 1, 3)
    assert quiet.durable(swap)
    assert watch.observe(swap)[1]
    # Live writes the flag's net row as it credits it, under the running goal, scored by the flags ever set.
    with closing(Store(tmp_path)) as store:
        store.clock = lambda: 42
        store.goal_watch = progress_events.GoalWatch()
        store.goal_watch.observe(store, 'funds_will', 'UPKEEP')
        live = Supervisor(store)
        for flags in (b'\x01', b'\x02', b'\x01'):
            live.progressed(reading(flags=flags), 1, 3)
        found = store.db.execute("SELECT goal, tier, score FROM progress_events WHERE kind = 'event'").fetchall()
        assert [tuple(row) for row in found] == [('funds_will', 'UPKEEP', 2)]


# What main's Supervisor and progress ledger (8b37ab43) kept for a run with 9 badges, 2 owned, 4 areas,
# 1,700 experience and 2 League wins, one Pokémon at level 61, an egg 9 cycles from hatching and 6 Pokémon
# held, recorded by running main's code. The bests were one list under BEST_KEY, and the levels and the
# most held lived in the progress ledger's own key.
MAIN_STORE = {
    'supervisor-best-v1': {'score': [9, 2, 2, 4, 1700, 2], 'trained': {'1/1,2,3,4/134': 1700, '1/5,6,7,8/175': 0},
                           'eggs': {'1/5,6,7,8/175': 9}},
    'progress-ledger-v1': {'acted': {}, 'activity': 72000, 'after': 0, 'began': 'badges', 'due': 504000, 'held': 6,
                           'hidden': {}, 'last': None, 'levels': {'1/1,2,3,4/133': 61}, 'rows': [], 'rung': 0,
                           'since': 72000},
}


def egg(cycles, trainer=1):
    return SimpleNamespace(trainer_id=trainer, dvs=(5, 6, 7, 8), species=175, dex=175, level=5, experience=0, egg=True,
                           friendship=cycles, nick='egg')


def test_a_store_main_wrote_keeps_every_best(tmp_path):
    """A worker that starts on this code reads main's store as the bests it holds, not as a first run, so a
    reload back to them earns nothing. It writes them in the new shape at once, after which the progress ledger
    drops the levels and the most held from its own key at its next save."""
    with closing(Store(tmp_path)) as store:
        for key, value in MAIN_STORE.items():
            store.set(key, value)
        store.clock = lambda: 100000
        live = Supervisor(store)
        kept = live.achievements
        assert kept.bests == {'badges': 9, 'owned': 2, 'areas': 4, 'experience': 1700, 'wins': 2}
        assert kept.trained == MAIN_STORE['supervisor-best-v1']['trained']
        assert kept.eggs == {'1/5,6,7,8/175': 9}
        assert (kept.levels, kept.held) == ({'1/1,2,3,4/133': 61}, 6)
        assert store.get(BEST_KEY) == {'bests': kept.bests, 'trained': kept.trained, 'eggs': kept.eggs,
                                       'levels': kept.levels, 'held': 6, 'copies': []}

        def look(level, experience, badges, cycles, areas, wins, held):
            snapshot = reading(level=level, experience=experience, badges=badges)
            snapshot.party = (*snapshot.party, egg(cycles))
            snapshot.owned = frozenset({1, 134})
            return live.progressed(snapshot, areas, wins, held)

        # The first reading is an older save, and playing back to main's bests earns nothing. The held count's
        # rise over the last reading is activity, which ends no quiet stretch and leaves the ladder alone.
        assert look(60, 1000, 0x00FF, 10, 3, 1, 4) == []
        assert look(61, 1700, 0x01FF, 9, 4, 2, 6) == ['rise']
        assert look(62, 1800, 0x03FF, 8, 5, 3, 7) == ['badges', 'areas', 'experience', 'wins', 'trained', 'egg',
                                                       'level', 'held', 'rise']


def test_a_busy_migration_keeps_mains_levels_and_held_through_a_ledger_save(tmp_path):
    """A busy database failed the write of main's bests in the new shape and its first retry, and the progress
    ledger's next save then dropped the levels and the most held from its own key, their only copy on disk. A
    worker that ended before Achievements tried again lost them. The ledger keeps them until the Achievements
    record that holds them is committed, and drops them at its first save after that."""
    with closing(Store(tmp_path)) as store:
        for key, value in MAIN_STORE.items():
            store.set(key, value)
        clock = [100000]
        store.clock = lambda: clock[0]
        with held(store):
            live = Supervisor(store)
            live.achievements.flush()
        assert live.achievements.dirty
        live.ledger.durable('badges')
        assert not live.ledger.dirty
        restarted = Supervisor(store).achievements
        assert (restarted.levels, restarted.held) == ({'1/1,2,3,4/133': 61}, 6)
        clock[0] += MINUTE
        live.ledger.durable('owned')
        assert not live.ledger.dirty and not {'levels', 'held'} & set(store.get(LEDGER_KEY))


def test_a_first_reading_past_mains_level_and_held_counts_once_at_deploy(tmp_path):
    """Main kept the levels and the most held in its shadow ledger, saved at most once a game minute
    (ledger.ProgressLedger.look), so a deploy can restore a game a level or a catch past them. The first reading
    counts that once, and the level starts the ladder again. The alert clock is new at a deploy anyway
    (stalls.StallWatch), and the second reading counts nothing."""
    with closing(Store(tmp_path)) as store:
        for key, value in MAIN_STORE.items():
            store.set(key, value)
        store.clock = lambda: 100000
        live = Supervisor(store)
        live.reloads = 3

        def look():
            snapshot = reading(level=62, experience=1000, badges=0x00FF)
            snapshot.owned = frozenset({1, 134})
            return live.progressed(snapshot, 3, 1, 7)

        assert look() == ['level', 'held'] and live.reloads == 0
        live.reloads = 3
        assert look() == [] and live.reloads == 3
        assert Supervisor(store).progressed(reading(level=62, experience=1000, badges=0x00FF), 3, 1, 7) == []


def mon(trainer, level=20, experience=8000):
    return SimpleNamespace(trainer_id=trainer, dvs=(1, 2, 3, 4), species=19, dex=19, level=level, experience=experience,
                           egg=False, friendship=0)


def test_a_trainee_that_left_the_party_keeps_its_best_level_for_a_reload():
    """Each table forgot the Pokémon it first saw, so the trainee held longest went first once it left the party,
    and one new Pokémon was enough with 64 on record (ledger.KEEP_MONS). A reload to the autosave from before its
    last level, at most 20 autosaves of 300 game seconds back (config.py), then counted that level again."""
    kept = Achievements()

    def look(*party):
        snapshot = reading()
        snapshot.party = party
        return kept.observe(snapshot, 1, 3)

    look(mon(1, 50, 100000))
    for trainer in range(2, 65):
        look(mon(1, 50, 100000), mon(trainer))
    assert look(mon(1, 51, 110000)) == ['experience', 'trained', 'level']
    look(mon(65))                                # the trainee goes to the box and a new Pokémon comes out
    kept.restored()                              # a reload to the autosave from before the level
    assert look(mon(1, 50, 100000)) == []
    assert look(mon(1, 51, 110000)) == []


def test_each_table_forgets_the_pokemon_seen_longest_ago():
    """A reading that changed nothing left its party where the tables last put it, so a trainee seen at its
    unchanged level went first when one new Pokémon came out after it, and a reload then counted its level again.
    A copy presented again (credit) goes last too, though it earns nothing."""
    kept = Achievements()

    def look(*party):
        snapshot = reading()
        snapshot.party = party
        return kept.observe(snapshot, 1, 3)

    look(mon(1, 50, 100000))
    assert look(mon(1, 51, 110000)) == ['experience', 'trained', 'level']
    for trainer in range(2, 65):
        look(mon(trainer))
    assert look(mon(1, 51, 110000)) == []        # the trainee comes out again, at its level
    look(mon(65))                                # it goes back and a new Pokémon comes out
    kept.restored()                              # a reload to the autosave from before the level
    assert look(mon(1, 50, 100000)) == []
    assert look(mon(1, 51, 110000)) == []

    kept = Achievements()                        # the eggs, with a new egg for each of the others
    look(egg(10))
    assert look(egg(9)) == ['egg']
    for trainer in range(2, 65):
        look(egg(20, trainer))
    assert look(egg(9)) == []                    # the egg comes out again, its cycles unchanged
    look(egg(20, 65))                            # it goes back and a new egg comes out
    kept.restored()                              # a reload to the autosave from before its last cycle
    assert look(egg(10)) == []
    assert look(egg(9)) == []

    copies = Achievements()
    first = SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4), species=19)
    assert copies.credit([first]) == [first]
    copies.credit([SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4), species=species) for species in range(100, 163)])
    assert copies.credit([first]) == []          # the same catch again after a reload
    copies.credit([SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4), species=200)])
    assert copies.credit([first]) == []


@pytest.fixture
def scores(monkeypatch):
    """The readings ``Achievements`` scored in full."""
    ran, score = [], Achievements._score
    monkeypatch.setattr(Achievements, '_score', lambda self, snapshot, *args: ran.append(snapshot) or score(
        self, snapshot, *args))
    return ran


def gen1_reading(**changes):
    """A Gen I reading: ``reading`` with boxes and a Day Care."""
    snapshot = reading()
    snapshot.stored_details, snapshot.daycare, snapshot.frame = (mon(7),), None, 0
    vars(snapshot).update(changes)
    return snapshot


def test_a_reading_like_the_one_before_is_not_scored_again(scores):
    kept = Achievements()
    for frame in (0, 30, 60):
        assert kept.observe(gen1_reading(frame=frame), 1, 3, 6) == []
    assert len(scores) == 1
    assert kept.last_frame == 60                 # the gap to the next reading counts from the last one, scored or not


@pytest.mark.parametrize('change', [
    dict(badges=0x01FF), dict(owned=frozenset({1, 134})), dict(event_flags=b'\x03'), dict(party=(mon(1, 21),)),
    dict(stored_details=()), dict(daycare=mon(8))], ids=lambda change: next(iter(change)))
def test_a_reading_with_another_part_is_scored(scores, change):
    kept = Achievements()
    kept.observe(gen1_reading(), 1, 3, 6)
    kept.observe(gen1_reading(**change), 1, 3, 6)
    assert len(scores) == 2


@pytest.mark.parametrize('counts, reasons', [((2, 3, 6), ['areas']), ((1, 4, 6), ['wins']),
                                             ((1, 3, 7), ['held', 'rise'])])
def test_a_reading_with_another_count_is_scored(scores, counts, reasons):
    kept = Achievements()
    kept.observe(gen1_reading(), 1, 3, 6)
    assert kept.observe(gen1_reading(), *counts) == reasons


@pytest.mark.parametrize('stretch', ['a reload', 'a long invalid stretch'])
def test_the_count_held_starts_again_on_an_unchanged_reading(stretch):
    """The held count is forgotten, and the same reading must set it again, or the next rise earns nothing."""
    kept = Achievements()
    kept.observe(gen1_reading(), 1, 3, 9)
    for frame in (30, 60):
        kept.observe(gen1_reading(frame=frame), 1, 3, 6)
    if stretch == 'a reload':
        kept.restored()
    else:
        kept.observe(gen1_reading(frame=600, valid=False), 1, 3, 6)
    assert kept.observe(gen1_reading(frame=630), 1, 3, 6) == []
    assert kept.observe(gen1_reading(frame=660), 1, 3, 7) == ['rise']


def test_a_changed_number_of_copies_still_settles_on_unchanged_readings():
    """The number of copies held takes effect only once it lasted, so readings are scored until then."""
    kept, twins = Achievements(), (mon(1, 20, 8000), mon(1, 30, 27000))
    kept.observe(gen1_reading(party=twins), 1, 3)
    for frame in range(30, 211, 30):
        kept.observe(gen1_reading(party=twins[:1], frame=frame), 1, 3)
    assert not kept.pending and list(kept.levels.values()) == [20]


def test_an_unchanged_reading_keeps_what_a_busy_database_refused(tmp_path):
    with closing(Store(tmp_path)) as store:
        kept = Achievements(store)
        kept.observe(gen1_reading(), 1, 3)
        with held(store):
            kept.credit([mon(5)])
            assert kept.dirty
        kept.observe(gen1_reading(frame=30), 1, 3)
        assert not kept.dirty and store.get(BEST_KEY)['copies'] == list(kept.copies)


def test_an_unchanged_reading_reads_the_flags_a_busy_database_refused(tmp_path, monkeypatch):
    with closing(Store(tmp_path)) as store:
        kept, stored = Achievements(store), progress_events.stored_flags

        def busy(store):
            error = sqlite3.OperationalError('database is locked')
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise error

        monkeypatch.setattr(progress_events, 'stored_flags', busy)
        kept.observe(gen1_reading(), 1, 3)
        assert not kept.flags
        monkeypatch.setattr(progress_events, 'stored_flags', stored)
        kept.observe(gen1_reading(frame=30), 1, 3)
        assert kept.flags == b'\x01'


def test_a_copy_is_its_trainer_dvs_and_species():
    """A Pikachu evolved for a linked adventure, then evolved again after a reload to before its last level, is the
    same copy at another level. Another catch with all four DVs the same counts nothing either, the price of that."""
    copies = Achievements()
    raichu = SimpleNamespace(trainer_id=1, dvs=(9, 8, 7, 6), species=26, level=31)
    assert copies.credit([raichu]) == [raichu]
    assert copies.credit([SimpleNamespace(trainer_id=1, dvs=(9, 8, 7, 6), species=26, level=30)]) == []
    assert copies.credit([SimpleNamespace(trainer_id=1, dvs=(9, 8, 7, 5), species=26, level=30)]) != []


def test_copies_given_once_through_are_credited_and_kept():
    """credit read its Pokémon twice, so a generator gave its keys and then no copy, and the table kept them as
    credited with nothing returned or saved."""
    store = Kv()
    copies = Achievements(store)
    copy = SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4), species=19)
    assert copies.credit(mon for mon in [copy]) == [copy] and store.saved
    assert copies.credit(iter([copy])) == []


def events(store):
    """The frame and score of each ``event`` net row, oldest first."""
    return [tuple(row) for row in store.db.execute("SELECT frame, score FROM progress_events WHERE kind = 'event' "
                                                   "ORDER BY id")]


def test_a_busy_flag_write_still_names_the_flag_on_its_reading(tmp_path):
    """flagged said no flag was new when the database refused the flag's write, so 'flags' never named the reading
    that set it, and the live stall clock fired on that reading. The flag counts on its reading, and the next one
    writes it with its event row, at the frame of the reading that set it."""
    with closing(Store(tmp_path)) as store:
        clock = [42]
        store.clock = lambda: clock[0]
        kept = Achievements(store)
        kept.observe(reading(), 1, 3)
        with held(store):
            assert kept.observe(reading(flags=b'\x03'), 1, 3) == ['flags']
        assert events(store) == []
        clock[0] = 50
        assert kept.observe(reading(flags=b'\x03'), 1, 3) == []
        assert events(store) == [(42, 2)] and progress_events.stored_flags(store) == b'\x03'


def test_a_busy_database_still_names_what_the_reading_achieved(tmp_path):
    """A busy database failed observe's save and the worker's pass, so the reading that earned a level named it a
    pass late. Every reason comes from memory on its reading, and the next reading keeps the bests, the flags and
    the flag's event row together."""
    with closing(Store(tmp_path)) as store:
        store.clock = lambda: 42
        kept = Achievements(store)
        kept.observe(reading(), 1, 3, held=6)
        gain = reading(level=61, experience=1100, flags=b'\x03')
        with held(store):
            assert kept.observe(gain, 1, 3, held=7) == ['flags', 'experience', 'trained', 'level', 'held', 'rise']
        assert Achievements(store).levels != kept.levels and events(store) == []
        assert kept.observe(gain, 1, 3, held=7) == []
        assert Achievements(store).levels == kept.levels and events(store) == [(42, 2)]


def test_a_busy_database_still_credits_the_copy_once(tmp_path):
    """A busy database failed credit's save and the worker's pass, so the copy counted a pass late. It counts on
    the look that found it, and the next look keeps it."""
    with closing(Store(tmp_path)) as store:
        copies = Achievements(store)
        copy = SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4), species=19)
        with held(store):
            assert copies.credit([copy]) == [copy]
        assert not Achievements(store).copies
        assert copies.credit([copy]) == [] and list(Achievements(store).copies) == list(copies.copies)


def test_a_busy_ladder_save_costs_no_reason(tmp_path):
    """progressed kept a ladder the database refused before it read the next reading, so a second busy look
    failed its pass and that reading's reasons came a pass late. The ladder is kept after the reading, and a busy
    save waits for the next look."""
    with closing(Store(tmp_path)) as store:
        store.clock = lambda: 42
        store.set(LADDER_KEY, {'reloads': 2, 'exhausted': False})
        supervisor = Supervisor(store)
        supervisor.progressed(reading(), 1, 3)
        with held(store):
            assert supervisor.progressed(reading(level=61, experience=1100), 1, 3) == ['experience', 'trained', 'level']
            assert supervisor.progressed(reading(level=62, experience=1200), 1, 3) == ['experience', 'trained', 'level']
        assert supervisor.reloads == 0 and Supervisor(store).reloads == 2
        assert supervisor.progressed(reading(level=62, experience=1200), 1, 3) == []
        assert Supervisor(store).reloads == 0


def test_a_worker_restart_earns_the_quiet_stretch_nothing_the_store_kept(tmp_path):
    """A worker's quiet stretch ends on what its Supervisor credits, from the bests and flags the store keeps.
    The counters a worker restart builds judged each reading themselves before, from bests set at the
    restart's first reading, so playing back to the kept badge, flag and level ended the stretch."""
    best = dict(level=61, experience=1500, flags=b'\x03', badges=0x01FF)
    with closing(Store(tmp_path)) as store:
        clock = SimpleNamespace(frames=0)
        store.clock = lambda: clock.frames

        def worker():
            return SimpleNamespace(supervisor=Supervisor(store), invariants=Invariants(2, supervised=True),
                                   play_clock=clock)

        def since(host, minute, snapshot):
            # As a worker reads: the Supervisor at each observation, then the counters at the decision.
            clock.frames = minute * MINUTE
            invariants.achieved(host, host.supervisor.progressed(snapshot, 1, 3))
            host.invariants.quiet.look(snapshot, True, clock.frames)
            return host.invariants.quiet.since // MINUTE

        host = worker()
        assert since(host, 0, reading()) == 0
        assert since(host, 10, reading(**best)) == 10
        host = worker()
        assert since(host, 20, reading()) == 20
        assert since(host, 30, reading(**best)) == 20
        assert since(host, 40, reading(**dict(best, level=62))) == 40


def test_every_watch_credits_the_same_readings(tmp_path):
    """Test 5: one sequence through live, the gate, quiet_unclimbed and the progress ledger. Its reloads are plain
    readings, so each caller's own reload, through the code it runs, is test_credit_every_caller."""
    best = dict(badges=0x01FF, flags=b'\x02')
    sequence = [
        reading(),                                        # 1 the first reading only sets the bests
        reading(badges=0x01FF),                           # 2 a badge
        reading(**best),                                  # 3 a flag set as another clears
        reading(**best, experience=1500),                 # 4 experience, which is activity
        reading(),                                        # 5 a reload back to the first reading
        reading(**best, experience=1500),                 # 6 back to the bests, not past them
        reading(**best, experience=1600),                 # 7 past the best experience
        reading(**best, experience=1700, level=61),       # 8 past the best level
        reading(),                                        # 9 a reload back again
        reading(**best, experience=1700, level=61),       # 10 the level again, not past it
    ]
    with closing(Store(tmp_path)) as store:
        clock = SimpleNamespace(frame=0)
        store.clock = lambda: clock.frame
        live, quiet, watch = Supervisor(store), Quiet(2), Gen2Watch(replay())
        credited, earned, durable, stretches = [], [], [], []
        for step, snapshot in enumerate(sequence, 1):
            clock.frame = step * MINUTE
            if live.progressed(snapshot, 1, 3):
                credited.append(step)
            if watch.observe(snapshot)[1]:
                earned.append(step)
            if quiet.durable(snapshot):
                durable.append(step)
            if step > 1 and live.ledger.since == clock.frame:
                stretches.append(step)
    assert credited == earned == [2, 3, 4, 7, 8]
    assert durable == stretches == [2, 3, 8]
