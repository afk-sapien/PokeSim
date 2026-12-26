"""The repeat count in pokesim/invariants.py (pick_repeat, docs/design/finished-adventures.md section 2.f):
picks of one project key since the last progress, from progress rows, in a live worker and over a store."""
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from pokesim import progress_events
from pokesim.invariants import (PURSE, PURSE_CAP, REPEAT_LIMIT, Invariants, Repeats, count, progressed,
                                stored_repeats)
from pokesim.store import Store

REMATCH, MARATHON, TRAIN = '3:rematch:LORELEIS_ROOM', '6:marathon:route', '2:train:CHANSEY'
LEAD = SimpleNamespace(species=113, nick='CHANSEY', trainer_id=100, dvs=(1, 2, 3, 4))


def feed(repeats, *rows):
    """Give ``repeats`` each row as (kind, goal, net, identity, score), numbered after the rows it has."""
    for kind, goal, net, identity, score in rows:
        repeats.row = getattr(repeats, 'row', 0) + 1
        repeats.take(repeats.row, kind, goal, net, 113, identity, score)


def goal(key):
    return 'goal', key, 0, None, None


def test_picks_of_one_key_count_through_other_picks_and_laps_until_progress():
    repeats = Repeats()
    feed(repeats, goal(REMATCH), goal(MARATHON), ('league', REMATCH, 1, None, None),
         ('checkpoint', MARATHON, 1, None, 1), goal(REMATCH), goal(REMATCH))
    assert repeats.picks[REMATCH] == 3 and repeats.worst == [3, 'rematch']
    feed(repeats, ('dex', TRAIN, 1, None, None), goal(REMATCH))
    # A dex row starts every count again, and the worst so far stays.
    assert repeats.picks[REMATCH] == 1 and repeats.picks[MARATHON] == 0 and repeats.worst == [3, 'rematch']


def test_a_level_past_its_pokemons_best_is_progress_and_one_at_or_under_it_is_not():
    seeded = []
    repeats = Repeats(seed=lambda species, identity, before: seeded.append(before) or 40)
    feed(repeats, goal(REMATCH), ('level', REMATCH, 0, 'a', 40), goal(REMATCH), ('level', REMATCH, 0, 'a', 39),
         goal(REMATCH))
    # The best comes from the store once, bounded by the first row of that Pokémon the count reads.
    assert repeats.picks[REMATCH] == 3 and seeded == [2]
    feed(repeats, ('level', REMATCH, 0, 'a', 41), goal(REMATCH))
    assert repeats.picks[REMATCH] == 1
    # A level row without an identity names no Pokémon, and one with no best before it is its first.
    feed(repeats, ('level', REMATCH, 0, None, 99), goal(REMATCH))
    assert repeats.picks[REMATCH] == 2
    assert progressed('level', 0, 'b', 5, None) and not progressed('level', 0, 'b', 5, 5)


def test_the_progress_definition():
    assert progressed('dex', 1) and progressed('improve', 1) and progressed('badge', 1) and progressed('area', 1)
    assert not progressed('league', 1) and not progressed('checkpoint', 1)
    assert not progressed('catch', 0) and not progressed('plan', 0) and not progressed('item', 0)
    assert progressed('item', 1)
    # The purse counts only while it rose from below the cap.
    assert progressed(PURSE, score=40000, best=10000)
    assert not progressed(PURSE, score=PURSE_CAP, best=PURSE_CAP)
    assert not progressed(PURSE, score=5000, best=10000) and not progressed(PURSE, score=5000, best=None)


def snapshot(money, valid=True):
    return SimpleNamespace(party=(LEAD,), in_battle=0, valid=valid, started=True, money=money)


def host(tmp_path, generation=1):
    store = Store(tmp_path)
    return SimpleNamespace(store=store, goal_watch=progress_events.GoalWatch(), policy=SimpleNamespace(),
                           play_clock=SimpleNamespace(frames=0), invariants=Invariants(generation))


def write(store, kind, goal, net=None, identity=None, score=None):
    with store.transaction() as db:
        progress_events.record(db, kind, frame=0, goal=goal, net=net, species=113, identity=identity,
                               score=score)


def decide(worker, key, money=PURSE_CAP, valid=True):
    """One decision of ``worker`` with ``key`` running: the count, then the goal watch, as Red's worker."""
    worker.play_clock.frames += 60
    count(worker, snapshot(money, valid))
    worker.goal_watch.observe(worker.store, key)


@pytest.mark.parametrize('generation', [1, 2])
def test_a_live_worker_counts_the_picks_its_goal_watch_writes(tmp_path, generation):
    worker = host(tmp_path, generation)
    # Rows from before the worker started only set the best levels.
    write(worker.store, 'goal', MARATHON)
    write(worker.store, 'level', REMATCH, identity='a', score=60)
    for key in [REMATCH, MARATHON] * 4:
        decide(worker, key)
    # A pick's goal row is written as it ends and read at the next decision, so the last is not counted yet.
    assert worker.invariants.repeats.picks == {REMATCH: 3, MARATHON: 3}
    # The level the Pokémon already had before the worker started is no progress.
    write(worker.store, 'level', REMATCH, identity='a', score=60)
    decide(worker, REMATCH)
    decide(worker, MARATHON)
    assert worker.invariants.repeats.picks == {REMATCH: 4, MARATHON: 4}
    write(worker.store, 'level', REMATCH, identity='a', score=61)
    decide(worker, REMATCH)
    decide(worker, MARATHON)
    assert worker.invariants.repeats.picks == {MARATHON: 1}
    report = worker.invariants.report()
    assert report['pick_repeat'] == [5, 'rematch'] and report['tripped'] == {}


def test_a_purse_that_rose_below_the_cap_during_a_pick_is_progress(tmp_path):
    worker = host(tmp_path)
    for key, money in ((REMATCH, 10000), (MARATHON, 10000), (REMATCH, 10000), (MARATHON, 40000)):
        decide(worker, key, money)
    decide(worker, REMATCH, 40000)
    # The rematch the purse rose in counts once, from the progress it made.
    assert worker.invariants.repeats.picks == {REMATCH: 1}
    # An untrusted read keeps the last purse, so a glitched value is no rise.
    decide(worker, MARATHON, 900000, valid=False)
    decide(worker, REMATCH, 40000)
    assert worker.invariants.repeats.picks == {REMATCH: 2, MARATHON: 1}


def past_the_limit(worker):
    for _ in range(REPEAT_LIMIT + 2):
        decide(worker, REMATCH)
        decide(worker, MARATHON)


def test_more_picks_than_the_limit_trip_pick_repeat_once(tmp_path):
    worker = host(tmp_path)
    past_the_limit(worker)
    report = worker.invariants.report()
    assert report['pick_repeat'] == [REPEAT_LIMIT + 1, 'rematch']
    assert list(report['tripped']) == ['pick_repeat']
    assert 'rematch project was picked 15 times' in report['tripped']['pick_repeat']
    assert worker.invariants.help(worker.play_clock.frames)['kind'] == 'pick_repeat'
    assert worker.invariants.reported() == {} and Invariants(1).reported() == {}


def test_a_won_league_lap_is_no_progress(tmp_path):
    # A finished adventure wins the League again and again (LAPS). Every rematch pick here wins it and writes its
    # league row with net 1, with the purse full, so the picks count on and trip past the limit.
    worker = host(tmp_path)
    for _ in range(REPEAT_LIMIT + 2):
        decide(worker, REMATCH)
        write(worker.store, 'league', REMATCH, net=1)
        decide(worker, MARATHON)
    report = worker.invariants.report()
    assert report['pick_repeat'] == [REPEAT_LIMIT + 1, 'rematch']
    assert list(report['tripped']) == ['pick_repeat']


def test_an_adventure_the_planner_finds_finished_is_reported_in_place_of_a_trip(tmp_path):
    worker = host(tmp_path)
    worker.policy = SimpleNamespace(collection=SimpleNamespace(finished=True))
    past_the_limit(worker)
    assert worker.invariants.tripped == {} and worker.invariants.help(worker.play_clock.frames) is None
    assert worker.invariants.reported() == {'finished': [REPEAT_LIMIT + 1, 'rematch']}


def test_a_last_draw_of_only_filler_is_reported_in_place_of_a_trip(tmp_path):
    # Every option the last draw offered was filler, the finished state seen from the draw, so the picks past
    # the limit are reported as only_filler and fail nothing.
    worker = host(tmp_path)
    worker.policy = SimpleNamespace(collection=SimpleNamespace(finished=False, only_filler=True))
    past_the_limit(worker)
    assert worker.invariants.tripped == {} and worker.invariants.help(worker.play_clock.frames) is None
    assert worker.invariants.reported() == {'only_filler': [REPEAT_LIMIT + 1, 'rematch']}


@pytest.fixture(params=['finished', 'only_filler'])
def excused(request, tmp_path):
    """A worker, and a call that picks the rematch and then the marathon ``times`` times, each pick from a
    draw that did or did not hold the excuse. Every pick lasts one decision, so the next draw has already
    changed the flags when a goal row is read, and the last call reads the last rematch's row."""
    worker = host(tmp_path)
    collection = SimpleNamespace(finished=False, only_filler=False)
    worker.policy = SimpleNamespace(collection=collection)

    def pick(times, rematch, marathon=True):
        for _ in range(times):
            setattr(collection, request.param, rematch)
            decide(worker, REMATCH)
            setattr(collection, request.param, marathon)
            decide(worker, MARATHON)
        decide(worker, MARATHON)

    return worker, pick, request.param


def test_picks_past_the_limit_do_not_trip_once_their_excuse_ends(excused):
    worker, pick, flag = excused
    pick(92, True)
    assert worker.invariants.reported() == {flag: [92, 'rematch']}
    # A peer's request, say, ends the finished state. The picks before it stay excused.
    pick(REPEAT_LIMIT, False)
    assert worker.invariants.tripped == {}
    pick(1, False)
    assert 'rematch project was picked 15 times' in worker.invariants.tripped['pick_repeat']
    # The full count keeps every pick, the excused ones too.
    assert worker.invariants.report()['pick_repeat'] == [92 + REPEAT_LIMIT + 1, 'rematch']


def test_excused_picks_below_the_limit_do_not_count_either(excused):
    worker, pick, _ = excused
    pick(10, True)
    pick(5, False, False)
    assert worker.invariants.repeats.since == [REPEAT_LIMIT + 1, 'rematch']
    assert worker.invariants.tripped == {}


def test_progress_clears_the_excused_and_the_unexcused_picks(excused):
    worker, pick, _ = excused
    pick(92, True)
    pick(REPEAT_LIMIT, False)
    write(worker.store, 'dex', MARATHON, net=1)
    pick(REPEAT_LIMIT, False)
    assert worker.invariants.tripped == {}
    # An old excused count hides no new picks.
    pick(1, False)
    assert 'rematch project was picked 15 times' in worker.invariants.tripped['pick_repeat']


def test_unexcused_picks_split_by_excused_draws_still_trip_at_the_limit(excused):
    worker, pick, _ = excused
    for _ in range(REPEAT_LIMIT):
        pick(1, False)
        pick(2, True)
    assert worker.invariants.tripped == {}
    # The draw after the 15th is excused, and that hides nothing.
    pick(1, False)
    assert 'rematch project was picked 15 times' in worker.invariants.tripped['pick_repeat']


@pytest.mark.parametrize('rematch', [True, False])
def test_two_projects_do_not_share_an_excuse(excused, rematch):
    worker, pick, _ = excused
    pick(REPEAT_LIMIT + 2, rematch, not rematch)
    named = 'marathon' if rematch else 'rematch'
    assert f'one {named} project was picked 15 times' in worker.invariants.tripped['pick_repeat']


def test_the_same_project_again_and_again_keeps_the_excuse_of_each_pick(excused):
    # A lap ends, no project runs for a decision, and the next draw starts the lap again.
    worker, _, flag = excused

    def laps(times, held):
        for _ in range(times):
            setattr(worker.policy.collection, flag, held)
            decide(worker, REMATCH)
            decide(worker, None)
        decide(worker, None)

    laps(92, True)
    assert worker.invariants.repeats.since == [92, 'rematch'] and worker.invariants.repeats.strikes == [0, None]
    laps(REPEAT_LIMIT, False)
    assert worker.invariants.tripped == {}
    laps(1, False)
    assert 'rematch project was picked 15 times' in worker.invariants.tripped['pick_repeat']


def test_a_project_key_that_never_changes_is_one_pick(excused):
    # The goal watch writes a goal row only as its key changes, so laps with nothing between are one row.
    worker, _, flag = excused
    for held in (True, False):
        setattr(worker.policy.collection, flag, held)
        for _ in range(92):
            decide(worker, REMATCH)
    decide(worker, MARATHON)
    decide(worker, MARATHON)
    assert worker.invariants.repeats.picks == {REMATCH: 1} and worker.invariants.repeats.strikes == [0, None]


@pytest.mark.parametrize('held', [True, False])
def test_a_pick_with_no_goal_row_lends_its_excuse_to_no_later_pick(excused, held):
    worker, pick, flag = excused
    collection = worker.policy.collection
    pick(1, True)
    setattr(collection, flag, held)
    decide(worker, REMATCH)
    decide(worker, MARATHON)
    # A reload rewinds the goal row before it is read, so the count never takes it.
    with worker.store.transaction() as db:
        db.execute('UPDATE progress_events SET rewound = 1 WHERE id = (SELECT MAX(id) FROM progress_events)')
    pick(REPEAT_LIMIT + 1, not held)
    strikes = worker.invariants.repeats.strikes
    if held:
        assert strikes == [REPEAT_LIMIT + 1, 'rematch'] and 'pick_repeat' in worker.invariants.tripped
    else:
        assert strikes[0] <= 1 and worker.invariants.tripped == {}
        assert worker.invariants.repeats.unexcused[REMATCH] == 0


def test_gen2_counts_pick_repeat_with_no_limit(tmp_path):
    worker = host(tmp_path, 2)
    past_the_limit(worker)
    assert worker.invariants.report()['pick_repeat'] == [REPEAT_LIMIT + 1, 'rematch']
    assert worker.invariants.tripped == {} and worker.invariants.reported() == {}


def test_a_pick_with_no_progress_is_dry_until_its_key_progresses():
    repeats = Repeats()
    repeats.now = 500
    feed(repeats, goal(REMATCH), ('league', REMATCH, 1, None, None), goal(MARATHON))
    # A lap is no progress, so the rematch is dry from the clock of its pick.
    assert repeats.dry == {REMATCH: 500, MARATHON: 500} and repeats.since == [1, 'rematch']
    # A progress row during a pick, read before its goal row, makes that pick not dry.
    repeats.now = 900
    feed(repeats, ('dex', REMATCH, 1, None, None), goal(REMATCH))
    assert repeats.dry == {MARATHON: 500} and repeats.since == [1, 'rematch']
    # A purse rise is read after the pick's goal row, so it takes back that pick's dry mark.
    repeats.paid(10000)
    feed(repeats, goal(MARATHON))
    repeats.paid(40000)
    assert repeats.dry == {} and repeats.since == [0, None]


def test_picks_since_a_pokemons_best_count_every_key():
    repeats = Repeats()
    feed(repeats, goal(REMATCH), goal(TRAIN), ('level', TRAIN, 0, 'a', 50), goal(MARATHON), goal(REMATCH))
    # A pick's rows come before its goal row, so the level came in the marathon's pick, one of the two since.
    assert repeats.since_best((113, 'a')) == 2
    # A Pokémon with no new best counts from when the count began.
    assert repeats.since_best((113, 'b')) == 4


def test_a_worker_without_a_goal_watch_counts_no_picks():
    worker = SimpleNamespace(policy=SimpleNamespace(), play_clock=SimpleNamespace(frames=60),
                             invariants=Invariants(1))
    count(worker, snapshot(10000))
    assert worker.invariants.report()['pick_repeat'] == [0, None]


def stored(tmp_path, rows):
    store = Store(tmp_path)
    with store.transaction() as db:
        for frame, kind, key, identity, score in rows:
            progress_events.record(db, kind, frame=frame, goal=key, species=113, identity=identity, score=score)
    return store


def test_a_store_counts_from_when_goal_rows_and_level_rows_are_both_written(tmp_path):
    rows = [(0, 'goal', REMATCH, None, None)] * 20  # before the level writer, so a writer gap
    rows += [(100, 'level', REMATCH, 'a', 50), (110, 'goal', REMATCH, None, None),
             (120, 'level', REMATCH, 'a', 50), (130, 'goal', REMATCH, None, None),
             (140, 'goal', MARATHON, None, None), (150, 'checkpoint', MARATHON, None, 1),
             (160, 'goal', REMATCH, None, None)]
    store = stored(tmp_path, rows)
    with store.reading() as db:
        # The level row at the start sets the best, so the second at 50 is no progress.
        assert stored_repeats(db) == [3, 'rematch']


def test_a_store_with_no_rows_counts_nothing(tmp_path):
    store = Store(tmp_path)
    with store.reading() as db:
        assert stored_repeats(db) == [0, None]


# The most picks of one key since the last progress on each deep fixture's store, as the probe measured
# them for docs/design/finished-adventures.md: Red's 081d1d is the class, the others are healthy.
FIXTURES = {'red-deep': [1313, 'rematch'], 'blue-deep': [5, 'rematch'], 'yellow-deep': [7, 'rematch'],
            'gold-deep': [1, 'train'], 'silver-deep': [7, 'train'], 'crystal-deep': [1, 'train']}


@pytest.mark.parametrize('name', list(FIXTURES))
def test_the_repeat_class_shows_on_the_red_fixture_and_on_no_other(name):
    fixture = Path(os.environ.get('DATA_DIR', '')) / 'speed-fixtures' / name
    if not (fixture / 'fixture.json').exists():
        pytest.skip(f'no {name} fixture in the private data folder')
    db = sqlite3.connect(f'file:{fixture / "adventure" / "pokesim.sqlite"}?mode=ro', uri=True)
    try:
        worst = stored_repeats(db)
    finally:
        db.close()
    assert worst == FIXTURES[name]
    assert (worst[0] > REPEAT_LIMIT) == (name == 'red-deep')
