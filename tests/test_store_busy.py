"""Busy writes to the stores, docs/design/store-busy-writes.md."""
import sqlite3
import time

import pytest

from pokesim import stall_truth
from pokesim.app.auth import AuthStore
from pokesim.app.registry import Registry
from pokesim.state import schema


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
