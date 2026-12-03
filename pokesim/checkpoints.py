"""Checkpoint files, manifests, validation, and retention independent of SQLite."""
from __future__ import annotations

from contextlib import contextmanager
import gzip
import hashlib
import io
import json
import logging
import os
import secrets
import shutil
import tempfile
import time
from pathlib import Path

from .platform_io import replace_file, sync_directory

log = logging.getLogger(__name__)
GZIP_MAGIC = b'\x1f\x8b'


def compress_state(raw: bytes) -> bytes:
    """A PyBoy save state is mostly zeroed RAM and compresses about thirteen to one.

    167 KB becomes roughly 13 KB, which matters because one is kept for every notable
    journal entry and they are never rewritten, only accumulated.
    """
    return gzip.compress(raw, compresslevel=6, mtime=0)


def open_state(path: Path):
    """Open a save state for PyBoy, transparently handling a compressed one.

    States written before compression stay readable, so an existing library keeps
    resuming and every old journal entry keeps its rewind.
    """
    handle = open(path, 'rb')
    try:
        if handle.read(2) != GZIP_MAGIC:
            handle.seek(0)
            return handle
    except BaseException:
        handle.close()
        raise
    with handle:
        handle.seek(0)
        return io.BytesIO(gzip.decompress(handle.read()))


def _unpack_manifest(stored: bytes):
    return json.loads(gzip.decompress(stored) if stored[:2] == GZIP_MAGIC else stored)


def read_manifest(path: Path):
    """A checkpoint's parsed ``.json`` sidecar, whether it was written plain or compressed."""
    return _unpack_manifest(Path(path).read_bytes())


def pack_manifest(manifest: dict) -> bytes:
    """A journal save's sidecar is about 28 KB of JSON, mostly the policy state, and gzip keeps a third.

    Milestone entries keep theirs forever, so a long Gold, Silver or Crystal adventure holds thousands.
    """
    return compress_state(json.dumps(manifest).encode())


def _packed_or_missing(path: Path) -> bool:
    try:
        with open(path, 'rb') as handle:
            return handle.read(2) == GZIP_MAGIC
    except FileNotFoundError:
        return True


def compress_event_state(path: Path) -> int:
    """Compress one journal entry's save and its sidecar in place and return the bytes saved.

    Gold, Silver and Crystal used to write these uncompressed, at about 200 KB each. The
    compressed copy replaces the original only after it decompresses to the same bytes, and its
    manifest checksum is moved to the new bytes. A compressed save whose manifest still names the
    raw bytes, left by an interrupted run, has its manifest repaired. A plain sidecar is compressed.
    A packed sidecar is only ever written with the checksum of the bytes on disk, so a compressed save
    whose sidecar is packed or missing is left after reading two bytes of each.
    """
    manifest_path = path.with_suffix('.json')
    if _packed_or_missing(path) and _packed_or_missing(manifest_path):
        return 0
    raw = path.read_bytes()
    try:
        stored = manifest_path.read_bytes()
    except FileNotFoundError:
        stored = None
    try:
        manifest = _unpack_manifest(stored) if stored is not None else None
    except (ValueError, EOFError, gzip.BadGzipFile):
        manifest = None
    if not isinstance(manifest, dict):
        manifest = None
    rewrite = False
    if raw[:2] == GZIP_MAGIC:
        packed = raw
        if manifest and manifest.get('sha256') == hashlib.sha256(gzip.decompress(raw)).hexdigest():
            manifest, rewrite = dict(manifest, sha256=hashlib.sha256(raw).hexdigest()), True
    else:
        packed = compress_state(raw)
        if gzip.decompress(packed) != raw:
            raise ValueError(f'{path.name} did not survive compression')
        times = path.stat()
        CheckpointStore.atomic_write(path, packed)
        if path.read_bytes() != packed:
            CheckpointStore.atomic_write(path, raw)
            raise ValueError(f'{path.name} did not read back after compression')
        os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))
        if manifest and manifest.get('sha256') == hashlib.sha256(raw).hexdigest():
            manifest, rewrite = dict(manifest, sha256=hashlib.sha256(packed).hexdigest()), True
    saved = len(raw) - len(packed)
    if manifest and (rewrite or stored[:2] != GZIP_MAGIC):
        sidecar = pack_manifest(manifest)
        CheckpointStore.atomic_write(manifest_path, sidecar)
        saved += len(stored) - len(sidecar)
    return saved


def compress_event_states(adventures: Path, guard, stop=lambda: False) -> int:
    """Compress every adventure's uncompressed journal saves and sidecars and return the bytes saved.

    Each file is handled under ``guard`` so a backup, restore or deletion never sees it half done.
    Compressed files are skipped after reading two bytes, so later starts finish at once.
    """
    saved = 0
    for states in sorted(Path(adventures).glob('*/states')):
        before = saved
        for path in sorted(states.glob('event-*.state')):
            if stop():
                return saved
            with guard:
                try:
                    saved += compress_event_state(path)
                except FileNotFoundError:
                    continue
                except (OSError, ValueError, EOFError, gzip.BadGzipFile):
                    log.exception('Cannot compress %s', path)
        if saved > before:
            log.info('compressed journal saves in %s, %d MB saved', states.parent.name, (saved - before) // 2**20)
    return saved


def fresh_folder(folder: Path) -> Path:
    """``folder``, or the first of ``folder-2``, ``folder-3`` and on that does not exist yet, so two
    bundles kept in the same second or game minute each get their own."""
    folder, found, repeat = Path(folder), Path(folder), 1
    while found.exists():
        repeat += 1
        found = folder.with_name(f'{folder.name}-{repeat}')
    return found


def _link_or_copy(source: Path, target: Path):
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def write_bundle(folder: Path, state: bytes, metadata: dict, report: dict, png: bytes | None, before: Path | None,
                 segments=(), compress=False) -> Path:
    """Write a stall bundle into the new folder ``folder``.

    It holds ``noticed.state`` with its manifest, ``before.state`` copied from ``before``, ``noticed.png``,
    each closed trace segment of ``segments`` linked under ``trace/``, and ``report.json``. The running
    adventures, the ladder tools and ``python -m pokesim.replay find-stalls`` all write it, and
    ``python -m pokesim.replay capture`` turns one into a scenario.
    """
    folder.mkdir(parents=True)
    CheckpointStore(folder).write_checkpoint(state, metadata, name='noticed.state', compress=compress)
    if before is not None:
        for suffix in ('.state', '.json'):
            shutil.copyfile(before.with_suffix(suffix), folder / f'before{suffix}')
    if png:
        CheckpointStore.atomic_write(folder / 'noticed.png', png)
    extra = {'has_before': before is not None}
    # The clean cartridge and the bytes the run booted, so a reader of the report knows which game it is.
    extra.update({key: metadata[key] for key in ('rom_sha1', 'rom_sha256') if metadata.get(key)})
    if segments:
        # A closed segment is never written again, so a link to its files costs no space until it is pruned.
        for segment in segments:
            target = folder / 'trace' / segment.name
            target.mkdir(parents=True)
            for path in segment.iterdir():
                if path.is_file():
                    _link_or_copy(path, target / path.name)
        extra['trace'] = [segment.name for segment in segments]
    CheckpointStore.atomic_write(folder / 'report.json', json.dumps(dict(report, **extra), indent=2).encode())
    return folder


class CheckpointStore:
    def __init__(self, states: Path):
        self.states = Path(states)
        self.states.mkdir(parents=True, exist_ok=True)

    def autosave_path(self) -> Path:
        return self.states / f"auto-v1-{time.time_ns()}.state"

    def autosaves(self) -> list[Path]:
        def order(path):
            # Filesystems can give consecutive saves the same modification time.
            # The generated filename retains their higher-resolution creation order.
            stamp = path.stem.removeprefix('auto-v1-')
            return path.stat().st_mtime_ns, int(stamp) if stamp.isdecimal() else 0, path.name

        return sorted(self.states.glob("auto-*.state"), key=order)

    def latest_state(self) -> Path | None:
        saves = self.autosaves()
        return saves[-1] if saves else None

    @staticmethod
    def _remove_autosaves(paths):
        """Remove each autosave and its manifest."""
        for p in paths:
            p.unlink(missing_ok=True)
            p.with_suffix(".json").unlink(missing_ok=True)

    def prune_autosaves(self, keep: int):
        self._remove_autosaves(self.autosaves()[:-keep] if keep > 0 else [])

    def drop_autosaves(self):
        """Remove every autosave. A restart's new game must never resume the old one."""
        self._remove_autosaves(self.autosaves())

    def state_path(self, name: str) -> Path | None:
        if Path(name).name != name or "\\" in name or not name.endswith(".state"):
            return None
        p = self.states / name
        try:
            return p if p.resolve().parent == self.states.resolve() and p.is_file() else None
        except (OSError, RuntimeError, ValueError):
            return None

    @staticmethod
    def staged(path: Path, data: bytes) -> Path:
        """A hidden file beside ``path`` whose ``data`` has reached disk. The caller replaces ``path`` with it
        or removes it."""
        fd, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
        temporary = Path(name)
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        return temporary

    @staticmethod
    def atomic_write(path: Path, data: bytes):
        """Publish a complete file only after its contents reach disk."""
        temporary = CheckpointStore.staged(path, data)
        try:
            replace_file(temporary, path)
            sync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)

    def write_checkpoint(self, state: bytes, metadata: dict, name: str | None = None, compress=False) -> Path:
        # A named checkpoint sits outside the rotating autosaves, so it is never pruned or resumed by accident.
        path = self.states / name if name else self.autosave_path()
        # The checksum covers the bytes on disk, so releases that predate compression still verify it.
        if compress:
            state = compress_state(state)
        manifest = dict(metadata, format=1, sha256=hashlib.sha256(state).hexdigest())
        manifest_bytes = pack_manifest(manifest) if compress else json.dumps(manifest).encode()
        manifest_path = path.with_suffix(".json")
        # Both files reach disk before either replaces a save under this name, so a full disk leaves that
        # save whole.
        pending = []
        try:
            pending.append(self.staged(path, state))
            pending.append(self.staged(manifest_path, manifest_bytes))
            self._publish(path, *pending)
        finally:
            for temporary in pending:
                temporary.unlink(missing_ok=True)
        return path

    def _publish(self, path: Path, state: Path, manifest: Path):
        """Rename ``state`` and then ``manifest`` in as the save at ``path``. The caller removes both.

        When the second rename fails, the state the first one replaced is put back from a second link, so the
        save that was there stays whole. Under a new name the new state is removed. When putting it back fails
        too, the second link is the only copy of that state, so it stays and the log names it.
        """
        old = None
        if path.exists():
            old = self.states / f'.pending-old-{secrets.token_hex(4)}.state'
            _link_or_copy(path, old)
        try:
            replace_file(state, path)
            try:
                replace_file(manifest, path.with_suffix('.json'))
            except OSError:
                if old:
                    try:
                        replace_file(old, path)
                    except OSError:
                        log.error('Could not put back the save under %s, its state is kept as %s',
                                  path.name, old.name)
                        old = None
                        raise
                else:
                    path.unlink(missing_ok=True)
                raise
        finally:
            if old:
                old.unlink(missing_ok=True)
        sync_directory(path.parent)

    def keep_as(self, path: Path, name: str):
        """Keep an autosave under a name that pruning leaves alone. A link costs no second write."""
        pending = [self.states / f'.pending-{secrets.token_hex(4)}{suffix}' for suffix in ('.state', '.json')]
        try:
            for link in pending:
                _link_or_copy(path.with_suffix(link.suffix), link)
            self._publish((self.states / name).with_suffix('.state'), *pending)
        finally:
            for link in pending:
                link.unlink(missing_ok=True)

    @contextmanager
    def held(self, path: Path, replaced: str):
        """Yield `path` to load. When it is `replaced`, which is about to be written over, yield a second
        link to the game it holds now, and remove that link afterwards."""
        if path.name != replaced:
            yield path
            return
        held = self.states / f'.pending-held-{secrets.token_hex(4)}.state'
        try:
            for suffix in ('.state', '.json'):
                if path.with_suffix(suffix).exists():
                    try:
                        os.link(path.with_suffix(suffix), held.with_suffix(suffix))
                    except OSError:
                        shutil.copyfile(path.with_suffix(suffix), held.with_suffix(suffix))
            yield held
        finally:
            for suffix in ('.state', '.json'):
                held.with_suffix(suffix).unlink(missing_ok=True)

    @property
    def stalls(self) -> Path:
        return self.states.parent / 'stalls'

    def write_stall_bundle(self, state: bytes, metadata: dict, report: dict, png: bytes | None,
                           before: Path | None, keep: int, segments=()) -> Path:
        """Keep the moment a stall was noticed beside the save from before it began, and drop all but
        the newest ``keep`` bundles. The layout is write_bundle's."""
        folder = fresh_folder(self.stalls / f'stall-{time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())}')
        write_bundle(folder, state, metadata, report, png, before, segments)
        for old in sorted(self.stalls.glob('stall-*'))[:-keep] if keep > 0 else []:
            shutil.rmtree(old, ignore_errors=True)
        return folder

    def checkpoint_metadata(self, path: Path) -> dict | None:
        manifest = path.with_suffix(".json")
        if not manifest.exists() and not path.name.startswith("auto-v1-"):
            return None
        data = read_manifest(manifest)
        if not isinstance(data, dict) or data.get("format") != 1:
            raise ValueError("Unsupported checkpoint format")
        if data.get("sha256") != hashlib.sha256(path.read_bytes()).hexdigest():
            raise ValueError("Checkpoint checksum does not match")
        if not isinstance(data.get("policy_state"), dict) or not isinstance(data.get("run_memory"), dict):
            raise ValueError("Checkpoint memory is invalid")
        return data
