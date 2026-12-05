"""A Gen II loss to the rival or a Rocket executive away from a boss room raises the bar of the goal under way.

Gen II clears the battle mode before the party's hit points show the blackout, so the first decision that
sees the whole party fainted is no longer in the battle. Such a loss counts only by the trainer class in
a trainer battle, so none of them ever reached the bar. From a Gold save at Azalea Town the rival's Lv 16
last Pokémon beat a Lv 23 lead twice, and both times the goal went straight back with nothing noted.
"""
from types import SimpleNamespace

import pytest

from tests.test_gen2_battle_start import Cartridge, data, policy_on_route  # noqa: F401

from pokecore.gen2.ram import Mon
from pokesim.gen2.policy import Goal
from pokesim.runtime.policy import Action, PolicyContext

TACKLE = 33
# The goal under way when the rival stops the walk south of Azalea Town.
RETURN = Goal('farfetchd_1', 'Return the lost Farfetch’d', 'ILEX_FOREST', 14, 31)


def deciding(data, monkeypatch):
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    snapshot.event, snapshot.badges, snapshot.map_name = lambda name: False, 0, 'AZALEA_TOWN'
    snapshot.enemy_species = 0
    policy.battle = lambda snapshot, mem: Action('a', 8, 28)
    policy.goal = RETURN

    def step(**changes):
        nonlocal snapshot
        snapshot = SimpleNamespace(**(vars(snapshot) | changes))
        policy.step(PolicyContext(snapshot, policy.clock, Cartridge(data, wMapWidth=20)))
    return policy, step


def team(data, *hp):
    """A Lv 23 lead and a Lv 5 bench with these hit points, as the party reads at the rival."""
    return tuple(Mon(species, 'MON', level, points, 70, 0, 0, (TACKLE, 0, 0, 0), (35, 0, 0, 0), (35, 0, 0, 0),
                     (70, 30, 30, 30, 30, 30), 8000, (0, 2, 4, 6, 8), (0,) * 5, 1, 70, data=data)
                 for species, level, points in zip((155, 16), (23, 5), hp))


# The rival's two classes, then the two Rocket executive classes.
@pytest.mark.parametrize('trainer', (9, 42, 51, 55))
def test_a_blackout_after_a_boss_battle_off_its_rooms_raises_the_goal_bar(data, monkeypatch, trainer):
    policy, step = deciding(data, monkeypatch)
    step(map=data.map_ids['AZALEA_TOWN'], in_battle=2, trainer_class=trainer, enemy_level=16, party=team(data, 30, 0))
    # The game keeps the trainer class and the foe's level and clears only the battle mode.
    step(in_battle=0, all_fainted=True, party=team(data, 0, 0), frame=200)
    assert policy.losses.levels() == {RETURN.key: 23}
    assert policy.losses.aces() == {RETURN.key: 16}


def test_a_blackout_to_an_ordinary_trainer_off_a_boss_room_raises_no_bar(data, monkeypatch):
    policy, step = deciding(data, monkeypatch)
    # A Youngster is no boss, so a loss to one names no goal.
    step(map=data.map_ids['AZALEA_TOWN'], in_battle=2, trainer_class=22, enemy_level=16, party=team(data, 30, 0))
    step(in_battle=0, all_fainted=True, party=team(data, 0, 0), frame=200)
    assert policy.losses.levels() == {}


def test_a_wild_blackout_after_a_won_rival_battle_is_no_rival_loss(data, monkeypatch):
    policy, step = deciding(data, monkeypatch)
    step(map=data.map_ids['AZALEA_TOWN'], in_battle=2, trainer_class=9, enemy_level=16, party=team(data, 30, 0))
    step(in_battle=0, all_fainted=False, frame=200)
    # A wild battle later leaves the rival's class in place, and the party loses it.
    step(in_battle=1, enemy_level=8, frame=400)
    step(in_battle=0, all_fainted=True, party=team(data, 0, 0), frame=600)
    assert policy.losses.levels() == {}
