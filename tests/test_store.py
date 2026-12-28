import pytest

from pokesim.events import Event
from pokesim.store import Store
from test_events import snap

MEMORY = {'policy_state': {}, 'run_memory': {}}


@pytest.fixture
def store(tmp_path):
    instance = Store(tmp_path)
    yield instance
    instance.close()


@pytest.mark.parametrize('attachment', ['shots', 'states'])
def test_failed_event_write_rolls_back_and_allows_retry(store, monkeypatch, attachment):
    from pathlib import Path

    write_bytes = Path.write_bytes
    directory = getattr(store, attachment)

    def fail_write(path, data):
        if path.parent == directory:
            path.touch()
            raise OSError('disk full')
        return write_bytes(path, data)

    def fail_sync(fd):
        raise OSError('disk full')

    event = Event('catch', 'Caught a partner')
    with monkeypatch.context() as patch:
        # The save is staged and synced beside its manifest, the screenshot is written directly.
        if attachment == 'shots':
            patch.setattr(Path, 'write_bytes', fail_write)
        else:
            patch.setattr('pokesim.checkpoints.os.fsync', fail_sync)
        with pytest.raises(OSError, match='disk full'):
            store.add_event(event, snap(), b'image', b'state', MEMORY)

    store.set('unrelated', {'saved': True})
    assert store.events() == []
    assert not store.db.in_transaction
    assert list(store.shots.iterdir()) == []
    assert list(store.states.iterdir()) == []
    eid = store.add_event(event, snap(), b'image', b'state', MEMORY)
    assert len(store.events()) == 1
    assert (store.shots / store.event(eid)['shot']).read_bytes() == b'image'
    from pokesim.checkpoints import open_state
    with open_state(store.states / store.event(eid)['state']) as handle:
        assert handle.read() == b'state'


def test_failed_event_update_rolls_back_attachments(store):
    import sqlite3

    store.db.set_authorizer(
        lambda action, table, *_: sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_UPDATE and table == 'events' else sqlite3.SQLITE_OK
    )
    with pytest.raises(sqlite3.DatabaseError, match='not authorized'):
        store.add_event(Event('catch', 'Caught a partner'), snap(), b'image', b'state', MEMORY)
    store.set('unrelated', True)
    assert store.events() == []
    assert list(store.shots.iterdir()) == []
    assert list(store.states.iterdir()) == []


def test_event_save_states_are_stored_compressed(store):
    """A PyBoy state is about 167 KB of mostly zeroed RAM and compresses about ten to one."""
    from pokesim.checkpoints import GZIP_MAGIC, open_state

    raw = bytes(256) * 655
    event = Event('badge', 'Beat Brock!', priority=4)
    eid = store.add_event(event, snap(), b'png-bytes', raw, MEMORY)

    written = store.states / f'event-{eid}.state'
    assert written.read_bytes()[:2] == GZIP_MAGIC
    assert written.stat().st_size < len(raw) // 4
    with open_state(written) as handle:
        assert handle.read() == raw


def test_an_event_save_without_a_manifest_is_written_as_before_manifests(store):
    from pokesim.checkpoints import open_state

    eid = store.add_event(Event('badge', 'Beat Brock!', priority=4), snap(), b'png-bytes', b'state')
    written = store.states / f'event-{eid}.state'
    assert store.event(eid)['state'] == written.name
    with open_state(written) as handle:
        assert handle.read() == b'state'
    # With no manifest a rewind loads the state unchecked.
    assert store.checkpoint_metadata(written) is None


def test_save_states_written_before_compression_still_load(tmp_path):
    from pokesim.checkpoints import open_state

    raw = bytes(range(256)) * 32
    legacy = tmp_path / 'auto-v1-legacy.state'
    legacy.write_bytes(raw)
    with open_state(legacy) as handle:
        assert handle.read() == raw


def test_a_journal_entry_costs_its_screenshot_and_nothing_else(store):
    """Going back to a moment is what the rotating autosaves are for."""
    eid = store.add_event(Event('badge', 'Beat Brock!', priority=4), snap(), b'png-bytes', None)

    row = store.event(eid)
    assert row['shot'], 'the screenshot is the point of a journal entry'
    assert row['state'] is None
    assert list(store.states.iterdir()) == []
    assert (store.shots / row['shot']).read_bytes() == b'png-bytes'


def test_a_write_inside_a_transaction_joins_it(store, tmp_path):
    import sqlite3
    with pytest.raises(RuntimeError, match='stop'):
        with store.transaction() as db:
            db.execute("INSERT INTO kv(k,v) VALUES ('outer', '1')")
            store.set('inner', 2)
            raise RuntimeError('stop')
    assert store.get('outer') is None and store.get('inner') is None
    with store.transaction():
        store.set('inner', 2)
        with store.transaction():
            store.set('deeper', 3)
        other = sqlite3.connect(tmp_path / 'pokesim.sqlite')
        assert other.execute("SELECT count(*) FROM kv WHERE k IN ('inner', 'deeper')").fetchone()[0] == 0
    assert other.execute("SELECT count(*) FROM kv WHERE k IN ('inner', 'deeper')").fetchone()[0] == 2
    other.close()
    with store.transaction(), pytest.raises(RuntimeError, match='durable'):
        with store.durable():
            pass
    assert not store.db.in_transaction
