"""A curiosity detour to a townsperson who walks about presses A only while they still stand on the tile it
faces. In Yellow the walking partner can step onto that tile, and the A would open the partner's text."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from pokecore.gen1 import W_FACING

from pokesim.policies.navigation import FACING
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.strategy_data import MAPS, WORLD
from test_collection import state

PALLET = MAPS['PALLET_TOWN']
# Pallet Town's townsperson who walks about, set at (3, 8).
WALKER = 1


def press(live):
    """The detour's press from (3, 9), facing up at the walker's set tile (3, 8), with the walker on ``live``."""
    policy = StrategicPolicy(42)
    objects = WORLD[PALLET]['objects']
    assert objects[WALKER][3] == 'WALK' and objects[WALKER][:2] == [3, 8]
    goal = Goal('curiosity', 'Meet someone nearby', 'detour', ((PALLET, 3, 9),), 'up', True,
                approaches=((PALLET, 3, 9, 'up'),))
    policy.detour.excursion = (goal, 2000, f'{PALLET}:{objects[WALKER][4]}')
    policy.nav.live_map = PALLET
    policy.nav.live_positions = [live if i == WALKER else tuple(o[:2]) for i, o in enumerate(objects)]
    mem = bytearray(65536)
    mem[W_FACING] = FACING['up']
    action = policy.detour.act(policy, state(map=PALLET, x=3, y=9, frame=1000), mem, Goal('story', 'Story', 'Story'))
    return action, policy.detour


def test_the_detour_talks_to_a_walker_still_on_the_tile():
    action, detour = press((3, 8))
    assert [a.button for a in action] == ['a']
    assert detour.pending_social is not None


def test_a_text_the_bot_opened_out_of_curiosity_is_closed_with_b():
    """A short sign's last text closes on the press that then reads it again, when that press is A."""
    policy, s = StrategicPolicy(42), state(map=MAPS['ROUTE_16'], x=27, y=10, frame=1000)
    policy.goal = Goal('collect_hunt', 'Hunt', 'Hunt')
    screen = SimpleNamespace(text='Enjoy the slope!', shop=False, rows=())
    close = lambda: policy._on_dialogue(s, screen, 'dialogue', None)[0].button
    assert close() == 'a'
    policy.detour.pending_social = ('sign', 990)
    policy.detour.observe(policy, s, 'dialogue')
    policy.detour.observe(policy, s, 'dialogue')
    assert close() == 'b'
    policy.detour.observe(policy, s, 'overworld')
    assert close() == 'a'


@pytest.mark.parametrize('key', ['collect_plan', 'collect_explore', 'collect_trainer'])
def test_a_goal_with_nothing_to_accept_closes_a_text_with_b_and_still_lets_a_pokemon_evolve(key):
    """Snorlax's one short text opened again on each A, for good, once a reload had forgotten who opened it."""
    policy, s = StrategicPolicy(42), state(map=MAPS['ROUTE_16'], x=27, y=10, frame=1000)
    policy.goal = Goal(key, 'Goal', 'Goal')
    pressed = lambda text: policy._on_dialogue(s, SimpleNamespace(text=text, shop=False, rows=()), 'dialogue', None)[0].button
    assert pressed('A sleeping POKéMON blocks the way!') == 'b'
    assert pressed('What? PIDGEY is evolving!') == 'a'


@pytest.mark.parametrize('key', ['collect_hunt', 'collect_static', 'collect_plan'])
def test_a_stationary_run_closes_the_open_text_whatever_its_goal_is(key):
    """The guard's new plan alone left the text open, so each A opened it again until a save reload."""
    policy, s = StrategicPolicy(42), state(map=MAPS['ROUTE_16'], x=27, y=10, frame=36000)
    policy.goal = Goal(key, 'Goal', 'Goal')
    screen = SimpleNamespace(text='A sleeping POKéMON blocks the way!', shop=False, rows=())
    pressed = lambda frame: policy._on_dialogue(replace(s, frame=frame), screen, 'dialogue', None)[0].button
    policy.recover_stall(s)
    policy.goal = Goal(key, 'Goal', 'Goal')
    assert pressed(36001) == 'b'
    # The next text belongs to the goal again, and so does one after a reload took the frame back.
    policy.goal = Goal('collect_hunt', 'Goal', 'Goal')
    assert pressed(36180) == 'a'
    policy.on_restore()
    assert pressed(20000) == 'a'


def test_the_detour_ends_without_a_press_when_the_walker_walked_off():
    action, detour = press((5, 8))
    assert action is None
    assert detour.excursion is None and detour.pending_social is None
