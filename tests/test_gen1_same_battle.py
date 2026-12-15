"""Red, Blue and Yellow: a battle the run is still in after a reload or a hold keeps its start, and a reload never
lands in it for good (runtime/same_battle.py, shared with Gold, Silver and Crystal).

Red's reset of the stuck clocks (Emulator._reset_watch) cleared the battle's start on every reload and hold, as
Gold's did when a Gold run reloaded one wild battle 147 times.
"""
from dataclasses import replace
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from pokesim import config
from pokesim.emulator import MAPS, Emulator
from pokesim.events import RunMemory
from pokesim.play_clock import PlayClock
from pokesim.runtime.reload import FRAMES_PER_SECOND
from pokesim.runtime.same_battle import of, reach
from pokesim.runtime.supervision import MAX_RELOADS, NEVER_ENDED, RELOAD, Rung, Supervisor
from test_events import snap

LIMIT = config.BATTLE_TIMEOUT_SECONDS * FRAMES_PER_SECOND
START = 2_034_258_000


def wild(**extra):
    """A wild battle on Route 1."""
    return snap(**{'frame': START, 'map': MAPS['ROUTE_1'], 'in_battle': 1, 'enemy_species': 0x24, 'enemy_level': 3,
                   **extra})


def trainer(**extra):
    """A trainer battle on Route 3."""
    return snap(**{'frame': START, 'map': MAPS['ROUTE_3'], 'in_battle': 2, 'opponent': 200 + 7, 'enemy_species': 14,
                   **extra})


class Saves:
    """A store whose autosaves, oldest first, carry ``frames``, and whose save from before a stall carries ``before``."""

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

    def get(self, key):
        return None


def emulator(store, supervisor, frame, battle):
    """A Red emulator in ``battle`` at ``frame``, whose loads move the frame to the save's."""
    emu = SimpleNamespace(
        supervisor=supervisor, snapshot=battle, store=store, frame=frame, reloads=0, input_epoch=0, loop_guard=None,
        play_clock=PlayClock(), adventure_seed=7, mem=RunMemory(), policy=SimpleNamespace(on_restore=lambda: None),
        battle_frame=None, throws=None, loaded=[], paused=False, manual_mode=False,
        _behind_barrier=lambda metadata: False, _tick=lambda frames: None, _state_bytes=lambda: b'',
        _handle_events=lambda events, snapshot: None)

    def restore(candidates):
        emu.loaded.append(candidates[0].name)
        emu.frame = store.meta[candidates[0]]['frame']
        return candidates[0]
    emu._restore_first_valid = restore
    return emu


def read(emu, snapshot):
    """The first read of the game after a step: what _observe_snapshot hands the battle clock."""
    emu.snapshot = snapshot
    Emulator._time_battle(emu, snapshot)


def reloading(reloads):
    """A ladder that reloads at every stall, as its hold's retry does once a game hour."""
    return SimpleNamespace(lost=lambda *args: None, loaded=lambda *args: None, reloaded=lambda *args: 0,
                           climb=lambda *args, **kwargs: Rung(RELOAD, reloads.append(1) or len(reloads)))


def land(emu, frame, battle):
    """A stall in ``battle`` at ``frame`` and its reload, then the first read of the game the reload left: the
    battle again, but outside it after a load of the save from before the stall."""
    emu.frame = frame
    Emulator._unstick(emu, emu.battle_frame, NEVER_ENDED)
    outside = emu.loaded and emu.loaded[-1] == 'before-stall.state'
    read(emu, replace(battle, in_battle=0) if outside else battle)


def test_a_reload_that_lands_in_the_same_battle_keeps_its_start():
    battle = wild()
    emu = emulator(Saves([START + 5_000]), Supervisor(), START, battle)
    read(emu, battle)
    assert emu.battle_frame == START
    emu.frame = START + LIMIT + 1
    Emulator._unstick(emu, emu.battle_frame, NEVER_ENDED)
    assert emu.loaded == ['auto-v1-0.state'] and emu.frame == START + 5_000
    read(emu, battle)
    # The battle began at START on the timeline the save holds, so the clock counts from there, not from the load.
    assert emu.battle_frame == START


def test_a_reload_that_leaves_the_battle_starts_the_next_battle_afresh():
    battle = wild()
    emu = emulator(Saves([START - 40_000, START + 5_000]), Supervisor(), START, battle)
    read(emu, battle)
    emu.frame = START + LIMIT + 1
    Emulator._unstick(emu, emu.battle_frame, NEVER_ENDED)
    assert emu.loaded == ['auto-v1-0.state']
    read(emu, wild(in_battle=0))
    assert emu.battle_frame is None
    # A later battle with the same foe on the same map is a new battle with its own start.
    emu.frame = START - 30_000
    read(emu, battle)
    assert emu.battle_frame == START - 30_000


def guarded(emu):
    """What _check_guards reads besides the battle clock, none of which trips."""
    emu.policy = SimpleNamespace(hopeless_battle=lambda snapshot: False)
    emu.invalid_frame = emu.parked = None
    emu.last_reload_frame = -10 ** 9
    emu._unstick = Mock()
    emu._check_stall = lambda: None


def guard(emu, frame, snapshot):
    emu.frame = emu.stuck_frame = frame
    read(emu, snapshot)
    Emulator._check_guards(emu)


def test_a_hold_keeps_the_battle_start_and_waits_a_full_timeout():
    battle = wild()
    emu = emulator(Saves([]), Supervisor(), START, battle)
    guarded(emu)
    guard(emu, START, battle)
    held = START + LIMIT + 1
    guard(emu, held, battle)
    emu._unstick.assert_called_once_with(START, NEVER_ENDED)
    # The hold leaves the game as it is and restarts the stuck clocks (the HOLD branch of _unstick).
    emu.frame = held
    Emulator._reset_watch(emu)
    emu.last_reload_frame = -10 ** 9
    emu._unstick.reset_mock()
    guard(emu, held + 3_600, battle)
    assert emu.battle_frame == START
    # The timeout counts from the hold, as it counts from a ball thrown (runtime/battle_clock.py).
    guard(emu, held + LIMIT - 10, battle)
    emu._unstick.assert_not_called()
    # Its reload still goes back before the battle.
    guard(emu, held + LIMIT + 1, battle)
    emu._unstick.assert_called_once_with(START, NEVER_ENDED)


def test_after_two_reloads_into_the_same_battle_the_next_goes_to_the_newest_save_before_it():
    battle = wild()
    # Every autosave is in the battle. The save kept from before the stall is the newest from before it.
    emu = emulator(Saves([START + 5_000, START + 9_000], before=START - 4_000), reloading([]), START, battle)
    read(emu, battle)
    land(emu, START + LIMIT + 1, battle)
    land(emu, START + LIMIT + 1, battle)
    assert emu.loaded == ['auto-v1-0.state', 'auto-v1-0.state'] and emu.battle_frame == START
    land(emu, START + LIMIT + 1, battle)
    assert emu.loaded[-1] == 'before-stall.state' and emu.battle_frame is None


def test_a_save_before_the_battle_older_than_a_reload_reaches_is_not_loaded_and_help_names_the_battle(caplog):
    battle = wild()
    store = Saves([START + 5_000, START + 9_000], before=START - reach() - 1)
    emu = emulator(store, reloading([]), START, battle)
    read(emu, battle)
    land(emu, START + LIMIT + 1, battle)
    land(emu, START + LIMIT + 1, battle)
    caplog.set_level(logging.ERROR, logger='pokesim.runtime.same_battle')
    land(emu, START + LIMIT + 1, battle)
    # Nothing loads: the run stays in the battle, whose backstop keeps cycling, and asks for help naming it.
    assert emu.loaded == ['auto-v1-0.state'] * 2 and emu.battle_frame == START
    reason = of(emu).refused
    assert reason == (f'The run is stuck in a wild battle at {battle.map_name} that it cannot finish. The last save '
                      'from before the battle is too old to go back to, so the run keeps trying to leave the battle '
                      'by itself.')
    emu.supervisor = Supervisor()
    assert Emulator.help_request(emu, {'action': ''})['reason'] == reason
    land_again = START + 2 * LIMIT + 2
    emu.supervisor = reloading([])
    land(emu, land_again, battle)
    assert emu.loaded == ['auto-v1-0.state'] * 2 and of(emu).refused == reason
    # The counts stay in the log line, said once.
    logged = [record.getMessage() for record in caplog.records if record.getMessage().startswith(reason)]
    assert len(logged) == 1 and '2 reloads landed back in it' in logged[0] and f'reach {reach()} frames' in logged[0]
    # The battle ending clears it.
    read(emu, wild(in_battle=0))
    assert of(emu).refused is None


def test_a_trainer_battle_with_no_save_before_it_says_so():
    battle = trainer()
    emu = emulator(Saves([START + 5_000]), reloading([]), START, battle)
    read(emu, battle)
    for _ in range(3):
        land(emu, START + LIMIT + 1, battle)
    assert emu.loaded == ['auto-v1-0.state'] * 2
    assert of(emu).refused == (f'The run is stuck in a trainer battle at {battle.map_name} that it cannot finish. '
                               'There is no save from before the battle to go back to, so the run keeps trying to '
                               'leave the battle by itself.')


def test_the_hold_rung_still_leaves_the_game_as_it_is():
    from pokesim.runtime.supervision import HOLD
    battle = wild()
    emu = emulator(Saves([START + 5_000]), SimpleNamespace(
        lost=lambda *args: None, climb=lambda *args, **kwargs: Rung(HOLD, MAX_RELOADS)), START, battle)
    read(emu, battle)
    emu.frame = START + LIMIT + 1
    Emulator._unstick(emu, emu.battle_frame, NEVER_ENDED)
    read(emu, battle)
    assert emu.loaded == [] and emu.battle_frame == START
