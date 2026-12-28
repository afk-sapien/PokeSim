"""A restart that fails keeps one whole game: the old one before the commit, the new one after it."""
import logging
import queue
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from pokesim import config, stall_truth
from pokesim.loop_errors import loop_failed
from pokesim.runtime.emulator import BEFORE_LOAD_CHECKPOINT, BEFORE_RESTART_CHECKPOINT
from pokesim.runtime.restart import UNFINISHED
from pokesim.state import domains
from pokesim.store import Store
from pokesim.web.app import create_app
from test_rewind_barriers import restartable

OLD_GOAL = {'goal': 'old'}


@pytest.fixture(params=[1, 2], ids=['gen1', 'gen2'])
def emu(request, tmp_path, monkeypatch):
    if request.param == 2:
        from pokesim.gen2 import emulator as module
        monkeypatch.setattr(module, 'Policy', lambda *args, **kwargs: SimpleNamespace(trade_preferences=None))
    emu = old_game(tmp_path, request.param)
    yield emu
    emu.store.close()


def old_game(tmp_path, generation):
    emu = restartable(tmp_path, generation)
    emu.fatal_error = None
    emu.store.set('policy_state', OLD_GOAL)
    for index in range(2):
        emu.store.write_checkpoint(b'state', {'index': index})
    emu.old_pb = emu.pb
    return emu


def stops_the_run(emu):
    """The run loop must stop on the error, or the final autosave writes over the new game."""
    emu.consecutive_errors = 0
    try:
        raise RuntimeError('the restart command raised')
    except RuntimeError:
        return loop_failed(emu, logging.getLogger(__name__))


def test_a_failure_before_the_commit_keeps_the_old_game_playing(emu, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(emu.store, 'durable', broken)
    with pytest.raises(OSError):
        emu._handle_command('restart', None)
    assert emu.fatal_error is None and emu.pb is emu.old_pb
    emu.old_pb.stop.assert_not_called()
    assert emu.store.get('policy_state') == OLD_GOAL and len(emu.store.autosaves()) == 2


def test_a_failure_after_the_commit_stops_the_run_and_the_store_opens_on_the_new_game(emu, monkeypatch, tmp_path):
    def crash():
        raise OSError('power lost')
    monkeypatch.setattr(emu.store.checkpoints, 'drop_autosaves', crash)
    with pytest.raises(OSError):
        emu._handle_command('restart', None)
    assert emu.fatal_error == UNFINISHED and stops_the_run(emu)
    emu.old_pb.stop.assert_not_called()
    emu.store.close()
    reopened = Store(tmp_path)
    try:
        assert reopened.get('policy_state') is None and reopened.get(domains.RESTART_PENDING) is None
        assert reopened.autosaves() == []
    finally:
        reopened.close()
        emu.store = Store(tmp_path)


def test_a_failure_after_the_commit_from_the_page_stops_the_run(emu, monkeypatch):
    """The page runs a restart inside a runtime call, which hands errors back to the page. If the loop went on, the
    old game would play over a store that holds the new one."""
    def crash():
        raise OSError('power lost')
    monkeypatch.setattr(emu.store.checkpoints, 'drop_autosaves', crash)
    done, response = threading.Event(), {}
    running = emu._handle_command('runtime_call', (lambda: emu.replace_game('restart'), done, response))
    assert isinstance(response['error'], OSError) and done.is_set()
    assert emu.fatal_error == UNFINISHED and running is False


def test_a_failure_to_boot_the_new_game_stops_the_run(emu):
    emu._boot = Mock(side_effect=OSError('cartridge missing'))
    with pytest.raises(OSError):
        emu._handle_command('restart', None)
    assert emu.fatal_error == UNFINISHED and stops_the_run(emu)
    assert emu.store.get('policy_state') is None and emu.store.get(domains.RESTART_PENDING) is None
    assert emu.store.autosaves() == []


def keeping_fails(emu, monkeypatch):
    """The save of the game a rewind or restart replaces fails, as on a full disk. Other saves still write."""
    write = emu.store.write_checkpoint

    def full(state, metadata, name=None, **kwargs):
        if name in (BEFORE_LOAD_CHECKPOINT, BEFORE_RESTART_CHECKPOINT):
            raise OSError(28, 'No space left on device')
        return write(state, metadata, name, **kwargs)
    monkeypatch.setattr(emu.store, 'write_checkpoint', full)


def test_a_restart_that_cannot_keep_the_old_game_first_does_not_start(emu, monkeypatch):
    """A restart drops every autosave, so without this save the old game is lost."""
    keeping_fails(emu, monkeypatch)
    emu._handle_command('restart', None)
    assert emu.fatal_error is None and emu.pb is emu.old_pb
    emu.old_pb.stop.assert_not_called()
    assert emu.store.get('policy_state') == OLD_GOAL and len(emu.store.autosaves()) == 2


def test_a_rewind_that_cannot_keep_the_present_first_does_not_load(emu, monkeypatch):
    """The undo of this rewind would load the older game an earlier rewind kept, not the present."""
    emu.store.write_checkpoint(b'past', {'index': 'past'}, 'chosen.state')
    emu.store.write_checkpoint(b'older', {'index': 'older'}, BEFORE_LOAD_CHECKPOINT)
    keeping_fails(emu, monkeypatch)
    emu._load_state_file = Mock()
    emu._handle_command('load_state', 'chosen.state')
    emu._load_state_file.assert_not_called()


def page_game(tmp_path, monkeypatch):
    """A Gen I game whose page runs each control on the calling thread."""
    monkeypatch.setattr(config, 'VIEWER_ONLY', False)
    emu = old_game(tmp_path, 1)
    emu.store.write_checkpoint(b'past', {'index': 'past', 'policy_state': {}, 'run_memory': {}}, 'chosen.state')
    emu.commands = queue.Queue()
    emu.call = lambda function, timeout=30: function()
    return emu


def test_a_rewind_the_game_refuses_is_not_reported_as_applied(tmp_path, monkeypatch):
    emu = page_game(tmp_path, monkeypatch)
    try:
        emu._load_state_file = Mock(side_effect=ValueError('Checkpoint was made by another cartridge'))
        with TestClient(create_app(emu, emu.store)) as client:
            reply = client.post('/api/control', json={'action': 'load_state', 'value': 'chosen.state'})
        assert reply.status_code == 200
        assert reply.json()['applied'] is False and 'did not rewind' in reply.json()['reason']
        assert 'cartridge' not in reply.json()['reason']
    finally:
        emu.store.close()


@pytest.mark.parametrize('barrier', [True, False], ids=['after a trade', 'no trade'])
def test_a_damaged_save_is_refused_before_the_rewind_starts(tmp_path, monkeypatch, barrier):
    """With a barrier set the route itself reads the damaged manifest. Without one the load is the first to read it."""
    emu = page_game(tmp_path, monkeypatch)
    try:
        if barrier:
            emu.store.set('trade_barrier', 't1')
        emu.store.state_path('chosen.state').write_bytes(b'other bytes')
        emu._load_state_file = Mock()
        with TestClient(create_app(emu, emu.store), raise_server_exceptions=False) as client:
            reply = client.post('/api/control', json={'action': 'load_state', 'value': 'chosen.state'})
        assert reply.status_code == 409 and 'damaged' in reply.json()['detail']
        emu._load_state_file.assert_not_called()
        assert stall_truth.rows(emu.store.db, 'restart') == []
    finally:
        emu.store.close()


def test_a_restart_retried_after_the_page_timed_out_runs_once(tmp_path, monkeypatch):
    """The page gives up after 20 s and the restart stays queued. A second restart would keep the brand-new game as the
    undo save, over the game the owner gave up."""
    emu = page_game(tmp_path, monkeypatch)
    try:
        queued = []

        def busy(function, timeout=30):
            queued.append(function)
            raise TimeoutError
        emu.call = busy
        with TestClient(create_app(emu, emu.store)) as client:
            for _ in range(2):
                assert client.post('/api/control', json={'action': 'restart'}).status_code == 503
        assert queued[0]() is None
        undo = emu.store.state_path(BEFORE_RESTART_CHECKPOINT).read_bytes()
        emu._state_bytes.return_value = b'new game'
        assert 'ran first' in queued[1]()
        assert emu.store.state_path(BEFORE_RESTART_CHECKPOINT).read_bytes() == undo
    finally:
        emu.store.close()


@pytest.mark.parametrize('action', ['restart', 'load_state'])
def test_the_page_hears_why_a_restart_or_rewind_did_not_run(tmp_path, monkeypatch, action):
    """The route is the same for both generations, and both share replace_game."""
    emu = page_game(tmp_path, monkeypatch)
    try:
        keeping_fails(emu, monkeypatch)
        emu._load_state_file = Mock()
        with TestClient(create_app(emu, emu.store)) as client:
            reply = client.post('/api/control', json={'action': action, 'value': 'chosen.state'})
        assert reply.status_code == 200
        assert reply.json()['applied'] is False and 'could not be saved' in reply.json()['reason']
        assert stall_truth.rows(emu.store.db, 'restart') == []
        emu._load_state_file.assert_not_called()
        assert emu.store.get('policy_state') == OLD_GOAL and len(emu.store.autosaves()) == 2
    finally:
        emu.store.close()
