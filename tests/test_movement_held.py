"""A step the game held still did not meet a wall, so it teaches the route none.

pokecore's movement_ignored names each state in which the game ignores the D-pad. Before it, only a trainer
engaging and wJoyIgnore counted, and the Pokémon Tower fight setup, with wCurOpponent set, taught walls.
"""
import pytest

from pokesim.policies.strategic import StrategicPolicy
from pokesim.runtime.policy import PolicyContext
from pokesim.strategy_data import MAPS
from test_collection import state

TOWN = MAPS['PALLET_TOWN']
# Each hold as the Red address and the byte that sets it, as in pokecore's own test.
HOLDS = {
    'a scene ignores the D-pad': (0xCD6B, 0x40),
    'every button dropped': (0xD730, 1 << 5),
    'simulated pad': (0xD730, 1 << 7),
    'a trainer engaging': (0xD733, 1 << 3),
    'a battle about to start': (0xD059, 0x01),
    'Safari game over': (0xDA46, 0x01),
    'warp from a map script': (0xD72D, 1 << 3),
    'fly or dungeon warp': (0xD732, 1 << 3),
    "the walking partner's scripted walk": (0xC100, 0x49),
}


def tried_step(hold=None):
    """The failures the walk counts after a step up from (5, 5) that stayed put for 100 frames."""
    policy = StrategicPolicy(42)
    s = state(map=TOWN, x=5, y=5, frame=1000)
    policy.observed_map = TOWN
    policy.nav.issued((TOWN, 5, 5), 'up', 900)
    mem = bytearray(65536)
    if hold:
        address, value = HOLDS[hold]
        mem[address] = value
    policy.step(PolicyContext(s, 1000, mem))
    return policy.nav.failures


def test_a_step_that_stayed_put_counts_as_a_failure():
    assert tried_step() == {((TOWN, 5, 5), 'up'): 1}


@pytest.mark.parametrize('hold', HOLDS)
def test_a_step_the_game_held_counts_nothing(hold):
    assert tried_step(hold) == {}
