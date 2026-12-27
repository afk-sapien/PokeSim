"""Quiesced portable backups with checksummed, bounded restore."""
from __future__ import annotations

from contextlib import closing, contextmanager, suppress

import errno
import hashlib
import json
import lzma
import math
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import tempfile
import time
import zipfile
import zlib

from ..state import schema
from .errors import Conflict, Damaged, Refused
from .registry import identifier

MAX_EXPANDED = 16 * 1024**3
# Free disk a backup upload leaves for the running games.
FREE_RESERVE = 1024**3
ENTRY_BLOCK = 4096
RESERVED_NAMES = {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$'} | {
    prefix + number for prefix in ('COM', 'LPT') for number in '123456789¹²³'
}


def file_checksum(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def expanded_size(sizes):
    """The room files of these sizes take once restored, each rounded up to whole disk blocks.

    Many small or empty files then meet the same bound as a few large ones.
    """
    return sum(-(-max(size, 1) // ENTRY_BLOCK) * ENTRY_BLOCK for size in sizes)


def size_text(size):
    for unit, scale in (('GiB', 1024**3), ('MiB', 1024**2)):
        if size >= scale:
            return f'{size / scale:.1f} {unit}'
    return f'{size / 1024:.1f} KiB'


@contextmanager
def readable_zip():
    """Everything zipfile and its unpackers raise for a wrong, damaged or encrypted ZIP, as one refusal."""
    message = 'This file is not a complete, valid ZIP. Choose an undamaged copy.'
    try:
        yield
    except (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, UnicodeError,
            NotImplementedError, RuntimeError) as error:
        raise Damaged(message) from error
    except OSError as error:
        # A broken bzip2 stream has no error number and a broken offset is an invalid seek. The rest is the disk.
        if error.errno not in (None, errno.EINVAL):
            raise
        raise Damaged(message) from error


@readable_zip()
def extract_archive(archive, destination, max_expanded=MAX_EXPANDED, copies=lambda name: 1):
    """`copies(name)` is how many copies of a member the caller keeps on disk at once; 0 skips it."""
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        # Nothing is written when the archive is over the bound.
        if expanded_size(info.file_size for info in bundle.infolist()) > max_expanded:
            raise Conflict('Archive exceeds the expanded size limit')
        needed = sum(expanded_size([info.file_size]) * copies(info.filename) for info in bundle.infolist())
        if (free := shutil.disk_usage(destination).free) - needed < FREE_RESERVE:
            raise Conflict(f'Not enough free disk space: this needs {size_text(needed)} plus 1 GiB kept free, '
                           f'and {size_text(free)} is free')
        for info in bundle.infolist():
            relative = PurePosixPath(info.filename)
            mode = info.external_attr >> 16
            components = info.orig_filename.rstrip('/').split('/')
            unsafe_component = any(
                not part or part in {'.', '..'} or part.endswith((' ', '.'))
                or part.split('.')[0].upper() in RESERVED_NAMES
                or any(ord(character) < 32 or ord(character) == 127 or character in '<>"|?*' for character in part)
                for part in components)
            if (relative.is_absolute() or '..' in relative.parts or '\\' in info.orig_filename or '\x00' in info.orig_filename
                    or ':' in info.filename or unsafe_component
                    or mode & 0o170000 == 0o120000):
                raise Conflict('Archive contains unsafe paths')
            if not copies(info.filename):
                continue
            path = destination.joinpath(*relative.parts)
            if any(parent.is_symlink() for parent in (path, *path.parents) if parent != destination):
                raise Conflict('Archive contains unsafe paths through a symbolic link')
            if info.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                if path.exists():
                    raise Conflict('Archive contains duplicate files')
                path.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, path.open('xb') as target:
                    shutil.copyfileobj(source, target, 1024 * 1024)
    return destination


def waiting_to_finish(row):
    """A committed trade whose recovery failed. It may wait for an owner for days, and the archive keeps
    its row and its files, so a restored library finishes it as this one would."""
    return row['decision'] == 'COMMIT' and row['phase'] == 'recovering'


def create_backup(manager):
    with manager.maintenance:
        with manager.registry.lock:
            pending = manager.registry.transactions(unresolved=True)
            # A recovery runs under the coordinator's execution, so holding it keeps one out of the copy.
            held = manager.coordinator.execution if pending else None
            if not all(map(waiting_to_finish, pending)) or (held and not held.acquire(blocking=False)):
                # Every pending interaction is a Cable Club trade (automatic or manual) or a manual session.
                raise Conflict('A Cable Club trade or session is still under way. Try the backup again when it '
                               "finishes. Each adventure's trading page shows how it is going.")
            manager.suspended = True
        try:
            # With accounts a backup ends every control lease, and nobody plays by hand across
            # one. A lease change takes its adventure's turn before the registry's lock, so end
            # them first.
            leases = getattr(manager, 'leases', None)
            if leases is not None and accounts(manager):
                leases.end_all('backup')
            with manager.registry.lock:
                return _create_backup(manager)
        finally:
            manager.suspended = False
            if held is not None:
                held.release()


def accounts(manager):
    return getattr(manager, 'auth_mode', 'none') == 'accounts'


def intended_playback(manager, aid):
    """The control that puts the adventure back as it was: 'pause', 'take_control' or None.

    An open Library comes back from a backup in Take Control when it was in it. With accounts
    the backup ended playing by hand, so only 'pause' comes back. A worker that has not run its
    last control yet would say otherwise, so the control lease's desired state decides, and
    the worker's summary only when the library never sent it a control.
    """
    if not accounts(manager):
        status = worker_summary(manager, aid)
        return 'take_control' if status.get('manual_mode') else 'pause' if status.get('paused') else None
    leases = getattr(manager, 'leases', None)
    action = leases.intended(aid) if leases is not None else None
    if action is not None:
        return 'pause' if action == 'pause' else None
    status = worker_summary(manager, aid)
    return 'pause' if status.get('paused') and not status.get('manual_mode') else None


def worker_summary(manager, aid):
    """The worker's summary, or an empty one for a worker that has not booted. A start downloads
    data and boots outside the maintenance lock, so a backup can find one still starting."""
    try:
        child = manager.supervisor.child(aid)
    except Refused:
        return {}
    return child.request('GET', '/api/summary', timeout=5)


def _create_backup(manager):
    """Stop the running adventures, write the archive and start them again. Holds the registry's lock."""
    running = list(manager.supervisor.children)
    playback = {}
    try:
        for aid in running:
            playback[aid] = intended_playback(manager, aid)
        for aid in running:
            manager.supervisor.stop(aid, preserve_desired=True)
        bid = identifier()
        backups = manager.root / 'backups'
        backups.mkdir(exist_ok=True)
        destination = backups / (bid + '.zip')
        # Stage beside the archive, never in /tmp: the container mounts /tmp as a 256 MB
        # tmpfs, so staging a library of any real size there fails in RAM.
        with tempfile.TemporaryDirectory(prefix='.pokesim-backup-', dir=backups) as temporary:
            staging = Path(temporary)
            with closing(sqlite3.connect(staging / 'app.sqlite')) as target:
                with manager.registry.lock:
                    manager.registry.db.backup(target)
            for name in ('assets', 'adventures', 'interactions', 'legacy_imports'):
                source = manager.root / name
                if source.exists():
                    # A sprite or game data download can publish its staged files while a backup
                    # runs. Only completed files belong in the snapshot. An adventure's trace folder
                    # is a bug report that is still being written, not part of the game to restore.
                    shutil.copytree(source, staging / name, ignore=shutil.ignore_patterns(
                        '*.lock', '*.log', '.install-*', '.pending-*', '.reference-*', 'trace'))
            files = {}
            for path in staging.rglob('*'):
                if path.is_file():
                    files[path.relative_to(staging).as_posix()] = file_checksum(path)
            manifest = {'format': 1, 'id': bid, 'created_at': time.time(), 'files': files}
            (staging / 'backup.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
            # Restore refuses an archive past this bound, so a larger backup could never come back.
            expanded = expanded_size(path.stat().st_size for path in staging.rglob('*') if path.is_file())
            if expanded > MAX_EXPANDED:
                raise Conflict(f'The backup would expand to {size_text(expanded)}, over the '
                               f'{size_text(MAX_EXPANDED)} a restore accepts, so it could not be restored')
            pending = backups / (bid + '.pending')
            try:
                with zipfile.ZipFile(pending, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                    for path in staging.rglob('*'):
                        if path.is_file():
                            archive.write(path, path.relative_to(staging))
                pending.replace(destination)
            finally:
                # A full disk stops the write part way, and nothing lists or removes a partial archive.
                pending.unlink(missing_ok=True)
        return {'id': bid, 'path': str(destination), 'created_at': manifest['created_at']}
    finally:
        # create_backup lifts `suspended` once these are back, so no lease lands on a starting worker.
        for aid in running:
            try:
                manager.supervisor.start(aid)
                if playback.get(aid):
                    manager.supervisor.child(aid).request('POST', '/api/control', {'action': playback[aid]})
            except Exception as error:
                manager.registry.transition(aid, 'failed', f'it did not start again after a backup: {error}',
                                            error=str(error))


def restore_backup(archive, destination, copies=lambda name: 1):
    destination = Path(destination).resolve()
    if destination.exists() and any(destination.iterdir()):
        raise Conflict('Restore requires an empty destination directory')
    # It stages inside the folder, so a Docker volume's root, whose parent the app cannot write and which
    # cannot be renamed over, restores too, and a stopped restore leaves nothing outside the folder.
    made = not destination.exists()
    destination.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix='.pokesim-restore-', dir=destination) as temporary:
            staging = extract_archive(archive, Path(temporary) / 'verified', copies=copies)
            manifest = json.loads((staging / 'backup.json').read_text(encoding='utf-8'))
            if (not isinstance(manifest, dict) or manifest.get('format') != 1
                    or not isinstance(manifest.get('files'), dict)):
                raise Conflict('Unsupported backup format')
            with zipfile.ZipFile(archive) as bundle:
                actual = {info.filename for info in bundle.infolist() if not info.is_dir()} - {'backup.json'}
            if actual != set(manifest['files']) or 'app.sqlite' not in actual:
                raise Conflict('Backup file list is incomplete')
            for relative, expected in manifest['files'].items():
                if copies(relative) and file_checksum(staging / relative) != expected:
                    raise Conflict(f'Backup verification failed for {relative}')
            with closing(sqlite3.connect(staging / 'app.sqlite')) as db:
                if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise Conflict('Backup database is damaged')
            for database in sorted((staging / 'adventures').glob('*/pokesim.sqlite')):
                # A newer PokeSim's adventure is refused here, before anything restores it.
                if not schema.intact(database):
                    raise Conflict(f'The backup copy of adventure {database.parent.name} is damaged')
            # A folder that was already there keeps no permission a new one would not have. One the app may
            # write but does not own, such as a bind mount root opened to all, keeps the mode its owner set.
            if wider := destination.stat().st_mode & 0o7777 & ~staging.stat().st_mode:
                with suppress(PermissionError):
                    destination.chmod(destination.stat().st_mode & 0o7777 & ~wider)
            for entry in staging.iterdir():
                entry.rename(destination / entry.name)
    except BaseException:
        # A refused restore leaves no folder it made; one it began to fill stays for the user to empty.
        if made and not any(destination.iterdir()):
            destination.rmdir()
        raise
    return destination


def _backup_adventures(root):
    """Read only the metadata needed to choose a saved adventure."""
    from .registry import validate_id
    files = json.loads((root / 'backup.json').read_text(encoding='utf-8'))['files']
    with closing(sqlite3.connect(f'file:{root / "app.sqlite"}?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute('SELECT id,name,version,rom_id,settings,summary FROM adventures').fetchall()
    result = []
    for row in rows:
        item = dict(row)
        validate_id(item['id'])
        rom_id = item['rom_id']
        if not isinstance(rom_id, str) or len(rom_id) != 64 or any(c not in '0123456789abcdef' for c in rom_id):
            raise Conflict('Backup contains an invalid ROM identifier')
        item['settings'] = json.loads(item['settings'])
        if not isinstance(item['settings'], dict) or not isinstance(item['name'], str):
            raise Conflict('Backup contains invalid adventure metadata')
        item['summary'] = json.loads(item['summary']) if item['summary'] else {}
        item['restorable'] = f'adventures/{item["id"]}/pokesim.sqlite' in files
        result.append(item)
    return result


def refusal(error):
    """Why a copy failed, in words a person can read and with no path. copytree gathers each file's
    error into one shutil.Error, which names every path and has no reason of its own."""
    return getattr(error, 'strerror', None) or 'the disk refused a file'


@contextmanager
def _verified_backup(manager, archive, copies):
    try:
        with tempfile.TemporaryDirectory(prefix='.pokesim-verify-', dir=manager.root) as temporary:
            root = restore_backup(archive, Path(temporary) / 'verified', copies)
            yield root
    except (Damaged, sqlite3.DatabaseError, FileNotFoundError, UnicodeError) as error:
        raise Conflict('Choose a complete, valid PokeSim backup ZIP') from error
    except OSError as error:
        raise Conflict(f'The backup could not be checked or loaded: {refusal(error)}') from error


def inspect_backup(manager, archive):
    with _verified_backup(manager, archive, {'backup.json', 'app.sqlite'}.__contains__) as root:
        manifest = json.loads((root / 'backup.json').read_text(encoding='utf-8'))
        created_at = manifest.get('created_at')
        if type(created_at) not in (int, float) or not math.isfinite(created_at) or not 0 <= created_at <= time.time() + 86400:
            raise Conflict('Backup contains an invalid creation date')
        return {'created_at': created_at, 'adventures': [
            {key: item[key] for key in ('id', 'name', 'version', 'restorable')}
            for item in _backup_adventures(root)]}


def load_backup_adventure(manager, archive, adventure_id, name, request_id, owner=None):
    """Load a verified save as a stopped, isolated copy without replacing live data."""
    from .migration import import_directory
    from .registry import digest, validate_id
    validate_id(adventure_id)
    validate_id(request_id)
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        raise Conflict('Choose an adventure name of 1 to 120 characters')
    fingerprint = digest({'backup': Path(archive).stem, 'adventure': adventure_id, 'name': name.strip()})
    # Only this adventure, the library database and the ROMs are read and checked, before the locks,
    # so play goes on meanwhile; `pokesim restore` still checks every file. import_directory then
    # stages a copy of the adventure and copies that into place, so it needs room three times.
    with _verified_backup(manager, archive, lambda member: 3 if member.startswith(f'adventures/{adventure_id}/') else
                          member in ('backup.json', 'app.sqlite') or member.startswith('assets/roms/')) as root:
        row = next((item for item in _backup_adventures(root) if item['id'] == adventure_id), None)
        if not row or not row['restorable']:
            raise Conflict('This backup does not contain that saved adventure')
        settings = manager.validate_adventure_settings({**row['settings'], 'auto_start': False})
        rom = root / 'assets' / 'roms' / row['rom_id'] / 'rom.gb'
        if file_checksum(rom) != row['rom_id']:
            raise Conflict('The backup ROM does not match this adventure')
        with manager.maintenance, manager.registry.lock:
            manager.check_available()
            previous = manager.registry.db.execute('SELECT * FROM operations WHERE id=?', (request_id,)).fetchone()
            if previous:
                if previous['kind'] != 'backup-load' or previous['digest'] != fingerprint:
                    raise Conflict('This request ID already belongs to another operation')
                return manager.registry.adventure(json.loads(previous['result'])['id'])
            restored = import_directory(manager, root / 'adventures' / adventure_id,
                                        rom=rom,
                                        name=name.strip(), stopped=True, owner=owner)
            restored = manager.registry.update(restored['id'], settings=settings, summary=row['summary'], provenance={
                'backup_id': Path(archive).stem, 'source_adventure': adventure_id,
                'trading_blocked': True, 'reason': 'Restored backup copies do not automatically trade'})
            with manager.registry.db:
                manager.registry.db.execute('INSERT INTO operations VALUES (?, ?, ?, ?)',
                                            (request_id, 'backup-load', fingerprint, json.dumps({'id': restored['id']})))
            return restored
