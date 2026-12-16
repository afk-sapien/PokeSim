"""A wild foe a Gen II catch rule wants gets the same answer from the FIGHT menu and the move list: a ball, or the
gentle hit that weakens it. Never the strongest attack. A refused Throw waits out its block and asks again, and only
a second refusal in the same battle runs from an ordinary foe."""
import logging
import os
from types import SimpleNamespace

import pytest

from battle_fakes import fight
from pokesim.gen2.data import GameData
from pokesim.runtime.policy import Action

TANGELA, SNORLAX = 114, 143
QUICK_ATTACK, TACKLE = 98, 33


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real_data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


def member(species, level, moves, stats, hp):
    return SimpleNamespace(species=species, level=level, moves=moves, pp=tuple(30 if move else 0 for move in moves),
                           stats=stats, hp=hp, max_hp=hp, status=0, egg=False, held_item=0)


# A level 57 Meganium with one attack, Tackle, which could knock out the target, so a catch throws at once.
STRONG = member(154, 57, (TACKLE, 0, 0, 0), (191, 110, 110, 100, 100, 100), 191)
# A Pidgey whose only attack is Quick Attack, a priority hit too gentle to knock out a Tangela.
GENTLE = member(16, 14, (QUICK_ATTACK, 0, 0, 0), (35, 20, 18, 25, 18, 18), 35)


def meeting(real_data, species, party, text, owned=(), shiny=False):
    """A policy and a wild battle with ``species`` at full HP and 20 Ultra Balls in the bag, on the screen ``text``.
    Each Core shortcut answers with its key unless the game refused it recently."""
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    policy.battle_task = lambda task, snapshot, mem: (
        SimpleNamespace(button=task.key()) if policy.allowed(task, snapshot) else None)
    policy.needed_move = lambda snapshot: 0
    policy.remedy = lambda *args, **kwargs: False
    snapshot = SimpleNamespace(party=party, stored=(), text=text, tiles=(), map=real_data.map_ids['ROUTE_36'],
        in_battle=1, enemy_species=species, enemy_hp=60, enemy_max_hp=60, enemy_level=30, owned=set(owned),
        can_catch=True, badges=65535, money=10000, items=(), pockets={'balls': [(real_data.items['ULTRA_BALL'], 20)]},
        bug_contest=False, box_counts=(0,) * 14, enemy_shiny=shiny, roamers=(), event=lambda name: False)
    cursor = {'wMenuCursorX': 1, 'wMenuCursorY': 1}
    mem = SimpleNamespace(byte=lambda name: cursor.get(name, 0), word=lambda name: 40,
                          read=lambda name, size: bytes(size))
    return policy, snapshot, mem


# The move list as the cartridge draws it, with the info box of the move under the cursor.
MOVE_LIST = 'TACKLE\n-\n-\n-\nTYPE/\n NORMAL'


def refuse_throw(policy, real_data, at):
    """The game refused the Throw shortcut at frame ``at``, so it is blocked for a minute from then."""
    from pokesim.runtime.supervision import REFUSED_SHORTCUT
    policy.clock = at
    policy.blocked[('Throw', real_data.items['ULTRA_BALL'])] = REFUSED_SHORTCUT.until(at)


def test_the_move_list_backs_out_to_the_menu_for_a_foe_that_gets_a_ball(real_data):
    # A blind A on the blank box after "Go!" landed on FIGHT and opened this list. The list answered with the
    # strongest attack, and a level 100 lead knocked out the level 10 target it had 20 Great Balls for.
    policy, snapshot, mem = meeting(real_data, TANGELA, (STRONG,), MOVE_LIST)
    assert fight(policy, snapshot, mem) == Action('b', 8, 24)


def test_the_move_list_still_attacks_a_foe_no_catch_rule_wants(real_data, monkeypatch):
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'quality_species', lambda policy: None)
    policy, snapshot, mem = meeting(real_data, TANGELA, (STRONG,), MOVE_LIST, owned={TANGELA})
    assert fight(policy, snapshot, mem) == Action('a', 8, 40)


def test_a_gentle_hit_lead_picks_its_gentle_hit_from_either_menu(real_data):
    policy, snapshot, mem = meeting(real_data, TANGELA, (GENTLE,), 'FIGHT')
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    policy, snapshot, mem = meeting(real_data, TANGELA, (GENTLE,), MOVE_LIST)
    assert fight(policy, snapshot, mem) == Action('a', 8, 40)


def test_a_refused_throw_waits_out_its_block_and_asks_again(real_data):
    policy, snapshot, mem = meeting(real_data, TANGELA, (STRONG,), 'FIGHT')
    refuse_throw(policy, real_data, 10_000)
    action = fight(policy, snapshot, mem)
    # The foe does nothing while the menu is open, so the wait costs time and nothing else.
    assert action.button is None and 0 < action.gap <= 3_600
    # Once the block ends the Throw is asked again.
    policy.clock = 13_600
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['ULTRA_BALL'])


def test_a_second_refusal_runs_from_an_ordinary_foe(real_data):
    policy, snapshot, mem = meeting(real_data, TANGELA, (STRONG,), 'FIGHT')
    refuse_throw(policy, real_data, 10_000)
    assert fight(policy, snapshot, mem).button is None
    refuse_throw(policy, real_data, 13_700)
    assert fight(policy, snapshot, mem).button == ('Flee',)


def test_a_refusal_before_the_battle_does_not_count(real_data):
    policy, snapshot, mem = meeting(real_data, TANGELA, (STRONG,), 'FIGHT')
    refuse_throw(policy, real_data, 10_000)
    policy.battle_began = 11_000
    assert fight(policy, snapshot, mem).button is None
    refuse_throw(policy, real_data, 13_700)
    assert fight(policy, snapshot, mem).button is None


@pytest.mark.parametrize('species, shiny', [(TANGELA, True), (SNORLAX, False)])
def test_a_shiny_or_one_time_foe_is_never_run_from(real_data, caplog, species, shiny):
    policy, snapshot, mem = meeting(real_data, species, (STRONG,), 'FIGHT', shiny=shiny)
    caplog.set_level(logging.INFO, logger='pokesim.gen2.policy.battle')
    for at in (10_000, 13_700, 17_400):
        refuse_throw(policy, real_data, at)
        action = fight(policy, snapshot, mem)
        assert action.button is None and action.gap > 0
    assert sum('refused Throw' in record.getMessage() for record in caplog.records) == 3
