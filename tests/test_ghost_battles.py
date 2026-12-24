from dataclasses import replace

import pytest

from pokesim.policies.battle import Decision, choose_battle, needs_healing
from pokesim.policies.strategic import StrategicPolicy
from pokesim.strategy_data import ITEMS, MAPS
from shortcut_fakes import Recorder
from test_events import snap
from test_strategy import flags, mon


def encounter(**changes):
    me = mon(level=35, hp=100, max_hp=100, moves=(52,), pp=(25,), special=100)
    enemy = mon(species=25, level=20, hp=40, max_hp=40, types=(8, 3), moves=(122,), pp=(30,))
    s = snap(map=MAPS['POKEMON_TOWER_3F'], in_battle=1, party=(me,), owned=frozenset({92}))
    return replace(s, **changes), me, enemy


@pytest.mark.parametrize('floor', range(1, 8))
def test_unidentified_tower_ghosts_are_escaped(floor):
    s, me, enemy = encounter(map=MAPS[f'POKEMON_TOWER_{floor}F'],
                             items=((ITEMS['POKE_BALL'], 10),))
    assert choose_battle(s, me, enemy, 0, collect_missing=True).kind == 'run'


def test_silph_scope_allows_normal_battle_decisions():
    s, me, enemy = encounter(items=((ITEMS['SILPH_SCOPE'], 1),))
    assert choose_battle(s, me, enemy, 0).kind == 'fight'


def test_tower_trainers_do_not_trigger_ghost_escape():
    s, me, enemy = encounter(in_battle=2)
    assert choose_battle(s, me, enemy, 0).kind == 'fight'


def test_ghost_species_outside_tower_do_not_trigger_ghost_escape():
    s, me, enemy = encounter(map=MAPS['ROUTE_1'])
    assert choose_battle(s, me, enemy, 0).kind == 'fight'


# The party of a Yellow run that ran from the story's ghost for six game hours: its best fighter was a little
# under two of the ghost's hits.
FIGHTER = mon(level=47, hp=91, max_hp=119, types=(0, 0), moves=(33, 0, 0, 0), pp=(35, 0, 0, 0), attack=85, defense=30)
LEAD = mon(level=29, hp=13, max_hp=81, types=(0, 0), moves=(33, 0, 0, 0), pp=(35, 0, 0, 0), attack=50, defense=30)
SMALL = mon(level=21, hp=58, max_hp=58, types=(0, 0), moves=(33, 0, 0, 0), pp=(35, 0, 0, 0), attack=30, defense=22)
TELEPORTER = mon(level=26, hp=56, max_hp=56, types=(24, 24), moves=(100, 0, 0, 0), pp=(20, 0, 0, 0), attack=20, defense=20)
PARTY = (LEAD, SMALL, FIGHTER, TELEPORTER)
SCOPE = ((ITEMS['SILPH_SCOPE'], 1), (ITEMS['ULTRA_BALL'], 10))
MAROWAK = 145
GHOST = mon(species=MAROWAK, level=30, hp=80, max_hp=80, types=(4, 4), moves=(125, 45, 43, 0), pp=(20, 40, 30, 0),
            attack=57, defense=75, speed=36, special=39)


def tower(party=PARTY, **changes):
    """The stairs tile, where the script names the ghost as its opponent. A random encounter leaves that byte 0."""
    return snap(**dict(dict(map=MAPS['POKEMON_TOWER_6F'], x=10, y=16, in_battle=1, party=party, owned=frozenset(),
                            items=SCOPE, event_flags=flags(), opponent=MAROWAK), **changes))


def ghost(active=0, party=PARTY, **changes):
    return choose_battle(tower(party, **changes), party[active], GHOST, active, collect_missing=True)


def test_the_storys_ghost_meets_the_member_with_the_best_chance():
    decision = ghost()
    assert (decision.kind, decision.index) == ('switch', 2)


@pytest.mark.parametrize('hp', (91, 50, 5))
def test_the_best_chance_fights_the_storys_ghost_to_the_end(hp):
    assert ghost(2, (LEAD, SMALL, replace(FIGHTER, hp=hp), TELEPORTER)).kind == 'fight'


def test_a_member_without_an_attack_gives_way_to_one_that_can_hurt_the_ghost():
    decision = ghost(3)
    assert (decision.kind, decision.index) == ('switch', 2)


def test_a_party_that_cannot_hurt_the_ghost_still_does_not_run():
    assert ghost(0, (TELEPORTER, TELEPORTER)).kind == 'fight'


@pytest.mark.parametrize('changes', (
    dict(items=()), dict(opponent=0)))
def test_a_ghost_the_story_does_not_wait_on_is_still_run_from(changes):
    assert ghost(0, (replace(LEAD, hp=5), SMALL), **dict(dict(items=SCOPE[:1]), **changes)).kind == 'run'


def test_a_random_encounter_on_the_stairs_is_still_caught():
    gastly = mon(species=25, level=21, hp=38, max_hp=38, types=(8, 3), moves=(122, 0, 0, 0), pp=(30, 0, 0, 0))
    fighter = replace(FIGHTER, hp=119)
    s = tower((fighter,), opponent=0)
    decision = choose_battle(s, fighter, gastly, 0, collect_missing=True)
    assert (decision.kind, decision.index) == ('item', 1)


@pytest.mark.parametrize('opponent,started', ((MAROWAK, 'choose_move'), (0, 'run_away')))
def test_only_a_shiny_that_can_be_caught_is_run_from(opponent, started):
    policy = StrategicPolicy(1)
    recorder = Recorder.on(policy)
    policy.intent = Decision('fight', 0)
    policy._fight(tower((FIGHTER,), opponent=opponent, enemy_shiny=True), FIGHTER, GHOST)
    assert recorder.last.kind == started


@pytest.mark.parametrize('partners', ((), (replace(LEAD, hp=0),) * 5))
def test_a_last_member_frozen_solid_runs_from_the_ghost_and_goes_to_a_nurse(partners):
    # In Red and Blue the ghost's only attack is Bone Club, which misses a Flying type, so neither side could win.
    frozen = mon(level=40, hp=110, max_hp=110, status=32, types=(0, 2))
    party = (frozen, *partners)
    assert ghost(0, party).kind == 'run'
    assert needs_healing(party)
