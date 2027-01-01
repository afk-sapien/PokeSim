"""The trackers keep no SQL of their own (docs/design/adventure-state-store.md)."""
from contextlib import closing

import pytest

from pokesim.state import kv, tracking
from pokesim.store import Store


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
        assert tracking.captures_in(db, [(0, 20)]) == [0]


def test_a_capture_receipt_counts_once(store):
    with store.transaction() as db:
        assert tracking.add_capture(db, 'probe', 25, 10.0) is True
        assert tracking.add_capture(db, 'probe', 25, 11.0) is False
    with store.reading() as db:
        assert tracking.has_capture_receipts(db)
        assert tracking.captures_in(db, [(0, 20), (11, 20)]) == [1, 0]
        assert not tracking.undated_gifts(db)


def test_one_pass_counts_the_receipts_dated_in_each_span(store):
    from pokesim.state import journal
    spans = [(0, 200), (0, 100), (50, 100), (10, 50), (100, 160), (160, 200), (50, 50), (300, 400)]
    with store.transaction() as db:
        assert tracking.captures_in(db, spans[:2]) == [0, 0]
        for index, recorded in enumerate((5.0, 20.0, 50.0, 50.0, 99.0, 150.0)):
            assert tracking.add_capture(db, f'catch-{index}', 16, recorded)
        # A gift's receipt can be written long after its journal entry, so it counts at the entry's date.
        early = journal.add(db, 10.0, 'obtain', 'Received a gift', '', 1, 4, '')
        assert tracking.add_capture(db, f'gift-event:{early}', 151, 160.0)
        late = journal.add(db, 120.0, 'obtain', 'Received a gift', '', 1, 4, '')
        assert tracking.add_capture(db, f'gift-event:{late}', 151, 30.0)
        # A gift whose entry is gone has no date, so it counts in no span.
        assert tracking.add_capture(db, f'gift-event:{late + 100}', 151, 40.0)
    with store.reading() as db:
        assert tracking.undated_gifts(db)
        counts = tracking.captures_in(db, spans)
        assert tracking.captures_in(db, []) == []
    # Both ends of a span count.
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


def played(store, numbers):
    """How many of the wild battles ``numbers`` count, each a receipt of its own."""
    with store.transaction() as db:
        new = [n for n in numbers if tracking.add_activity_receipt(db, 'wild', b'%d' % n)]
        tracking.count_activity(db, 'wild', 16, len(new))
    return len(new)


def receipts(store):
    with store.reading() as db:
        return [int(row[0]) for row in db.execute('SELECT fingerprint FROM activity_receipts ORDER BY rowid')]


def test_the_oldest_activity_receipts_go_a_full_round_at_a_time_and_no_count_changes(store, monkeypatch):
    monkeypatch.setattr(tracking, 'ACTIVITY_RECEIPTS', 10)
    monkeypatch.setattr(tracking, 'RECEIPT_ROUND', 5)
    with store.transaction() as db:
        tracking.trim_activity_receipts(db)
    assert played(store, range(14)) == 14
    left = []
    for _ in range(2):
        with store.transaction() as db:
            tracking.trim_activity_receipts(db)
        left.append(receipts(store))
        played(store, range(14, 22))
    # Four too many are not a full round yet, and one pass takes one round of the twelve.
    assert left == [list(range(14)), list(range(5, 22))]
    with store.reading() as db:
        assert tracking.activity_counts(db) == {('wild', 16): 22}
    # A replay of what is kept counts nothing, and an older action seen again goes to the end of the line.
    assert played(store, range(5, 22)) == 0 and played(store, [0]) == 1
    # Rebuilding the file may number the rows again, in the same order.
    store.db.execute('VACUUM')
    for _ in range(3):
        with store.transaction() as db:
            tracking.trim_activity_receipts(db)
    assert receipts(store) == [*range(10, 22), 0]


def test_a_record_is_dated_only_from_a_progress_column(store):
    with store.reading() as db, pytest.raises(ValueError):
        tracking.first_progress(db, 'ts; DROP TABLE progress', 1)
