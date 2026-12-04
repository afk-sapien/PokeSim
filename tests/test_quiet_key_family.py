"""Two Pokémon of one trainer whose DVs match are two Pokémon to the quiet stretch, its shadow ledger and the
PC churn check, unless they are one evolution family.

All three told Pokémon apart by trainer ID and DVs alone. A live Red adventure with Fair wild DVs held
Pokémon of different families under its own trainer ID with the same DVs, as chance alone gives a run that
keeps hundreds. The lower one of such a pair could level up without ending the quiet stretch, and swapping
one for the other through the PC moved nothing. The evolution family (pokecore.identity) tells them apart
and still keeps a Pokémon's key through an evolution and a hatch.
"""
from types import SimpleNamespace

import pytest

from pokecore.gen2.ram import Mon
from pokecore.identity import GEN1_INDEX
from pokesim.invariants import Quiet, party_read
from pokesim.ram import PartyMon
from pokesim.runtime.achievement import Achievements

TRAINER, DVS = 4321, (15, 10, 9, 8, 7)
CHARMANDER, CHARMELEON, PIDGEY, PICHU = 4, 5, 16, 172


def red(dex, level):
    return PartyMon(GEN1_INDEX[dex], 30, 30, level, 'MON', dvs=DVS, trainer_id=TRAINER)


def gold(dex, level, egg=False):
    return Mon(dex, 'MON', level, 30, 30, 0, 0, (33, 0, 0, 0), (35, 0, 0, 0), (35, 0, 0, 0),
               (30, 10, 10, 10, 10, 10), 1000, DVS, (0,) * 5, TRAINER, 70, egg=egg)


GAMES = pytest.mark.parametrize('generation, mon', [(1, red), (2, gold)])


def read(*party):
    return SimpleNamespace(party=party, map=1, in_battle=0, valid=True)


def looks(generation, *teams):
    """What the quiet stretch and the application's achievements make of each team in turn: whether it
    ended the stretch, and whether a level rose."""
    stretch, achievements = Quiet(generation), Achievements()
    return [(stretch.durable(read(*team)), 'level' in achievements.observe(read(*team), 1, 0)) for team in teams]


@GAMES
def test_a_level_up_below_a_twin_of_another_family_ends_the_quiet_stretch(generation, mon):
    # The first read only sets each best.
    assert looks(generation, (mon(CHARMANDER, 50), mon(PIDGEY, 20)), (mon(CHARMANDER, 50), mon(PIDGEY, 21))) == [
        (False, False), (True, True)]


@GAMES
def test_an_evolution_keeps_its_best_level(generation, mon):
    assert looks(generation, (mon(CHARMANDER, 15),), (mon(CHARMELEON, 15),), (mon(CHARMELEON, 16),)) == [
        (False, False), (False, False), (True, True)]


def test_a_hatch_still_ends_the_quiet_stretch():
    stretch = Quiet(2)
    assert not stretch.durable(read(gold(PICHU, 5, egg=True)))
    assert stretch.durable(read(gold(PICHU, 5)))


@GAMES
def test_swapping_twins_of_two_families_through_the_pc_is_a_party_change(generation, mon):
    assert party_read(read(mon(CHARMANDER, 50))) != party_read(read(mon(PIDGEY, 50)))
    assert party_read(read(mon(CHARMANDER, 50))) == party_read(read(mon(CHARMELEON, 50)))
