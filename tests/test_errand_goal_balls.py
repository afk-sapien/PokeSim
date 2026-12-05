"""No errand and no recovery press goes to a ball that holds no supply. Each such ball is a starter or gift pick,
a wild Pokémon in a ball's disguise or a pen's display: an A at one makes a pick, starts a battle or opens a page,
which only that ball's own goal decides. In a Red opening the walk stood one step below a starter ball that was not
the adventure's, the chat rolled its talk, faced that ball and pressed A, and the yes or no question that followed
took that starter."""
import random

import pytest
from pokecore.gen1 import W_FACING

from pokesim.ground_items import goal_ball
from pokesim.policies.navigation import DIRS, FACING
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.strategy_data import MAPS, WORLD
from test_collection import state

BALLS = [(place, i) for place, w in sorted(WORLD.items()) for i, o in enumerate(w.get('objects', [])) if goal_ball(o)]


class Landed(random.Random):
    """Draws that always land, so every roll for a talk, a detour or a press comes up. ``choices`` keeps what it
    was offered and takes the first."""
    offered = None

    def random(self):
        return 0.0

    def choices(self, population, weights=None, **kw):
        self.offered = list(population)
        return [population[0]]


def key(place, index):
    return f"{place}:{WORLD[place]['objects'][index][4]}"


def test_the_balls_of_this_kind_are_found():
    assert {place for place, _ in BALLS} >= {MAPS['OAKS_LAB'], MAPS['FIGHTING_DOJO'], MAPS['POWER_PLANT'],
                                             MAPS['CELADON_MANSION_ROOF_HOUSE']}
    assert len([place for place, _ in BALLS if place == MAPS['OAKS_LAB']]) == 3


@pytest.mark.parametrize('place,index', BALLS)
def test_the_chat_never_talks_to_a_ball_beside_the_path(place, index):
    x, y = WORLD[place]['objects'][index][:2]
    for direction, (dx, dy) in DIRS.items():
        policy = StrategicPolicy(1)
        policy.rng = Landed(1)
        mem = bytearray(0x10000)
        mem[W_FACING] = FACING[direction]
        policy.detour.chat(policy, state(map=place, x=x - dx, y=y - dy, party=()), mem)
        assert (policy.detour.social_target or (None, None, None))[2] != key(place, index)
        assert (policy.detour.pending_social or (None,))[0] != key(place, index)


@pytest.mark.parametrize('place', sorted({place for place, _ in BALLS}))
def test_the_curiosity_never_walks_to_a_ball(place):
    w = WORLD[place]
    policy = StrategicPolicy(1)
    balls = {key(place, i) for p, i in BALLS if p == place}
    bx, by = next(o[:2] for o in w['objects'] if goal_ball(o))
    taken = {tuple(o[:2]) for o in w['objects']}
    x, y = min(((x, y) for y in range(len(w['tiles'])) for x in range(len(w['tiles'][0]))
                if policy.nav._tile(w, x, y) in w['passable'] and (x, y) not in taken
                and 1 < abs(x - bx) + abs(y - by) <= 8), key=lambda t: abs(t[0] - bx) + abs(t[1] - by))
    policy.rng = Landed(1)
    policy.detour.development_cooldown = 10 ** 9
    policy.detour.act(policy, state(map=place, x=x, y=y), bytearray(0x10000), Goal('story', 'Story', 'Story'))
    assert not balls & {c[2] for c in policy.rng.offered or ()}


@pytest.mark.parametrize('place,index', BALLS)
def test_the_recovery_walk_never_presses_at_a_ball(place, index):
    x, y = WORLD[place]['objects'][index][:2]
    for direction, (dx, dy) in DIRS.items():
        policy = StrategicPolicy(1)
        policy.rng, policy.mem = Landed(1), bytearray(0x10000)
        policy.mem[W_FACING] = FACING[direction]
        assert policy._recovery_step(state(map=place, x=x - dx, y=y - dy))[0].button != 'a'
