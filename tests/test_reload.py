"""Both generations time autosaves, guards and reload targets by the emulator frame, never real time."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokesim import config
from pokesim.emulator import Emulator
from pokesim.runtime.reload import FRAMES_PER_SECOND, LOOKBACK_FRAMES, Cadence, reload_target, settled


def test_the_autosave_cadence_counts_game_frames_and_restarts_after_a_rewind():
    cadence = Cadence(3600, frame=1000)
    assert not cadence.due(4599)
    assert cadence.due(4600)
    assert not cadence.due(4601)
    # A reload rewinds the frame. The count starts again from there, not from the frame before it.
    assert not cadence.due(2000)
    assert not cadence.due(5599)
    assert cadence.due(5600)


def test_a_reload_goes_to_the_newest_settled_save_old_enough_in_game_time():
    meta = {'a': {'frame': 0}, 'b': {'frame': 5000}, 'c': {'frame': 9000, 'settled': False},
            'd': {'frame': 20000}, 'e': {}}
    saves = list(meta.items())
    # A save inside a menu is passed over while a settled one is old enough.
    assert reload_target(saves, 9000 + LOOKBACK_FRAMES + 1) == 'b'
    assert reload_target(saves, 20000 + LOOKBACK_FRAMES + 1) == 'd'
    # It is used when it is the only save old enough. A save with no frame is never picked by frame.
    assert reload_target(saves[2:], 9000 + LOOKBACK_FRAMES + 1) == 'c'
    # With nothing old enough the oldest save is the fallback.
    assert reload_target(saves, 1000) == 'a'
    assert reload_target([], 1000) is None


def damage(path, how):
    """Leaves the save at ``path`` as a kill between its two renames or a bad disk does."""
    if how == 'no manifest':
        path.with_suffix('.json').unlink()
    else:
        path.write_bytes(b'other bytes')


@pytest.mark.parametrize('how', ['no manifest', 'checksum'])
def test_a_reload_skips_a_damaged_save_and_logs_it_once(tmp_path, caplog, how):
    """A state left without its manifest raised out of every stuck reload, and 10 errors in a row stopped the
    adventure."""
    import logging
    from pokesim.runtime.emulator import LEAGUE_CHECKPOINT, EmulatorBase
    from pokesim.store import Store
    store = Store(tmp_path)
    try:
        emu = EmulatorBase.__new__(EmulatorBase)
        emu.store = store
        memory = {'policy_state': {}, 'run_memory': {}}
        good = store.write_checkpoint(b'old', {**memory, 'frame': 1000})
        bad = store.write_checkpoint(b'new', {**memory, 'frame': 2000})
        damage(bad, how)
        # A named save with no manifest is one from before manifests, so only its checksum can fail.
        damage(store.write_checkpoint(b'entry', {**memory, 'frame': 1500}, LEAGUE_CHECKPOINT), 'checksum')
        with caplog.at_level(logging.WARNING):
            for _ in range(2):
                all_saves, saves, target, entry = EmulatorBase._reload_saves(emu, 2000 + LOOKBACK_FRAMES + 1, True,
                                                                             'stuck')
                assert all_saves == saves == [good] and target == good and entry is None
        skipped = sorted(record.args[0] for record in caplog.records if 'damaged' in record.msg)
        assert skipped == sorted([bad.name, LEAGUE_CHECKPOINT])
    finally:
        store.close()


def test_a_reload_reads_each_manifest_once(tmp_path, monkeypatch):
    """The target was picked by reading every manifest a second time with no guard, so a save pruned between
    the two reads raised out of the reload, and each save was hashed twice."""
    from collections import Counter
    from pokesim.runtime.emulator import EmulatorBase
    from pokesim.store import Store
    store = Store(tmp_path)
    try:
        emu = EmulatorBase.__new__(EmulatorBase)
        emu.store = store
        good = store.write_checkpoint(b'old', {'policy_state': {}, 'run_memory': {}, 'frame': 1000})
        read, reads = store.checkpoint_metadata, Counter()

        def once(path):
            reads[path] += 1
            if reads[path] > 1:
                raise FileNotFoundError(path)
            return read(path)
        monkeypatch.setattr(store, 'checkpoint_metadata', once)
        all_saves, saves, target, entry = EmulatorBase._reload_saves(emu, 1000 + LOOKBACK_FRAMES + 1, False, 'stuck')
        assert target == good and reads[good] == 1
    finally:
        store.close()


@pytest.mark.parametrize('barrier', [True, False], ids=['after a trade', 'no trade'])
def test_every_save_damaged_after_a_trade_keeps_the_run_off_the_cartridge_save(tmp_path, barrier):
    """With a completed trade and every autosave damaged, both lists came back empty, so the run power-cycled onto
    the cartridge's own save, which can predate the trade."""
    from pokesim.runtime.emulator import EmulatorBase
    from pokesim.store import Store
    store = Store(tmp_path)
    try:
        emu = EmulatorBase.__new__(EmulatorBase)
        emu.store = store
        if barrier:
            store.set('trade_barrier', 't1')
        bad = store.write_checkpoint(b'new', {'policy_state': {}, 'run_memory': {}, 'frame': 2000, 'trade_id': 't1'})
        damage(bad, 'checksum')
        all_saves, saves, target, entry = EmulatorBase._reload_saves(emu, 2000 + LOOKBACK_FRAMES + 1, False, 'stuck')
        assert saves == [] and target is None and entry is None
        # Both generations keep playing when all_saves holds a save and saves none. With no trade or reward
        # the list is empty, and a game past its intro keeps playing too (the test below).
        assert all_saves == ([bad] if barrier else [])
    finally:
        store.close()


def test_a_save_inside_a_menu_is_not_settled():
    assert settled({'settled': True}) and not settled({'settled': False})
    assert not settled({'policy_state': {'menu': {'task': 'pc'}}})
    assert settled({}) and settled({'policy_state': {}})


def gen1_game(frame):
    return SimpleNamespace(frame=frame, last_reload_frame=-10 ** 9, stuck_frame=frame, invalid_frame=None,
                           battle_frame=frame, policy=SimpleNamespace(hopeless_battle=lambda snapshot: False),
                           snapshot=None, parked=None,
                           _unstick=Mock(), _check_stall=Mock())


def test_gen1_guards_wait_for_game_time_however_much_real_time_passes(monkeypatch):
    start = 10 ** 6
    game = gen1_game(start)
    # A day of real time on a paused game is neither stuck nor a battle that never ends.
    monkeypatch.setattr('pokesim.emulator.time.time', lambda: 10 ** 10)
    Emulator._check_guards(game)
    game._unstick.assert_not_called()
    # The battle limit is game seconds. The run kept moving in it, so only the battle guard fires.
    game.frame = game.stuck_frame = start + config.BATTLE_TIMEOUT_SECONDS * FRAMES_PER_SECOND + 1
    Emulator._check_guards(game)
    game._unstick.assert_called_once_with(start, 'battle never ended')


def test_gen1_stuck_guard_fires_on_the_same_frame_at_any_pace(monkeypatch):
    limit = config.STUCK_RELOAD_SECONDS * FRAMES_PER_SECOND
    for wall in (0, 10 ** 9):
        monkeypatch.setattr('pokesim.emulator.time.time', lambda: wall)
        game = gen1_game(5000)
        game.battle_frame = None
        game.frame = 5000 + limit
        Emulator._check_guards(game)
        game._unstick.assert_not_called()
        game.frame += 1
        Emulator._check_guards(game)
        game._unstick.assert_called_once_with(5000, 'stuck')


class Cartridge:
    """An emulator core that holds one state. A boot has blank battery RAM, so it holds a new game."""

    def __init__(self, state=b'new game'):
        self.state = state

    def save_state(self, file):
        file.write(self.state)

    def load_state(self, file):
        self.state = file.read()

    def stop(self, save):
        pass


def reloading(cls, store, snapshot):
    """A run of ``cls`` with a game in progress, as much of it as a reload reads."""
    from pokesim.play_clock import PlayClock
    from pokesim.runtime.supervision import Supervisor
    emu = cls.__new__(cls)
    emu.store, emu.snapshot, emu.rom_sha1 = store, snapshot, 'this cartridge'
    emu.pb, emu._boot = Cartridge(b'game in progress'), lambda **_: Cartridge()
    emu.frame, emu.reloads, emu.last_reload, emu.input_epoch, emu.adventure_seed = 10 ** 6, 0, 0, 0, 7
    emu.play_clock, emu.supervisor = PlayClock(), Supervisor()
    emu._tick = lambda frames: None
    return emu


def gen1_run(store, snapshot):
    emu = reloading(Emulator, store, snapshot)
    emu.policy = SimpleNamespace(on_restore=lambda: None)
    return emu, Emulator


def gen2_run(store, snapshot):
    from pokesim.gen2.emulator import Emulator as Gen2
    emu = reloading(Gen2, store, snapshot)
    emu.policy = SimpleNamespace(recoveries=4, menu=None, on_restore=lambda: None, collection={}, goal=None,
                                 decisions=0, in_league=lambda snapshot: False)
    emu.audio, emu.statistics = SimpleNamespace(clear=lambda: None), SimpleNamespace(previous=None)
    emu.options_written, emu.history = (True, True), {}
    emu._before_save = emu._reset_watch = lambda: None
    emu._sync_clock = lambda *args, **kwargs: None
    emu._event = lambda event, snapshot: None
    return emu, Gen2


@pytest.mark.parametrize('run', [gen1_run, gen2_run], ids=['gen1', 'gen2'])
@pytest.mark.parametrize('saves', [2, 0], ids=['every save refused', 'no save'])
def test_a_reload_that_restores_nothing_keeps_the_game_in_progress(tmp_path, caplog, run, saves):
    """A power-cycle boots blank battery RAM in both generations, so it starts a new game. A reload whose every
    save was refused, or a run with no save yet (the first minutes after an owner restart, or every save damaged
    with no trade), booted one over the game in progress. Gen I raised out of the reload after the boot, and the
    loop played on in the new game."""
    import logging
    from pokesim.store import Store
    store = Store(tmp_path)
    try:
        for frame in range(saves):
            store.write_checkpoint(b'another game', {'policy_state': {}, 'run_memory': {}, 'frame': frame * 1000,
                                                     'rom_sha1': 'another cartridge'})
        emu, cls = run(store, SimpleNamespace(map=1, map_name='Route 1', valid=True, started=True, in_battle=0))
        with caplog.at_level(logging.ERROR):
            cls._unstick(emu, emu.frame, 'stuck')
        assert emu.pb.state == b'game in progress'
        assert [record.levelno for record in caplog.records if 'playing on from here' in record.getMessage()] == [
            logging.ERROR]
    finally:
        store.close()


@pytest.mark.parametrize('run', [gen1_run, gen2_run], ids=['gen1', 'gen2'])
def test_a_game_still_in_its_intro_power_cycles_with_no_save(tmp_path, run):
    from pokesim.store import Store
    store = Store(tmp_path)
    try:
        emu, cls = run(store, SimpleNamespace(map=0, map_name='Starting adventure', valid=True, started=False,
                                              in_battle=0))
        cls._unstick(emu, emu.frame, 'stuck')
        assert emu.pb.state == b'new game'
    finally:
        store.close()
