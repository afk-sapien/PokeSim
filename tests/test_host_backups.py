"""tools/host_backups.py removes a backup on the host only when this machine holds an equal copy it made itself."""
import json
import os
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
        assert command[0] == 'ssh'
        return real(['sh', '-c', command[-1]], **kwargs)

    monkeypatch.setattr(subprocess, 'run', run)
    for number in range(1, 5):
        add(host, number)
    return host


def add(host, number):
    path = host.backups / f'b{number}.tar.gz'
    path.write_bytes(f'{number:<100}'.encode())
    path.with_name(f'b{number}.json').write_text('{}', encoding='utf-8')
    os.utime(path, (number * 86400,) * 2)


def run(command, host):
    return host_backups.main([command, 'host', str(host.app)])


def archives(folder):
    return ' '.join(sorted(path.name.removesuffix('.tar.gz') for path in folder.glob('*.tar.gz')))


def recorded(host):
    record = json.loads((host.copies / 'collected.json').read_text(encoding='utf-8'))
    return ' '.join(sorted(name.removesuffix('.tar.gz') for name in record))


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
        if command[-1].startswith('sh -s') and 'b1.tar.gz' in command[-1]:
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
