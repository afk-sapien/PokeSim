"""Slice R2 of docs/design/adventure-state-store.md: the trackers keep no SQL of their own.

The catch, shiny, statistics, tally and record trackers of both generations decide what to count.
They pass the handle ``Store.transaction()`` or ``Store.reading()`` yields to pokesim/state/kv.py
and pokesim/state/tracking.py, which hold every statement.
"""
import ast
from contextlib import closing
from pathlib import Path

import pytest

from pokesim.state import kv, tracking
from pokesim.store import Store

PACKAGE = Path(__file__).resolve().parents[1] / 'pokesim'
TRACKERS = ('shiny.py', 'catches.py', 'statistics.py', 'milestones.py', 'adventure_counters.py',
            'catch_rates.py', 'adventure_records.py', 'money_flow.py', 'gen2/tracking.py', 'gen2/statistics.py')
# A tracker that reaches past pokesim.state names one of these.
RAW = {'execute', 'executemany', 'executescript', 'db', 'lock', 'connect'}


@pytest.mark.parametrize('name', TRACKERS)
def test_a_tracker_reaches_the_database_only_through_pokesim_state(name):
    tree = ast.parse((PACKAGE / name).read_text(encoding='utf-8'))
    raw = [f'{name}:{node.lineno} .{node.attr}' for node in ast.walk(tree)
           if isinstance(node, ast.Attribute) and node.attr in RAW]
    raw += [f'{name}:{node.lineno} import sqlite3' for node in ast.walk(tree)
            if isinstance(node, ast.Import) and any(alias.name == 'sqlite3' for alias in node.names)]
    assert raw == [], 'Put the statement in pokesim/state/tracking.py, or use pokesim/state/kv.py for a kv value.'


@pytest.fixture
def store(tmp_path):
    with closing(Store(tmp_path)) as store:
        yield store


def test_the_kv_helpers_add_only_once_and_put_over(store):
    with store.transaction() as db:
        assert kv.get(db, 'r2-probe', 'none') == 'none' and not kv.exists(db, 'r2-probe')
        kv.add(db, 'r2-probe', {'n': 1})
        kv.add(db, 'r2-probe', {'n': 2})
        assert kv.get(db, 'r2-probe') == {'n': 1}
        kv.put(db, 'r2-probe', {'n': 3})
        kv.update(db, 'r2-probe', {'n': 4})
        kv.update(db, 'r2-absent', {'n': 5})
    assert store.get('r2-probe') == {'n': 4} and store.get('r2-absent') is None


def test_a_transaction_commits_together_or_not_at_all(store):
    with pytest.raises(RuntimeError), store.transaction() as db:
        kv.put(db, 'r2-probe', True)
        assert tracking.add_capture(db, 'probe', 25, 10.0)
        raise RuntimeError
    with store.reading() as db:
        assert not kv.exists(db, 'r2-probe')
        assert tracking.captures_between(db, 0, 20) == 0


def test_a_capture_receipt_counts_once(store):
    with store.transaction() as db:
        assert tracking.add_capture(db, 'probe', 25, 10.0) is True
        assert tracking.add_capture(db, 'probe', 25, 11.0) is False
    with store.reading() as db:
        assert tracking.has_capture_receipts(db)
        assert tracking.captures_between(db, 0, 20) == 1
        assert tracking.captures_between(db, 11, 20) == 0
        assert not tracking.undated_gifts(db)


def test_one_pass_counts_each_span_as_captures_between_does(store):
    from pokesim.state import journal
    spans = [(0, 200), (0, 100), (50, 100), (10, 50), (100, 160), (160, 200), (50, 50), (300, 400)]
    with store.transaction() as db:
        # No receipt yet counts none in any span.
        assert tracking.captures_in(db, spans[:2]) == [0, 0]
        for index, recorded in enumerate((5.0, 20.0, 50.0, 50.0, 99.0, 150.0)):
            assert tracking.add_capture(db, f'catch-{index}', 16, recorded)
        # A gift recovered from an older journal was written later, so it counts at its entry's date.
        early = journal.add(db, 10.0, 'obtain', 'Received a gift', '', 1, 4, '')
        assert tracking.add_capture(db, f'gift-event:{early}', 151, 160.0)
        late = journal.add(db, 120.0, 'obtain', 'Received a gift', '', 1, 4, '')
        assert tracking.add_capture(db, f'gift-event:{late}', 151, 30.0)
        # A gift whose entry is gone has no date, so it counts in no span.
        assert tracking.add_capture(db, f'gift-event:{late + 100}', 151, 40.0)
    with store.reading() as db:
        assert tracking.undated_gifts(db)
        counts = tracking.captures_in(db, spans)
        assert counts == [tracking.captures_between(db, since, until) for since, until in spans]
        assert tracking.captures_in(db, []) == []
    # Both ends of a span count, and neither gift counts at the time its receipt was written.
    assert counts == [8, 6, 3, 4, 2, 0, 2, 0]


@pytest.mark.parametrize('generation', (1, 2))
def test_shiny_receipts_come_newest_first_in_the_order_they_arrived(store, generation):
    with store.transaction() as db:
        # An undated receipt is from before dates were kept, so it is the oldest.
        assert tracking.add_shiny(db, generation, 'seen', 'c', 12, None)
        assert tracking.add_shiny(db, generation, 'seen', 'a', 10, 5.0)
        assert tracking.add_shiny(db, generation, 'acquired', 'b', 11, 7.0)
        assert not tracking.add_shiny(db, generation, 'seen', 'a', 10, 9.0)
        rows = [tuple(row) for row in tracking.shiny_receipts(db, generation, 10)]
        older = [tuple(row) for row in tracking.shiny_receipts(db, generation, 10, before=2)]
        species = [tuple(row) for row in tracking.shiny_species(db, generation)]
    assert rows == [(3, 'acquired', 11, 7.0), (2, 'seen', 10, 5.0), (1, 'seen', 12, None)]
    assert older == [(1, 'seen', 12, None)]
    assert species == [(10, 1, 0), (11, 0, 1), (12, 1, 0)]


def test_a_record_is_dated_only_from_a_progress_column(store):
    with store.reading() as db, pytest.raises(ValueError):
        tracking.first_progress(db, 'ts; DROP TABLE progress', 1)
