"""The claims ledger: one row per gift a source earned (docs/design/goal-system.md section 7).

A row is ``open`` until its gift is delivered or declined. A legendary return's encounter is
delivered into the cartridge, and its row is ``consumed`` once the Pokémon is caught.
``frame`` is the PlayClock frame when it was earned, delivered or declined, whichever came last,
so a reload to an earlier save sends a gift delivered after that save back to open.
A row with no frame, such as one moved from the League ledger before rows, never reopens.
``seed`` is the seed of the gift a delivery wrote, so a reopened claim writes the same Pokémon and
a delivery can find it already held.
``ts`` is the wall-clock time of the row's last write. ``delivered_at`` is the wall-clock time of the
first delivery of its cycle, which a waiting return's price reads (planning/values.delivered_return).
A later write of the delivered row and a reload that reopens it keep it, and a consumed or declined
claim clears it, so the next milestone's delivery starts a new age.

Each function runs on the handle ``Store.transaction()``, ``Store.reading()`` or ``Store.durable()``
yields.
"""
import time

OPEN, DELIVERED, DECLINED, CONSUMED = 'open', 'delivered', 'declined', 'consumed'
STATES = (OPEN, DELIVERED, DECLINED, CONSUMED)
# The reasons of a claim a reload sent back to open.
RELOADED = 'Reloaded an earlier save'

TABLE = """CREATE TABLE IF NOT EXISTS claims (
  source TEXT NOT NULL,
  key TEXT NOT NULL,
  state TEXT NOT NULL,
  frame INTEGER,
  ts REAL NOT NULL,
  species INTEGER,
  seed TEXT,
  reasons TEXT NOT NULL DEFAULT '',
  reward_id TEXT,
  delivered_at REAL,
  PRIMARY KEY (source, key)
)"""
INDEX = 'CREATE INDEX IF NOT EXISTS claims_state ON claims(source, state)'
FIELDS = ('source', 'key', 'state', 'frame', 'ts', 'species', 'seed', 'reasons', 'reward_id', 'delivered_at')


def put(db, source, key, state, *, frame=None, species=None, seed=None, reasons='', reward_id=None):
    """Write a claim's whole row, new or changed. A changed claim keeps its place in the order.

    A delivery keeps the row's delivered_at when it has one, from an earlier write of the same
    delivery or from before a reload reopened it, and otherwise takes the write's time. An open
    claim keeps it and a consumed or declined one clears it."""
    if state not in STATES:
        raise ValueError(f'Unknown claim state {state}')
    now = time.time()
    db.execute('INSERT INTO claims(source, key, state, frame, ts, species, seed, reasons, reward_id, delivered_at) '
               'VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source, key) DO UPDATE SET state=excluded.state, '
               'frame=excluded.frame, ts=excluded.ts, species=excluded.species, seed=excluded.seed, '
               'reasons=excluded.reasons, reward_id=excluded.reward_id, delivered_at=CASE excluded.state '
               'WHEN ? THEN COALESCE(claims.delivered_at, excluded.delivered_at) '
               'WHEN ? THEN claims.delivered_at END',
               (source, key, state, frame, now, species, seed, reasons, reward_id,
                now if state == DELIVERED else None, DELIVERED, OPEN))


def get(db, source, key):
    """One claim as a dict, or None."""
    row = db.execute(f'SELECT {", ".join(FIELDS)} FROM claims WHERE source=? AND key=?', (source, key)).fetchone()
    return dict(zip(FIELDS, row)) if row else None


def rows(db, source, state=None):
    """A source's claims as dicts, oldest first, or only those in ``state``."""
    query = f'SELECT {", ".join(FIELDS)} FROM claims WHERE source=?'
    values = [source]
    if state is not None:
        query += ' AND state=?'
        values.append(state)
    return [dict(zip(FIELDS, row)) for row in db.execute(query + ' ORDER BY rowid', values)]


def keys(db, source, state):
    """The keys of a source's claims in ``state``, in no set order."""
    return [key for key, in db.execute('SELECT key FROM claims WHERE source=? AND state=?', (source, state))]


def counts(db, source):
    """How many of a source's claims are in each state."""
    found = dict(db.execute('SELECT state, COUNT(*) FROM claims WHERE source=? GROUP BY state', (source,)).fetchall())
    return {state: found.get(state, 0) for state in STATES}


def reopen_after(db, frame, *, keep=None):
    """Send every claim delivered after PlayClock ``frame`` back to open, except the one delivered with
    reward id ``keep``. Each keeps its delivered_at, so delivering it again keeps the return's age.
    Returns the reopened claims' (source, key) pairs."""
    reopened = db.execute(
        'SELECT source, key FROM claims WHERE state=? AND frame IS NOT NULL AND frame > ? '
        'AND (reward_id IS NULL OR reward_id IS NOT ?)', (DELIVERED, frame, keep)).fetchall()
    reopened = [(source, key) for source, key in reopened]
    for source, key in reopened:
        db.execute('UPDATE claims SET state=?, ts=?, reasons=?, reward_id=NULL WHERE source=? AND key=?',
                   (OPEN, time.time(), RELOADED, source, key))
    return reopened
