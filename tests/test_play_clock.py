import json
from unittest.mock import Mock

from pokesim.emulator import Emulator
from pokesim.play_clock import PlayClock
from pokesim.store import Store
from test_events import snap


def test_clock_passes_cartridge_limit_and_survives_serialization():
    clock = PlayClock()
    clock.seed(254 * 3600)
    clock.advance(3 * 3600 * 60 + 59)
    restored = PlayClock(json.loads(json.dumps(clock.state_dict())))
    assert restored.status() == {'seconds': 257 * 3600, 'display': '257:00:00',
                                 'lower_bound': False, 'source': 'app'}
    restored.advance(1)
    assert restored.status()['display'] == '257:00:01'


def test_migration_marks_previously_capped_time_as_a_lower_bound():
    clock = PlayClock()
    clock.seed(255 * 3600)
    clock.advance(3600 * 60)
    clock.seed(255 * 3600)
    assert clock.status()['display'] == '256:00:00'
    assert clock.status()['lower_bound']


def test_unstarted_clock_does_not_count_boot_or_menu_frames():
    clock = PlayClock()
    clock.advance(600)
    assert clock.status()['seconds'] == 0
    clock.seed(0)
    clock.advance(60)
    assert clock.status()['seconds'] == 1


def test_loading_older_checkpoints_never_rewinds_played_time():
    clock = PlayClock()
    clock.seed(100)
    checkpoint = clock.state_dict()
    clock.advance(600)
    clock.restore(checkpoint)
    assert clock.status()['seconds'] == 110
    recovered = PlayClock()
    recovered.restore(clock.state_dict())
    assert recovered.status() == clock.status()


def test_a_rewind_keeps_the_live_exempt_count_so_no_saved_count_hides_quiet():
    """The exempt frames are the ones a healthy hunt spent on this timeline. A rewind to a save from before
    an owner restart took the old game's count by max, so up to that much quiet after it counted as none.
    A restore keeps the live count, which on the same game is never below a save's."""
    from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE, StallWatch
    clock = PlayClock()
    clock.seed(0)
    clock.advance(200 * MINUTE)
    stall = StallWatch(exempt=lambda: clock.exempt)
    stall.progress(195 * MINUTE, 0.0)
    clock.restore({'frames': 180 * MINUTE, 'initialized': True, 'exempt': 100 * MINUTE})
    assert clock.frames == 200 * MINUTE and clock.exempt == 0
    clock.advance(60 * MINUTE)
    assert stall.game_minutes(clock.frames) == 65 and stall.alerting(clock.frames)
    # A reload of the same game keeps the live count, which only grows.
    clock.exempt = 40 * MINUTE
    clock.restore({'frames': 220 * MINUTE, 'initialized': True, 'exempt': 30 * MINUTE})
    assert clock.exempt == 40 * MINUTE


def test_emulator_ticks_count_simulated_frames_including_manual_play():
    emu = Emulator.__new__(Emulator)
    from pokesim.audio import AudioFeed
    emu.audio = AudioFeed()
    emu._audio_enabled = False
    emu.play_clock = PlayClock()
    emu.play_clock.seed(0)
    emu.frame = 0
    emu.executed_frames = 0
    emu.stopping = False
    emu.pb = Mock()
    emu._publish_frame = Mock()
    emu._observe = Mock()
    emu._pace = Mock()
    for speed, manual in [(1, False), (16, False), (0, False), (1, True)]:
        emu.speed, emu.manual_mode = speed, manual
        emu._tick(60)
    assert emu.play_clock.status()['seconds'] == 4
    emu.stopping = True
    emu._tick(60)
    assert emu.play_clock.status()['seconds'] == 4


def test_autosave_persists_clock_in_store_and_checkpoint(tmp_path):
    from pokesim.legendary import LegendaryRecovery
    store = Store(tmp_path)
    emu = Emulator.__new__(Emulator)
    emu.store = store
    emu.snapshot = snap()
    from pokesim.audio import AudioFeed
    emu.audio = AudioFeed()
    emu._audio_enabled = False
    emu.play_clock = PlayClock()
    emu.play_clock.seed(256 * 3600)
    emu.policy = Mock()
    emu.policy.state_dict.return_value = {}
    emu.mem = Mock()
    emu.mem.to_dict.return_value = {}
    emu.rom_sha1 = 'test-rom'
    emu.pb = Mock(rom_sha256='booted-bytes')
    emu.frame = 0
    emu.executed_frames = 0
    emu.legendary_recovery = LegendaryRecovery({'pending': {'150': 1234}, 'attempts': {'150': 1}})
    emu._state_bytes = lambda: b'save'
    emu._autosave()
    assert store.checkpoint_metadata(store.latest_state())['rom_sha256'] == 'booted-bytes'
    assert store.checkpoint_metadata(store.latest_state())['play_clock'] == emu.play_clock.state_dict()
    assert store.checkpoint_metadata(store.latest_state())['legendary_recovery'] == emu.legendary_recovery.state_dict()
    store.close()
    reopened = Store(tmp_path)
    assert PlayClock(reopened.get('play_clock')).status() == emu.play_clock.status()
    reopened.close()


def test_restart_resets_clock_for_a_new_adventure(tmp_path):
    emu = Emulator.__new__(Emulator)
    emu.store = Store(tmp_path)
    emu.pb = Mock()
    emu.policy = Mock()
    emu._boot = Mock()
    emu.input_epoch = 0
    from pokesim.audio import AudioFeed
    emu.audio = AudioFeed()
    emu._audio_enabled = False
    emu.play_clock = PlayClock()
    emu.play_clock.seed(900000)
    # A restart keeps the old game first, and without that save it does not run.
    emu._state_bytes = Mock(return_value=b'now')
    emu._manifest = Mock(return_value={'policy_state': {}, 'run_memory': {}})
    emu._handle_command('restart', None)
    assert emu.play_clock.status()['seconds'] == 0
    assert not emu.play_clock.initialized
    assert emu.snapshot is None
    assert emu.store.get('play_clock')['frames'] == 0
    emu.store.close()


def test_checkpoint_reload_preserves_announced_playtime(tmp_path, monkeypatch):
    from importlib.metadata import version
    from pokesim import config
    from pokesim.events import RunMemory
    emu = Emulator.__new__(Emulator)
    emu.store = Store(tmp_path)
    emu.mem = RunMemory(playtime_milestones={250})
    emu.store.set('playtime-milestones-v1', [240])
    emu.pb = Mock()
    emu.policy = Mock()
    emu.rom_sha1 = 'rom'
    emu.input_epoch = 0
    emu.frame = 0
    emu.executed_frames = 0
    from pokesim.audio import AudioFeed
    emu.audio = AudioFeed()
    emu._audio_enabled = False
    emu.play_clock = PlayClock()
    path = emu.store.write_checkpoint(b'save', {'rom_sha1': 'rom', 'pyboy_version': '2.7.0',
        'policy': config.POLICY, 'policy_state': {}, 'run_memory': RunMemory().to_dict()})
    monkeypatch.setattr('pokesim.emulator.read_snapshot', lambda memory, frame: snap())
    emu._load_state_file(path)
    assert emu.mem.playtime_milestones == {240, 250}
    # The reload reads the manifest and the announced hours, and writes no kv copy of the run memory.
    assert emu.store.get('run_memory') is None
    emu.store.close()
