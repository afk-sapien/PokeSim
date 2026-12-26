"""Gate a deploy on a copy of the live adventures, and compare a candidate's play with the deployed commit's.

    python tools/live_soak.py fetch HOST FOLDER
    python tools/live_soak.py prepare BACKUP --roms DIR
    python tools/live_soak.py smoke --candidate SHA --roms DIR
    python tools/live_soak.py run --candidate SHA --deployed SHA --roms DIR
    python tools/live_soak.py check SHA

``prepare`` takes a cold backup of the managed app (a pre-*.tar.gz from tools/deploy_host.sh) and keeps
each running adventure's latest autosaves and its pokesim.sqlite, with notifications and trades taken
out of the copy. It adds three post-game ladder rungs with every box full and a backlog of League gifts,
and hashes every input into manifest.json.

``smoke`` is the deploy gate. It builds the candidate from a git archive of it and boots every copied
adventure and rung through the real Manager and worker processes. Each one plays five game minutes,
saves when it is stopped, and loads that save again. Then all of them boot at once for one automatic
trade pass (``trade_pass``). A failed worker, a missing save, an older save on reload, a trade pass that
raises or an error line in a worker log fails it. Pass or fail is absolute, with no baseline. It writes
reports/smoke/<candidate>.json, and tools/deploy_host.sh refuses a commit without a passing one.

``run`` builds each commit from a git archive of it, so each plays its own code, and plays identical
copies of the inputs through the real Manager and worker processes for two game hours each, at a fixed
seed, with League gifts and the Mew event on and the coordinator, offers and notifications off. It then
holds the candidate to the deployed commit per adventure and per game hour (see ``invariants``) and
writes reports/<candidate>.json. This comparison is advisory. ``check`` prints its result and never
blocks on it.

A commit whose data schema is older than the backup's is refused, since its Manager refuses newer data.
A newer one migrates its own copy. The inputs are hashed before and after, so a run never edits them.

The private inputs, runs and reports live under LIVE_SOAK_ROOT, by default pokesim-live-soak in the user's
data folder (XDG_DATA_HOME), never in the checkout. tools/image_trial.py reads the same root.
``fetch`` copies the host's newest backup there. Each command marks the folder it makes as its own, holds
the marker locked while it runs, and then removes older folders of its kind past KEEP. It never removes a
folder without a marker, one another command holds, or one a kept folder names.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import time

ROOT = Path(__file__).resolve().parents[1]

FRAMES_PER_HOUR = 216000
FRAMES = 2 * FRAMES_PER_HOUR
# Adventures played at once by each commit, so the pair plays six.
PARALLEL = 3
POLL_SECONDS = 2
ADVENTURE_TIMEOUT = 40 * 60
SEED = 7
# The smoke plays five game minutes per adventure, six at once, and gives each one five minutes in all.
SMOKE_FRAMES = 5 * 60 * 60
SMOKE_PARALLEL = 6
SMOKE_TIMEOUT = 5 * 60
# The smoke's trade pass boots every adventure at once, and gives them this long to load, trade and play on.
TRADE_PASS_TIMEOUT = 10 * 60
TRADE_PASS = 'trade-pass'
# The file in a smoke or image trial work folder that names the commit whose run made the folder. A deploy's
# cleanup removes a folder only when this file names the commit of the report that points at it, since a
# later run can reuse the path (tools/image_trial.py clean).
OWNER = 'commit'
# The JSON marker that makes a folder the soak's own to prune: its kind, the time it was written, and what it
# names. A backup copy's sits beside it as <copy>.owner.json. Each command holds its markers locked while it runs.
MARKER = 'owner.json'
KEEP = {'smoke': 2, 'run': 2, 'inputs': 2, 'backup': 1}
_HELD = []
# Worker log lines a healthy run never writes. The soak's two hour runs write none.
WORKER_ERROR = re.compile(r' ERROR |^Traceback')
# The smoke also fails a refused save. Gen 1 logs one as a warning and falls back to an older save.
SMOKE_ERROR = re.compile(r' ERROR |^Traceback|(?i:cannot restore)')
# Settings of this shell that would point a played commit at another game or service.
FOREIGN_ENV = ('VIRTUAL_ENV', 'POKESIM_GEN1_VARIANT', 'RANDOMIZER', 'ROM_PATH', 'TRADING_URL', 'NTFY_URL')
# Catches under one goal in a row with no improvement that count as churn. Live, Yellow caught 1518
# and released 1498 in a day with no new best copy and no new entry.
CHURN_CATCHES = 10
# How many times rarer than the rarest copy held a new copy must be to improve the PC, as
# pcvalue.RARITY_STEP. Kept here so the judge runs on commits without it.
RARITY_STEP = 2
# Gifts the seeded rungs are owed.
BACKLOG = 30
RUNGS = ('red', 'yellow', 'crystal')
RUNG = 'post_game'
# A journal or key-value store may always grow this much a game hour, so a quiet baseline is no trap.
BYTES_FLOOR = 16 * 1024
# Events a gift and release loop cannot fake, as in pokesim/stalls.py.
REAL_PROGRESS = ('badge', 'catch', 'event_return', 'evolve', 'hatch', 'champion', 'trainer', 'level', 'map')
RECEIVED = re.compile(r'^Received (?:[^(]+ \()?(.+?)\)? (?:from|for) ')
RELEASED = re.compile(r'^Said goodbye to a spare (.+?)(?: Lv \d+)?$')
RELOADING = re.compile(r'reloading (\S+)\s*$')
# Settings that reach the network or another adventure. The copy drops them.
PRIVATE_SETTINGS = ('notifications', 'trade_requests', 'manual_trades')


def soak_root():
    """The one setting for where the copies, runs and reports go. They grow to about 100 GB, so the default
    is outside the checkout, and LIVE_SOAK_ROOT moves them onto a data drive."""
    share = os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share'
    return Path(os.environ.get('LIVE_SOAK_ROOT') or Path(share) / 'pokesim-live-soak')


def reports_dir():
    return Path(os.environ.get('LIVE_SOAK_REPORTS') or soak_root() / 'reports')


def checksum(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def hashes(folder):
    folder = Path(folder)
    return {str(path.relative_to(folder)): checksum(path) for path in sorted(folder.rglob('*'))
            if path.is_file() and path.name not in ('manifest.json', MARKER)}


def hold(marker, **fields):
    """Hold a shared lock on a folder's marker for the rest of this process, so no prune removes the folder, after
    writing ``fields`` into it with the time when given. A folder without a marker is no prune's, so needs none."""
    if fields:
        Path(marker).write_text(json.dumps({'written': time.time(), **fields}) + '\n', encoding='utf-8')
    elif not Path(marker).exists():
        return
    stream = Path(marker).open(encoding='utf-8')
    fcntl.flock(stream, fcntl.LOCK_SH)
    _HELD.append(stream)


def lock_alone(stream):
    """Take an exclusive lock on an open marker, or return False while another open of it holds a lock."""
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _stale(kind):
    """The markers of the soak's own folders of one kind that a prune may remove: all but the newest KEEP[kind] by
    the time inside each marker, never mtime, and none a kept folder names. The newest passing smoke always stays."""
    root = soak_root()
    folder, pattern = {'inputs': ('inputs', f'*/{MARKER}'), 'backup': ('backups', f'*.tar.gz.{MARKER}')}.get(
        kind, ('runs', f'*/{MARKER}'))
    mine = [(path, row) for path in (root / folder).glob(pattern) if (row := _read_report(path) or {}).get('kind') == kind]
    mine.sort(key=lambda pair: pair[1].get('written', 0), reverse=True)
    kept = mine[:KEEP[kind]]
    if kind == 'smoke' and not any(row.get('passed') for _, row in kept):
        kept[-1:] = [pair for pair in mine if pair[1].get('passed')][:1] or kept[-1:]
    named = set()
    if kind == 'inputs':
        named = {(_read_report(path) or {}).get('inputs') for path in (root / 'runs').glob(f'*/{MARKER}')}
    elif kind == 'backup':
        named = {(_read_report(path) or {}).get('backup_sha256') for path in (root / 'inputs').glob('*/manifest.json')}
    keep = {path for path, _ in kept}
    return [path for path, row in mine if path not in keep
            and (row.get('sha256') if kind == 'backup' else path.parent.name) not in named]


def _remove(marker, kind):
    """Remove one folder, or a backup copy with its json and marker, unless it is a link or someone holds it: a
    lock on its marker, or a file under it another process has open."""
    target = marker.with_name(marker.name.removesuffix(f'.{MARKER}')) if kind == 'backup' else marker.parent
    with marker.open(encoding='utf-8') as lock:
        if not lock_alone(lock) or target.is_symlink() or holders(target):
            print(f'prune: {target} is a link or in use, kept')
            return
        if kind == 'backup':
            for path in (target, target.with_name(target.name.removesuffix('.tar.gz') + '.json'), marker):
                path.unlink(missing_ok=True)
        else:
            shutil.rmtree(target)
    print(f'prune: removed {target}')


def prune(kind):
    """Remove the soak's own older folders of one kind. A prune only frees space, so a failure prints one line
    and never fails the command that pruned."""
    try:
        for marker in _stale(kind):
            _remove(marker, kind)
    except Exception as error:
        print(f'prune {kind}: stopped, {error}')


def species_key(name):
    """One key per species for every spelling: SQUIRTLE, MR_MIME, NIDORAN_F, Mr. Mime, Nidoran♀."""
    return re.sub(r"[\s.'’_]", '', str(name).casefold().replace('♀', 'f').replace('♂', 'm'))


# Prepare -------------------------------------------------------------------------------------------

# The registry and the -wal that may hold its newest rows.
REGISTRY = ('app/app.sqlite', 'app/app.sqlite-wal')


def _keep(member, running):
    """Whether a backup member belongs in the slim copy: the registry, cartridges, game data, and each
    running adventure without its screenshots, sprites, journal saves, logs and stall bundles."""
    name = member.name.removeprefix('./')
    if name in (*REGISTRY, 'app/manager.json'):
        return True
    if name.startswith(('app/assets/roms/', 'app/assets/reference/')):
        return True
    parts = name.split('/')
    if len(parts) < 4 or parts[:2] != ['app', 'adventures'] or parts[2] not in running:
        return False
    if parts[3] in ('shots', 'sprites', 'logs', 'stalls', 'runtime.lock'):
        return False
    return not (parts[3] == 'states' and len(parts) > 4 and parts[4].startswith('event-'))


def _trim_autosaves(states, keep=3):
    """Keep the newest autosaves, by the order CheckpointStore resumes from, and the named saves."""
    def order(path):
        stamp = path.stem.removeprefix('auto-v1-')
        return path.stat().st_mtime_ns, int(stamp) if stamp.isdecimal() else 0, path.name
    saves = sorted(states.glob('auto-*.state'), key=order)
    for path in saves[:-keep]:
        path.unlink()
        path.with_suffix('.json').unlink(missing_ok=True)


def scrub_registry(path, running):
    """Take notifications, trades and the stopped adventures out of the copied registry."""
    with sqlite3.connect(path) as db:
        db.executemany('DELETE FROM settings WHERE key=?', [(key,) for key in PRIVATE_SETTINGS])
        marks = ','.join('?' * len(running))
        db.execute(f'DELETE FROM adventures WHERE id NOT IN ({marks})', tuple(running))
        for table in ('interactions', 'trade_offers'):
            db.execute(f'DELETE FROM {table}')
    db.close()


def registry_running(backup, scratch):
    """The running adventures and the schema version of the registry in ``backup``, read from a copy
    in ``scratch``. Its -wal comes too when the backup has one, since a row can be only there."""
    with tarfile.open(backup) as archive:
        registry = [member for member in archive if member.name.removeprefix('./') in REGISTRY]
        archive.extractall(scratch, members=registry, filter='data')
    with sqlite3.connect(scratch / 'app' / 'app.sqlite') as db:
        running = sorted(row[0] for row in db.execute(
            "SELECT id FROM adventures WHERE desired_state='running' AND archived=0"))
        schema = db.execute('PRAGMA user_version').fetchone()[0]
    db.close()
    return running, schema


def prepare(args):
    backup = args.backup.resolve()
    out = (args.out or soak_root() / 'inputs' / backup.name.removesuffix('.tar.gz')).resolve()
    if out.exists():
        raise SystemExit(f'{out} exists, remove it or pass --out')
    hold(backup.with_name(f'{backup.name}.{MARKER}'))
    backup_hash = checksum(backup)
    scratch = out.parent / f'.{out.name}-registry'
    scratch.mkdir(parents=True, exist_ok=False)
    running, schema = registry_running(backup, scratch)
    shutil.rmtree(scratch)
    with tarfile.open(backup) as archive:
        archive.extractall(out, members=(member for member in archive if _keep(member, set(running))), filter='data')
    for aid in running:
        _trim_autosaves(out / 'app' / 'adventures' / aid / 'states')
    scrub_registry(out / 'app' / 'app.sqlite', running)
    # The backup's own game data seeds the Gen II rung, so prepare needs no other copy of it.
    reference = max((out / 'app' / 'assets' / 'reference').iterdir(), key=lambda path: path.stat().st_mtime)
    rungs = {}
    for ladder in RUNGS:
        rungs[ladder] = seed_rung(args.ladders / ladder, out / 'rungs' / ladder, args.roms, reference)
    manifest = {'backup': backup.name, 'backup_sha256': backup_hash, 'schema': schema, 'adventures': running,
                'rungs': rungs, 'files': hashes(out)}
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='utf-8')
    hold(out / MARKER, kind='inputs', backup_sha256=backup_hash)
    print(f'{len(running)} adventures and {len(rungs)} rungs in {out}, {len(manifest["files"])} files hashed')
    prune('inputs')
    return 0


def _ssh(host, command):
    return subprocess.run(['ssh', '-o', 'BatchMode=yes', host, command], capture_output=True, text=True, check=True).stdout.strip()


def host_sha256(host, path):
    return _ssh(host, f"sha256sum '{path}'").split()[0]


def pull(host, source, names, to):
    """Copy the files ``names`` of the host's folder ``source`` into ``to`` under fixed partial names, and check the
    first one's sha256 against the host's. Returns that sha256 and the partial path of each name. The next pull
    overwrites a partial copy that a failed one left."""
    there = host_sha256(host, f'{source}/{names[0]}')
    partials = {name: Path(to) / f'.fetch-partial{Path(name).suffix}' for name in names}
    for name, partial in partials.items():
        subprocess.run(['scp', '-o', 'BatchMode=yes', '-q', f'{host}:{source}/{name}', str(partial)], check=True)
    if checksum(partials[names[0]]) != there:
        raise SystemExit("fetch: the copy's sha256 differs from the host's")
    return there, partials


def fetch(args):
    """Copy the host's newest backup and its json into the soak's backups folder, checked against the host's sha256,
    then mark the copy as the soak's own and prune older copies. A copy already there under that name is left as it
    is. Prints the copy's path last."""
    newest = _ssh(args.host, f"cd '{args.folder}' && ls -t backups/*.tar.gz | grep -v '^backups/rewind-undo-' | head -1")
    if not newest:
        raise SystemExit('fetch: the host has no backup')
    backups = soak_root() / 'backups'
    backups.mkdir(parents=True, exist_ok=True)
    copy = backups / Path(newest).name
    if copy.exists():
        if checksum(copy) != host_sha256(args.host, f'{args.folder}/{newest}'):
            raise SystemExit(f"fetch: {copy} is there and its sha256 differs from the host's, kept it")
        print(copy)
        return 0
    names = [copy.name, f'{copy.name.removesuffix(".tar.gz")}.json']
    there, partials = pull(args.host, f'{args.folder}/backups', names, backups)
    for name, partial in partials.items():
        partial.replace(backups / name)
    hold(copy.with_name(f'{copy.name}.{MARKER}'), kind='backup', source=copy.name, sha256=there)
    prune('backup')
    print(copy)
    return 0


def _cartridges(folder):
    return {hashlib.sha1(path.read_bytes()).hexdigest(): path for path in sorted(Path(folder).iterdir())
            if path.is_file() and path.stat().st_size <= 0x800000}


def seed_rung(ladder, out, roms, reference):
    """Copy a post-game rung with every box full of seeded copies of species it already owns."""
    info = json.loads((ladder / 'ladder.json').read_text(encoding='utf-8'))
    rom = _cartridges(roms).get(info['rom_sha1'])
    if rom is None:
        raise SystemExit(f'no cartridge in {roms} has SHA-1 {info["rom_sha1"]}')
    out.mkdir(parents=True)
    env = dict(os.environ, POKESIM_GEN1_VARIANT='yellow' if info['game'] == 'yellow' else 'red',
               GEN2_DATA_DIR=str(reference))
    subprocess.run([sys.executable, str(Path(__file__).resolve()), 'seed-rung', str(ladder / RUNG), str(rom),
                    str(info['generation']), info['game'], str(out)], env=env, check=True)
    return {'game': info['game'], 'generation': info['generation'], 'rom_sha1': info['rom_sha1'], 'backlog': BACKLOG}


def seed_rung_state(args):
    """Fill every box of the rung's state. Runs in its own process, since Gen I data depends on the variant."""
    import gzip
    import io
    from pokesim.checkpoints import open_state
    with open_state(args.rung / 'start.state') as handle:
        raw = handle.read()
    rom = args.rom.read_bytes()
    if args.generation == 1:
        from pokecore.emulator import Emulator as CoreEmulator
        from pokesim.ram import BOX_CAPACITY, BOX_COUNT, read_snapshot
        from pokesim.strategy_data import SPECIES
        from pokesim.trade.boxes import write_slot
        from pokesim.trade.event import gift_slot
        from pokesim.yellow import open_emulator
        internal = {entry['dex']: species for species, entry in SPECIES.items() if entry.get('dex')}
        pb = open_emulator(io.BytesIO(rom), default=CoreEmulator, yellow=args.game == 'yellow', window='null',
                           sound_emulated=False)
        try:
            pb.load_state(io.BytesIO(raw))
            snap = read_snapshot(pb.memory, 0)
            owned = sorted(dex for dex in snap.owned if dex in internal)
            for box in range(1, BOX_COUNT + 1):
                for position in range(snap.box_counts[box - 1] + 1, BOX_CAPACITY + 1):
                    dex = owned[(box * BOX_CAPACITY + position) % len(owned)]
                    write_slot(pb.memory, box, position, gift_slot(f'live-soak:{args.game}:{box}:{position}', internal[dex]))
            filled = read_snapshot(pb.memory, 0).box_counts
            output = io.BytesIO()
            pb.save_state(output)
        finally:
            pb.stop(save=False)
    else:
        from pokecore.gen2 import clock
        from pokecore.gen2.ram import read_snapshot
        from pokecore.gen2.resets import box_gift
        from pokesim.gen2.data import GameData
        from pokesim.scenarios import gen2_data_root
        data = GameData.load(gen2_data_root(), args.game)
        pb = clock.boot(str(args.rom), sound=False)
        try:
            pb.load_state(io.BytesIO(raw))
            snap = read_snapshot(pb.memory, data, 0)
            owned = sorted(snap.owned)
            for box, count in enumerate(snap.box_counts):
                for position in range(count, 20):
                    dex = owned[(box * 20 + position) % len(owned)]
                    box_gift(pb.memory, data, dex, f'live-soak:{args.game}:{box}:{position}', box, position)
            filled = read_snapshot(pb.memory, data, 0).box_counts
            output = io.BytesIO()
            pb.save_state(output)
        finally:
            pb.stop(save=False)
    with gzip.open(args.rung / 'start.json') as handle:
        metadata = json.load(handle)
    metadata.pop('sha256', None)
    (args.out / 'start.state').write_bytes(output.getvalue())
    (args.out / 'start.json').write_text(json.dumps(metadata) + '\n', encoding='utf-8')
    print(f'{args.game}: boxes now hold {list(filled)}')
    return 0


# Runner, inside each commit's own tree and environment ---------------------------------------------

def _readonly(path):
    # Each commit's runner reads with its own pokesim.state, which every playable commit has since #452.
    from pokesim import state
    return state.connect(path, read_only=True, timeout=30)


def _kv_bytes(db):
    return db.execute('SELECT COALESCE(SUM(LENGTH(k) + LENGTH(v)), 0) FROM kv').fetchone()[0]


def _new_receipts(db, after):
    """The capture receipts added after rowid `after`, oldest first, and the rowid to read after next.
    A soak only adds receipts, since only an owner restart empties them, so a poll reads the new rows
    and not the whole history again."""
    rows = db.execute('SELECT rowid, fingerprint, dex, recorded_at FROM capture_receipts WHERE rowid > ? ORDER BY rowid',
                      (after,)).fetchall()
    return [tuple(row[1:]) for row in rows], rows[-1][0] if rows else after


def _goal(states):
    """The collection project the policy works on, by its key, from the newest autosave's manifest."""
    from pokesim.state import manifests
    try:
        project = ((manifests.newest(states) or {}).get('policy_state') or {}).get('collection', {}).get('project')
    except AttributeError:
        return 'unknown'
    if not project:
        return 'none'
    return str(project.get('key') or project.get('method') or 'unknown')


def _held(game, dex_of):
    """The best DV tail kept of each species, lower is better, and every species held."""
    from pokesim.investment import assessment
    best = {}
    for mon in [*(game or {}).get('party', []), *((game or {}).get('storage') or {}).get('pokemon', [])]:
        if mon.get('egg'):
            continue
        dex = dex_of(mon)
        if not dex:
            continue
        tail = assessment(mon)['dv_top_percent']
        tail = 100.0 if tail is None else tail
        best[dex] = min(best.get(dex, 100.0), tail)
    return best


class Catches:
    """Each catch from capture_receipts, with the goal it ran under and whether it improved the PC.

    A catch improves the PC when it is the first copy of its species, a new Pokédex entry, or when its
    own copy is RARITY_STEP times rarer than the rarest copy held when it arrived, as the catch rule
    keeps it. A catch whose copy was not rated falls back to the best kept DV tail, judged against the
    poll before. The worker reports a catch a moment after it writes the receipt, so a catch seen at
    one poll is judged at the next.
    """

    def __init__(self):
        self.rows, self.waiting, self.goal, self.credited = [], [], 'none', {}
        self.older = self.latest = None
        self.arrivals, self.polls = {}, 0

    def poll(self, receipts, goal, best, arrivals=None):
        """``arrivals`` is Copies.poll's new copies of this poll by species, each its rarity and the rarest
        copy held before it. A catch takes one that arrived at its receipt's poll or the next."""
        if self.latest is None:
            # Catches before the first poll are judged against the PC as first seen.
            self.latest = best
        self.polls += 1
        for dex, copies in (arrivals or {}).items():
            self.arrivals.setdefault(dex, []).extend((self.polls, *copy) for copy in copies)
        older = self.older if self.older is not None else self.latest
        for fingerprint, dex, recorded_at in self.waiting:
            _, rarity, best_held = (self.arrivals.get(dex) or [(None, None, None)]).pop(0)
            if rarity is not None:
                improved = best_held is None or rarity * RARITY_STEP <= best_held + 1e-12
                tail, bar = rarity, best_held
            else:
                # One better copy is credited to one catch, though the next catch is judged against the same poll.
                bar = min(older.get(dex, float('inf')), self.credited.get(dex, float('inf')))
                improved = dex in best and best[dex] < bar - 1e-9
                if improved:
                    self.credited[dex] = best[dex]
                tail = best.get(dex)
            self.rows.append({'at': recorded_at, 'dex': dex, 'goal': self.goal, 'improved': improved,
                              'gift': fingerprint.startswith('gift-event:'),
                              'tail': tail if improved else None, 'bar': bar if improved else None,
                              'rarity': rarity, 'best_held': best_held})
        # A copy no catch took by the poll after it arrived came some other way, as a trade or a gift.
        self.arrivals = {dex: [copy for copy in copies if copy[0] == self.polls]
                         for dex, copies in self.arrivals.items()}
        self.waiting, self.goal = list(receipts), goal
        self.older, self.latest = self.latest, best

    def finish(self, best, rarest=None):
        """``rarest`` is Copies.rarest at the end, to judge a rated catch by the same rater."""
        self.poll([], self.goal, best)
        for row in self.rows:
            # Kept while the PC still holds its copy or a rarer one at the end.
            held = best if row['rarity'] is None else (rarest or {})
            row['kept'] = bool(row['improved'] and row['dex'] in held and held[row['dex']] <= row['tail'] + 1e-9)
        return self.rows


class RatingFailed(RuntimeError):
    """The judge cannot rate copies with the weights the adventure uses, so the run fails."""


class CartridgeRarity:
    """A Gen I copy's rarity as the adventure's own process rates it. The weights count the TMs its
    cartridge teaches, and this runner loads no cartridge and one Gen I variant, so a helper process
    gets the adventure's cartridge at ROM_PATH and its variant, as runtime/settings.py gives a worker."""

    def __init__(self, rom):
        import pokesim
        from pokesim.cartridges import identify
        try:
            cartridge = identify(Path(rom).read_bytes())
        except OSError as error:
            raise RatingFailed(f'its cartridge could not be read ({error.strerror or error})') from error
        if cartridge is None:
            raise RatingFailed('its cartridge is not one PokeSim knows')
        # The helper imports the same pokesim as this runner, the tree of the commit under test.
        tree = str(Path(pokesim.__file__).resolve().parents[1])
        env = dict(os.environ, ROM_PATH=str(rom), POKESIM_GEN1_VARIANT='yellow' if cartridge.version == 'yellow' else 'red',
                   PYTHONPATH=os.pathsep.join(filter(None, (tree, os.environ.get('PYTHONPATH')))))
        self.process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'rate-copies'], env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.ask(None, None)

    def ask(self, dex, dvs):
        try:
            self.process.stdin.write(json.dumps([dex, dvs]) + '\n')
            self.process.stdin.flush()
            line = self.process.stdout.readline()
        except OSError:
            line = ''
        if not line:
            raise RatingFailed('the rating helper exited')
        answer = json.loads(line)
        if 'error' in answer:
            raise RatingFailed(answer['error'])
        return answer['tail']

    def __call__(self, dex, dvs):
        return self.ask(dex, dvs)

    def close(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            self.process.wait(timeout=30)


def rate_copies(args):
    """The helper behind CartridgeRarity: a [dex, dvs] line in, a {"tail"} or {"error"} line out. The first
    line, [null, null], only checks that the cartridge's TMs were read."""
    from pokesim.investment import cartridge_machines, dex_rarity, families, rom_configured
    from pokesim.rarity import RatingUnavailable

    def reply(answer):
        print(json.dumps(answer), flush=True)
    try:
        if not rom_configured():
            raise RatingUnavailable('No cartridge is configured')
        families()
        if not cartridge_machines()[0]:
            raise RatingUnavailable('The cartridge gave no TMs')
    except RatingUnavailable as error:
        reply({'error': f'its cartridge cannot rate copies, {error}'})
        return 1
    for line in sys.stdin:
        dex, dvs = json.loads(line)
        reply({'tail': None if dex is None else dex_rarity(dex, dvs)})
    return 0


def _rarity(manager, adventure):
    """A copy's rarity for its family from its Pokédex number and DVs, as the commit under test rates
    it, or its DV tail when that commit has no rarity.py. Raises RatingFailed when a Gen I commit with
    rarity.py cannot rate with its adventure's cartridge."""
    try:
        if adventure['version'] in ('gold', 'silver', 'crystal'):
            from pokesim.gen2.data import GameData
            from pokesim.gen2.release import rarity
            return rarity(GameData.load(manager.assets.game_data_dir, adventure['version']))
        from pokesim.investment import dex_rarity  # noqa: F401  (rate_copies uses it in the helper)
        return CartridgeRarity(manager.assets.rom_path(adventure['rom_id']))
    except ImportError:
        from pokesim.investment import assessment

        def tail(dex, dvs):
            top = assessment({'dvs': dvs})['dv_top_percent']
            return None if top is None else top / 100
        return tail


class Copies:
    """Every held copy at each poll, to find a catch released at its first PC visit and a release that
    takes a copy rarer than every newer copy, of any species, that pushed it out. When the commit sends
    PC scores, the release is judged by them instead, as the release order is.

    A copy is followed by its DVs, which evolution keeps, so its species is the latest one seen. A PC
    visit is a run of poll intervals with a release in the journal. A copy released at the first visit after it
    arrived counts unless a rarer copy of its species that arrived after it is still held, as when a
    hunt's best copy is replaced by a better one.

    ``first_wave`` counts the releases of the first visit after the start, or stays None when the run
    released nothing. A change to the scores re-ranks every PC at that visit, so it shows the size of
    that wave.

    A release may only take a spare stored copy, in both gens. ``best_copy`` holds each release of a
    species' rarest copy by the judge's own rater while others stay, ``only_copy`` each that leaves no
    copy of its species in the party or the PC, ``locked`` each of a copy the trade preferences lock
    (Keep) and ``from_party`` each of a copy in the party at the poll before, at any poll of the
    visit or since the player entered its map, as a team member, trainee or League partner deposited
    there is. A Gen II spare withdrawn only to take its item off is no team member (_errands).

    A poll can read the party and the PC while a copy moves between them, so a copy missing at one poll
    and back at a later one never left. Its rows are withdrawn and it is no new arrival.
    """

    def __init__(self, rarity):
        self.rarity, self.held, self.dex, self.tails, self.scores = rarity, None, {}, {}, {}
        self.arrived, self.visits, self.polls, self.last_visit, self.visiting = {}, {}, 0, 0, None
        self.first_visit, self.pushed_out = [], []
        self.best_copy, self.only_copy, self.locked, self.from_party = [], [], [], []
        self.party, self.locks, self.where, self.carrying, self.errands = set(), set(), None, set(), set()
        self.first_wave, self.wave_over = None, False
        # Each judged copy's count before it went and the rows it added, until it comes back.
        self.gone = {}

    def rarest(self):
        """The rarest copy held of each species at the last poll."""
        found = {}
        for key in self.held or {}:
            tail = self.tail(key)
            if tail is not None:
                dex = self.dex.get(key)
                found[dex] = min(found.get(dex, tail), tail)
        return found

    def tail(self, key):
        if key not in self.tails:
            self.tails[key] = self.rarity(self.dex.get(key), list(key))
        return self.tails[key]

    def poll(self, game, dex_of, released, scores=None):
        """``released`` is the releases the journal shows since the last poll, or whether it shows one.
        ``scores`` gives boxed copies' PC scores by DVs (_pc_scores). A released copy keeps its last one."""
        self.scores.update(scores or {})
        if released and not self.wave_over:
            self.first_wave = (self.first_wave or 0) + int(released)
        elif self.first_wave is not None:
            self.wave_over = True
        current, party, locks, carrying, bare = {}, set(), set(), set(), set()
        members = len((game or {}).get('party', []))
        for index, mon in enumerate([*(game or {}).get('party', []), *((game or {}).get('storage') or {}).get('pokemon', [])]):
            dvs = mon.get('dvs')
            if mon.get('egg') or not isinstance(dvs, (list, tuple)) or len(dvs) != 5:
                continue
            key = tuple(dvs)
            current[key] = current.get(key, 0) + 1
            if index < members:
                party.add(key)
            if 'held_item' in mon and not mon['held_item']:
                bare.add(key)
            elif 'held_item' in mon and index >= members:
                carrying.add(key)
            if mon.get('trade_locked'):
                locks.add(key)
            if self.dex.get(key) != dex_of(mon):
                self.dex[key] = dex_of(mon)
                self.tails.pop(key, None)
        self.polls += 1
        if self.held is None:
            self.held, self.party, self.locks, self.where = current, party, locks, (game or {}).get('map')
            self.carrying, self.errands = set(carrying), set()
            return {}
        back = {key for key, (count, _) in self.gone.items() if current.get(key, 0) >= count}
        for key in back:
            for rows, row in self.gone.pop(key)[1]:
                rows.remove(row)
        arrivals = {}
        for key in current:
            if key not in self.held and key not in back:
                self.arrived.setdefault(key, self.polls)
                # Its rarity and the rarest copy of its species held before it, for Catches.
                held = [self.tail(other) for other in self.held if self.dex.get(other) == self.dex.get(key)]
                held = [value for value in held if value is not None]
                arrivals.setdefault(self.dex.get(key), []).append((self.tail(key), min(held, default=None)))
        if released:
            if self.visiting is None:
                # One visit can release over several polls, so it ends at the first poll without one.
                self.visiting = set(self.held)
            for key, count in self.held.items():
                if current.get(key, 0) < count:
                    lists = (self.first_visit, self.pushed_out, self.best_copy, self.only_copy, self.locked,
                             self.from_party)
                    sizes = [len(rows) for rows in lists]
                    self._judge(key, current)
                    self.gone[key] = (count, [(rows, row) for rows, size in zip(lists, sizes) for row in rows[size:]])
        elif self.visiting is not None:
            for key in current:
                if key in self.visiting:
                    self.visits[key] = self.visits.get(key, 0) + 1
            self.visiting, self.last_visit = None, self.polls - 1
        # A visit keeps every party member seen on its map or at its polls, as pcvalue.VisitTeam does, so a
        # deposit there is still a team member at its releases.
        where = (game or {}).get('map')
        same = self.visiting is not None or where is not None and where == self.where
        self._errands(carrying, bare, party, same)
        self.party, self.where = ((self.party | party) if same else party) - self.errands, where
        self.held, self.locks = current, locks
        return arrivals

    def _errands(self, carrying, bare, party, same):
        """A Gen II spare boxed with an item at this visit that loses the item in the party made one trip for
        the item route (gen2.ledger.unequip_step), so it is no team member at its release. One withdrawn
        for a role keeps its item, so it is still a member."""
        if not same:
            self.carrying, self.errands = set(), set()
        self.carrying |= carrying - (self.party if same else set())
        self.errands |= {key for key in bare & self.carrying if key in self.party | party}

    def _judge(self, key, current):
        from pokecore.dvs import is_shiny
        tail, dex = self.tail(key), self.dex.get(key)
        same = [other for other in current if other in self.arrived and other != key and self.dex.get(other) == dex
                and self.tail(other) is not None]
        row = {'dex': dex, 'dvs': list(key), 'tail': tail}
        others = [other for other in current if other != key and self.dex.get(other) == dex]
        if not current.get(key) and not others:
            self.only_copy.append(row)
        # Each Unown letter is its own entry, so the rarest Unown of all is no measure of one letter's best.
        kept = [self.tail(other) for other in others]
        kept = [value for value in kept if value is not None]
        if tail is not None and kept and not current.get(key) and dex != 201 and tail < min(kept):
            self.best_copy.append({**row, 'kept': min(kept)})
        if key in self.locks:
            self.locked.append(row)
        if key in self.party:
            self.from_party.append(row)
        if key in self.arrived and not self.visits.get(key):
            replaced = tail is not None and any(self.arrived[other] > self.arrived[key] and self.tail(other) < tail
                                                for other in same)
            if not replaced:
                self.first_visit.append(row)
        # Every copy that arrived since the last visit, of any species, filled the boxes this visit
        # empties. A shiny is kept whatever its DVs, so it is no measure of the copy it pushed out. Nor
        # is a copy no release may take: the rarest or only copy of its species, as Soak Yellow's gift
        # Mew was when a rarer Grimer went, a party member or a Keep.
        rarest = {}
        for other in current:
            if self.tail(other) is not None:
                rarest[self.dex.get(other)] = min(rarest.get(self.dex.get(other), 1.0), self.tail(other))
        newer = [other for other in current if other in self.arrived and other != key
                 and self.arrived[other] > self.last_visit and self.tail(other) is not None
                 and not is_shiny({'dvs': list(other)}) and other not in self.party | self.locks
                 and self.tail(other) > rarest[self.dex.get(other)]]
        if tail is None or not newer:
            return
        if key in self.scores and all(other in self.scores for other in newer):
            # The release order is by PC score, so a trade's, a partner's or trade demand's points may
            # keep a commoner copy. Only a release that outscores a copy kept fails.
            kept = min(newer, key=self.scores.get)
            if self.scores[key] > self.scores[kept]:
                self.pushed_out.append({**row, 'by': self.tail(kept), 'score': self.scores[key],
                                        'by_score': self.scores[kept]})
        elif tail < min(self.tail(other) for other in newer):
            self.pushed_out.append({**row, 'by': min(self.tail(other) for other in newer)})


def _pc_scores(child, game, boxed):
    """The boxed copies' DVs and their PC scores (pcvalue.annotate), read from the PC view only when the
    boxes change. An empty map when the commit sends none. A copy without a score is judged by its tail."""
    stored = sorted(tuple(mon['dvs']) for mon in ((game or {}).get('storage') or {}).get('pokemon') or []
                    if isinstance(mon.get('dvs'), (list, tuple)) and len(mon['dvs']) == 5)
    if not stored or stored == boxed:
        return boxed, {}
    try:
        payload = child.request('GET', '/api/pokedex/status?view=pc')
    except RuntimeError:
        return boxed, {}
    scores = {tuple(mon['dvs']): mon['pc_value']['score'] for mon in ((payload or {}).get('storage') or {}).get('pokemon') or []
              if isinstance(mon.get('dvs'), (list, tuple)) and len(mon['dvs']) == 5
              and isinstance(mon.get('pc_value'), dict) and 'score' in mon['pc_value']}
    return stored, scores


def _names(manager, adventure):
    """Every spelling of each species name, by its key, for the version."""
    if adventure['version'] in ('gold', 'silver', 'crystal'):
        from pokesim.gen2.data import GameData
        data = GameData.load(manager.assets.game_data_dir, adventure['version'])
        return {species_key(entry['name']): entry['dex'] for entry in data.species.values()
                if 1 <= entry.get('dex', 0) <= 251}
    return gen1_names()


def gen1_names():
    """Gen I gifts spell a species as strategy data does, SQUIRTLE or MR_MIME, and releases as RAM does."""
    from pokesim.ram import SPECIES_NAMES
    from pokesim.strategy_data import SPECIES
    names = {species_key(entry['name']): entry['dex'] for entry in SPECIES.values() if entry.get('dex')}
    names.update({species_key(name): SPECIES[species]['dex'] for species, name in SPECIES_NAMES.items()
                  if species in SPECIES and SPECIES[species].get('dex')})
    return names


def _dex_of(version):
    if version in ('gold', 'silver', 'crystal'):
        return lambda mon: mon.get('dex') or mon.get('species')
    from pokesim.strategy_data import SPECIES
    return lambda mon: mon.get('dex') or SPECIES.get(mon.get('species'), {}).get('dex')


def _worker_log(folder, problem=WORKER_ERROR):
    """Reloads by save name, and the lines matching `problem`, in this run's two worker logs."""
    lines = []
    for name in ('worker.previous.log', 'worker.log'):
        path = folder / 'logs' / name
        if path.exists():
            lines += path.read_text(encoding='utf-8', errors='replace').splitlines()
    reloads, errors = {}, []
    for line in lines:
        if match := RELOADING.search(line):
            reloads[match.group(1)] = reloads.get(match.group(1), 0) + 1
        if problem.search(line):
            errors.append(line[:300])
    return reloads, errors


def play_one(manager, aid, frames, progress):
    from pokesim.app.registry import identifier
    adventure = manager.registry.adventure(aid)
    folder = manager.registry.root / 'adventures' / aid
    settings = {**adventure['settings'], 'speed': 0, 'seed': SEED, 'league_rewards': True, 'mew_event': True,
                'auto_start': False}
    manager.registry.update(aid, settings=settings)
    database = folder / 'pokesim.sqlite'
    with _readonly(database) as db:
        first_event = db.execute('SELECT COALESCE(MAX(id), 0) FROM events').fetchone()[0]
        has_receipts = db.execute("SELECT 1 FROM sqlite_master WHERE name='capture_receipts'").fetchone()
        receipts_before = {row[0] for row in db.execute('SELECT fingerprint FROM capture_receipts')} if has_receipts else set()
        after = db.execute('SELECT COALESCE(MAX(rowid), 0) FROM capture_receipts').fetchone()[0] if has_receipts else 0
        kv_before = _kv_bytes(db)
    db.close()
    result = {'id': aid, 'name': adventure['name'], 'version': adventure['version'], 'failed': None}
    names, dex_of, catches = _names(manager, adventure), _dex_of(adventure['version']), Catches()
    try:
        rarity = _rarity(manager, adventure)
    except RatingFailed as error:
        result['failed'] = f'the judge cannot rate copies as the adventure does, {error}'
        progress(f'{adventure["name"]}: failed: {result["failed"]}')
        return result
    copies, releases = Copies(rarity), 0
    began = time.monotonic()
    manager.registry.request_lifecycle(aid, 'start', identifier())
    manager.start_adventure(aid)
    start = end = None
    held_start = held_end = None
    help_reason = None
    best, boxed = {}, None
    try:
        while True:
            if time.monotonic() - began > ADVENTURE_TIMEOUT:
                result['failed'] = f'under {frames} frames in {ADVENTURE_TIMEOUT} seconds'
                break
            try:
                status = manager.supervisor.child(aid).request('GET', '/api/state?storage=1')
            except RuntimeError:
                row = manager.registry.adventure(aid)
                if row['state'] == 'failed':
                    result['failed'] = f'the worker failed, {row.get("error")}'
                    break
                time.sleep(POLL_SECONDS)
                continue
            frame, game = status.get('frame') or 0, status.get('game')
            if start is None:
                if not game:
                    time.sleep(POLL_SECONDS)
                    continue
                start, held_start = frame, len(game.get('party', [])) + len(((game.get('storage') or {}).get('pokemon')) or [])
                # A new adventure writes its whole store on boot, which is not growth.
                with _readonly(database) as db:
                    kv_before = _kv_bytes(db)
                db.close()
                result['status_keys'] = sorted(status)
                result['sample_mon'] = next(iter(((game.get('storage') or {}).get('pokemon')) or game.get('party') or [{}]), {})
            best = _held(game, dex_of)
            with _readonly(database) as db:
                fresh, after = _new_receipts(db, after)
                goal = _goal(database.parent / 'states')
                released = db.execute("SELECT COUNT(*) FROM events WHERE id > ? AND type = 'release'",
                                      (first_event,)).fetchone()[0]
            db.close()
            boxed, scores = _pc_scores(manager.supervisor.child(aid), game, boxed)
            try:
                arrivals = copies.poll(game, dex_of, released - releases, scores)
            except RatingFailed as error:
                result['failed'] = f'the judge cannot rate copies as the adventure does, {error}'
                break
            catches.poll(fresh, goal, best, arrivals)
            releases = released
            help_reason = (status.get('help_request') or {}).get('reason')
            end = frame
            held_end = len(game.get('party', [])) + len(((game.get('storage') or {}).get('pokemon')) or []) if game else held_end
            if frame - start >= frames:
                break
            time.sleep(POLL_SECONDS)
        # Rate the copies held at the end while the cartridge's rating helper still runs.
        rarest = copies.rarest()
    finally:
        manager.registry.request_lifecycle(aid, 'stop', identifier())
        manager.supervisor.stop(aid)
        if isinstance(rarity, CartridgeRarity):
            rarity.close()
    with _readonly(database) as db:
        events = db.execute('SELECT id, ts, type, title, LENGTH(title) + LENGTH(COALESCE(body, \'\')) FROM events '
                            'WHERE id > ? ORDER BY id', (first_event,)).fetchall()
        receipts = [row for row in db.execute('SELECT fingerprint, dex, recorded_at FROM capture_receipts ORDER BY recorded_at')
                    if row[0] not in receipts_before]
        kv_after = _kv_bytes(db)
        ledger = db.execute("SELECT v FROM kv WHERE k='league-rewards-v1'").fetchone()
    db.close()
    reloads, errors = _worker_log(folder)
    result.update(frames=(end or 0) - (start or 0), wall_seconds=round(time.monotonic() - began, 1),
                  events=[[row[0], row[1], row[2], row[3]] for row in events],
                  journal_bytes=sum(row[4] for row in events), kv_bytes=kv_after - kv_before,
                  receipts=[list(row) for row in receipts], catches=catches.finish(best, rarest),
                  held_start=held_start, held_end=held_end, reloads=reloads, errors=len(errors),
                  error_lines=errors[:5], help=help_reason, names=names,
                  first_visit=copies.first_visit, pushed_out=copies.pushed_out, first_wave=copies.first_wave,
                  best_copy=copies.best_copy, only_copy=copies.only_copy, locked_release=copies.locked,
                  party_release=copies.from_party,
                  ledger=json.loads(ledger[0]) if ledger else None)
    progress(f'{adventure["name"]}: {result["frames"]} frames in {result["wall_seconds"]}s'
             + (f', failed: {result["failed"]}' if result['failed'] else ''))
    return result


def _game_state(manager, aid, deadline):
    """The worker's next state that shows a game, or None and the reason there is none."""
    while time.monotonic() < deadline:
        try:
            status = manager.supervisor.child(aid).request('GET', '/api/state')
        except RuntimeError:
            row = manager.registry.adventure(aid)
            if row['state'] == 'failed':
                return None, f'the worker failed, {row.get("error")}'
        else:
            if status.get('game'):
                return status, None
        time.sleep(POLL_SECONDS)
    return None, f'out of time after {SMOKE_TIMEOUT} seconds'


def smoke_one(manager, aid, frames, progress):
    """Boot one adventure, play `frames`, stop it so it saves, and boot it again from that save."""
    from pokesim.app.registry import identifier
    from pokesim.checkpoints import CheckpointStore
    adventure = manager.registry.adventure(aid)
    folder = manager.registry.root / 'adventures' / aid
    manager.registry.update(aid, settings={**adventure['settings'], 'speed': 0, 'seed': SEED, 'auto_start': False})
    result = {'id': aid, 'name': adventure['name'], 'version': adventure['version'], 'failed': None}
    began = time.monotonic()
    deadline = began + SMOKE_TIMEOUT
    running = False

    def start():
        nonlocal running
        running = True
        manager.registry.request_lifecycle(aid, 'start', identifier())
        manager.start_adventure(aid)
        return _game_state(manager, aid, deadline)

    def stop():
        nonlocal running
        running = False
        manager.registry.request_lifecycle(aid, 'stop', identifier())
        manager.supervisor.stop(aid)

    def steps():
        status, why = start()
        if why:
            return f'did not load, {why}'
        loaded = played = status.get('frame') or 0
        while played - loaded < frames:
            time.sleep(POLL_SECONDS)
            status, why = _game_state(manager, aid, deadline)
            if why:
                return f'stopped playing at frame {played}, {why}'
            played = status.get('frame') or 0
        result.update(loaded=loaded, played=played)
        try:
            stop()
        except RuntimeError as error:
            return f'the save on stop failed, {error}'
        states = CheckpointStore(folder / 'states')
        newest = states.latest_state()
        result['saved'] = saved = (states.checkpoint_metadata(newest) or {}).get('frame') if newest else None
        if saved is None or saved < played:
            return f'stopped at frame {played} but the newest save is from frame {saved}'
        status, why = start()
        if why:
            return f'did not load its own save, {why}'
        result['reloaded'] = reloaded = status.get('frame') or 0
        if reloaded < saved:
            return f'loaded frame {reloaded}, older than its save at frame {saved}'
        try:
            stop()
        except RuntimeError as error:
            return f'the second stop failed, {error}'
        return None

    try:
        result['failed'] = steps()
    except Exception as error:
        result['failed'] = f'{type(error).__name__}: {error}'
    finally:
        if running:
            try:
                stop()
            except Exception as error:
                result['failed'] = result['failed'] or f'did not stop, {error}'
    errors = _worker_log(folder, SMOKE_ERROR)[1]
    result.update(wall_seconds=round(time.monotonic() - began, 1), errors=len(errors), error_lines=errors[:5])
    if errors and not result['failed']:
        result['failed'] = (f'{len(errors)} error {"line" if len(errors) == 1 else "lines"} in its worker log, '
                            f'the first {errors[0]}')
    progress(f'{adventure["name"]}: {result.get("played", 0) - result.get("loaded", 0)} frames in '
             f'{result["wall_seconds"]}s' + (f', failed: {result["failed"]}' if result['failed'] else ''))
    return result


def _log_mark(folder):
    """Where a worker's log ends now, as its file's inode and size."""
    path = folder / 'logs' / 'worker.log'
    return (path.stat().st_ino, path.stat().st_size) if path.exists() else (None, 0)


def _errors_since(folder, mark):
    """The lines matching SMOKE_ERROR that a worker logged after ``mark``. The supervisor rotates a
    full worker.log to worker.previous.log, so the marked file may now carry that name."""
    inode, offset = mark
    lines = []
    for name in ('worker.previous.log', 'worker.log'):
        path = folder / 'logs' / name
        if not path.exists() or name != 'worker.log' and path.stat().st_ino != inode:
            continue
        with path.open('rb') as log:
            log.seek(offset if path.stat().st_ino == inode else 0)
            lines += log.read().decode('utf-8', errors='replace').splitlines()
    return [line[:300] for line in lines if SMOKE_ERROR.search(line)]


def trade_pass(manager, ids, progress):
    """Boot every adventure at once and run one automatic trade pass over them, as the live coordinator
    does every ten seconds (Coordinator.schedule_once).

    Auto trading is on for every copy, so each offer is rated for every other adventure of its owner,
    and the receiver is asked whether it would keep the best one. The trade the pass picks never starts.
    Every offer is then rated for every other adventure of its owner directly as well. Every adventure
    must give its inventory, the pass must rate an offer when there is one, and every adventure must
    play on past the pass, so its own decisions run beside it. A pass or a rating that raises, or an
    error line in a worker log after it starts, fails it.
    """
    from pokesim.app import coordinator as cable, trade_settings
    from pokesim.app.registry import identifier
    coordinator = manager.coordinator
    result = {'id': TRADE_PASS, 'name': 'Trade pass', 'version': '', 'failed': None}
    began = time.monotonic()
    deadline = began + TRADE_PASS_TIMEOUT
    folders = {aid: manager.registry.root / 'adventures' / aid for aid in ids}
    marks = {aid: _log_mark(folder) for aid, folder in folders.items()}
    picked, running = [], []

    def name(aid):
        return manager.registry.adventure(aid)['name']

    def propose(data, **_):
        picked.append(data)
        raise cable.Waiting('the smoke starts no trade')

    def inventory(aid):
        while True:
            try:
                return coordinator.inventory(aid)
            except (RuntimeError, OSError) as error:
                # A worker whose game thread is busy answers 409, and the coordinator asks again later.
                if time.monotonic() >= deadline:
                    raise RuntimeError(f'{name(aid)} gave no inventory, {error}') from error
                time.sleep(POLL_SECONDS)

    def playing(aid, after):
        while True:
            status, why = _game_state(manager, aid, deadline)
            if why:
                return None, why
            if (status.get('frame') or 0) > after and manager.registry.adventure(aid)['state'] == 'running':
                return status.get('frame'), None
            time.sleep(POLL_SECONDS)

    def steps():
        manager.registry.set_setting('max_running', len(ids))
        for aid in ids:
            trade_settings.update(manager.registry, aid, enabled=True)
            manager.registry.request_lifecycle(aid, 'start', identifier())
            manager.start_adventure(aid)
            running.append(aid)
        frames = {}
        for aid in ids:
            frames[aid], why = playing(aid, -1)
            if why:
                return f'{name(aid)} did not load, {why}'
        inventories = {aid: inventory(aid) for aid in ids}
        result.update(inventories=len(inventories),
                      offers=sum(len(inv.get('offers') or ()) for inv in inventories.values()))
        coordinator.propose = propose
        try:
            coordinator.schedule_once()
        finally:
            del coordinator.propose
        # The pass counts the offers it rated itself, so the count follows however it rates them.
        result.update(rated=sum(coordinator.pass_rated.values()), picked=bool(picked))
        # Then every offer for every other adventure of its owner, which the pass above leaves out for
        # an adventure that traded in the last few minutes or a Pokémon a hand-picked trade holds.
        owners = {aid: manager.registry.adventure(aid).get('owner_id') for aid in ids}
        pairs = 0
        for left_id, left in inventories.items():
            for right_id, right in inventories.items():
                if left_id != right_id and owners[left_id] == owners[right_id]:
                    for offer in left.get('offers') or ():
                        cable.gain(right, coordinator._offer_for(offer, right))
                        pairs += 1
        result['offers_rated'] = pairs
        if pairs and not result['rated']:
            return f'the pass rated none of the {pairs} offers between adventures of one owner'
        for aid in ids:
            frames[aid], why = playing(aid, frames[aid])
            if why:
                return f'{name(aid)} stopped playing after the pass, {why}'
        return None

    try:
        result['failed'] = steps()
    except Exception as error:
        result['failed'] = f'{type(error).__name__}: {error}'
    finally:
        for aid in running:
            try:
                manager.registry.request_lifecycle(aid, 'stop', identifier())
                manager.supervisor.stop(aid)
            except Exception as error:
                result['failed'] = result['failed'] or f'{name(aid)} did not stop, {error}'
    errors = [f'{name(aid)}: {line}' for aid in ids for line in _errors_since(folders[aid], marks[aid])]
    result.update(wall_seconds=round(time.monotonic() - began, 1), errors=len(errors), error_lines=errors[:5])
    if errors and not result['failed']:
        result['failed'] = (f'{len(errors)} error {"line" if len(errors) == 1 else "lines"} in the worker logs, '
                            f'the first {errors[0]}')
    progress(smoke_line(result))
    return result


def add_rung(manager, rung, info, rom):
    """Create a seeded rung as a new adventure with its gift backlog, as the create route would."""
    from pokesim import rewards
    from pokesim.app.registry import identifier
    from pokesim.checkpoints import CheckpointStore
    from pokesim.store import Store
    asset = manager.assets.install_rom(rom.read_bytes())
    settings = manager.validate_adventure_settings({'league_rewards': True, 'mew_event': True, 'seed': SEED})
    adventure = manager.registry.create(f'Soak {rung.name}', asset['id'], settings, identifier())
    folder = manager.registry.root / 'adventures' / adventure['id']
    metadata = json.loads((rung / 'start.json').read_text(encoding='utf-8'))
    CheckpointStore(folder / 'states').write_checkpoint((rung / 'start.state').read_bytes(), metadata)
    store = Store(folder)
    try:
        with store.transaction() as db:
            # A fixed seed and a backlog of open League claims, so every soak draws the same gifts.
            seed = f'live-soak:{rung.name}'
            rewards.save(db, {**rewards.ledger(db), 'seed': seed})
            rewards.open_claims(db, seed, info['backlog'])
    finally:
        store.close()
    return adventure['id']


def runner(args):
    """Play every copied adventure and rung with `args.play`, play_one for ``run`` or smoke_one for ``smoke``.
    The smoke then runs its trade pass over all of them."""
    from pokesim.app.manager import Manager
    manifest = json.loads((args.inputs / 'manifest.json').read_text(encoding='utf-8'))
    manager = Manager(args.work / 'app', game_data_dir=args.game_data)
    results = []
    try:
        manager.registry.set_setting('max_running', args.parallel)
        roms = _cartridges(args.roms)
        ids = list(manifest['adventures'])
        for name, info in manifest['rungs'].items():
            ids.append(add_rung(manager, args.work / 'rungs' / name, info, roms[info['rom_sha1']]))

        def play(aid):
            return args.play(manager, aid, args.frames, lambda line: print(line, flush=True))
        with ThreadPoolExecutor(args.parallel) as pool:
            results = list(pool.map(play, ids))
        if args.trade:
            results.append(trade_pass(manager, ids, lambda line: print(line, flush=True)))
    finally:
        manager.close()
    (args.work / 'results.json').write_text(json.dumps(results) + '\n', encoding='utf-8')
    return 0


# Invariants ----------------------------------------------------------------------------------------

def repeated_sequence(titles, times=5, longest=20):
    """The shortest run of 2 to ``longest`` titles that repeats ``times`` times in a row, or None."""
    for length in range(2, longest + 1):
        span = length * times
        for start in range(0, len(titles) - span + 1):
            window = titles[start:start + length]
            if len(set(window)) > 1 and all(titles[start + k * length:start + (k + 1) * length] == window
                                            for k in range(1, times)):
                return window
    return None


def churned_species(result, limit=3):
    """Species received and released ``limit`` times with no real progress between, by Pokédex number.

    Receipts are gifts in the journal and catches in capture_receipts, since a catch of a species
    already registered writes no journal entry.
    """
    names = result['names']
    timeline = [(row[1], row[2], row[3]) for row in result['events']]
    timeline += [(at, 'caught', dex) for fingerprint, dex, at in result['receipts'] if not fingerprint.startswith('gift-event:')]
    timeline += [(row['at'], 'improved', row['dex']) for row in result['catches'] if row['improved']]
    received, cycles, worst = {}, {}, {}
    for _, kind, subject in sorted(timeline, key=lambda row: row[0]):
        if kind in REAL_PROGRESS or kind == 'improved':
            received, cycles = {}, {}
            continue
        dex = subject if kind == 'caught' else None
        if kind in ('obtain', 'release'):
            match = (RECEIVED if kind == 'obtain' else RELEASED).match(subject)
            dex = names.get(species_key(match.group(1))) if match else None
        if dex is None:
            continue
        if kind == 'release':
            if received.get(dex):
                received[dex] -= 1
                cycles[dex] = cycles.get(dex, 0) + 1
                worst[dex] = max(worst.get(dex, 0), cycles[dex])
        else:
            received[dex] = received.get(dex, 0) + 1
    return {dex: count for dex, count in sorted(worst.items()) if count >= limit}


def goal_churn(catches, limit=CHURN_CATCHES):
    """Per goal: catches, improvements, their ratio and the longest run of catches with no improvement.
    Gifts are left out, since the goal did not choose them."""
    goals = {}
    for row in catches:
        if row['gift']:
            continue
        goal = goals.setdefault(row['goal'], {'catches': 0, 'improvements': 0, 'flat': 0, 'longest_flat': 0})
        goal['catches'] += 1
        if row['improved']:
            goal['improvements'] += 1
            goal['flat'] = 0
        else:
            goal['flat'] += 1
            goal['longest_flat'] = max(goal['longest_flat'], goal['flat'])
    for goal in goals.values():
        goal.pop('flat')
        goal['catches_per_improvement'] = round(goal['catches'] / goal['improvements'], 2) if goal['improvements'] else None
        goal['churn'] = goal['longest_flat'] >= limit
    return goals


def catch_rarity(row):
    def one_in(tail):
        return round(1 / tail) if tail else None
    rarity, held = row.get('rarity'), row.get('best_held')
    return {'dex': row['dex'], 'goal': row['goal'], 'kept': bool(row.get('kept')), 'one_in': one_in(rarity),
            'best_held_one_in': one_in(held),
            'times_rarer': round(held / rarity, 2) if rarity and held else None}


def measure(result):
    """The numbers the invariants compare, per game hour where a rate makes sense."""
    hours = max(result.get('frames') or 0, 1) / FRAMES_PER_HOUR
    kinds = {}
    for row in result['events']:
        kinds[row[2]] = kinds.get(row[2], 0) + 1
    caught = sum(not fingerprint.startswith('gift-event:') for fingerprint, _, _ in result['receipts'])
    releases = kinds.get('release', 0)
    journaled = kinds.get('obtain', 0) + caught
    # A Pokémon that came in without a receipt or an entry still shows in the count held.
    inferred = (result['held_end'] or 0) - (result['held_start'] or 0) + releases
    obtains = max(journaled, len(result['receipts']), inferred)
    improvements = sum(row['improved'] for row in result['catches'] if not row['gift'])
    # A catch kept as its species' best copy is the PC improving, so the obtains limit counts the rest.
    # Phantoms, catches that beat nothing and gifts still count.
    kept_better = sum(bool(row.get('kept')) for row in result['catches'] if not row['gift'])
    progress = sum(kinds.get(kind, 0) for kind in REAL_PROGRESS) + improvements
    return {'game_hours': round(hours, 3), 'releases': round(releases / hours, 2),
            'obtains': round(max(obtains - kept_better, 0) / hours, 2),
            # Reported only: every obtain, and the kept improving catches the limit leaves out.
            'all_obtains': round(obtains / hours, 2), 'kept_better': kept_better,
            # Reported only: each catch's rarity and the rarest copy of its species held before it, as 1 in N.
            'catch_rarity': [catch_rarity(row) for row in result['catches'] if not row['gift']],
            # Reported only: the catches and releases of the whole soak window, as counts.
            'catches': caught, 'window_releases': releases, 'improvements': improvements, 'progress': round(progress / hours, 2),
            'reloads': round(sum(result['reloads'].values()) / hours, 2),
            'most_reloaded': max(result['reloads'].items(), key=lambda item: item[1], default=(None, 0)),
            'bytes': round((result['journal_bytes'] + max(result['kv_bytes'], 0)) / hours),
            'repeated_titles': repeated_sequence([row[3] for row in result['events']]),
            'churned_species': churned_species(result), 'goals': goal_churn(result['catches']),
            # Older results and a rejudge without the copies held leave these out.
            'released_at_first_visit': len(result['first_visit']) if 'first_visit' in result else None,
            'pushed_out_rarer': len(result['pushed_out']) if 'pushed_out' in result else None,
            'phantom_catches': len(phantom_catches(result)) if 'first_visit' in result else None,
            **{key: len(result[key]) if key in result else None for key in RELEASE_CHECKS},
            # Reported only: the releases of the first PC visit, the wave a change to the scores brings.
            'first_wave_releases': result.get('first_wave')}


def invariants(candidate, baseline):
    """What the candidate did worse than the deployed commit on one adventure, or absolutely wrong."""
    problems = []
    name = candidate['name']
    if candidate.get('failed'):
        return [f'{name}: the run failed, {candidate["failed"]}']
    c, b = measure(candidate), measure(baseline) if baseline and not baseline.get('failed') else None
    for key in ('releases', 'obtains'):
        if b is not None and c[key] > max(2 * b[key], b[key] + 5):
            problems.append(f'{name}: {c[key]} {key} a game hour, {b[key]} on the deployed commit')
    for dex, count in c['churned_species'].items():
        problems.append(f'{name}: received and released #{dex} {count} times with no real progress between')
    if b is not None and c['progress'] < 0.5 * b['progress']:
        problems.append(f'{name}: {c["progress"]} real progress a game hour, {b["progress"]} on the deployed commit')
    if b is not None and c['reloads'] > b['reloads'] + 2:
        problems.append(f'{name}: {c["reloads"]} reloads a game hour, {b["reloads"]} on the deployed commit')
    save, count = c['most_reloaded']
    if count >= 3:
        problems.append(f'{name}: reloaded {save} {count} times')
    if b is not None and c['bytes'] > max(2 * b['bytes'], BYTES_FLOOR):
        problems.append(f'{name}: the journal and store grew {c["bytes"]} bytes a game hour, {b["bytes"]} on the deployed commit')
    if c['repeated_titles']:
        problems.append(f'{name}: the journal repeated {c["repeated_titles"]} 5 times in a row')
    for goal, row in c['goals'].items():
        if row['churn']:
            problems.append(f'{name}: {row["longest_flat"]} catches in a row under {goal} with no better copy or new entry')
    def worse(key):
        # A count the deployed commit matched on the same copy is no regression, so it never blocks a deploy.
        return c[key] and (b is None or b[key] is None or c[key] > b[key])

    if worse('released_at_first_visit'):
        problems.append(f'{name}: {c["released_at_first_visit"]} copies caught after the start were released at their '
                        f'first PC visit, {_dexes(candidate["first_visit"])}')
    if worse('pushed_out_rarer'):
        problems.append(f'{name}: {c["pushed_out_rarer"]} releases took a copy rarer than the newer one that pushed it '
                        f'out, {_dexes(candidate["pushed_out"])}')
    if worse('phantom_catches'):
        problems.append(f'{name}: {c["phantom_catches"]} phantom catches, caught with no better copy or new entry and '
                        f'released at their next PC visit, {_dexes(phantom_catches(candidate))}')
    for key, text in RELEASE_CHECKS.items():
        if worse(key):
            problems.append(f'{name}: {c[key]} releases took {text}, {_dexes(candidate[key])}')
    return problems


# Releases that may never happen in either gen, by result key: a release takes only a spare stored copy.
RELEASE_CHECKS = {'best_copy': "a species' best copy", 'only_copy': "a species' only copy",
                  'locked_release': 'a copy the trade preferences lock',
                  'party_release': 'a party member, the trainee, a League partner or a team member'}


def phantom_catches(result):
    """Each catch that did not improve the PC, gifts aside, paired with a copy of its species released
    at its first PC visit, as Red's Tentacool and Yellow's Nidorina were."""
    released = {}
    for row in result.get('first_visit') or ():
        released[row['dex']] = released.get(row['dex'], 0) + 1
    pairs = []
    for row in result['catches']:
        if not row['improved'] and not row['gift'] and released.get(row['dex']):
            released[row['dex']] -= 1
            pairs.append(row)
    return pairs


def _dexes(rows):
    return ', '.join(f'#{dex}' for dex in sorted({row['dex'] for row in rows if row['dex']}))


def gate_shape(result):
    """One result in the shape pokesim.replay.rung.compare reads."""
    if result.get('failed'):
        return {'ladder': 'soak', 'rung': result['name'], 'failed': result['failed']}
    return {'ladder': 'soak', 'rung': result['name'], 'stall': {'reason': result['help']} if result['help'] else None,
            'errors': result['errors'], 'waste': 0}


def judge(candidate, deployed):
    from pokesim.replay.rung import compare
    base = {item['id']: item for item in deployed}
    problems = compare([gate_shape(item) for item in candidate],
                       {f'soak/{item["name"]}': gate_shape(item) for item in deployed if not item.get('failed')})
    rows = []
    for item in candidate:
        problems += invariants(item, base.get(item['id']) or next(
            (other for other in deployed if other['name'] == item['name']), None))
        rows.append({'id': item['id'], 'name': item['name'], 'version': item['version'], 'failed': item.get('failed'),
                     'candidate': None if item.get('failed') else measure(item),
                     'deployed': (lambda other: None if not other or other.get('failed') else measure(other))(
                         base.get(item['id']) or next((o for o in deployed if o['name'] == item['name']), None))})
    return problems, rows


# Run -----------------------------------------------------------------------------------------------

def schema_of(tree):
    text = (tree / 'pokesim' / 'app' / 'registry.py').read_text(encoding='utf-8')
    match = re.search(r'^SCHEMA = (\d+)$', text, re.M)
    if not match:
        raise SystemExit(f'no SCHEMA in {tree}/pokesim/app/registry.py')
    return int(match.group(1))


def reference_revision(tree):
    text = (tree / 'pokesim' / 'game_data.py').read_text(encoding='utf-8')
    return re.search(r"^SOURCE_REVISION = '([0-9a-f]+)'$", text, re.M).group(1)


def build_tree(sha, folder):
    folder.mkdir(parents=True)
    archive = subprocess.run(['git', '-C', str(ROOT), 'archive', sha], check=True, capture_output=True).stdout
    subprocess.run(['tar', 'x', '-C', str(folder)], input=archive, check=True)
    return folder


# uv output that says a download failed, not the lock or the build.
NETWORK_ERROR = re.compile(r'Failed to (?:fetch|download)|HTTP status (?:server|client) error|error sending request'
                           r'|Could not connect|dns error|operation timed out', re.I)


def sync_environment(tree, env, log=print):
    """Build a commit's environment with uv. A download that fails on the network is tried once more
    offline, from uv's cache, since the lock pins every wheel's hash."""
    command = ['uv', 'sync', '--locked', '--no-dev', '--project', str(tree), '-q']
    done = subprocess.run(command, env=env, cwd=tree, capture_output=True, text=True)
    if done.returncode and NETWORK_ERROR.search(done.stderr or ''):
        log(f'uv sync for {tree} failed on the network, retrying offline from the cache: '
            f'{NETWORK_ERROR.search(done.stderr).group(0)}')
        done = subprocess.run(command, env=dict(env, UV_OFFLINE='1'), cwd=tree, capture_output=True, text=True)
    if done.returncode:
        sys.stderr.write(done.stderr or '')
        raise subprocess.CalledProcessError(done.returncode, command, done.stdout, done.stderr)


def full_sha(sha):
    return subprocess.run(['git', '-C', str(ROOT), 'rev-parse', '--verify', f'{sha}^{{commit}}'], check=True,
                          capture_output=True, text=True).stdout.strip()


def _under_heavy_gate(args):
    """Run this command again under the heavy load gate and return its exit code, or None once it holds the gate.
    Nothing else may run beside six workers."""
    if os.environ.get('POKESIM_LOAD_GATE_HEAVY') == '1':
        return None
    command = ['sh', str(ROOT / 'tools' / 'load_gate.sh'), 'heavy', sys.executable, str(Path(__file__).resolve()),
               *args.argv]
    return subprocess.run(command, check=False).returncode


def holders(folder):
    """The ids of the other processes that hold a file under ``folder`` open, from /proc, or [] where a system has
    no /proc. A process this user may not inspect is not counted."""
    folder = str(Path(folder).resolve())
    found = set()
    for fds in Path('/proc').glob('[0-9]*/fd'):
        pid = int(fds.parent.name)
        if pid == os.getpid():
            continue
        try:
            names = os.listdir(fds)
        except OSError:
            continue
        for name in names:
            try:
                target = os.readlink(fds / name)
            except OSError:
                continue
            # A soak's lock on a marker is no reader of the folder's files.
            if (target == folder or target.startswith(folder + os.sep)) and Path(target).name != MARKER:
                found.add(pid)
                break
    return sorted(found)


def _inputs(folder):
    """A prepared inputs folder, the newest by default, its manifest and its hashes, checked against the manifest.

    It is refused while another process holds a file in it open. A reader of an inputs database, even a read-only
    one, can write its -shm and -wal files beside it, which changes the inputs under a smoke or a run."""
    inputs = (folder or max((soak_root() / 'inputs').glob('*/manifest.json'), key=os.path.getmtime).parent).resolve()
    if held := holders(inputs):
        raise SystemExit(f'processes {", ".join(map(str, held))} hold files in {inputs} open, close them first')
    hold(inputs / MARKER)
    manifest = json.loads((inputs / 'manifest.json').read_text(encoding='utf-8'))
    before = hashes(inputs)
    if before != manifest['files']:
        raise SystemExit(f'{inputs} no longer matches its manifest, prepare it again')
    return inputs, manifest, before


def _inputs_info(inputs, manifest):
    return {'folder': str(inputs), 'backup_sha256': manifest['backup_sha256'],
            'manifest_sha256': checksum(inputs / 'manifest.json')}


def stage(sha, folder, inputs, manifest):
    """Build a commit's tree in `folder` beside a copy of the inputs, and return the environment it plays in."""
    tree = build_tree(sha, folder / 'tree')
    schema = schema_of(tree)
    if schema < manifest['schema']:
        raise SystemExit(f'{sha[:7]} has data schema {schema}, older than the backup\'s {manifest["schema"]}, refusing')
    shutil.copytree(inputs / 'app', folder / 'app')
    shutil.copytree(inputs / 'rungs', folder / 'rungs')
    reference = folder / 'app' / 'assets' / 'reference' / reference_revision(tree)
    return {**{key: value for key, value in os.environ.items() if key not in FOREIGN_ENV},
            'UV_PROJECT_ENVIRONMENT': str(folder / 'env'), 'POKESIM_REVISION': sha, 'GAME_DATA_DIR': str(reference)}


def play_staged(folder, env, inner, inputs, args):
    """Sync a staged commit's environment and play the inputs there with the `inner` runner command.
    The runner starts in the staged tree, so the caller's folders go to it resolved."""
    sync_environment(folder / 'tree', env, lambda line: print(line, flush=True))
    command = ['nice', '-n', str(args.nice), 'uv', 'run', '--locked', '--no-dev', '--no-sync', '--project',
               str(folder / 'tree'), 'python', str(Path(__file__).resolve()), inner, str(inputs), str(folder),
               str(args.roms.resolve()), '--frames', str(args.frames), '--parallel', str(args.parallel)]
    if args.game_data:
        command += ['--game-data', str(args.game_data.resolve())]
    with open(folder / 'runner.log', 'w', encoding='utf-8') as log:
        code = subprocess.run(command, env=env, cwd=folder / 'tree', stdout=log, stderr=subprocess.STDOUT,
                              check=False).returncode
    if code or not (folder / 'results.json').exists():
        raise SystemExit(f'the {folder.name} runner exited {code}, see {folder / "runner.log"}')
    return json.loads((folder / 'results.json').read_text(encoding='utf-8'))


def run(args):
    if (code := _under_heavy_gate(args)) is not None:
        return code
    inputs, manifest, before = _inputs(args.inputs)
    candidate, deployed = full_sha(args.candidate), full_sha(args.deployed)
    work = (args.work or soak_root() / 'runs' / f'{candidate[:12]}-{time.strftime("%Y%m%d-%H%M%S")}').resolve()
    work.mkdir(parents=True)
    hold(work / MARKER, kind='run', commit=candidate, deployed=deployed, inputs=inputs.name)
    prune('run')
    began = time.monotonic()
    roles = {'candidate': candidate, 'deployed': deployed}
    envs = {role: stage(sha, work / role, inputs, manifest) for role, sha in roles.items()}
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda role: play_staged(work / role, envs[role], 'runner', inputs, args), roles))
    run_info = {'candidate': candidate, 'deployed': deployed, 'frames': args.frames,
                'wall_seconds': round(time.monotonic() - began, 1), 'inputs_unchanged': hashes(inputs) == before,
                'inputs': _inputs_info(inputs, manifest)}
    (work / 'run.json').write_text(json.dumps(run_info, indent=1) + '\n', encoding='utf-8')
    return write_report(work)


def smoke_line(row):
    if row['id'] == TRADE_PASS:
        return (f'{row["name"]:<28} {row.get("inventories", 0)} inventories, {row.get("offers", 0)} offers, '
                f'{row.get("rated", 0)} rated by the pass and {row.get("offers_rated", 0)} for every adventure, '
                f'{"a trade picked" if row.get("picked") else "no trade picked"}, {row.get("wall_seconds")}s'
                + (f', failed: {row["failed"]}' if row['failed'] else ''))
    played = row.get('played', 0) - row.get('loaded', 0)
    return (f'{row["name"]:<28} {played:6d} frames, saved at {row.get("saved")}, reloaded at {row.get("reloaded")}, '
            f'{row.get("wall_seconds")}s' + (f', failed: {row["failed"]}' if row['failed'] else ''))


def smoke(args):
    """The deploy gate. Every copied adventure and rung boots on the candidate, plays, saves and reloads."""
    if (code := _under_heavy_gate(args)) is not None:
        return code
    inputs, manifest, before = _inputs(args.inputs)
    candidate = full_sha(args.candidate)
    work = (args.work or soak_root() / 'runs' / f'smoke-{candidate[:12]}-{time.strftime("%Y%m%d-%H%M%S")}').resolve()
    work.mkdir(parents=True)
    (work / OWNER).write_text(candidate + '\n', encoding='utf-8')
    hold(work / MARKER, kind='smoke', commit=candidate, inputs=inputs.name, passed=None)
    prune('smoke')
    began = time.monotonic()
    env = stage(candidate, work / 'candidate', inputs, manifest)
    results = play_staged(work / 'candidate', env, 'smoke-runner', inputs, args)
    problems = [f'{row["name"]}: {row["failed"]}' for row in results if row['failed']]
    played = [row for row in results if row['id'] != TRADE_PASS]
    expected = len(manifest['adventures']) + len(manifest['rungs'])
    if len(played) != expected:
        problems.append(f'played {len(played)} of {expected} adventures')
    if len(results) == len(played):
        problems.append('the trade pass did not run')
    if hashes(inputs) != before:
        problems.append(f'the smoke changed its inputs in {inputs}')
    report = {'commit': candidate, 'frames': args.frames, 'passed': not problems,
              'wall_seconds': round(time.monotonic() - began, 1),
              'inputs': {**_inputs_info(inputs, manifest), 'folder': inputs.name},
              'problems': problems, 'results': results, 'work': str(work)}
    # Rewriting the marker in place keeps the lock this process holds on it.
    (work / MARKER).write_text(json.dumps({**(_read_report(work / MARKER) or {}), 'passed': not problems}) + '\n',
                               encoding='utf-8')
    reports = reports_dir() / 'smoke'
    reports.mkdir(parents=True, exist_ok=True)
    path = reports / f'{candidate}.json'
    path.write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    for row in results:
        print(smoke_line(row))
    for problem in problems[sum(1 for row in results if row['failed']):]:
        print(problem)
    print(f'smoke {"passed" if not problems else "failed"} in {report["wall_seconds"]}s, report in {path}')
    return 0 if not problems else 1


def rejudge(args):
    """Judge a finished run again, after a change to the invariants, without playing it again."""
    hold(args.work.resolve() / MARKER)
    return write_report(args.work.resolve())


def report_line(row):
    """One adventure's printed row, ending with its catches and releases over the window and at its first PC visit."""
    c = row['candidate']
    wave =lambda measured: '-' if not measured or measured.get('first_wave_releases') is None else measured['first_wave_releases']  # noqa: E731
    released = c.get('window_releases', '-')
    return (f'{row["name"]:<28} {c["releases"]:7.1f} rel/h {c["obtains"]:7.1f} obt/h {c["progress"]:6.1f} prog/h '
            f'{c["reloads"]:5.1f} rel/h {c["bytes"]:8d} B/h {c["improvements"]:3d} better '
            f'{c["catches"]:4d} caught {c.get("kept_better", "-")} kept better {released} released '
            f'{wave(c)} first visit releases ({wave(row["deployed"])} deployed)')


def write_report(work):
    run_info = json.loads((work / 'run.json').read_text(encoding='utf-8'))
    played = {role: json.loads((work / role / 'results.json').read_text(encoding='utf-8'))
              for role in ('candidate', 'deployed')}
    candidate, deployed = run_info['candidate'], run_info['deployed']
    problems, rows = judge(played['candidate'], played['deployed'])
    if not run_info['inputs_unchanged']:
        problems.append(f'the run changed its inputs in {run_info["inputs"]["folder"]}')
    reports = reports_dir()
    reports.mkdir(parents=True, exist_ok=True)
    path = reports / f'{candidate}.json'
    # A rejudge of the same run keeps its attempt. A new run of the same commit is the next attempt.
    attempt = run_info.get('attempt')
    if attempt is None:
        attempt = 1
        if path.exists():
            attempt = json.loads(path.read_text(encoding='utf-8')).get('attempt', 0) + 1
        run_info['attempt'] = attempt
        (work / 'run.json').write_text(json.dumps(run_info, indent=1) + '\n', encoding='utf-8')
    report = {'commit': candidate, 'deployed': deployed, 'frames': run_info['frames'], 'attempt': attempt,
              'wall_seconds': run_info['wall_seconds'], 'baseline': deployed, 'passed': not problems,
              'inputs': {**run_info['inputs'], 'folder': Path(run_info['inputs']['folder']).name},
              'schema': 'each commit runs from a git archive of itself, and one older than the data is refused',
              'churn_catches': CHURN_CATCHES, 'problems': problems, 'results': rows, 'work': str(work)}
    path.write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    (work / 'gate-report.json').write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    for row in rows:
        if row['candidate']:
            print(report_line(row))
    for problem in problems:
        print(problem)
    print(f'{"passed" if not problems else "failed"} in {report["wall_seconds"]}s, attempt {attempt}, report in {path}')
    return 0 if not problems else 1


def git_tree(sha):
    done = subprocess.run(['git', 'rev-parse', '--verify', '-q', f'{sha}^{{tree}}'], cwd=ROOT,
                          capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else None


def same_tree_report(reports, sha):
    """A passing report for another commit with this commit's git tree, such as the soaked head of a
    merge commit that changed nothing. The tree comes from git, never from the report."""
    tree = git_tree(sha)
    if not tree:
        return None
    for path in sorted(reports.glob('*.json')):
        try:
            report = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        commit = report.get('commit')
        if (report.get('passed') is True and isinstance(commit, str) and commit != sha
                and path.stem == commit and git_tree(commit) == tree):
            return commit
    return None


def _read_report(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def check(args):
    """Exit 0 when a passing smoke report names this commit or one with the same git tree. Print the
    behaviour comparison's result when there is one, which never blocks. tools/deploy_host.sh runs this
    with no dependencies."""
    reports = args.reports or reports_dir()
    behaviour = _read_report(reports / f'{args.sha}.json')
    if behaviour is not None and behaviour.get('commit') == args.sha:
        found = len(behaviour.get('problems') or [])
        print(f'behaviour soak, advisory: {args.sha[:7]} '
              + ('passed' if behaviour.get('passed') is True else f'found {found} problems, see {reports / args.sha}.json'),
              file=sys.stderr)
    smokes = reports / 'smoke'
    path = smokes / f'{args.sha}.json'
    report = _read_report(path)
    if report is not None and report.get('commit') == args.sha and report.get('passed') is True:
        return 0
    twin = same_tree_report(smokes, args.sha)
    if twin:
        print(f'live soak: {args.sha[:7]} has the tree of {twin[:7]}, whose smoke passed', file=sys.stderr)
        return 0
    if report is None:
        print(f'live soak: no smoke report for {args.sha[:7]} in {path.parent}', file=sys.stderr)
    else:
        print(f'live soak: the smoke for {args.sha[:7]} did not pass ({len(report.get("problems") or [])} problems)',
              file=sys.stderr)
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    preparing = commands.add_parser('prepare', help='keep a slim, hashed copy of a cold backup and seeded rungs')
    preparing.add_argument('backup', type=Path)
    preparing.add_argument('--roms', type=Path, required=True, help='a folder holding the clean cartridges')
    preparing.add_argument('--ladders', type=Path, default=ROOT / 'data' / 'ladder')
    preparing.add_argument('--out', type=Path)
    preparing.set_defaults(action=prepare)
    fetching = commands.add_parser('fetch', help="copy the host's newest backup here and check its sha256")
    fetching.add_argument('host')
    fetching.add_argument('folder', help="the app's folder on the host")
    fetching.set_defaults(action=fetch)
    seeding = commands.add_parser('seed-rung', help=argparse.SUPPRESS)
    seeding.add_argument('rung', type=Path)
    seeding.add_argument('rom', type=Path)
    seeding.add_argument('generation', type=int)
    seeding.add_argument('game')
    seeding.add_argument('out', type=Path)
    seeding.set_defaults(action=seed_rung_state)
    smoking = commands.add_parser('smoke', help='boot, play, save and reload the inputs on the candidate, the deploy gate')
    running = commands.add_parser('run', help='play the inputs on both commits and write the advisory report')
    running.add_argument('--deployed', required=True)
    for playing, action, frames, parallel in ((smoking, smoke, SMOKE_FRAMES, SMOKE_PARALLEL),
                                              (running, run, FRAMES, PARALLEL)):
        playing.add_argument('--candidate', required=True)
        playing.add_argument('--roms', type=Path, required=True)
        playing.add_argument('--inputs', type=Path, help='a prepared folder, by default the newest')
        playing.add_argument('--game-data', type=Path, help='game data to install when a commit wants a revision '
                             'the backup does not hold')
        playing.add_argument('--frames', type=int, default=frames)
        playing.add_argument('--parallel', type=int, default=parallel, help='adventures each commit plays at once')
        playing.add_argument('--nice', type=int, default=10)
        playing.add_argument('--work', type=Path)
        playing.set_defaults(action=action)
    for name, play, frames, parallel, trade in (('runner', play_one, FRAMES, PARALLEL, False),
                                                ('smoke-runner', smoke_one, SMOKE_FRAMES, SMOKE_PARALLEL, True)):
        inner = commands.add_parser(name, help=argparse.SUPPRESS)
        inner.add_argument('inputs', type=Path)
        inner.add_argument('work', type=Path)
        inner.add_argument('roms', type=Path)
        inner.add_argument('--game-data', type=Path)
        inner.add_argument('--frames', type=int, default=frames)
        inner.add_argument('--parallel', type=int, default=parallel)
        inner.set_defaults(action=runner, play=play, trade=trade)
    rating = commands.add_parser('rate-copies', help=argparse.SUPPRESS)
    rating.set_defaults(action=rate_copies)
    judging = commands.add_parser('rejudge', help='judge a finished run folder again and rewrite its report')
    judging.add_argument('work', type=Path)
    judging.set_defaults(action=rejudge)
    checking = commands.add_parser('check', help='exit 0 when a passing smoke report names the commit')
    checking.add_argument('sha')
    checking.add_argument('--reports', type=Path)
    checking.set_defaults(action=check)
    args = parser.parse_args(argv)
    args.argv = list(sys.argv[1:] if argv is None else argv)
    return args.action(args)


if __name__ == '__main__':
    if __package__ in (None, '') and sys.argv[1:2] in (['run'], ['prepare'], ['rejudge']):
        sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
