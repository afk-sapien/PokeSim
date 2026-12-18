"""What ends a run that keeps going without progress. A tripped invariant asks for help for an hour of game time,
and the stall watch's line takes over before it ends. A Battle Tower loop that keeps losing ends once every level
cap backs off."""
from types import SimpleNamespace

from pokesim import invariants
from pokesim.gen2 import tower
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE, StallWatch


def test_a_tripped_loop_with_no_progress_meets_the_stall_line_before_its_help_ends():
    # goal_flap trips once a run and asks for help for WINDOW. A loop with no progress has been quiet since before
    # its trip, so the stall watch's no_progress line comes no later than the help's end, and the stall after it.
    for trip, quiet_from in ((30, 0), (30, 30), (300, 0)):
        counters = invariants.Invariants(2)
        counters.frame = trip * MINUTE
        counters.trip('goal_flap', 'hunt:1 stood down 7 times in 60 game minutes, more than 6', [])
        stall = StallWatch()
        stall.quiet(quiet_from * MINUTE, 0.0)
        for minute in range(trip, trip + 600):
            frame = minute * MINUTE
            assert counters.help(frame) or stall.alerting(frame), (trip, quiet_from, minute)
        assert stall.stalled((quiet_from + 120) * MINUTE)


def test_a_losing_tower_loop_ends_once_every_cap_backs_off():
    # Each challenge played to its end is a sign of life (stalls.ended). One short of seven wins stands its cap down
    # (record_result), so a run that keeps losing ends at most one challenge a cap before the Tower has no team.
    policy = SimpleNamespace(decisions=1000, clock=1000, collection={}, monitor_tables={})
    caps = set(range(10, 101, 10))
    for cap in sorted(caps):
        assert cap not in tower.resting_caps(policy)
        tower.record_result(policy, cap, 3)
    assert tower.resting_caps(policy) == caps
    # select_team skips every resting cap, and the Tower picks its caps from 10 to 100 only.
    policy.clock = 1000 + tower.CAP_BACKOFF.wait(1) - 1
    assert tower.resting_caps(policy) == caps


def test_a_reload_in_place_that_lands_back_in_the_stall_gets_another_try(monkeypatch):
    # A Red, Blue or Yellow run that walks on with no progress: only the stall watch can act, since the player moves.
    # Its reload in place came at the stall limit, and then nothing more for the rest of the stretch.
    from pokesim.emulator import Emulator
    from pokesim.runtime import emulator as runtime
    monkeypatch.setattr(runtime.capture, 'keep', lambda *args, **kwargs: None)
    tries, unsticks = [], []
    emu = SimpleNamespace(loop_guard=None, frame=0, last_reload_frame=-10 ** 9, invalid_frame=None, stuck_frame=0,
                          battle_frame=None, parked=None, policy=SimpleNamespace(details=lambda: {}),
                          supervisor=SimpleNamespace(retried=False),
                          snapshot=SimpleNamespace(valid=True, started=True, map_name='HERE'),
                          play_clock=SimpleNamespace(frames=0), stall=StallWatch(), _event=lambda *args: None,
                          STALL_NOTE='')
    emu._unstick = lambda since, why: unsticks.append(why)
    emu._reload_in_place = lambda: tries.append((emu.frame // MINUTE, 'in place'))
    emu._load_before_stall = lambda: tries.append((emu.frame // MINUTE, 'before the stall'))
    emu._hold_stall = lambda minutes, snapshot: tries.append((emu.frame // MINUTE, 'hold'))
    emu._check_stall = lambda: runtime.EmulatorBase._check_stall(emu, now=emu.frame / 60)
    for minute in range(24 * 60):
        emu.frame = emu.play_clock.frames = emu.stuck_frame = minute * MINUTE
        Emulator._check_guards(emu)
    assert not unsticks
    # One stall limit after the reload in place comes the save from before the stall, and one more limit on a hold
    # that asks for help. Nothing after it.
    assert tries == [(120, 'in place'), (240, 'before the stall'), (360, 'hold')]
