"""The statements of the trade and reward ledgers that go past a single kv value."""
from pathlib import Path

INTERACTIONS = 'managed_interaction:'
# An exchange in one of these phases never promotes its snapshot again.
FINISHED = ('released', 'aborted')


def unreleased(db):
    """The JSON text of each record. One can hold a whole policy snapshot, so parse it after the lock is let go."""
    return [row[0] for row in db.execute(
        "SELECT v FROM kv WHERE k LIKE ? AND COALESCE(json_extract(v, '$.phase'), '') <> 'released'",
        (INTERACTIONS + '%',)).fetchall()]


def compact_finished(db, limit):
    """Drop the staged snapshot of up to ``limit`` finished exchanges."""
    db.execute(
        "UPDATE kv SET v = json_remove(v, '$.source_metadata') WHERE k IN ("
        "  SELECT k FROM kv WHERE k LIKE ?"
        "   AND json_extract(v, '$.phase') IN (?, ?)"
        "   AND json_extract(v, '$.source_metadata') IS NOT NULL"
        "   LIMIT ?)", (INTERACTIONS + '%', *FINISHED, limit))


def finished(db):
    return {row[0][len(INTERACTIONS):] for row in db.execute(
        "SELECT k FROM kv WHERE k LIKE ? AND json_extract(v, '$.phase') IN (?, ?)",
        (INTERACTIONS + '%', *FINISHED))}


def released_trades(db):
    """Only these fields leave SQLite, since a record can still hold a large policy snapshot."""
    return db.execute(
        "SELECT json_extract(v, '$.id'), json_extract(v, '$.outgoing.struct'), "
        "json_extract(v, '$.staged.evidence.received_species'), json_extract(v, '$.staged.evidence.sent_species'), "
        "json_extract(v, '$.staged.evidence.received') FROM kv "
        "WHERE k LIKE 'managed_interaction:%' AND json_extract(v, '$.decision')='COMMIT' "
        "AND json_extract(v, '$.phase')='released'").fetchall()


def add_trade_receipt(db, identity, outgoing, incoming):
    """Returns whether the receipt is new, so a replayed exchange counts once."""
    return bool(db.execute('INSERT OR IGNORE INTO pokemon_trade_receipts VALUES (?,?,?)',
                           (identity, outgoing, incoming)).rowcount)


def legacy_trades(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='completed_trades'").fetchone():
        return db.execute('SELECT COUNT(*) FROM completed_trades').fetchone()[0]
    return 0


def free_bytes(db):
    """The bytes SQLite keeps in free pages and never gives back on its own."""
    free, size = (db.execute(f'PRAGMA {name}').fetchone()[0] for name in ('freelist_count', 'page_size'))
    return free * size


def used_bytes(db):
    """The bytes a rebuild of the file has to write again."""
    pages, size = (db.execute(f'PRAGMA {name}').fetchone()[0] for name in ('page_count', 'page_size'))
    return pages * size - free_bytes(db)


def vacuum(db):
    """Returns whether the file gave its free pages back. Must run outside any transaction.

    In WAL the rebuilt pages go to the -wal first, and only the checkpoint shrinks the file. Another
    connection's read puts that off to a later checkpoint, and the answer is False.

    The rebuilt copy waits beside the database, since a container's own temporary folder can be smaller than it.
    """
    path = next(path for _, name, path in db.execute('PRAGMA database_list') if name == 'main')
    folder = str(Path(path).parent).replace("'", "''")
    db.execute(f"PRAGMA temp_store_directory='{folder}'")
    try:
        db.execute('VACUUM')
    finally:
        db.execute("PRAGMA temp_store_directory=''")
    busy, _, _ = db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
    return not busy
