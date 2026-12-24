"""A walk with no route ends its turn and records a failed attempt, with no reload and no stall event.

A Gen II walk with no route explored for 60 turns and then failed its menu-task count, and three of
those reloaded the save. The reload replayed the same missing route after a full stall timeout and fed
the stall watchdog. Both generations now record the attempt on the goal, with its map and target, and
the picker leaves that target until the wait runs out.
"""
import time
from types import SimpleNamespace

import pytest

from pokesim.planning.unreachable import FRAMES, NoRoute
from pokesim.stalls import StallWatch

ROUTE_23, OLIVINE = 1, 99


def gen2_walk():
    """A Gold, Silver and Crystal policy whose walk to Olivine finds no route, and the attempts it records."""
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy.__new__(Policy)
    policy.data = SimpleNamespace(map_ids={'OLIVINE_CITY': OLIVINE})
    explored = []
    policy.nav = SimpleNamespace(regions=SimpleNamespace(route=lambda *args, **kwargs: None,
                                                         memberships=lambda *args, **kwargs: {1}),
                                 explore=lambda *args, **kwargs: explored.append(1) or ['up'])
    policy.goal = Goal('olivine', 'Travel to Olivine', 'OLIVINE_CITY', 5, 6)
    policy.collection, policy.monitor_tables, policy.decisions, policy.clock = {}, {}, 100, 100
    policy.completed = {}
    policy.stranded = policy.unreachable_waits = 0
    policy.failure, policy.recoveries = None, 0
    where = SimpleNamespace(map=ROUTE_23, map_name='Route 23', x=3, y=3, badges=0, party=[])
    action = policy.follow(where, None, None, False, False)
    assert action.button is None and not explored
    assert policy.no_route_waiting(policy.goal)
    policy.clock += FRAMES.wait(1)
    assert not policy.no_route_waiting(policy.goal)
    return policy, NoRoute(policy.monitor_tables, FRAMES).attempts(), ('OLIVINE_CITY', [[5, 6]], 'Route 23')


def gen1_walk():
    """A Red, Blue and Yellow policy whose walk to the Pewter Gym finds no route, and the attempts it records."""
    from pokesim.policies.progression import Goal
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.strategy_data import MAPS
    from test_collection import state
    policy = StrategicPolicy(42)
    target = (MAPS['PEWTER_GYM'], 4, 2)
    policy.goal = Goal('buy_tm', 'Buy a move', 'Reach the shop', (target,))
    policy.nav.guided = lambda *args, **kwargs: None
    explored = []
    policy.nav.explore = lambda *args: explored.append(1) or 'up'
    recoveries = policy.recoveries
    where = state(map=MAPS['PALLET_TOWN'], x=5, y=5, frame=1000)
    policy._overworld(where, bytearray(65536))
    assert policy.mode == 'no route' and not explored and policy.recoveries == recoveries
    assert policy.no_route_waiting(policy.goal)
    # While it waits, the walk looks around instead of recording the same target again.
    policy._overworld(where, bytearray(65536))
    assert explored and len(NoRoute(policy.collection.director.progress, FRAMES).attempts()) == 1
    policy.clock += FRAMES.wait(1)
    assert not policy.no_route_waiting(policy.goal)
    return policy, NoRoute(policy.collection.director.progress, FRAMES).attempts(), (str(target[0]), [list(target)], MAPS['PALLET_TOWN'])


def gen2_guards(policy):
    """Run Gen II's stuck and stall watchdogs once over ``policy``. The reloads and stall events they ask for."""
    from pokesim.gen2.emulator import Emulator
    reloads, events = [], []
    frame = 10 ** 6
    watched = SimpleNamespace(recoveries=0, take_failure=policy.take_failure, idle=lambda snapshot: False,
                              waiting=lambda snapshot: False, recover=lambda level: None, details=lambda: {})
    emu = SimpleNamespace(paused=False, manual_mode=False, preparation=None, store=SimpleNamespace(get=lambda key: None),
                          snapshot=SimpleNamespace(valid=True, started=True, map_name='Route 23'), frame=frame,
                          play_clock=SimpleNamespace(frames=frame, exempt=0), progress_exempt=0, last_reload_frame=0, policy=watched, failure_streak=0, invalid_frame=None, battle_frame=None,
                          stuck_frame=frame, screen_frame=frame, progress_frame=frame,
                          stall=StallWatch(), waiting=False)
    emu._unstick = lambda since, why: reloads.append(why)
    emu._event = lambda event, snapshot: events.append(event)
    emu._check_stall = lambda: Emulator._check_stall(emu)
    Emulator._check_guards(emu)
    assert emu.failure_streak == 0
    return reloads, events


def gen1_guards(policy):
    """Run Gen I's stall watchdog once over ``policy``. The stall events it reports."""
    from pokesim.emulator import Emulator
    events = []
    emu = SimpleNamespace(snapshot=SimpleNamespace(valid=True, started=True), play_clock=SimpleNamespace(frames=1000),
                          stall=StallWatch(), policy=policy)
    emu._event = lambda event, snapshot: events.append(event)
    Emulator._check_stall(emu, time.time())
    return [], events


@pytest.mark.parametrize('walk, guards', [(gen2_walk, gen2_guards), (gen1_walk, gen1_guards)], ids=['gen2', 'gen1'])
def test_a_walk_with_no_route_records_the_attempt_without_a_reload_or_a_stall(walk, guards):
    policy, attempts, (place, targets, origin) = walk()
    assert [(row['map'], row['targets'], row['origin']) for row in attempts] == [(place, targets, origin)]
    reloads, events = guards(policy)
    assert reloads == [] and events == []


def test_a_gen1_step_tried_while_a_trainer_engages_is_not_a_failed_step():
    """Blue badges_2 stalled on Route 25. While a trainer walked up, every step tried failed and was blocked,
    so the walk to Bill found no route four times in a row and tripped the retry loop stall."""
    from dataclasses import replace

    from pokesim.runtime.policy import PolicyContext
    from pokesim.policies.strategic import StrategicPolicy
    from test_events import snap

    def tried(held):
        policy = StrategicPolicy(42)
        memory = bytearray(65536)
        # wFlags_D733 bit 3 is set while a trainer who spotted the player engages them.
        memory[0xD733] = 0x08 if held else 0
        where = snap(frame=1000)
        policy.observed_map = where.map
        here = (where.map, where.x, where.y)
        for frame in (1000, 1040, 1080):
            policy.nav.issued(here, 'left', frame)
            policy.step(PolicyContext(replace(where, frame=frame + 30), 0, memory))
        return policy.nav.failures.get((here, 'left')), (here, 'left') in policy.nav.blocked

    # Three steps that fail on their own block that side, and the same three tried while held do not.
    assert tried(False) == (3, True)
    assert tried(True) == (None, False)


def test_a_gen1_step_tried_while_a_scene_ignores_the_d_pad_is_not_a_failed_step():
    """A fresh Yellow game walked into Bill's House while Pikachu walked up to Bill. The game ignored the D-pad
    for about 500 frames, every side of the door was blocked, and the walk to Bill found no route on each
    entry for about 40 game minutes."""
    from dataclasses import replace

    from pokesim.runtime.policy import PolicyContext
    from pokesim.policies.strategic import StrategicPolicy
    from test_events import snap

    def tried(ignored):
        policy = StrategicPolicy(42)
        memory = bytearray(65536)
        # wJoyIgnore holds the buttons a scene tells the game to ignore.
        memory[0xCD6B] = ignored
        where = snap(frame=1000)
        policy.observed_map = where.map
        here = (where.map, where.x, where.y)
        for frame in (1000, 1040, 1080):
            policy.nav.issued(here, 'up', frame)
            policy.step(PolicyContext(replace(where, frame=frame + 30), 0, memory))
        return policy.nav.failures.get((here, 'up')), (here, 'up') in policy.nav.blocked

    # Every button ignored, as in the Yellow scene, holds the player. Only A and B ignored does not.
    assert tried(0) == (3, True)
    assert tried(0xFF) == (None, False)
    assert tried(0x03) == (3, True)


def test_the_champion_ceremony_is_the_game_s_walk_and_keeps_the_won_rematch():
    """Blue's League rematches each ended with no route to the Hall of Fame and stood down, longer each time,
    until nothing left could make progress. The game walks the new Champion there, so the step presses on
    through the ceremony text, records no failed walk and keeps the rematch running until it is finished."""
    from pokesim.policies.progression import Goal
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.strategy_data import MAPS
    from test_collection import state
    policy = StrategicPolicy(42)
    policy.goal = Goal('champion', 'Kanto Champion', 'The team made it to the Hall of Fame')
    policy.nav.guided = lambda *args, **kwargs: None
    project = {'method': 'rematch', 'key': '0:rematch:0:', 'hof_count': 1}
    policy.collection.project = project
    action = policy._overworld(state(map=MAPS['CHAMPIONS_ROOM'], x=4, y=2, frame=1000), bytearray(65536))
    assert [step.button for step in action] == ['a']
    assert policy.collection.project == project and not policy.collection.director.outcomes
    assert not NoRoute(policy.collection.director.progress, FRAMES).attempts()


def test_a_gen1_route_only_timed_blocks_close_keeps_the_project():
    """Red stood a League rematch down after two failed steps on a Celadon street closed every way out for
    340 frames, and stood down six projects in a row beside the Fighting Dojo's balls. Timed blocks run out
    by themselves, so the walk records its short wait and keeps the project. A route that stays missing
    once they run out still stands the project down."""
    from pokesim.policies.navigation import DIRS
    from pokesim.policies.progression import Goal
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.strategy_data import MAPS
    from test_collection import state

    def walk(here):
        policy = StrategicPolicy(42)
        lobby = (MAPS['INDIGO_PLATEAU_LOBBY'], 8, 10)
        policy.goal = Goal('collect_rematch', 'Return for a League rematch', 'Reach the lobby', (lobby,))
        project = {'method': 'rematch', 'key': '0:rematch:0:', 'hof_count': 1}
        policy.collection.project = project
        policy.collection.completed_champion = True
        # Every step from here failed twice lately, so each side waits 600 frames.
        for direction in DIRS:
            policy.nav.blocked[(here, direction)] = 1600
        policy._overworld(state(map=here[0], x=here[1], y=here[2], frame=1000), bytearray(65536))
        attempts = NoRoute(policy.collection.director.progress, FRAMES).attempts()
        return policy.mode, len(attempts), policy.collection.project == project

    # Below the lobby door, the way in comes back when the blocks run out.
    assert walk((MAPS['INDIGO_PLATEAU'], 10, 6)) == ('no route', 1, True)
    # From Pallet Town, this party has no way to the Plateau after the blocks either.
    assert walk((MAPS['PALLET_TOWN'], 5, 5)) == ('no route', 1, False)


def test_a_target_that_keeps_failing_waits_longer_each_time():
    record = NoRoute({}, FRAMES)
    first = record.record('olivine', 'OLIVINE_CITY', [(5, 6)], 0)
    second = record.record('olivine', 'OLIVINE_CITY', [(5, 6)], first)
    assert second - first == 2 * (first - 0)
    # Another tile of the same goal is another target.
    assert not record.waiting('olivine', 'OLIVINE_CITY', [(7, 6)], first)
    assert len(record.attempts()) == 1
