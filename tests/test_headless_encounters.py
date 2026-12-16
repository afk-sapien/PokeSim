"""A headless Red, Blue or Yellow run counts its wild encounters for the running goal's health, through the
same storeDVs hook as the live worker (shiny.ShinyTracker), so a gate or a stall hunt counts a healthy
hunt's budget as no quiet (invariants.spare) as the worker does. The hook rerolls fair wild DVs first, as
live."""
import os
from pathlib import Path

import pytest

from pokesim import progress_events
from pokesim.adapter import fair_key
from pokesim.shiny import W_ENEMY_BATTLE_STATUS3, W_ENEMY_DVS, W_ENEMY_MON, W_IS_IN_BATTLE, ShinyTracker
from pokesim.strategy_data import SPECIES

ROM = Path(os.environ.get('ROM_PATH', 'roms/pokered.gb'))
pytestmark = pytest.mark.skipif(not ROM.exists(), reason='no ROM')


def wild_battle(mem, species):
    """The memory storeDVs leaves in a wild battle with ``species``."""
    mem[W_IS_IN_BATTLE], mem[W_ENEMY_BATTLE_STATUS3], mem[W_ENEMY_MON] = 1, 0, species
    mem[W_ENEMY_DVS], mem[W_ENEMY_DVS + 1] = 0x12, 0x34


def test_a_headless_run_feeds_its_wild_encounters_to_the_hunts_health():
    from pokesim.runtime.headless import HeadlessRun
    run = HeadlessRun(ROM, seed=5)
    try:
        tracker = run.shiny_tracker
        assert tracker.store is run.store and tracker.fair_key is None
        # The run's own tracker holds the storeDVs hook, as the worker's does, so its opcode sits where a
        # second tracker looks for storeDVs.
        with pytest.raises(ValueError, match='does not match'):
            ShinyTracker(run.store, run.rom_sha1).attach(run.pb)
        species = next(iter(SPECIES))
        run.goal_watch.key, run.goal_watch.hunt = 'hunt:x', (None, None)
        wild_battle(run.pb.memory, species)
        tracker.encounter(run.pb)
        assert run.goal_watch.last == progress_events.frame(run.store) and len(run.goal_watch.pending) == 1
    finally:
        run.pb.stop(save=False)


@pytest.mark.parametrize('fair, key', [(True, fair_key(5)), (bytes(range(32)), bytes(range(32)))],
                         ids=['seeded', 'adventure-key'])
def test_a_headless_runs_hook_rerolls_with_its_fair_key(fair, key):
    from pokesim.runtime.headless import HeadlessRun
    run = HeadlessRun(ROM, seed=5, fair_wild_dvs=fair)
    try:
        assert run.shiny_tracker.fair_key == key
    finally:
        run.pb.stop(save=False)
