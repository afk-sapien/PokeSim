"""Loading individual adventures must preserve current progress and isolate copies."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import zipfile

from fastapi.testclient import TestClient
import pytest

from pokesim import config, desktop_setup
from pokesim.app import backup as backups
from pokesim.app.backup import create_backup, expanded_size, inspect_backup, load_backup_adventure, restore_backup
from pokesim.app.errors import Conflict
from pokesim.app.manager import Manager, create_app
from pokesim.app.registry import identifier
from pokesim.store import Store


@pytest.fixture
def saved_library(tmp_path, monkeypatch):
    manager = Manager(tmp_path / 'library', 'http://testserver')
    monkeypatch.setattr(manager, 'start', lambda: None)
    raw = b'backup-test-cartridge'
    monkeypatch.setitem(desktop_setup.ROM_NAMES, hashlib.sha1(raw).hexdigest(), 'Pokémon Red')
    asset = manager.assets.install_rom(raw)
    row = manager.registry.create('Original', asset['id'], {'speed': 4, 'auto_start': True}, identifier())
    with closing(Store(manager.root / 'adventures' / row['id'])) as store:
        store.set('test_progress', 100)
    manager.registry.set_setting('nickname_parts', {'nickname_prefixes': ['OLD'], 'nickname_suffixes': []})
    backup = create_backup(manager)
    with closing(Store(manager.root / 'adventures' / row['id'])) as store:
        store.set('test_progress', 200)
    manager.registry.set_setting('nickname_parts', {'nickname_prefixes': ['NEW'], 'nickname_suffixes': []})
    with TestClient(create_app(manager)) as client:
        headers = {'X-PokeSim-CSRF': client.get('/api/v1/session').json()['csrf_token']}
        yield manager, client, headers, row, backup


def two_adventure_backup(manager):
    first = manager.registry.adventures()[0]
    second = manager.registry.create('Second', first['rom_id'], {'speed': 4}, identifier())
    with closing(Store(manager.root / 'adventures' / second['id'])) as store:
        store.set('test_progress', 300)
    return first, second, create_backup(manager)


def rewritten(backup, path, change):
    """The backup's ZIP with each member passed through change(name, raw); None leaves the member out."""
    with zipfile.ZipFile(backup['path']) as source, zipfile.ZipFile(path, 'w') as output:
        for name in source.namelist():
            if (raw := change(name, source.read(name))) is not None:
                output.writestr(name, raw)
    return path


def test_expanded_size_rounds_each_file_up_to_whole_blocks():
    assert expanded_size([0, 1, 4096, 4097]) == 5 * 4096


def test_load_checks_only_its_adventure_and_restore_still_checks_every_file(saved_library, tmp_path):
    manager = saved_library[0]
    first, second, backup = two_adventure_backup(manager)
    damaged = rewritten(backup, tmp_path / 'damaged.zip', lambda name, raw:
                        raw + b'x' if name == f"adventures/{second['id']}/pokesim.sqlite" else raw)
    assert [row['id'] for row in inspect_backup(manager, damaged)['adventures']] == [first['id'], second['id']]
    copy = load_backup_adventure(manager, damaged, first['id'], 'Copy', identifier())
    with closing(Store(manager.root / 'adventures' / copy['id'])) as store:
        assert store.get('test_progress') == 200
    with pytest.raises(Conflict, match=f"verification failed for adventures/{second['id']}/"):
        load_backup_adventure(manager, damaged, second['id'], 'Copy', identifier())
    with pytest.raises(Conflict, match=f"verification failed for adventures/{second['id']}/"):
        restore_backup(damaged, tmp_path / 'restored')
    assert not list(manager.root.glob('.pokesim-verify-*'))


def fresh_folder_mode(tmp_path):
    (probe := tmp_path / 'probe').mkdir()
    return probe.stat().st_mode & 0o7777


@pytest.mark.skipif(os.name == 'nt' or os.geteuid() == 0, reason='a read-only folder binds only a POSIX user')
@pytest.mark.parametrize('folder', ['missing', 'empty', 'empty and open to all'])
def test_restore_writes_nothing_beside_its_folder_and_keeps_no_wider_mode(saved_library, tmp_path, folder):
    """A Docker volume's root has a parent the app cannot write and cannot itself be removed or renamed
    over, so restore stages inside its folder and moves each entry up into it."""
    backup = saved_library[4]
    parent, destination = tmp_path / 'mount', tmp_path / 'mount' / 'data'
    parent.mkdir()
    mode = {'missing': 0o777, 'empty': 0o755, 'empty and open to all': 0o777}[folder]
    if folder != 'missing':
        destination.mkdir()
        destination.chmod(mode)
        parent.chmod(0o555)
    try:
        assert restore_backup(backup['path'], destination) == destination
    finally:
        parent.chmod(0o755)
    assert list(parent.iterdir()) == [destination]
    assert (destination / 'app.sqlite').is_file() and (destination / 'backup.json').is_file()
    assert not list(destination.glob('.pokesim-restore-*'))
    # Before, the folder was always a new one, so it never kept a mode wider than a new folder's.
    assert destination.stat().st_mode & 0o7777 == fresh_folder_mode(tmp_path) & mode


@pytest.mark.skipif(os.name == 'nt', reason='POSIX folder modes')
def test_restore_into_a_folder_it_may_write_but_not_own_keeps_the_owners_mode(saved_library, tmp_path, monkeypatch):
    """A bind mount root set to 777 lets the app write but not change the mode, so the restore keeps root's mode."""
    backup = saved_library[4]
    destination = tmp_path / 'data'
    destination.mkdir()
    destination.chmod(0o777)
    real = Path.chmod

    def chmod(self, *args, **kwargs):
        if self == destination.resolve():
            raise PermissionError(errno.EPERM, os.strerror(errno.EPERM), str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'chmod', chmod)
    assert restore_backup(backup['path'], destination) == destination.resolve()
    assert (destination / 'app.sqlite').is_file() and (destination / 'backup.json').is_file()
    assert not list(destination.glob('.pokesim-restore-*'))
    assert destination.stat().st_mode & 0o7777 == 0o777


@pytest.mark.skipif(os.name == 'nt', reason='SIGKILL')
@pytest.mark.parametrize('stage', ['verify', 'move'])
def test_a_restore_killed_midway_leaves_only_its_own_folder_to_empty(saved_library, tmp_path, stage):
    """The operations guide says to empty the folder and run the restore again, so nothing may land beside it."""
    backup = saved_library[4]
    parent, destination = tmp_path / 'mount', tmp_path / 'mount' / 'data'
    destination.mkdir(parents=True)
    kill = 'lambda *args, **kwargs: os.kill(os.getpid(), signal.SIGKILL)'
    patch = (f'backups.file_checksum = {kill}' if stage == 'verify' else
             f'real = Path.rename\nPath.rename = lambda self, target: real(self, target) if not moved.append(1) '
             f'and len(moved) < 2 else ({kill})()\nmoved = []')
    code = (f'import os, signal, sys\nfrom pathlib import Path\nfrom pokesim.app import backup as backups\n{patch}\n'
            'backups.restore_backup(sys.argv[1], sys.argv[2])\n')
    result = subprocess.run([sys.executable, '-c', code, backup['path'], str(destination)],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert result.returncode == -9, result.stderr
    assert list(parent.iterdir()) == [destination] and any(destination.iterdir())
    with pytest.raises(Conflict, match='empty destination'):
        restore_backup(backup['path'], destination)
    for entry in destination.iterdir():
        shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
    restore_backup(backup['path'], destination)
    assert (destination / 'app.sqlite').is_file()


LOAD_KILLED_MID_COPY = '''
import hashlib, os, shutil, signal, sys
from pathlib import Path
from pokesim import desktop_setup
from pokesim.app.backup import load_backup_adventure
from pokesim.app.manager import Manager
desktop_setup.ROM_NAMES[hashlib.sha1(b'backup-test-cartridge').hexdigest()] = 'Pokémon Red'
root, real = Path(sys.argv[1]).resolve(), shutil.copytree

def killed(source, target):
    shutil.copy2(source, target)
    os.kill(os.getpid(), signal.SIGKILL)

def copytree(source, target, *args, **kwargs):
    # Only the copy into the adventure's own folder: the first file lands, then the process dies.
    # Python 3.12 copies each subfolder by calling copytree again with positional arguments.
    if Path(target).parent == root / 'adventures':
        kwargs['copy_function'] = killed
    return real(source, target, *args, **kwargs)

shutil.copytree = copytree
load_backup_adventure(Manager(root, 'http://testserver'), sys.argv[2], sys.argv[3], 'Recovered', sys.argv[4])
'''


@pytest.mark.skipif(os.name == 'nt', reason='SIGKILL')
def test_a_load_killed_mid_copy_leaves_no_copy_and_its_retry_makes_one(tmp_path, monkeypatch):
    """A Load of a large backup copies for minutes, so a deploy, a container stop or the OOM killer can cut it
    off. The restarted app lists no half-copied adventure and keeps no folder of one, and the retry with
    the same request makes one whole copy."""
    root, raw = tmp_path / 'library', b'backup-test-cartridge'
    monkeypatch.setitem(desktop_setup.ROM_NAMES, hashlib.sha1(raw).hexdigest(), 'Pokémon Red')
    # A run with no cartridge at ROM_PATH has the reopened Manager point it at this library's fake Red
    # one. Later tests in the worker must not read that, so both go back at the end.
    monkeypatch.setattr(config, 'ROM_PATH', config.ROM_PATH)
    monkeypatch.setenv('ROM_PATH', str(config.ROM_PATH))
    manager = Manager(root, 'http://testserver')
    try:
        original = manager.registry.create('Original', manager.assets.install_rom(raw)['id'], {'speed': 4},
                                           identifier())
        with closing(Store(manager.root / 'adventures' / original['id'])) as store:
            store.set('test_progress', 100)
        backup = create_backup(manager)
    finally:
        manager.close()
    request = identifier()
    result = subprocess.run([sys.executable, '-c', LOAD_KILLED_MID_COPY, str(root), backup['path'], original['id'],
                             request], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert result.returncode == -9, result.stderr
    manager = Manager(root, 'http://testserver')
    # The restart runs its own startup work. Only the background loops stay off.
    for owner, name in ((manager.watchdog, 'install'), (manager.watchdog, 'run'),
                        (manager.supervisor, 'run_monitor'), (manager.coordinator, 'start_scheduler')):
        monkeypatch.setattr(owner, name, lambda: None)
    try:
        manager.start()
        assert [row['id'] for row in manager.registry.adventures()] == [original['id']]
        assert [path.name for path in (manager.root / 'adventures').iterdir()] == [original['id']]
        copy = load_backup_adventure(manager, backup['path'], original['id'], 'Recovered', request)
        assert load_backup_adventure(manager, backup['path'], original['id'], 'Recovered', request)['id'] == copy['id']
        assert [row['id'] for row in manager.registry.adventures()] == [original['id'], copy['id']]
        with closing(Store(manager.root / 'adventures' / copy['id'])) as store:
            assert store.get('test_progress') == 100
    finally:
        manager.close()


def test_load_still_refuses_a_missing_or_unsafe_file_in_another_adventure(saved_library, tmp_path):
    manager = saved_library[0]
    first, second, backup = two_adventure_backup(manager)
    target = f"adventures/{second['id']}/pokesim.sqlite"
    missing = rewritten(backup, tmp_path / 'missing.zip', lambda name, raw: None if name == target else raw)
    with pytest.raises(Conflict, match='file list is incomplete'):
        load_backup_adventure(manager, missing, first['id'], 'Copy', identifier())
    unsafe = rewritten(backup, tmp_path / 'unsafe.zip', lambda name, raw: raw)
    with zipfile.ZipFile(unsafe, 'a') as bundle:
        bundle.writestr(f"adventures/{second['id']}/../../../escape", b'')
    with pytest.raises(Conflict, match='unsafe paths'):
        load_backup_adventure(manager, unsafe, first['id'], 'Copy', identifier())
    assert len(manager.registry.adventures()) == 2


def test_load_verifies_outside_the_locks_and_counts_room_for_the_import_copies(saved_library, monkeypatch):
    manager, _, _, original, backup = saved_library
    checksum, free = backups.file_checksum, []

    def unlocked(path):
        locks = (manager.maintenance, manager.registry.lock)
        with ThreadPoolExecutor(1) as pool:
            free.append(pool.submit(lambda: all(lock.acquire(blocking=False) and not lock.release() for lock in locks)).result())
        return checksum(path)
    monkeypatch.setattr(backups, 'file_checksum', unlocked)
    folder = f"adventures/{original['id']}/"
    with zipfile.ZipFile(backup['path']) as bundle:
        sizes = {info.filename: info.file_size for info in bundle.infolist()}
    adventure = expanded_size(size for name, size in sizes.items() if name.startswith(folder))
    others = expanded_size(size for name, size in sizes.items() if name in ('backup.json', 'app.sqlite')
                           or name.startswith('assets/roms/'))
    # The extracted adventure, the copy import_directory stages and the one it puts in place.
    for room, loads in ((others + 2 * adventure, False), (others + 3 * adventure, True)):
        monkeypatch.setattr(shutil, 'disk_usage', lambda path: SimpleNamespace(free=backups.FREE_RESERVE + room))
        if loads:
            load_backup_adventure(manager, backup['path'], original['id'], 'Copy', identifier())
        else:
            with pytest.raises(Conflict, match=r'Not enough free disk space: this needs .+ plus 1 GiB kept free, and .+ free$'):
                load_backup_adventure(manager, backup['path'], original['id'], 'Copy', identifier())
    assert free and all(free)
    assert len(manager.registry.adventures()) == 2


@pytest.mark.parametrize('stage', ['extraction', 'import staging', 'import into place'])
def test_a_disk_that_fills_during_a_load_refuses_and_leaves_the_games_alone(saved_library, monkeypatch, stage):
    manager, client, headers, original, backup = saved_library
    adventures = str(manager.root / 'adventures')

    def filling(target):
        target = os.fspath(target) if isinstance(target, (str, os.PathLike)) else getattr(target, 'name', '')
        return Path(target).name == 'pokesim.sqlite' and {
            'extraction': '.pokesim-verify-' in target, 'import staging': '.pokesim-import-' in target,
            'import into place': target.startswith(adventures)}[stage]

    def full(copy):
        def copying(source, target, *args, **options):
            if filling(target):
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            return copy(source, target, *args, **options)
        return copying
    monkeypatch.setattr(shutil, 'copyfileobj', full(shutil.copyfileobj))
    monkeypatch.setattr(shutil, 'copyfile', full(shutil.copyfile))
    # On Windows, copy2 copies with _winapi.CopyFile2 and never calls copyfile, so the fault above would not fire.
    monkeypatch.setattr(shutil, '_winapi', None, raising=False)
    before = {row['id']: row['state'] for row in manager.registry.adventures()}
    response = client.post(f"/api/v1/backups/{backup['id']}/load", headers=headers,
                           json={'adventure_id': original['id'], 'name': 'Copy', 'request_id': identifier()})
    # copytree gathers each file's error into one shutil.Error, which has no strerror.
    assert response.status_code == 409 and response.json()['detail'] == 'The backup could not be checked or loaded: ' + (
        os.strerror(errno.ENOSPC) if stage == 'extraction' else 'the disk refused a file')
    assert not list(manager.root.glob('.pokesim-verify-*')) and not list(manager.root.glob('.pokesim-import-*'))
    assert all(lock.acquire(blocking=False) and not lock.release() for lock in (manager.maintenance, manager.registry.lock))
    assert not manager.suspended
    after = {row['id']: row['state'] for row in manager.registry.adventures()}
    added = {aid: state for aid, state in after.items() if aid not in before}
    # Only a copy into the library that fails keeps its row, marked failed, and the files it wrote.
    assert list(added.values()) == (['failed'] if stage == 'import into place' else [])
    # Its card shows why in words, not the folders the copy named.
    assert [manager.registry.adventure(aid)['error'] for aid in added] == (
        ['Import failed: the disk refused a file'] if added else [])
    assert sorted(path.name for path in Path(adventures).iterdir()) == sorted([*before, *added])
    assert after[original['id']] == before[original['id']]
    with closing(Store(manager.root / 'adventures' / original['id'])) as store:
        assert store.get('test_progress') == 200


def test_a_legacy_archive_still_meets_its_own_2_gib_bound(saved_library, tmp_path, monkeypatch):
    from pokesim.app.migration import import_archive
    # Each small member then counts as one whole GiB.
    monkeypatch.setattr(backups, 'ENTRY_BLOCK', 1024**3)
    monkeypatch.setattr(shutil, 'disk_usage', lambda path: SimpleNamespace(free=8 * 1024**3))
    for count, refusal in ((2, 'must include rom.gb'), (3, 'expanded size limit')):
        archive = tmp_path / f'{count}.zip'
        with zipfile.ZipFile(archive, 'w') as bundle:
            for index in range(count):
                bundle.writestr(f'{index}.txt', b'x')
        with pytest.raises(Conflict, match=refusal):
            import_archive(saved_library[0], archive)


def test_an_upload_with_no_room_to_check_it_leaves_nothing_behind(saved_library, monkeypatch):
    manager, client, headers, _, backup = saved_library
    real = shutil.disk_usage
    monkeypatch.setattr(shutil, 'disk_usage', lambda path: SimpleNamespace(free=backups.FREE_RESERVE)
                        if '.pokesim-verify-' in str(path) else real(path))
    response = client.post('/api/v1/backups/upload', content=Path(backup['path']).read_bytes(), headers=headers)
    assert response.status_code == 409 and response.json()['detail'].startswith('Not enough free disk space')
    assert response.json()['detail'].endswith(', and 1.0 GiB is free')
    assert len(list((manager.root / 'backups').glob('*.zip'))) == 1
    assert not list((manager.root / 'backups').glob('*.pending'))
    assert not list(manager.root.glob('.pokesim-verify-*'))


def test_load_backup_copy_preserves_source_and_settings_and_retries(saved_library):
    manager, client, headers, original, backup = saved_library
    route = f"/api/v1/backups/{backup['id']}"
    info = client.get(route + '/inspect')
    assert info.status_code == 200
    assert info.json()['adventures'] == [{'id': original['id'], 'name': 'Original', 'version': 'red', 'restorable': True}]
    payload = {'adventure_id': original['id'], 'name': 'Recovered', 'request_id': identifier()}
    assert client.post(route + '/load', json=payload).status_code == 403
    response = client.post(route + '/load', headers=headers, json=payload)
    assert response.status_code == 200, response.text
    copy = response.json()
    assert copy['id'] != original['id'] and copy['campaign_id'] != original['campaign_id']
    assert copy['state'] == copy['desired_state'] == 'stopped'
    assert copy['settings']['auto_start'] is False and copy['settings']['speed'] == 4
    assert copy['provenance']['trading_blocked'] is True
    for row, value in [(original, 200), (copy, 100)]:
        with closing(Store(manager.root / 'adventures' / row['id'])) as store:
            assert store.get('test_progress') == value
    assert manager.registry.setting('nickname_parts')['nickname_prefixes'] == ['NEW']
    again = client.post(route + '/load', headers=headers, json=payload)
    assert again.json()['id'] == copy['id']
    assert len(manager.registry.adventures()) == 2
    assert client.post(route + '/load', headers=headers, json={**payload, 'name': 'Different'}).status_code == 409
    listed = client.get('/api/v1/backups').json()['backups'][0]
    assert listed['size_bytes'] == Path(backup['path']).stat().st_size


def test_a_backup_that_fails_mid_write_leaves_no_partial_archive(saved_library, monkeypatch):
    manager = saved_library[0]

    def full_disk(*_, **__):
        raise OSError(28, 'No space left on device')
    monkeypatch.setattr(zipfile.ZipFile, 'write', full_disk)
    with pytest.raises(OSError, match='No space left'):
        create_backup(manager)
    assert not list((manager.root / 'backups').glob('*.pending'))


def test_a_backup_too_large_to_restore_is_refused_with_its_size(saved_library, monkeypatch):
    from pokesim.app import backup
    from pokesim.app.errors import Conflict
    manager = saved_library[0]
    before = sorted((manager.root / 'backups').iterdir())
    # Restore refuses an archive past MAX_EXPANDED, so a backup over it could never come back.
    monkeypatch.setattr(backup, 'MAX_EXPANDED', 8 * backup.ENTRY_BLOCK)
    with pytest.raises(Conflict, match=r'would expand to \d+\.\d KiB, over the 32\.0 KiB a restore accepts'):
        create_backup(manager)
    assert sorted((manager.root / 'backups').iterdir()) == before


def test_upload_takes_any_backup_the_app_writes_and_refuses_past_its_bound(saved_library, monkeypatch):
    manager, client, headers, _, backup = saved_library
    data = Path(backup['path']).read_bytes()
    directory = manager.root / 'backups'
    monkeypatch.setattr(backups, 'MAX_EXPANDED', len(data))
    assert client.post('/api/v1/backups/upload', content=data, headers=headers).status_code == 200
    monkeypatch.setattr(backups, 'MAX_EXPANDED', len(data) - 1)
    over = client.post('/api/v1/backups/upload', content=data, headers=headers)
    assert over.status_code == 413 and 'exceeds' in over.json()['detail']
    monkeypatch.setattr(backups, 'MAX_EXPANDED', len(data))
    real = shutil.disk_usage
    monkeypatch.setattr(shutil, 'disk_usage', lambda path: SimpleNamespace(free=backups.FREE_RESERVE)
                        if Path(path) == directory else real(path))
    assert client.post('/api/v1/backups/upload', content=data, headers=headers).status_code == 507
    assert len(list(directory.glob('*.zip'))) == 2
    assert not list(directory.glob('*.pending'))


def test_upload_backup_and_reject_invalid_archives_without_artifacts(saved_library):
    manager, client, headers, original, backup = saved_library
    data = Path(backup['path']).read_bytes()
    response = client.post('/api/v1/backups/upload', content=data, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()['adventures'][0]['id'] == original['id']
    assert response.json()['id'] != backup['id']
    assert len(list((manager.root / 'backups').glob('*.zip'))) == 2
    assert client.post('/api/v1/backups/upload', content=b'not a ZIP', headers=headers).status_code == 409
    tampered = manager.root / 'tampered.zip'
    with zipfile.ZipFile(backup['path']) as source, zipfile.ZipFile(tampered, 'w') as output:
        for name in source.namelist():
            raw = source.read(name)
            if name == 'backup.json':
                manifest = json.loads(raw)
                manifest['files']['app.sqlite'] = 'bad-checksum'
                raw = json.dumps(manifest).encode()
            output.writestr(name, raw)
    bad = client.post('/api/v1/backups/upload', content=tampered.read_bytes(), headers=headers)
    assert bad.status_code == 409 and 'verification failed' in bad.json()['detail']
    assert len(list((manager.root / 'backups').glob('*.zip'))) == 2
    assert not list((manager.root / 'backups').glob('*.pending'))
    assert not list(manager.root.glob('.pokesim-verify-*'))
    assert len(manager.registry.adventures()) == 1


def test_delete_backup_requires_csrf_and_preserves_adventures(saved_library):
    manager, client, headers, original, backup = saved_library
    route = f"/api/v1/backups/{backup['id']}"
    second = create_backup(manager)
    restored = client.post(route + '/load', headers=headers, json={
        'adventure_id': original['id'], 'name': 'Recovered', 'request_id': identifier()}).json()
    assert client.delete(route).status_code == 403
    assert Path(backup['path']).exists()
    response = client.delete(route, headers=headers)
    assert response.status_code == 200
    assert response.json() == {'deleted': backup['id']}
    assert not Path(backup['path']).exists()
    assert Path(second['path']).is_file()
    assert client.delete(route, headers=headers).status_code == 200
    assert client.get(route + '/download').status_code == 404
    assert client.get(route + '/inspect').status_code == 404
    assert [row['id'] for row in client.get('/api/v1/backups').json()['backups']] == [second['id']]
    for row, value in [(original, 200), (restored, 100)]:
        with closing(Store(manager.root / 'adventures' / row['id'])) as store:
            assert store.get('test_progress') == value
    assert manager.registry.setting('nickname_parts')['nickname_prefixes'] == ['NEW']


def test_delete_backup_rejects_invalid_ids(saved_library):
    manager, client, headers, original, backup = saved_library
    for bid in ['not-an-id', backup['id'] + '.zip', '..%2Fapp.sqlite']:
        assert client.delete('/api/v1/backups/' + bid, headers=headers).status_code in (404, 409)
    assert Path(backup['path']).is_file()
    assert manager.registry.adventure(original['id'])['name'] == 'Original'
