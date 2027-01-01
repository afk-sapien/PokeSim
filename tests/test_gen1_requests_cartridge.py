"""Don't evolve on a real cartridge, from the private post-game checkpoint."""
from dataclasses import asdict

import pytest

from pokesim.planning import queue as q
from pokesim.pokemon import experience_at_level
from pokesim.ram import PARTY_STRUCT, W_PARTY_MONS
from pokesim.strategy_data import SPECIES
from pokesim.trade.preferences import identity
from test_goal_catalogue import post_game
from red_postgame import SPECIES_ID

PIDGEY, PIDGEOTTO = SPECIES_ID[16], SPECIES_ID[17]
WING_ATTACK, SLASH = 17, 163
# Only ends a run whose request never does. The run first heals and fetches the Bicycle, and visits may come between two
# turns of the training, so the request ends after 55 to 81 game minutes.
FRAMES = 2 * q.HOUR


def raise_pidgey(evolve):
    """Train a Pidgey one point short of its evolution level to 20. Returns the species it ends as, the wild
    battles' evolutions stopped and how its request ended."""
    from pokesim.runtime.headless import HeadlessRun
    from pokesim.scenarios import apply_edits
    rom, checkpoint = post_game(1)
    run = HeadlessRun(rom, checkpoint, seed=7)
    try:
        slot = len(run.read().party) - 1
        mem, base = run.pb.memory, W_PARTY_MONS + slot * PARTY_STRUCT
        # The stats stay those of the Pokémon it was, so it wins its battles.
        apply_edits(mem, {'party': [{'slot': slot, 'species': PIDGEY, 'moves': [SLASH, WING_ATTACK]}]})
        mem[base + 14:base + 17] = (experience_at_level(18, SPECIES[PIDGEY]['growth']) - 1).to_bytes(3, 'big')
        mem[base + 0x21] = 17
        key = identity(asdict(run.read().party[slot]))
        run.edit_requests({'op': 'add', 'request': q.Request(
            'a', q.TRAIN, {'key': key, 'level': 20, 'evolve': evolve}, label='Train').to_dict()})
        end, stopped, was = run.frame + FRAMES, 0, None
        while run.frame < end and len(run.policy.requests):
            run.step(run.read())
            stopped += run.policy.mode != was == 'stopping an evolution'
            was = run.policy.mode
        held = [mon for mon in run.read().party if identity(asdict(mon)) == key]
        return held[0].species, held[0].level, stopped, run.policy.requests.queue.ended[0].how
    finally:
        run.stop()


@pytest.mark.parametrize('evolve', [True, False], ids=['evolve', 'keep'])
def test_the_cartridge_lets_b_stop_each_evolution_of_the_asked_pokemon(evolve):
    species, level, stopped, how = raise_pidgey(evolve)
    assert how == q.DONE and level >= 20
    # It would evolve again at every level it gains.
    assert (species, stopped >= 2) == ((PIDGEOTTO, False) if evolve else (PIDGEY, True))
