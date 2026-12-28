"""The schema version of an adventure's pokesim.sqlite, and the one way to open it.

``PRAGMA user_version`` holds the version. Each migration runs in a transaction of its own and sets the
version as it commits. A migration past version 1 first keeps a copy of the database beside it, since the
older PokeSim cannot open the migrated one. An unversioned database may lack any part of version 1.
"""
from contextlib import closing
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import time

from ..app.errors import Conflict
from . import journal

log = logging.getLogger(__name__)

NEWER = 'This adventure was saved by a newer PokeSim version'
# SQLite's primary codes for a database another connection held past the busy timeout.
BUSY = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
BUSY_SECONDS = 5.0

TABLES = (
    """CREATE TABLE IF NOT EXISTS events (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      ts REAL NOT NULL,
      type TEXT NOT NULL,
      title TEXT NOT NULL,
      body TEXT NOT NULL DEFAULT '',
      notable INTEGER NOT NULL DEFAULT 1,
      priority INTEGER NOT NULL DEFAULT 3,
      map TEXT NOT NULL DEFAULT '',
      playtime TEXT NOT NULL DEFAULT '',
      shot TEXT,
      state TEXT,
      detail TEXT
    )""",
    'CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)',
    """CREATE TABLE IF NOT EXISTS progress (
      ts REAL NOT NULL,
      badges INTEGER NOT NULL,
      owned INTEGER NOT NULL,
      seen INTEGER,
      league INTEGER NOT NULL,
      level100 INTEGER,
      perfect INTEGER
    )""",
    'CREATE TABLE IF NOT EXISTS statistics_history (bucket INTEGER PRIMARY KEY, ts REAL NOT NULL, data TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS activity_counts ('
    'kind TEXT NOT NULL, subject INTEGER NOT NULL, total INTEGER NOT NULL, PRIMARY KEY(kind,subject))',
    'CREATE TABLE IF NOT EXISTS activity_receipts ('
    'kind TEXT NOT NULL, fingerprint BLOB NOT NULL, PRIMARY KEY(kind,fingerprint))',
    'CREATE TABLE IF NOT EXISTS pokemon_trade_receipts ('
    'id TEXT PRIMARY KEY, sent INTEGER NOT NULL, received INTEGER NOT NULL)',
    """CREATE TABLE IF NOT EXISTS progress_events (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      frame INTEGER,
      ts REAL NOT NULL,
      kind TEXT NOT NULL,
      goal TEXT NOT NULL DEFAULT '',
      tier TEXT NOT NULL DEFAULT '',
      species INTEGER,
      identity TEXT,
      score REAL,
      net INTEGER NOT NULL,
      rewound INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS encounter_counts (
      goal TEXT NOT NULL,
      hour INTEGER NOT NULL,
      encounters INTEGER NOT NULL DEFAULT 0,
      target INTEGER NOT NULL DEFAULT 0,
      met_rule INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (goal, hour)
    )""",
    """CREATE TABLE IF NOT EXISTS stall_truth (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      frame INTEGER,
      ts REAL NOT NULL,
      kind TEXT NOT NULL,
      source TEXT NOT NULL DEFAULT '',
      detail_json TEXT NOT NULL DEFAULT '{}'
    )""",
    'CREATE TABLE IF NOT EXISTS capture_receipts '
    '(fingerprint TEXT PRIMARY KEY, dex INTEGER NOT NULL, recorded_at REAL NOT NULL)',
    'CREATE TABLE IF NOT EXISTS shiny_receipts '
    '(kind TEXT NOT NULL, fingerprint TEXT NOT NULL, dex INTEGER NOT NULL, PRIMARY KEY(kind,fingerprint))',
    'CREATE TABLE IF NOT EXISTS gen2_shiny_receipts '
    '(kind TEXT NOT NULL, fingerprint TEXT NOT NULL, dex INTEGER NOT NULL, PRIMARY KEY(kind,fingerprint))',
    # Nothing writes these two now.
    'CREATE TABLE IF NOT EXISTS completed_trades (id TEXT PRIMARY KEY)',
    'CREATE TABLE IF NOT EXISTS completed_events (id TEXT PRIMARY KEY)',
)

INDEXES = (
    'CREATE INDEX IF NOT EXISTS events_ts ON events(ts)',
    "CREATE INDEX IF NOT EXISTS statistics_marathons ON events(id) "
    "WHERE type='marathon' AND title='Kanto Marathon finished!'",
    "CREATE INDEX IF NOT EXISTS statistics_johto_marathons ON events(id) "
    "WHERE type='marathon' AND title='Johto Marathon finished!'",
    'CREATE INDEX IF NOT EXISTS progress_events_kind ON progress_events(kind, species)',
    # Without these the autosave's prune passes read every entry of a long journal.
    "CREATE INDEX IF NOT EXISTS events_attachments ON events(id) WHERE shot IS NOT NULL OR state IS NOT NULL",
    'CREATE INDEX IF NOT EXISTS events_shots ON events(id) WHERE shot IS NOT NULL',
    'CREATE INDEX IF NOT EXISTS events_states ON events(id) WHERE state IS NOT NULL',
    f'CREATE INDEX IF NOT EXISTS events_highlights ON events(type, ts) WHERE {journal.HIGHLIGHTS}',
)


def _columns(db, table):
    return {row[1] for row in db.execute(f'PRAGMA table_info({table})')}


def _version_1(db):
    """The shape before versions, built on whatever part of it a database already has."""
    for statement in TABLES:
        db.execute(statement)
    events = _columns(db, 'events')
    if 'detail' not in events:
        db.execute('ALTER TABLE events ADD COLUMN detail TEXT')
    if 'priority' not in events:
        db.execute('ALTER TABLE events ADD COLUMN priority INTEGER NOT NULL DEFAULT 3')
        db.execute("""UPDATE events SET priority = CASE
            WHEN notable = 0 THEN 1
            WHEN type IN ('badge', 'champion') THEN 5
            WHEN type IN ('catch', 'evolve', 'obtain', 'item') THEN 4
            WHEN type IN ('map', 'blackout', 'playtime') THEN 2
            ELSE 3 END""")
    progress = _columns(db, 'progress')
    for name in ('level100', 'perfect'):
        if name not in progress:
            db.execute(f'ALTER TABLE progress ADD COLUMN {name} INTEGER')
    for table in ('shiny_receipts', 'gen2_shiny_receipts'):
        if 'ts' not in _columns(db, table):
            # Old receipts stay undated. Their dates are never guessed.
            db.execute(f'ALTER TABLE {table} ADD COLUMN ts REAL')
    for statement in INDEXES:
        db.execute(statement)
    from ..trade.preferences import migrate as migrate_trade_settings
    migrate_trade_settings(db)


def _version_2(db):
    """The claims ledger, with the League gifts the kv ledger counted moved into its rows."""
    from . import claims
    from ..rewards import adopt
    db.execute(claims.TABLE)
    db.execute(claims.INDEX)
    adopt(db)


def _delivered_at(db):
    """The column of version 6. Versions 3 to 5 need it first too, since they write rows with claims.put."""
    if 'delivered_at' not in _columns(db, 'claims'):
        db.execute('ALTER TABLE claims ADD COLUMN delivered_at REAL')


def _version_3(db):
    """The legendary returns' tickets, both generations, moved from their kv values into claims rows."""
    from ..return_claims import adopt
    _delivered_at(db)
    adopt(db)


def _version_4(db):
    """The event returns' tickets, both generations, moved into claims rows and walking clocks."""
    from ..return_claims import adopt_events
    _delivered_at(db)
    adopt_events(db)


def _version_5(db):
    """The Mew returns' delivered counts, both generations, moved into claims rows."""
    from ..return_claims import adopt_mew
    _delivered_at(db)
    adopt_mew(db)


def _version_6(db):
    """A delivered row's last write was its delivery, so its ts is the date. A row that version 3 to 5
    moved has that migration's time."""
    _delivered_at(db)
    db.execute("UPDATE claims SET delivered_at=ts WHERE state='delivered'")


MIGRATIONS = {1: _version_1, 2: _version_2, 3: _version_3, 4: _version_4, 5: _version_5, 6: _version_6}
VERSION = 6


def version(db):
    return db.execute('PRAGMA user_version').fetchone()[0]


def refuse_newer(db):
    current = version(db)
    if current > VERSION:
        raise Conflict(NEWER)
    return current


def _keep(db, path, current):
    """Copy the database beside itself before a migration, under the name the rollback restores."""
    stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    target = path.with_name(f'{path.name}.pre-schema-{VERSION}-{stamp}')
    # Written under a temporary name and renamed once whole, so the kept name never holds part of one.
    descriptor, temporary = tempfile.mkstemp(prefix=f'{target.name}.', suffix='.partial', dir=path.parent)
    os.close(descriptor)
    try:
        with closing(sqlite3.connect(temporary)) as copy:
            db.backup(copy)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return target


def migrate(db, path=None):
    """Bring a writable connection's database to VERSION, after a copy of ``path``. Returns the connection.
    An index takes no version, since an older PokeSim can open a file that has it."""
    current = refuse_newer(db)
    if current and current < VERSION and path is not None:
        _keep(db, Path(path), current)
    for number in range(current + 1, VERSION + 1):
        db.execute('BEGIN IMMEDIATE')
        try:
            # Another process may have migrated it while this one waited for the lock.
            if version(db) < number:
                MIGRATIONS[number](db)
                db.execute(f'PRAGMA user_version = {number}')
            db.commit()
        except BaseException:
            db.rollback()
            raise
    for statement in INDEXES:
        db.execute(statement)
    return db


def busy(error):
    """Whether another connection held the database past the busy timeout. The failed transaction rolls
    back, so the next try can write the same rows once."""
    return isinstance(error, sqlite3.OperationalError) and (getattr(error, 'sqlite_errorcode', 0) & 0xFF) in BUSY


def wal(db, path):
    """Switch to WAL, so another connection's read never holds up a commit. ``synchronous`` must be FULL,
    whatever the build's WAL default, or ``durable()`` does not survive a power cut.

    The switch needs the file to itself. A busy database keeps its old mode until its next open.
    """
    db.execute('PRAGMA synchronous=FULL')
    try:
        mode = db.execute('PRAGMA journal_mode=wal').fetchone()[0]
    except sqlite3.OperationalError as error:
        if not busy(error):
            raise
        mode = None
    if mode != 'wal':
        log.warning('%s stays in its old journal mode until its next open, since another connection held it', path)


def connect(path, *, read_only=False, timeout=None, **options):
    """Open an adventure's pokesim.sqlite, the only way to outside ``pokesim.store.Store``.

    A writable connection migrates the database first. A read-only one leaves the file as it is and reads
    an older version in its older shape. Either raises Conflict for a database from a newer PokeSim.
    """
    path = Path(path)
    timeout = BUSY_SECONDS if timeout is None else timeout
    if read_only:
        db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=timeout, **options)
    else:
        db = sqlite3.connect(path, timeout=timeout, **options)
    try:
        if read_only:
            refuse_newer(db)
        else:
            migrate(db, path)
            wal(db, path)
    except BaseException:
        db.close()
        raise
    return db


def intact(path):
    """Whether the database opens and passes SQLite's integrity check. A newer PokeSim's raises Conflict."""
    try:
        with closing(connect(path, read_only=True)) as db:
            return db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    except sqlite3.DatabaseError:
        return False


def copy(source, target, *, read_only=False):
    """A read-only copy does not migrate the source, so the new file keeps the source's version."""
    with closing(connect(source, read_only=read_only)) as db, closing(sqlite3.connect(target)) as destination:
        db.backup(destination)
