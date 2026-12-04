"""A boss fight is one loss, counted when it ends, however often the ladder holds during it.

Both workers counted a loss before the ladder chose its rung. A hold loads nothing, so the fight went
on, the next reading in the boss's room opened the attempt again, and six holds in one fight against
Chuck wrote six losses without a single load. A loss is counted when the attempt ends: at its blackout,
or when the run loads a save or power-cycles out of it.
"""
from types import SimpleNamespace

from pokesim.emulator import Emulator
from pokesim.gen2.emulator import Emulator as Gen2Emulator
from pokesim.play_clock import PlayClock
from pokesim.runtime.supervision import MAX_RELOADS, Supervisor
from pokesim.stalls import StallWatch
from pokesim.store import Store
from pokesim.strategy_data import MAPS
from test_chuck_stall import CITY, GYM, crystal, observe

HOLDS = 6
NEVER_ENDED = 'battle never ended'


def losses(store):
    return store.db.execute("SELECT COUNT(*) FROM progress_events WHERE kind = 'loss'").fetchone()[0]


def red(tmp_path, project=None):
    """A Red run fighting in Agatha's room with every reload spent. With no project there is nothing to
    give up, so the ladder holds."""
    store = Store(tmp_path / 'adventure')
    collection = SimpleNamespace(project=project, abandon=lambda why: None)
    emu = SimpleNamespace(policy=SimpleNamespace(collection=collection, goal=None, on_restore=lambda: None),
                          supervisor=Supervisor(store), stall=StallWatch(game_minutes=120, real_minutes=0),
                          loop_guard=None, store=store, reloads=0, input_epoch=0, frame=10 ** 6, play_clock=PlayClock(),
                          snapshot=SimpleNamespace(started=True, valid=True, map_name="Agatha's Room",
                                                   map=MAPS['AGATHAS_ROOM'], in_battle=2, hall_of_fame_count=1),
                          _handle_events=lambda events, snapshot: None)
    emu.supervisor.reloads = MAX_RELOADS
    return emu


def reading(emu, blackout=False):
    """A reading inside the League, as Emulator._watch_boss passes it on."""
    emu.supervisor.watch_boss('league', blackout, emu.stall, None, frame=emu.play_clock.frames, now=0.0)


def test_a_red_fight_the_ladder_holds_is_one_loss_at_its_blackout(tmp_path):
    emu = red(tmp_path)
    try:
        for _ in range(HOLDS):
            reading(emu)
            Emulator._unstick(emu, emu.frame, NEVER_ENDED)
        assert losses(emu.store) == 0 and emu.supervisor.held is not None and emu.supervisor.exhausted
        reading(emu, blackout=True)
        assert losses(emu.store) == 1 and emu.supervisor.held is None
    finally:
        emu.store.close()


def test_a_red_give_up_during_a_fight_starts_the_ladder_again_and_the_fight_is_one_loss(tmp_path):
    emu = red(tmp_path, project={'method': 'league'})
    try:
        reading(emu)
        Emulator._unstick(emu, emu.frame, NEVER_ENDED)
        assert emu.supervisor.reloads == 0
        # The fight goes on after the project stood down, and its blackout loses it once. The ladder it
        # puts back is the one the give up started again, not the spent one from before the fight.
        reading(emu)
        reading(emu, blackout=True)
        assert losses(emu.store) == 1 and (emu.supervisor.reloads, emu.supervisor.exhausted) == (0, False)
    finally:
        emu.store.close()


def test_a_crystal_fight_the_ladder_holds_is_one_loss_at_its_blackout(tmp_path):
    emu = crystal(tmp_path)
    try:
        observe(emu, CITY)
        emu.supervisor.reloads = MAX_RELOADS
        observe(emu, GYM)
        for _ in range(HOLDS):
            # The fight earns experience, which starts the ladder again until the attempt ends, so each
            # rung is still chosen on the ladder from before the fight.
            emu.experience += 3000
            observe(emu, GYM)
            Gen2Emulator._unstick(emu, emu.frame, 'no progress')
        assert emu.reloaded == 0 and losses(emu.store) == 0
        assert emu.supervisor.held is not None and emu.supervisor.exhausted
        observe(emu, GYM, fainted=True)
        assert losses(emu.store) == 1 and emu.supervisor.held is None and emu.supervisor.reloads == MAX_RELOADS
    finally:
        emu.store.close()
