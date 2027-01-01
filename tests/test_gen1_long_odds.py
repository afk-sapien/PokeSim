"""A Red, Blue or Yellow catch under 1 in 10 a throw weakens its target first, with a switch when the
battler cannot, and leaves a target nobody can weaken for later rather than spending its balls on it."""
from dataclasses import replace

import pytest

from pokesim.planning.stance import HUNT
from pokesim.planning.throws import THROW_BAR, gen1_throw
from pokesim.policies.battle import RISKY_CHIPS, choose_battle, damage, gentle_hit, leaves_wild
from pokesim.policies.collection import Collection
from pokesim.strategy_data import ITEMS, MAPS, MOVES
from test_capture_diversity import sid
from test_events import snap
from test_strategy import mon


def test_a_throw_follows_the_cartridge_formula():
    # Tangela's catch rate is 45. At full HP a Poké Ball meets 46 of its 256 first numbers, and the HP
    # check passes 86 of 256 second numbers. A Great Ball draws under 201 and halves the HP divisor.
    assert gen1_throw(45, 'POKE_BALL', 60, 60, 0) == 46 / 256 * 86 / 256 < THROW_BAR
    great = gen1_throw(45, 'GREAT_BALL', 60, 60, 0)
    assert great == pytest.approx(46 / 201 * 128 / 256) and great > THROW_BAR
    # Sleep catches outright under 25 and any other status under 12, and a target under 4 HP always
    # passes the HP check.
    assert gen1_throw(45, 'POKE_BALL', 60, 60, 1) == (25 + 46 * 86 / 256) / 256
    assert gen1_throw(45, 'POKE_BALL', 60, 60, 8) == (12 + 46 * 86 / 256) / 256
    assert gen1_throw(45, 'POKE_BALL', 1, 60, 0) == 46 / 256


# An Ivysaur whose Razor Leaf knocks the target out at its top roll, and a Pidgey whose Tackle cannot.
LEAD = mon(species=sid(2), hp=120, max_hp=120, level=45, moves=(75, 45, 0, 0), pp=(20, 30, 0, 0),
           attack=90, defense=80, speed=70, special=120)
HELPER = mon(species=sid(16), hp=40, max_hp=40, level=14, types=(0, 2), moves=(33, 0, 0, 0), pp=(30, 0, 0, 0),
             attack=20, defense=18, speed=25, special=18)


def meeting(dex, party, ball='POKE_BALL', hp=60, where=MAPS['ROUTE_21'], **changes):
    enemy = mon(species=sid(dex), hp=hp, max_hp=60, level=22, types=(22, 22), moves=(132, 20, 0, 0),
                pp=(30, 20, 0, 0), attack=30, defense=60, speed=30, special=60)
    state = snap(party=party, in_battle=1, map=where, items=((ITEMS[ball], 10),), enemy_species=enemy.species,
                 enemy_level=enemy.level, **changes)
    return state, enemy


def decide(state, enemy, **changes):
    return choose_battle(state, state.party[0], enemy, 0, collect_missing=True, **changes)


def test_a_long_shot_switches_to_a_member_that_can_weaken_it():
    state, enemy = meeting(114, (LEAD, HELPER))
    decision = decide(state, enemy)
    assert (decision.kind, decision.index, decision.defer) == ('switch', 1, False)
    assert choose_battle(state, HELPER, enemy, 1, collect_missing=True).kind == 'fight'


def test_a_long_shot_nobody_can_weaken_runs_and_waits_for_a_new_move_member_or_ball():
    state, enemy = meeting(114, (LEAD,))
    decision = decide(state, enemy)
    assert (decision.kind, decision.defer) == ('run', True)
    collection = Collection()
    collection.defer(state, enemy.species)
    assert collection.deferred(state, enemy.species)
    restored = Collection()
    restored.load(collection.state_dict())
    assert restored.deferred(state, enemy.species)
    taught = meeting(114, (mon(**{**LEAD.__dict__, 'moves': (75, 33, 0, 0)}),))[0]
    joined = meeting(114, (LEAD, HELPER))[0]
    stocked = meeting(114, (LEAD,), ball='GREAT_BALL')[0]
    assert not any(collection.deferred(changed, enemy.species) for changed in (taught, joined, stocked))


@pytest.mark.parametrize('balls, thrown, owned, stays', [
    # 10 of the balls stay for the next trip. At 6% a throw 20 balls catch it 7 times in 10, and 5 one time in 4.
    (30, 0, True, True), (12, 0, True, False), (12, 1, True, True), (12, 0, False, True)])
def test_a_search_throws_at_the_one_it_is_for_when_all_its_balls_likely_catch_it(balls, thrown, owned, stays):
    from pokesim.policies.battle import leaves_wild
    state, enemy = meeting(114, (LEAD,), owned=frozenset({114} if owned else ()))
    state = replace(state, items=((ITEMS['POKE_BALL'], balls),))
    found = decide(state, enemy, repeat_species=enemy.species if owned else None, sought=True, catch_attempts=thrown)
    assert (found.kind, found.defer) == (('item', False) if stays else ('run', True))
    if not thrown:
        assert leaves_wild((LEAD,), state.items, enemy.species, 22, missing=not owned) == (not stays)
    if owned and stays and not thrown:
        # It gets the balls the odds were counted with, not only the first five.
        assert decide(replace(state, items=((ITEMS['POKE_BALL'], 14),)), enemy, repeat_species=enemy.species, sought=True,
                      catch_attempts=16).kind == 'item'
        assert decide(replace(state, items=((ITEMS['POKE_BALL'], 10),)), enemy, repeat_species=enemy.species, sought=True,
                      catch_attempts=20).kind != 'item'


def test_the_one_a_person_asked_for_gets_throws_whatever_the_odds():
    state, enemy = meeting(114, (LEAD,), owned=frozenset({114}))
    state = replace(state, items=((ITEMS['POKE_BALL'], 5),))
    asked = dict(repeat_species=enemy.species, sought=True)
    assert decide(state, enemy, **asked).kind == 'run'
    assert decide(state, enemy, **asked, prized=True).kind == 'item'


def test_a_hunt_skips_a_catch_the_battle_would_only_leave():
    from pokesim.policies.battle import leaves_wild
    poke, great = ((ITEMS['POKE_BALL'], 10),), ((ITEMS['GREAT_BALL'], 10),)
    assert leaves_wild((LEAD,), poke, sid(114), 22)
    assert not leaves_wild((LEAD,), great, sid(114), 22)
    assert not leaves_wild((LEAD, HELPER), poke, sid(114), 22)
    assert not leaves_wild((HELPER, LEAD), poke, sid(114), 22)
    # A Pidgey that one Constrict knocks out weakens nothing.
    assert leaves_wild((LEAD, mon(**{**HELPER.__dict__, 'hp': 2, 'max_hp': 2})), poke, sid(114), 22)
    # The battle always throws at Snorlax and at the Power Plant's Electrodes, and with no ball there
    # is nothing to judge. A stronger Razor Leaf knocks an Electrode out at its top roll.
    strong = replace(LEAD, special=250)
    assert not leaves_wild((LEAD,), poke, sid(143), 30)
    assert leaves_wild((strong,), poke, sid(101), 40, MAPS['ROUTE_10'])
    assert not leaves_wild((strong,), poke, sid(101), 40, MAPS['POWER_PLANT'])
    assert not leaves_wild((LEAD,), (), sid(114), 22)


@pytest.mark.parametrize('case', ['weakened', 'great ball', 'trapped', 'snorlax', 'power plant', 'legendary',
                                  'shiny'])
def test_these_long_shots_get_throws(case):
    dex = {'snorlax': 143, 'power plant': 101, 'legendary': 145}.get(case, 114)
    state, enemy = meeting(dex, (LEAD,), ball='GREAT_BALL' if case == 'great ball' else 'POKE_BALL',
                           hp=40 if case == 'weakened' else 60,
                           where=MAPS['POWER_PLANT'] if case == 'power plant' else MAPS['ROUTE_21'],
                           enemy_shiny=case == 'shiny')
    decision = decide(state, enemy, can_switch=case != 'trapped')
    assert (decision.kind, decision.defer) == ('item', False)


# The attacks that keep hitting after the turn they are picked, by move effect. Rage hits until the battle
# ends and the battle menu never comes back, Thrash and Petal Dance hit for 2 or 3 turns with no menu, and
# a trapping move repeats its hit 2 to 5 times whatever FIGHT picks next (pokered engine/battle/core.asm
# 293 to 315 and 3531 to 3566). A gentle first hit says nothing about the hits after it.
LOCK_INS = sorted(mid for mid, move in MOVES.items()
                  if move['effect'] in ('RAGE_EFFECT', 'THRASH_PETAL_DANCE_EFFECT', 'TRAPPING_EFFECT'))


def one_each(effects):
    """One move of each effect in ``effects``, since the battle refuses these moves by effect."""
    return sorted({move['effect']: mid for mid, move in MOVES.items() if move['effect'] in effects}.values())


LOCK_IN_KINDS = one_each({MOVES[mid]['effect'] for mid in LOCK_INS})


def chipper(mid):
    return mon(**{**HELPER.__dict__, 'moves': (mid, 0, 0, 0), 'pp': (10, 0, 0, 0)})


def test_every_lock_in_attack_is_judged():
    # Rage, Thrash, Petal Dance, Wrap, Bind, Fire Spin and Clamp.
    assert len(LOCK_INS) == 7


@pytest.mark.parametrize('mid', LOCK_IN_KINDS)
def test_a_catch_never_weakens_with_an_attack_that_keeps_hitting(mid):
    state, enemy = meeting(114, (LEAD, chipper(mid)))
    # Its first hit alone would leave the target standing at the top roll.
    assert 0 < damage(mid, chipper(mid), enemy, worst=True) < enemy.hp
    assert not gentle_hit(mid, chipper(mid), enemy)
    decision = decide(state, enemy)
    assert (decision.kind, decision.defer) == ('run', True)
    assert leaves_wild((chipper(mid),), ((ITEMS['POKE_BALL'], 10),), sid(114), 22)


@pytest.mark.parametrize('mid', LOCK_IN_KINDS)
def test_a_battler_out_of_a_lock_in_throws_rather_than_lock_in_again(mid):
    # Rage gives no decision until the battle ends. The battle menu comes back once Thrash or Petal Dance
    # ends, with the target hurt, and every turn of a trapping move, where a throw skips the repeated hit
    # (core.asm 3086 to 3088).
    state, enemy = meeting(114, (chipper(mid),), hp=30)
    assert decide(state, enemy).kind == 'item'


@pytest.mark.parametrize('mid', sorted({*LOCK_IN_KINDS, *one_each(RISKY_CHIPS)}))
def test_a_useful_capture_never_weakens_with_a_risky_attack(mid):
    # A missing entry met off a Pokédex goal is a useful capture.
    state, enemy = meeting(114, (chipper(mid),), ball='GREAT_BALL')
    decision = choose_battle(state, state.party[0], enemy, 0, kind=HUNT)
    assert (decision.kind, decision.reason) == ('item', 'Catch the capture as it stands, since every move would knock it out')
