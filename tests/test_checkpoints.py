import errno
import hashlib
import json
import logging
import os
import stat
import threading

import pytest

from pokesim.checkpoints import (GZIP_MAGIC, CheckpointStore, compress_event_states, compress_state, open_state,
                                 read_manifest)

# A save state is mostly zeroed RAM, so a short pattern in a long run of zeros stands in for one.
RAW = b'\x01\x02\x03' + bytes(200_000)
MEMORY = {'policy_state': {}, 'run_memory': {}, 'generation': 2}


@pytest.fixture
def checkpoints(tmp_path):
    return CheckpointStore(tmp_path / 'states')


def full_disk(monkeypatch, at):
    """The disk fills on the ``at``-th file a write sends to disk: 1 is a checkpoint's state, 2 its manifest."""
    real, files = os.fsync, []

    def fsync(fd):
        if stat.S_ISREG(os.fstat(fd).st_mode):
            files.append(fd)
            if len(files) == at:
                raise OSError(errno.ENOSPC, 'No space left on device')
        real(fd)

    monkeypatch.setattr(os, 'fsync', fsync)


def test_failed_manifest_write_keeps_previous_checkpoint(checkpoints, monkeypatch):
    metadata = {'policy_state': {}, 'run_memory': {}}
    previous = checkpoints.write_checkpoint(b'previous', metadata)
    full_disk(monkeypatch, at=2)
    with pytest.raises(OSError, match='No space'):
        checkpoints.write_checkpoint(b'new', metadata)
    assert checkpoints.autosaves() == [previous]
    assert set(checkpoints.states.iterdir()) == {previous, previous.with_suffix('.json')}
    assert checkpoints.checkpoint_metadata(previous)['policy_state'] == {}


@pytest.mark.parametrize('at', [1, 2], ids=['state', 'manifest'])
def test_a_full_disk_keeps_the_previous_save_under_that_name(checkpoints, monkeypatch, at):
    previous = checkpoints.write_checkpoint(b'previous', {'policy_state': {'kept': 1}, 'run_memory': {}}, name='kept.state')
    full_disk(monkeypatch, at)
    with pytest.raises(OSError, match='No space'):
        checkpoints.write_checkpoint(b'new', {'policy_state': {}, 'run_memory': {}}, name='kept.state')
    assert sorted(path.name for path in checkpoints.states.iterdir()) == ['kept.json', 'kept.state']
    assert previous.read_bytes() == b'previous'
    assert checkpoints.checkpoint_metadata(previous)['policy_state'] == {'kept': 1}


def failing_rename(monkeypatch, at):
    """The ``at``-th rename fails: for a checkpoint 1 publishes its state and 2 its manifest."""
    real, renames = os.replace, []

    def replace(source, destination):
        renames.append(destination)
        if len(renames) == at:
            raise OSError(errno.EIO, 'Input/output error')
        real(source, destination)

    monkeypatch.setattr(os, 'replace', replace)


@pytest.mark.parametrize('name', ['kept.state', None], ids=['named', 'autosave'])
@pytest.mark.parametrize('at', [1, 2], ids=['state', 'manifest'])
def test_a_failed_rename_keeps_the_save_that_was_there(checkpoints, monkeypatch, at, name):
    """The state was renamed in, the manifest rename failed, and the cleanup removed both, so the save
    that was under the name was gone and its undo with it."""
    previous = checkpoints.write_checkpoint(b'previous', {'policy_state': {'kept': 1}, 'run_memory': {}}, name=name)
    failing_rename(monkeypatch, at)
    with pytest.raises(OSError, match='Input/output'):
        checkpoints.write_checkpoint(b'new', {'policy_state': {}, 'run_memory': {}}, name=name)
    assert set(checkpoints.states.iterdir()) == {previous, previous.with_suffix('.json')}
    assert previous.read_bytes() == b'previous'
    assert checkpoints.checkpoint_metadata(previous)['policy_state'] == {'kept': 1}


def failing_renames_from(monkeypatch, first):
    """Every rename from the ``first``-th on fails, as on a disk that went bad part way."""
    real, renames = os.replace, []

    def replace(source, destination):
        renames.append(destination)
        if len(renames) >= first:
            raise OSError(errno.EIO, 'Input/output error')
        real(source, destination)

    monkeypatch.setattr(os, 'replace', replace)


def test_a_failed_put_back_keeps_the_only_copy_of_the_save_that_was_there(checkpoints, monkeypatch, caplog):
    """The manifest rename failed and so did putting the old state back, and the cleanup then removed the
    second link, the only copy of the save that was under the name."""
    checkpoints.write_checkpoint(b'previous', {'policy_state': {'kept': 1}, 'run_memory': {}}, name='kept.state')
    failing_renames_from(monkeypatch, 2)
    with caplog.at_level(logging.ERROR), pytest.raises(OSError, match='Input/output'):
        checkpoints.write_checkpoint(b'new', {'policy_state': {}, 'run_memory': {}}, name='kept.state')
    kept = [path for path in checkpoints.states.iterdir() if path.read_bytes() == b'previous']
    assert len(kept) == 1
    assert any(kept[0].name in record.getMessage() for record in caplog.records)


def test_keeping_a_save_under_a_name_never_half_replaces_the_one_there(checkpoints, monkeypatch):
    older = checkpoints.write_checkpoint(b'older', {'policy_state': {'kept': 1}, 'run_memory': {}},
                                         name='before-stall.state')
    newer = checkpoints.write_checkpoint(b'newer', MEMORY)
    failing_rename(monkeypatch, at=2)
    with pytest.raises(OSError, match='Input/output'):
        checkpoints.keep_as(newer, 'before-stall.state')
    assert set(checkpoints.states.iterdir()) == {older, older.with_suffix('.json'), newer, newer.with_suffix('.json')}
    assert older.read_bytes() == b'older'
    assert checkpoints.checkpoint_metadata(older)['policy_state'] == {'kept': 1}


def test_unserializable_metadata_does_not_publish_state(checkpoints):
    with pytest.raises(TypeError):
        checkpoints.write_checkpoint(b'new', {'policy_state': object()})
    assert list(checkpoints.states.iterdir()) == []


@pytest.mark.parametrize('metadata', [None, [], 'invalid', 1, {'format': 2}])
def test_invalid_manifest_shape_is_rejected(checkpoints, metadata):
    path = checkpoints.autosave_path()
    path.write_bytes(b'state')
    path.with_suffix('.json').write_text(json.dumps(metadata), encoding='utf-8')
    with pytest.raises(ValueError, match='format'):
        checkpoints.checkpoint_metadata(path)


def test_state_lookup_rejects_symlinks_outside_state_directory(checkpoints, tmp_path):
    outside = tmp_path / 'outside.state'
    outside.write_bytes(b'private')
    (checkpoints.states / 'linked.state').symlink_to(outside)
    assert checkpoints.state_path('linked.state') is None
    local = checkpoints.states / 'local.state'
    local.write_bytes(b'local')
    assert checkpoints.state_path('local.state') == local


def test_state_lookup_rejects_broken_paths(checkpoints):
    (checkpoints.states / 'loop.state').symlink_to('loop.state')
    for name in ['loop.state', 'missing.state', '../outside.state', 'bad\x00.state']:
        assert checkpoints.state_path(name) is None


def test_compressed_checkpoint_verifies_and_loads(checkpoints):
    path = checkpoints.write_checkpoint(RAW, MEMORY, name='event-7.state', compress=True)
    assert path.read_bytes()[:2] == GZIP_MAGIC
    assert path.stat().st_size < 2_000
    assert checkpoints.checkpoint_metadata(path)['generation'] == 2
    with open_state(path) as source:
        assert source.read() == RAW


def test_event_states_written_uncompressed_are_compressed_in_place(tmp_path):
    adventures = tmp_path / 'adventures'
    checkpoints = CheckpointStore(adventures / 'a' / 'states')
    old = checkpoints.write_checkpoint(RAW, MEMORY, name='event-1.state')
    os.utime(old, ns=(1_000_000_000, 1_000_000_000))
    autosave = checkpoints.write_checkpoint(RAW, MEMORY)
    new = checkpoints.write_checkpoint(RAW, MEMORY, name='event-2.state', compress=True)
    untouched = new.read_bytes()

    saved = compress_event_states(adventures, threading.Lock())

    assert saved > 190_000
    assert old.read_bytes() == compress_state(RAW)
    assert old.stat().st_mtime_ns == 1_000_000_000
    assert checkpoints.checkpoint_metadata(old)['generation'] == 2
    with open_state(old) as source:
        assert source.read() == RAW
    assert autosave.read_bytes() == RAW
    assert new.read_bytes() == untouched
    assert compress_event_states(adventures, threading.Lock()) == 0
    assert not list(checkpoints.states.glob('.pending-*'))


def test_interrupted_compression_repairs_the_manifest(tmp_path):
    checkpoints = CheckpointStore(tmp_path / 'a' / 'states')
    path = checkpoints.write_checkpoint(RAW, MEMORY, name='event-3.state')
    # The save was replaced but the run stopped before its manifest was rewritten.
    path.write_bytes(compress_state(RAW))
    assert json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))['sha256'] == hashlib.sha256(RAW).hexdigest()

    compress_event_states(tmp_path, threading.Lock())

    assert checkpoints.checkpoint_metadata(path)['generation'] == 2


def test_compression_stops_when_asked(tmp_path):
    checkpoints = CheckpointStore(tmp_path / 'a' / 'states')
    path = checkpoints.write_checkpoint(RAW, MEMORY, name='event-4.state')
    assert compress_event_states(tmp_path, threading.Lock(), stop=lambda: True) == 0
    assert path.read_bytes() == RAW


# A sidecar is mostly the policy state, which repeats itself enough for gzip to keep about a third.
POLICY = {'policy_state': {'plan': [{'goal': 'collect', 'map': n % 7} for n in range(400)]}, 'run_memory': {}, 'generation': 2}


def test_journal_sidecars_are_written_compressed_and_still_read(checkpoints):
    path = checkpoints.write_checkpoint(RAW, POLICY, name='event-8.state', compress=True)
    sidecar = path.with_suffix('.json')
    assert sidecar.read_bytes()[:2] == GZIP_MAGIC
    assert sidecar.stat().st_size < len(json.dumps(POLICY)) // 3
    assert checkpoints.checkpoint_metadata(path)['policy_state'] == POLICY['policy_state']
    assert read_manifest(sidecar)['generation'] == 2
    autosave = checkpoints.write_checkpoint(RAW, POLICY)
    assert json.loads(autosave.with_suffix('.json')
                      .read_text(encoding='utf-8'))['generation'] == 2, 'autosave sidecars stay plain'


def test_plain_sidecars_of_compressed_saves_are_compressed_in_place(tmp_path):
    checkpoints = CheckpointStore(tmp_path / 'a' / 'states')
    path = checkpoints.write_checkpoint(RAW, POLICY, name='event-9.state', compress=True)
    plain = json.dumps(read_manifest(path.with_suffix('.json'))).encode()
    path.with_suffix('.json').write_bytes(plain)

    assert compress_event_states(tmp_path, threading.Lock()) > len(plain) // 2

    assert path.with_suffix('.json').read_bytes()[:2] == GZIP_MAGIC
    assert checkpoints.checkpoint_metadata(path)['policy_state'] == POLICY['policy_state']
    assert compress_event_states(tmp_path, threading.Lock()) == 0


def test_a_compressed_save_with_a_packed_or_no_sidecar_costs_two_small_reads(tmp_path, monkeypatch):
    """Every start read each compressed journal save whole and unpacked it to compare a checksum, though a packed
    sidecar is only ever written with the checksum of the bytes on disk."""
    import builtins
    from pokesim import checkpoints as module
    store = CheckpointStore(tmp_path / 'a' / 'states')
    store.write_checkpoint(RAW, POLICY, name='event-1.state', compress=True)
    bare = store.write_checkpoint(RAW, POLICY, name='event-2.state', compress=True)
    bare.with_suffix('.json').unlink()
    read = []
    real_open = builtins.open

    class Counted:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.handle.close()

        def read(self, size=-1):
            data = self.handle.read(size)
            read.append(len(data))
            return data

    monkeypatch.setattr(builtins, 'open', lambda *a, **k: Counted(real_open(*a, **k)))
    monkeypatch.setattr(module.Path, 'read_bytes', lambda path: pytest.fail(f'{path.name} was read whole'))
    monkeypatch.setattr(module.gzip, 'decompress', lambda data: pytest.fail('a save was unpacked'))
    assert compress_event_states(tmp_path, threading.Lock()) == 0
    assert sum(read) == 6, 'two bytes of each save and of the one sidecar'
