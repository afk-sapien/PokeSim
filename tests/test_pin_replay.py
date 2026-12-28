import os

import pytest

from test_goal_catalogue import REPLAY_FRAMES, post_game

# The first step a manager may pin the catalogue's first goal on.
PIN_STEP = 40


def play(generation, rom, checkpoint, folder, pins=None):
    """Play into a trace in ``folder``. With no ``pins`` a manager pins the catalogue's first goal from ``PIN_STEP``
    on. Returns (trace head, frame, policy save, (step, key) pinned, segment read back)."""
    from pokecore import trace as core

    from pokesim.runtime import trace
    from pokesim.runtime.headless import HeadlessRun
    data_root = os.environ['GEN2_DATA_DIR'] if generation == 2 else None
    run = HeadlessRun(rom, checkpoint, seed=7, trace=folder, data_root=data_root, pins=pins)
    snapshot = run.read
    pinned = None
    try:
        end, steps = run.frame + REPLAY_FRAMES, 0
        while run.frame < end:
            now = snapshot()
            if pins is None and pinned is None and steps >= PIN_STEP:
                goals = run.policy.catalogue(now)['goals']
                if goals:
                    pinned = steps, goals[0]['key']
                    run.pin_goal(pinned[1], now)
            run.step(now)
            steps += 1
        played = run.tracer.recorder.head, run.frame, run.policy.state_dict(), pinned
        name = run.tracer.name
    finally:
        run.stop()
    return (*played, core.Trace.read(folder / name / trace.SEGMENT))


def logged(segment):
    return [(record['kind'], record['frame'], record.get('digest'), record.get('source'), record.get('payload'))
            for record in segment.records]


@pytest.mark.parametrize('generation', [1, 2], ids=['gen1', 'gen2'])
def test_a_run_pinned_mid_way_replays_from_its_pin_script(generation, tmp_path):
    from pokesim.runtime import trace
    rom, checkpoint = post_game(generation)
    first = play(generation, rom, checkpoint, tmp_path / 'first')
    pinned, segment = first[3], first[4]
    assert pinned is not None
    script = trace.pin_script(segment)
    assert script == [pinned]
    outcomes = [record['payload'] for record in segment.records if record.get('source') == 'pin_outcome']
    assert outcomes and outcomes[0]['key'] == pinned[1]
    again = play(generation, rom, checkpoint, tmp_path / 'again', pins=script)
    assert logged(again[4]) == logged(segment)
    assert again[:3] == first[:3]
