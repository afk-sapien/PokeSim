"""What a Red, Blue or Yellow battle does with a wild foe it wants to catch.

A missing entry and a copy the PC would keep meet the same rules (battle.wanted_wild_foe): a foe that can
end the battle gets a ball first, a status move or a partner helps, then a hit whose worst ordinary roll
leaves the foe standing weakens it whenever that beats a ball as it stands with a critical knockout priced in,
before or after a status lands. A shiny or a legendary prices the same hit over every ball in the bag, and a
partner with such a hit comes in when the battler has none. A critical is judged on the stats the cartridge
uses for it, so a stat stage or a badge never hides a knockout. A long shot nobody can weaken waits for later,
and anything else gets a ball as it stands on any goal. A copy the PC
would keep also asks that its catcher is safe, and inside the throw band safe means only that the catcher
survives the foe's next hit plus its own poison or burn.
"""
from dataclasses import asdict, replace

import pytest

from pokesim.planning.stance import HUNT, STORY, TRAIN
from pokesim.policies.battle import PRICED_OUT, WEAKEN, choose_battle, critical_odds, damage, gentle_hit, throw_chance
from pokesim.strategy_data import ITEMS, SPECIES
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
    assert critical_odds(33, tackler) < 0.1
    assert kept((tackler,)).kind == 'fight'
    # Slash from a species with base Speed 50 is critical 200 times in 256, and its critical would knock
    # the Pidgey out, so a ball as it stands beats the hit.
    slasher = replace(TACKLER, species=sid(98), moves=(163, 0, 0, 0), pp=(20, 0, 0, 0), attack=40)
    assert damage(163, slasher, PIDGEY, worst=True) < PIDGEY.hp <= damage(163, slasher, PIDGEY, worst=True, critical=True)
    assert critical_odds(163, slasher) == 200 / 256
    decision = kept((slasher,))
    assert (decision.kind, decision.reason) == ('item', PRICED_OUT)


def test_a_two_hit_move_risks_one_critical_roll():
    # Generation I rolls the critical and the damage once a move, and each hit repeats them, so both kicks
    # are critical or neither is. One roll at about 1 in 5 leaves the hit worth more than a ball as it
    # stands, and two rolls would not.
    worn = replace(PIDGEY, hp=30)
    kicker = mon(species=sid(125), level=32, hp=120, max_hp=120, moves=(24, 0, 0, 0), pp=(30, 0, 0, 0), attack=55)
    assert gentle_hit(24, kicker, worn) and damage(24, kicker, worn, worst=True, critical=True) >= worn.hp
    assert 0.2 < critical_odds(24, kicker) < 0.21
    assert (kept((kicker,), worn).kind, kept((kicker,), worn).reason) == ('fight', WEAKEN)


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


# A wild shiny, which an Ultra Ball catches about one throw in ten at full HP.
SHINY = mon(species=sid(131), level=30, hp=100, max_hp=100, types=(21, 25), moves=(33, 0, 0, 0), pp=(35, 0, 0, 0),
            attack=60, defense=60, speed=50, special=60)
LEGENDS = frozenset({1, 144, 145, 146, 150})


def once(party, enemy=SHINY, balls=14, ball='ULTRA_BALL', shiny=True, **changes):
    """The decision for a wild shiny, or a legendary, with ``party[0]`` out and ``balls`` of ``ball``."""
    changes.setdefault('items', ((ITEMS[ball], balls),))
    s = state(in_battle=1, party=party, enemy_shiny=shiny, enemy_species=enemy.species, enemy_level=enemy.level,
              **changes)
    return choose_battle(s, s.party[0], enemy, 0)


@pytest.mark.parametrize('ball', ['POKE_BALL', 'ULTRA_BALL'])
def test_a_full_hp_shiny_gets_a_hit_that_cannot_knock_it_out_before_a_ball(ball):
    # A full-HP shiny missed 14 Ultra Balls, about 1 in 5 for the whole bag. A Tackle whose critical at the
    # top roll leaves it standing risks nothing and raises the chance of every throw after it.
    assert 0.10 < throw_chance(SPECIES[SHINY.species]['catch_rate'], ITEMS['ULTRA_BALL'], SHINY) < 0.11
    assert gentle_hit(33, TACKLER, SHINY) and damage(33, TACKLER, SHINY, worst=True, critical=True) < SHINY.hp
    decision = once((TACKLER,), ball=ball)
    assert (decision.kind, decision.index, decision.catch, decision.reason) == ('fight', 0, True, WEAKEN)


def test_a_shiny_brings_in_the_partner_whose_hit_cannot_knock_it_out():
    # Every move of the battler out knocks the shiny out or does nothing, so the partner with the Tackle comes in.
    assert not any(gentle_hit(mid, STRONG, SHINY) for mid in STRONG.moves if mid)
    decision = once((STRONG, TACKLER))
    assert (decision.kind, decision.index, decision.catch) == ('switch', 1, True)
    # With nobody who can weaken it, the ball is thrown.
    assert once((STRONG,)).kind == 'item'


def test_a_shiny_prices_a_critical_knockout_over_the_whole_bag():
    # A critical Tackle at the top roll would knock this shiny out, one hit in 12. With 14 balls the hit still
    # raises the chance the bag catches it, and 40 balls nearly always catch it as it stands.
    small = replace(SHINY, hp=30, max_hp=30)
    hitter = replace(TACKLER, attack=100)
    assert damage(33, hitter, small, worst=True) < small.hp <= damage(33, hitter, small, worst=True, critical=True)
    assert once((hitter,), small).kind == 'fight'
    assert (once((hitter,), small, balls=40).kind, once((hitter,), small, balls=40).reason) == ('item', PRICED_OUT)
    # A Master Ball the shiny may take catches it for sure, so the hit that risks a knockout gives way,
    # and the one that risks nothing still saves balls.
    master = dict(items=((ITEMS['ULTRA_BALL'], 14), (ITEMS['MASTER_BALL'], 1)), owned=LEGENDS)
    assert once((hitter,), small, **master).reason == PRICED_OUT
    assert once((TACKLER,), **master).reason == WEAKEN


def test_a_legendary_meets_the_same_test_and_the_master_ball_still_comes_first():
    bird = replace(SHINY, species=sid(144), types=(25, 2))
    decision = once((TACKLER,), bird, shiny=False)
    assert (decision.kind, decision.index, decision.reason) == ('fight', 0, WEAKEN)
    decision = once((TACKLER,), bird, shiny=False, items=((ITEMS['ULTRA_BALL'], 14), (ITEMS['MASTER_BALL'], 1)))
    assert (decision.kind, decision.index) == ('item', 1)


# DVs that give the shiny a Defense of 60 at level 30, as the cartridge computes it.
OWN_DVS = (11, 15, 12, 15, 15)


def test_a_critical_ignores_a_raised_defense_and_a_lowered_attack():
    # A critical hit uses the battler's party copy and the foe's stats from its species, level and DVs, so
    # two raised Defense stages on the foe, or a halved Attack on the battler, hide its knockout only from
    # the battle stats. With 40 balls the ball as it stands wins, as it does with no stage at all.
    small = replace(SHINY, hp=30, max_hp=30)
    hitter = replace(TACKLER, attack=100)
    raised = replace(small, defense=small.defense * 2, dvs=OWN_DVS)
    assert damage(33, hitter, raised, worst=True, critical=True) < small.hp <= damage(33, hitter, small, worst=True, critical=True)
    decision = once((hitter,), raised, balls=40)
    assert (decision.kind, decision.reason) == ('item', PRICED_OUT)
    lowered = replace(hitter, attack=hitter.attack // 2)
    assert damage(33, lowered, small, worst=True, critical=True) < small.hp
    s = state(in_battle=1, party=(hitter,), enemy_shiny=True, enemy_species=small.species, enemy_level=small.level,
              items=((ITEMS['ULTRA_BALL'], 40),))
    decision = choose_battle(s, lowered, small, 0)
    assert (decision.kind, decision.reason) == ('item', PRICED_OUT)


def test_a_partner_is_judged_with_its_badge_boost():
    # Sent out, a partner's Attack rises by an eighth with the Boulder Badge, and then its Tackle at the top
    # roll knocks the shiny out, so it is no partner for the catch.
    small = replace(SHINY, hp=30, max_hp=30)
    partner = replace(TACKLER, attack=143)
    assert damage(33, partner, small, worst=True) < small.hp <= damage(33, replace(partner, attack=160), small, worst=True)
    assert once((STRONG, partner), small).kind == 'switch'
    assert once((STRONG, partner), small, badges=1).kind == 'item'


def test_the_policy_uses_the_priced_hit_on_a_shiny_or_a_legendary_rather_than_leaving(monkeypatch):
    # A full-HP shiny got the priced hit and the battle ended on turn one with no ball thrown, because the
    # policy still left whenever a shiny or an uncaught legendary met any move but sleep or paralysis.
    from pokesim.policies.battle import Decision
    from pokesim.policies.strategic import StrategicPolicy
    bird = replace(SHINY, species=sid(144), types=(25, 2))
    for enemy, shiny in ((SHINY, True), (bird, False)):
        policy = StrategicPolicy(seed=1)
        monkeypatch.setattr(policy, '_run', lambda snapshot: ['run'])
        monkeypatch.setattr(policy, '_start_shortcut', lambda s, machine, key, purpose, on_done=None: ['move', key[1]])
        s = state(in_battle=1, party=(TACKLER,), enemy_shiny=shiny, enemy_species=enemy.species,
                  enemy_level=enemy.level, items=((ITEMS['ULTRA_BALL'], 14),))
        policy.intent = choose_battle(s, TACKLER, enemy, 0)
        assert (policy.intent.kind, policy.intent.reason) == ('fight', WEAKEN)
        assert policy._battle_shortcut(s, TACKLER, enemy) == ['move', 0]
        # A move no catch rule chose still leaves rather than risk the knockout.
        policy.intent = Decision('fight', 0, reason='Attack')
        assert policy._battle_shortcut(s, TACKLER, enemy) == ['run']


def test_when_the_priced_hit_cannot_start_the_policy_never_falls_back_to_another_attack(monkeypatch):
    # The fallback loop tried every other move when the chosen one would not start. On a shiny or an
    # uncaught legendary that other move was never priced and can knock it out, so the policy leaves.
    from pokesim.policies.battle import Decision
    from pokesim.policies.strategic import StrategicPolicy
    two = replace(TACKLER, moves=(33, 98, 0, 0), pp=(35, 30, 0, 0))
    bird = replace(SHINY, species=sid(144), types=(25, 2))
    for enemy, shiny in ((SHINY, True), (bird, False)):
        policy = StrategicPolicy(seed=1)
        s = state(in_battle=1, party=(two,), enemy_shiny=shiny, enemy_species=enemy.species,
                  enemy_level=enemy.level, items=((ITEMS['ULTRA_BALL'], 14),))
        policy.intent = choose_battle(s, two, enemy, 0)
        chosen = policy.intent.index
        assert (policy.intent.kind, policy.intent.reason) == ('fight', WEAKEN)
        monkeypatch.setattr(policy, '_run', lambda snapshot: ['run'])
        monkeypatch.setattr(policy, '_start_shortcut', lambda s, machine, key, purpose, on_done=None:
                            None if key[1] == chosen else ['move', key[1]])
        assert policy._battle_shortcut(s, two, enemy) == ['run']
    # Any other wild battle still falls back to the next move.
    policy = StrategicPolicy(seed=1)
    monkeypatch.setattr(policy, '_run', lambda snapshot: ['run'])
    monkeypatch.setattr(policy, '_start_shortcut',
                        lambda s, machine, key, purpose, on_done=None: None if key[1] == 0 else ['move', key[1]])
    s = state(in_battle=1, party=(two,), enemy_species=PIDGEY.species, enemy_level=PIDGEY.level)
    policy.intent = Decision('fight', 0, reason='Attack')
    assert policy._battle_shortcut(s, two, PIDGEY) == ['move', 1]


def test_damage_quarters_attack_and_defense_once_either_is_over_255():
    # The cartridge quarters both stats once either is over 255 and doubles the level for a critical
    # (pokered GetDamageVarsForPlayerAttack). A critical Swift at level 75 from an Attack of 256 on a Defense
    # of 139 does 142, where Attack over Defense unquartered priced 139.5.
    assert damage(129, mon(level=75, attack=256), replace(SHINY, defense=139), worst=True, critical=True) == 142
    # A top ordinary Pay Day at level 100 from an Attack of 256 on a Defense of 27 does 360, so it is no gentle
    # hit on a foe with 350 HP. Unquartered it priced about 346 with the critical share.
    payer = mon(level=100, attack=256, moves=(6, 0, 0, 0), pp=(20, 0, 0, 0))
    foe = replace(SHINY, hp=350, max_hp=350, defense=27)
    assert damage(6, payer, foe, worst=True) >= 360
    assert not gentle_hit(6, payer, foe)


def test_a_critical_on_a_transformed_foe_uses_the_species_it_turned_into():
    # Transform copies the species and the DVs over the foe, and a critical reads the foe's stats from the
    # species in battle (pokered GetEnemyMonStat), not the one that was met.
    from pokesim.policies.battle import Foe, unmodified
    met = replace(SHINY, species=sid(132), dvs=OWN_DVS)
    copy = Foe(**asdict(met), form=SHINY.species)
    assert unmodified(copy).defense == unmodified(replace(SHINY, dvs=OWN_DVS)).defense != unmodified(met).defense


def test_set_damage_moves_skip_the_type_chart():
    # SonicBoom, Dragon Rage, Super Fang and Psywave set their damage and never meet the type chart, so a
    # Ghost takes them (pokered SetDamageEffects).
    ghost = replace(SHINY, types=(8, 3))
    assert damage(49, TACKLER, ghost) == 20
    assert all(damage(mid, TACKLER, ghost) > 0 for mid in (82, 162, 149))


def test_a_jump_kick_is_no_gentle_hit():
    # A Jump Kick that misses costs its user, as recoil does.
    kicker = replace(TACKLER, moves=(26, 0, 0, 0), pp=(25, 0, 0, 0))
    assert damage(26, kicker, SHINY, worst=True, critical=True) < SHINY.hp
    assert not gentle_hit(26, kicker, SHINY)
