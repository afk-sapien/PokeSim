"""An open menu or a talk keeps the journey goal it began under, except where a Pokémon could be lost.

The plan used to be asked on every menu and talk step. A release or an in-game trade cannot be undone, so
those still ask it on every step until the Pokémon is gone, the step that presses YES included.
"""
from types import SimpleNamespace

import pytest

from pokesim.gen2.menus import Release
from pokesim.gen2.policy import Goal, Policy
from pokesim.runtime.policy import PolicyContext
from pokecore.textmatch import ScreenText
from tests.test_gen2_battle_start import Cartridge, policy_on_route
from tests.test_gen2_robustness import screen_memory

HEAL = Goal('heal', 'Restore the team at a Pokémon Center', 'VIOLET_POKECENTER_1F', 3, 3, 'up')
SPARE = dict(species=141, trainer_id=4321, dvs=(3, 4, 5, 6, 7))
MAP = [' ' * 20] * 18
QUESTION = [*[' ' * 20] * 7, *['              ┌────┐', '              │▶YES│', '              │ NO │', '              └────┘'],
            ' ' * 20, '┌──────────────────┐', '│Release it?       │', *['│                  │'] * 3, '└──────────────────┘']


class Presser:
    """A menu machine that answers every screen with A, so it says YES to a question."""

    def step(self, memory, ui=None):
        return 'a'


def show(snapshot, rows):
    snapshot.tiles, snapshot.text = tuple(rows), ScreenText('\n'.join(rows))


def step(policy, snapshot, memory):
    return policy.step(PolicyContext(snapshot, policy.clock, memory))[0]


def releasing(data, monkeypatch, protect_at):
    """A policy with a release open on its YES or NO question, and a plan whose ``protect_at``-th ask from
    now protects the spare."""
    from pokesim.gen2 import release
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    snapshot.stored, snapshot.active_box = (SimpleNamespace(box=2, position=7, egg=False, **SPARE),), 2
    asks = []

    def journey(snapshot, mem):
        asks.append(1)
        return Goal('collection_wait', 'Wait', 'SILVER_CAVE_ROOM_2', 7, 7)
    policy.journey = journey
    monkeypatch.setattr(release, 'may_release', lambda *args: len(asks) < protect_at)
    policy.menu = Release(2, 7, [141, 4321, [3, 4, 5, 6, 7]])
    policy.menu.machine = Presser()
    show(snapshot, QUESTION)
    return policy, snapshot, asks


def test_a_pokemon_protected_after_the_release_menu_opened_is_not_released(data, monkeypatch):
    policy, snapshot, asks = releasing(data, monkeypatch, protect_at=3)
    question = screen_memory(QUESTION, data.game)
    # The first two steps release as planned. The third ask protects the spare, on the step that would say YES.
    assert [step(policy, snapshot, question).button for _ in range(4)] == ['a', 'a', 'b', 'b']
    assert policy.blocked[policy.task_key(Release(2, 7))] > policy.clock
    # B closes the menus and the task ends, with nothing released.
    show(snapshot, MAP)
    overworld = screen_memory(MAP, data.game)
    assert [step(policy, snapshot, overworld).button for _ in range(2)] == [None, None]
    assert policy.menu is None


def test_a_release_asks_the_plan_on_every_step_until_the_pokemon_is_gone(data, monkeypatch):
    policy, snapshot, asks = releasing(data, monkeypatch, protect_at=100)
    question = screen_memory(QUESTION, data.game)
    for _ in range(3):
        step(policy, snapshot, question)
    assert len(asks) == 3
    # The rest of the text runs to its end under the kept goal, and the rule is not asked about an empty slot.
    snapshot.stored = ()
    assert [step(policy, snapshot, question).button for _ in range(2)] == ['a', 'a']
    assert len(asks) == 3


def test_a_pokemon_protected_while_the_trade_asks_is_not_handed_over(data, monkeypatch):
    from pokesim.gen2.npc_trades import Trade
    from tests.test_gen2_npc_trades import KYLE, mon
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    partner = mon(69, dvs=(8, 5, 6, 7, 8))
    snapshot.party, snapshot.stored, snapshot.active_box = (mon(155), partner), (), 0
    show(snapshot, QUESTION)
    policy.collection['npc_trade'] = KYLE.index
    asks = []

    def journey(snapshot, mem):
        asks.append(1)
        if len(asks) == 3:
            policy.collection['breeding'] = {'parents': [[partner.trainer_id, list(partner.dvs)]]}
        return Goal('collection_wait', 'Wait', 'SILVER_CAVE_ROOM_2', 7, 7)
    policy.journey = journey
    policy.menu = Trade(1, KYLE.index)
    assert [step(policy, snapshot, screen_memory(QUESTION, data.game)).button for _ in range(4)] == ['a', 'a', 'b', 'b']


@pytest.mark.parametrize('protected', [False, True])
def test_a_trade_preparation_asks_the_plan_before_each_press_of_its_release(data, monkeypatch, protected):
    from pokesim.gen2 import preparation, release
    from pokesim.play_clock import PlayClock
    monkeypatch.setattr(preparation, 'update_world', lambda regions, snapshot: None)
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    policy.in_league = lambda snapshot: False
    policy.nav.collision = lambda *args: None
    policy.nav.regions.observe = lambda *args: None
    snapshot.stored, snapshot.active_box = (SimpleNamespace(box=2, position=7, egg=False, **SPARE),), 2
    snapshot.box_counts = (20,) * 14
    show(snapshot, QUESTION)
    asks = []

    def journey(snapshot, mem):
        asks.append(1)
        policy.menu = object()
    policy.journey = journey
    monkeypatch.setattr(release, 'may_release', lambda *args: not (protected and len(asks) >= 2))
    emu = SimpleNamespace(policy=policy, data=data, pb=SimpleNamespace(memory=screen_memory(QUESTION, data.game)),
                          frame=10, play_clock=PlayClock())
    monkeypatch.setattr(preparation, 'stack_pointer', lambda pb: 0xDFF0)
    prep = preparation.Preparation(emu, {'started_frame': 0, 'protect': [], 'wished': []})
    prep.menu = Release(2, 7, [141, 4321, [3, 4, 5, 6, 7]])
    prep.menu.machine = Presser()
    presses = [prep.advance(snapshot).button for _ in range(3)]
    assert presses == (['a', 'b', 'b'] if protected else ['a', 'a', 'a'])
    # Once it backs out nothing can be lost, so the plan is not asked again.
    assert len(asks) == (2 if protected else 3)
    assert policy.menu is None


def talking(data, monkeypatch):
    """A policy one step into its journey, now facing a textbox that no answer closes."""
    policy, snapshot, _, planned = policy_on_route(data, monkeypatch)
    policy.heal.offer = lambda policy, snapshot: (None, None)
    policy.unknown_yes_no = lambda snapshot: None
    policy.pick = policy.goal = Goal('collection_hunt', 'Hunt', 'SILVER_CAVE_ROOM_2', 8, 7)
    snapshot.script_running, snapshot.map_name = 255, 'Silver Cave'
    return policy, snapshot, planned, Cartridge(data, wScriptRunning=255, wMapWidth=20)


def test_a_talk_keeps_the_goal_it_began_under(data, monkeypatch):
    policy, snapshot, planned, memory = talking(data, monkeypatch)
    began = policy.goal
    for _ in range(5):
        step(policy, snapshot, memory)
    assert policy.goal is began and planned == []


def test_a_heal_still_takes_over_a_talk_and_the_goal_under_it_stays(data, monkeypatch):
    policy, snapshot, planned, memory = talking(data, monkeypatch)
    began = policy.goal
    step(policy, snapshot, memory)
    policy.heal.offer = lambda policy, snapshot: (HEAL, None)
    for _ in range(2):
        step(policy, snapshot, memory)
        assert policy.goal is HEAL and policy.pick is began
    assert planned == []


def test_a_talk_that_never_closes_still_trips_its_guard(data, monkeypatch):
    policy, snapshot, planned, memory = talking(data, monkeypatch)
    buttons = [step(policy, snapshot, memory).button for _ in range(Policy.TALK_FAIL_FRAMES)]
    assert buttons[Policy.TALK_STALL_FRAMES] == 'b'
    assert policy.failure is None and planned == []
    step(policy, snapshot, memory)
    assert 'made no progress' in policy.failure


def test_a_menu_that_never_closes_still_trips_its_guard(data, monkeypatch):
    policy, snapshot, planned, memory = talking(data, monkeypatch)
    snapshot.script_running = 0
    policy.menu = type('Endless', (), {'step': lambda self, snapshot, mem: 'a'})()
    for _ in range(policy.MENU_STEP_LIMIT):
        step(policy, snapshot, memory)
    assert policy.failure is None and planned == []
    step(policy, snapshot, memory)
    assert 'made no progress' in policy.failure


def test_a_reload_into_a_menu_plans_afresh(data, monkeypatch):
    policy, snapshot, planned, memory = talking(data, monkeypatch)
    policy.on_restore()
    policy.nav.observe = lambda snapshot, interrupted=False: None
    step(policy, snapshot, memory)
    assert planned == [10]
