"""A Level Ball goes first at a shiny or a rare wild Pokémon while our fighter's level is above twice its own."""
from types import SimpleNamespace

import pytest

from battle_fakes import fight, reading
from pokesim.gen2 import release
from test_gen2_long_odds import CHANSEY, GASTLY, HELPER, LEAD, LUGIA, SNORLAX, meeting, member

LEVEL, FOE = 159, 25


@pytest.fixture
def meet(real_data, monkeypatch):
    """A wild Pokémon at level 25 met with ``count`` Level Balls and, unless it is None, twenty of ``ball``."""
    def make(species, *, own=100, ball='ULTRA_BALL', count=3, kept=True, shiny=False, hp=60):
        lead = member(154, own, LEAD.moves, LEAD.stats, LEAD.hp)
        policy, snapshot, mem = meeting(real_data, species, (lead, HELPER), ball=ball or 'POKE_BALL', hp=hp)
        snapshot.enemy_level, snapshot.enemy_shiny, snapshot.owned = FOE, shiny, {species}
        if ball is None:
            snapshot.pockets['balls'].clear()
        snapshot.pockets['balls'].append((LEVEL, count))
        monkeypatch.setattr(release, 'keeps_another', lambda *args, **kwargs: kept)
        monkeypatch.setattr(release, 'catch_worth', lambda *args, **kwargs: SimpleNamespace(keep=kept, reason='', rarity=None))
        # An owned species is caught only while something wants one more.
        policy.demand, snapshot.roamers = {species: 1}, ()
        return policy, snapshot, mem
    return make


def miss(snapshot):
    """One Level Ball less in the bag."""
    snapshot.pockets['balls'] = [(item, count - (item == LEVEL)) for item, count in snapshot.pockets['balls']]


@pytest.mark.parametrize('ball', ['ULTRA_BALL', 'POKE_BALL'])
def test_a_rare_catch_gets_a_level_ball_at_once(meet, ball):
    assert fight(*meet(CHANSEY, ball=ball)).button == ('Throw', LEVEL)


@pytest.mark.parametrize('species, options, place', [
    (CHANSEY, {}, 'first'), (GASTLY, {'shiny': True}, 'first'), (GASTLY, {}, 'last'), (CHANSEY, {'own': 51}, 'last'),
    (CHANSEY, {'own': 52}, 'first'), (CHANSEY, {'kept': False}, 'never'), (CHANSEY, {'count': 0}, 'last'),
    (SNORLAX, {}, 'last'), (LUGIA, {'kept': False}, 'last')])
def test_when_a_level_ball_goes(meet, species, options, place):
    policy, snapshot, mem = meet(species, **options)
    assert reading(policy, mem).level_ball(snapshot) == place


def test_a_level_ball_alone_catches_what_is_kept_and_nothing_else(meet):
    for kept in (True, False):
        policy, snapshot, mem = meet(GASTLY, ball=None, kept=kept)
        assert (reading(policy, mem).wanted(snapshot, True, None) is not None) == kept


@pytest.mark.parametrize('species, shiny', [(GASTLY, True), (CHANSEY, True), (CHANSEY, False)])
@pytest.mark.parametrize('ball', ['ULTRA_BALL', 'POKE_BALL'])
@pytest.mark.parametrize('hp', [60, 7])
def test_after_two_misses_the_fight_goes_on_as_without_the_rule(meet, species, shiny, ball, hp):
    policy, snapshot, mem = meet(species, shiny=shiny, ball=ball, hp=hp)
    for _ in range(2):
        assert fight(policy, snapshot, mem).button == ('Throw', LEVEL)
        policy.menu = None
        miss(snapshot)
    before, same, _ = meet(species, shiny=shiny, ball=ball, hp=hp, count=1)
    # Without its rule a Level Ball keeps its old place behind the shop's balls.
    before.level_ball = lambda snapshot: 'last'
    pressed = fight(policy, snapshot, mem).button
    assert pressed == fight(before, same, mem).button and pressed != ('Throw', LEVEL)


def test_a_shiny_is_weakened_again_after_two_misses(meet):
    # Tackle of the level 14 helper is too gentle to knock out a foe that takes damage from it.
    policy, snapshot, mem = meet(CHANSEY, shiny=True)
    snapshot.party = (snapshot.party[0], HELPER)
    for expected in (('Throw', LEVEL), ('Throw', LEVEL), ('Send', 1)):
        assert fight(policy, snapshot, mem).button == expected
        policy.menu = None
        miss(snapshot)
