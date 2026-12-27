import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import threading
from unittest.mock import Mock
import zipfile

import pytest

from pokesim import __main__ as application, desktop, desktop_check, desktop_setup, game_data, platform_io, platform_support
from pokesim.checkpoints import CheckpointStore


@pytest.mark.parametrize('platform,expected', [
    ('win32', ('AppData', 'Local', 'PokeSim')),
    ('darwin', ('Library', 'Application Support', 'PokeSim')),
    ('linux', ('.local', 'share', 'pokesim')),
])
def test_user_paths_do_not_depend_on_current_directory(tmp_path, monkeypatch, platform, expected):
    monkeypatch.setattr(desktop_setup.sys, 'platform', platform)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.delenv('LOCALAPPDATA', raising=False)
    monkeypatch.delenv('XDG_DATA_HOME', raising=False)
    assert desktop_setup.user_directory() == tmp_path.joinpath(*expected)


@pytest.mark.parametrize('command', [desktop.main, application.main], ids=['pokesim-desktop', 'pokesim'])
def test_both_commands_check_the_bundled_runtime(monkeypatch, command):
    monkeypatch.setattr(platform_support, 'require_emulator', lambda: None)
    checked = Mock()
    monkeypatch.setattr(desktop_check, 'check_runtime', checked)
    command(['--check-runtime', '--reference-archive', 'reference.zip'])
    command(['--check-runtime'])
    assert [call.args for call in checked.call_args_list] == [(Path('reference.zip'),), (None,)]


@pytest.mark.parametrize('args, passed', [
    ([], ['--desktop']),
    (['--data-dir', 'games'], ['--desktop', '--data-dir', 'games']),
    (['--worker'], ['--worker']),
    (['worker'], ['worker']),
    (['--link-session', 'x'], ['--link-session', 'x']),
])
def test_the_desktop_command_opens_the_library_and_passes_its_own_workers_on(monkeypatch, args, passed):
    # A bundle has one executable, so the Library starts its workers through this command.
    monkeypatch.setattr(platform_support, 'require_emulator', lambda: None)
    started = Mock()
    monkeypatch.setattr(application, 'main', started)
    desktop.main(args)
    started.assert_called_once_with(passed)


def test_archive_checksum_failure_does_not_publish_data(tmp_path):
    with pytest.raises(ValueError, match='verification'):
        desktop_setup.prepare_archive(b'corrupt', tmp_path)
    assert not list(tmp_path.iterdir())


def test_archive_cannot_escape_extraction_directory(tmp_path, monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr(f'pokered-{game_data.SOURCE_REVISION}/../../escape', 'bad')
    raw = buffer.getvalue()
    monkeypatch.setattr(desktop_setup, 'REFERENCE_SHA256', hashlib.sha256(raw).hexdigest())
    with pytest.raises(ValueError, match='contents'):
        desktop_setup.prepare_archive(raw, tmp_path)
    assert not list(tmp_path.iterdir())


def test_prepared_adventures_start_without_network(tmp_path, monkeypatch):
    load = Mock(return_value={})
    download = Mock(side_effect=AssertionError('No network for prepared games'))
    monkeypatch.setattr(game_data, 'load', load)
    monkeypatch.setattr(desktop_setup, 'urlopen', download)
    desktop_setup.ensure_game_data(tmp_path, Mock(), threading.Event())
    assert load.call_count == len(game_data.FILES)
    download.assert_not_called()


def test_process_lock_excludes_other_launches_and_releases_on_close(tmp_path):
    path = tmp_path / 'manager.lock'
    script = '''
import sys
from pokesim.platform_io import lock_file
with open(sys.argv[1], 'a+b') as stream:
    try:
        lock_file(stream)
    except BlockingIOError:
        sys.exit(7)
'''
    with path.open('a+b') as stream:
        platform_io.lock_file(stream)
        result = subprocess.run([sys.executable, '-c', script, str(path)], check=False)
        assert result.returncode == 7
    assert subprocess.run([sys.executable, '-c', script, str(path)], check=False).returncode == 0


def test_windows_atomic_write_flushes_file_without_opening_directory(tmp_path, monkeypatch):
    path = tmp_path / 'save'
    # Change only the directory-sync platform decision, leaving pathlib intact.
    windows = Mock()
    windows.name = 'nt'
    windows.replace = os.replace
    monkeypatch.setattr(platform_io, 'os', windows)
    CheckpointStore.atomic_write(path, b'complete')
    assert path.read_bytes() == b'complete'
    platform_io.os.open.assert_not_called()


@pytest.mark.parametrize('name, published', [('nt', True), ('posix', False)])
def test_atomic_write_retries_a_briefly_open_file_only_on_windows(tmp_path, monkeypatch, name, published):
    path = tmp_path / 'adventure.json'
    path.write_bytes(b'old')
    refusals = []

    def replace(source, destination):
        # A reader holding the file open makes Windows refuse the first two tries.
        if len(refusals) < 2:
            refusals.append(source)
            raise PermissionError(5, 'Access is denied')
        os.replace(source, destination)

    platform = Mock()
    platform.name = name
    platform.replace = replace
    monkeypatch.setattr(platform_io, 'os', platform)
    monkeypatch.setattr(platform_io.time, 'sleep', lambda seconds: None)
    if published:
        CheckpointStore.atomic_write(path, b'new')
    else:
        with pytest.raises(PermissionError):
            CheckpointStore.atomic_write(path, b'new')
    assert path.read_bytes() == (b'new' if published else b'old')
    assert not list(tmp_path.glob('.pending-*'))
