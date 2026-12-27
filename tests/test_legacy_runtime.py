"""Lifecycle failures must reach the launcher after resources are closed."""
from unittest.mock import Mock

import pytest

from pokesim import __main__ as server, config
from pokesim.emulator import Emulator
from pokesim.web import app as web
from pokesim.runtime import Runtime


@pytest.fixture
def server_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(config, 'NTFY_URL', '')
    monkeypatch.setattr(config, 'validate', Mock())
    monkeypatch.setattr('pokesim.game_data.load', Mock())
    emu = Mock(spec=Emulator)
    emu.fatal_error = None
    emu.stopping = False
    emu.thread = Mock()
    emu.thread.ident = 123
    emu.thread.is_alive.return_value = True
    emu.pb = Mock()
    monkeypatch.setattr('pokesim.emulator.Emulator', Mock(return_value=emu))
    monkeypatch.setattr(web, 'create_app', Mock())
    monkeypatch.setattr(server.uvicorn, 'Server', Mock())
    return emu


def test_server_exit_reports_final_save_failure(server_runtime):
    def stop():
        server_runtime.fatal_error = 'The final save failed.'
        server_runtime.thread.is_alive.return_value = False
    server_runtime.stop.side_effect = stop
    with pytest.raises(SystemExit) as error:
        server.legacy_main()
    assert error.value.code != 0
    server_runtime.stop.assert_called_once()


def test_server_exit_succeeds_after_final_save(server_runtime):
    server_runtime.stop.side_effect = lambda: setattr(server_runtime.thread.is_alive, 'return_value', False)
    server.legacy_main()
    server_runtime.stop.assert_called_once()


OLD_TRADING = {'TRADING_URL': 'http://board.example:8000', 'TRADING_INSTANCE': 'secret-red',
               'BROKER_INSTANCES': 'red=http://red.example', 'BROKER_GAME_URL': 'http://game.example',
               'BROKER_TRADING_DIR': '/secret/trading', 'BROKER_PREMIUM_LEVEL': '91'}


def start_single_game(server_runtime, tmp_path, monkeypatch):
    server_runtime.stop.side_effect = lambda: setattr(server_runtime.thread.is_alive, 'return_value', False)
    server.legacy_main()
    server.uvicorn.Server.return_value.run.assert_called_once()


def start_library(server_runtime, tmp_path, monkeypatch):
    from pokesim.app import manager
    monkeypatch.setattr(manager, 'configure_logging', Mock())
    library = Mock(root=tmp_path)
    library.registry.application_id = 'a' * 32
    monkeypatch.setattr(manager, 'Manager', Mock(return_value=library))
    monkeypatch.setattr(manager, 'create_app', Mock())
    manager.main(['--data-dir', str(tmp_path), '--host', '127.0.0.1', '--port', '0'])
    server.uvicorn.Server.return_value.run.assert_called_once()


@pytest.mark.parametrize('held', [True, False])
def test_a_game_an_old_exchange_holds_says_at_startup_how_to_free_it(server_runtime, tmp_path, monkeypatch, caplog, held):
    from pokesim.store import Store
    if held:
        store = Store(tmp_path)
        store.set('trade_hold', {'id': '987654321', 'source': 'auto-v1-1.state', 'phase': 'prepared'})
        store.close()
    with caplog.at_level('INFO'):
        start_single_game(server_runtime, tmp_path, monkeypatch)
    lines = [record.getMessage() for record in caplog.records if 'holds this game' in record.getMessage()]
    assert len(lines) == held
    if held:
        assert 'one side alone' in lines[0] and '0.7.18' in lines[0] and '987654321' not in lines[0]


@pytest.mark.parametrize('start', [start_single_game, start_library])
@pytest.mark.parametrize('names',[list(OLD_TRADING), *([name] for name in OLD_TRADING)])
def test_old_trading_settings_start_normally_and_say_so_once(server_runtime, tmp_path, monkeypatch, caplog, start, names):
    for name in OLD_TRADING:
        monkeypatch.delenv(name, raising=False)
    for name in names:
        monkeypatch.setenv(name, OLD_TRADING[name])
    with caplog.at_level('INFO'):
        start(server_runtime, tmp_path, monkeypatch)
    lines = [record.getMessage() for record in caplog.records if 'was removed' in record.getMessage()]
    assert len(lines) == 1
    assert 'between separate' in lines[0] and all(name in lines[0] for name in names)
    assert not any(value in lines[0] for value in OLD_TRADING.values())


@pytest.mark.parametrize('start', [start_single_game, start_library])
def test_empty_trading_settings_from_the_old_compose_file_say_nothing(server_runtime, tmp_path, monkeypatch, caplog, start):
    for name in OLD_TRADING:
        monkeypatch.setenv(name, '')
    with caplog.at_level('INFO'):
        start(server_runtime, tmp_path, monkeypatch)
    assert 'was removed' not in caplog.text


def test_start_failure_closes_unstarted_emulator_and_releases_lock(server_runtime, tmp_path):
    server_runtime.thread.is_alive.return_value = False
    server_runtime.thread.ident = None
    server_runtime.start.side_effect = ValueError('Incompatible checkpoint')
    failed = Runtime(tmp_path)
    with pytest.raises(ValueError, match='Incompatible'):
        with failed:
            pytest.fail('Startup should fail')
    server_runtime.pb.stop.assert_called_once_with(save=False)
    assert failed.lock is None and failed.store is None
    server_runtime.start.side_effect = None
    with Runtime(tmp_path):
        pass


def test_runtime_lock_blocks_another_emulator_process(server_runtime, tmp_path):
    import subprocess
    import sys
    script = '''
import sys
from pathlib import Path
from pokesim.platform_io import lock_file
with (Path(sys.argv[1]) / 'adventure.lock').open('a+b') as stream:
    try:
        lock_file(stream)
    except BlockingIOError:
        sys.exit(7)
'''
    server_runtime.stop.side_effect = lambda: setattr(server_runtime.thread.is_alive, 'return_value', False)
    with Runtime(tmp_path):
        assert subprocess.run([sys.executable, '-c', script, str(tmp_path)]).returncode == 7
        with pytest.raises(RuntimeError, match='already open'):
            with Runtime(tmp_path):
                pytest.fail('A second emulator must not start')
        server_runtime.start.assert_called_once()
    assert subprocess.run([sys.executable, '-c', script, str(tmp_path)]).returncode == 0


def test_stop_timeout_retains_database_and_lock_until_worker_exits(server_runtime, tmp_path):
    runtime = Runtime(tmp_path)
    runtime.__enter__()
    store = runtime.store
    server_runtime.stop.side_effect = RuntimeError('Worker did not stop')

    def finish_worker():
        assert runtime.lock is not None and not runtime.lock.closed
        store.set('still-open', True)
        server_runtime.thread.is_alive.return_value = False
    server_runtime.thread.join.side_effect = finish_worker
    with pytest.raises(RuntimeError, match='did not stop'):
        runtime.close()
    assert runtime.store is None and runtime.lock is None
    runtime.close()


def test_failed_final_save_closes_store_and_releases_lock(server_runtime, tmp_path):
    def stop():
        server_runtime.fatal_error = 'The final save failed.'
        server_runtime.thread.is_alive.return_value = False
    server_runtime.stop.side_effect = stop
    runtime = Runtime(tmp_path)
    with pytest.raises(RuntimeError, match='final save failed'):
        with runtime:
            pass
    assert runtime.store is None and runtime.lock is None


def test_earlier_error_is_not_hidden_by_shutdown_failure(server_runtime, tmp_path):
    server_runtime.stop.side_effect = RuntimeError('Shutdown also failed')
    server_runtime.thread.join.side_effect = lambda: setattr(server_runtime.thread.is_alive, 'return_value', False)
    runtime = Runtime(tmp_path)
    with pytest.raises(ValueError, match='Original error'):
        with runtime:
            raise ValueError('Original error')
    assert runtime.store is None and runtime.lock is None
