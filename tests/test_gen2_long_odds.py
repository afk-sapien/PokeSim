"""A Gen II catch under 1 in 10 a throw weakens its target first, with a switch when the battler cannot,
and leaves a target nobody can weaken for later rather than spending its balls on it."""
from types import SimpleNamespace

import pytest

from battle_fakes import fight, reading, symbol_reads
from pokesim.planning.throws import THROW_BAR, gen2_throw

TANGELA, CHANSEY, SNORLAX, ELECTRODE, KINGLER, GASTLY, LUGIA = 114, 113, 143, 101, 99, 92, 249
QUICK_ATTACK = 98


def test_a_throw_follows_the_cartridge_formula():
    # Tangela's catch rate is 45. At full HP a Poké Ball meets a third of it, an Ultra Ball twice that.
    assert gen2_throw(45, 1, 60, 60, 0) == 16 / 256 < THROW_BAR
    assert gen2_throw(45, 2, 60, 60, 0) == 31 / 256 > THROW_BAR
    # Past 255 the cartridge quarters both HP values, and only sleep or freeze add 10.
    assert gen2_throw(45, 1, 200, 200, 0) == 16 / 256
    assert gen2_throw(45, 1, 60, 60, 2) == 26 / 256
    assert gen2_throw(45, 1, 60, 60, 64) == 16 / 256
    assert gen2_throw(255, 2, 1, 60, 2) == 1


def member(species, level, moves, stats, hp):
    return SimpleNamespace(species=species, level=level, moves=moves, pp=tuple(30 if move else 0 for move in moves),
                           stats=stats, hp=hp, max_hp=hp, status=0, egg=False)


# A Meganium whose every attack could knock the target out, and a Pidgey whose Tackle cannot.
LEAD = member(154, 57, (34, 15, 0, 0), (191, 110, 110, 100, 100, 100), 191)
HELPER = member(16, 14, (33, 0, 0, 0), (35, 20, 18, 25, 18, 18), 35)


def meeting(real_data, species, party, ball='POKE_BALL', hp=60):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.move_score = lambda *args: 1
    policy.remedy = lambda *args, **kwargs: False
    snapshot = SimpleNamespace(party=party, stored=(), text='FIGHT', tiles=(), map=real_data.map_ids['ROUTE_36'],
        in_battle=1, enemy_species=species, enemy_hp=hp, enemy_max_hp=60, enemy_level=30, owned=set(),
        can_catch=True, badges=65535, money=10000, items=(), pockets={'balls': [(real_data.items[ball], 20)]},
        bug_contest=False, box_counts=(0,) * 14, event=lambda name: False)
    mem = SimpleNamespace(byte=lambda name: 1 if name in {'wMenuCursorX', 'wMenuCursorY'} else 0,
                          word=lambda name: 40, read=lambda name, size: bytes(size))
    return policy, snapshot, mem


def test_a_long_shot_switches_to_a_member_that_can_weaken_it(real_data):
    policy, snapshot, mem = meeting(real_data, TANGELA, (LEAD, HELPER))
    assert fight(policy, snapshot, mem).button == ('Send', 1)


def test_a_member_the_target_knocks_out_in_one_hit_is_not_switched_in(real_data):
    policy, snapshot, mem = meeting(real_data, TANGELA, (LEAD, HELPER))
    mem.read = lambda name, size: bytes([33, 0, 0, 0]) if name == 'wEnemyMonMoves' else bytes(size)
    policy.move_score = lambda move, attacker, target: 40 if target.enemy_species == HELPER.species else 1
    assert fight(policy, snapshot, mem).button == ('Flee',)


def test_a_long_shot_nobody_can_weaken_is_left_for_a_new_move_member_or_ball(real_data):
    from pokesim.gen2.collection import deferred
    policy, snapshot, mem = meeting(real_data, TANGELA, (LEAD,))
    assert fight(policy, snapshot, mem).button == ('Flee',)
    assert deferred(policy, snapshot, TANGELA)
    # An Ultra Ball lifts the throw over 1 in 10, so the deferral ends and the balls go.
    policy, snapshot, mem = meeting(real_data, TANGELA, (LEAD,), ball='ULTRA_BALL')
    policy.collection['deferred'] = {str(TANGELA): 'before the Ultra Balls'}
    assert not deferred(policy, snapshot, TANGELA)
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['ULTRA_BALL'])


@pytest.mark.parametrize('balls, thrown, owned, stays', [
    # The last 3 balls stay. At 6% a throw 17 balls catch it 2 times in 3, and 5 one time in 4.
    (20, 0, True, True), (8, 0, True, False), (8, 1, True, True), (8, 0, False, True)])
def test_a_search_throws_at_the_one_it_is_for_when_all_its_balls_likely_catch_it(real_data, balls, thrown, owned, stays):
    from pokesim.gen2.policy.battle import LEAVE
    policy, snapshot, mem = meeting(real_data, TANGELA, (LEAD,))
    ball = real_data.items['POKE_BALL']
    snapshot.owned, snapshot.pockets = {TANGELA} if owned else set(), {'balls': [(ball, balls)]}
    policy.collection['target'] = {'species': TANGELA, 'method': 'grass', 'map': snapshot.map, 'level': 23, 'time': 'any'}
    policy.catch_watch.battle = {'balls': balls + thrown}
    policy.reads = symbol_reads(mem)
    assert (policy.long_odds(snapshot, TANGELA, 0, escape=True) is LEAVE) == (not stays)
    if not thrown:
        assert policy.leaves_wild(snapshot, TANGELA, 23) == (not stays)
    # One met by chance is left as before.
    policy.collection['target'] = None
    assert policy.long_odds(snapshot, TANGELA, 0, escape=True) is LEAVE


def test_the_one_a_person_asked_for_gets_throws_whatever_the_odds(real_data, monkeypatch):
    from pokesim.gen2 import requests
    from pokesim.gen2.policy import battle
    policy, snapshot, mem = meeting(real_data, TANGELA, (LEAD,))
    snapshot.owned, snapshot.pockets = {TANGELA}, {'balls': [(real_data.items['POKE_BALL'], 8)]}
    policy.collection['target'] = {'species': TANGELA, 'method': 'grass', 'map': snapshot.map, 'level': 23, 'time': 'any'}
    policy.reads = symbol_reads(mem)
    turn = SimpleNamespace(catch=True, leaves=False, trapped=False, weaken=None, partner=False, held=False, species=TANGELA,
                           can_escape=True, roaming=False)
    for asked, switch in ((None, battle.LEAVE), (requests.ANY, None)):
        monkeypatch.setattr(battle, 'match', lambda policy, snapshot, asked=asked: asked)
        assert policy._catch_switch(snapshot, turn, 0) == switch


def test_a_weakened_target_gets_throws_whatever_the_odds(real_data):
    # Chansey at 24 of 60 HP is still under 1 in 10 a Poké Ball, and nobody here can weaken it further.
    assert gen2_throw(30, 1, 24, 60, 0) < THROW_BAR
    policy, snapshot, mem = meeting(real_data, CHANSEY, (LEAD,), hp=24)
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['POKE_BALL'])


def test_a_one_time_encounter_always_gets_throws(real_data):
    policy, snapshot, mem = meeting(real_data, SNORLAX, (LEAD,))
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['POKE_BALL'])


def test_a_battle_a_map_script_started_always_gets_throws(real_data):
    # The story talks to each of the transmitter's Electrodes in the Mahogany hideout again until it is gone.
    assert gen2_throw(60, 1, 60, 60, 0) < THROW_BAR
    policy, snapshot, mem = meeting(real_data, ELECTRODE, (LEAD,))
    snapshot.map = real_data.map_ids['TEAM_ROCKET_BASE_B2F']
    mem.byte = lambda name: {'wMenuCursorX': 1, 'wMenuCursorY': 1, 'wBattleScriptFlags': 0x80}.get(name, 0)
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['POKE_BALL'])


def test_a_deferred_species_is_not_hunted(real_data):
    from pokesim.gen2.collection import defer, deferred
    policy, snapshot, _ = meeting(real_data, TANGELA, (LEAD,))
    defer(policy, snapshot, TANGELA)
    assert deferred(policy, snapshot, TANGELA)
    # A new member changes what can weaken it, so the species is wanted again.
    assert not deferred(policy, SimpleNamespace(party=(LEAD, HELPER), pockets=snapshot.pockets), TANGELA)


# A Meganium whose only attack, Razor Leaf, could knock out a wild Tangela or Kingler.
STRONG = member(154, 57, (75, 0, 0, 0), (191, 110, 110, 100, 100, 100), 191)


def healed(real_data, party, ball='POKE_BALL'):
    from pokesim.gen2.policy import Policy
    # Too few balls for a search to try a long shot.
    return Policy(real_data), SimpleNamespace(party=party, pockets={'balls': [(real_data.items[ball], 8)]},
                                              owned=set(range(252)), badges=65535, hall_of_fame_count=1)


def test_a_hunt_skips_a_catch_the_battle_would_only_leave(real_data):
    policy, snapshot = healed(real_data, (STRONG,))
    assert policy.leaves_wild(snapshot, KINGLER, 40) and policy.leaves_wild(snapshot, TANGELA, 23)
    # A Great Ball lifts a Kingler throw over 1 in 10, so the hunt goes for it once one is held.
    assert not policy.leaves_wild(healed(real_data, (STRONG,), 'GREAT_BALL')[1], KINGLER, 40)
    # So does a member that can weaken the target and outlast its hits, or a one-time encounter.
    assert not policy.leaves_wild(healed(real_data, (STRONG, HELPER))[1], TANGELA, 23)
    assert not policy.leaves_wild(snapshot, SNORLAX, 30)
    # A Pidgey that Kingler's Crabhammer knocks out weakens nothing.
    assert policy.leaves_wild(healed(real_data, (STRONG, HELPER))[1], KINGLER, 40)
    # With no ball there is nothing to judge, and a lead with a gentle hit weakens the target itself.
    assert not policy.leaves_wild(SimpleNamespace(party=(STRONG,), pockets={'balls': []}), KINGLER, 40)
    assert not policy.leaves_wild(healed(real_data, (HELPER, STRONG))[1], TANGELA, 23)


# A Pidgey whose only attack is Quick Attack, a priority hit too gentle to knock out a Tangela.
QUICK = member(16, 14, (QUICK_ATTACK, 0, 0, 0), (35, 20, 18, 25, 18, 18), 35)


def test_a_gentle_priority_hit_weakens_before_a_throw_at_full_hp(real_data):
    policy, snapshot, mem = meeting(real_data, TANGELA, (QUICK,), ball='ULTRA_BALL')
    assert fight(policy, snapshot, mem).button == ('Attack', 0)
    # A priority hit that could knock the target out is not used, so the ball goes.
    strong = member(154, 57, (QUICK_ATTACK, 0, 0, 0), (191, 110, 110, 100, 100, 100), 191)
    policy, snapshot, mem = meeting(real_data, TANGELA, (strong,), ball='ULTRA_BALL')
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['ULTRA_BALL'])
    # Nor is one a Ghost takes nothing from.
    policy, snapshot, mem = meeting(real_data, GASTLY, (QUICK,), ball='ULTRA_BALL')
    assert fight(policy, snapshot, mem).button == ('Throw', real_data.items['ULTRA_BALL'])


def test_a_hunt_counts_a_gentle_priority_hit_as_weakening(real_data):
    policy, snapshot = healed(real_data, (QUICK,))
    assert not policy.leaves_wild(snapshot, TANGELA, 23)


def sleeping_lugia_move(real_data, third):
    """The capture move of a Wigglytuff with Thunder Wave, Sing and ``third`` against a sleeping Lugia."""
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    lead = SimpleNamespace(species=40, level=54, hp=219, egg=False, status=0, moves=(86, 47, third, 0),
                           pp=(20, 15, 30, 0), stats=(219, 95, 54, 62, 94, 67))
    snapshot = SimpleNamespace(party=(lead,), enemy_species=LUGIA, enemy_hp=141, enemy_max_hp=141,
                               pockets={'balls': [(real_data.items['ULTRA_BALL'], 20)]})
    memory = {'wEnemyMonStatus': 3}
    mem = SimpleNamespace(byte=lambda name: memory.get(name, 0), word=lambda name: memory.get(name, 120),
                          read=lambda name, size: memory.get(name, (0,) * size))
    return reading(policy, mem).capture_move(snapshot)


def test_a_sleeping_static_legend_is_chipped_with_a_gentle_priority_hit(real_data):
    assert sleeping_lugia_move(real_data, QUICK_ATTACK) == 2


# The attacks that keep hitting after the turn they are picked, by move effect. Rollout and the rampage
# moves lock the user in for turns, Fury Cutter and Rage grow with each use, a binding move hurts the target
# every turn after, and a charge or recharge move takes the battle menu away for a turn.
LOCK_INS = ('EFFECT_ROLLOUT', 'EFFECT_FURY_CUTTER', 'EFFECT_RAMPAGE', 'EFFECT_TRAP_TARGET', 'EFFECT_RAGE',
            'EFFECT_RAZOR_WIND', 'EFFECT_SOLARBEAM', 'EFFECT_SKY_ATTACK', 'EFFECT_SKULL_BASH', 'EFFECT_FLY',
            'EFFECT_HYPER_BEAM')


def test_a_catch_never_weakens_with_an_attack_that_keeps_hitting(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data)
    found = [move for move, entry in real_data.moves.items() if entry.get('effect') in LOCK_INS]
    assert {real_data.moves[move]['effect'] for move in found} == set(LOCK_INS)
    # A Pidgey's Tackle weakens a wild Tangela, and the same Pidgey with any of these attacks does not.
    # The partner switch and the hunt's check before the trip ask the same question.
    foe = SimpleNamespace(species=TANGELA, hp=60, max_hp=60, status=0, stats=(60, 30, 60, 30, 60, 60))
    assert policy.weakening_move(HELPER, HELPER.pp, foe) == 0
    for move in found:
        pidgey = member(16, 14, (move, 0, 0, 0), HELPER.stats, 35)
        assert policy.weakening_move(pidgey, pidgey.pp, foe) is None
        assert sleeping_lugia_move(real_data, move) != 2
