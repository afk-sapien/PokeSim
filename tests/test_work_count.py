"""The count of work done and repeated that the ladder gate holds to its limits."""
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from pokesim import goal_time, legendary_returns, statistics
from pokesim.gen2 import statistics as gen2_statistics, steps
from pokesim.replay.work_count import PIECES, WorkCount, compare

LIMITS = Path(__file__).resolve().parents[1] / 'tools' / 'ladder' / 'work-limits.json'


@dataclass
class Moment:
    frame: int
    playtime: tuple
    money: int


def counter():
    return WorkCount({threading.current_thread().name})


def test_a_piece_is_the_same_only_when_it_repeats_the_last_one_of_its_kind():
    work = counter()
    for value, kind in ((1, 'hunt'), (2, 'trade'), (1, 'hunt'), (2, 'trade'), (3, 'hunt'), (1, 'hunt')):
        work.add('goal_drafts', value, kind)
    assert work.counts['goal_drafts'] == {'count': 6, 'same': 2}


def test_a_moment_that_differs_in_its_clock_alone_is_the_same():
    work = counter()
    for moment in (Moment(1, (0, 1), 500), Moment(2, (0, 2), 500), Moment(3, (0, 3), 501)):
        work.add('memory_decodes', moment)
    assert work.counts['memory_decodes'] == {'count': 3, 'same': 1}


def test_an_object_without_its_own_text_compares_without_its_address():
    work = counter()
    kept = [object(), object()]
    for value in kept:
        work.add('goal_drafts', value)
    assert work.counts['goal_drafts'] == {'count': 2, 'same': 1}


def test_an_address_in_capitals_is_left_out_too():
    """Windows writes an address in capitals."""
    class Kept:
        def __init__(self, address):
            self.address = address

        def __repr__(self):
            return f'<Kept object at {self.address}>'
    work = counter()
    for address in ('0x000001F2AB3C4D50', '0x000001F2AB3C4E90'):
        work.add('goal_drafts', Kept(address))
    assert work.counts['goal_drafts'] == {'count': 2, 'same': 1}


def test_work_on_another_thread_does_not_count():
    work = WorkCount({'emulator'})
    work.add('goal_drafts', 1)
    assert work.counts['goal_drafts'] == {'count': 0, 'same': 0}


def test_a_commit_counts_when_it_wrote_and_is_the_same_with_the_same_values():
    work, db = counter(), sqlite3.connect(':memory:')
    db.execute('create table kv (k, v)')
    db.commit()
    work.watch(db)
    for value in (1, 1, 2):
        with db:
            db.execute('insert into kv values (?, ?)', ('clock', value))
            db.execute('select * from kv').fetchall()
    db.commit()
    assert work.counts['database_commits'] == {'count': 3, 'same': 1}


def test_a_stored_value_counts_when_it_is_parsed_and_not_when_it_is_kept(tmp_path, monkeypatch):
    from pokesim import store as stores
    monkeypatch.setattr(stores, '_parse', stores._parse)
    work, store = counter(), stores.Store(tmp_path)
    store.set('trade_hold', True)
    work._stored_values()
    for _ in range(3):
        assert store.read('trade_hold') is True
    assert work.counts['store_parses'] == {'count': 1, 'same': 0}
    assert store.get('trade_hold') is True
    assert work.counts['store_parses'] == {'count': 2, 'same': 1}
    store.close()


def test_a_part_of_a_snapshot_counts_when_it_is_built_and_not_when_it_is_kept(monkeypatch):
    from pokecore import regions
    monkeypatch.setattr(regions, '_build', regions._build)
    monkeypatch.setattr(regions, '_regions', {})
    work = counter()
    work._snapshot_parts()
    for raw in (b'\x01', b'\x01', b'\x02', b'\x03'):
        assert regions.region('bag', raw, None, lambda: raw[0] > 2) is (raw[0] > 2)
    regions.region('party', b'\x01', None, lambda: False)
    assert work.counts['snapshot_parts'] == {'count': 4, 'same': 1}


def test_a_rating_counts_the_call_and_each_group_it_rates(monkeypatch):
    from pokesim import pcvalue
    monkeypatch.setattr(pcvalue, '_rate', pcvalue._rate)
    work, inputs = counter(), pcvalue.Inputs()
    work._ratings()
    held = [pcvalue.Entry((1, place), (dex, 0), 'copy', 5) for place, dex in enumerate((19, 19, 74))]
    first = pcvalue.rate(held, inputs)
    assert work.counts['pc_rating_calls'] == {'count': 1, 'same': 0}
    assert work.counts['pc_ratings'] == {'count': 2, 'same': 0}
    # One more copy of the second species leaves the first as it was, so only its own group is rated.
    more = [*held, pcvalue.Entry((1, 3), (74, 0), 'copy', 9)]
    pcvalue.rate(more, inputs, first)
    assert work.counts['pc_rating_calls'] == {'count': 2, 'same': 0}
    assert work.counts['pc_ratings'] == {'count': 3, 'same': 0}
    pcvalue.rate(more, inputs)
    assert work.counts['pc_ratings'] == {'count': 5, 'same': 2}


def test_a_wrapped_static_method_still_takes_no_instance():
    class Rater:
        @staticmethod
        def rate(value):
            return value * 2
    work = counter()
    work._method(Rater, 'rate', lambda answer, value: work.add('pc_ratings', answer))
    assert Rater().rate(2) == 4 and Rater.rate(2) == 4
    assert work.counts['pc_ratings'] == {'count': 2, 'same': 1}


def test_a_function_imported_by_name_counts_where_it_was_imported(monkeypatch):
    import sys

    def decode():
        return 7
    home, user = SimpleNamespace(__name__='pokesim.home', decode=decode), SimpleNamespace(__name__='pokesim.user', decode=decode)
    monkeypatch.setitem(sys.modules, 'pokesim.home', home)
    monkeypatch.setitem(sys.modules, 'pokesim.user', user)
    work = counter()
    work._function(home, 'decode', lambda answer: work.add('memory_decodes', answer))
    assert user.decode() == 7
    assert work.counts['memory_decodes'] == {'count': 1, 'same': 0}


@pytest.mark.parametrize('tracker', (legendary_returns.StepTracker, steps.StepTracker))
@pytest.mark.parametrize('module', (statistics, gen2_statistics))
def test_timed_writes_follow_the_frames_played_and_not_the_time_passed(monkeypatch, tracker, module):
    for timed in (goal_time, module):
        monkeypatch.setattr(timed, 'time', timed.time)
    monkeypatch.setattr(tracker.__init__, '__defaults__', tracker.__init__.__defaults__)
    work, writes = counter(), []
    work._time_writes(tracker, goal_time, module)
    passed = iter(range(0, 10**9, 1000))
    monkeypatch.setattr(time, 'time', lambda: next(passed))
    monkeypatch.setattr(time, 'monotonic', lambda: next(passed))
    store = SimpleNamespace(get=lambda key: None, set=lambda key, value: writes.append(key))
    walked, goals = tracker(store, None), goal_time.GoalTime(store)
    writes.clear()
    walked.last_flush = goals.last_flush = work.seconds()
    for frame in range(0, 2 * 3600 + 1, 30):
        work.frames = lambda: frame
        walked.flush()
        goals.observe(None, {}, frame)
    assert (writes.count(legendary_returns.STEPS), writes.count(goal_time.KEY)) == (4, 2)
    assert module.time.time() == work.seconds()


def test_a_count_fails_only_past_the_margin_over_its_limit():
    limits = {'database_commits': {'count': 1000, 'same': 100}, 'pc_ratings': {'count': 100, 'same': 0}}
    assert compare(limits, dict(limits, database_commits={'count': 1030, 'same': 103}), 'red') == ([], [
        'red work: database_commits done 1030 times, within 3% of its limit of 1000',
        'red work: database_commits repeated with nothing new 103 times, within 3% of its limit of 100'])
    assert compare(limits, dict(limits, database_commits={'count': 1031, 'same': 104}), 'red') == ([
        'red work: database_commits done 1031 times, more than 3% over its limit of 1000',
        'red work: database_commits repeated with nothing new 104 times, more than 3% over its limit of 100'], [])


def test_a_counter_that_lost_its_work_fails_on_every_tracked_limit():
    for game, limits in json.loads(LIMITS.read_text(encoding='utf-8'))['games'].items():
        failed, _ = compare(limits, {piece: {'count': 0, 'same': 0} for piece in PIECES}, game)
        assert [line.split()[2] for line in failed] == sorted(
            piece for piece in PIECES if limits[piece]['count'])


def test_a_count_below_half_its_limit_fails_and_fewer_repeats_never_do():
    limits = {'goal_drafts': {'count': 101, 'same': 90}}
    assert compare(limits, {'goal_drafts': {'count': 50, 'same': 40}}, 'red')[0] == [
        'red work: goal_drafts done 50 times, below half its limit of 101. Either the counter lost the work '
        'or this pull request must lower the limit']
    failed, lower = compare(limits, {'goal_drafts': {'count': 51, 'same': 0}}, 'red')
    assert failed == [] and lower == [
        'red work: goal_drafts done 51 times, so lower its limit of 101',
        'red work: goal_drafts repeated with nothing new 0 times, so lower its limit of 90']


def test_the_tracked_limits_name_every_piece_on_the_three_deep_saves():
    games = json.loads(LIMITS.read_text(encoding='utf-8'))['games']
    assert set(games) == {game + hour for game in ('red', 'gold', 'crystal') for hour in ('', '-first')} | {'crystal-linked'}
    assert all(set(pieces) == set(PIECES) for pieces in games.values())
