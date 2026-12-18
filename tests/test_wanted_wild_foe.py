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
from pokesim.policies.battle import (PRICED_OUT, WEAKEN, bag_catch, choose_battle, critical_odds, damage, gentle_hit,
                                     gentle_odds, knocks_itself_out, throw_chance)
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


def thrown(balls, attempts, enemy=PIDGEY, owned=OWNED):
    """The decision for a kept copy after ``attempts`` throws, with ``balls`` Ultra Balls left."""
    s = state(in_battle=1, owned=owned, party=(STRONG_TACKLE,), items=((ITEMS['ULTRA_BALL'], balls),))
    return choose_battle(s, s.party[0], enemy, 0, catch_attempts=attempts, keeps=lambda: True)


def test_a_kept_copy_throws_past_five_while_the_balls_above_the_reserve_hold_a_catch():
    # A Red run threw five Ultra Balls at a full-HP foe, then fought it with the rest in the bag, and hosted
    # Red runs gave ten foes up the same way with 5 to 24 left. Past the first five a ball goes while the
    # balls above the shop's reserve of 10 hold the throws one catch is expected to take at the foe's HP.
    assert throw_chance(SPECIES[PIDGEY.species]['catch_rate'], ITEMS['ULTRA_BALL'], PIDGEY) > 1 / 3
    assert (thrown(24, 5).kind, thrown(24, 5).catch) == ('item', True)
    assert thrown(13, 9).catch
    # At the reserve the first five are all, as before, so a throw past them never starts a restock.
    assert not thrown(12, 5).catch and not thrown(10, 5).catch
    assert thrown(10, 4).catch


def test_the_throws_past_five_follow_the_catch_chance_at_the_foe_hp():
    # One Ultra Ball catches this copy about 1 time in 10 at full HP and 3 in 10 at a third of it, so 4 balls
    # over the reserve hold a catch only of the worn copy.
    owned, rate = OWNED | {131}, SPECIES[SHINY.species]['catch_rate']
    worn = replace(SHINY, hp=35)
    assert 1 / throw_chance(rate, ITEMS['ULTRA_BALL'], SHINY) > 4 > 1 / throw_chance(rate, ITEMS['ULTRA_BALL'], worn)
    assert not thrown(14, 5, SHINY, owned).catch
    assert thrown(14, 5, worn, owned).catch
    assert thrown(20, 5, SHINY, owned).catch


def once(party, enemy=SHINY, balls=14, ball='ULTRA_BALL', shiny=True, attempts=0, **changes):
    """The decision for a wild shiny, or a legendary, with ``party[0]`` out, ``balls`` of ``ball`` and
    ``attempts`` throws made this battle."""
    changes.setdefault('items', ((ITEMS[ball], balls),))
    s = state(in_battle=1, party=party, enemy_shiny=shiny, enemy_species=enemy.species, enemy_level=enemy.level,
              **changes)
    return choose_battle(s, s.party[0], enemy, 0, catch_attempts=attempts)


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


def test_when_the_priced_hit_cannot_start_the_policy_throws_the_ball(monkeypatch):
    # The fallback loop tried every other move when the chosen one would not start. That other move was
    # never priced and can knock the foe out, and a run loses a foe the catch rule wanted, so the best ball
    # is thrown. The same holds for a capture the PC would keep.
    from pokesim.policies.battle import Decision
    from pokesim.policies.strategic import StrategicPolicy
    two = replace(TACKLER, moves=(33, 98, 0, 0), pp=(35, 30, 0, 0))
    bird = replace(SHINY, species=sid(144), types=(25, 2))
    items = ((ITEMS['POKE_BALL'], 3), (ITEMS['ULTRA_BALL'], 14))
    for enemy, shiny in ((SHINY, True), (bird, False), (PIDGEY, False)):
        policy = StrategicPolicy(seed=1)
        s = state(in_battle=1, party=(two,), enemy_shiny=shiny, enemy_species=enemy.species,
                  enemy_level=enemy.level, items=items, owned=OWNED)
        policy.intent = choose_battle(s, two, enemy, 0, keeps=lambda: True)
        chosen = policy.intent.index
        assert (policy.intent.kind, policy.intent.reason, policy.intent.catch) == ('fight', WEAKEN, True)
        monkeypatch.setattr(policy, '_run', lambda snapshot: ['run'])
        monkeypatch.setattr(policy, '_start_shortcut', lambda s, machine, key, purpose, on_done=None:
                            None if key[:2] == ('move', chosen) else list(key[:2]))
        assert policy._battle_shortcut(s, two, enemy) == ['item', ITEMS['ULTRA_BALL']]
    # Any other wild battle still falls back to the next move.
    policy = StrategicPolicy(seed=1)
    monkeypatch.setattr(policy, '_run', lambda snapshot: ['run'])
    monkeypatch.setattr(policy, '_start_shortcut',
                        lambda s, machine, key, purpose, on_done=None: None if key[1] == 0 else ['move', key[1]])
    s = state(in_battle=1, party=(two,), enemy_species=PIDGEY.species, enemy_level=PIDGEY.level)
    policy.intent = Decision('fight', 0, reason='Attack')
    assert policy._battle_shortcut(s, two, PIDGEY) == ['move', 1]


def test_a_ball_counts_against_the_throw_limit_once_it_leaves_the_bag(monkeypatch):
    # A ball input the game refused, a bag that never opened, spends no ball, so it must not use up the last
    # of the throw limit and end the catch in a retreat. The decided ball and the fallback's ball both count
    # when the shortcut sees the ball leave the bag.
    from types import SimpleNamespace
    from pokesim.policies.battle import Decision
    from pokesim.policies.strategic import StrategicPolicy
    two = replace(TACKLER, moves=(33, 98, 0, 0), pp=(35, 30, 0, 0))
    items = ((ITEMS['POKE_BALL'], 3), (ITEMS['ULTRA_BALL'], 14))
    s = state(in_battle=1, party=(two,), enemy_shiny=True, enemy_species=SHINY.species, enemy_level=SHINY.level,
              items=items, owned=OWNED)
    for fallback in (False, True):
        policy, done = StrategicPolicy(seed=1), []
        policy.intent = choose_battle(s, two, SHINY, 0, keeps=lambda: True) if fallback else Decision('item', 1)
        chosen = policy.intent.index if fallback else None

        def start(snapshot, machine, key, purpose, on_done=None):
            if key[:2] == ('move', chosen):
                return None
            done.append(on_done)
            return list(key[:2])
        monkeypatch.setattr(policy, '_run', lambda snapshot: ['run'])
        monkeypatch.setattr(policy, '_start_shortcut', start)
        assert policy._battle_shortcut(s, two, SHINY) == ['item', ITEMS['ULTRA_BALL']]
        assert policy.catch_attempts == 0
        done[-1](SimpleNamespace(completed=False), None)
        assert policy.catch_attempts == 0
        done[-1](SimpleNamespace(completed=True), None)
        assert policy.catch_attempts == 1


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


def test_wear_counts_a_leech_seed_and_the_toxic_counter():
    # Toxic takes a sixteenth of the HP times its counter, which rises before each tick, and a Leech Seed
    # tick uses and raises the same counter (pokered HandlePoisonBurnLeechSeed_DecreaseOwnHP).
    from pokesim.policies.battle import Foe, wear
    foe = Foe(**asdict(replace(SHINY, hp=100, max_hp=160)))
    assert wear(foe) == 0
    assert wear(replace(foe, seeded=True)) == wear(replace(foe, status=8)) == 10
    toxic = replace(foe, status=8, toxic=2)
    assert wear(toxic) == 30
    assert wear(replace(toxic, seeded=True)) == wear(toxic, turns=2) == 30 + 40


def test_the_foe_is_read_with_its_leech_seed_toxic_counter_and_confusion():
    from pokecore.gen1 import (BIT_BADLY_POISONED, BIT_CONFUSED, BIT_SEEDED, W_ENEMY_BATTLE_STATUS1,
                               W_ENEMY_BATTLE_STATUS2, W_ENEMY_BATTLE_STATUS3, W_ENEMY_TOXIC_COUNTER)
    from pokesim.policies.battle import W_ENEMY_MON, read_battler
    from test_disabled_moves import battler
    memory = bytearray(65536)
    battler(memory, W_ENEMY_MON, replace(SHINY, status=8))
    memory[W_ENEMY_TOXIC_COUNTER] = 3
    foe = read_battler(memory, W_ENEMY_MON)
    # The counter counts only while Toxic is on.
    assert (foe.seeded, foe.toxic, foe.confused) == (False, None, False)
    memory[W_ENEMY_BATTLE_STATUS1] = 1 << BIT_CONFUSED
    memory[W_ENEMY_BATTLE_STATUS2] = 1 << BIT_SEEDED
    memory[W_ENEMY_BATTLE_STATUS3] = 1 << BIT_BADLY_POISONED
    foe = read_battler(memory, W_ENEMY_MON)
    assert (foe.seeded, foe.toxic, foe.confused) == (True, 3, True)


@pytest.mark.parametrize('mid', [52, 40, 41, 124, 60, 13, 19, 63])
def test_a_shiny_never_takes_a_hit_that_can_wear_it_further_or_take_two_turns(mid):
    # A new burn or poison from the hit, a confusion self-hit, or the second tick of wear a charge or a
    # recharge turn brings can knock out a foe the hit left standing.
    big = replace(SHINY, hp=300, max_hp=300)
    hitter = replace(TACKLER, moves=(mid, 0, 0, 0), pp=(10, 0, 0, 0))
    assert gentle_hit(mid, hitter, big)
    decision = once((hitter,), big)
    assert (decision.kind, decision.reason) == ('item', PRICED_OUT)
    # A foe with a status takes no new poison or burn, so only confusion and the second turn rule it out.
    decision = once((hitter,), replace(big, status=2))
    assert decision.kind == ('fight' if mid in (52, 40, 41, 124) else 'item')


def test_a_confused_or_seeded_shiny_gets_no_hit_its_own_turn_could_finish():
    from pokesim.policies.battle import Foe
    foe = Foe(**asdict(SHINY))
    assert once((TACKLER,), foe).reason == WEAKEN
    # Confusion can make it hit itself after the hit.
    assert (once((TACKLER,), replace(foe, confused=True)).reason) == PRICED_OUT
    # A Leech Seed takes a sixteenth after the hit, as poison does.
    edge = replace(foe, hp=int(damage(33, TACKLER, SHINY, worst=True)) + SHINY.max_hp // 16)
    assert gentle_hit(33, TACKLER, edge) and not gentle_hit(33, TACKLER, replace(edge, seeded=True))
    assert once((TACKLER,), replace(edge, seeded=True)).reason != WEAKEN


@pytest.mark.parametrize('mid', [52, 40, 93, 60])
def test_a_kept_copy_gets_no_hit_that_can_wear_it_further_or_confuse_it(mid):
    # The ordinary wanted foe meets the shiny's rules: a new burn or poison, or a confusion whose self-hit can
    # knock it out after the hit, get the ball as it stands, and so does a foe already confused.
    from pokesim.policies.battle import Foe
    hitter = replace(TACKLER, moves=(mid, 0, 0, 0), pp=(25, 0, 0, 0))
    assert gentle_hit(mid, hitter, PIDGEY)
    assert (kept((hitter,)).kind, kept((hitter,)).reason) == ('item', PRICED_OUT)
    # A foe with a status takes no new poison or burn, so only the confusion rules the hit out.
    assert kept((hitter,), replace(PIDGEY, status=2)).reason == (WEAKEN if mid in (52, 40) else PRICED_OUT)
    assert kept((TACKLER,), replace(Foe(**asdict(PIDGEY)), confused=True)).reason == PRICED_OUT


def test_a_kept_copy_gets_no_hit_after_which_its_own_recoil_can_knock_it_out():
    recoiler = replace(PIDGEY, moves=(38, 0, 0, 0), pp=(15, 0, 0, 0))
    assert kept((TACKLER,), recoiler).reason == WEAKEN
    low = replace(recoiler, hp=36)
    assert gentle_hit(33, TACKLER, low)
    assert knocks_itself_out(low, TACKLER, low.hp - damage(33, TACKLER, low, worst=True))
    assert (kept((TACKLER,), low).kind, kept((TACKLER,), low).reason) == ('item', PRICED_OUT)


# A shiny with Double-Edge, whose recoil is a quarter of the damage it deals.
RECOILER = replace(SHINY, moves=(38, 0, 0, 0), pp=(15, 0, 0, 0))


def test_a_shiny_whose_recoil_would_knock_it_out_after_the_hit_gets_no_hit():
    assert once((TACKLER,), RECOILER).reason == WEAKEN
    # At 42 HP the Tackle leaves it 29, and a critical Double-Edge into the Tackler's 120 HP costs it 30.
    low = replace(RECOILER, hp=42)
    assert gentle_hit(33, TACKLER, low)
    assert (once((TACKLER,), low).kind, once((TACKLER,), low).reason) == ('item', PRICED_OUT)


def test_a_critical_that_leaves_the_foe_to_its_own_recoil_is_priced_as_a_knockout():
    # At 46 HP the worst ordinary Tackle leaves the shiny out of its Double-Edge recoil's reach, but a critical
    # at the top roll leaves it where the recoil finishes it. That critical counts against the hit as a
    # critical knockout does, so 40 balls, or a Master Ball it may take, are thrown as it stands.
    low = replace(RECOILER, hp=46)
    assert gentle_hit(33, TACKLER, low)
    assert not knocks_itself_out(low, TACKLER, low.hp - damage(33, TACKLER, low, worst=True))
    assert knocks_itself_out(low, TACKLER, low.hp - damage(33, TACKLER, low, worst=True, critical=True))
    assert gentle_odds(33, TACKLER, low)[0] == 1 - critical_odds(33, TACKLER)
    assert once((TACKLER,), low, balls=40).reason == PRICED_OUT
    master = dict(items=((ITEMS['ULTRA_BALL'], 14), (ITEMS['MASTER_BALL'], 1)), owned=LEGENDS)
    assert once((TACKLER,), low, **master).reason == PRICED_OUT


def test_the_bag_after_a_hit_counts_the_poison_that_keeps_ticking():
    # Seismic Toss leaves a poisoned bird at 11 HP, and its poison takes 10 after each turn, so one ball
    # gets a throw at 1 HP and the second never does. Priced at 11 HP, both balls made the hit look worth it.
    bird = replace(SHINY, species=sid(144), types=(25, 2), hp=80, max_hp=160, status=8)
    tosser = replace(TACKLER, level=69, moves=(69, 0, 0, 0), pp=(20, 0, 0, 0))
    assert gentle_hit(69, tosser, bird)
    decision = once((tosser,), bird, balls=2, ball='POKE_BALL', shiny=False)
    assert (decision.kind, decision.reason) == ('item', PRICED_OUT)


def test_a_legendary_prices_only_the_throws_left_under_its_cap():
    # 50 throws catch this bird as it stands more often than after a hit that risks a critical knockout,
    # but with one throw left under the cap the hit that makes that throw better wins.
    bird = replace(SHINY, species=sid(144), types=(25, 2), hp=60, max_hp=160)
    hitter = replace(TACKLER, attack=190)
    items = ((ITEMS['ULTRA_BALL'], 99), (ITEMS['GREAT_BALL'], 99))
    assert damage(33, hitter, bird, worst=True) < bird.hp <= damage(33, hitter, bird, worst=True, critical=True)
    assert once((hitter,), bird, shiny=False, items=items).reason == PRICED_OUT
    assert once((hitter,), bird, shiny=False, items=items, attempts=49).reason == WEAKEN


def test_a_partner_must_outlast_the_worst_entry_hit():
    # A two-to-five move averages three hits, but all five land one turn in eight.
    fury = replace(SHINY, moves=(31, 0, 0, 0), pp=(20, 0, 0, 0))
    weak = replace(TACKLER, hp=36, max_hp=36)
    assert damage(31, fury, weak) < weak.hp <= damage(31, fury, weak, worst=True)
    assert once((STRONG, weak), fury).kind != 'switch'
    sturdy = replace(TACKLER, hp=65, max_hp=65)
    assert damage(31, fury, sturdy, worst=True) < sturdy.hp
    assert (once((STRONG, sturdy), fury).kind, once((STRONG, sturdy), fury).index) == ('switch', 1)


def test_no_switch_gives_a_foe_whose_recoil_can_knock_it_out_a_free_turn():
    # A catcher with Sing comes in, unless the foe's critical Double-Edge into it costs the foe all it has left.
    sleeper = mon(level=30, hp=90, max_hp=90, moves=(47, 33, 0, 0), pp=(15, 35, 0, 0), attack=40, defense=40)
    assert (once((STRONG, sleeper), RECOILER).kind, once((STRONG, sleeper), RECOILER).index) == ('switch', 1)
    assert once((STRONG, sleeper), replace(RECOILER, hp=20)).kind != 'switch'
    # The same holds for a partner that weakens a long shot the PC would keep.
    chipper = mon(level=30, hp=200, max_hp=200, defense=30, attack=20, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0))
    s, enemy = meeting(113, (STRONG, chipper), owned=frozenset({1, 113}))
    foe = replace(enemy, moves=(38, 0, 0, 0), pp=(15, 0, 0, 0), attack=150, max_hp=100)
    for hp, kind in ((60, 'switch'), (48, 'item')):
        assert choose_battle(s, s.party[0], replace(foe, hp=hp), 0, keeps=lambda: True).kind == kind


# A poisoned shiny one Tackle from this partner barely scratches, and the partner itself.
POISONED = replace(SHINY, hp=38, max_hp=40, status=8)
SCRATCHER = mon(level=30, hp=200, max_hp=200, attack=5, defense=200, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0))


def test_a_partner_must_beat_the_bag_thrown_from_the_current_menu():
    # The switch turn's poison tick costs the bag a throw before the foe faints. Against the bag after that
    # turn the partner's hit looked worth it, against throwing now it is not.
    rate, items = SPECIES[SHINY.species]['catch_rate'], ((ITEMS['POKE_BALL'], 20),)
    assert bag_catch(items, rate, POISONED) > bag_catch(items, rate, replace(POISONED, hp=36))
    assert once((STRONG, SCRATCHER), POISONED, items=items).kind == 'item'


def test_a_wearing_shiny_gets_the_master_ball_before_its_wear_can_knock_it_out():
    # Thrown after 30 Poké Balls, the Master Ball found a foe its poison had knocked out after 19 turns.
    # It goes on the last turn the foe stands, so a bag with one catches it for sure.
    rate = SPECIES[SHINY.species]['catch_rate']
    assert bag_catch(((ITEMS['POKE_BALL'], 30),), rate, POISONED, master=True) == 1.0
    master = dict(items=((ITEMS['POKE_BALL'], 10), (ITEMS['MASTER_BALL'], 1)), owned=LEGENDS)
    for hp, index in ((2, 1), (3, 0)):
        decision = once((STRONG,), replace(POISONED, hp=hp), **master)
        assert (decision.kind, decision.index) == ('item', index)


def test_a_hit_that_brings_the_master_ball_forward_loses_the_tie_to_the_ball():
    # A level 34 Seismic Toss leaves the poisoned shiny at 4 HP, so its poison makes the Master Ball due on
    # the next throw. With the Master Ball both plans are sure, and throwing now has 18 ordinary throws
    # before it where the hit has none, so the ball goes first.
    tosser = mon(level=34, hp=200, max_hp=200, moves=(69, 0, 0, 0), pp=(20, 0, 0, 0))
    master = dict(items=((ITEMS['POKE_BALL'], 30), (ITEMS['MASTER_BALL'], 1)), owned=LEGENDS)
    rate = SPECIES[SHINY.species]['catch_rate']
    assert bag_catch(master['items'], rate, replace(POISONED, hp=4), master=True, hit=True) == 1.0
    decision = once((tosser,), POISONED, **master)
    assert (decision.kind, decision.index) == ('item', 0)
