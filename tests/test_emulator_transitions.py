"""Restart, restore, and resume preserve different durable state intentionally."""
import queue
from unittest.mock import Mock

import pytest

from pokesim.emulator import Emulator
from pokesim.events import RunMemory
from pokesim.play_clock import PlayClock
from pokesim.store import Store
from test_events import snap


@pytest.fixture
def emu(tmp_path):
    value = Emulator.__new__(Emulator)
    value.store = Store(tmp_path)
    value.pb = Mock()
    value._boot = Mock(return_value=Mock())
    value.policy = Mock()
    value.mem = RunMemory()
    value.play_clock = PlayClock()
    value.frame = 900
    value.input_epoch = 7
    value.speed = 4
    value.paused = value.manual_mode = True
    value.battle_frame = value.invalid_frame = 1
    value.last_pos = (1, 2, 3)
    value.manual = queue.Queue()
    value.manual.put('old input')
    value.pending = ['pending event']
    value.snapshot = value.prev_snapshot = snap(frame=900)
    yield value
    value.store.close()


def test_resume_discards_input_but_preserves_game_and_event_observations(emu):
    memory, clock, previous = emu.mem, emu.play_clock, emu.prev_snapshot
    emu._handle_command('resume', None)
    assert emu.frame == 900 and emu.speed == 4
    assert emu.mem is memory and emu.play_clock is clock
    assert emu.prev_snapshot is previous and emu.pending == ['pending event']
    assert emu.manual.empty() and emu.input_epoch == 8
    assert emu.battle_frame is None and emu.invalid_frame is None
    # The guard clocks restart from the frame the game is on.
    assert emu.stuck_frame == emu.last_reload_frame == 900
    assert not emu.paused and not emu.manual_mode


def test_restore_discards_stale_observations_and_timers_without_changing_controls(emu, monkeypatch):
    path = emu.store.states / 'legacy.state'
    path.write_bytes(b'checkpoint')
    current = snap(frame=900)
    monkeypatch.setattr('pokesim.emulator.read_snapshot', lambda *args: current)
    emu._load_state_file(path)
    assert emu.snapshot is current and emu.prev_snapshot is None and emu.pending == []
    assert emu.battle_frame is None and emu.invalid_frame is None and emu.last_pos is None
    assert emu.manual.empty() and emu.input_epoch == 8
    assert emu.paused and emu.manual_mode and emu.speed == 4


def test_restart_resets_the_adventure_and_input_but_keeps_event_history(emu):
    from pokesim.events import Event
    eid = emu.store.add_event(Event('catch', 'Kept in journal'), snap(), None, None)
    emu.store.set('trade_barrier', '123')
    emu.store.set('trade_offer:partner', {'state': 'locked'})
    emu.store.set('policy_state', {'old': True})
    path = emu.store.states / 'auto-old.state'
    path.write_bytes(b'old')
    # A restart keeps the old game first, and without that save it does not run.
    emu._state_bytes = Mock(return_value=b'now')
    emu._manifest = Mock(return_value={'policy_state': {}, 'run_memory': {}})
    emu._handle_command('restart', None)
    assert emu.frame == 0 and emu.snapshot is None and emu.prev_snapshot is None
    assert emu.pending == [] and emu.manual.empty() and emu.input_epoch == 8
    assert emu.battle_frame is None and emu.invalid_frame is None
    assert not emu.paused and not emu.manual_mode and emu.speed == 4
    assert emu.store.get('trade_barrier') == '123'
    assert emu.store.trade_preferences() == {} and emu.store.get('policy_state') is None
    assert emu.store.event(eid)['title'] == 'Kept in journal'
    assert not path.exists()
    emu.policy.reset.assert_called_once()


@pytest.mark.parametrize('command,kept', [('load_state', 'before-load.state'), ('restart', 'before-restart.state')])
def test_a_rewind_or_restart_first_keeps_the_game_it_replaces(emu, monkeypatch, command, kept):
    (emu.store.states / 'chosen.state').write_bytes(b'chosen')
    monkeypatch.setattr(emu, '_state_bytes', lambda: b'before', raising=False)
    monkeypatch.setattr(emu, '_manifest', lambda: {'frame': 900}, raising=False)
    monkeypatch.setattr(emu, '_load_state_file', Mock(), raising=False)
    emu._handle_command(command, 'chosen.state')
    assert (emu.store.states / kept).read_bytes() == b'before'
    # It is a named checkpoint, so the next start does not resume it as the newest autosave.
    assert not list(emu.store.states.glob('auto-*.state'))


@pytest.mark.parametrize('chosen', ['before-load.state', 'before-restart.state'])
def test_undoing_a_rewind_or_restart_loads_the_game_from_before_it(emu, monkeypatch, chosen):
    """Loading before-load.state first wrote the present over it, so the undo reloaded the present."""
    (emu.store.states / chosen).write_bytes(b'past')
    monkeypatch.setattr(emu, '_state_bytes', lambda: b'present', raising=False)
    monkeypatch.setattr(emu, '_manifest', lambda: {'frame': 900}, raising=False)
    loaded = []
    monkeypatch.setattr(emu, '_load_state_file', lambda path: loaded.append(path.read_bytes()), raising=False)
    emu._handle_command('load_state', chosen)
    assert loaded == [b'past']
    # The undo can be undone in turn, and the copy it held on to is gone.
    assert (emu.store.states / 'before-load.state').read_bytes() == b'present'
    assert {path.name for path in emu.store.states.iterdir()} == {chosen, 'before-load.state', 'before-load.json'}


def test_taking_control_drops_queued_presses(emu):
    emu.manual_mode = emu.paused = False
    emu._handle_command('take_control', None)
    assert emu.manual_mode and emu.manual.empty() and emu.input_epoch == 8


@pytest.mark.parametrize('command', ['restart', 'resume', 'load_state', 'take_control'])
def test_trade_hold_blocks_game_transitions_at_execution_time(emu, command):
    emu.store.set('trade_hold', {'id': '123'})
    emu._handle_command(command, 'missing.state')
    assert emu.frame == 900 and emu.input_epoch == 7
    emu.pb.stop.assert_not_called()
    emu.policy.on_restore.assert_not_called()
