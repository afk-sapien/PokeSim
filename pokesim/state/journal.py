"""The adventure journal, the events table, and the progress and stall truth rows that label it.

Each function runs inside its caller's transaction, so an entry commits with the ledger change it tells of.
"""


def _marks(kinds):
    return ','.join('?' * len(kinds))


def add(db, ts, kind, title, body, notable, priority, place, playtime='', detail=None):
    """``detail`` is JSON text or None. Returns the entry's id."""
    return db.execute('INSERT INTO events(ts,type,title,body,notable,priority,map,playtime,detail) '
                      'VALUES (?,?,?,?,?,?,?,?,?)',
                      (ts, kind, title, body, notable, priority, place, playtime, detail)).lastrowid


def every_entry(db):
    return db.execute('SELECT id, ts, type, title, body FROM events ORDER BY id')


def champions(db):
    return db.execute("SELECT id,title,state,body FROM events WHERE type='champion' ORDER BY id").fetchall()


# The Stats page's recent moments. HIGHLIGHTS is the WHERE of the events_highlights index, which a query must
# repeat word for word for SQLite to use it. Only levels 50 and 100 are logged at priority 4.
HIGHLIGHT_TYPES = ('badge', 'catch', 'obtain', 'hatch', 'evolve', 'trade', 'level')
HIGHLIGHTS = f"priority >= 4 AND type IN ({', '.join(repr(kind) for kind in HIGHLIGHT_TYPES)})"
# League gifts arrive by the hundred, so the moments leave them out. Gen II titles every custom gift alike,
# so its one mythical gift goes too.
LEAGUE_GIFTS = "(title LIKE '% for League reward #%' OR title LIKE 'Received % from a custom PokeSim gift')"


# What the journal page and the feed leave out: an opened event, whose result has its own entry, and the nurse
# visits and finished requests older versions wrote.
ON_PAGE = ("NOT (type = 'event_return' AND title LIKE '% available' OR title LIKE 'PP heal at %'"
           " OR type = 'plan' AND title LIKE '%: done' AND title NOT LIKE 'Hunt %')")


def newest_highlights(db, since):
    """(id, ts, type, title, priority, species_dex) of the newest entry of each HIGHLIGHT_TYPES type dated
    ``since`` or later, League gifts aside. ``species_dex`` is the Pokémon a trade's detail says arrived."""
    received = "CASE WHEN json_valid(detail) THEN json_extract(detail, '$.received.dex') END AS species_dex"
    rows = (db.execute(f'SELECT id, ts, type, title, priority, {received} FROM events WHERE type = ? AND {HIGHLIGHTS} '
                       f'AND ts >= ? {"AND NOT " + LEAGUE_GIFTS if kind == "obtain" else ""} '
                       'ORDER BY ts DESC LIMIT 1', (kind, since)).fetchone() for kind in HIGHLIGHT_TYPES)
    return [row for row in rows if row]


def marked(db, kinds):
    """(newest id whose type is in ``kinds`` other than a release, newest id of any of them).
    Each is None when the journal holds no such entry."""
    kinds = tuple(kinds)
    return tuple(db.execute(f"SELECT MAX(CASE WHEN type != 'release' THEN id END), MAX(id) FROM events "
                            f'WHERE type IN ({_marks(kinds)})', kinds).fetchone())


def marked_after(db, after, kinds):
    kinds = tuple(kinds)
    return db.execute(f'SELECT id, type, title FROM events WHERE id > ? AND type IN ({_marks(kinds)}) ORDER BY id',
                      (after, *kinds)).fetchall()


def repeats(db, first, last, kind, title):
    return db.execute('SELECT 1 FROM events WHERE id BETWEEN ? AND ? AND type = ? AND title = ? LIMIT 1',
                      (first, last, kind, title)).fetchone() is not None


def turnover(db, after, limit):
    return db.execute("SELECT type, title FROM events WHERE id > ? AND type IN ('obtain', 'release') "
                      'ORDER BY id DESC LIMIT ?', (after, limit)).fetchall()


def add_progress(db, frame, ts, kind, goal, tier, species, identity, score, net):
    db.execute('INSERT INTO progress_events(frame, ts, kind, goal, tier, species, identity, score, net) '
               'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', (frame, ts, kind, goal, tier, species, identity, score, net))


def best_level(db, species, identity, before=None):
    """None before the Pokémon's first level gain. With ``before``, only the rows before that id count."""
    bound = '' if before is None else ' AND id < ?'
    return db.execute("SELECT MAX(score) FROM progress_events WHERE kind IN ('level', 'improve') "
                      f'AND species = ? AND identity = ?{bound}',
                      (species, identity) if before is None else (species, identity, before)).fetchone()[0]


def progress_rows(db, after=0):
    return db.execute('SELECT id, frame, kind, goal, net, rewound, species, identity, score FROM progress_events '
                      'WHERE id > ? ORDER BY id', (after,))


def durable_progress(db, after):
    """The net checkpoint rows and the net improve rows without a level."""
    return db.execute('SELECT id, kind, frame, goal, species, identity, score FROM progress_events '
                      "WHERE id > ? AND net = 1 AND (kind = 'checkpoint' OR kind = 'improve' AND score IS NULL) "
                      'ORDER BY id', (after,)).fetchall()


def last_progress_id(db):
    return db.execute('SELECT MAX(id) FROM progress_events').fetchone()[0] or 0


def add_encounters(db, goal, hour, encounters, target):
    db.execute('INSERT INTO encounter_counts(goal, hour, encounters, target) VALUES (?, ?, ?, ?) '
               'ON CONFLICT(goal, hour) DO UPDATE SET encounters = encounters + excluded.encounters, '
               'target = target + excluded.target',
               (goal, hour, encounters, target))


def goal_encounters(db, goal):
    """(wild encounters under ``goal`` over every game hour, how many of them met its target)."""
    row = db.execute('SELECT COALESCE(SUM(encounters), 0), COALESCE(SUM(target), 0) FROM encounter_counts '
                     'WHERE goal = ?', (goal,)).fetchone()
    return row[0], row[1]


def add_stall_truth(db, frame, ts, kind, source, detail_json):
    db.execute('INSERT INTO stall_truth(frame, ts, kind, source, detail_json) VALUES (?, ?, ?, ?, ?)',
               (frame, ts, kind, source, detail_json))


def trim_stall_truth(db, kind, keep):
    db.execute('DELETE FROM stall_truth WHERE kind=? AND id NOT IN '
               '(SELECT id FROM stall_truth WHERE kind=? ORDER BY id DESC LIMIT ?)', (kind, kind, keep))


def stall_truth(db, kind=None):
    sql = 'SELECT id, frame, ts, kind, source, detail_json FROM stall_truth'
    query = db.execute(sql + ' WHERE kind=? ORDER BY id', (kind,)) if kind else db.execute(sql + ' ORDER BY id')
    return query.fetchall()


def stall_truth_between(db, first, last, kinds):
    kinds = tuple(kinds)
    return db.execute(f'SELECT kind, source, detail_json FROM stall_truth WHERE frame BETWEEN ? AND ? '
                      f'AND kind IN ({_marks(kinds)}) ORDER BY id', (first, last, *kinds)).fetchall()
