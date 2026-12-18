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
