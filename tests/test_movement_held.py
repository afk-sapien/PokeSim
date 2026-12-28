"""pokecore's movement_ignored names each state in which the game ignores the D-pad. A step held still by one
did not meet a wall, and a walk held by one has not failed."""
import pytest

from pokesim.planning.unreachable import FRAMES, NoRoute
from pokesim.policies.progression import at
from pokesim.policies.strategic import StrategicPolicy
from pokesim.runtime.policy import PolicyContext
from pokesim.strategy_data import MAPS
from test_collection import state

TOWN = MAPS['PALLET_TOWN']
HIDEOUT = MAPS['ROCKET_HIDEOUT_B4F']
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


def held(hold):
    mem = bytearray(65536)
    if hold:
        address, value = HOLDS[hold]
        mem[address] = value
    return mem


def guard_walk(hold):
    """(action, mode, no-route attempts) of one overworld step from (25, 14) toward (24, 14), which a guard
    holds, so that no route reaches it."""
    policy = StrategicPolicy(42)
    policy.goal = at('boss_guard', 'Defeat the guards', 'Open the door', 'ROCKET_HIDEOUT_B4F', 24, 14)
    policy.nav.guided = lambda *args, **kwargs: None
    policy.detour.act = policy.detour.chat = lambda *args: None
    action = policy._overworld(state(map=HIDEOUT, x=25, y=14, frame=1000), held(hold))
    return action, policy.mode, NoRoute(policy.collection.director.progress, FRAMES).attempts()


def test_a_walk_with_no_route_records_it():
    action, mode, attempts = guard_walk(None)
    assert mode == 'no route' and len(attempts) == 1


@pytest.mark.parametrize('hold', HOLDS)
def test_a_walk_the_game_holds_records_and_presses_nothing(hold):
    action, mode, attempts = guard_walk(hold)
    assert [a.button for a in action] == [None] and mode == 'held by the game' and not attempts


def pressed_into(hold):
    """(recoveries, blocked steps, failure notes) after a left press at frame 1000 that left the player in place
    until frame 1500."""
    policy = StrategicPolicy(42)
    policy.observed_map = HIDEOUT
    pos = (HIDEOUT, 25, 14)
    policy.watch.begin('move', 'Move left or cross into the next area', state(map=HIDEOUT, x=25, y=14, frame=1000), pos)
    policy.last_action = (pos, 'left')
    policy.step(PolicyContext(state(map=HIDEOUT, x=25, y=14, frame=1500), 1500, held(hold)))
    return policy.recoveries, policy.nav.blocked, [note['message'] for note in policy.history]


def test_a_press_with_no_result_is_a_failure():
    recoveries, blocked, notes = pressed_into(None)
    assert recoveries == 1 and ((HIDEOUT, 25, 14), 'left') in blocked and notes[-1].startswith('No result from')


@pytest.mark.parametrize('hold', HOLDS)
def test_a_press_the_game_held_is_no_failure(hold):
    assert pressed_into(hold) == (0, {}, [])


# A scene that drops the whole D-pad and no button, as the Champion's room does while its text waits for A.
DPAD_ONLY = (0xCD6B, 0xF0)


def text_press(hold):
    """The first press of one step while a text box waits. ``hold`` is an (address, value) pair or None."""
    policy = StrategicPolicy(42)
    policy.observed_map = HIDEOUT
    mem = bytearray(65536)
    if hold:
        address, value = hold
        mem[address] = value
    actions = policy.step(PolicyContext(state(map=HIDEOUT, x=25, y=14, frame=1000, textbox=True), 1000, mem))
    return actions[0].button, policy.mode


@pytest.mark.parametrize('hold', [DPAD_ONLY, *HOLDS.values()], ids=['the whole D-pad only', *HOLDS])
def test_a_text_box_that_waits_under_a_hold_still_gets_its_press(hold):
    """Several holds drop only the D-pad while a text box waits for a button."""
    unheld = text_press(None)
    assert unheld == ('b', 'dialogue') and text_press(hold) == unheld
