"""Single kv values read and written inside a caller's transaction.

``Store.get`` and ``Store.set`` each commit on their own. These commit together with the caller's changes.
"""
import json


def get(db, key, default=None):
    row = db.execute('SELECT v FROM kv WHERE k=?', (key,)).fetchone()
    return json.loads(row[0]) if row else default


def exists(db, key):
    return db.execute('SELECT 1 FROM kv WHERE k=?', (key,)).fetchone() is not None


def put(db, key, value):
    db.execute('INSERT OR REPLACE INTO kv(k,v) VALUES (?,?)', (key, json.dumps(value)))


def update(db, key, value):
    """A key with no value stays without one."""
    db.execute('UPDATE kv SET v=? WHERE k=?', (json.dumps(value), key))


def add(db, key, value):
    """Write ``value`` only when ``key`` has none yet."""
    db.execute('INSERT OR IGNORE INTO kv(k,v) VALUES (?,?)', (key, json.dumps(value)))


def delete(db, key):
    db.execute('DELETE FROM kv WHERE k=?', (key,))


def text(db, key):
    """The JSON text, for a caller that parses it itself, so a value it cannot read stays as it is."""
    row = db.execute('SELECT v FROM kv WHERE k=?', (key,)).fetchone()
    return row[0] if row else None


def starting(db, prefix):
    # A range of keys uses the index, where LIKE reads the whole table.
    end = prefix[:-1] + chr(ord(prefix[-1]) + 1)
    return db.execute('SELECT k,v FROM kv WHERE k >= ? AND k < ? ORDER BY rowid', (prefix, end)).fetchall()


def put_text(db, key, raw):
    db.execute('INSERT OR REPLACE INTO kv(k,v) VALUES (?,?)', (key, raw))
