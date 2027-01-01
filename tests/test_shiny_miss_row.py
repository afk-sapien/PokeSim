"""A met wild shiny that is not caught leaves one journal row that says why.

The battle id in the row is the frame the shiny was first seen. A watch that did not see the battle begin,
such as one started by a worker restart inside the battle, writes no row.
"""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokecore.gen1 import W_ENEMY_MON

LEFT = 'it can leave a battle on its own'
QUIET = 'the battle ended with no catch, no knockout and no run'


def shiny(**changes):
    from test_events import snap
    from test_strategy import mon

    from pokesim.strategy_data import ITEMS
    me = mon(level=100, hp=300, max_hp=300, moves=(33,), pp=(35,))
    base = dict(party=(me,), in_battle=1, enemy_species=84, enemy_shiny=True, frame=5000,
                items=((ITEMS['POKE_BALL'], 4),))
    return snap(**{**base, **changes})


def gen1_emulator(foe_hp=30, foe_moves=(33, 0, 0, 0), hooked=True):
    from pokesim.emulator import Emulator
    emu = Emulator.__new__(Emulator)
    emu.manual_mode, emu.paused, emu._autosave, emu._handle_events = False, False, Mock(), Mock()
    emu.catch_tracker = SimpleNamespace(supported=hooked, caught=0)
    emu.policy = SimpleNamespace(runs=0, reserve_refused=False)
    emu.pb = SimpleNamespace(memory=bytearray(0x10000))
    set_foe(emu, foe_hp, foe_moves)
    return emu


def set_foe(emu, hp, moves=None):
    memory = emu.pb.memory
    memory[W_ENEMY_MON + 1:W_ENEMY_MON + 3] = hp.to_bytes(2, 'big')
    if moves is not None:
        memory[W_ENEMY_MON + 8:W_ENEMY_MON + 12] = bytes(moves)


def gen1_ending_move():
    from pokesim.strategy_data import MOVES
    return min(mid for mid, move in MOVES.items() if move.get('effect') == 'SWITCH_AND_TELEPORT_EFFECT')


def rows(emu):
    return [call[0][0][0] for call in emu._handle_events.call_args_list]


def begin(met):
    """The decision before ``met``'s battle, so the watch sees it begin."""
    return replace(met, frame=met.frame - 60, in_battle=0, enemy_shiny=False)


def moved(snapshot, frames=60):
    """A later decision out of battle with the player one step on, which rules out a blackout."""
    return replace(snapshot, frame=snapshot.frame + frames, x=snapshot.x + 1)


def test_gen1_a_shiny_gets_the_master_ball_last_and_never_while_a_legendary_is_missing():
    from test_strategy import mon

    from pokesim.policies.battle import choose_battle, shiny_refusal
    from pokesim.strategy_data import ITEMS
    me = mon(level=100, hp=300, max_hp=300, moves=(33,), pp=(35,))
    foe = mon(level=5, hp=15, max_hp=15, moves=(), pp=())
    master, poke = (ITEMS['MASTER_BALL'], 1), (ITEMS['POKE_BALL'], 4)
    # A legendary is still missing, so its goal still wants the Master Ball.
    kept = shiny(items=(master,))
    assert choose_battle(kept, me, foe, 0).kind == 'run'
    assert shiny_refusal(kept) == 'only the Master Ball, kept for a legendary'
    free = replace(kept, owned=frozenset({1, 144, 145, 146, 150}))
    choice = choose_battle(free, me, foe, 0)
    assert (choice.kind, choice.index) == ('item', 0), choice
    assert shiny_refusal(free) is None
    choice = choose_battle(replace(free, items=(master, poke)), me, foe, 0)
    assert (choice.kind, choice.index) == ('item', 1), choice


def test_gen1_a_shiny_the_reserve_refuses_names_the_reserve(monkeypatch):
    from pokesim.policies import strategic
    from pokesim.policies.strategic import StrategicPolicy
    met = shiny()
    policy = StrategicPolicy.__new__(StrategicPolicy)
    policy.catch_rating = lambda snapshot: None
    monkeypatch.setattr(strategic, 'reserve_allows', lambda *args: False)
    assert not policy._reserve(met, met.enemy_species, bytearray(0x10000))()
    assert policy.reserve_refused
    emu = gen1_emulator()
    emu.policy = policy
    emu._report_missed_shiny(begin(met))
    assert emu._report_missed_shiny(met)
    event, = rows(emu)
    assert event.title == 'Shiny Pikachu could not be caught: the last free slot is kept for a better copy'


def test_the_row_names_the_balls_by_class_when_met_and_the_battle():
    from pokesim.events import LOW
    from pokesim.strategy_data import ITEMS
    emu = gen1_emulator()
    met = shiny(frame=4321, items=((ITEMS['MASTER_BALL'], 1),))
    emu._report_missed_shiny(begin(met))
    assert emu._report_missed_shiny(met)
    event, = rows(emu)
    assert (event.type, event.priority) == ('shiny_missed', LOW)
    assert event.title == 'Shiny Pikachu could not be caught: only the Master Ball, kept for a legendary'
    assert 'Bag when met: 0 balls and 1 Master Ball.' in event.body
    assert 'Battle id 4321.' in event.body


@pytest.mark.parametrize('thrown,reason', [(1, 'the only ball thrown'), (4, 'all 4 balls thrown')])
def test_gen1_a_bag_the_battle_emptied_names_the_balls_thrown(thrown, reason):
    from pokesim.strategy_data import ITEMS
    emu = gen1_emulator()
    met = shiny(items=((ITEMS['POKE_BALL'], thrown),))
    emu._report_missed_shiny(begin(met))
    assert not emu._report_missed_shiny(met)
    assert emu._report_missed_shiny(replace(met, frame=met.frame + 600, items=()))
    event, = rows(emu)
    assert event.title == f'Shiny Pikachu could not be caught: {reason}'
    assert f'It could not be caught: {reason}.' in event.body


def test_a_battle_that_wrote_a_catch_writes_no_miss_row():
    emu = gen1_emulator()
    met = shiny()
    emu._report_missed_shiny(begin(met))
    assert not emu._report_missed_shiny(met)
    # The last ball caught it, and the battle's closing text still shows the shiny with an empty bag.
    emu.catch_tracker.caught += 1
    emu._report_missed_shiny(replace(met, frame=met.frame + 60, items=()))
    over = replace(met, frame=met.frame + 120, in_battle=0, enemy_shiny=False)
    emu._report_missed_shiny(over)
    emu._report_missed_shiny(moved(over))
    assert rows(emu) == []


@pytest.mark.parametrize('ends', [True, False], ids=['ending-move', 'plain'])
def test_gen1_a_shiny_caught_by_a_ball_writes_no_row(ends):
    """The ball sets wCapturedMonSpecies before the caught text, which ends the wild shiny read (pokecore
    snapshot.wild_shiny), and the capture hook counts the catch only at ItemUseBall.done, after that
    text. So a decision during the text sees a wild battle with no shiny in it and no catch yet."""
    from pokecore.gen1 import W_CAPTURED_MON_SPECIES, W_ENEMY_DVS, W_IS_IN_BATTLE

    from pokesim.ram import W_BAG_ITEMS, W_NUM_BAG_ITEMS, W_X, read_snapshot
    from pokesim.strategy_data import ITEMS
    emu = gen1_emulator(foe_moves=(gen1_ending_move() if ends else 33, 33, 0, 0))
    memory, frames = emu.pb.memory, iter(range(5000, 6000, 60))
    memory[W_NUM_BAG_ITEMS] = 1
    memory[W_BAG_ITEMS:W_BAG_ITEMS + 3] = bytes((ITEMS['POKE_BALL'], 4, 0xFF))

    def decide():
        return emu._report_missed_shiny(read_snapshot(memory, next(frames)))

    decide()
    memory[W_IS_IN_BATTLE], memory[W_ENEMY_MON] = 1, 84
    memory[W_ENEMY_DVS:W_ENEMY_DVS + 2] = b'\xea\xaa'
    assert not decide()
    memory[W_CAPTURED_MON_SPECIES], memory[W_BAG_ITEMS + 1] = 84, 3
    assert not read_snapshot(memory, 5500).enemy_shiny
    decide()
    emu.catch_tracker.caught += 1
    memory[W_IS_IN_BATTLE] = memory[W_CAPTURED_MON_SPECIES] = 0
    decide()
    memory[W_X] += 1
    decide()
    decide()
    assert rows(emu) == []


@pytest.mark.parametrize('ends,reason', [(True, LEFT), (False, QUIET)])
def test_a_shiny_that_leaves_on_its_own_writes_one_row_after_the_battle(ends, reason):
    met = shiny()
    over = replace(met, frame=met.frame + 600, in_battle=0, enemy_shiny=False)
    emu = gen1_emulator(foe_moves=(gen1_ending_move() if ends else 33, 33, 0, 0))
    emu._report_missed_shiny(begin(met))
    assert not emu._report_missed_shiny(met)
    assert rows(emu) == []
    assert not emu._report_missed_shiny(over)
    # The row waits until a blackout is ruled out, here by the player moving on.
    assert rows(emu) == []
    assert not emu._report_missed_shiny(moved(over))
    assert not emu._report_missed_shiny(moved(over, 120))
    event, = rows(emu)
    assert event.title == f'Shiny Pikachu could not be caught: {reason}'
    assert 'Bag when met: 4 balls and 0 Master Balls.' in event.body
    assert f'Battle id {met.frame}.' in event.body


@pytest.mark.parametrize('kept_back', (False, True))
def test_a_shiny_of_the_safari_zone_that_got_away_writes_the_row_too(kept_back):
    from pokecore.gen1 import BATTLE_TYPE_SAFARI, W_NUM_SAFARI_BALLS
    met = shiny(battle_type=BATTLE_TYPE_SAFARI)
    emu = gen1_emulator()
    emu.pb.memory[W_NUM_SAFARI_BALLS] = 27
    emu._report_missed_shiny(begin(met))
    # RUN in the Safari menu is no shortcut, so the policy's count of runs never shows it.
    emu.policy.reserve_refused = kept_back
    emu._report_missed_shiny(met)
    over = replace(met, frame=met.frame + 600, in_battle=0, enemy_shiny=False)
    emu._report_missed_shiny(over)
    emu._report_missed_shiny(moved(over))
    event, = rows(emu)
    assert event.title.endswith('the last free slot is kept for a better copy' if kept_back else LEFT)
    assert 'Bag when met: 27 balls and 0 Master Balls.' in event.body


@pytest.mark.parametrize('hp', [[0, 30], [0, 30, 0]], ids=['left', 'knocked out'])
def test_a_first_look_before_the_foes_hp_is_loaded_is_no_knockout(hp):
    met, emu = shiny(), gen1_emulator()
    emu._report_missed_shiny(begin(met))
    for look, value in enumerate(hp):
        set_foe(emu, value)
        emu._report_missed_shiny(replace(met, frame=met.frame + 60 * look))
    over = replace(met, frame=met.frame + 600, in_battle=0, enemy_shiny=False)
    emu._report_missed_shiny(over)
    emu._report_missed_shiny(moved(over))
    assert len(rows(emu)) == (len(hp) == 2)


def test_a_blackout_read_after_the_battle_mode_cleared_writes_no_left_row():
    """Gold, Silver and Crystal clear the battle mode before the party's hit points show the blackout
    (planning.losses.LastBattle), then heal the party and warp it to the last healing place."""
    from test_strategy import mon
    met = shiny()
    emu = gen1_emulator(foe_moves=(gen1_ending_move(), 0, 0, 0))
    cleared = replace(met, frame=met.frame + 600, in_battle=0, enemy_shiny=False)
    fainted = replace(cleared, frame=cleared.frame + 60, party=(mon(hp=0),))
    healed = replace(cleared, frame=fainted.frame + 300, map=2, x=3, y=4)
    for snapshot in (begin(met), met, cleared, fainted, healed, moved(healed)):
        emu._report_missed_shiny(snapshot)
    assert rows(emu) == []


def test_a_held_left_row_is_written_when_the_next_battle_begins():
    met = shiny()
    over = replace(met, frame=met.frame + 600, in_battle=0, enemy_shiny=False)
    emu = gen1_emulator(foe_moves=(gen1_ending_move(), 0, 0, 0))
    for snapshot in (begin(met), met, over, replace(over, frame=over.frame + 60)):
        emu._report_missed_shiny(snapshot)
    assert rows(emu) == []
    # A new battle at the same place: the player had control again, so no blackout followed.
    emu._report_missed_shiny(replace(over, frame=over.frame + 120, in_battle=1, enemy_species=16))
    event, = rows(emu)
    assert event.title == f'Shiny Pikachu could not be caught: {LEFT}'


@pytest.mark.parametrize('case', ['left', 'notice'])
def test_a_watch_that_did_not_see_the_battle_begin_writes_no_row(case):
    # A worker restart inside a caught shiny's closing text: the new watch's catch count already holds the catch.
    met = shiny(items=()) if case == 'notice' else shiny()
    over = replace(met, frame=met.frame + 600, in_battle=0, enemy_shiny=False)
    emu = gen1_emulator(foe_moves=(gen1_ending_move(), 0, 0, 0))
    for snapshot in (met, replace(met, frame=met.frame + 60), over, moved(over)):
        emu._report_missed_shiny(snapshot)
    assert rows(emu) == []


@pytest.mark.parametrize('case', ['run', 'reload', 'knockout', 'catch', 'blackout', 'notice', 'no hook'])
def test_no_left_row_when_the_battle_ended_another_way(case):
    from pokesim.strategy_data import ITEMS
    from test_strategy import mon
    met = shiny()
    over = replace(met, frame=met.frame + 600, in_battle=0, enemy_shiny=False)
    emu = gen1_emulator(foe_moves=(gen1_ending_move(), 0, 0, 0), hooked=case != 'no hook')
    emu._report_missed_shiny(begin(met))
    emu._report_missed_shiny(replace(met, items=()) if case == 'notice' else met)
    later = replace(met, frame=met.frame + 100)
    if case == 'run':
        emu.policy.runs += 1
    elif case == 'reload':
        # A reload went back to a save from before the shiny was met.
        over = replace(over, frame=met.frame - 1000)
    elif case == 'knockout':
        set_foe(emu, 0)
        emu._report_missed_shiny(later)
    elif case == 'catch':
        emu.catch_tracker.caught += 1
    elif case == 'blackout':
        emu._report_missed_shiny(replace(later, party=(mon(hp=0),)))
    elif case == 'notice':
        assert len(rows(emu)) == 1 and rows(emu)[0].title.endswith('no balls')
        over = replace(over, items=((ITEMS['POKE_BALL'], 4),))
    emu._report_missed_shiny(over)
    emu._report_missed_shiny(moved(over))
    assert len(rows(emu)) == (case == 'notice')


def test_gen2_a_shiny_the_reserve_refuses_names_the_reserve(real_data, monkeypatch):
    from battle_fakes import fight
    from test_shiny_ends_battle import gen2_memory

    from pokesim.gen2 import release
    from pokesim.gen2.policy import Policy
    data = real_data
    monkeypatch.setattr(release, 'reserve_allows', lambda *args: False)
    policy = Policy(data)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.remedy = lambda *args, **kwargs: False
    lead = SimpleNamespace(species=1, level=50, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0), held_item=0,
                           stats=(150, 60, 60, 60, 60, 60), hp=150, max_hp=150, status=0, egg=False)
    snapshot = SimpleNamespace(party=(lead,), stored=(), text='FIGHT', tiles=(), map=data.map_ids['ROUTE_34'],
                               in_battle=1, enemy_species=1, enemy_level=20, enemy_hp=60, enemy_max_hp=60,
                               owned={1}, can_catch=True, badges=65535, money=10000,
                               pockets={'balls': [(data.items['POKE_BALL'], 20)]}, box_counts=(0,) * 14,
                               active_box=0, roamers=(), enemy_shiny=True, bug_contest=False,
                               event=lambda name: False)
    mem = gen2_memory({'species': 1, 'hp': 60, 'stats': (30, 30, 30, 30, 30), 'moves': (33, 0, 0, 0),
                       'pp': (35, 0, 0, 0)})
    fight(policy, snapshot, mem)
    assert policy.shiny_missed == 'the last free slot is kept for a better copy'


def gen2_decide(emu, snapshot, moves=(33, 0, 0, 0)):
    """One decision in the loop's order: the policy's step, then the notice."""
    from pokecore.state import read_battle
    from pokesim.runtime.policy import Action, PolicyContext
    from test_gen2_battle_start import Cartridge
    memory = Cartridge(emu.data, wBattleMode=snapshot.in_battle, wEnemyMonSpecies=1, wEnemyMonLevel=20)
    bank, start = emu.data.symbols['wEnemyMonMoves']
    memory.values.update({(bank, start + i): move for i, move in enumerate(moves)})
    if snapshot.in_battle:
        assert read_battle(memory, emu.data.game).enemy.moves[:2] == moves[:2]
    emu.policy.battle = lambda *args: Action('a')
    emu.policy.step(PolicyContext(snapshot, snapshot.frame, memory))
    assert emu.policy.reads is None
    return emu._report_missed_shiny(snapshot)


def gen2_met(data, monkeypatch):
    """An emulator that saw a battle begin with a shiny that can end it, and the snapshot it met the shiny in."""
    from pokesim.gen2.emulator import Emulator
    from test_gen2_battle_start import policy_on_route
    ends = min(mid for mid, move in data.moves.items() if move.get('effect') == 'EFFECT_TELEPORT')
    emu = Emulator.__new__(Emulator)
    emu.manual_mode, emu.paused, emu._event = False, False, Mock()
    emu.data, emu.tracker = data, SimpleNamespace(caught=0)
    emu.policy, route, _, _ = policy_on_route(data, monkeypatch)
    met = later(route, 6990, in_battle=1, enemy_shiny=True, enemy_species=1, enemy_hp=60, battle_type=0,
                bug_contest=False, all_fainted=False, pockets={'balls': [(data.items['ULTRA_BALL'], 3)]},
                map=data.map_ids['ROUTE_34'], x=5, y=5, trainer_class=0, enemy_level=20)
    assert not emu._report_missed_shiny(later(met, -60, in_battle=0, enemy_shiny=False))
    assert not gen2_decide(emu, met, (ends, 33, 0, 0))
    return emu, met


def later(snapshot, frames, **changes):
    return SimpleNamespace(**{**vars(snapshot), 'frame': snapshot.frame + frames, **changes})


def gen2_rows(emu):
    return [call[0][0] for call in emu._event.call_args_list]


def test_gen2_a_shiny_that_leaves_on_its_own_writes_one_row(real_data, monkeypatch):
    emu, met = gen2_met(real_data, monkeypatch)
    over = later(met, 600, in_battle=0, enemy_shiny=False)
    assert not emu._report_missed_shiny(over)
    assert gen2_rows(emu) == []
    assert not emu._report_missed_shiny(later(over, 60, x=6))
    event, = gen2_rows(emu)
    assert event.title.endswith(f'could not be caught: {LEFT}')
    assert 'Bag when met: 3 balls and 0 Master Balls.' in event.body and 'Battle id 7000.' in event.body


def test_gen2_the_answer_for_one_shiny_is_not_carried_to_the_next(real_data, monkeypatch):
    emu, met = gen2_met(real_data, monkeypatch)
    # The next battle's foe knows no such move.
    emu._report_missed_shiny(later(met, 600, in_battle=0, enemy_shiny=False))
    gen2_decide(emu, later(met, 1200, x=6))
    emu._report_missed_shiny(later(met, 1800, in_battle=0, enemy_shiny=False, x=6))
    emu._report_missed_shiny(later(met, 1860, in_battle=0, enemy_shiny=False, x=7))
    first, second = gen2_rows(emu)
    assert first.title.endswith(LEFT) and second.title.endswith(QUIET)


@pytest.mark.parametrize('held,reason', [(3, 'all 3 balls thrown'), (0, 'no balls')])
def test_gen2_only_a_bag_empty_from_the_start_says_no_balls(real_data, monkeypatch, held, reason):
    emu, met = gen2_met(real_data, monkeypatch)
    emu._report_missed_shiny(later(met, 600, in_battle=0, enemy_shiny=False))
    emu._report_missed_shiny(later(met, 660, in_battle=0, enemy_shiny=False, x=6))
    emu._event.reset_mock()
    ball = real_data.items['ULTRA_BALL']
    emu.policy.shiny_missed = None if held else 'no balls'
    emu._report_missed_shiny(later(met, 1200, pockets={'balls': [(ball, held)] if held else []}))
    emu.policy.shiny_missed = 'no balls'
    assert emu._report_missed_shiny(later(met, 1800, pockets={'balls': []}))
    event, = gen2_rows(emu)
    assert event.title.endswith(f'could not be caught: {reason}')


def test_gen2_a_blackout_after_the_battle_mode_clears_writes_no_left_row(real_data, monkeypatch):
    # The battle mode clears first, then the party's hit points show the blackout under the whited-out text,
    # then the party is healed and warped (planning.losses.LastBattle).
    emu, met = gen2_met(real_data, monkeypatch)
    cleared = later(met, 600, in_battle=0, enemy_shiny=False)
    fainted = later(cleared, 60, all_fainted=True)
    healed = later(fainted, 300, all_fainted=False, map=real_data.map_ids['ROUTE_34'] + 1)
    for snapshot in (cleared, fainted, healed, later(healed, 60, x=6)):
        emu._report_missed_shiny(snapshot)
    assert gen2_rows(emu) == []
