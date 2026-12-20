from dataclasses import asdict, replace

import pytest

from pokesim.battle_power import REFERENCE_TYPES, battle_power, battler, moveset_score, type_outcomes, type_powers
from pokesim.pokemon import stored_strength
from pokesim.policies.battle import replacement_slot
from pokesim.policies.collection import Collection, EVOS
from pokesim.policies.move_development import evolution_wait, hm_upgrade
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.strategy_data import ITEMS, MAPS, SPECIES
from pokesim.web.pokedex import live_status
from test_collection import state
from shortcut_fakes import Recorder


def partner(name='STARMIE', **changes):
    species = next(sid for sid, data in SPECIES.items() if data['name'] == name)
    return {'species': species, 'level': 90, 'dvs': [11, 13, 14, 9, 15],
            'stat_exp': [65535] * 5, 'moves': [33, 0, 0, 0], **changes}


def live(mon):
    return replace(battler(mon), dvs=tuple(mon['dvs']), stat_exp=tuple(mon['stat_exp']),
                   pp=tuple(35 if mid else 0 for mid in mon['moves']))


def test_surf_improves_actual_starmie_but_does_not_change_stat_power():
    tackle = partner()
    surf = {**tackle, 'moves': [33, 57, 0, 0]}
    assert battle_power(surf) > battle_power(tackle) * 2
    assert stored_strength(tackle) == stored_strength(surf)
    assert live_status({'storage': {'pokemon': [tackle]}})['storage']['pokemon'][0]['battle_power'] == battle_power(tackle)


def test_move_score_uses_the_attacking_stat_for_the_move_type():
    base = battler(partner())
    physical = replace(base, attack=300, special=100)
    special = replace(base, attack=100, special=300)
    assert moveset_score(physical, (33,)) > moveset_score(special, (33,))
    assert moveset_score(special, (57,)) > moveset_score(physical, (57,))


def test_power_is_stable_when_hurt_or_out_of_pp_and_unknown_is_unavailable():
    base = partner(moves=[57, 94, 105, 0])
    assert battle_power(base) == battle_power({**base, 'hp': 0, 'status': 64, 'pp': [0] * 4})
    assert battle_power({**base, 'moves': None}) is None
    assert battle_power({**base, 'moves': [999]}) is None
    assert battle_power({**base, 'dvs': []}) is None
    assert battle_power({**base, 'moves': [0] * 4}) == 0


def test_coverage_and_recovery_help_but_duplicate_moves_do_not_stack():
    mon = battler(partner())
    assert moveset_score(mon, (57, 85)) > moveset_score(mon, (57,))
    assert moveset_score(mon, (57, 105)) > moveset_score(mon, (57,))
    assert moveset_score(mon, (57, 57)) == moveset_score(mon, (57,))
    assert moveset_score(mon, (105, 106)) == 0
    assert moveset_score(mon, (90,)) == 0
    assert moveset_score(mon, (153,)) < moveset_score(mon, (57,))


def test_night_shade_scores_its_level_damage_though_its_data_power_is_0():
    haunter = battler(partner('HAUNTER', level=50, moves=[101, 0, 0, 0]))
    assert moveset_score(haunter, (101,)) > moveset_score(haunter, (122,))
    # Psywave hits for three quarters of the level on average and misses more, so it adds nothing here.
    assert moveset_score(haunter, (101, 149)) == moveset_score(haunter, (101,))


def test_every_fixed_damage_move_scores_the_damage_it_deals():
    from pokesim.policies.battle import damage
    from pokesim.strategy_data import MOVES
    mon = battler(partner('RATICATE', level=50))
    hp = 3 * mon.level + 10
    enemy = replace(mon, species=0, hp=hp, max_hp=hp, types=(20, 20))
    for name in ('NIGHT_SHADE', 'SEISMIC_TOSS', 'DRAGON_RAGE', 'SONICBOOM', 'SUPER_FANG', 'PSYWAVE'):
        mid = next(k for k, move in MOVES.items() if move['name'] == name)
        assert damage(mid, mon, enemy) > 0, name
        assert moveset_score(mon, (mid,)) > 0, name


def test_hyper_beam_pays_its_recharge_unless_it_knocks_out(monkeypatch):
    from pokesim.policies.battle import damage, move_score
    from pokesim.strategy_data import MOVES
    beam = next(k for k, move in MOVES.items() if move['name'] == 'HYPER_BEAM')
    # The same hit with no recharge, under a move id the data does not use.
    monkeypatch.setitem(MOVES, 250, {**MOVES[beam], 'name': 'NO_RECHARGE', 'effect': 'NO_ADDITIONAL_EFFECT'})
    mon = battler(partner('RATICATE', level=50))
    hit = int(damage(beam, mon, mon))
    sturdy, frail = replace(mon, hp=hit * 3, max_hp=hit * 3), replace(mon, hp=hit // 2, max_hp=hit // 2)
    assert move_score(beam, mon, sturdy) == pytest.approx(move_score(250, mon, sturdy) * 0.6)
    assert move_score(beam, mon, frail) == move_score(250, mon, frail)
    # No reference foe falls to one hit from this attack, so every hit pays the recharge.
    weak = replace(mon, attack=20)
    assert moveset_score(weak, (beam,)) == pytest.approx(moveset_score(weak, (250,)) * 0.5)


def test_counter_deals_no_damage_of_its_own_though_the_data_gives_it_no_effect():
    from pokesim.policies.battle import damage, move_score
    from pokesim.strategy_data import MOVES
    counter = next(k for k, move in MOVES.items() if move['name'] == 'COUNTER')
    assert MOVES[counter]['effect'] == 'NO_ADDITIONAL_EFFECT'
    mon = battler(partner('RATICATE', level=50))
    assert damage(counter, mon, mon) == 0.0
    assert move_score(counter, mon, mon) < 0
    assert moveset_score(mon, (counter,)) == 0


def test_move_learning_considers_special_stat_and_keeps_hms():
    mon = replace(battler(partner()), moves=(57, 33, 70, 105))
    assert replacement_slot(mon, 94) == 1
    assert replacement_slot(replace(mon, moves=(15, 19, 57, 70)), 94) is None


def test_staryu_waits_for_water_gun_and_recover_before_stone_evolution():
    mon = partner('STARYU', level=15)
    evo = EVOS[mon['species']][0]
    assert evolution_wait(mon, evo) == (17, 55)
    assert evolution_wait({**mon, 'moves': [33, 57, 0, 0]}, evo) == (27, 105)
    collection = Collection()
    collection.project = {'method': 'evolve', 'parent': mon['species'],
                          'species': evo['species'], 'evolution': evo}
    s = state(party=(live(mon),), items=((ITEMS['WATER_STONE'], 1),))
    goal = collection.goal(s)
    assert goal.key == 'collect_train'
    assert 'Water Gun' in goal.title
    assert goal.targets
    ready = partner('STARYU', level=50, moves=[57, 105, 129, 113])
    assert collection.goal(replace(s, party=(live(ready),))).key == 'collect_evolve'


def test_non_stone_evolution_and_finished_learnsets_are_not_delayed():
    mon = partner('BULBASAUR', level=15)
    assert evolution_wait(mon, EVOS[mon['species']][0]) is None
    old = partner('STARYU', level=100)
    assert evolution_wait(old, EVOS[old['species']][0]) is None


def test_existing_surf_user_does_not_prevent_teaching_starmie():
    weak = live(partner())
    other = live(partner('LAPRAS', moves=[57, 58, 34, 47]))
    s = state(party=(weak, other), items=((ITEMS['HM03'], 1),))
    _, target, item, move, _ = hm_upgrade(s)
    assert (target, item, move) == (0, ITEMS['HM03'], 57)
    taught = replace(weak, moves=(33, 57, 0, 0))
    assert hm_upgrade(replace(s, party=(taught, other))) is None
    assert hm_upgrade(replace(s, items=())) is None
    assert hm_upgrade(replace(s, party=(replace(weak, moves=(33, 55, 106, 129)),))) is None


def test_policy_opens_hm_menu_for_specific_partner_and_bounds_retries():
    s = state(party=(live(partner()),), items=((ITEMS['HM03'], 1),),
              map=MAPS['PALLET_TOWN'], frame=10000)
    policy = StrategicPolicy(1)
    shortcuts = Recorder.on(policy)
    policy.goal = Goal('collect_plan', 'Plan', 'Plan')
    policy.clock = s.frame
    policy._overworld(s, bytearray(65536))
    assert policy.goal.key == 'teach_battle'
    assert (shortcuts.last.kind, shortcuts.last.item, shortcuts.last.target) == ('use_item', ITEMS['HM03'], 0)
    # A teach that failed is not tried again for the same partner and moves, however long it waits.
    shortcuts.finish(False, 'refused', policy.clock)
    shortcuts.started.clear()
    policy.goal = Goal('collect_plan', 'Plan', 'Plan')
    policy.clock = s.frame + 20000
    policy._overworld(replace(s, frame=s.frame + 20000), bytearray(65536))
    assert policy.goal.key != 'teach_battle'
    assert not any(getattr(machine, 'item', None) == ITEMS['HM03'] for machine in shortcuts.started)
    # New moves make it a new teach.
    other = replace(s.party[0], moves=(33, 98, 0, 0), pp=(35, 30, 0, 0))
    policy.goal = Goal('collect_plan', 'Plan', 'Plan')
    policy.clock = s.frame + 20100
    policy._overworld(replace(s, party=(other,), frame=s.frame + 20100), bytearray(65536))
    assert policy.goal.key == 'teach_battle'


def test_hm_teach_is_worth_the_move_it_gives():
    from pokesim.planning import values
    from pokesim.planning.arbiter import Tier
    from pokesim.policies.pipeline import Ballot as Choice
    from pokesim.policies.strategic import TEACH_FRAMES, goal_candidate
    s = state(party=(live(partner()),), items=((ITEMS['HM03'], 1),), map=MAPS['PALLET_TOWN'], frame=10000)
    policy = StrategicPolicy(1)
    upgrade = hm_upgrade(s)
    gain, before = upgrade[0], upgrade[4]
    plan = Goal('collect_plan', 'Plan', 'Plan')
    candidate = policy.teach_candidate(Choice(plan, goal_candidate(plan, policy.collection)), upgrade)
    assert candidate.value == values.move_gain(before, before + gain)
    assert candidate.tier == Tier.FILLER and candidate.interrupt_frames == 0
    # A project under way pays the teach's frames again.
    policy.collection.project = {'key': 'hunt', 'method': 'wild'}
    story = Goal('story', 'Story', 'Story')
    choice = Choice(story, goal_candidate(story, policy.collection))
    candidate = policy.teach_candidate(choice, upgrade)
    assert candidate.interrupt_frames == TEACH_FRAMES and candidate.tier == choice.pick.tier


def test_a_small_hm_gain_does_not_cut_into_the_story():
    from pokesim.policies.pipeline import Ballot as Choice
    from pokesim.policies.strategic import goal_candidate
    s = state(party=(live(partner()),), items=((ITEMS['HM03'], 1),), map=MAPS['PALLET_TOWN'], frame=10000)
    policy = StrategicPolicy(1)
    gain, target, item, move, before = hm_upgrade(s)
    story = Goal('story', 'Story', 'Story')
    choice = Choice(story, goal_candidate(story, policy.collection))
    # Starmie's Surf more than doubles its damage, so it goes before a story step.
    assert choice.wins(policy.teach_candidate(choice, (gain, target, item, move, before)))
    # A gain worth a few percent of its power loses to the story step.
    assert not choice.wins(policy.teach_candidate(choice, (before * 0.05, target, item, move, before)))


# Species, levels and moves held on a deep Red adventure, with seeded DVs and stat experience, and the Battle
# Power each had before the per-type outcomes were split out of it.
RED_SAMPLE = (
    (130, 30, (12, 10, 0, 15, 11), (2307, 30241, 36109, 64929, 53084), (141, 48, 44, 109), 178),
    (166, 21, (12, 2, 7, 14, 6), (48655, 27247, 37050, 29819, 35595), (33, 39, 158, 0), 185),
    (165, 21, (6, 4, 2, 7, 6), (25556, 49843, 2460, 9735, 18304), (33, 39, 98, 158), 97),
    (20, 100, (1, 13, 10, 3, 11), (9449, 32631, 7463, 2757, 6839), (44, 53, 52, 156), 1904),
    (187, 100, (9, 15, 11, 6, 2), (6892, 36785, 24614, 54893, 44393), (80, 51, 78, 79), 1679),
    (49, 100, (1, 2, 4, 10, 0), (58250, 12647, 53014, 48035, 37505), (88, 157, 156, 89), 2699),
    (72, 40, (15, 12, 6, 6, 9), (5616, 65440, 28724, 42875, 11758), (34, 142, 8, 3), 587),
    (45, 70, (5, 0, 4, 7, 5), (45387, 46971, 46394, 15533, 29772), (51, 137, 89, 70), 975),
    (75, 100, (12, 12, 8, 12, 2), (60501, 538, 61958, 17203, 55297), (156, 65, 87, 85), 3685),
    (150, 21, (11, 11, 13, 9, 1), (49680, 62306, 55812, 18126, 16361), (16, 28, 98, 18), 105),
    (93, 40, (5, 10, 2, 4, 8), (5302, 39092, 31506, 45048, 4386), (145, 108, 43, 55), 266),
    (66, 100, (4, 6, 5, 4, 15), (589, 6955, 11661, 1907, 52991), (59, 156, 86, 57), 2694),
)


@pytest.mark.parametrize('species,level,dvs,training,moves,power', RED_SAMPLE)
def test_battle_power_keeps_its_values_and_averages_the_type_outcomes(species, level, dvs, training, moves, power):
    mon = {'species': species, 'level': level, 'dvs': list(dvs), 'stat_exp': list(training), 'moves': list(moves)}
    assert battle_power(mon) == power
    outcomes, typed = type_outcomes(mon), type_powers(mon)
    assert len(outcomes) == len(typed) == len(REFERENCE_TYPES)
    assert min(typed) <= power <= max(typed)
    assert type_outcomes({**mon, 'moves': None}) is None and type_powers({**mon, 'moves': [999]}) is None
