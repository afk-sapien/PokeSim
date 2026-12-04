"""Busy writes to the stores, docs/design/store-busy-writes.md."""
from contextlib import closing
import sqlite3
import time

import pytest

from pokesim import stall_truth
from pokesim.app.auth import AuthStore
from pokesim.app.registry import Registry
from pokesim.state import schema
from pokesim.store import Store


def wal_only_rows(path, table, columns, rows):
    """A WAL database at ``path`` whose ``table`` is in the file and whose ``rows`` are only in its -wal.

    The connection comes back open, since a clean close would move the rows into the file. The caller
    copies the file and the -wal, then closes it.
    """
    db = sqlite3.connect(path)
    db.execute('PRAGMA journal_mode=wal')
    db.execute('PRAGMA wal_autocheckpoint=0')
    db.execute(f'CREATE TABLE {table} ({", ".join(columns)})')
    db.commit()
    db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    db.executemany(f'INSERT INTO {table} VALUES ({",".join("?" * len(columns))})', rows)
    db.commit()
    return db


def holder(path):
    """A second connection that holds the write lock on ``path`` until it is closed."""
    other = sqlite3.connect(path, isolation_level=None)
    other.execute('BEGIN IMMEDIATE')
    return other


def waited(connection):
    """How long a write on ``connection`` waits for the held lock before it fails busy."""
    start = time.monotonic()
    with pytest.raises(sqlite3.OperationalError) as failed:
        connection.execute('BEGIN IMMEDIATE')
    assert schema.busy(failed.value)
    return time.monotonic() - start


def test_every_writer_waits_the_one_busy_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(schema, 'BUSY_SECONDS', 0.05)
    adventure = tmp_path / 'adventure'
    adventure.mkdir()
    registry = Registry(tmp_path / 'application')
    accounts = AuthStore(tmp_path / 'application')
    store = schema.connect(adventure / 'pokesim.sqlite')
    try:
        for path, connection in ((adventure / 'pokesim.sqlite', store), (registry.root / 'app.sqlite', registry.db),
                                 (accounts.path, accounts.db)):
            other = holder(path)
            try:
                assert waited(connection) < 1
            finally:
                other.close()
        other = holder(adventure / 'pokesim.sqlite')
        try:
            start = time.monotonic()
            stall_truth.lifecycle(adventure, 'restart', 'owner')
            assert time.monotonic() - start < 1
        finally:
            other.close()
    finally:
        store.close()
        registry.db.close()
        accounts.db.close()


@pytest.fixture
def busy_store(tmp_path, monkeypatch):
    """A store whose writes give up after 0.05 seconds, as a hosted one does after BUSY_SECONDS."""
    monkeypatch.setattr(schema, 'BUSY_SECONDS', 0.05)
    store = Store(tmp_path)
    yield store
    store.close()


def journal(connection):
    return connection.execute('PRAGMA journal_mode').fetchone()[0]


def test_an_adventure_store_and_the_registry_run_in_wal_and_stay_full(tmp_path):
    """Without WAL a reader in the middle of a read held up every commit. FULL keeps durable() durable."""
    store = Store(tmp_path / 'adventure')
    registry = Registry(tmp_path / 'application')
    try:
        for connection in (store.db, registry.db):
            assert journal(connection) == 'wal'
            assert connection.execute('PRAGMA synchronous').fetchone()[0] == 2
    finally:
        store.close()
        registry.close()


def test_a_worker_commit_goes_through_while_another_connection_reads(busy_store):
    """A trade pass's read of the adventure held up the worker's commit until it failed busy."""
    reader = sqlite3.connect(busy_store.dir / 'pokesim.sqlite', timeout=0.02)
    try:
        reader.execute('BEGIN')
        assert reader.execute("SELECT count(*) FROM kv WHERE k='during the read'").fetchone()[0] == 0
        busy_store.set('during the read', 1)
        assert reader.execute("SELECT count(*) FROM kv WHERE k='during the read'").fetchone()[0] == 0
    finally:
        reader.rollback()
        reader.close()
    assert busy_store.get('during the read') == 1


def test_the_stopped_viewer_opens_a_cleanly_closed_wal_store(tmp_path):
    """The viewer opens the file read-only, which in WAL needs a folder it may write or both sidecars."""
    store = Store(tmp_path)
    store.set('before the stop', 1)
    store.close()
    database = tmp_path / 'pokesim.sqlite'
    assert database.read_bytes()[18:20] == b'\x02\x02'
    assert not database.with_name('pokesim.sqlite-wal').exists()
    viewer = Store(tmp_path, read_only=True)
    try:
        assert viewer.get('before the stop') == 1
    finally:
        viewer.close()


def test_a_store_held_at_its_open_stays_in_its_old_mode_and_switches_at_the_next(tmp_path, caplog):
    """The switch needs the file to itself. Another connection's read turns it away, and losing it loses
    nothing, so the store opens in its old mode and the next open tries again."""
    database = tmp_path / 'pokesim.sqlite'
    schema.connect(database).close()
    with closing(sqlite3.connect(database)) as db:
        assert journal(db) == 'wal'
        db.execute('PRAGMA journal_mode=delete')
    reader = sqlite3.connect(database)
    try:
        reader.execute('BEGIN')
        reader.execute('SELECT count(*) FROM kv').fetchone()
        with caplog.at_level('WARNING'), closing(schema.connect(database, timeout=0.05)) as held:
            assert journal(held) == 'delete'
    finally:
        reader.rollback()
        reader.close()
    assert [record.getMessage() for record in caplog.records if record.name == schema.__name__] == [
        f'{database} stays in its old journal mode until its next open, since another connection held it']
    with closing(schema.connect(database)) as db:
        assert journal(db) == 'wal'
