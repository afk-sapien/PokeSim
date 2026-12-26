"""tools/host_backups.py removes a backup on the host only when this machine holds an equal copy it made itself."""
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

# The tool locks with fcntl, which Windows lacks. The linux_host mark skips every test here off Linux.
fcntl = pytest.importorskip('fcntl', reason='the backup copies are kept by a Linux host tool')
from tools import host_backups  # noqa: E402

pytestmark = pytest.mark.linux_host


@pytest.fixture
def host(tmp_path, monkeypatch):
    """A host folder with the backups b1 to b4 of 100 bytes, b1 the oldest, an empty folder of copies, and an ssh
    and scp that run on the host folder. ``host.before`` is called with each command first."""
    app, copies = tmp_path / 'app', tmp_path / 'copies'
    (app / 'backups').mkdir(parents=True)
    copies.mkdir()
    (copies / 'collected.json').touch()
    monkeypatch.setenv('BACKUP_COPIES', str(copies))
    monkeypatch.setenv('MIN_FREE_GB', '0')
    host = SimpleNamespace(app=app, copies=copies, backups=app / 'backups', before=lambda command: None)
    real = subprocess.run

    def run(command, **kwargs):
        host.before(command)
        if command[0] == 'scp':
            shutil.copyfile(command[-2].split(':', 1)[1], command[-1])
            return SimpleNamespace(returncode=0)
        if command[0] == 'gzip':
            return real(command, **kwargs)
        assert command[0] == 'ssh'
        return real(['sh', '-c', command[-1]], **kwargs)

    monkeypatch.setattr(subprocess, 'run', run)
    for number in range(1, 5):
        add(host, number)
    return host


def add(host, number):
    path = host.backups / f'b{number}.tar.gz'
    # Stored, not compressed: 77 bytes in a gzip file of 100.
    path.write_bytes(gzip.compress(f'{number:<77}'.encode(), 0))
    path.with_name(f'b{number}.json').write_text('{}', encoding='utf-8')
    os.utime(path, (number * 86400,) * 2)


def run(command, host):
    return host_backups.main([command, 'host', str(host.app)])


def archives(folder):
    return ' '.join(sorted(path.name.removesuffix('.tar.gz') for path in folder.glob('*.tar.gz')))


def recorded(host):
    record = json.loads((host.copies / 'collected.json').read_text(encoding='utf-8'))
    return ' '.join(sorted(name.removesuffix('.tar.gz') for name in record['copies']))


def removal(command):
    """Whether this command is the one that removes b1 on the host."""
    return command[0] == 'ssh' and command[-1].startswith('sh -s') and 'b1.tar.gz' in command[-1]


def test_the_host_keeps_2_and_this_machine_those_and_the_3_newest_older_ones(host):
    assert run('keep', host) == 0
    assert archives(host.backups) == 'b3 b4'
    assert sorted(path.name for path in host.backups.glob('*.json')) == ['b3.json', 'b4.json']
    assert archives(host.copies) == recorded(host) == 'b1 b2 b3 b4'
    for number in (5, 6):
        add(host, number)
        assert run('keep', host) == 0
    assert archives(host.backups) == 'b5 b6'
    assert archives(host.copies) == recorded(host) == 'b2 b3 b4 b5 b6'
    assert not (host.copies / 'b1.json').exists()


@pytest.mark.parametrize('damaged, left', [('b1', 'b1 b3 b4'), ('b4', 'b1 b2 b3 b4')])
def test_a_copy_damaged_after_it_was_made_keeps_the_hosts_file(host, monkeypatch, damaged, left):
    """The record holds the sha256 the copy once had, so the bytes here are read again. A damaged copy of the
    newest backup keeps them all."""
    with monkeypatch.context() as patch:
        patch.setattr(host_backups, 'ON_HOST', 4)
        run('keep', host)
    assert archives(host.copies) == 'b1 b2 b3 b4'
    (host.copies / f'{damaged}.tar.gz').write_bytes(b'damaged')
    if damaged == 'b4':
        with pytest.raises(SystemExit, match='newest backup has no equal copy'):
            run('keep', host)
    else:
        run('keep', host)
    assert archives(host.backups) == left


def test_a_copy_that_differs_from_the_hosts_file_is_not_taken(host, monkeypatch):
    monkeypatch.setattr(shutil, 'copyfile', lambda source, to: open(to, 'wb').close())
    with pytest.raises(SystemExit, match='sha256 differs'):
        run('keep', host)
    assert archives(host.backups) == 'b1 b2 b3 b4'
    assert not list(host.copies.glob('b*'))


def test_the_host_keeps_a_file_that_changed_there_before_the_removal(host):
    def before(command):
        if removal(command):
            (host.backups / 'b1.tar.gz').write_bytes(b'new')
            os.utime(host.backups / 'b1.tar.gz', (86400, 86400))
    host.before = before
    run('keep', host)
    assert archives(host.backups) == 'b1 b3 b4'
    assert (host.backups / 'b1.tar.gz').read_bytes() == b'new'


@pytest.mark.parametrize('command', ['keep', 'room'])
@pytest.mark.parametrize('missing', ['folder', 'record'])
def test_a_missing_drive_writes_nothing_here_and_removes_nothing_there(host, command, missing):
    (host.copies / 'collected.json').unlink()
    if missing == 'folder':
        host.copies.rmdir()
    with pytest.raises(SystemExit, match='is its drive mounted'):
        run(command, host)
    assert archives(host.backups) == 'b1 b2 b3 b4'
    assert list(host.copies.parent.glob('copies*/*')) == []
    assert host.copies.exists() == (missing == 'record')


def test_a_file_placed_by_hand_is_never_removed_or_written(host):
    placed = [host.copies / name for name in ('b0.tar.gz', 'b1.tar.gz', 'b2.json')]
    for path in placed:
        path.write_bytes(b'by hand')
    for number in range(4, 12):
        add(host, number)
        run('keep', host)
    assert [path.read_bytes() for path in placed] == [b'by hand'] * 3
    assert archives(host.backups) == 'b1 b10 b11 b2'
    assert recorded(host) == 'b10 b11 b7 b8 b9'


def test_a_collected_copy_replaced_by_hand_stays(host):
    run('keep', host)
    (host.copies / 'b1.tar.gz').write_bytes(b'by hand')
    for number in (5, 6):
        add(host, number)
        run('keep', host)
    assert (host.copies / 'b1.tar.gz').read_bytes() == b'by hand'
    assert recorded(host) == 'b2 b3 b4 b5 b6'


def test_a_copy_that_is_gone_or_damaged_takes_no_place_of_a_good_one(host):
    add(host, 5)
    run('keep', host)
    (host.copies / 'b3.tar.gz').unlink()
    (host.copies / 'b2.tar.gz').write_bytes(b'damaged')
    for number in (6, 7):
        add(host, number)
        run('keep', host)
    assert recorded(host) == 'b1 b4 b5 b6 b7'


@pytest.mark.parametrize('case', ['an untested copy is left', 'a deploy runs'])
def test_nothing_is_copied_or_removed_while_a_deploy_is_not_over(host, case):
    held = os.open(host.app, os.O_RDONLY)
    try:
        if case == 'a deploy runs':
            fcntl.flock(held, fcntl.LOCK_EX)
        else:
            (host.backups / 'pre-local-1.copy').mkdir()
        with pytest.raises(SystemExit, match='could not be read'):
            run('keep', host)
        assert run('room', host) == 0
    finally:
        os.close(held)
    assert archives(host.backups) == 'b1 b2 b3 b4'
    assert archives(host.copies) == ''


def test_two_runs_do_not_share_the_folder(host):
    held = os.open(host.copies, os.O_RDONLY)
    try:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(SystemExit, match='another run holds'):
            run('keep', host)
    finally:
        os.close(held)


def test_a_rewind_undo_copy_is_left_alone(host):
    (host.backups / 'rewind-undo-1.tar.gz').write_bytes(b'one adventure')
    run('keep', host)
    assert archives(host.backups) == 'b3 b4 rewind-undo-1'
    assert archives(host.copies) == 'b1 b2 b3 b4'


def test_room_counts_the_backups_not_held_yet_and_one_more(host, monkeypatch):
    def room_with(free):
        monkeypatch.setattr(shutil, 'disk_usage', lambda path: SimpleNamespace(free=free))
        return run('room', host)
    with pytest.raises(SystemExit, match='GB needed'):
        room_with(499)
    assert room_with(500) == 0
    run('keep', host)
    assert room_with(100) == 0
    with pytest.raises(SystemExit, match='GB needed'):
        room_with(99)


@pytest.mark.parametrize('command', ['keep', 'room'])
@pytest.mark.parametrize('other', ['app', 'host'])
def test_the_copies_of_one_app_are_refused_for_another(host, command, other):
    """With a second app on the same folder, every copy of the first looked gone from its host and was removed."""
    run('keep', host)
    second = host.app.with_name('second')
    shutil.copytree(host.app, second)
    name, folder = ('host', second) if other == 'app' else ('second', host.app)
    with pytest.raises(SystemExit, match='holds the copies of'):
        host_backups.main([command, name, str(folder)])
    assert archives(host.copies) == recorded(host) == 'b1 b2 b3 b4'
    assert archives(second / 'backups') == archives(host.backups) == 'b3 b4'
    # A slash at the end names the same folder.
    assert host_backups.main([command, 'host', f'{host.app}/']) == 0


@pytest.mark.parametrize('case', ['the listing fails', 'the listing lacks the newest'])
def test_a_second_listing_that_cannot_be_right_removes_no_copy_here(host, monkeypatch, case):
    """An empty listing read as a host without backups, so the copies here were pruned to 3."""
    listings = []

    def before(command):
        if command[-1].startswith('sh -s'):
            listings.append(command)
            if len(listings) == 2:
                if case == 'the listing fails':
                    # A backups that is no folder fails ls for root too, which a mode does not.
                    host.backups.rename(host.app / 'away')
                    host.backups.touch()
                else:
                    (host.backups / 'b5.tar.gz').unlink()
    add(host, 5)
    host.before = before
    with pytest.raises(SystemExit, match='could not be read' if case == 'the listing fails' else 'no longer lists'):
        run('keep', host)
    assert archives(host.copies) == recorded(host) == 'b1 b2 b3 b4 b5'


def test_a_host_without_a_backups_folder_is_no_host_without_backups(host):
    shutil.rmtree(host.backups)
    with pytest.raises(SystemExit, match='could not be read'):
        run('room', host)
    host.backups.mkdir()
    assert run('room', host) == 0


def test_everything_is_on_this_machines_drive_before_the_host_removes_a_file(host, monkeypatch):
    """A crash of this machine after the removal must find each copy, its json and the record whole."""
    synced, real, removals = {}, os.fsync, []

    def state(path):
        return sorted(os.listdir(path)) if os.path.isdir(path) else Path(path).read_bytes()

    def fsync(descriptor):
        real(descriptor)
        synced[os.fstat(descriptor).st_ino] = state(os.readlink(f'/proc/self/fd/{descriptor}'))

    def before(command):
        if removal(command):
            removals.append(command)
            for name in ('.', 'collected.json', 'b1.tar.gz', 'b1.json', 'b2.tar.gz', 'b2.json', 'b4.tar.gz', 'b4.json'):
                path = host.copies / name
                assert synced.get(path.stat().st_ino) == state(path), f'{name} is not on the drive yet'
    monkeypatch.setattr(os, 'fsync', fsync)
    host.before = before
    assert run('keep', host) == 0
    assert len(removals) == 1


def test_a_copy_is_read_from_the_drive_and_not_from_memory(host, monkeypatch):
    """fsync leaves the bytes in memory, so without the second call the sha256 says nothing about the drive."""
    calls = []
    monkeypatch.setattr(os, 'fsync', lambda descriptor: calls.append('fsync'))
    monkeypatch.setattr(os, 'posix_fadvise', lambda descriptor, start, size, advice: calls.append(advice))
    monkeypatch.setattr(host_backups, 'checksum', lambda path: calls.append('read') or 'x')
    host_backups.equal(host.backups, {'b1.tar.gz': {'sha256': 'x'}}, 'b1.tar.gz')
    assert calls == ['fsync', os.POSIX_FADV_DONTNEED, 'read']


def test_a_newest_backup_that_does_not_pass_gzip_removes_nothing(host):
    """keep run by hand, with no deploy before it that tested the archive."""
    add(host, 5)
    run('keep', host)
    add(host, 6)
    whole = (host.backups / 'b6.tar.gz').read_bytes()
    (host.backups / 'b6.tar.gz').write_bytes(whole[:50])
    with pytest.raises(SystemExit, match='does not pass gzip -t'):
        run('keep', host)
    assert archives(host.backups) == 'b4 b5 b6'
    assert archives(host.copies) == 'b1 b2 b3 b4 b5 b6'


def test_the_host_never_removes_one_of_its_2_newest(host):
    """b1 becomes the newest between the listing and the removal, with the same bytes."""
    def before(command):
        if removal(command):
            os.utime(host.backups / 'b1.tar.gz', (9 * 86400,) * 2)
    host.before = before
    run('keep', host)
    assert archives(host.backups) == 'b1 b3 b4'


def test_a_copy_is_recorded_before_it_gets_its_name(host, monkeypatch):
    """A run cut off between the two must leave no file here that the next run takes for one placed by hand."""
    def cut_off(folder, record):
        raise KeyboardInterrupt
    with monkeypatch.context() as patch:
        patch.setattr(host_backups, 'write_record', cut_off)
        with pytest.raises(KeyboardInterrupt):
            run('keep', host)
    assert not list(host.copies.glob('b*'))
    run('keep', host)
    assert archives(host.copies) == recorded(host) == 'b1 b2 b3 b4'


def test_a_backup_with_an_odd_name_stops_the_run(host):
    (host.backups / 'b 9.tar.gz').write_bytes(b'odd')
    with pytest.raises(SystemExit, match='a name this tool does not take'):
        run('keep', host)
    assert archives(host.backups) == 'b 9 b1 b2 b3 b4'
    assert archives(host.copies) == ''


def test_a_copy_that_is_a_link_is_no_copy(host, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(host_backups, 'ON_HOST', 4)
        run('keep', host)
    copy = host.copies / 'b1.tar.gz'
    copy.rename(host.copies.parent / 'elsewhere')
    copy.symlink_to(host.copies.parent / 'elsewhere')
    run('keep', host)
    assert archives(host.backups) == 'b1 b3 b4'


@pytest.mark.parametrize('same_drive', [True, False])
def test_the_check_before_a_deploy_counts_the_backup_that_fetch_copies_here(host, monkeypatch, same_drive):
    """tools/live_soak.py fetch copies the newest backup into LIVE_SOAK_ROOT after the check, so the check passed
    and the deploy then refused at the swap."""
    soak = host.app.with_name('soak')
    monkeypatch.setenv('LIVE_SOAK_ROOT', str(soak))
    if not same_drive:
        monkeypatch.setattr(host_backups, 'drive', lambda place: str(place))
    run('keep', host)

    def room_with(copies, root):
        monkeypatch.setattr(shutil, 'disk_usage', lambda place: SimpleNamespace(
            free=copies if Path(place) == host.copies else root))
        return host_backups.main(['room', '--before-fetch', 'host', str(host.app)])
    enough = (200, 0) if same_drive else (100, 100)
    assert room_with(*enough) == 0
    for short in ([(199, 0)] if same_drive else [(99, 100), (100, 99)]):
        with pytest.raises(SystemExit, match='GB needed'):
            room_with(*short)
    # fetch leaves a copy that is there, so nothing more lands.
    (soak / 'backups').mkdir(parents=True)
    (soak / 'backups' / 'b4.tar.gz').touch()
    assert room_with(100, 0) == 0
