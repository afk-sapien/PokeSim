"""The explorer stays on the map that holds the goal's target.

In Yellow the walking partner's scene can hold the player at a door, so every step but the one out reads as
blocked.
"""
import random

from pokesim.policies.navigation import Navigator
from pokesim.strategy_data import MAPS

FAN_CLUB = MAPS['POKEMON_FAN_CLUB']
DOOR = (FAN_CLUB, 2, 7)
FRAME = 1000


def held_at_the_door():
    nav = Navigator()
    for direction in ('up', 'left', 'right'):
        nav.blocked[(DOOR, direction)] = FRAME + 600
    assert [q[0] for _, q in nav.neighbors(DOOR, FRAME)] == [MAPS['VERMILION_CITY']]
    return nav


def test_a_step_off_the_targets_map_is_not_a_free_step():
    nav = held_at_the_door()
    for seed in range(20):
        assert nav.explore(DOOR, FRAME, random.Random(seed), ((FAN_CLUB, 6, 3),)) != 'down'


def test_the_explorer_still_leaves_when_no_target_is_on_this_map():
    nav = held_at_the_door()
    assert nav.explore(DOOR, FRAME, random.Random(0), ((MAPS['VERMILION_CITY'], 9, 13),)) == 'down'
    assert nav.explore(DOOR, FRAME, random.Random(0)) == 'down'
