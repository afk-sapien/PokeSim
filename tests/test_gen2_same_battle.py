"""A battle the run is still in after a reload or a hold keeps its start, and a reload never lands in it for good."""
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokesim import config
from pokesim.play_clock import PlayClock
from pokesim.runtime.reload import FRAMES_PER_SECOND
from pokesim.runtime.supervision import HOLD, MAX_RELOADS, NEVER_ENDED, RELOAD, Rung, Supervisor
from tests.game_data import gen2_game

LIMIT = config.BATTLE_TIMEOUT_SECONDS * FRAMES_PER_SECOND
START = 2_034_258_000
TACKLE = 33


@pytest.fixture(scope='module', params=['gold', 'crystal'])
def real_data(request):
    return gen2_game(request.param)


def wild(real_data, **extra):
    """A level 16 Magnemite on Route 39."""
    return SimpleNamespace(**{
        'map': real_data.map_ids['ROUTE_39'], 'map_name': 'Route 39', 'x': 5, 'y': 22, 'valid': True, 'started': True,
        'in_battle': 1, 'trainer_class': 0, 'enemy_species': 81, 'enemy_level': 16, 'badges': 16, 'hall_of_fame_count': 1,
        'party': (SimpleNamespace(level=100, egg=False, hp=243, moves=(TACKLE,)),), 'pockets': {'balls': [(2, 43)]},
        'event': lambda name: True, 'frame': 1000, **extra})


class Saves:
    """``frames`` are the autosaves' frames, oldest first. ``before`` is the frame of the save from before a stall."""

    def __init__(self, frames, before=None):
        self.paths = [Path(f'auto-v1-{n}.state') for n in range(len(frames))]
        self.meta = {path: {'frame': frame, 'settled': True} for path, frame in zip(self.paths, frames)}
        self.stall = Path('before-stall.state')
        if before is not None:
            self.meta[self.stall] = {'frame': before, 'settled': True}

    def autosaves(self):
        return list(self.paths)

    def state_path(self, name):
        return self.stall if name == 'before-stall.state' and self.stall in self.meta else None

    def checkpoint_metadata(self, path):
        return self.meta[path]


def emulator(real_data, store, supervisor, frame, battle):
    """A load moves only the frame to the save's. The test reads the game the save holds."""
    from pokesim.gen2.emulator import Emulator
    from pokesim.gen2.policy import Policy
    emu = SimpleNamespace(
        supervisor=supervisor, snapshot=battle, store=store, frame=frame, reloads=0, last_reload=0,
        play_clock=PlayClock(), adventure_seed=7, policy=Policy(real_data), battle_frame=None, battle_opponents=None,
        throws=None, explored=set(), loaded=[], _behind_barrier=lambda metadata: False, _tick=lambda frames: None,
        _event=lambda event, snapshot: None, _state_bytes=lambda: b'', _clock_reading=lambda: None)

    def load(path):
        emu.loaded.append(path.name)
        emu.frame = store.meta[path]['frame']
    emu._load_state_file = load
    emu._reset_watch = lambda: Emulator._reset_watch(emu)
    return emu


def read(emu, snapshot):
    from pokesim.gen2.emulator import Emulator
    emu.snapshot = snapshot
    Emulator._time_battle(emu, snapshot)


def test_a_reload_that_lands_in_the_same_battle_keeps_its_start(real_data):
    from pokesim.gen2.emulator import Emulator
    battle = wild(real_data)
    # Every kept save is part way through the battle.
    store = Saves([START + 5_000])
    emu = emulator(real_data, store, Supervisor(), START, battle)
    read(emu, battle)
    assert emu.battle_frame == START
    emu.frame = START + LIMIT + 1
    Emulator._unstick(emu, emu.battle_frame, NEVER_ENDED)
    assert emu.loaded == ['auto-v1-0.state'] and emu.frame == START + 5_000
    read(emu, battle)
    assert emu.battle_frame == START
    # The autosave hold counts from the start, so no save taken in the battle pushes out the ones before it.
    emu.frame = START + config.BATTLE_TIMEOUT_SECONDS * 20 + 1
    assert emu.frame - emu.battle_frame > config.BATTLE_TIMEOUT_SECONDS * 20


def test_a_reload_that_leaves_the_battle_starts_the_next_battle_afresh(real_data):
    from pokesim.gen2.emulator import Emulator
    battle = wild(real_data)
    store = Saves([START - 40_000, START + 5_000])
    emu = emulator(real_data, store, Supervisor(), START, battle)
    read(emu, battle)
    emu.frame = START + LIMIT + 1
    Emulator._unstick(emu, emu.battle_frame, NEVER_ENDED)
    assert emu.loaded == ['auto-v1-0.state']
    read(emu, wild(real_data, in_battle=0))
    assert emu.battle_frame is None
    emu.frame = START - 30_000
    read(emu, battle)
    assert emu.battle_frame == START - 30_000


def guarded(emu):
    """No guard but the battle clock trips."""
    emu.policy = SimpleNamespace(take_failure=lambda: None, idle=lambda snapshot: False,
                                 waiting=lambda snapshot: False, hopeless_battle=lambda snapshot: False)
    emu.paused = emu.manual_mode = emu.waiting = False
    emu.preparation = emu.invalid_frame = None
    emu.failure_streak = emu.progress_exempt = 0
    emu.last_reload_frame = -10 ** 9
    emu.stall = SimpleNamespace(frame=None)
    emu._unstick = Mock()
    emu._check_stall = lambda: None
    emu.store.read = lambda key: None


def guard(emu, frame, snapshot):
    from pokesim.gen2.emulator import Emulator
    emu.frame = emu.stuck_frame = emu.progress_frame = emu.screen_frame = frame
    read(emu, snapshot)
    Emulator._check_guards(emu)


def test_a_hold_keeps_the_battle_start_and_waits_a_full_timeout(real_data):
    from pokesim.gen2.emulator import Emulator
    battle = wild(real_data)
    emu = emulator(real_data, Saves([]), Supervisor(), START, battle)
    guarded(emu)
    guard(emu, START, battle)
    held = START + LIMIT + 1
    guard(emu, held, battle)
    emu._unstick.assert_called_once_with(START, NEVER_ENDED)
    # What the HOLD branch of _unstick does.
    emu.frame = held
    Emulator._reset_watch(emu)
    emu._unstick.reset_mock()
    guard(emu, held + 3_600, battle)
    assert emu.battle_frame == START
    guard(emu, held + LIMIT - 10, battle)
    emu._unstick.assert_not_called()
    guard(emu, held + LIMIT + 1, battle)
    emu._unstick.assert_called_once_with(START, NEVER_ENDED)


def reloading(reloads):
    """A ladder that reloads at every stall."""
    return SimpleNamespace(lost=lambda *args: None, loaded=lambda *args: None, reloaded=lambda *args: 0,
                           climb=lambda *args, **kwargs: Rung(RELOAD, reloads.append(1) or len(reloads)))


def land(emu, real_data, frame):
    """A stall at ``frame``, its reload and the next read. Only the save from before the stall is outside the battle."""
    from pokesim.gen2.emulator import Emulator
    emu.frame = frame
    Emulator._unstick(emu, emu.battle_frame, NEVER_ENDED)
    outside = emu.loaded and emu.loaded[-1] == 'before-stall.state'
    read(emu, wild(real_data, in_battle=0) if outside else wild(real_data))


def test_after_two_reloads_into_the_same_battle_the_next_goes_to_the_newest_save_before_it(real_data):
    battle = wild(real_data)
    store = Saves([START + 5_000, START + 9_000], before=START - 4_000)
    emu = emulator(real_data, store, reloading([]), START, battle)
    read(emu, battle)
    land(emu, real_data, START + LIMIT + 1)
    land(emu, real_data, START + LIMIT + 1)
    assert emu.loaded == ['auto-v1-0.state', 'auto-v1-0.state'] and emu.battle_frame == START
    land(emu, real_data, START + LIMIT + 1)
    assert emu.loaded[-1] == 'before-stall.state' and emu.battle_frame is None


def test_a_save_before_the_battle_older_than_a_reload_reaches_is_not_loaded_and_help_names_the_battle(real_data, caplog):
    from pokesim.runtime.same_battle import of, reach
    battle = wild(real_data)
    store = Saves([START + 5_000, START + 9_000], before=START - reach() - 1)
    emu = emulator(real_data, store, reloading([]), START, battle)
    read(emu, battle)
    land(emu, real_data, START + LIMIT + 1)
    land(emu, real_data, START + LIMIT + 1)
    caplog.set_level(logging.ERROR, logger='pokesim.runtime.same_battle')
    land(emu, real_data, START + LIMIT + 1)
    assert emu.loaded == ['auto-v1-0.state'] * 2 and emu.battle_frame == START
    reason = of(emu).refused
    assert reason == ('The run is stuck in a wild battle at Route 39 that it cannot finish. The last save from before '
                      'the battle is too old to go back to, so the run keeps trying to leave the battle by itself.')
    request = Supervisor().help_request(None, 0, battle=reason)
    assert request['reason'] == reason
    land(emu, real_data, START + 2 * LIMIT + 2)
    assert emu.loaded == ['auto-v1-0.state'] * 2 and of(emu).refused == reason
    logged = [record.getMessage() for record in caplog.records if record.getMessage().startswith(reason)]
    assert len(logged) == 1 and '2 reloads landed back in it' in logged[0] and f'reach {reach()} frames' in logged[0]
    read(emu, wild(real_data, in_battle=0))
    assert of(emu).refused is None


def test_a_loop_still_asks_first_and_a_held_run_asks_nothing():
    supervisor = Supervisor()
    assert supervisor.help_request(None, 0, battle='In a battle.', loop='The same Pokémon.')['reason'].startswith(
        'The run is caught in a loop')
    assert supervisor.help_request(None, 0, battle='In a battle.', held=True) is None
    assert supervisor.help_request(None, 0, battle=None) is None
    supervisor.reloads = MAX_RELOADS
    assert supervisor.help_request(None, 0, battle='In a battle.')['reason'] == 'In a battle.'


def test_the_hold_rung_still_leaves_the_game_as_it_is(real_data):
    from pokesim.gen2.emulator import Emulator
    battle = wild(real_data)
    emu = emulator(real_data, Saves([START + 5_000]), SimpleNamespace(
        lost=lambda *args: None, climb=lambda *args, **kwargs: Rung(HOLD, MAX_RELOADS)), START, battle)
    read(emu, battle)
    emu.frame = START + LIMIT + 1
    Emulator._unstick(emu, emu.battle_frame, NEVER_ENDED)
    read(emu, battle)
    assert emu.loaded == [] and emu.battle_frame == START
