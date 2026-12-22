"""SQLite event log + key/value run state + screenshot files."""
from __future__ import annotations

from contextlib import contextmanager
import functools
import json
import os
import logging
import shutil
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from . import adventure_counters, progress, progress_events, stall_truth
from .checkpoints import CheckpointStore, compress_state
from .state import domains, schema

log = logging.getLogger(__name__)

# Seconds between tries to move older trade settings while the collection cannot be read in full.
TRADE_KEY_RETRY_SECONDS = 30
# A notable entry at this priority or above is a milestone: badges, the League, new Pokédex entries,
# evolutions, hatches, key items, the Elite Four and similar. The first of each kind keeps its screenshot and
# save forever, and repeats keep them only for the newest few (Store.prune_milestone_saves and prune_milestone_shots).
MILESTONE_PRIORITY = 4
# A milestone's kind, for those caps: its type and title. Every League victory is one kind, since its title
# counts them. An evolution is one kind per species pair, from the pair its entry carries, since its title
# names the Pokémon. An evolution written before entries carried a pair keeps the kind its title gave it.
MILESTONE_KIND = ("type, CASE WHEN type='champion' THEN '' "
                  "WHEN type='evolve' AND json_valid(detail) THEN COALESCE(json_extract(detail, '$.species'), title) "
                  "ELSE title END")
# The most entries one prune clears, so a long backlog clears over several autosaves (Store._clear_oldest).
ATTACHMENT_ROUND = 500
# The count of hunts each floor refused that the price ranked above the pick, by floor (note_floor_refusal).
FLOOR_REFUSALS = 'floor-refusals-v1'


def kept(read):
    """``read(store)``, reused until the database changes (Store._kept).

    For a reader of the database and the fixed config alone, whose value no caller changes. The
    emulator asks for these on every step, and the database changes on few of them.
    """
    @functools.wraps(read)
    def reader(store):
        return store._kept(reader, lambda db: read(store))
    return reader


class Store:
    def __init__(self, data_dir: Path, *, read_only=False):
        self.dir = Path(data_dir)
        self.shots = self.dir / "shots"
        self.states = self.dir / "states"
        # A stopped adventure's pages read its files without changing them. They work on a copy
        # of the database in memory, so what the emulator records while it restores a save,
        # and the setup every tracker runs, never reaches the disk.
        self.read_only = read_only
        # The running emulator's PlayClock frames, which dates progress rows. None where none runs.
        self.clock = None
        # The running emulator's goal for progress rows and encounter counters. None where none runs.
        self.goal_watch = None
        # Re-entrant, so a read from inside the same thread's transaction (a PC rating asked during
        # the walking return check) does not wait on itself. A write there joins that transaction.
        self.lock = threading.RLock()
        # How deep the lock holder's transactions are nested. Only the holder of self.lock changes it.
        self._depth = 0
        self._read_local = threading.local()
        self._read_cache = {}
        self._read_epoch = None
        # Whole-table reads reused until the database changes (_kept).
        self._kept_reads = {}
        self._cache_reads = os.environ.get('POKESIM_EXPERIMENT_READ_CACHE', '1') != '0'
        # Game hook writes a busy database turned away since this store opened (hook_transaction).
        self.dropped_writes = 0
        if read_only:
            database = self.dir / "pokesim.sqlite"
            if not all(path.exists() for path in (database, self.shots, self.states)):
                raise FileNotFoundError(f"{self.dir} has no adventure to show")
            self.checkpoints = CheckpointStore(self.states)
            source = schema.connect(database, read_only=True)
            try:
                self.db = sqlite3.connect(':memory:', check_same_thread=False)
                source.backup(self.db)
            finally:
                source.close()
            # An older file is read in today's shape, which the copy gains here and the file never does.
            schema.migrate(self.db)
            self.db.row_factory = sqlite3.Row
            # A stopped adventure last run by a release before these rows existed has none on disk yet.
            self._fill_missing()
            return
        for d in (self.dir, self.shots, self.states):
            d.mkdir(parents=True, exist_ok=True)
            try:
                with tempfile.TemporaryFile(dir=d):
                    pass
            except OSError as error:
                raise OSError(f"DATA_DIR must be writable, including {d}. Check volume ownership.") from error
        self.checkpoints = CheckpointStore(self.states)
        self.db = schema.connect(self.dir / "pokesim.sqlite", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        # A restart committed its new game but stopped before the old game's autosaves were gone.
        # Finish it before anything restores, so the new game starts and the old one never resumes.
        if self.db.execute('SELECT 1 FROM kv WHERE k=?', (domains.RESTART_PENDING,)).fetchone():
            self._finish_restart()
        self._fill_missing()

    def _fill_missing(self):
        # The tables come from the schema version. These fill what an older journal never stored,
        # and each is safe to run on every start.
        with self.db:
            progress.backfill(self.db)
            from .activity_ledger import initialize as initialize_activity
            initialize_activity(self.db)
            from .trade_statistics import initialize as initialize_trade_statistics
            initialize_trade_statistics(self.db)
            adventure_counters.initialize(self.db)

    # --- events ---
    def add_event(self, ev, snapshot, shot_png: bytes | None, state_bytes: bytes | None,
                  manifest: dict | None = None) -> int:
        ts = time.time()
        with self.lock:
            attachments = []
            try:
                with self.transaction():
                    cur = self.db.execute(
                        "INSERT INTO events(ts,type,title,body,notable,priority,map,playtime,detail) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (ts, ev.type, ev.title, ev.body, int(ev.notable), int(ev.priority), snapshot.map_name,
                         "%d:%02d:%02d" % snapshot.playtime, getattr(ev, 'detail', None)))
                    eid = cur.lastrowid
                    won = False
                    if ev.type == 'champion' and getattr(snapshot, 'generation', 1) == 2:
                        won = True
                    elif ev.type == 'champion':
                        from .league_partners import record
                        won = record(self.db, snapshot, ev.title, eid)
                    progress.record(self.db, ts, snapshot, won)
                    adventure_counters.record(self.db, eid, ev.type)
                    progress_events.entry(self, self.db, ev, snapshot)
                    shot = f"{eid}.png" if shot_png else None
                    state = f"event-{eid}.state" if state_bytes else None
                    if shot:
                        attachments.append(self.shots / shot)
                        attachments[-1].write_bytes(shot_png)
                    if state:
                        # A save state is about 167 KB of mostly zeroed RAM and compresses roughly thirteen to one.
                        # One is kept for every notable entry and they are only ever added to, so uncompressed
                        # they dominate an adventure's disk. It is written once, with the manifest a rewind reads.
                        path = self.states / state
                        if manifest is None:
                            # A caller with no manifest gets the state alone, as before manifests. A rewind
                            # loads it unchecked, and refuses it while a trade or reward barrier stands.
                            attachments.append(path)
                            path.write_bytes(compress_state(state_bytes))
                        else:
                            attachments += [path, path.with_suffix('.json')]
                            self.checkpoints.write_checkpoint(state_bytes, manifest, state, compress=True)
                    self.db.execute("UPDATE events SET shot=?, state=? WHERE id=?", (shot, state, eid))
                    if ev.on_write is not None:
                        ev.on_write()
            except Exception:
                for path in attachments:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        log.exception("Cannot remove failed event attachment %s", path)
                raise
        return eid

    def replace_shot(self, eid: int, png: bytes):
        """Swap an entry's screenshot for a better one, taken moments later."""
        with self.lock:
            path = self.shots / f"{eid}.png"
            partial = path.with_suffix(".png.tmp")
            partial.write_bytes(png)
            partial.replace(path)
            with self.transaction():
                self.db.execute("UPDATE events SET shot=? WHERE id=?", (path.name, eid))

    def events(self, limit=50, notable_only=False, types=None, before=None, min_priority=None) -> list[dict]:
        q, args = "SELECT * FROM events", []
        conds = []
        if notable_only:
            conds.append("notable=1")
        if min_priority:
            conds.append("priority >= ?")
            args.append(int(min_priority))
        if types:
            conds.append("type IN (%s)" % ",".join("?" * len(types)))
            args += list(types)
        if before:
            conds.append("id < ?")
            args.append(before)
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self.lock:
            return [dict(r) for r in self.db.execute(q, args)]

    def event(self, eid: int) -> dict | None:
        with self.lock:
            r = self.db.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()
        return dict(r) if r else None

    def progress(self) -> list[dict]:
        with self.lock:
            return progress.history(self.db)

    def counts(self) -> dict:
        with self.lock:
            rows = self.db.execute("SELECT type, COUNT(*) n FROM events GROUP BY type").fetchall()
        return {r["type"]: r["n"] for r in rows}

    # --- kv ---
    @contextmanager
    def observation_reads(self):
        """Reuse committed observation facts within an observation phase.

        External commits are checked at each scope entry. Same-connection writes
        invalidate immediately. Trade controls and reads in transactions always
        query SQLite. Returned objects remain detached from the cache.
        """
        depth = getattr(self._read_local, 'depth', 0)
        if self._cache_reads:
            with self.lock:
                version = self.db.execute('PRAGMA data_version').fetchone()[0]
                epoch = (version, self.db.total_changes)
                if epoch != self._read_epoch:
                    self._read_cache.clear()
                    self._read_epoch = epoch
        self._read_local.depth = depth + 1
        try:
            yield
        finally:
            self._read_local.depth = depth

    def get(self, k, default=None):
        with self.lock:
            cached = (self._cache_reads and k in domains.CACHED and getattr(self._read_local, 'depth', 0)
                      and not self.db.in_transaction)
            if cached:
                epoch = (self._read_epoch[0], self.db.total_changes)
                if epoch != self._read_epoch:
                    self._read_cache.clear()
                    self._read_epoch = epoch
                # The cache keeps the stored text, so every hit parses its own detached value.
                if k in self._read_cache:
                    text = self._read_cache[k]
                    return default if text is None else json.loads(text)
            r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
            if cached:
                self._read_cache[k] = r["v"] if r else None
        return json.loads(r["v"]) if r else default

    def set(self, k, v):
        with self.transaction():
            self.db.execute("INSERT OR REPLACE INTO kv(k,v) VALUES (?,?)", (k, json.dumps(v)))

    @contextmanager
    def transaction(self):
        """The store's lock and one transaction, for repository calls that commit together.

        The functions in ``pokesim.state`` take the handle it yields. An exception rolls it back.
        Inside a transaction this thread already holds, it joins that one: it neither commits nor
        rolls back, and only the outermost transaction does.
        """
        with self.lock:
            if self._depth:
                self._depth += 1
                try:
                    yield self.db
                finally:
                    self._depth -= 1
                return
            self._depth = 1
            try:
                with self.db:
                    yield self.db
            finally:
                self._depth = 0

    @contextmanager
    def hook_transaction(self, hook):
        """``transaction`` for what a game hook saw. A busy database drops the write instead of raising.

        Raised out of the hook, the busy error failed the tick and lost the write anyway. Dropped, it is
        logged with the hook's name and counted in ``dropped_writes``, which the line prints. Nothing
        keeps it to write later (docs/design/store-busy-writes.md section 4).
        """
        try:
            with self.transaction() as db:
                yield db
        except sqlite3.OperationalError as error:
            if not schema.busy(error):
                raise
            self.dropped_writes += 1
            log.warning('The %s hook dropped its write to %s, since the database stayed busy. %d dropped in this store',
                        hook, self.dir.name, self.dropped_writes)

    @contextmanager
    def reading(self):
        """The store's lock, for repository reads that must agree with each other."""
        with self.lock:
            yield self.db

    @contextmanager
    def durable(self):
        """One write transaction that is on the disk when it ends.

        It starts with ``BEGIN IMMEDIATE``, so no other writer can come between its reads and its
        writes, and commits under ``synchronous=FULL``. The connection's own setting comes back after.
        An exception rolls the whole transaction back. It cannot run inside another transaction.
        """
        with self.lock:
            if self._depth:
                raise RuntimeError('A durable transaction cannot run inside another store transaction')
            previous = self.db.execute('PRAGMA synchronous').fetchone()[0]
            self.db.execute('PRAGMA synchronous=FULL')
            self._depth = 1
            try:
                self.db.execute('BEGIN IMMEDIATE')
                try:
                    yield self.db
                except BaseException:
                    self.db.rollback()
                    raise
                self.db.commit()
            finally:
                self._depth = 0
                self.db.execute(f'PRAGMA synchronous={int(previous)}')

    def restart(self, generation, values):
        """Start the adventure's next game, all of it or none of it.

        One durable transaction empties every domain a restart of this generation resets and every
        domain a reload rewinds, and writes ``values`` in their place: the fresh rows the trackers
        and the emulator start the new game with. A reset row with no value in ``values`` is deleted,
        as a new adventure never had it. The same transaction sets ``restart-pending-v1``. After the
        commit the old game's autosaves go and the marker clears. A crash before the commit leaves
        the old game whole, and one after it starts the new game whole when the store opens again.
        The goal watch forgets the old game under the same lock as the commit, so a page never reads the old
        hunt with the new game's counts.
        """
        if self.read_only:
            raise PermissionError('A stopped adventure is read only')
        reset = domains.restarted(generation)
        unknown = set(values) - {domain.key for domain in reset if domain.kind == domains.KEY}
        if unknown:
            raise ValueError(f'A restart does not reset {sorted(unknown)}')
        with self.lock:
            with self.durable() as db:
                for domain in reset:
                    if domain.kind == domains.TABLE:
                        db.execute(f'DELETE FROM {domain.key}')
                    elif domain.kind == domains.PREFIX:
                        db.execute('DELETE FROM kv WHERE substr(k, 1, ?) = ?', (len(domain.key), domain.key))
                    elif domain.key in values:
                        db.execute('INSERT OR REPLACE INTO kv(k,v) VALUES (?,?)',
                                   (domain.key, json.dumps(values[domain.key])))
                    else:
                        db.execute('DELETE FROM kv WHERE k=?', (domain.key,))
                db.execute('INSERT OR REPLACE INTO kv(k,v) VALUES (?,?)', (domains.RESTART_PENDING, json.dumps(True)))
            if self.goal_watch is not None:
                self.goal_watch.restart()
        self._finish_restart()

    def _finish_restart(self):
        """Drop the old game's autosaves, then clear the marker the restart left for this step."""
        self.checkpoints.drop_autosaves()
        with self.transaction():
            self.db.execute('DELETE FROM kv WHERE k=?', (domains.RESTART_PENDING,))

    def _kept(self, name, read):
        """``read(self.db)``, reused until this connection writes or another connection commits.

        The epoch is the one observation_reads uses, so a kept value always equals a fresh read. Reads in
        a transaction always query SQLite. ``read`` must return a value no caller changes. A Gen II PC
        decision asks for the trade settings and the League marks once per boxed egg, and each read
        scans a whole table.
        """
        with self.lock:
            if not self._cache_reads or self.db.in_transaction:
                return read(self.db)
            epoch = (self.db.execute('PRAGMA data_version').fetchone()[0], self.db.total_changes)
            kept = self._kept_reads.get(name)
            if kept is None or kept[0] != epoch:
                kept = self._kept_reads[name] = (epoch, read(self.db))
            return kept[1]

    def trade_preferences(self):
        """The saved trade settings (trade.preferences.read), as new dicts on every call."""
        from .state import kv
        from .trade.preferences import PREFIX, parse
        return parse(self._kept('trade_preferences', lambda db: tuple(map(tuple, kv.starting(db, PREFIX)))))

    def trade_partners(self):
        """Trainer ids of linked adventures, whose Pokémon a release may let go like the player's own."""
        # A release decision asks on every step while storage is tight, so the set is read once and
        # kept until add_trade_partners changes it.
        cached = getattr(self, '_trade_partners', None)
        if cached is not None:
            return cached
        from .trade.partners import read
        with self.lock:
            self._trade_partners = read(self.db)
            return self._trade_partners

    def add_trade_partners(self, ids):
        from .trade.partners import add
        with self.transaction():
            self._trade_partners = add(self.db, ids)
            return self._trade_partners

    def league_marks(self, generation=1):
        """The marks of every League reward delivered so far (rewards.marks)."""
        from . import rewards
        return self._kept(('league_marks', generation), lambda db: rewards.marks(db, generation))

    def release_requests(self):
        """The owner's pending PC releases: trade identity to 'release', or pcvalue.LAST_COPY when the
        confirm named a last copy."""
        return dict(self.get('release_requests', {}) or {})

    def _change_release_requests(self, change):
        with self.transaction():
            row = self.db.execute("SELECT v FROM kv WHERE k='release_requests'").fetchone()
            requests = dict(json.loads(row["v"]) if row else {})
            changed = change(dict(requests))
            if changed != requests:
                self.db.execute("INSERT OR REPLACE INTO kv(k,v) VALUES ('release_requests',?)", (json.dumps(changed),))
            return changed

    def set_release_request(self, key, value):
        """Add a release request, or drop it when ``value`` is empty."""
        return self._change_release_requests(
            lambda requests: {**requests, key: value} if value else {k: v for k, v in requests.items() if k != key})

    def prune_release_requests(self, held):
        """Drop requests for Pokémon no longer held, once their release is done."""
        return self._change_release_requests(
            lambda requests: {key: value for key, value in requests.items() if key in held})

    def pc_favor(self):
        """The Favor shiny or Favor DVs setting from the PC tab, or None."""
        value = self.get('pc_favor')
        return value if value in ('shiny', 'dvs') else None

    def note_floor_refusal(self, floor):
        """Add one to the count of hunts ``floor`` refused that the price ranked above the decision's pick.

        A hunt's price weighs the chance a copy that passes turns up (planning.values.hunt_catch), so the
        floors that refuse an unlikely hunt, Gen I's PASS_FLOOR and Gen II's REFUSED_BELOW, are backstops.
        The count says how often one still decides a pick."""
        with self.transaction():
            counts = self.get(FLOOR_REFUSALS) or {}
            counts[floor] = counts.get(floor, 0) + 1
            self.set(FLOOR_REFUSALS, counts)

    def attach(self, policy, generation=1):
        """Give a policy the stored trade settings, the release inputs pcvalue reads, its boss losses, the
        progress monitor's tables (runtime.supervision.Tables) and the hunt floors' refusal count."""
        from .planning.losses import Losses
        from .runtime.supervision import Tables
        policy.losses = Losses(self)
        policy.monitor_tables = Tables(self)
        from .trade.preferences import merged
        # Policies look settings up by family key, so a twin's own setting is folded into it.
        policy.trade_preferences = lambda: merged(self.trade_preferences())
        policy.trade_partners = self.trade_partners
        policy.league_marks = lambda: self.league_marks(generation)
        policy.release_requests = self.release_requests
        policy.prune_release_requests = self.prune_release_requests
        policy.pc_favor = self.pc_favor
        policy.floor_refused = self.note_floor_refusal

    def upgrade_trade_preferences(self, collection):
        """Move trade settings saved under older trainer and DV keys, once per process.

        ``collection`` returns every held Pokémon record. It is only called until the move
        has run, and at most once every TRADE_KEY_RETRY_SECONDS while it waits for a readable
        collection, so the emulators can offer it on every observed frame.
        """
        if getattr(self, '_trade_keys_current', False):
            return
        now = time.monotonic()
        if now < getattr(self, '_trade_keys_retry_at', 0):
            return
        from .trade.preferences import upgrade
        with self.transaction():
            self._trade_keys_current = upgrade(self.db, collection())
        self._trade_keys_retry_at = now + TRADE_KEY_RETRY_SECONDS

    def set_trade_preference(self, key, value):
        self.set_trade_preferences({key: value})

    def set_trade_preferences(self, changes):
        """Write several trade settings at once, {key: setting, or None to remove it}."""
        from pokecore.identity import legacy
        from .trade.preferences import LEGACY, PREFIX, sync_legacy
        with self.transaction():
            hold = self.db.execute("SELECT v FROM kv WHERE k='trade_hold'").fetchone()
            if hold and json.loads(hold[0]):
                raise ValueError('An exchange is in progress. Try again when it finishes.')
            for key, value in changes.items():
                if value is None:
                    self.db.execute('DELETE FROM kv WHERE k=?', (PREFIX + key,))
                    continue
                # One setting per Pokémon and no lock order: Can trade, Prefer to trade or Never trade.
                value = {**value, 'state': LEGACY.get(value['state'], value['state'])}
                self.db.execute('INSERT OR REPLACE INTO kv(k,v) VALUES (?,?)',
                                (PREFIX + key, json.dumps(value)))
            for old in {legacy(key) for key in changes if key != legacy(key)}:
                sync_legacy(self.db, old)

    # --- save states ---
    def autosave_path(self) -> Path:
        return self.checkpoints.autosave_path()

    def autosaves(self) -> list[Path]:
        return self.checkpoints.autosaves()

    def latest_state(self) -> Path | None:
        return self.checkpoints.latest_state()

    def prune_autosaves(self, keep: int):
        self.checkpoints.prune_autosaves(keep)

    def state_path(self, name: str) -> Path | None:
        return self.checkpoints.state_path(name)

    atomic_write = staticmethod(CheckpointStore.atomic_write)

    def write_checkpoint(self, state: bytes, metadata: dict, name: str | None = None, compress=False) -> Path:
        if self.read_only:
            raise PermissionError('A stopped adventure is read only')
        return self.checkpoints.write_checkpoint(state, metadata, name, compress=compress)

    def checkpoint_metadata(self, path: Path) -> dict | None:
        return self.checkpoints.checkpoint_metadata(path)

    def keep_as(self, path: Path, name: str):
        self.checkpoints.keep_as(path, name)

    def held(self, path: Path, replaced: str):
        return self.checkpoints.held(path, replaced)

    def write_stall_bundle(self, state: bytes, metadata: dict, report: dict, png: bytes | None,
                           before: Path | None, keep: int, segments=()) -> Path:
        """Keep a stall bundle, and a row for it that stays when the folder is pruned."""
        folder = self.checkpoints.write_stall_bundle(state, metadata, report, png, before, keep, segments)
        stall_truth.bundle(self, folder, report)
        return folder

    def prune_events(self, days: int) -> int:
        """Delete routine entries older than ``days`` with their files, and return how many went.

        Milestones stay, since ``prune_milestone_saves`` and ``prune_milestone_shots`` already bound their files.
        """
        if days <= 0:
            return 0
        cutoff = time.time() - days * 86400
        old = "ts < ? AND NOT (notable=1 AND priority>=?)"
        with self.transaction():
            rows = self.db.execute(f"SELECT id, shot, state FROM events WHERE {old}",
                                   (cutoff, MILESTONE_PRIORITY)).fetchall()
            self.db.execute(f"DELETE FROM events WHERE {old}", (cutoff, MILESTONE_PRIORITY))
        for row in rows:
            for path in self._attachment_files(row, ("shot", "state")):
                path.unlink(missing_ok=True)
        return len(rows)

    def _attachment_files(self, row, columns):
        """The files ``columns`` of an event row name, with the manifest beside its save."""
        folders = {"shot": self.shots, "state": self.states}
        names = [(folders[column], row[column]) for column in columns]
        if "state" in columns and row["state"]:
            names.append((self.states, str(Path(row["state"]).with_suffix(".json"))))
        return [directory / name for directory, name in names if name and Path(name).name == name]

    def prune_attachments(self, keep: int) -> int:
        """Keep the screenshot and save of only the newest ``keep`` routine entries, and return how many lost theirs.

        Milestones are left to ``prune_milestone_saves`` and ``prune_milestone_shots``, and every entry keeps its
        text. The oldest go first.
        """
        routine = "(shot IS NOT NULL OR state IS NOT NULL) AND NOT (notable=1 AND priority>=?)"
        return self._clear_oldest(routine, (MILESTONE_PRIORITY,), keep, ("shot", "state"))

    def prune_milestone_saves(self, keep: int) -> int:
        """Keep the save of only the newest ``keep`` repeat milestones, and return how many lost theirs.

        The oldest save of each kind of milestone stays forever, so each badge, each new Pokédex entry,
        the first win over each trainer, the first evolution of each species and the first League victory
        can still be loaded. A kind is ``MILESTONE_KIND``: the entry's type and title, except that every
        League victory is one kind and each evolution's kind is its species pair.
        The journal only loses the rewind on old repeats.
        """
        return self._clear_repeats("state", keep)

    def prune_milestone_shots(self, keep: int) -> int:
        """Keep the screenshot of only the newest ``keep`` repeat milestones, and return how many lost theirs.

        As ``prune_milestone_saves`` does for saves, the oldest screenshot of each kind of milestone stays
        forever. An old repeat keeps its text, and the journal shows it with no screen.
        """
        return self._clear_repeats("shot", keep)

    def _clear_repeats(self, column: str, keep: int) -> int:
        """Clear ``column`` on the oldest repeat milestones past the newest ``keep``, leaving each kind's first."""
        milestone = "notable=1 AND priority>=?"
        firsts = f"SELECT MIN(id) FROM events WHERE {column} IS NOT NULL AND {milestone} GROUP BY {MILESTONE_KIND}"
        repeats = f"{column} IS NOT NULL AND {milestone} AND id NOT IN ({firsts})"
        return self._clear_oldest(repeats, (MILESTONE_PRIORITY, MILESTONE_PRIORITY), keep, (column,))

    def _clear_oldest(self, where: str, params: tuple, keep: int, columns: tuple) -> int:
        """Clear ``columns`` and remove their files on the oldest entries matching ``where`` past the newest ``keep``.

        ``0`` keeps all. Files go before the row forgets them, so an interrupted pass leaves a row naming
        a missing file, which the journal already treats as having none, and never a file that no row names.

        This runs inside the adventure's own process, which holds its runtime lock. Backups, restores
        and deletions take the app's maintenance guard and stop the adventure before touching its
        files, so they never overlap. ``self.lock`` keeps a new entry from landing mid pass.

        One call clears at most ``ATTACHMENT_ROUND`` entries. The autosave calls it on the game thread,
        so the first pass over a long adventure spreads over its next autosaves instead of stopping the game.
        """
        if keep <= 0:
            return 0
        with self.lock:
            total = self.db.execute(f"SELECT COUNT(*) FROM events WHERE {where}", params).fetchone()[0]
            if total <= keep:
                return 0
            rows = self.db.execute(f"SELECT id, {', '.join(columns)} FROM events WHERE {where} ORDER BY id LIMIT ?",
                                   (*params, min(total - keep, ATTACHMENT_ROUND))).fetchall()
            cleared = []
            for row in rows:
                try:
                    for path in self._attachment_files(row, columns):
                        path.unlink(missing_ok=True)
                except OSError:
                    log.exception("Cannot remove the attachments of event %d", row["id"])
                    continue
                cleared.append((row["id"],))
            with self.transaction():
                self.db.executemany(f"UPDATE events SET {', '.join(f'{column}=NULL' for column in columns)} "
                                    "WHERE id=?", cleared)
            return len(cleared)

    def prune_reward_results(self, min_age: float = 3600) -> int:
        """Remove the saves of custom rewards and purchases that are finished, and return how many went.

        Each one writes an uncompressed 167 KB ``result.state`` that only crash recovery of the pending
        reward reads, and it used to be kept forever. The pending reward's folder and any folder newer
        than ``min_age`` seconds, which may be one being staged, are left alone.
        """
        root = self.dir / "custom-rewards"
        if not root.is_dir():
            return 0
        pending = self.get(domains.PENDING_REWARD) or {}
        keep = pending.get("id") if pending.get("phase") != "complete" else None
        cutoff = time.time() - min_age
        removed = 0
        for folder in root.iterdir():
            try:
                if folder.name == keep or not folder.is_dir() or folder.stat().st_mtime > cutoff:
                    continue
                shutil.rmtree(folder)
                removed += 1
            except OSError:
                log.exception("Cannot remove the finished custom reward %s", folder.name)
        return removed

    def close(self):
        with self.lock:
            self.db.close()
