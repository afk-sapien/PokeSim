"""A Gen II trainee that holds an item gets the share from a full bag in one give.

The replay needs a private Gold checkpoint, kept as a stuck scenario under the data folder: the postgame
Goldenrod Pokémon Center with Shellder in training, holding a Pearl, and a full items pocket. The share's
last copy leaves the bag before the held item comes back, so the held item takes its entry.
"""
from collections import Counter
import os
from pathlib import Path

import pytest

from pokecore.identity import family
from pokesim.cartridges import rom_candidates
from pokesim.planning.jobs import TRAIN
from pokesim.planning.rotation import Work
from pokesim.scenarios import Scenario, find_rom, gen2_data_root, open_run
from pokesim.scenarios import cartridge as checkpoint_cartridge

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_ROOT = Path(os.environ.get('POKESIM_SCENARIOS') or Path(os.environ.get('DATA_DIR', ROOT / 'data')) / 'scenarios')
FOLDER = SCENARIO_ROOT / 'gold-expshare-full-bag-20261027'
# The checkpoint has 3 free box slots, below the release reserve, so a release visit comes first, then an egg and a new
# pair for the Day Care.
FRAMES = 108000
SHELLDER = 90


@pytest.mark.slow
def test_a_full_bag_takes_the_share_swap_in_one_give_from_a_real_checkpoint():
    if not os.environ.get('GEN2_CARTRIDGE_DIR'):
        pytest.skip('Set GEN2_CARTRIDGE_DIR to private extracted cartridges')
    if not (FOLDER / 'scenario.json').is_file():
        pytest.skip(f'No private {FOLDER.name} scenario under {SCENARIO_ROOT}')
    if not (gen2_data_root() / 'gen2').is_dir():
        pytest.skip('Set GEN2_DATA_DIR to generated Gen II game data')
    scenario = Scenario.load(FOLDER)
    if find_rom(checkpoint_cartridge(scenario.checkpoint)[1], rom_candidates()) is None:
        pytest.skip('No Gold cartridge for the scenario')
    run, _ = open_run(scenario)
    # The save is older than the turns, so the training it was in is made the turn under way.
    turns, subject = run.policy.turns, family(SHELLDER)
    turns.rotation.begin(Work(TRAIN, subject))
    turns.rung, turns.subject = 'postgame', subject
    start, frames, labels = run.frame, Counter(), set()
    while run.frame - start < FRAMES:
        before = run.frame
        run.step(run.read())
        goal = run.policy.goal
        frames[goal.key if goal else run.policy.mode] += run.frame - before
        if goal:
            labels.add(goal.label)
    assert not frames['collection_tidy'], frames.most_common(5)
    assert frames['collection_equip'] < FRAMES // 8, frames.most_common(5)
    share = run.policy.data.items['EXP_SHARE']
    assert any(mon.held_item == share for mon in run.read().party if mon.species == SHELLDER), labels
