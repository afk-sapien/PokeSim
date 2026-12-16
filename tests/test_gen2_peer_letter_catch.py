"""A linked adventure's request for a Gen II copy reaches the battle as one question: would the PC keep this
copy (release.keeps_another)? The battle no longer counts held copies against the demand itself, so a hunt
that opened for a missing Unown letter throws at that letter even when two other letters are held."""
import os
from types import SimpleNamespace

import pytest

from battle_fakes import fight
from pokesim.gen2.data import GameData

UNOWN = 201
# DV bytes for Unown A, B and C (pret GetUnownLetter): (attack, defense, speed, special) nibbles.
LETTER_A, LETTER_B = (0, 0, 0, 0, 0), (0, 0, 0, 4, 4)
LETTER_C_BYTES = bytes([0x02, 0x20])


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real_data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


def member(species, level, moves, stats, hp, position):
    return SimpleNamespace(species=species, level=level, moves=moves, pp=tuple(30 if move else 0 for move in moves),
                           stats=stats, hp=hp, max_hp=hp, status=0, egg=False, box=None, position=position,
                           trainer_id=1, dvs=(15,) * 5, experience=1_000_000, stat_exp=(0,) * 5, held_item=0,
                           friendship=70, shiny=False, name=str(species))


def boxed(species, position, dvs):
    return SimpleNamespace(species=species, level=20, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0), egg=False, box=0,
                           position=position, trainer_id=4321, dvs=dvs, experience=8000, stat_exp=(0,) * 5,
                           held_item=0, friendship=70, shiny=False, name=str(species))


def meeting(real_data, demand):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    policy.demand = dict(demand)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.move_score = lambda *args: 1
    policy.remedy = lambda *args, **kwargs: False
    lead = member(154, 57, (34, 15, 0, 0), (191, 110, 110, 100, 100, 100), 191, 0)
    snapshot = SimpleNamespace(party=(lead,), stored=(boxed(UNOWN, 0, LETTER_A), boxed(UNOWN, 1, LETTER_B)),
        text='FIGHT', tiles=(), map=real_data.map_ids['ROUTE_36'], in_battle=1, enemy_species=UNOWN, enemy_hp=60,
        enemy_max_hp=60, enemy_level=30, owned=set(range(1, 252)), can_catch=True, badges=65535, money=10000, items=(),
        pockets={'balls': [(real_data.items['ULTRA_BALL'], 20)]}, bug_contest=False, box_counts=(2,) + (0,) * 13,
        active_box=0, hall_of_fame_count=1, daycare=(None, None), event=lambda name: False)
    mem = SimpleNamespace(byte=lambda name: 1 if name in {'wMenuCursorX', 'wMenuCursorY'} else 0,
                          word=lambda name: 40,
                          read=lambda name, size: LETTER_C_BYTES if name.endswith('DVs') else bytes(size))
    return policy, snapshot, mem


@pytest.mark.parametrize('asking', [1, 2])
def test_a_peer_unown_hunt_that_opens_meets_a_battle_that_throws(real_data, asking):
    from pokesim.gen2.collection import hunt_wanted, peer_wanted
    policy, snapshot, mem = meeting(real_data, {UNOWN: asking})
    assert peer_wanted(policy, snapshot, UNOWN) and hunt_wanted(policy, snapshot)(UNOWN)
    assert fight(policy, snapshot, mem).button[0] == 'Throw'
