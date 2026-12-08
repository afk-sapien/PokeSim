"""What a Red, Blue or Yellow battle does with a wild foe it wants to catch.

A missing entry and a copy the PC would keep meet the same rules (battle.wanted_wild_foe): a foe that can
end the battle gets a ball first, a status move or a partner helps, then a hit whose worst ordinary roll
leaves the foe standing weakens it whenever that beats a ball as it stands with a critical knockout priced in,
before or after a status lands. A long shot nobody can weaken waits for later, and anything else gets a ball
as it stands on any goal. A copy the PC
would keep also asks that its catcher is safe, and inside the throw band safe means only that the catcher
survives the foe's next hit plus its own poison or burn.
"""
from dataclasses import replace

import pytest

from pokesim.planning.stance import HUNT, STORY, TRAIN
from pokesim.policies.battle import PRICED_OUT, choose_battle, critical_odds, damage, gentle_hit
from test_collection import sid, state
from test_gen1_long_odds import HELPER, LEAD, meeting
from test_strategy import mon

# A Pidgey the run owns, which the PC would keep.
PIDGEY = mon(species=sid(16), level=20, hp=60, max_hp=60, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0))
OWNED = frozenset({1, 16})


def kept(party, enemy=PIDGEY, kind=STORY, **changes):
    """The decision for a wild ``enemy`` the PC would keep, with ``party[0]`` out."""
    s = state(in_battle=1, owned=OWNED, party=party, **changes)
    return choose_battle(s, s.party[0], enemy, 0, kind=kind, keeps=lambda: True)


# An Ivysaur whose every attack knocks the target out, crits or not.
STRONG = replace(LEAD, attack=250, special=250)


@pytest.mark.parametrize('kind', [STORY, TRAIN, HUNT])
def test_a_kept_long_shot_brings_in_the_partner_that_can_weaken_it_on_any_goal(kind):
    s, enemy = meeting(114, (STRONG, HELPER), owned=frozenset({1, 114}))
    assert not any(0 < damage(mid, STRONG, enemy) < enemy.hp for mid in STRONG.moves if mid)
    decision = choose_battle(s, s.party[0], enemy, 0, kind=kind, keeps=lambda: True)
    assert (decision.kind, decision.index, decision.catch) == ('switch', 1, True)
    # Nobody here can weaken it, so it waits for a new move, member or ball, as a missing entry does.
    s, enemy = meeting(114, (STRONG,), owned=frozenset({1, 114}))
    decision = choose_battle(s, s.party[0], enemy, 0, kind=kind, keeps=lambda: True)
    assert (decision.kind, decision.defer) == ('run', True)


# A battler whose Tackle knocks the Pidgey out at any roll. Its resisted Vine Whip would leave it standing.
STRONG_TACKLE = mon(level=50, hp=150, max_hp=150, attack=250, special=250, speed=120, moves=(33, 45, 0, 0),
                    pp=(35, 40, 0, 0))


@pytest.mark.parametrize('kind', [STORY, TRAIN])
def test_a_kept_capture_every_move_would_knock_out_gets_a_ball_as_it_stands(kind):
    assert not any(gentle_hit(mid, STRONG_TACKLE, PIDGEY) for mid in STRONG_TACKLE.moves if mid)
    decision = kept((STRONG_TACKLE,), kind=kind)
    assert (decision.kind, decision.reason) == ('item', 'Catch the capture as it stands, since every move would knock it out')


# A battler whose Tackle at the top roll leaves the Pidgey standing, though over 1 in 2.5 of its HP.
TACKLER = mon(level=32, hp=120, max_hp=120, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0), attack=64)


def test_a_kept_copy_at_full_hp_whose_worst_hit_leaves_it_standing_gets_the_move():
    assert damage(33, TACKLER, PIDGEY) * 2.5 >= PIDGEY.hp > damage(33, TACKLER, PIDGEY, worst=True)
    assert gentle_hit(33, TACKLER, PIDGEY)
    decision = kept((TACKLER,))
    assert (decision.kind, decision.index, decision.catch) == ('fight', 0, True)


def test_a_critical_that_could_knock_the_foe_out_is_priced_not_banned():
    # A critical Tackle would knock the Pidgey out, but one hit in 12 is critical and the hit nearly
    # doubles the chance a ball catches.
    tackler = replace(TACKLER, attack=80)
    assert damage(33, tackler, PIDGEY, worst=True) < PIDGEY.hp <= damage(33, tackler, PIDGEY, worst=True, critical=True)
    assert critical_odds(33, tackler)[0] < 0.1
    assert kept((tackler,)).kind == 'fight'
    # Slash from a species with base Speed 50 is critical 200 times in 256, and its critical would knock
    # the Pidgey out, so a ball as it stands beats the hit.
    slasher = replace(TACKLER, species=sid(98), moves=(163, 0, 0, 0), pp=(20, 0, 0, 0), attack=40)
    assert damage(163, slasher, PIDGEY, worst=True) < PIDGEY.hp <= damage(163, slasher, PIDGEY, worst=True, critical=True)
    assert critical_odds(163, slasher)[0] == 200 / 256
    decision = kept((slasher,))
    assert (decision.kind, decision.reason) == ('item', PRICED_OUT)


def test_a_foe_with_a_status_gets_the_same_hit_test_before_a_ball():
    asleep = replace(PIDGEY, status=2)
    assert (kept((TACKLER,), asleep).kind, kept((TACKLER,), asleep).index) == ('fight', 0)
    # With no hit that leaves it standing, the sleeping copy gets a ball as it stands.
    assert kept((STRONG_TACKLE,), asleep).kind == 'item'
    # Poison takes a sixteenth of the foe's HP after its turn, so the hit must leave room for it.
    poisoned = replace(PIDGEY, hp=31, status=8)
    assert damage(33, TACKLER, poisoned, worst=True) < poisoned.hp
    assert not gentle_hit(33, TACKLER, poisoned) and gentle_hit(33, TACKLER, replace(poisoned, status=0))
    assert kept((TACKLER,), poisoned).kind == 'item'


# A Pidgey inside the throw band, and a poisoned catcher.
HURT = replace(PIDGEY, hp=15)
CATCHER = mon(level=30, hp=90, max_hp=96, status=8)
INCOMING = damage(33, HURT, CATCHER, worst=True)
POISON = CATCHER.max_hp // 16


@pytest.mark.parametrize('kind', [STORY, TRAIN])
def test_a_poisoned_or_worn_catcher_throws_inside_the_band_when_it_survives_the_next_turn(kind):
    assert kept((CATCHER,), HURT, kind).kind == 'item'
    # Its HP is over the foe's next hit plus the poison, by one.
    edge = replace(CATCHER, hp=int(INCOMING) + POISON + 1)
    assert kept((edge,), HURT, kind).kind == 'item'
    # A healthy catcher at a sliver over the foe's next hit throws too.
    worn = replace(CATCHER, status=0, hp=int(INCOMING) + 1)
    assert kept((worn,), HURT, kind).kind == 'item'


@pytest.mark.parametrize('kind', [STORY, TRAIN])
def test_a_catcher_the_next_turn_would_knock_out_switches_or_leaves_and_never_throws(kind):
    fainting = replace(CATCHER, hp=int(INCOMING) + POISON)
    decision = kept((fainting,), HURT, kind)
    assert (decision.kind, decision.catch) == ('run', True)
    # A partner that survives the foe's next hit comes in to throw instead.
    partner = mon(level=30, hp=90, max_hp=90)
    decision = kept((fainting, partner), HURT, kind)
    assert (decision.kind, decision.index) == ('switch', 1)
    # A partner the next hit would knock out is no help.
    weak = replace(partner, hp=1)
    assert kept((fainting, weak), HURT, kind).kind == 'run'


@pytest.mark.parametrize('kind', [STORY, TRAIN])
def test_the_band_judges_the_worst_ordinary_hit_not_the_mean_one(kind):
    # A two-to-five move averages three hits, but all five land one turn in eight.
    fury = replace(HURT, moves=(31, 0, 0, 0), pp=(20, 0, 0, 0))
    mean, worst = damage(31, fury, CATCHER), damage(31, fury, CATCHER, worst=True)
    catcher = replace(CATCHER, status=0, hp=int(mean) + 1)
    assert mean < catcher.hp <= worst
    assert kept((catcher,), fury, kind).kind == 'run'
    assert kept((replace(catcher, hp=int(worst) + 1),), fury, kind).kind == 'item'
    # A single hit at the top damage roll, which the mean roll sits under.
    strong = replace(HURT, attack=100)
    mean, worst = damage(33, strong, CATCHER), damage(33, strong, CATCHER, worst=True)
    catcher = replace(CATCHER, status=0, hp=int(mean) + 1)
    assert mean < catcher.hp <= worst
    assert kept((catcher,), strong, kind).kind == 'run'
    # The worst hit assumes no critical, but never falls under the mean, whose critical share it keeps.
    assert all(damage(mid, strong, CATCHER, worst=True) >= damage(mid, strong, CATCHER) for mid in (33, 31, 163, 149))


def test_outside_the_band_a_poisoned_catcher_is_no_catcher():
    # Nothing changes above the band: the catch rule passes and the stance decides.
    assert not kept((CATCHER,), PIDGEY, TRAIN).catch
