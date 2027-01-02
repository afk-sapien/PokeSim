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
from .state import domains, journal, schema

log = logging.getLogger(__name__)

TRADE_KEY_RETRY_SECONDS = 30
# A notable entry at this priority or above is a milestone. The first of each kind keeps its screenshot
# and save forever, repeats only for the newest few.
MILESTONE_PRIORITY = 4
# A milestone's kind is its type and title, except where the title holds a count (the League) or a
# nickname (evolutions, by species pair). Old evolution entries have no pair.
MILESTONE_KIND = ("type, CASE WHEN type='champion' THEN '' "
                  "WHEN type='evolve' AND json_valid(detail) THEN COALESCE(json_extract(detail, '$.species'), title) "
                  "ELSE title END")
# The most entries one prune clears. It runs on the game thread, so a backlog clears over several autosaves.
ATTACHMENT_ROUND = 500


def kept(read):
    """``read(store)``, reused until the database changes (Store._kept).

    Only for a reader of the database and the fixed config, whose value no caller changes.
    """
    @functools.wraps(read)
    def reader(store):
        return store._kept(reader, lambda db: read(store))
    return reader


def _parse(k, text):
    """Its own function, so the work count sees each parse."""
    return json.loads(text)


class Store:
    def __init__(self, data_dir: Path, *, read_only=False):
        self.dir = Path(data_dir)
        self.shots = self.dir / "shots"
        self.states = self.dir / "states"
        # A stopped adventure's pages work on a copy of the database in memory, so what a restore and the
        # trackers' setup write never reaches the disk.
        self.read_only = read_only
        # The running emulator's PlayClock frames and goal watch. None where none runs.
        self.clock = None
        self.goal_watch = None
        # Re-entrant: a transaction's own thread may read, and a write there joins the transaction.
        self.lock = threading.RLock()
        # Transaction nesting depth. Only the holder of self.lock changes it.
        self._depth = 0
        # key: (text, the value ``read`` parsed from it).
        self._parsed = {}
        self._kept_reads = {}
        self._cache_reads = os.environ.get('POKESIM_EXPERIMENT_READ_CACHE', '1') != '0'
        # Counted by hook_transaction.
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
            # Migrates the copy only, never the file.
            schema.migrate(self.db)
            self.db.row_factory = sqlite3.Row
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
        # A restart was cut off before the old game's autosaves were gone. Finish it before anything
        # restores, or the old game resumes.
        if self.db.execute('SELECT 1 FROM kv WHERE k=?', (domains.RESTART_PENDING,)).fetchone():
            self._finish_restart()
        self._fill_missing()

    def _fill_missing(self):
        # Each must be safe to run on every start.
        with self.db:
            progress.backfill(self.db)
            from .activity_ledger import initialize as initialize_activity
            initialize_activity(self.db)
            from .trade_statistics import initialize as initialize_trade_statistics
            initialize_trade_statistics(self.db)
            adventure_counters.initialize(self.db)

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
                        path = self.states / state
                        if manifest is None:
                            # A rewind loads a state without a manifest unchecked, and refuses it while a
                            # trade or reward barrier stands.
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
        with self.lock:
            path = self.shots / f"{eid}.png"
            partial = path.with_suffix(".png.tmp")
            partial.write_bytes(png)
            partial.replace(path)
            with self.transaction():
                self.db.execute("UPDATE events SET shot=? WHERE id=?", (path.name, eid))

    def events(self, limit=50, notable_only=False, types=None, before=None, min_priority=None, on_page=False) -> list[dict]:
        """The newest entries. ``on_page`` leaves out those no page shows (journal.ON_PAGE)."""
        q, args = "SELECT * FROM events", []
        conds = [journal.ON_PAGE] if on_page else []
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

    def get(self, k, default=None):
        """A value of the caller's own, which it may change."""
        with self.lock:
            r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return _parse(k, r["v"]) if r else default

    def read(self, k, default=None):
        """Every reader shares the value, so no caller may change it or anything inside it."""
        with self.lock:
            r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
            if r is None:
                self._parsed.pop(k, None)
                return default
            found = self._parsed.get(k)
            if found is None or found[0] != r["v"]:
                found = self._parsed[k] = (r["v"], _parse(k, r["v"]))
            return found[1]

    def set(self, k, v):
        with self.transaction():
            self.db.execute("INSERT OR REPLACE INTO kv(k,v) VALUES (?,?)", (k, json.dumps(v)))

    @contextmanager
    def transaction(self):
        """The store's lock and one transaction. An exception rolls it back.

        Inside a transaction this thread already holds it joins that one, and only the outermost
        commits or rolls back.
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
        """``transaction`` for a game hook. A busy database drops the write and logs it, since an error raised
        out of a hook fails the emulator tick (docs/design/store-busy-writes.md section 4)."""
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
        """The store's lock, for reads that must agree with each other."""
        with self.lock:
            yield self.db

    @contextmanager
    def durable(self):
        """One write transaction that is on the disk when it ends. It cannot run inside another.

        ``BEGIN IMMEDIATE`` keeps other writers from coming between its reads and its writes.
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

        ``values`` replaces the rows a restart resets, and a reset row missing from it is deleted. The same
        durable transaction sets ``restart-pending-v1``, so a crash before the commit leaves the old game
        whole, and one after it finishes the restart when the store opens again. The goal watch forgets the
        old game under the same lock, so a page never reads the old hunt with the new game's counts.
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
        """The autosaves must be gone before the marker clears. The request queue goes on in the new game."""
        from .planning import queue
        self.checkpoints.drop_autosaves()
        with self.transaction():
            if kept := self.get(queue.KEY):
                self.set(queue.KEY, queue.settled(queue.Queue.from_dict(kept)).to_dict())
            self.db.execute('DELETE FROM kv WHERE k=?', (domains.RESTART_PENDING,))

    def epoch(self):
        """Two equal values mean the database held the same rows. None in a transaction or with the read cache off."""
        with self.lock:
            if not self._cache_reads or self.db.in_transaction:
                return None
            return self.db.execute('PRAGMA data_version').fetchone()[0], self.db.total_changes

    def _kept(self, name, read):
        """``read(self.db)``, reused until the epoch moves. ``read`` must return a value no caller changes."""
        with self.lock:
            epoch = self.epoch()
            if epoch is None:
                return read(self.db)
            kept = self._kept_reads.get(name)
            if kept is None or kept[0] != epoch:
                kept = self._kept_reads[name] = (epoch, read(self.db))
            return kept[1]

    def trade_preferences(self):
        """The owner's settings and the marks of recent arrivals, new dicts on every call."""
        from .state import kv
        from .trade import friends
        from .trade.preferences import PREFIX, parse
        rows, arrivals = self._kept('trade_preferences', lambda db: (
            tuple(map(tuple, kv.starting(db, PREFIX))), friends.read(db)))
        return friends.marked(parse(rows), arrivals)

    def trade_partners(self):
        """Trainer ids of linked adventures, whose Pokémon a release may let go like the player's own."""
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
        from . import rewards
        return self._kept(('league_marks', generation), lambda db: rewards.marks(db, generation))

    def league_wins(self, generation=1):
        from . import league_partners
        from .gen2 import league
        return self._kept(('league_wins', generation), (league_partners if generation == 1 else league).won)

    def release_requests(self):
        """Trade identity to 'release', or to pcvalue.LAST_COPY when the owner confirmed a last copy."""
        return dict(self.read('release_requests') or {})

    def _change_release_requests(self, change):
        with self.transaction():
            row = self.db.execute("SELECT v FROM kv WHERE k='release_requests'").fetchone()
            requests = dict(json.loads(row["v"]) if row else {})
            changed = change(dict(requests))
            if changed != requests:
                self.db.execute("INSERT OR REPLACE INTO kv(k,v) VALUES ('release_requests',?)", (json.dumps(changed),))
            return changed

    def _refuse_during_exchange(self):
        """Ask inside the transaction that writes, so an exchange cannot begin between the two."""
        hold = self.db.execute("SELECT v FROM kv WHERE k='trade_hold'").fetchone()
        if hold and json.loads(hold[0]):
            raise ValueError('An exchange is in progress. Try again when it finishes.')

    def set_release_request(self, key, value):
        """An empty ``value`` drops the request."""
        def change(requests):
            if not value:
                return {k: v for k, v in requests.items() if k != key}
            self._refuse_during_exchange()
            return {**requests, key: value}
        return self._change_release_requests(change)

    def prune_release_requests(self, held):
        return self._change_release_requests(
            lambda requests: {key: value for key, value in requests.items() if key in held})

    def attach(self, policy, generation=1):
        from .planning.losses import Losses
        from .runtime.supervision import Tables
        policy.losses = Losses(self)
        policy.monitor_tables = Tables(self)
        from .trade.preferences import merged
        # Policies look settings up by family key, so a twin's own setting is folded into it.
        policy.trade_preferences = lambda: merged(self.trade_preferences())
        policy.trade_partners = self.trade_partners
        policy.league_marks = lambda: self.league_marks(generation)
        policy.league_wins = lambda: self.league_wins(generation)
        policy.release_requests = self.release_requests
        policy.prune_release_requests = self.prune_release_requests
        # One for the store's life, so a new game's policy goes on with the same queue.
        if getattr(self, 'requests', None) is None:
            from .runtime.requests import Requests
            self.requests = Requests(self)
        policy.requests = self.requests
        if getattr(self, 'jobs', None) is None:
            from .runtime.jobs import Jobs
            self.jobs = Jobs(self)
        policy.jobs = self.jobs

    def upgrade_trade_preferences(self, collection):
        """Move trade settings saved under older trainer and DV keys, once per process.

        ``collection`` returns every held Pokémon record. This is cheap to call on every observed frame.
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
        """``changes`` is {key: setting, or None to remove it}."""
        from pokecore.identity import legacy
        from .trade.preferences import LEGACY, PREFIX, sync_legacy
        with self.transaction():
            self._refuse_during_exchange()
            for key, value in changes.items():
                if value is None:
                    self.db.execute('DELETE FROM kv WHERE k=?', (PREFIX + key,))
                    continue
                value = {**value, 'state': LEGACY.get(value['state'], value['state'])}
                self.db.execute('INSERT OR REPLACE INTO kv(k,v) VALUES (?,?)',
                                (PREFIX + key, json.dumps(value)))
            for old in {legacy(key) for key in changes if key != legacy(key)}:
                sync_legacy(self.db, old)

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
        folder = self.checkpoints.write_stall_bundle(state, metadata, report, png, before, keep, segments)
        stall_truth.bundle(self, folder, report)
        return folder

    def prune_events(self, days: int) -> int:
        """Delete routine entries older than ``days`` with their files, and return how many went. Milestones stay."""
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
        folders = {"shot": self.shots, "state": self.states}
        names = [(folders[column], row[column]) for column in columns]
        if "state" in columns and row["state"]:
            names.append((self.states, str(Path(row["state"]).with_suffix(".json"))))
        return [directory / name for directory, name in names if name and Path(name).name == name]

    def prune_attachments(self, keep: int) -> int:
        """Keep the screenshot and save of only the newest ``keep`` routine entries, and return how many lost theirs."""
        routine = "(shot IS NOT NULL OR state IS NOT NULL) AND NOT (notable=1 AND priority>=?)"
        return self._clear_oldest(routine, (MILESTONE_PRIORITY,), keep, ("shot", "state"))

    def prune_milestone_saves(self, keep: int) -> int:
        """Keep the save of only the newest ``keep`` repeat milestones, and return how many lost theirs.

        The first save of each ``MILESTONE_KIND`` stays forever.
        """
        return self._clear_repeats("state", keep)

    def prune_milestone_shots(self, keep: int) -> int:
        """``prune_milestone_saves`` for screenshots."""
        return self._clear_repeats("shot", keep)

    def _clear_repeats(self, column: str, keep: int) -> int:
        milestone = "notable=1 AND priority>=?"
        firsts = f"SELECT MIN(id) FROM events WHERE {column} IS NOT NULL AND {milestone} GROUP BY {MILESTONE_KIND}"
        repeats = f"{column} IS NOT NULL AND {milestone} AND id NOT IN ({firsts})"
        return self._clear_oldest(repeats, (MILESTONE_PRIORITY, MILESTONE_PRIORITY), keep, (column,))

    def _clear_oldest(self, where: str, params: tuple, keep: int, columns: tuple) -> int:
        """Clear ``columns`` and remove their files on the oldest entries matching ``where`` past the newest ``keep``.

        ``0`` keeps all. Files go before the row forgets them, so an interrupted pass never leaves a file
        that no row names. The journal treats a missing file as none.

        Must run in the adventure's own process, which holds its runtime lock, so it never overlaps a
        backup, restore or deletion. ``self.lock`` keeps a new entry from landing mid pass.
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

        Crash recovery of the pending reward reads its ``result.state``, so that folder must stay. So must any
        folder newer than ``min_age`` seconds, which may be one being staged.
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
