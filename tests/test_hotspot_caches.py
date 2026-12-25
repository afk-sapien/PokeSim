from dataclasses import replace
import json
import sqlite3

import pytest

from pokesim.policies.navigation import Navigator
from pokesim.store import Store
from tests.shared_reads import SharedReads
from test_events import snap
from test_strategy import mon


def state(nav):
    return (nav.tile_overrides, nav.closed_passages, nav.story_blocks,
            nav.cleared_objects, nav.can_surf, nav.can_cut)


def test_story_reuse_preserves_mutations_input_changes_and_restore(monkeypatch):
    cached, reference = Navigator(), Navigator()
    reference._cache_story = False
    calls = []
    rebuild = cached._rebuild_story
    def record(*args, **kwargs):
        calls.append(1)
        return rebuild(*args, **kwargs)
    monkeypatch.setattr(cached, '_rebuild_story', record)
    original = snap(party=(mon(moves=(15, 57, 70, 0)),))
    samples = [original, original, replace(original, badges=18),
               replace(original, map=61), replace(original, saffron_open=True),
               replace(original, party=(mon(moves=(0, 0, 0, 0)),)),
               replace(original, items=((30, 1),)),
               replace(original, event_flags=bytes([255]) * 320),
               replace(original, hidden_objects=bytes([255]) * 32)]
    for sample in samples:
        for nav in (cached, reference):
            nav.tile_overrides[(999, 1, 1)] = 42
            nav.story_blocks.add((999, 1, 1))
            nav.closed_passages.add((999, 1, 1))
            nav.cleared_objects.add((999, 1, 1))
            nav.path.append('stale')
            nav.update_story(sample)
        assert state(cached) == state(reference)
        assert cached.path == reference.path
    assert len(calls) == len(samples) - 1
    cached.restore()
    cached.update_story(samples[-1])
    assert len(calls) == len(samples)
    cached.update_story(samples[-1], allow_remote_puzzles=False)
    reference.update_story(samples[-1], allow_remote_puzzles=False)
    assert state(cached) == state(reference)


def test_a_value_is_parsed_once_until_its_text_changes(tmp_path, monkeypatch):
    store = Store(tmp_path)
    key = 'cartridge-steps-v1'
    store.set(key, {'total': 1, 'nested': [1]})
    parsed = []
    loads = json.loads
    monkeypatch.setattr('pokesim.store.json.loads', lambda text: parsed.append(text) or loads(text))
    first = store.read(key)
    assert first == {'total': 1, 'nested': [1]}
    assert store.read(key) is first
    store.set('trade_hold', True)
    store.set(key, first)
    assert store.read(key) is first and len(parsed) == 1
    with store.lock, store.db:
        store.db.execute('UPDATE kv SET v=? WHERE k=?', (json.dumps({'total': 2}), key))
    assert store.read(key) == {'total': 2}
    assert store.read('mew-returns-v1', 1) == 1
    assert store.read('mew-returns-v1', 2) == 2
    store.close()


def test_get_hands_out_a_value_of_its_own(tmp_path):
    store = Store(tmp_path)
    key = 'cartridge-steps-v1'
    store.set(key, {'nested': [1]})
    shared = store.read(key)
    store.get(key)['nested'].append(2)
    assert store.get(key) == shared == store.read(key) == {'nested': [1]}
    store.close()


@pytest.mark.parametrize('stored_again', (False, True))
def test_the_guard_names_a_shared_value_a_reader_changed(tmp_path, stored_again):
    # The plain method, so the guard every test runs under does not see this change.
    plain = Store.read.__closure__[0].cell_contents.plain
    store, shared, key = Store(tmp_path), SharedReads(plain), 'cartridge-steps-v1'
    store.set(key, {'total': 1})
    value = shared.read(store, key)
    assert shared.edited() == []
    value['total'] = 2
    if stored_again:
        store.set(key, value)
        assert shared.read(store, key) == {'total': 2}
    assert shared.edited() == [key]
    store._parsed.clear()
    store.close()


def test_a_rollback_a_delete_and_another_connections_commit_show_in_the_next_read(tmp_path):
    store = Store(tmp_path)
    key = 'cartridge-steps-v1'
    store.set(key, {'total': 1})
    assert store.read(key)['total'] == 1
    with pytest.raises(RuntimeError), store.db:
        store.db.execute('UPDATE kv SET v=? WHERE k=?', ('{"total":2}', key))
        assert store.read(key)['total'] == 2
        raise RuntimeError('rollback')
    assert store.read(key)['total'] == 1
    assert store.read('trade_hold') is None
    with sqlite3.connect(tmp_path / 'pokesim.sqlite') as external:
        external.execute('INSERT OR REPLACE INTO kv VALUES (?,?)', ('trade_hold', 'true'))
        external.execute('UPDATE kv SET v=? WHERE k=?', ('{"total":3}', key))
    assert store.read('trade_hold') is True
    assert store.read(key)['total'] == store.get(key)['total'] == 3
    with store.transaction() as db:
        db.execute('DELETE FROM kv WHERE k=?', (key,))
    assert store.read(key) is None and store.read(key, {}) == {}
    store.close()


def test_trade_settings_and_league_marks_are_read_again_only_after_a_change(tmp_path):
    """A Gen II PC decision reads both once per boxed egg, so they are kept until the database changes."""
    from pokesim import rewards
    from pokesim.state import claims
    store = Store(tmp_path)
    store.set('trade_offer:a', {'state': 'never'})
    queries = []
    store.db.set_trace_callback(queries.append)
    first = store.trade_preferences()
    first['a']['state'] = 'changed'
    assert store.trade_preferences() == {'a': {'state': 'never'}}
    assert store.league_marks(2) == store.league_marks(2) == frozenset()
    assert sum('FROM kv WHERE k >=' in q for q in queries) == 1
    assert sum('FROM claims' in q for q in queries) == 1
    store.set('trade_offer:b', {'state': 'first'})
    assert set(store.trade_preferences()) == {'a', 'b'}
    with store.transaction():
        claims.put(store.db, rewards.SOURCE, 'seed-1', claims.DELIVERED, seed='seed-1')
        assert len(store.league_marks(2)) == 1
    assert store.league_marks(2) == rewards.marks(store.db, 2)
    external = sqlite3.connect(tmp_path / 'pokesim.sqlite')
    with external:
        external.execute('DELETE FROM kv WHERE k=?', ('trade_offer:a',))
        claims.put(external, rewards.SOURCE, 'seed-2', claims.DELIVERED, seed='seed-2')
    external.close()
    assert set(store.trade_preferences()) == {'b'}
    assert len(store.league_marks(2)) == 2 and store.league_marks(2) == rewards.marks(store.db, 2)
    store.close()


def test_league_marks_read_only_the_delivered_claims_keys(tmp_path):
    """Any write makes the next rating build the marks again, so a build reads one column, not whole rows."""
    from pokesim import rewards
    from pokesim.state import claims
    store = Store(tmp_path)
    with store.transaction():
        claims.put(store.db, rewards.SOURCE, 'seed-1', claims.DELIVERED, seed='seed-1')
        claims.put(store.db, rewards.SOURCE, 'seed-2', claims.OPEN, seed='seed-2')
    queries = []
    store.db.set_trace_callback(queries.append)
    assert rewards.marks(store.db, 2) == frozenset({rewards.staged_mark('seed-1', 2)})
    read = [q for q in queries if 'FROM claims' in q]
    assert read and all(q.startswith('SELECT key FROM claims') for q in read)
    store.close()


def test_a_key_prefix_read_searches_the_key_index(tmp_path):
    """Trade settings share the kv table with every other record, so a prefix read must not scan it."""
    from pokesim.state import kv
    store = Store(tmp_path)
    for key in ('trade_offer', 'trade_offer:a', 'trade_offer:\U0010fffe', 'trade_offer;', 'trade_offes'):
        store.set(key, {'state': 'never'})
    queries = []
    store.db.set_trace_callback(queries.append)
    found = kv.starting(store.db, 'trade_offer:')
    store.db.set_trace_callback(None)
    assert [key for key, _ in found] == ['trade_offer:a', 'trade_offer:\U0010fffe']
    plan = [row[-1] for row in store.db.execute('EXPLAIN QUERY PLAN ' + queries[-1])]
    assert any('USING INDEX' in step for step in plan), plan
    store.close()


def test_step_readers_are_read_again_only_after_a_change(tmp_path):
    """Both observe blocks ask for these on every step, and the database changes on few."""
    from pokesim import champion_shop, milestones, return_claims, step_events
    from pokesim.gen2 import returns
    from pokesim.state import claims, kv
    store = Store(tmp_path)
    readers = (champion_shop.ready, step_events.available, return_claims.claims, milestones.status,
               returns.returned_events)
    first = [read(store) for read in readers]
    queries = []
    store.db.set_trace_callback(queries.append)
    assert [read(store) for read in readers] == first
    assert [q for q in queries if not q.startswith('PRAGMA')] == []
    with store.transaction() as db:
        claims.put(db, return_claims.SOURCE, '150', claims.DELIVERED, frame=1, species=150)
        kv.put(db, milestones.KEY, {**milestones.empty(), 'perfect_groups': {'1:150': 1}})
    assert return_claims.claims(store) == ({150}, frozenset())
    assert 'perfect_groups' not in milestones.apply({}, store)['milestones']
    assert milestones.status(store)['perfect_groups'] == {'1:150': 1}
    assert milestones.status(store)['perfect_found'] == 1
    store.close()


def test_kept_claim_rows_inside_a_transaction_see_its_own_writes_and_its_rollback(tmp_path):
    """The returns' observe blocks read the claims first thing in a transaction on every step. Before
    any write that read is kept. After a write, or after a rollback, it is read again."""
    from pokesim import return_claims
    from pokesim.state import claims
    store = Store(tmp_path)
    readers = (return_claims.kept_rows, return_claims.kept_events)
    with store.transaction():
        first = [read(store) for read in readers]
    queries = []
    store.db.set_trace_callback(queries.append)
    for _ in range(3):
        with store.transaction():
            assert [read(store) for read in readers] == first
    assert [q for q in queries if 'FROM claims' in q] == []
    with store.transaction() as db:
        return_claims.earn(db, [150], 1)
        assert return_claims.kept_rows(store)[150]['state'] == claims.OPEN
        return_claims.mark(db, 'snorlax', claims.DELIVERED, 1, 143)
        assert return_claims.kept_events(store)['snorlax']['state'] == claims.DELIVERED
    assert return_claims.kept_rows(store) == return_claims.rows(store.db)
    with pytest.raises(RuntimeError), store.transaction() as db:
        assert return_claims.kept_rows(store)[150]['state'] == claims.OPEN
        return_claims.deliver(db, 150, 2)
        assert return_claims.kept_rows(store)[150]['state'] == claims.DELIVERED
        raise RuntimeError('rollback')
    assert return_claims.kept_rows(store)[150]['state'] == claims.OPEN
    assert return_claims.kept_events(store) == return_claims.events(store.db)
    store.close()
