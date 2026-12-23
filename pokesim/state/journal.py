"""The adventure journal, the events table, and the progress and stall truth rows that label it.

Each function runs inside its caller's transaction, on the handle ``Store.transaction()``,
``Store.reading()`` or ``Store.durable()`` yields, so an entry commits with the ledger change it
tells of. The journal's readers and the loop guard decide what an entry means. This module holds how
it is stored. See docs/design/adventure-state-store.md, slices R1 and R3.
"""


def _marks(kinds):
    return ','.join('?' * len(kinds))


# --- entries ---
def add(db, ts, kind, title, body, notable, priority, place, playtime='', detail=None):
    """Write one journal entry and return its id. ``detail`` is JSON text or None."""
    return db.execute('INSERT INTO events(ts,type,title,body,notable,priority,map,playtime,detail) '
                      'VALUES (?,?,?,?,?,?,?,?,?)',
                      (ts, kind, title, body, notable, priority, place, playtime, detail)).lastrowid


def every_entry(db):
    """(id, ts, type, title, body) of every entry, oldest first, read one at a time."""
    return db.execute('SELECT id, ts, type, title, body FROM events ORDER BY id')


def champions(db):
    """(id, title, state, body) of every Champion entry, oldest first."""
    return db.execute("SELECT id,title,state,body FROM events WHERE type='champion' ORDER BY id").fetchall()


# The entries the Stats page's recent moments can name: badges, new Pokédex entries, gifts, hatches,
# evolutions, trades and levels 50 and 100, the levels logged at priority 4. The schema's events_highlights
# index holds only these. Its WHERE is this text, which a query must repeat for SQLite to use the index, and
# no other query does, so the milestone prune keeps its own indexes.
HIGHLIGHT_TYPES = ('badge', 'catch', 'obtain', 'hatch', 'evolve', 'trade', 'level')
HIGHLIGHTS = f"priority >= 4 AND type IN ({', '.join(repr(kind) for kind in HIGHLIGHT_TYPES)})"
# League gifts are gifts too, but they arrive by the hundred, so the moments leave them out and the Journal
# keeps them. Red, Blue and Yellow title them with the reward number (reward_delivery.gift_title). Gold, Silver
# and Crystal title every custom gift alike (gen2.rewards.gift_title), so their one mythical gift goes too.
LEAGUE_GIFTS = "(title LIKE '% for League reward #%' OR title LIKE 'Received % from a custom PokeSim gift')"


def newest_highlights(db, since):
    """(id, ts, type, title, priority, species_dex) of the newest entry of each HIGHLIGHT_TYPES type dated
    ``since`` or later, League gifts aside. ``species_dex`` is the Pokémon a trade's detail says arrived. Each
    type is one lookup in the events_highlights index, however long the journal, and an older gift of another
    kind still counts when League gifts came after it."""
    received = "CASE WHEN json_valid(detail) THEN json_extract(detail, '$.received.dex') END AS species_dex"
    rows = (db.execute(f'SELECT id, ts, type, title, priority, {received} FROM events WHERE type = ? AND {HIGHLIGHTS} '
                       f'AND ts >= ? {"AND NOT " + LEAGUE_GIFTS if kind == "obtain" else ""} '
                       'ORDER BY ts DESC LIMIT 1', (kind, since)).fetchone() for kind in HIGHLIGHT_TYPES)
    return [row for row in rows if row]


# --- the loop guard's scan ---
def marked(db, kinds):
    """(newest id whose type is in ``kinds`` other than a release, newest id of any of them).
    Each is None when the journal holds no such entry."""
    kinds = tuple(kinds)
    return tuple(db.execute(f"SELECT MAX(CASE WHEN type != 'release' THEN id END), MAX(id) FROM events "
                            f'WHERE type IN ({_marks(kinds)})', kinds).fetchone())


def marked_after(db, after, kinds):
    """(id, type, title) of the entries after id ``after`` whose type is in ``kinds``, oldest first."""
    kinds = tuple(kinds)
    return db.execute(f'SELECT id, type, title FROM events WHERE id > ? AND type IN ({_marks(kinds)}) ORDER BY id',
                      (after, *kinds)).fetchall()


def repeats(db, first, last, kind, title):
    """Whether an entry from id ``first`` to ``last`` has this type and title."""
    return db.execute('SELECT 1 FROM events WHERE id BETWEEN ? AND ? AND type = ? AND title = ? LIMIT 1',
                      (first, last, kind, title)).fetchone() is not None


def turnover(db, after, limit):
    """(type, title) of the newest ``limit`` receive and release entries after id ``after``, newest first."""
    return db.execute("SELECT type, title FROM events WHERE id > ? AND type IN ('obtain', 'release') "
                      'ORDER BY id DESC LIMIT ?', (after, limit)).fetchall()


# --- progress events ---
def add_progress(db, frame, ts, kind, goal, tier, species, identity, score, net):
    db.execute('INSERT INTO progress_events(frame, ts, kind, goal, tier, species, identity, score, net) '
               'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', (frame, ts, kind, goal, tier, species, identity, score, net))


def best_level(db, species, identity, before=None):
    """The highest level a level gain's row holds for one Pokémon, or None before its first gain. With
    ``before``, only the rows before that id count."""
    bound = '' if before is None else ' AND id < ?'
    return db.execute("SELECT MAX(score) FROM progress_events WHERE kind IN ('level', 'improve') "
                      f'AND species = ? AND identity = ?{bound}',
                      (species, identity) if before is None else (species, identity, before)).fetchone()[0]


def progress_rows(db, after=0):
    """(id, frame, kind, goal, net, rewound, species, identity, score) of every progress row after id
    ``after``, oldest first. The repeat count reads them (invariants.Repeats)."""
    return db.execute('SELECT id, frame, kind, goal, net, rewound, species, identity, score FROM progress_events '
                      'WHERE id > ? ORDER BY id', (after,))


def counted_from(db):
    """The first frame by which the store holds both a goal row and a level row that names its Pokémon,
    or 0. Older stores wrote one kind of row before the other."""
    return db.execute("SELECT MAX((SELECT COALESCE(MIN(frame), 0) FROM progress_events WHERE kind = 'goal'), "
                      "(SELECT COALESCE(MIN(frame), 0) FROM progress_events WHERE kind = 'level' "
                      "AND identity IS NOT NULL AND identity != ''))").fetchone()[0]


def durable_progress(db, after):
    """(id, kind, frame, goal, species, identity, score) of the net checkpoint rows and the net improve
    rows without a level after id ``after``, oldest first. The progress ledger reads them."""
    return db.execute('SELECT id, kind, frame, goal, species, identity, score FROM progress_events '
                      "WHERE id > ? AND net = 1 AND (kind = 'checkpoint' OR kind = 'improve' AND score IS NULL) "
                      'ORDER BY id', (after,)).fetchall()


def last_progress_id(db):
    """The newest progress row's id, or 0 before the first."""
    return db.execute('SELECT MAX(id) FROM progress_events').fetchone()[0] or 0


def add_encounters(db, goal, hour, encounters, target):
    """Add to the encounter counters of one goal in one game hour. ``met_rule`` keeps its default, 0."""
    db.execute('INSERT INTO encounter_counts(goal, hour, encounters, target) VALUES (?, ?, ?, ?) '
               'ON CONFLICT(goal, hour) DO UPDATE SET encounters = encounters + excluded.encounters, '
               'target = target + excluded.target',
               (goal, hour, encounters, target))


def goal_encounters(db, goal):
    """The wild encounters counted under ``goal`` over every game hour, and how many of them met its target.
    The primary key starts with the goal, so this reads only that goal's rows."""
    row = db.execute('SELECT COALESCE(SUM(encounters), 0), COALESCE(SUM(target), 0) FROM encounter_counts '
                     'WHERE goal = ?', (goal,)).fetchone()
    return row[0], row[1]


# --- stall truth ---
def add_stall_truth(db, frame, ts, kind, source, detail_json):
    db.execute('INSERT INTO stall_truth(frame, ts, kind, source, detail_json) VALUES (?, ?, ?, ?, ?)',
               (frame, ts, kind, source, detail_json))


def trim_stall_truth(db, kind, keep):
    """Delete the rows of ``kind`` older than its newest ``keep``."""
    db.execute('DELETE FROM stall_truth WHERE kind=? AND id NOT IN '
               '(SELECT id FROM stall_truth WHERE kind=? ORDER BY id DESC LIMIT ?)', (kind, kind, keep))


def stall_truth(db, kind=None):
    """(id, frame, ts, kind, source, detail_json) of every row, or of one kind, oldest first."""
    sql = 'SELECT id, frame, ts, kind, source, detail_json FROM stall_truth'
    query = db.execute(sql + ' WHERE kind=? ORDER BY id', (kind,)) if kind else db.execute(sql + ' ORDER BY id')
    return query.fetchall()


def stall_truth_between(db, first, last, kinds):
    """(kind, source, detail_json) of the rows of ``kinds`` from frame ``first`` to ``last``, oldest first."""
    kinds = tuple(kinds)
    return db.execute(f'SELECT kind, source, detail_json FROM stall_truth WHERE frame BETWEEN ? AND ? '
                      f'AND kind IN ({_marks(kinds)}) ORDER BY id', (first, last, *kinds)).fetchall()
