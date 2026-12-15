"""The battle backstop: one input repeated with no turn passing escalates B, A, run (wild only), then switch."""
import logging
import os
from types import SimpleNamespace

import pytest

from battle_fakes import symbol_reads
from pokesim.gen2.data import GameData
from pokesim.runtime.policy import Action


@pytest.fixture(scope='module', params=['gold', 'crystal'])
def real_data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


def member(**extra):
    return SimpleNamespace(**{'species': 107, 'level': 100, 'egg': False, 'hp': 244, 'max_hp': 277, **extra})


def battle(real_data, in_battle=1, party=None):
    """A policy in a battle that never advances: the fake memory never changes, so no turn passes. Its battle
    shortcuts report the task they were given."""
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    tasks = []

    def task(task, snapshot, mem):
        tasks.append(task)
        return Action(type(task).__name__, 8, 28)
    policy.battle_task = task
    snapshot = SimpleNamespace(in_battle=in_battle, party=party or [member(), member(species=68)])
    values = {'wCurBattleMon': 0, 'wBattleMonSpecies': 107, 'wEnemyMonSpecies': 32, 'wBattleType': 0}
    return policy, snapshot, values, tasks


def press(policy, snapshot, values, action, times):
    """The buttons the backstop lets through for ``action`` chosen ``times`` times in a row."""
    from pokesim.gen2.policy import still
    out = []
    for _ in range(times):
        mem = SimpleNamespace(byte=lambda name: values.get(name, 0))
        policy.reads = symbol_reads(mem)
        out.append(still.watch(policy, snapshot, mem, action).button)
    return out


def test_one_input_repeated_with_no_turn_passing_escalates_in_a_fixed_order(real_data):
    """The Gold run pressed Down at the no-PP refusal for 39 hours. Each time one input reaches the bound the
    battle step takes the next stage: B, then A, then a run in a wild battle, then a switch, then round again."""
    from pokesim.runtime.battle_still import BATTLE_STILL_INPUTS as N
    policy, snapshot, values, tasks = battle(real_data)
    buttons = press(policy, snapshot, values, Action('down', 8, 40), 5 * N)
    assert [index for index, button in enumerate(buttons) if button != 'down'] == [N - 1, 2 * N - 1, 3 * N - 1,
                                                                                    4 * N - 1, 5 * N - 1]
    assert [buttons[k * N - 1] for k in range(1, 6)] == ['b', 'a', 'Flee', 'Send', 'b']
    assert [type(task).__name__ for task in tasks] == ['Flee', 'Send'] and tasks[1].slot == 1
    assert policy.mode.startswith('Battle not advancing')


def test_a_battle_not_advancing_logs_its_first_escalation_and_its_counts_once_left(real_data, caplog):
    from pokesim.runtime.battle_still import BATTLE_STILL_INPUTS as N
    policy, snapshot, values, _ = battle(real_data)
    with caplog.at_level(logging.INFO, 'pokesim.runtime.battle_still'):
        press(policy, snapshot, values, Action('down', 8, 40), 4 * N)
        policy.battle_still.left()
        policy.battle_still.left()
    assert [record.getMessage() for record in caplog.records if record.name == 'pokesim.runtime.battle_still'] == [
        f'A battle is not advancing: the input down repeated {N} times with no turn passing, so the backstop takes b',
        'A battle that was not advancing was left after 4 escalations: b 1, a 1, run 1, switch 1']


def test_a_trainer_battle_is_never_run_from(real_data):
    from pokesim.runtime.battle_still import BATTLE_STILL_INPUTS as N
    policy, snapshot, values, tasks = battle(real_data, in_battle=2)
    buttons = press(policy, snapshot, values, Action('a', 8, 24), 3 * N)
    assert [buttons[k * N - 1] for k in range(1, 4)] == ['b', 'a', 'Send']
    assert [type(task).__name__ for task in tasks] == ['Send']


def test_a_foe_the_run_wants_is_never_run_from(real_data):
    """A shiny, a legendary or a hunt's target lost to a run may never be met again, and a few more minutes in a
    stuck battle cost only time. While the battle's latest catch verdict (policies.catch_watch) wants the foe, the
    round skips the run: B, A, then a switch."""
    from pokesim.runtime.battle_still import BATTLE_STILL_INPUTS as N
    policy, snapshot, values, tasks = battle(real_data)
    snapshot.box_counts, snapshot.pockets = (0,), {'balls': [(policy.data.items['ULTRA_BALL'], 5)]}
    policy.catch_watch.decided(snapshot, SimpleNamespace(catch=True, kind=None), 'no hunt')
    buttons = press(policy, snapshot, values, Action('down', 8, 40), 4 * N)
    assert [buttons[k * N - 1] for k in range(1, 5)] == ['b', 'a', 'Send', 'b']
    assert [type(task).__name__ for task in tasks] == ['Send']


def test_a_stage_that_cannot_be_taken_passes_to_the_next(real_data):
    """Alone in a trainer battle there is no run and no switch, so the round goes back to B."""
    from pokesim.runtime.battle_still import BATTLE_STILL_INPUTS as N
    policy, snapshot, values, tasks = battle(real_data, in_battle=2, party=[member(), member(hp=0), member(egg=True)])
    buttons = press(policy, snapshot, values, Action('down', 8, 40), 3 * N)
    assert [buttons[k * N - 1] for k in range(1, 4)] == ['b', 'a', 'b'] and not tasks


def test_a_turn_passing_starts_the_count_and_the_round_again(real_data):
    from pokesim.runtime.battle_still import BATTLE_STILL_INPUTS as N
    policy, snapshot, values, _ = battle(real_data)
    assert press(policy, snapshot, values, Action('down'), N)[-1] == 'b'
    assert set(press(policy, snapshot, values, Action('down'), N - 1)) == {'down'}
    values['wEnemyMonStatus'] = 8
    assert set(press(policy, snapshot, values, Action('down'), N - 1)) == {'down'}
    # The round starts over too, so the first stage after a turn is B again.
    assert press(policy, snapshot, values, Action('down'), 1) == ['b']


def test_inputs_that_take_turns_count_each(real_data):
    """A and B in turn, as a refusal closed with B and the refused move picked again with A would be."""
    from pokesim.runtime.battle_still import BATTLE_STILL_INPUTS as N
    policy, snapshot, values, _ = battle(real_data)
    buttons = []
    for _ in range(N):
        buttons += press(policy, snapshot, values, Action('a', 8, 40), 1)
        buttons += press(policy, snapshot, values, Action('b', 8, 24), 1)
    assert buttons[:-2] == ['a', 'b'] * (N - 1) and buttons[-2] == 'b' and policy.battle_still.fired['b'] == 1


def test_a_ball_thrown_is_a_turn_even_when_the_foe_does_nothing(real_data):
    """A catch against a foe that splashes changes no HP, PP or status, but the ball leaves the bag."""
    from pokesim.runtime.battle_still import BATTLE_STILL_INPUTS as N
    policy, snapshot, values, _ = battle(real_data)
    snapshot.items = ((5, 10),)
    assert set(press(policy, snapshot, values, Action('a'), N - 1)) == {'a'}
    snapshot.items = ((5, 9),)
    assert set(press(policy, snapshot, values, Action('a'), N - 1)) == {'a'}


def test_a_wait_counts_as_an_input(real_data):
    from pokesim.runtime.battle_still import BATTLE_STILL_INPUTS as N
    policy, snapshot, values, _ = battle(real_data)
    assert press(policy, snapshot, values, Action(None, 0, 24), N)[-1] == 'b'


def test_the_screen_guard_leaves_a_battle_to_the_backstop():
    """Two owners of a battle that is not advancing would disagree: the screen guard's back-out drops the plan and
    presses B three times, whatever stage the backstop is at. Outside a battle it backs out as before."""
    from pokesim.gen2.emulator import SCREEN_FRAMES
    from test_gen2_robustness import make_emulator
    shown = SimpleNamespace(valid=True, started=True, map_name='Route 29', in_battle=1)
    emu, guard, recoveries, reloads, _ = make_emulator(screen_frame=100000 - SCREEN_FRAMES, snapshot=shown)
    guard()
    assert not recoveries and not reloads
    emu, guard, recoveries, reloads, _ = make_emulator(screen_frame=100000 - SCREEN_FRAMES)
    guard()
    assert recoveries == [1]


def test_a_headless_run_leaves_a_battle_to_the_backstop_too():
    from pokesim.gen2.adapter import SCREEN_FRAMES, Gen2Adapter
    adapter = Gen2Adapter.__new__(Gen2Adapter)
    adapter.screen_key, adapter.screen_frame = None, 0
    backouts = []
    policy = SimpleNamespace(idle=lambda snapshot: False, backouts=0, recoveries=0, goal=None, screen=lambda: None,
                             recover=backouts.append)
    run = SimpleNamespace(policy=policy, frame=0)
    shown = SimpleNamespace(tiles=('',) * 18, map=0, x=0, y=0, in_battle=1)
    for run.frame in range(0, 3 * SCREEN_FRAMES, 24):
        adapter.after_step(run, shown)
    assert not backouts
    shown.in_battle = 0
    for run.frame in range(3 * SCREEN_FRAMES, 5 * SCREEN_FRAMES, 24):
        adapter.after_step(run, shown)
    assert backouts
