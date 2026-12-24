"""Replay journal history through today's stall checks and the typed progress model side by side.

docs/design/goal-system.md, section 12. The input is a read-only copy of an adventures folder,
never a live data folder. Every database opens read-only. The tool reads the journal, the capture
receipts, the progress, progress_events and statistics tables, kv and the stall bundle reports. It
never reads save state and never writes into its input. An adventure replays the progress_events rows
the writers stored when its window holds any, and rows rebuilt from the journal otherwise.
Its quiet checks count raw frames since the last progress, as the frames a healthy hunt was spared
are kept only as one running total in save state, which this tool never reads.

A third model, LedgerChecks, runs the progress ledger of runtime/ledger.py over the same history
(docs/design/progress-and-recovery.md, section 5.2), and the stall_truth rows join the ground truth.
The report counts what section 5.4 asks for beside the old checks.

    python -m pokesim.replay progress run STORES_DIR [STORES_DIR ...] --days 14 --out REPORT_JSON [--labels LABELS_JSON] [--churn-n 10] [--rows stored|reclassified|rebuilt]
    python -m pokesim.replay progress report REPORT_JSON

A labels file is JSON, {"labels": [{"adventure": ID, "start": TS, "end": TS, "stall": true, "note": ""}]}.
A label with "stall": false clears any true stall it overlaps.
"""
import argparse
from bisect import bisect_right
from collections import Counter, deque, namedtuple
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
import json
from pathlib import Path
import re
import sqlite3
import statistics
import sys
import threading
import time
from types import SimpleNamespace
from urllib.parse import quote

from pokesim import config, progress_events, state
from pokesim.planning.league import LEAGUE
from pokesim.progress_events import HOUR, JOURNAL, NET
from pokesim.runtime.achievement import Achievements, durable
from pokesim.runtime.ledger import INTERVAL, LAST_RUNG, LIMIT, ProgressLedger
from pokesim.runtime.reload import FRAMES_PER_SECOND
from pokesim.runtime.supervision import STALL_TITLE
from pokesim.stalls import (ALERT_GAME_MINUTES, FRAMES_PER_GAME_MINUTE, GEN1_HELD_RISE, LOOP_EVENTS, LOOP_LIMIT,
                            REAL_PROGRESS, LossLoop, LoopGuard, StallWatch, _RECEIVED, _RELEASED, species_key)

GEN2 = frozenset({'gold', 'silver', 'crystal'})
# The stall clock moves on a new high in badges, event flags, Pokédex entries, areas, experience or
# League wins (Supervisor.progressed, from _note_progress in both emulators). The journal shows these
# entries for them, and a rise in owned comes from the progress table.
NEW_HIGH = frozenset({'badge', 'champion', 'map', 'level', 'trainer', 'hatch', 'item'})
# The guard checks run about once a minute.
TICK = 60
# A gap with no journal entry, receipt or statistics bucket this long means the worker was stopped.
GAP = 75 * 60
# Replay starts this long before the window, so the checks are warm when it opens.
WARMUP = 86400
# Checkpoints per course, as each course's description says.
COURSES = {'Kanto': 11, 'Johto': 10}
MARATHON = re.compile(r'^(Kanto|Johto) Marathon (is on!|finished!|called off)')
GAME_HOURS = re.compile(r'^Stuck\? (\d+) game hours without progress')
REAL_MINUTES = re.compile(r'after (\d+) real minutes')
# The reload report's title, and the one Gold, Silver and Crystal wrote at the second reload before one
# reload ladder served every game.
RELOADED = (STALL_TITLE, 'Stuck? The adventure had to reload twice')
GAVE_UP = re.compile(r'^Gave up on ')
HATCHED = re.compile(r'^(.+?) hatched from its Egg')
PLAYTIME = re.compile(r'^(\d+):(\d\d):(\d\d)$')
# The League's rooms in both generations, and Red's room at Mt. Silver, as the journal names them.
LEAGUE_ROOM = re.compile(r"^(Lorelei|Bruno|Agatha|Lance|Will|Koga|Karen|Champion)'s Room$")
RED_ROOM = 'Silver Cave Room 3'
# A badge entry's title names the badge: "Beat Brock! Got the Boulder Badge" or "Earned the Rising Badge".
BADGE = re.compile(r'the (\w+) Badge')
# The badge bits in order: Kanto's are bits 0 to 7 in Red, Blue and Yellow and bits 8 to 15 after
# Johto's in Gold, Silver and Crystal.
KANTO_BADGES = ('boulder', 'cascade', 'thunder', 'rainbow', 'soul', 'marsh', 'volcano', 'earth')
JOHTO_BADGES = ('zephyr', 'hive', 'plain', 'fog', 'mineral', 'storm', 'glacier', 'rising')
GREW = re.compile(r'^(.+?) grew to level (\d+)')

Entry = namedtuple('Entry', 'id ts type title body map playtime')
# A stall_truth row, its detail_json read.
Truth = namedtuple('Truth', 'id frame ts kind source detail')
# The row kinds that change how many Pokémon a run holds.
HELD = {'catch': 1, 'receive': 1, 'release': -1}


@dataclass(frozen=True)
class Row:
    """A rebuilt progress_events row. ``key`` is a receive or release row's species, or 'level' for a
    level gain, and ``ident`` a stored row's goal, species, identity and score."""
    ts: float
    frame: float
    kind: str
    net: int
    key: str = ''
    ident: str = ''


@dataclass
class Episode:
    """A true stall, from its start to the moment something reported it."""
    start_ts: float
    start_frame: float
    end_ts: float
    end_frame: float
    sources: list = field(default_factory=list)


@dataclass(frozen=True)
class Flag:
    ts: float
    frame: float
    check: str
    # The frame of the last progress before a quiet check's flag, which starts its quiet stretch, or None.
    since: float | None = None
    # The ledger's rung for a ledger flag, or None.
    rung: int | None = None


@dataclass
class Alarm:
    """What a reader would see: the first flag, and the frames from the start of its quiet stretch, or
    the flag itself, to the last flag that joined it. ``top`` is the highest rung of its ledger flags."""
    first: Flag
    start: float
    end: float
    top: int = 0


@dataclass
class Adventure:
    id: str
    version: str
    events: list
    receipts: list
    progress: list
    shiny: list
    stats: list
    bundles: list
    shadow_rows: int = 0
    # The progress_events rows the writers stored: (ts, frame, kind, species, net, rewound, goal, identity, score).
    stored: list = field(default_factory=list)
    # The stall_truth rows, oldest first, and how many encounter_counts rows the store holds.
    truth: list = field(default_factory=list)
    encounter_rows: int = 0

    @property
    def gen2(self):
        return self.version in GEN2


def connect(path):
    """Open the app database read-only, so a replay can never change its input. An adventure's own
    database opens with ``state.connect``, which also checks its schema version."""
    return sqlite3.connect(f'file:{quote(str(path))}?mode=ro', uri=True)


def load(folder):
    """Read one adventure folder."""
    folder = Path(folder)
    meta = json.loads((folder / 'adventure.json').read_text(encoding='utf-8')) if (folder / 'adventure.json').exists() else {}
    db = state.connect(folder / 'pokesim.sqlite', read_only=True)
    try:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

        def rows(table, sql):
            return db.execute(sql).fetchall() if table in tables else []
        has = {row[1] for row in db.execute('PRAGMA table_info(events)')} if 'events' in tables else set()
        detail = "WHEN type = 'trade' THEN COALESCE(detail, '') " if 'detail' in has else ''
        events = [Entry(*row) for row in rows('events', (
            f"SELECT id, ts, type, title, CASE WHEN type = 'stall' THEN body {detail}"
            "ELSE '' END, map, playtime FROM events ORDER BY id"))]
        receipts = rows('capture_receipts', 'SELECT recorded_at, fingerprint, dex FROM capture_receipts ORDER BY recorded_at')
        columns = {row[1] for row in db.execute('PRAGMA table_info(progress)')} if 'progress' in tables else set()
        extra = ', '.join(name if name in columns else '0' for name in ('level100', 'perfect'))
        progress = rows('progress', f'SELECT ts, badges, owned, league, {extra} FROM progress ORDER BY ts')
        # An older shiny ledger keeps no times, so its shiny Pokémon cannot be placed.
        dated = 'shiny_receipts' in tables and 'ts' in {row[1] for row in db.execute('PRAGMA table_info(shiny_receipts)')}
        shiny = rows('shiny_receipts' if dated else '',"SELECT ts, dex FROM shiny_receipts WHERE kind = 'acquired' AND ts IS NOT NULL ORDER BY ts")
        stats = []
        for ts, data in rows('statistics_history', 'SELECT ts, data FROM statistics_history ORDER BY bucket'):
            frames = json.loads(data).get('active_frames')
            if isinstance(frames, (int, float)):
                stats.append((ts, frames))
        written = {row[1] for row in db.execute('PRAGMA table_info(progress_events)')} if 'progress_events' in tables else set()
        undone = 'rewound' if 'rewound' in written else '0'
        noted = ', '.join(name if name in written else 'NULL' for name in ('goal', 'identity', 'score'))
        stored = rows('progress_events', f'SELECT ts, frame, kind, species, net, {undone}, {noted} FROM progress_events '
                                         'ORDER BY id')
        truth = []
        for *head, detail in rows('stall_truth', 'SELECT id, frame, ts, kind, source, detail_json FROM stall_truth '
                                                 'ORDER BY id'):
            try:
                detail = json.loads(detail or '{}')
            except ValueError:
                detail = {}
            truth.append(Truth(*head, detail if isinstance(detail, dict) else {}))
        encounters = rows('encounter_counts', 'SELECT COUNT(*) FROM encounter_counts')
    finally:
        db.close()
    bundles = []
    for path in sorted((folder / 'stalls').glob('stall-*/report.json')):
        try:
            report = json.loads(path.read_text(encoding='utf-8'))
            ts = time.mktime(time.strptime(path.parent.name[6:], '%Y%m%dT%H%M%SZ')) - time.timezone
        except (ValueError, OSError):
            continue
        bundles.append((ts, report.get('quiet_game_minutes'), report.get('quiet_real_minutes')))
    return Adventure(meta.get('id', folder.name), meta.get('version', ''), events, receipts, progress, shiny, stats,
                     bundles, len(stored), stored, truth, encounters[0][0] if encounters else 0)


class Axis:
    """PlayClock frames by wall time. Between two anchors frames run evenly, outside them at full speed."""

    def __init__(self, points, name):
        self.ts, self.frames, self.name = [], [], name
        for ts, frames in sorted(points):
            if self.frames and frames < self.frames[-1]:
                continue
            self.ts.append(ts)
            self.frames.append(frames)

    def __call__(self, ts):
        if not self.ts:
            return ts * 60
        i = bisect_right(self.ts, ts)
        if i == 0:
            return self.frames[0] - (self.ts[0] - ts) * 60
        if i == len(self.ts):
            return self.frames[-1] + (ts - self.ts[-1]) * 60
        (t0, f0), (t1, f1) = (self.ts[i - 1], self.frames[i - 1]), (self.ts[i], self.frames[i])
        return f0 + (f1 - f0) * (ts - t0) / (t1 - t0) if t1 > t0 else f1

    def when(self, frame):
        """The wall time of ``frame``, the inverse of a call."""
        if not self.frames:
            return frame / 60
        i = bisect_right(self.frames, frame)
        if i == 0:
            return self.ts[0] - (self.frames[0] - frame) / 60
        if i == len(self.frames):
            return self.ts[-1] + (frame - self.frames[-1]) / 60
        (t0, f0), (t1, f1) = (self.ts[i - 1], self.frames[i - 1]), (self.ts[i], self.frames[i])
        return t0 + (t1 - t0) * (frame - f0) / (f1 - f0) if f1 > f0 else t1


def axis_for(adventure, start, end):
    """The statistics history's active frames where they cover the window, else the cartridge's play time."""
    times = [entry.ts for entry in adventure.events if start <= entry.ts <= end]
    stats = adventure.stats
    if len(stats) >= 2 and times and sum(stats[0][0] <= t <= stats[-1][0] for t in times) >= 0.8 * len(times):
        return Axis(stats, 'statistics')
    cap = 999 if adventure.gen2 else 255
    clock = []
    for entry in adventure.events:
        match = PLAYTIME.match(entry.playtime or '')
        if match and int(match[1]) < cap:
            clock.append((entry.ts, (int(match[1]) * 3600 + int(match[2]) * 60 + int(match[3])) * 60))
    if len(clock) >= 2:
        return Axis(clock, 'playtime')
    if len(stats) >= 2:
        return Axis(stats, 'statistics')
    return Axis([], 'wall')


def received_key(entry):
    """The species key of a Pokémon that joined, as LoopGuard spells it, or '' when the title names none."""
    if entry.type == 'trade':
        try:
            name = ((json.loads(entry.body or '{}') or {}).get('received') or {}).get('name')
        except ValueError:
            name = None
        return species_key(name) if name else ''
    match = (HATCHED if entry.type == 'hatch' else _RECEIVED).match(entry.title)
    return species_key(match.group(1)) if match else ''


def released_key(entry):
    match = _RELEASED.match(entry.title)
    return species_key(match.group(1)) if match else ''


def constant(name):
    """A map's journal name as its map constant: "Lance's Room" is LANCES_ROOM."""
    return re.sub('[^A-Z0-9]+', '_', (name or '').upper().replace("'", '')).strip('_')


class Readiness:
    """The band a level gain is judged by (planning/readiness.band), rebuilt from the journal.

    The badges and Hall of Fame entries come from the journal, a loss from a blackout in a boss's room
    and the party's best level from the gains seen so far. The tracker also stands in for the
    supervisor's losses, so a loss raises the next boss's target once, as it does live."""

    def __init__(self, gen2):
        # The tables read the game data as they load, so --help works on a machine without it.
        self.badges = self.hall_of_fame = self.top = 0
        self.lost, self.best = Counter(), {}
        if gen2:
            from pokesim.gen2.readiness import BOSS_TABLE
            from pokesim.planning.league import gain_band
            self.hook = lambda snapshot, key, species: gain_band(BOSS_TABLE, snapshot, losses=self)
            self.room = constant
            self.bits = {name: 1 << bit for bit, name in enumerate(JOHTO_BADGES + KANTO_BADGES)}
        else:
            from pokesim.policies.progression import BOSS_TABLE, gain_band
            from pokesim.strategy_data import MAPS
            self.hook = lambda snapshot, key, species: gain_band(snapshot, key, species, losses=self)
            self.room = lambda name: MAPS.get(constant(name))
            self.bits = {name: 1 << bit for bit, name in enumerate(KANTO_BADGES)}
        self.table = BOSS_TABLE

    def levels(self):
        """The bosses lost to, as losses.Losses.levels keys them."""
        return self.lost

    def waits(self):
        """The losses in a row to each gym leader, as losses.Losses.waits keeps them. The League has no waits."""
        return {key: {'losses': lost} for key, lost in self.lost.items() if key != LEAGUE}

    def entry(self, entry):
        if entry.type == 'badge' and (match := BADGE.search(entry.title)):
            bit = self.bits.get(match[1].lower(), 0)
            self.badges |= bit
            self.lost.pop(next((row.key for row in self.table.rows if bit and row.badge == bit), None), None)
        elif entry.type == 'champion':
            self.hall_of_fame += 1
        elif entry.type == 'blackout' and (row := self.table.room(self.room(entry.map))) is not None:
            self.lost[row.key] += 1

    def snapshot(self):
        return SimpleNamespace(badges=self.badges, hall_of_fame_count=self.hall_of_fame,
                               party=(SimpleNamespace(level=self.top, egg=False),))

    def gain(self, who, level, key=None, species=None):
        """``improve`` when ``who`` reaches a new best ``level`` inside the band, else ``level``, as
        progress_events.gained classes it. ``key`` is the running goal and ``species`` a Pokédex number."""
        self.top = max(self.top, level)
        best = self.best.get(who)
        if best is not None and level <= best:
            return 'level'
        self.best[who] = level
        levels = self.hook(self.snapshot(), key, species)
        return 'improve' if levels is not None and levels[0] <= level <= levels[1] else 'level'


def rebuild(adventure, axis):
    """The progress_events rows the new writers would have written, from the journal, receipts and progress table.

    Catches come from the receipts and receives, releases and the STORY kinds from the journal. A new
    owned entry is a dex row, and a new level 100, perfect or shiny Pokémon is an improve row. A
    finished marathon gets one checkpoint row per checkpoint, spread evenly over the race. A level gain
    is an improve row when its Pokémon reaches a new best level inside the band (Readiness).
    """
    rows = []

    def add(ts, kind, key='', net=None):
        rows.append(Row(ts, axis(ts), kind, int(NET[kind] if net is None else net), key))
    obtained = {entry.id for entry in adventure.events if entry.type == 'obtain'}
    items, trainers, race = set(), set(), None
    tracker = Readiness(adventure.gen2)
    for entry in adventure.events:
        tracker.entry(entry)
        kind = JOURNAL.get(entry.type)
        if kind == 'receive':
            add(entry.ts, kind, received_key(entry))
        elif kind == 'release':
            add(entry.ts, kind, released_key(entry))
        elif entry.type == 'badge':
            add(entry.ts, 'badge')
        elif entry.type == 'champion':
            add(entry.ts, 'league')
        elif entry.type == 'map':
            add(entry.ts, 'area')
        elif entry.type == 'item':
            # Only the first of an item is needed. A repeat is a purchase or a pickup of a spare.
            add(entry.ts, 'item', net=entry.title not in items)
            items.add(entry.title)
        elif entry.type == 'trainer' and entry.title not in trainers:
            # A story trainer's first defeat sets its event flag. A rematch sets nothing.
            trainers.add(entry.title)
            add(entry.ts, 'event')
        elif entry.type == 'level' and (match := GREW.match(entry.title)):
            add(entry.ts, tracker.gain(match[1], int(match[2])), 'level')
        elif entry.type in ('level', 'plan'):
            add(entry.ts, entry.type)
        elif entry.type == 'marathon' and (match := MARATHON.match(entry.title)):
            if match[2] == 'is on!':
                race = (entry.ts, COURSES[match[1]])
            elif match[2] == 'finished!' and race:
                begun, points = race
                for point in range(1, points + 1):
                    add(begun + (entry.ts - begun) * point / points, 'checkpoint')
                race = None
            else:
                race = None
    for ts, fingerprint, dex in adventure.receipts:
        if fingerprint.startswith('gift-event:'):
            ref = fingerprint.split(':', 1)[1]
            if not ref.isdigit() or int(ref) not in obtained:
                add(ts, 'receive', f'dex:{dex}')
        else:
            add(ts, 'catch', f'dex:{dex}')
    best = None
    for ts, _badges, owned, _league, level100, perfect in adventure.progress:
        values = (owned or 0, level100 or 0, perfect or 0)
        if best is None:
            best = values
            continue
        for _ in range(values[0] - best[0]):
            add(ts, 'dex')
        for _ in range(max(0, values[1] - best[1]) + max(0, values[2] - best[2])):
            add(ts, 'improve')
        best = tuple(max(a, b) for a, b in zip(values, best))
    for ts, _dex in adventure.shiny:
        add(ts, 'improve')
    rows.sort(key=lambda row: row.ts)
    return rows


def stored_rows(adventure, axis):
    """The progress_events rows the writers stored, in place of the rebuilt ones.

    On a statistics axis each row keeps its own PlayClock frame, the clock that axis reads. A row with
    no frame, or any row on another axis, is placed at its wall time. Receive and release rows key the
    loop check by dex number, and a level gain, which keeps its level as its score, is keyed 'level'. A
    row a reload undid (rewound) counts no net progress."""
    own = axis.name == 'statistics'

    def key(kind, species, level):
        if species is not None and kind in ('receive', 'release'):
            return f'dex:{species}'
        return 'level' if kind in ('level', 'improve') and level is not None else ''
    rows = [Row(ts, float(frame if own and frame is not None else axis(ts)), kind, 0 if rewound else int(net or 0),
                key(kind, species, score), f'{goal}|{species}|{identity}|{score}')
            for ts, frame, kind, species, net, rewound, goal, identity, score in adventure.stored]
    rows.sort(key=lambda row: row.ts)
    return rows


def reclassified(adventure, axis):
    """The stored rows with each level gain classed again by today's band (planning/readiness.band).

    A gain row keeps its goal, species, identity and level, and becomes ``improve`` when the Pokémon
    reaches a new best level inside the band, else ``level``. The band reads the badges, Hall of Fame
    entries and losses from the journal up to the row, and the best level any gain row reached."""
    tracker, entries, at, rows = Readiness(adventure.gen2), adventure.events, 0, []
    for ts, frame, kind, species, net, rewound, goal, identity, level in sorted(adventure.stored, key=lambda r: r[0]):
        while at < len(entries) and entries[at].ts <= ts:
            tracker.entry(entries[at])
            at += 1
        if kind in ('level', 'improve') and level is not None:
            kind = tracker.gain((species, identity), int(level), goal, species)
            net = NET[kind]
        rows.append((ts, frame, kind, species, net, rewound, goal, identity, level))
    return stored_rows(replace(adventure, stored=rows), axis)


def ground_truth(adventure, axis, labels=()):
    """True stalls from the stall alerts and bundles, reload reports, give-ups, stall_truth rows and labels,
    merged into episodes.

    A bundle row's stall starts its quiet game minutes before the row, and a help row's two stuck spells
    of STUCK_RELOAD_SECONDS before it, as a reload report's does. That limit is game seconds, so the spells
    step back along the axis's frames, not wall time. A restart row is no stall: a boot or a supervisor
    restart says the worker was down, and an owner's ends a healthy stretch (healthy)."""
    items, used = [], set()
    spells = 2 * config.STUCK_RELOAD_SECONDS * FRAMES_PER_SECOND
    for entry in adventure.events:
        if entry.type != 'stall':
            continue
        if match := GAME_HOURS.match(entry.title):
            real = REAL_MINUTES.search(entry.body or '')
            game, wall = int(match[1]) * 60, int(real[1]) if real else config.STALL_ALERT_REAL_MINUTES
            bundle = next((b for b in adventure.bundles if abs(b[0] - entry.ts) <= 120 and b[1] is not None), None)
            if bundle:
                used.add(bundle)
                game, wall = bundle[1], bundle[2] or wall
            items.append(Episode(entry.ts - wall * 60, axis(entry.ts) - game * FRAMES_PER_GAME_MINUTE, entry.ts,
                                 axis(entry.ts), ['bundle' if bundle else 'stall alert']))
        elif entry.title in RELOADED or GAVE_UP.match(entry.title):
            # At least two reloads came first, each after a stuck spell of STUCK_RELOAD_SECONDS.
            ended = axis(entry.ts)
            items.append(Episode(axis.when(ended - spells), ended - spells, entry.ts, ended,
                                 ['reload report' if entry.title in RELOADED else 'give-up']))
    for bundle in adventure.bundles:
        if bundle not in used and bundle[1] is not None:
            items.append(Episode(bundle[0] - (bundle[2] or 0) * 60, axis(bundle[0]) - bundle[1] * FRAMES_PER_GAME_MINUTE,
                                 bundle[0], axis(bundle[0]), ['bundle']))
    for row in adventure.truth:
        if row.kind not in ('bundle', 'help'):
            continue
        frame = truth_frame(row, axis)
        if row.kind == 'bundle':
            minutes = row.detail.get('quiet_game_minutes')
            begun = frame - (minutes if isinstance(minutes, (int, float)) else 0) * FRAMES_PER_GAME_MINUTE
            items.append(Episode(axis.when(begun), begun, row.ts, frame, ['bundle row']))
        else:
            items.append(Episode(min(axis.when(frame - spells), row.ts), frame - spells, row.ts, frame, ['help row']))
    cleared = []
    for label in labels:
        if label.get('adventure') != adventure.id:
            continue
        begun, ended = float(label['start']), float(label.get('end', label['start']))
        if label.get('stall', True):
            items.append(Episode(begun, axis(begun), ended, axis(ended), ['label']))
        else:
            cleared.append((begun, ended))
    return [episode for episode in merge(items)
            if not any(begun <= episode.end_ts and episode.start_ts <= ended for begun, ended in cleared)]


def truth_frame(row, axis):
    """A stall_truth row's frame: its own PlayClock frame on a statistics axis, the clock that axis reads,
    and its wall time placed on the axis otherwise."""
    return float(row.frame) if axis.name == 'statistics' and row.frame is not None else axis(row.ts)


def owner_new_game(row):
    """True for an owner's new game, which empties the kept ledger with the old game (Store.restart). A
    rewind keeps it."""
    return row.kind == 'restart' and row.source == 'owner' and row.detail.get('action') == 'new_game'


def merge(items):
    """Join reports of the same stall, such as the repeat alert six hours on."""
    episodes = []
    for item in sorted(items, key=lambda e: e.start_frame):
        last = episodes[-1] if episodes else None
        if last and item.start_frame <= last.end_frame + HOUR:
            last.start_ts, last.start_frame = min(last.start_ts, item.start_ts), min(last.start_frame, item.start_frame)
            if item.end_frame > last.end_frame:
                last.end_ts, last.end_frame = item.end_ts, item.end_frame
            last.sources = sorted(set(last.sources) | set(item.sources))
        else:
            episodes.append(Episode(item.start_ts, item.start_frame, item.end_ts, item.end_frame, list(item.sources)))
    return episodes


def segments(adventure, gap=GAP):
    """Stretches when the worker ran, from the journal, receipts and statistics buckets."""
    times = sorted([e.ts for e in adventure.events] + [r[0] for r in adventure.receipts] + [s[0] for s in adventure.stats])
    found = []
    for ts in times:
        if found and ts - found[-1][1] <= gap:
            found[-1][1] = ts
        else:
            found.append([ts, ts])
    return [tuple(pair) for pair in found]


class Journal:
    """An in-memory journal that LoopGuard reads as it would the store, filled as the replay goes."""
    KINDS = frozenset((*REAL_PROGRESS, 'release', 'obtain'))

    def __init__(self):
        self.lock = threading.Lock()
        # The adventure schema itself, so LoopGuard reads the tables it reads in a worker.
        self.db = state.connect(':memory:', check_same_thread=False)

    def add(self, entry):
        if entry.type in self.KINDS:
            self.db.execute('INSERT INTO events (id, ts, type, title) VALUES (?, ?, ?, ?)',
                            (entry.id, entry.ts, entry.type, entry.title))

    @contextmanager
    def transaction(self):
        with self.lock, self.db:
            yield self.db

    @contextmanager
    def reading(self):
        with self.lock:
            yield self.db


class Status:
    """What the worker's status would show the watchdog, kept across worker restarts."""

    def __init__(self):
        self.place = None
        # Receives and releases since the newest net row, for the new loop check.
        self.cycle = deque(maxlen=LOOP_EVENTS)
        self.catches = 0
        # Pokémon held, counted from 0 by the catch, receive and release rows and the trades, for the ledger.
        self.held = 0


def stall_watch(kept=None):
    """A worker run's StallWatch on the configured lines, going on with the stretch ``kept`` from the run
    before (StallWatch.state_dict), as a live worker restart does (progress_events.worker_watch)."""
    return StallWatch(config.STALL_ALERT_GAME_MINUTES, config.STALL_ALERT_REAL_MINUTES,
                      config.STALL_ALERT_REPEAT_HOURS).restore(kept)


class OldChecks:
    """StallWatch, LoopGuard and the watchdog as they decide on main, for one worker run. The watchdog alerts
    on the worker's own quiet stretch (StallWatch.alerting). A replay sees no hunt's budget, so nothing is
    exempt and every frame counts, which makes its quiet an upper bound on the worker's."""

    def __init__(self, gen2, journal, status, clock, kept=None):
        self.gen2, self.journal, self.status, self.clock = gen2, journal, status, clock
        self.stall = stall_watch(kept)
        # The loop guard counts game frames, so ``clock`` holds the frame on the replay axis.
        self.guard = LoopGuard(lambda: clock[0])
        self.loop, self.quiet = None, False

    def entry(self, entry, frame):
        if entry.type in NEW_HIGH:
            self.stall.progress(frame, entry.ts)

    def receipt(self, ts, frame):
        # Gen I also counts any rise in the Pokémon held, until GEN1_HELD_RISE goes.
        if not self.gen2 and GEN1_HELD_RISE:
            self.stall.progress(frame, ts)

    def owned(self, ts, frame):
        self.stall.progress(frame, ts)

    def row(self, row, ts, frame):
        # A Gen II worker restarts on a copy that wrote an improve row, rewound or not (GoalWatch.take_kept).
        # A level gain's improve row is keyed 'level' and a Gen I worker reads none.
        if self.gen2 and row.kind == 'improve' and row.key != 'level':
            self.stall.progress(frame, ts)

    def tick(self, ts, frame):
        flags = []
        reason = self.guard.looping(self.journal)
        if reason and not self.loop:
            flags.append(Flag(ts, frame, 'loopguard'))
        self.loop = reason
        if self.stall.check(frame, ts) is not None:
            flags.append(Flag(ts, frame, 'stallwatch', self.stall.frame))
        quiet = self.stall.alerting(frame)
        if quiet and not self.quiet:
            flags.append(Flag(ts, frame, 'watchdog', self.stall.frame))
        self.quiet = quiet
        return flags


def loss_key(map_name):
    """The boss a blackout on ``map_name`` lost to, as Supervisor.lost names it, or None: 'league' for
    any League room, 'red' at Mt. Silver and the gym's own name for a gym."""
    name = map_name or ''
    if LEAGUE_ROOM.match(name):
        return 'league'
    if name == RED_ROOM:
        return 'red'
    return name if name.endswith(' Gym') else None


class NewChecks:
    """The same three checks reading only net rows, and receive and release rows for the loop, plus
    the loss loop check (stalls.LossLoop) on the journal's blackouts in a boss's room."""

    def __init__(self, status, losses, kept=None):
        self.status = status
        self.stall = stall_watch(kept)
        self.loop, self.quiet = None, False
        # The loss loop's counts outlive a worker restart, as the supervisor keeps them in the store.
        self.losses, self.pending = losses, []

    def row(self, row):
        if row.net:
            self.stall.progress(row.frame, row.ts)

    def entry(self, entry, frame):
        if entry.type == 'blackout' and (boss := loss_key(entry.map)) and self.losses.note(boss, frame):
            self.pending.append(Flag(entry.ts, frame, 'lossloop'))

    def tick(self, ts, frame):
        flags, self.pending = self.pending, []
        received, released = Counter(), Counter()
        for kind, key in self.status.cycle:
            (received if kind == 'receive' else released)[key] += 1
        churn = max((min(count, received[key]) for key, count in released.items()), default=0)
        reason = churn >= LOOP_LIMIT
        if reason and not self.loop:
            flags.append(Flag(ts, frame, 'loopguard'))
        self.loop = reason
        if self.stall.check(frame, ts) is not None:
            flags.append(Flag(ts, frame, 'stallwatch', self.stall.frame))
        quiet = self.stall.alerting(frame)
        if quiet and not self.quiet:
            flags.append(Flag(ts, frame, 'watchdog', self.stall.frame))
        self.quiet = quiet
        return flags


class Replayed(Journal):
    """The adventure store the progress ledger reads and writes in a replay: its kept values, the PlayClock
    frame on the replay axis, and the adventure schema in memory for the rows it reads and writes."""

    def __init__(self, clock):
        super().__init__()
        self.at, self.kept, self.written = clock, {}, 0

    def clock(self):
        return round(self.at[0])

    def get(self, key, default=None):
        return self.kept.get(key, default)

    def set(self, key, value):
        # As JSON, the way the store keeps it, so a restart reads back what a live one would.
        self.kept[key] = json.loads(json.dumps(value))

    def note(self, row):
        """Write a net checkpoint or improve row, which the ledger reads and dedupes itself."""
        self.written += 1
        with self.transaction() as db:
            progress_events.record(db, row.kind, frame=round(row.frame), goal=row.ident or f'replay-{self.written}',
                                   net=1)

    def climbs(self, after):
        """(id, frame, detail) of the ledger rows after id ``after``."""
        with self.reading() as db:
            return db.execute("SELECT id, frame, detail_json FROM stall_truth WHERE kind = 'ledger' AND id > ? "
                              'ORDER BY id', (after,)).fetchall()


class LedgerChecks:
    """The progress ledger of runtime/ledger.py, fed what the replay can see.

    New areas, badges, Pokédex entries, event rows and League wins are its new bests, and a hatch always
    ends a stretch. A journal level-up past a Pokémon's best level when ``levels`` is on, and a new most
    Pokémon held when ``held`` is on, end one as the live worker's Achievements say
    (runtime/achievement.py). Net checkpoint and improve rows go in its store for it to read. Any other
    entry, receipt or row is activity, and so is a new map. The old LoopGuard's flag is a loop hold. One
    instance spans the replay, and ``restart`` starts a worker, which reads the kept stretch and bests
    back from ``store`` as a live worker does."""

    def __init__(self, held, store, status, levels=True):
        self.held, self.store, self.status, self.levels = held, store, status, levels
        self.ledger = self.achievements = None
        self.flags, self.climbs, self.stretches, self.pending = [], [], [], []
        self.seen, self.failed, self.at = 0, False, (None, None, 0)

    def restart(self):
        self.ledger, self.achievements = ProgressLedger(self.store), Achievements(self.store)
        self.at = (self.ledger.since, self.ledger.began, self.ledger.rung)

    def new_game(self, ts):
        """An owner's new game ends the stretch with the old game and empties the kept ledger."""
        if self.at[0] is not None:
            self.stretches.append({'since': self.at[0], 'began': self.at[1], 'ended': self.store.clock(),
                                   'ended_by': 'new_game', 'rung': self.at[2], 'ts': ts})
        self.store.kept.clear()
        self.restart()

    def _call(self, ts, method, *args, **kwargs):
        ledger = self.ledger
        last = ledger.last
        getattr(ledger, method)(*args, **kwargs)
        self.failed |= ledger.failed
        if ledger.last is not last:
            for row, frame, detail in self.store.climbs(self.seen):
                self.seen, detail = row, json.loads(detail)
                climb = {'ts': ts, 'frame': frame, **{name: detail.get(name) for name in (
                    'rung', 'since', 'began', 'tier', 'trigger', 'quiet_game_minutes')}}
                self.climbs.append(climb)
                flag = Flag(ts, frame, 'ledger', climb['since'], climb['rung'])
                self.flags.append(flag)
                self.pending.append(flag)
        since, began, rung = self.at
        if since is not None and ledger.since is not None and ledger.since > since:
            self.stretches.append({'since': since, 'began': began, 'ended': ledger.since, 'ended_by': ledger.began,
                                   'rung': rung, 'ts': ts})
        self.at = (ledger.since, ledger.began, ledger.rung)

    def _look(self, ts, party=(), gains=()):
        """One decision's read. ``gains`` are the durable reasons the journal shows and no snapshot does.
        The replay keeps no areas or League wins count, as the net rows carry those."""
        snapshot = SimpleNamespace(party=list(party), map=self.status.place, x=None, y=None, in_battle=None)
        reasons = self.achievements.observe(snapshot, 0, 0, self.status.held if self.held else None)
        self._call(ts, 'look', snapshot, [*gains, *durable(reasons)])

    def entry(self, entry, ts):
        if entry.type not in ('playtime', 'stall'):
            self._call(ts, 'active')
        if entry.type == 'hatch':
            self._look(ts, gains=('hatch',))
        elif entry.type == 'level' and (match := GREW.match(entry.title)):
            mon = SimpleNamespace(trainer_id=match[1], dvs=(), level=int(match[2]), experience=0, egg=False,
                                  friendship=0)
            self._look(ts, (mon,) if self.levels else ())

    def receipt(self, ts):
        self._call(ts, 'active')

    def row(self, row, ts):
        self._call(ts, 'active')
        if row.net and row.kind in ('checkpoint', 'improve'):
            # A level gain's improve row is the journal level-up the entry reads.
            if row.key != 'level':
                self.store.note(row)
                self._look(ts)
        elif row.net and row.kind != 'item':
            self._look(ts, gains=(row.kind,))
        elif row.kind in HELD:
            self._look(ts)

    def tick(self, ts, frame, flags):
        """One decision's read at ``frame``, then a loop hold for each of the old LoopGuard's ``flags``.
        Returns the ledger's flags since the last tick."""
        self._look(ts)
        for flag in flags:
            if flag.check == 'loopguard':
                self._call(ts, 'tripped', 'loop', 'hold', loop=True)
        found, self.pending = self.pending, []
        return found

    def result(self, start, end):
        """The flags, climbs, held stretches and ended stretches in the window, and whether the ledger failed."""
        climbs = [c for c in self.climbs if start <= c['ts'] <= end]
        return {'flags': [f for f in self.flags if start <= f.ts <= end], 'climbs': climbs,
                'held': [(c['frame'], c['since']) for c in climbs if c['rung'] == LAST_RUNG],
                'stretches': [s for s in self.stretches if start <= s['ts'] <= end], 'failed': self.failed}


def ledger_variants(adventure, status, clock):
    """The ledger as it runs, without the best-level count, and in Red, Blue and Yellow without the held rise."""
    held = not adventure.gen2 and GEN1_HELD_RISE
    variants = {'ledger': (held, True), 'ledger_no_levels': (held, False)}
    if held:
        variants['ledger_no_held'] = (False, True)
    return {name: LedgerChecks(rise, Replayed(clock), status, levels) for name, (rise, levels) in variants.items()}


def replay(adventure, axis, rows, start, end, churn_n=10):
    """Run the three models over the same history. Returns the old flags, the new flags, the churn flags
    and each ledger variant's result (LedgerChecks.result)."""
    stream = ([(e.ts, 0, 'entry', e) for e in adventure.events]
              + [(r[0], 1, 'receipt', r) for r in adventure.receipts]
              + [(p[0], 2, 'progress', p) for p in adventure.progress]
              + [(r.ts, 3, 'row', r) for r in rows]
              + [(t.ts, 4, 'new_game', t) for t in adventure.truth if owner_new_game(t)])
    stream.sort(key=lambda item: (item[0], item[1]))
    journal, status, clock, losses = Journal(), Status(), [0.0], LossLoop()
    ledgers = ledger_variants(adventure, status, clock)
    old_flags, new_flags, churn = [], [], []
    position, best_owned = 0, None
    old = new = None
    # The quiet stretches each worker run kept for the next, so a stopped gap does not start them again.
    kept = {}

    def consume(until):
        nonlocal position, best_owned
        while position < len(stream) and stream[position][0] <= until:
            ts, _, kind, item = stream[position]
            position += 1
            frame = axis(ts)
            clock[0] = frame
            if kind == 'entry':
                journal.add(item)
                if item.map:
                    status.place = item.map
                if item.type == 'trade':
                    # The trade's receive row adds the Pokémon that came, and this takes the one that went.
                    status.held -= 1
                if old:
                    old.entry(item, frame)
                    for checks in ledgers.values():
                        checks.entry(item, ts)
                if new:
                    new.entry(item, frame)
            elif kind == 'receipt':
                if old:
                    old.receipt(ts, frame)
                    for checks in ledgers.values():
                        checks.receipt(ts)
            elif kind == 'new_game':
                # The owner's restart empties the kept stretch with the old game.
                kept.clear()
                for checks in (old, new):
                    if checks:
                        checks.stall = stall_watch()
                for checks in ledgers.values():
                    checks.new_game(ts)
            elif kind == 'progress':
                owned = item[2]
                if best_owned is not None and owned > best_owned and old:
                    old.owned(ts, frame)
                best_owned = owned if best_owned is None else max(best_owned, owned)
            else:
                if item.net:
                    status.cycle.clear()
                    status.catches = 0
                elif item.kind in ('receive', 'release') and item.key:
                    status.cycle.append((item.kind, item.key))
                elif item.kind == 'catch':
                    status.catches += 1
                    if status.catches == churn_n and start <= ts <= end:
                        churn.append(Flag(ts, frame, 'churn'))
                status.held += HELD.get(item.kind, 0)
                if old:
                    old.row(item, ts, frame)
                if new:
                    new.row(item)
                    for checks in ledgers.values():
                        checks.row(item, ts)

    for begun, ended in segments(adventure):
        if ended < start - WARMUP or begun > end:
            continue
        consume(begun - 1e-6)
        old = OldChecks(adventure.gen2, journal, status, clock, kept.get('old'))
        new = NewChecks(status, losses, kept.get('new'))
        clock[0] = axis(max(begun, start - WARMUP))
        for checks in ledgers.values():
            checks.restart()
        t = max(begun, start - WARMUP)
        while t <= min(ended, end):
            consume(t)
            frame = axis(t)
            clock[0] = frame
            flags_old, flags_new = old.tick(t, frame), new.tick(t, frame)
            for checks in ledgers.values():
                checks.tick(t, frame, flags_old)
            if start <= t <= end:
                old_flags += flags_old
                new_flags += flags_new
            t += TICK
        consume(ended)
        kept.update(old=old.stall.state_dict(), new=new.stall.state_dict())
        old = new = None
    return old_flags, new_flags, churn, {name: checks.result(start, end) for name, checks in ledgers.items()}


def alarms(flags):
    """The alarms a reader would see, whichever check raised them.

    The quiet checks' flags in one quiet stretch, which share the frame of its last progress, make one
    alarm, so the repeat alert six hours on and the watchdog beside it do not count as more stalls.
    Any other flag joins the alarm before it when within a game hour of its end."""
    kept, stretches = [], {}
    for flag in sorted(flags, key=lambda f: f.frame):
        alarm = stretches.get(flag.since) if flag.since is not None else None
        if alarm is None and kept and flag.frame <= kept[-1].end + HOUR:
            alarm = kept[-1]
        if alarm is None:
            alarm = Alarm(flag, flag.frame if flag.since is None else min(flag.since, flag.frame), flag.frame)
            kept.append(alarm)
        alarm.end = max(alarm.end, flag.frame)
        alarm.top = max(alarm.top, flag.rung or 0)
        if flag.since is not None:
            stretches[flag.since] = alarm
    return kept


def false_alarm(alarm, episodes):
    """True when no true stall comes within a game hour of the alarm."""
    return not any(e.start_frame - HOUR <= alarm.end and alarm.start <= e.end_frame + HOUR for e in episodes)


def by_top_rung(episodes, flags, start, end):
    """The false alarms ``score`` counts in the window, by the highest rung each reached."""
    raised = alarms([f for f in flags if start <= f.ts <= end])
    return dict(sorted(Counter(str(a.top) for a in raised if false_alarm(a, episodes)).items()))


def score(episodes, flags, start, end):
    """Caught, missed and false alarms for one model, with the time to detect each caught stall."""
    window = [e for e in episodes if start <= e.end_ts <= end]
    flags = [f for f in flags if start <= f.ts <= end]
    frames, minutes, caught = [], [], 0
    for episode in window:
        first = next((f for f in sorted(flags, key=lambda f: f.frame)
                      if episode.start_frame - HOUR <= f.frame <= episode.end_frame + HOUR), None)
        if first:
            caught += 1
            frames.append(max(0, first.frame - episode.start_frame))
            minutes.append(max(0.0, first.ts - episode.start_ts) / 60)
    raised = alarms(flags)
    false = [a for a in raised if false_alarm(a, episodes)]
    return {'stalls': len(window), 'caught': caught, 'missed': len(window) - caught, 'false_alarms': len(false),
            'alarms': len(raised),
            'detect_frames': {'median': round(statistics.median(frames)) if frames else None,
                              'worst': round(max(frames)) if frames else None},
            'detect_minutes': {'median': round(statistics.median(minutes), 1) if minutes else None,
                               'worst': round(max(minutes), 1) if minutes else None},
            'false_alarm_times': [round(a.first.ts) for a in false]}


def model(episodes, flags, start, end):
    result = score(episodes, flags, start, end)
    result['checks'] = {check: {key: value for key, value in score(episodes, [f for f in flags if f.check == check],
                                                                    start, end).items() if key != 'false_alarm_times'}
                        for check in ('stallwatch', 'loopguard', 'watchdog', 'lossloop')}
    return result


def ledger_score(episodes, found, start, end, owners):
    """One ledger variant scored as ``score`` scores a model, plus the columns of section 5.4: the true stalls
    with no rung by their limit plus one interval and their sources, the rungs it would climb in a healthy
    stretch, and how often each rung would fire. The false alarms and the healthy stretches are also split
    by the top rung each reached. ``owners`` holds the frames of the owner's restarts."""
    result = score(episodes, found['flags'], start, end)
    result['false_alarms_by_top_rung'] = by_top_rung(episodes, found['flags'], start, end)
    window = [e for e in episodes if start <= e.end_ts <= end]
    late = [e for e in window if not any(e.start_frame - HOUR <= f.frame <= e.start_frame + LIMIT + INTERVAL
                                         for f in found['flags'])]
    result['missed_by_limit'] = len(late)
    result['missed_by_source'] = dict(Counter(source for e in late for source in e.sources))
    kept = healthy(found['stretches'], episodes, owners)
    result['healthy_false_fires'] = sum(stretch['rung'] for stretch in kept)
    result['healthy_by_top_rung'] = dict(sorted(Counter(str(stretch['rung']) for stretch in kept).items()))
    result['rungs'] = dict(Counter(str(c['rung']) for c in found['climbs']))
    result['tiers'] = dict(Counter(c['tier'] for c in found['climbs']))
    result['held_stretches'] = len(found['held'])
    stretches = found['stretches']
    result['stretches'] = {'ended': len(stretches), 'climbed': sum(bool(s['rung']) for s in stretches),
                           'ended_by': dict(Counter(s['ended_by'] for s in stretches))}
    result['failed'] = found['failed']
    return result


def healthy(stretches, episodes, owners):
    """The healthy stretches that climbed (section 5.2, item 4): each ended in durable progress, no true
    stall came within a game hour of it, and the owner restarted nothing inside it. A stretch's rung is the
    top rung it reached, and each of its rungs is a healthy fire."""
    kept = []
    for stretch in stretches:
        since, ended = stretch['since'], stretch['ended']
        if not stretch['rung'] or stretch['ended_by'] == 'new_game':
            continue
        if any(e.start_frame - HOUR <= ended and since <= e.end_frame + HOUR for e in episodes):
            continue
        if any(since <= frame <= ended for frame in owners):
            continue
        kept.append(stretch)
    return kept


def shadow_ledger(adventure, axis, episodes, start, end):
    """The ledger rows the workers wrote in shadow in the window: each row, their rungs, the rows scored
    against the true stalls as ``score`` scores a model, and per kind the Gen II idle and waiting resets
    they hid, summed over each stretch's last row. A row's start of quiet goes on the axis by its quiet
    frames, so a row keeps its stretch on any axis."""
    rows = [t for t in adventure.truth if t.kind == 'ledger' and start <= t.ts <= end]
    last, climbs, flags = {}, [], []
    for row in rows:
        detail = row.detail
        last[detail.get('since')] = detail.get('hidden') or {}
        frame, since = truth_frame(row, axis), detail.get('since')
        if isinstance(since, (int, float)) and row.frame is not None:
            since = frame - (row.frame - since)
        rung = detail.get('rung')
        climbs.append({'ts': row.ts, 'frame': frame, 'rung': rung, 'since': since,
                       **{name: detail.get(name) for name in ('tier', 'trigger', 'quiet_game_minutes')}})
        flags.append(Flag(row.ts, frame, 'ledger', since if isinstance(since, (int, float)) else None,
                          rung if isinstance(rung, int) else None))
    scored = score(episodes, flags, start, end)
    scored['false_alarms_by_top_rung'] = by_top_rung(episodes, flags, start, end)
    hidden = {}
    for kept in last.values():
        for kind, seen in kept.items():
            total = hidden.setdefault(kind, {'stretches': 0, 'episodes': 0, 'game_minutes': 0.0, 'longest': 0.0})
            minutes = float(seen.get('game_minutes') or 0)
            total['stretches'] += 1
            total['episodes'] += int(seen.get('episodes') or 0)
            total['game_minutes'] = round(total['game_minutes'] + minutes, 1)
            total['longest'] = max(total['longest'], minutes)
    return {'rows': len(rows), 'stretches': len(last), 'rungs': dict(Counter(str(t.detail.get('rung')) for t in rows)),
            'hidden': hidden, 'climbs': climbs, 'score': scored}


def bar(result, days, side='new'):
    """Why an adventure fails the bar to switch to ``side``, or an empty list."""
    reasons, new, old = [], result[side], result['old']
    if new['missed']:
        reasons.append(f"missed {new['missed']} of {new['stalls']} true stalls")
    allowed = days / 7
    if new['false_alarms'] > allowed:
        reasons.append(f"{new['false_alarms']} false alarms in {days} days, over {allowed:g}")
    ours, theirs = new['detect_frames']['median'], old['detect_frames']['median']
    if ours is not None and theirs is not None and ours > theirs:
        reasons.append(f'median time to detect {ours} frames, old {theirs}')
    return reasons


def fidelity(adventure, flags, start, end):
    """How the replayed StallWatch matches the alerts the live one wrote to the journal."""
    live = [e.ts for e in adventure.events if e.type == 'stall' and GAME_HOURS.match(e.title) and start <= e.ts <= end]
    replayed = [f.ts for f in flags if f.check == 'stallwatch']
    matched = sum(any(abs(ts - other) <= 3600 for other in replayed) for ts in live)
    return {'live_alerts': len(live), 'replayed_alerts': len(replayed), 'live_matched_within_an_hour': matched}


def restarts(stores):
    """Starts after the first per adventure from the app database next to the adventures, which keeps no dates."""
    path = Path(stores).parent / 'app.sqlite'
    if not path.exists():
        return None
    db = connect(path)
    try:
        counts = Counter()
        for (result,) in db.execute("SELECT result FROM operations WHERE kind IN ('start', 'restart')"):
            try:
                counts[json.loads(result).get('id')] += 1
            except (ValueError, AttributeError):
                continue
    except sqlite3.Error:
        return None
    finally:
        db.close()
    return {aid: count - 1 for aid, count in counts.items() if count > 1}


def run_input(stores, days, labels, churn_n, source=None):
    """One input folder's results. ``source`` picks the rows, stored or rebuilt. With None an adventure
    replays its stored rows when the window holds any, and rebuilds them otherwise."""
    stores = Path(stores)
    folders = sorted(p for p in stores.iterdir() if (p / 'pokesim.sqlite').exists())
    adventures = [load(folder) for folder in folders]
    newest = max((ts for a in adventures for ts in [*(e.ts for e in a.events[-1:]), *(t.ts for t in a.truth[-1:])]),
                 default=time.time())
    end, start = newest, newest - days * 86400
    owner = restarts(stores)
    results, bundles = [], 0
    for adventure in adventures:
        bundles += len(adventure.bundles)
        axis = axis_for(adventure, start, end)
        picked = source or ('stored' if any(start <= row[0] <= end for row in adventure.stored) else 'rebuilt')
        rows = {'stored': stored_rows, 'reclassified': reclassified, 'rebuilt': rebuild}[picked](adventure, axis)
        episodes = ground_truth(adventure, axis, labels)
        old_flags, new_flags, churn, ledgers = replay(adventure, axis, rows, start, end, churn_n)
        owners = [truth_frame(t, axis) for t in adventure.truth if t.kind == 'restart' and t.source == 'owner']
        truth = [t for t in adventure.truth if start <= t.ts <= end]
        asked = Counter(str(t.detail.get('request')) for t in truth if t.kind == 'help')
        window = [row for row in rows if start <= row.ts <= end]
        active = sum(min(b, end) - max(a, start) for a, b in segments(adventure) if b >= start and a <= end)
        result = {'adventure': adventure.id, 'version': adventure.version, 'axis': axis.name, 'rows_source': picked,
                  'active_hours': round(active / 3600, 1),
                  'entries': sum(start <= e.ts <= end for e in adventure.events),
                  'rows': dict(Counter(row.kind for row in window)), 'net_rows': sum(row.net for row in window),
                  'shadow_rows_in_store': adventure.shadow_rows, 'stall_bundles': len(adventure.bundles),
                  'stall_bundles_in_window': sum(start <= b[0] <= end for b in adventure.bundles),
                  'truth': [{'start': round(e.start_ts), 'end': round(e.end_ts),
                             'game_minutes': round((e.end_frame - e.start_frame) / FRAMES_PER_GAME_MINUTE),
                             'sources': e.sources} for e in episodes if start <= e.end_ts <= end],
                  'old': model(episodes, old_flags, start, end), 'new': model(episodes, new_flags, start, end),
                  'churn_flags': len(churn), 'fidelity': fidelity(adventure, old_flags, start, end),
                  'ledger': ledger_score(episodes, ledgers['ledger'], start, end, owners),
                  'ledger_variants': {name: ledger_score(episodes, found, start, end, owners)
                                      for name, found in ledgers.items() if name != 'ledger'},
                  'quiet_unclimbed': asked['quiet_unclimbed'], 'help_requests': dict(asked),
                  'owner_restarts': dict(Counter(str(t.detail.get('action')) for t in truth
                                                 if t.kind == 'restart' and t.source == 'owner')),
                  'stall_truth_rows': dict(Counter(t.kind for t in truth)),
                  'encounter_counts_rows': adventure.encounter_rows,
                  'shadow_ledger': shadow_ledger(adventure, axis, episodes, start, end)}
        result['bar'] = bar(result, days)
        result['ledger_bar'] = bar(result, days, 'ledger')
        results.append(result)
    notes = []
    if not bundles:
        notes.append('No stall bundles in this input.')
    if owner is None:
        notes.append('No app database beside the adventures, so owner restarts are unknown.')
    return {'path': str(stores), 'window': [round(start), round(end)], 'adventures': results, 'stall_bundles': bundles,
            'owner_restarts_undated': owner, 'notes': notes}


AMBIGUITIES = [
    'Rows: an adventure whose store holds progress_events rows in the window replays those stored rows unless '
    '--rows rebuilt, and its rows_source says which. The notes on improve, event, item and checkpoint describe the '
    'rebuild and do not apply to stored rows. On a statistics axis a stored row keeps its own PlayClock frame. A row '
    'with no frame, or any row on another axis, is placed at its wall time. A row a reload undid counts no net '
    'progress.',
    'Window: section 4 gives no window for the new stall rule, so it uses the StallWatch clocks, 120 game minutes '
    'and 15 real minutes with a repeat after 6 hours. The new watchdog reads the same quiet stretch at its 60 game '
    'minute line, as the worker sends it.',
    'Healthy rate: no store keeps an expected encounter rate beside its encounter_counts rows, so the quarter-rate '
    'test of section 5.2, item 4 cannot be measured and nothing is parked. A healthy stretch is only one that ended '
    'in durable progress with no true stall within a game hour and no owner restart inside it.',
    'Ledger snapshots: the replay sees no position, battle, experience or egg steps, so the map in the journal is '
    'its only motion and a stretch circles when the map changes. A Pokémon is keyed by its nickname from the level-up '
    'entries, so a reload\'s repeat of a level ends nothing and a rename starts a new best.',
    'Ledger rows: a net item row ends no stretch, as the live ledger reads no item row. A level gain\'s improve row '
    'ends nothing itself, the level-up entry does when it passes the best. Any other net row is a new best, and a '
    'net checkpoint or improve row goes in the replayed store for the ledger to read and dedupe.',
    'Held: the Pokémon held count from 0 in the replay, up by a catch or receive row and down by a release row or a '
    'trade entry, so a trade nets nothing. Only Red, Blue and Yellow count the rise, while GEN1_HELD_RISE lives.',
    'Ledger trips: the replay feeds the ledger the old LoopGuard\'s flag as a loop hold. The frozen-run, no-progress '
    'and help trips of the Supervisor need the live run, so only the bundle replays and stuck scenarios show them.',
    'Ledger restarts: each worker run reads the kept ledger back, as a live worker does, and an owner\'s new game '
    'empties it, while a rewind keeps it. A restart row is no true stall. Section 5.2, item 3 lists restarts among '
    'the truth rows, and this reads a boot or a supervisor restart as the worker being down and an owner\'s as the '
    'owner\'s action that makes a stretch unhealthy.',
    'Worker runs: a gap of GAP seconds with no entry, receipt or statistics bucket ends a worker run. The next run '
    'goes on with the quiet stretch the last one kept, as a live worker restart does, and an owner\'s new game '
    'empties it. The PlayClock stands still in the gap, so it adds no quiet.',
    'Hidden stretches: Gen II\'s idle and waiting resets need the live run, so the report sums the shadow rows the '
    'workers wrote, and an input from before step 2 has none.',
    'Live ledger: the shadow ledger keeps each row the workers wrote and scores those rows against the true stalls '
    'as a model is scored, which gives live times to detect. A row\'s start of quiet goes on the axis by its own '
    'quiet frames. An input from before step 2 has no rows.',
    'Top rung: a ledger alarm\'s top rung is the highest rung of the flags that joined it, and a healthy stretch\'s '
    'is the rung it reached before it ended.',
    'Stuck spells: STUCK_RELOAD_SECONDS is game seconds, so a reload report\'s, give-up\'s or help row\'s two spells '
    'step back that many frames along the axis, and the wall start is where the axis places that frame.',
    'Freed: whether a rung frees the run needs the ledger to act, which waits for step 4 of the note. The bundle '
    'replays and stuck scenarios report which still get stuck, beside the shadow ledger\'s rungs.',
    'improve: there is no worth oracle yet, so a new level 100, perfect or shiny Pokémon stands in for it.',
    'Level gains: a rebuilt or reclassified gain is improve when its Pokémon reaches a new best level inside today\'s '
    'band. The band reads the badges and Hall of Fame entries from the journal, and losses from blackouts in a '
    'boss\'s room only, since a battle that cannot end and a loss on the way to a goal leave no journal entry. The '
    'party\'s best level is the best any gain reached so far, so a Pokémon boxed or released still counts. Gold, '
    'Silver and Crystal read each boss\'s ace from its table row, and Yellow\'s gyms read Red\'s aces unless the '
    'Yellow variant is set. A rebuilt gain names its Pokémon by nickname and has no goal, so Red, Blue and Yellow\'s '
    'postgame evolve and rematch bands apply to reclassified rows only.',
    'Quiet stretches: the stall alerts and watchdog flags in one quiet stretch make one alarm, from the frame of the '
    'stretch\'s last progress to its last flag, and the alarm is false only when that span is more than a game hour '
    'from every true stall. Any other flag joins the alarm before it when within a game hour of its end.',
    'event: a story trainer\'s first defeat stands for an event flag. A rematch writes no row.',
    'item: only the first of each item title is a needed item.',
    'checkpoint: the journal keeps only a race\'s start and finish, so a finished race gets its checkpoints spread '
    'evenly between them and a race called off gets none.',
    'Catching a stall: a flag from one game hour before a stall starts to one game hour after it was reported '
    'catches it, with a time to detect of zero when early. An alert dates a stall by the old clocks, which a model '
    'that ignores catches can pass sooner. Any other alarm is false.',
    'True stalls: the alerts are the old StallWatch\'s own, so the old model catches them by construction where the '
    'replay is faithful. The reload reports, give-ups and labels are the independent sources.',
    'Old model limits: the replay cannot see experience between level-ups, boss attempts, save reloads or pauses, '
    'so the replayed StallWatch moves on fewer things than the live one and LoopGuard never counts reloads.',
]
MISSING = [
    'Help requests before stall_truth: the status built them live and nothing stored them, so an input from before '
    'the stall_truth table has only the reload reports in the journal.',
    'Owner restarts: the hosted backup copy holds no app database, and the local one keeps undated operations only.',
    'Stall bundles past the newest five per adventure: KEEP_STALL_BUNDLES prunes them, so the journal alerts stand in.',
]


def main(argv=None, prog=None):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    run = commands.add_parser('run')
    run.add_argument('stores', nargs='+', type=Path)
    run.add_argument('--days', type=float, default=14)
    run.add_argument('--out', type=Path, required=True)
    run.add_argument('--labels', type=Path)
    run.add_argument('--churn-n', type=int, default=10)
    run.add_argument('--rows', choices=('stored', 'reclassified', 'rebuilt'),
                     help='the rows to replay. By default an adventure replays its stored rows when the window holds '
                          'any, and rebuilds them from the journal otherwise. Reclassified rows are the stored ones '
                          'with each level gain classed again by today\'s band')
    show = commands.add_parser('report')
    show.add_argument('report', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'report':
        print(render(json.loads(args.report.read_text(encoding='utf-8'))))
        return 0
    labels = json.loads(args.labels.read_text(encoding='utf-8')).get('labels', []) if args.labels else []
    for stores in args.stores:
        if args.out.resolve().is_relative_to(stores.resolve()):
            parser.error('The report must go outside the input')
    began = time.time()
    report = {'tool': 'replay_progress', 'days': args.days, 'churn_n': args.churn_n, 'labels': len(labels),
              'rows': args.rows or 'stored when the window holds any',
              'constants': {'tick_seconds': TICK, 'gap_seconds': GAP, 'warmup_seconds': WARMUP, 'hour_frames': HOUR,
                            'stall_game_minutes': config.STALL_ALERT_GAME_MINUTES,
                            'stall_real_minutes': config.STALL_ALERT_REAL_MINUTES,
                            'watchdog_game_minutes': ALERT_GAME_MINUTES, 'loop_limit': LOOP_LIMIT,
                            'ledger_limit_frames': LIMIT, 'ledger_interval_frames': INTERVAL,
                            'ledger_last_rung': LAST_RUNG, 'stuck_reload_seconds': config.STUCK_RELOAD_SECONDS},
              'inputs': [run_input(stores, args.days, labels, args.churn_n, args.rows) for stores in args.stores],
              'ambiguities': AMBIGUITIES, 'missing_sources': MISSING}
    failures = [{'input': item['path'], 'adventure': result['adventure'], 'reasons': result['bar']}
                for item in report['inputs'] for result in item['adventures'] if result['bar']]
    report['bar'] = {'pass': not failures, 'failures': failures}
    failures = [{'input': item['path'], 'adventure': result['adventure'], 'reasons': result['ledger_bar']}
                for item in report['inputs'] for result in item['adventures'] if result['ledger_bar']]
    report['ledger_bar'] = {'pass': not failures, 'failures': failures}
    report['seconds'] = round(time.time() - began, 1)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1, default=asdict), encoding='utf-8')
    print(render(report))
    return 0


def render(report):
    lines = [f"Window {report['days']:g} days, churn N {report['churn_n']}, labels {report['labels']}"]

    def cell(side):
        frames, minutes = side['detect_frames'], side['detect_minutes']
        return (f"{side['caught']}/{side['stalls']} caught, {side['false_alarms']} false, "
                f"detect {frames['median']}/{frames['worst']} frames {minutes['median']}/{minutes['worst']} min")
    for item in report['inputs']:
        lines.append(f"\n{item['path']}  bundles {item['stall_bundles']}  {' '.join(item['notes'])}")
        for result in item['adventures']:
            lines.append(f"  {result['adventure'][:6]} {result['version']:<8} {result['active_hours']:>6}h "
                         f"{result.get('rows_source', 'rebuilt'):<7} net {result['net_rows']:<5} old: {cell(result['old'])} | new: {cell(result['new'])} "
                         f"| churn {result['churn_flags']} | {'; '.join(result['bar']) or 'pass'}")
            if 'ledger' in result:
                ledger = result['ledger']
                lines.append(f"  {'':<6} {'':<8} {'':>7} ledger: {cell(ledger)}, {ledger['missed_by_limit']} late, "
                             f"{ledger['healthy_false_fires']} healthy fires, quiet_unclimbed {result['quiet_unclimbed']} "
                             f"| {'; '.join(result['ledger_bar']) or 'pass'}")
                if 'false_alarms_by_top_rung' in ledger:
                    lines.append(f"  {'':<6} {'':<8} {'':>7} by top rung: false {ledger['false_alarms_by_top_rung']}, "
                                 f"healthy {ledger['healthy_by_top_rung']}")
            live = result.get('shadow_ledger', {})
            if live.get('rows') and 'score' in live:
                lines.append(f"  {'':<6} {'':<8} {'':>7} live ledger rows {live['rows']}: {cell(live['score'])}, "
                             f"false by top rung {live['score']['false_alarms_by_top_rung']}")
    lines.append(f"\nBar: {'pass' if report['bar']['pass'] else 'fail'}")
    if 'ledger_bar' in report:
        lines.append(f"Ledger bar: {'pass' if report['ledger_bar']['pass'] else 'fail'}")
    return '\n'.join(lines)


if __name__ == '__main__':
    sys.exit(main())
