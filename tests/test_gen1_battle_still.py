"""Red, Blue and Yellow: the game's refusals of a move, read from pret pokered's text, and the battle backstop.

The backstop is the one owner of a battle that is not advancing in all six games (runtime/battle_still.py): one input
repeated BATTLE_STILL_INPUTS times with no turn passing escalates B, then A, then a run in a wild battle, then a
switch.
"""
import logging
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pokecore.gen1 import W_ENEMY_MON

from pokesim.policies.battle import Decision
from pokesim.policies.strategic import StrategicPolicy, wait
from pokesim.runtime.battle_still import BATTLE_STILL_INPUTS as N
from pokesim.runtime.policy import Action, PolicyContext
from pokesim.screen import Screen, W_TILEMAP
from test_events import snap
from test_screen import fake_mem
from test_strategy import menu, mon

# The game's refusals of a move (pret pokered data/text/text_2.asm, _MoveNoPPText and _MoveDisabledText). Each is a
# prompt that PrintText draws in the battle text box over the move list, and A or B closes it before the game opens
# the list again (engine/battle/core.asm, SelectMenuItem .print, then jp MoveSelectionMenu).
NO_PP = ('No PP left for', 'this move!')
DISABLED = ('The move is', 'disabled!')


def refusal(lines):
    """The screen of a refusal: the move list's TYPE box above the text box that covers the list, and the prompt's
    ▼ in the corner."""
    memory = fake_mem({9: ' TYPE/', 10: '  NORMAL', 14: ' ' + lines[0], 16: ' ' + lines[1]})
    memory[W_TILEMAP + 16 * 20 + 18] = 0xEE
    return memory


@pytest.mark.parametrize('lines', [NO_PP, DISABLED])
def test_a_refused_move_reads_as_a_prompt_and_a_button_closes_it(lines):
    """In Red, Blue and Yellow the text box covers the list's cursor, so the refusal does not read as the list."""
    s = snap(in_battle=1, party=(mon(),))
    memory = refusal(lines)
    screen = Screen(memory)
    assert screen.cursor is None and screen.kind(s) == 'dialogue'
    policy = StrategicPolicy(1)
    policy.intent = Decision('fight', 1, reason='Use Growl')
    assert policy._dispatch(s, screen, 'dialogue', memory)[0].button in ('a', 'b')
    assert policy.intent is None
    # The game opens the move list again.
    listing = menu({13: '      TACKLE', 14: '      GROWL'}, (5, 13), 1, (5, 12))
    assert Screen(listing).kind(s) == 'moves'
    assert policy._dispatch(s, Screen(listing), 'moves', listing)[0].button == 'b'


def test_a_safari_ball_thrown_is_a_turn():
    # The bag holds no Safari Balls, and nothing else in the battle changes when one misses.
    from pokecore.gen1 import W_NUM_SAFARI_BALLS
    from pokesim.policies.still import turn_key
    s, memory = snap(in_battle=1, battle_type=2, party=(mon(),)), fake_mem({})
    memory[W_NUM_SAFARI_BALLS] = 30
    before = turn_key(s, memory)
    memory[W_NUM_SAFARI_BALLS] = 29
    assert turn_key(s, memory) != before


def stuck(button='a', in_battle=1, party=(mon(), mon())):
    """A Red battle whose plan answers every step with ``button`` (None for a wait), and the runs and switches it
    takes, each answered with a press."""
    policy = StrategicPolicy(1)
    taken = []
    policy._step = lambda ctx: wait() if button is None else [Action(button, 6, 12)]

    def run(s):
        taken.append('run')
        return [Action('down', 8, 36)]

    def start(s, machine, key, purpose, on_done=None):
        taken.append((machine.kind, machine.slot))
        return [Action('a', 8, 36)]
    policy._run, policy._start_shortcut = run, start
    s = snap(in_battle=in_battle, battle_type=0, enemy_species=0x24, enemy_level=5, party=party, items=((4, 5),))
    memory = fake_mem({})
    memory[W_ENEMY_MON + 2] = 20
    return policy, s, memory, taken


def press(policy, s, memory, count):
    return [policy.step(PolicyContext(s, 0, memory))[0].button for _ in range(count)]


def test_one_input_repeated_with_no_turn_escalates_b_a_run_switch_in_a_wild_battle():
    policy, s, memory, taken = stuck()
    sent = press(policy, s, memory, 5 * N)
    assert [sent[n * N - 1] for n in range(1, 6)] == ['b', 'a', 'down', 'a', 'b']
    assert sent.count('b') == 2 and taken == ['run', ('switch_pokemon', 1)]
    assert policy.battle_still.fired == Counter(b=2, a=1, run=1, switch=1)
    assert policy.mode == 'Battle not advancing: b'


def test_a_wait_repeated_with_no_turn_escalates_too():
    policy, s, memory, _ = stuck(button=None)
    assert press(policy, s, memory, N) == [None] * (N - 1) + ['b']


def test_a_trainer_battle_never_runs():
    policy, s, memory, taken = stuck()
    s = replace(s, in_battle=2, opponent=200 + 7)
    press(policy, s, memory, 4 * N)
    assert taken == [('switch_pokemon', 1)] and policy.battle_still.fired == Counter(b=2, a=1, switch=1)


def test_a_foe_the_run_wants_is_never_run_from():
    """A shiny, a legendary or a hunt's target lost to a run may never be met again, and a stuck battle costs only
    time."""
    policy, s, memory, taken = stuck()
    policy.catch_watch.decided(s, Decision('item', 1, catch=True), 'no hunt')
    sent = press(policy, s, memory, 4 * N)
    assert [sent[n * N - 1] for n in range(1, 5)] == ['b', 'a', 'a', 'b']
    assert taken == [('switch_pokemon', 1)] and policy.battle_still.fired == Counter(b=2, a=1, switch=1)
    # A catch rule that runs from the foe itself gives the catch up.
    policy, s, memory, taken = stuck()
    policy.catch_watch.decided(s, Decision('run', catch=True), 'no hunt')
    press(policy, s, memory, 3 * N)
    assert taken == ['run']


def test_a_last_member_standing_cycles_the_buttons_and_the_run():
    policy, s, memory, taken = stuck(party=(mon(), mon(hp=0)))
    sent = press(policy, s, memory, 4 * N)
    assert [sent[n * N - 1] for n in range(1, 5)] == ['b', 'a', 'down', 'b'] and taken == ['run']
    policy, s, memory, taken = stuck(party=(mon(),))
    s = replace(s, in_battle=2, opponent=200 + 7)
    sent = press(policy, s, memory, 3 * N)
    assert [sent[n * N - 1] for n in range(1, 4)] == ['b', 'a', 'b'] and taken == []


def test_a_turn_passing_restarts_the_count_and_the_order():
    policy, s, memory, _ = stuck()
    assert press(policy, s, memory, N)[-1] == 'b'
    press(policy, s, memory, N - 1)
    # The foe takes damage, so a turn passed.
    memory[W_ENEMY_MON + 2] -= 1
    assert press(policy, s, memory, N - 1) == ['a'] * (N - 1)
    assert press(policy, s, memory, 1) == ['b']


def test_a_ball_thrown_is_a_turn_even_when_the_foe_does_nothing():
    policy, s, memory, _ = stuck()
    press(policy, s, memory, N - 1)
    s = replace(s, items=((4, 4),))
    assert press(policy, s, memory, N - 1) == ['a'] * (N - 1)


def test_a_battle_not_advancing_logs_its_first_escalation_and_its_counts_once_left(caplog):
    """A battle that never ends must still show in the log."""
    policy, s, memory, _ = stuck()
    with caplog.at_level(logging.INFO, 'pokesim.runtime.battle_still'):
        press(policy, s, memory, 3 * N)
        press(policy, replace(s, in_battle=0), memory, 2)
        press(policy, s, memory, N - 1)
        press(policy, replace(s, in_battle=0), memory, 1)
    assert [record.getMessage() for record in caplog.records if record.name == 'pokesim.runtime.battle_still'] == [
        f'A battle is not advancing: the input a repeated {N} times with no turn passing, so the backstop takes b',
        'A battle that was not advancing was left after 3 escalations: b 1, a 1, run 1, switch 0']


def test_leaving_the_battle_clears_the_count():
    policy, s, memory, _ = stuck()
    press(policy, s, memory, N - 1)
    press(policy, replace(s, in_battle=0), memory, 1)
    assert press(policy, s, memory, N - 1) == ['a'] * (N - 1)


def test_an_escalation_drops_the_plan_that_repeated_the_input():
    policy, s, memory, _ = stuck()
    policy.shortcut = SimpleNamespace(cancel=Mock(), active=False)
    press(policy, s, memory, N - 1)
    policy.intent = Decision('fight', 1, reason='Use Growl')
    press(policy, s, memory, 1)
    assert policy.intent is None and policy.shortcut.cancel.called


def test_the_screen_back_out_stands_down_in_battle_for_the_backstop():
    """The screen back-out presses B after 1800 frames, and the backstop owns a battle that is not advancing."""
    policy = StrategicPolicy(1)
    s = snap(in_battle=1, battle_type=0, enemy_species=0x24, enemy_level=5, party=(mon(), mon()))
    listing = menu({13: '      TACKLE', 14: '      GROWL'}, (5, 13), 1, (5, 12))
    for frame in (0, 100, 2000):
        policy.step(PolicyContext(replace(s, frame=frame), frame, listing))
    assert policy.backouts == 0 and policy.backed_out is None
    policy = StrategicPolicy(1)
    party = menu({1: ' BULBASAUR', 3: ' BULBASAUR'}, (0, 1), 0, (0, 1))
    assert Screen(party).kind(replace(s, in_battle=0)) == 'party'
    for frame in (0, 100, 2000):
        policy.step(PolicyContext(replace(s, frame=frame, in_battle=0), frame, party))
    assert policy.backouts == 1 and policy.backed_out[:2] == ('party', 'screen unchanged')


def test_a_finished_menu_shortcut_counts_as_movement_on_a_screen_that_looks_the_same():
    """Five releases in a row show one PC screen for more than 1800 frames."""
    policy = StrategicPolicy(1)
    party = menu({1: ' BULBASAUR', 3: ' BULBASAUR'}, (0, 1), 0, (0, 1))
    s = snap(party=(mon(), mon()))
    for frame in (0, 1000, 2000, 3000):
        policy.shortcut = SimpleNamespace(active=True, step=lambda *_: None, last=SimpleNamespace(completed=True), cancel=Mock(),
                                          machine=None)
        policy._before_planning(replace(s, frame=frame), Screen(party), 'party', PolicyContext(s, frame, party))
        policy.shortcut.active = False
        assert policy._recover_stuck(replace(s, frame=frame + 900), 'party') is None
    assert policy.backouts == 0
