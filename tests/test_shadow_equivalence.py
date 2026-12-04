"""Shadow mode changes no decision: a stuck scenario plays the same goals with the shadow arbiter on or off.

The replays need private checkpoints, kept as stuck scenarios under the data folder: two Red runs whose
collection picks the shadow compares and whose overworld decisions the decide pipeline weighs, and a Gold and a Silver postgame run whose
overworld decisions the pipeline weighs and whose postgame rotation the shadow compares. Each plays twice from the same seed, and every step's goal, frame
and position must match, then the saved policy state.
"""
import json
import os
from pathlib import Path

import pytest

from pokesim.cartridges import rom_candidates
from pokesim.scenarios import Scenario, find_rom, gen1_variant, gen2_data_root, open_run
from pokesim.scenarios import cartridge as checkpoint_cartridge

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_ROOT = Path(os.environ.get('POKESIM_SCENARIOS') or Path(os.environ.get('DATA_DIR', ROOT / 'data')) / 'scenarios')
FRAMES = 30000


def scenario(name, generation):
    folder = SCENARIO_ROOT / name
    if not (folder / 'scenario.json').is_file():
        pytest.skip(f'No private {name} scenario under {SCENARIO_ROOT}')
    if generation == 2 and not os.environ.get('GEN2_CARTRIDGE_DIR'):
        pytest.skip('Set GEN2_CARTRIDGE_DIR to private extracted cartridges')
    if generation == 2 and not (gen2_data_root() / 'gen2').is_dir():
        pytest.skip('Set GEN2_DATA_DIR to generated Gen II game data')
    loaded = Scenario.load(folder)
    if find_rom(checkpoint_cartridge(loaded.checkpoint)[1], rom_candidates()) is None:
        pytest.skip(f'No cartridge for {name}')
    if generation == 1:
        from pokesim.game_data import current_variant
        if gen1_variant(loaded) != current_variant():
            pytest.skip(f'{name} needs the {gen1_variant(loaded)} tables')
    return loaded


def replay(loaded, enabled, frames=FRAMES, until=None):
    """Play the scenario for frames, or only until the shadow first decides at the point until names.
    Returns the frames it played too, so the shadow-off replay can play the same ones."""
    from pokesim.ram import read_snapshot
    run, _ = open_run(loaded)
    read = run.read if hasattr(run, 'read') else lambda: read_snapshot(run.pb.memory, run.frame)
    try:
        run.policy.shadow.enabled = enabled
        start, trace = run.frame, []
        while run.frame - start < frames:
            snapshot = read()
            run.step(snapshot)
            goal = run.policy.goal
            trace.append((run.frame, goal.key if goal else None, snapshot.map, snapshot.x, snapshot.y))
            if until in run.policy.shadow.decisions:
                break
        state = json.dumps(run.policy.state_dict(), sort_keys=True, default=str)
        return trace, state, run.policy.shadow.summary(), run.frame - start
    finally:
        run.stop()


# Each case, the shadow points it reaches, the frames after which it starts no step, and the point it plays
# until, if any. The last step can end past the ceiling, and the shadow-off replay plays the same frames.
# The Silver run frees box slots, rides, hatches, fetches a TM from the ground, heals, buys balls and trains
# before its postgame rotation first decides, at 60,062 frames after #871. It plays until that decision and
# starts no step past 66,000 frames, so it costs only the frames it needs and an errand added before the
# rotation moves the stop with it, until the errands pass the ceiling.
CASES = [('red-partial-training-20260915', 1, {'pipeline'}, FRAMES, None),
         ('red-cerulean-cave-hunt-20261008', 1, {'pipeline'}, FRAMES, None),
         ('gold-expshare-full-bag-20261027', 2, {'pipeline'}, FRAMES, None),
         ('silver-np-gate-corner-20261020', 2, {'pipeline', 'postgame'}, 66000, 'postgame')]


@pytest.mark.slow
@pytest.mark.parametrize('name,generation,points,frames,until', CASES)
def test_the_chosen_goal_is_the_same_with_the_shadow_on_or_off(name, generation, points, frames, until):
    loaded = scenario(name, generation)
    on, on_state, summary, played = replay(loaded, True, frames, until)
    off, off_state, idle, _ = replay(loaded, False, played)
    assert set(summary['decisions']) == points, summary
    assert not summary['failed'], summary
    assert not idle['decisions']
    assert len(on) == len(off)
    assert next((i for i, (a, b) in enumerate(zip(on, off)) if a != b), None) is None
    assert on_state == off_state
