"""A shiny that can end a wild battle itself gets a ball on the first menu, before any switch or status move.

A wild Pokémon that knows a move that ends a wild battle can leave on its own turn, and a shiny that leaves
is gone. A switch, a status move or a weakening hit each gives it that turn. So when the foe knows such a
move the catch branch throws first, with the best ball the reserve allows.

The replay needs a private checkpoint kept as a scenario under the data folder: a Yellow run 16 frames into
a wild battle with a shiny that knows such a move, before the first menu. The save carries no policy state,
so the run starts a fresh policy.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_ROOT = Path(os.environ.get('POKESIM_SCENARIOS') or Path(os.environ.get('DATA_DIR', ROOT / 'data')) / 'scenarios')
NAME = 'yellow-shiny-ends-battle-20261207'
# The first menu comes about 630 frames after the save. A game minute leaves room for the intro.
FRAMES = 3600


def first_action(folder):
    """Play the checkpoint until the policy picks its first battle action, and say what it was."""
    from pokecore.gen1 import W_ENEMY_MON

    from pokesim.policies.battle import BALLS, read_battler
    from pokesim.ram import read_snapshot
    from pokesim.scenarios import Scenario, open_run
    from pokesim.strategy_data import ITEMS, MOVES
    ending = {mid for mid, move in MOVES.items() if move.get('effect') == 'SWITCH_AND_TELEPORT_EFFECT'}
    balls = {*BALLS, ITEMS['MASTER_BALL']}
    run, _ = open_run(Scenario.load(folder))
    try:
        start = run.frame
        snapshot = read_snapshot(run.pb.memory, run.frame)
        foe = read_battler(run.pb.memory, W_ENEMY_MON)
        found = {'shiny': bool(snapshot.in_battle == 1 and snapshot.enemy_shiny),
                 'foe_can_leave': any(move in ending for move in foe.moves), 'kind': None, 'ball': False}
        while run.frame - start < FRAMES and snapshot.in_battle:
            before = snapshot
            run.step(snapshot)
            snapshot = read_snapshot(run.pb.memory, run.frame)
            intent = run.policy.intent
            if intent is not None:
                item = before.items[intent.index][0] if intent.kind == 'item' and intent.index < len(before.items) else None
                found.update(kind=intent.kind, ball=item in balls, reason=intent.reason)
                break
        found['frames'] = run.frame - start
        return found
    finally:
        run.stop()


def _in_variant(folder, variant):
    """The Gen I tables load once per process, so a run of the other variant gets its own interpreter."""
    from pokesim.game_data import VARIANT_ENV, current_variant
    if variant == current_variant():
        return first_action(folder)
    env = {**os.environ, VARIANT_ENV: variant}
    done = subprocess.run([sys.executable, __file__, str(folder)], cwd=ROOT, env=env, capture_output=True,
                          text=True, timeout=1800, check=True)
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_a_shiny_that_can_end_the_battle_gets_a_ball_on_the_first_menu():
    from pokesim.cartridges import rom_candidates
    from pokesim.scenarios import Scenario, find_rom, gen1_variant
    from pokesim.scenarios import cartridge as checkpoint_cartridge
    folder = SCENARIO_ROOT / NAME
    if not (folder / 'scenario.json').is_file():
        pytest.skip(f'No private {NAME} scenario under {SCENARIO_ROOT}')
    scenario = Scenario.load(folder)
    if find_rom(checkpoint_cartridge(scenario.checkpoint)[1], rom_candidates()) is None:
        pytest.skip(f'No cartridge for {NAME}')
    result = _in_variant(folder, gen1_variant(scenario))
    # The save is the case the rule is for: a shiny that knows a move that ends a wild battle.
    assert result['shiny'] and result['foe_can_leave'], result
    assert result['kind'] == 'item' and result['ball'], result


if __name__ == '__main__':
    print(json.dumps(first_action(Path(sys.argv[1]))))
