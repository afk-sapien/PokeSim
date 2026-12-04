"""A Gen I trainer battle is accepted as lost only when hurting the foe is impossible.

Counted over every member in reach, each move it could use is stopped by a type immunity of the foe out,
Struggle is stopped too, and no move skips the type check. In pokered engine/battle/core.asm the
SetDamageEffects (Seismic Toss, Night Shade, Sonic Boom, Dragon Rage, Psywave and Super Fang), Counter
and Bide deal damage without AdjustDamageForMoveType, and Struggle is a Normal move that goes through it.
So only a Ghost's immunity to Normal can make it hold. Anything short of that takes the usual path.
"""
import pytest

from pokesim.policies import battle
from pokesim.policies.battle import choose_battle
from pokesim.strategy_data import ITEMS, MOVES
from test_events import snap
from test_strategy import mon

MOVE = {move['name']: mid for mid, move in MOVES.items()}
POTIONS = ((ITEMS['HYPER_POTION'], 5),)


def member(*names, pp=10, hp=60, max_hp=120, types=(0, 0), **kwargs):
    """A level 30 member that knows ``names``, each with ``pp`` (one number or one per move)."""
    moves = tuple(MOVE[name] for name in names)
    pp = (pp,) * len(moves) if isinstance(pp, int) else pp
    return mon(level=30, hp=hp, max_hp=max_hp, types=types, moves=moves + (0,) * (4 - len(moves)),
               pp=tuple(pp) + (0,) * (4 - len(moves)), **kwargs)


def gastly(*names, status=0):
    """A trainer's Gastly, a Ghost and Poison type. Lick cannot touch a Normal type, Night Shade can."""
    return member(*(names or ('LICK', 'NIGHT_SHADE')), species=25, hp=50, max_hp=50, types=(8, 3), status=status)


NORMAL = member('TACKLE', 'GROWL')
CASES = {
    'Kakuna with Harden against Metapod': ([member('HARDEN', types=(7, 3))], member('HARDEN', 'TACKLE', types=(7, 7)), (), False),
    'Normal moves only against Gastly': ([NORMAL, member('SCRATCH', 'LEER')], gastly(), (), True),
    'Poison moves cannot poison a Poison type': ([NORMAL, member('POISONPOWDER', 'TOXIC')], gastly(), (), True),
    'a spent Thunderbolt': ([member('THUNDERBOLT', 'TACKLE', pp=(0, 10))], gastly(), (), True),
    'a spent Thunderbolt with an Ether in the bag': ([member('THUNDERBOLT', 'TACKLE', pp=(0, 10))], gastly(),
                                                     ((ITEMS['ETHER'], 1),), False),
    'a fainted Thunderbolt': ([NORMAL, member('THUNDERBOLT', hp=0)], gastly(), (), True),
    'a fainted Thunderbolt with a Revive in the bag': ([NORMAL, member('THUNDERBOLT', hp=0)], gastly(),
                                                       ((ITEMS['REVIVE'], 1),), False),
    'Thunderbolt': ([NORMAL, member('THUNDERBOLT')], gastly(), (), False),
    'Leech Seed': ([NORMAL, member('LEECH_SEED')], gastly(), (), False),
    'Supersonic, as the foe may hurt itself in confusion': ([NORMAL, member('SUPERSONIC')], gastly(), (), False),
    'a poisoned foe': ([NORMAL], gastly(status=8), (), False),
    'a foe that knows Explosion': ([NORMAL], gastly('LICK', 'EXPLOSION'), (), False),
    'a foe that knows Take Down': ([NORMAL], gastly('LICK', 'TAKE_DOWN'), (), False),
    'a foe that knows Substitute': ([NORMAL], gastly('LICK', 'SUBSTITUTE'), (), False),
    'a foe that knows Thrash': ([NORMAL], gastly('LICK', 'THRASH'), (), False),
    'a foe that knows Jump Kick': ([NORMAL], gastly('LICK', 'JUMP_KICK'), (), False),
}
# Each skips the type check, or brings a move that may.
for name in ('SEISMIC_TOSS', 'NIGHT_SHADE', 'SONICBOOM', 'DRAGON_RAGE', 'PSYWAVE', 'SUPER_FANG', 'COUNTER', 'BIDE',
             'METRONOME', 'MIRROR_MOVE', 'MIMIC', 'TRANSFORM'):
    CASES[name] = ([NORMAL, member(name)], gastly(), (), False)


@pytest.mark.parametrize('team, foe, bag, impossible', CASES.values(), ids=CASES)
def test_hurting_the_foe_is_impossible_only_when_nothing_in_reach_can(team, foe, bag, impossible):
    state = snap(party=tuple(team), in_battle=2, items=bag)
    assert battle.hurting_impossible(state, team[0], foe, 0) is impossible
    # A wild battle ends in a run, and a foe seeded or confused is worn down already.
    assert not battle.hurting_impossible(snap(party=tuple(team), in_battle=1, items=bag), team[0], foe, 0)
    assert not battle.hurting_impossible(state, team[0], foe, 0, worn=True)


def test_the_battler_out_counts_its_own_moves_and_those_it_had():
    # A Transformed or Disabled battler reads other moves than its party copy, and both are in reach.
    copy = member('THUNDERBOLT')
    state = snap(party=(NORMAL, member('SCRATCH')), in_battle=2)
    assert battle.hurting_impossible(state, NORMAL, gastly(), 0)
    assert not battle.hurting_impossible(state, copy, gastly(), 0)
    assert not battle.hurting_impossible(snap(party=(copy, member('SCRATCH')), in_battle=2), NORMAL, gastly(), 0)


@pytest.mark.parametrize('me, foe', [
    (member('HARDEN', hp=5, max_hp=40, types=(7, 3)), member('HARDEN', 'TACKLE', types=(7, 7))),
    (member('SONICBOOM', hp=30, max_hp=200, types=(23, 23)), gastly()),
    (member('SUPER_FANG', hp=30, max_hp=200), gastly()),
    (member('LEECH_SEED', hp=30, max_hp=200, types=(22, 3)), gastly()),
], ids=['Kakuna against Metapod', 'Sonic Boom', 'Super Fang', 'Leech Seed'])
def test_a_battler_the_scorer_calls_harmless_is_healed_when_hurting_the_foe_is_possible(me, foe):
    # The move scorer gives each nothing against this foe, yet each can take its HP, so the battle
    # can be won and the usual path heals the battler.
    assert not battle.hurts(me, foe)
    assert choose_battle(snap(party=(me,), in_battle=2, items=POTIONS), me, foe, 0).kind == 'item'


def test_a_team_that_cannot_hurt_a_ghost_spends_no_item():
    low = member('TACKLE', hp=20, max_hp=200)
    decision = choose_battle(snap(party=(low,), in_battle=2, items=POTIONS), low, gastly(), 0)
    assert decision.kind == 'fight' and not decision.hopeless, decision


def play(party, bag, active=0, turns=6):
    """The decisions over ``turns`` turns in which the foe misses or uses a status move, so nothing
    changes but who is out. A member's own pick byte says nothing, as for a frozen one."""
    decisions = []
    for _ in range(turns):
        decision = choose_battle(snap(party=party, in_battle=2, items=bag), party[active], gastly(), active)
        decisions.append((decision.kind, decision.index if decision.kind == 'switch' else active))
        if decision.kind == 'switch':
            active = decision.index
    return decisions


CURES = ((ITEMS['ICE_HEAL'], 3), (ITEMS['FULL_HEAL'], 3), (ITEMS['HYPER_POTION'], 5), (ITEMS['FULL_RESTORE'], 2))


@pytest.mark.parametrize('first', [0, 1])
def test_once_the_loss_is_accepted_two_members_never_alternate(first):
    # The frozen member is the one Night Shade hurts most, so it goes in and stays in: no cure for its
    # freeze, no Potion, and no switch back to the awake member, from whichever side the battle starts.
    awake = member('TACKLE', 'GROWL', hp=110, max_hp=120)
    frozen = member('SCRATCH', 'LEER', hp=20, max_hp=60, status=battle.FROZEN)
    decisions = play((awake, frozen), CURES, active=first)
    assert all(kind in ('fight', 'switch') for kind, _ in decisions), decisions
    assert [kind for kind, _ in decisions].count('switch') == (first == 0), decisions
    assert decisions[-1] == ('fight', 1), decisions
    # The wait between switches still holds.
    state = snap(party=(awake, frozen), in_battle=2, items=CURES)
    assert choose_battle(state, awake, gastly(), 0, can_switch=False).kind == 'fight'


def test_a_battler_the_foe_hurts_as_much_as_a_partner_stays_in():
    twin = member('TACKLE', hp=60, max_hp=120)
    for active in (0, 1):
        assert play((twin, twin), CURES, active=active, turns=2) == [('fight', active)] * 2


def test_a_revive_in_the_bag_goes_unused_when_no_fainted_member_could_hurt_the_foe():
    party = (member('TACKLE', hp=30), member('SCRATCH', hp=0), member('THUNDERBOLT', hp=0))
    revive = ((ITEMS['REVIVE'], 2),) + CURES
    assert not battle.hurting_impossible(snap(party=party, in_battle=2, items=revive), party[0], gastly(), 0)
    lost = party[:2]
    assert battle.hurting_impossible(snap(party=lost, in_battle=2, items=revive), lost[0], gastly(), 0)
    assert play(lost, revive, turns=2) == [('fight', 0)] * 2
