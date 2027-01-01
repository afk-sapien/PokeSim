"""The training walk heals and leads by the members that can still fight on its map."""
from types import SimpleNamespace

import pytest

from pokesim.runtime.ledger import pokemon_key
from tests.game_data import gen2_game

SITE = 'ROUTE_29'


@pytest.fixture(scope='module', params=['gold', 'crystal'])
def data(request):
    return gen2_game(request.param)


def mon(data, trainer_id, level, hp=100, held=0):
    tackle = next(mid for mid, entry in data.moves.items() if entry['constant'] == 'TACKLE')
    return SimpleNamespace(egg=False, species=16, dex=16, level=level, hp=hp, max_hp=100, status=0, moves=(tackle,),
                           pp=(data.moves[tackle]['pp'],), held_item=held, trainer_id=trainer_id,
                           dvs=(trainer_id, 0, 0, 0), stats=(100, 50, 50, 50, 50, 50), name=str(trainer_id), experience=0)


def walk(data):
    """(policy on the training walk at SITE, that map's top wild level). The real training.walk_goal builds the walk."""
    from unittest.mock import patch
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    here = SimpleNamespace(map=data.map_ids[SITE], x=5, y=5)
    with patch.object(training, 'walk_points', lambda policy, snapshot, mid: [(5, 5, 0)]):
        policy.goal = training.walk_goal(policy, here, Goal, lambda: 'Train the partner', map_name=SITE)
    return policy, training.wild_levels(policy)[data.map_ids[SITE]]


def train(policy, party, slot):
    from pokesim.gen2.training import identity
    party[slot].held_item = policy.data.items['EXP_SHARE']
    policy.collection['training'] = {'identity': identity(party[slot])}
    return SimpleNamespace(party=tuple(party), stored=(), items=(), map=policy.data.map_ids[SITE], x=5, y=5, frame=0,
                           badges=0, event=lambda name: True, owned=frozenset(), roamers=(), enemy_level=0,
                           enemy_species=16, enemy_hp=100, in_battle=1)


def test_a_worn_partner_waits_while_another_member_can_fight(data):
    from pokesim.gen2.ledger import walk_spent
    from pokesim.gen2.training import training_spent
    policy, top = walk(data)
    # A fighter in front, a partner worn below the heal line and a low trainee that has not fought.
    party = [mon(data, 1, top + 10), mon(data, 2, top + 10, hp=30), mon(data, 3, 2)]
    snapshot = train(policy, party, 2)
    assert walk_spent(data, snapshot)
    assert training_spent(policy, snapshot) is False
    goal, _ = policy.heal.offer(policy, snapshot)
    assert goal is None
    party[0].hp = 30
    assert training_spent(policy, snapshot) is True
    goal, _ = policy.heal.offer(policy, snapshot)
    assert goal is not None and goal.key == 'heal'
    # A fainted trainee gains nothing, so it heals while a fighter is still fresh.
    party[0].hp, party[2].hp = 100, 0
    assert training_spent(policy, snapshot) is True
    # Off the training walk the usual rule decides.
    policy.goal = None
    assert training_spent(policy, snapshot) is None


def test_the_trainee_leads_the_walk_once_it_can_fight_there(data):
    from pokesim.gen2.menus import Lead
    from pokesim.gen2.training import training_lead
    policy, top = walk(data)
    party = [mon(data, 1, top + 6), mon(data, 2, top + 30), mon(data, 3, top + 5)]
    snapshot = train(policy, party, 2)
    assert training_lead(policy, snapshot) == 2
    assert policy.level_lead(snapshot) == Lead(2, (3, (3, 0, 0, 0)))
    # A trainee too low for the map stays back, and a fighting lead keeps its place over a stronger partner.
    party[2].level = top
    assert training_lead(policy, snapshot) == 0
    assert policy.level_lead(snapshot) is None
    party[0].hp = 30
    assert training_lead(policy, snapshot) == 1
    assert policy.level_lead(snapshot) == Lead(1, (2, (2, 0, 0, 0)))


def foe(policy, *effects):
    """A wild foe with one move of each effect."""
    moves = tuple(next(mid for mid, entry in policy.data.moves.items() if entry.get('effect') == effect)
                  for effect in effects)
    policy.reads = SimpleNamespace(enemy=SimpleNamespace(moves=moves, stats=(100, 50, 50, 50, 50, 50), status=0,
                                                         dvs=(0, 0, 0, 0, 0), transformed=False))


def test_a_trainee_leading_the_walk_switches_out_of_a_close_battle(data):
    policy, top = walk(data)
    foe(policy)
    party = [mon(data, 3, top + 5), mon(data, 1, top + 20), mon(data, 2, top + 10)]
    snapshot = train(policy, party, 0)
    snapshot.enemy_level = top + 2
    assert policy.trainee_switch(snapshot, 0) == 1
    snapshot.enemy_level = top
    assert policy.trainee_switch(snapshot, 0) is None
    # Off the training walk a trainee with its Exp. Share is no lead of its own.
    snapshot.enemy_level = top + 2
    policy.goal = None
    assert policy.trainee_switch(snapshot, 0) is None


def test_a_leading_trainee_leaves_a_foe_that_would_trap_it_in_a_lost_fight(data):
    policy, top = walk(data)
    party = [mon(data, 3, top + 20), mon(data, 1, top + 10, hp=70), mon(data, 2, top + 10)]
    snapshot = train(policy, party, 0)
    snapshot.enemy_level = top
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) is None
    # It beats this foe in fewer turns than the foe needs.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_MEAN_LOOK', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) is None
    # Its Tackle cannot touch a Gastly, so the trap would hold it in a fight it loses.
    snapshot.enemy_species = next(sid for sid, entry in data.species.items() if entry['constant'] == 'GASTLY')
    assert policy.trainee_switch(snapshot, 0) == 2
    # Without Mean Look it can still leave once its HP runs low.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) is None
    # This foe has no move that can hurt it.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_MEAN_LOOK')
    assert policy.trainee_switch(snapshot, 0) is None
    # Off the training walk the usual rule decides.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_MEAN_LOOK', 'EFFECT_NORMAL_HIT')
    policy.goal = None
    assert policy.trainee_switch(snapshot, 0) is None


def self_ko_walk(data):
    """A trainee far above a foe that outlasts it, and two partners that can fight on the walk."""
    policy, top = walk(data)
    party = [mon(data, 3, top + 20), mon(data, 1, top + 10, hp=70), mon(data, 2, top + 10)]
    snapshot = train(policy, party, 0)
    snapshot.enemy_level, snapshot.enemy_hp, snapshot.in_battle = top + 15, 300, 1
    return policy, party, snapshot


def test_the_self_ko_race_runs_only_in_a_wild_battle_and_the_trap_race_in_any(data):
    """A trainer's Mean Look traps the trainee as a wild one's does."""
    policy, party, snapshot = self_ko_walk(data)
    foe(policy, 'EFFECT_SELFDESTRUCT', 'EFFECT_NORMAL_HIT')
    snapshot.in_battle = 2
    assert policy.trainee_switch(snapshot, 0) is None
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_MEAN_LOOK', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) == 2
    snapshot.in_battle = 1
    assert policy.trainee_switch(snapshot, 0) == 2


def test_a_lost_race_sends_only_a_partner_that_can_damage_the_foe(data):
    """The zero-score switch would send a partner that cannot damage the foe straight back on the next turn."""
    from pokesim.gen2.ledger import fight_room
    policy, party, snapshot = self_ko_walk(data)
    foe(policy, 'EFFECT_SELFDESTRUCT', 'EFFECT_NORMAL_HIT')
    # Tackle cannot touch a Gastly, and the trainee's Water move can.
    snapshot.enemy_species = next(sid for sid, entry in data.species.items() if entry['constant'] == 'GASTLY')
    water = next(mid for mid, entry in sorted(data.moves.items()) if entry['type'] == data.types['WATER']
                 and entry.get('power') and entry.get('effect') == 'EFFECT_NORMAL_HIT')
    party[0].moves, party[0].pp = (water,), (data.moves[water]['pp'],)
    assert policy.trainee_switch(snapshot, 0) is None
    party[1].moves, party[1].pp = (water,), (data.moves[water]['pp'],)
    assert fight_room(data, party[2]) > fight_room(data, party[1])
    assert policy.trainee_switch(snapshot, 0) == 1


def test_a_leading_trainee_still_fights_out_a_foe_it_beats_or_has_no_one_to_leave_to(data):
    policy, party, snapshot = self_ko_walk(data)
    # The trainee needs 22 turns to the foe's 8.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) == 2
    foe(policy, 'EFFECT_SELFDESTRUCT', 'EFFECT_NORMAL_HIT')
    snapshot.enemy_hp = 20
    assert policy.trainee_switch(snapshot, 0) is None
    snapshot.enemy_hp = 300
    party[1].hp = party[2].hp = 0
    assert policy.trainee_switch(snapshot, 0) is None


def race_walk(data, trainee_hp, enemy_hp, over=16):
    """A trainee at full HP ``over`` levels above a wild foe that knows only Double-Edge, and two partners with Tackle."""
    policy, top = walk(data)
    move = next(mid for mid, entry in data.moves.items() if entry['constant'] == 'DOUBLE_EDGE')
    policy.reads = SimpleNamespace(enemy=SimpleNamespace(moves=(move,), stats=(100, 50, 50, 50, 50, 50), status=0,
                                                         dvs=(0, 0, 0, 0, 0), transformed=False))
    party = [mon(data, 3, top + 16, hp=trainee_hp), mon(data, 1, top + 40), mon(data, 2, top + 10)]
    party[0].max_hp = trainee_hp
    snapshot = train(policy, party, 0)
    snapshot.enemy_level, snapshot.enemy_hp = top + 16 - over, enemy_hp
    return policy, party, snapshot


def test_a_leading_trainee_leaves_a_wild_foe_it_loses_the_race_to_however_far_above_it(data):
    # 28 HP takes 2 Double-Edges, and a 40 HP foe takes 4 Tackles.
    policy, party, snapshot = race_walk(data, 28, 40)
    assert policy.trainee_switch(snapshot, 0) == 1
    # A trainer that stops the walk is left to the level rule.
    snapshot.in_battle = 2
    assert policy.trainee_switch(snapshot, 0) is None
    # The partners' Tackle cannot touch a Gastly, so the race has no one to send.
    snapshot.in_battle, snapshot.enemy_hp = 1, 400
    snapshot.enemy_species = next(sid for sid, entry in data.species.items() if entry['constant'] == 'GASTLY')
    water = next(mid for mid, entry in sorted(data.moves.items()) if entry['type'] == data.types['WATER']
                 and entry.get('power') and entry.get('effect') == 'EFFECT_NORMAL_HIT')
    party[0].moves, party[0].pp = (water,), (data.moves[water]['pp'],)
    assert policy.trainee_switch(snapshot, 0) is None


def test_a_leading_trainee_that_wins_the_race_keeps_the_level_rule(data):
    # A 12 HP foe falls to one Tackle, and 40 HP takes 3 Double-Edges.
    policy, _, snapshot = race_walk(data, 40, 12)
    assert policy.trainee_switch(snapshot, 0) is None
    policy, _, snapshot = race_walk(data, 40, 12, over=4)
    assert policy.trainee_switch(snapshot, 0) == 1


def test_a_switch_on_the_walk_sends_a_fighter_and_never_a_trainee_below_the_margin(data):
    """The trainee's faint alone would send the party to heal (training_spent)."""
    policy, top = walk(data)
    party = [mon(data, 1, top + 30, hp=0), mon(data, 3, top + 1), mon(data, 2, top + 10)]
    snapshot = train(policy, party, 1)
    assert policy.walk_send(snapshot, [0, 30, 10], [1, 2]) == 2
    # With no fighter that can damage the foe, the best score decides.
    assert policy.walk_send(snapshot, [0, 30, 0], [1, 2]) == 1
    # So it does off the training walk.
    policy.goal = None
    assert policy.walk_send(snapshot, [0, 30, 10], [1, 2]) == 1


def test_a_trainee_losing_on_the_walk_hands_the_battle_to_the_fighter_with_most_room(data):
    policy, top = walk(data)
    foe(policy)
    # The highest member is worn below the heal line.
    party = [mon(data, 3, top + 5), mon(data, 1, top + 30, hp=30), mon(data, 2, top + 10)]
    snapshot = train(policy, party, 0)
    snapshot.enemy_level = top + 2
    assert policy.trainee_switch(snapshot, 0) == 2
    # Healed, it has as much room as the other and takes the battle by its place in the party.
    party[1].hp = 100
    assert policy.trainee_switch(snapshot, 0) == 1


def test_a_spent_member_gives_way_mid_battle_on_the_walk(data):
    policy, top = walk(data)
    foe(policy)
    party = [mon(data, 1, top + 30), mon(data, 2, top + 10), mon(data, 3, 2)]
    snapshot = train(policy, party, 2)
    snapshot.enemy_level = top
    assert policy.trainee_switch(snapshot, 0) is None
    # With its last strong PP gone, only a move that knocks itself out would be left.
    party[0].pp = (0,)
    assert policy.trainee_switch(snapshot, 0) == 1
    party[0].pp, party[0].hp = (35,), 40
    assert policy.trainee_switch(snapshot, 0) == 1
    # A member no higher than the foe is no fighter here.
    party[0].level = top
    assert policy.trainee_switch(snapshot, 0) is None
    # So is any member off the training walk.
    party[0].level = top + 30
    policy.goal = None
    assert policy.trainee_switch(snapshot, 0) is None


def test_a_trainee_leading_the_walk_with_its_share_heals_on_its_own_wear(data):
    from pokesim.gen2.training import training_spent
    policy, top = walk(data)
    # The trainee stands far enough above the map to lead the walk, and it holds the Exp. Share.
    party = [mon(data, 3, top + 6), mon(data, 1, top + 30)]
    snapshot = train(policy, party, 0)
    assert training_spent(policy, snapshot) is False
    party[0].hp = 30
    assert training_spent(policy, snapshot) is True
    party[0].hp, party[0].pp = 100, (0,)
    assert training_spent(policy, snapshot) is True
    # A trainee too low for the map never leads, so its wear does not count.
    party[0].level, party[0].hp, party[0].pp = top, 30, (35,)
    assert training_spent(policy, snapshot) is False


def wins(policy, snapshot, slot, count):
    """``count`` battles won on the walk, each paying the trainee in ``slot`` experience."""
    from pokesim.gen2.training import observe
    for _ in range(count):
        observe(policy, snapshot)
        snapshot.party[slot].experience += 10
        observe(policy, snapshot)


def heal_trip(policy, snapshot, worn, hp):
    worn.hp = hp
    goal, _ = policy.heal.offer(policy, snapshot)
    assert goal is not None and goal.key == 'heal'
    worn.hp = 100
    goal, _ = policy.heal.offer(policy, snapshot)
    assert goal is None


def test_a_trainee_that_falls_twice_hands_the_lead_back_for_its_project(data):
    from pokesim.gen2.menus import Lead
    from pokesim.gen2.training import training_lead, training_spent
    policy, top = walk(data)
    party = [mon(data, 3, top + 6), mon(data, 1, top + 30)]
    snapshot = train(policy, party, 0)
    for _ in range(2):
        assert training_lead(policy, snapshot) == 0
        heal_trip(policy, snapshot, party[0], 0)
        wins(policy, snapshot, 0, 2)
    # The partner leads again, and the trainee heals only once it faints.
    assert training_lead(policy, snapshot) == 1
    assert policy.level_lead(snapshot) == Lead(1, (1, (1, 0, 0, 0)))
    party[0].hp = 30
    assert training_spent(policy, snapshot) is False


@pytest.mark.parametrize('share', [False, True])
def test_a_trainee_that_faints_three_times_without_a_level_rests(data, share):
    from pokesim.gen2.postgame import resting
    from pokesim.gen2.training import observe
    policy, top = walk(data)
    party = [mon(data, 3, top + 6), mon(data, 1, top + 30)]
    snapshot = train(policy, party, 0)
    if not share:
        # The Exp. Share is out of reach, so the trainee leads to join every battle.
        party[0].held_item = 0
    for fall in range(4):
        assert policy.collection['training'] and not resting(policy, party[0])
        heal_trip(policy, snapshot, party[0], 0)
        if fall == 1:
            # A level wipes out the two faints before it.
            policy.goal = walk(data)[0].goal
            observe(policy, snapshot)
            party[0].level += 1
            observe(policy, snapshot)
        elif policy.collection['training']:
            policy.goal = walk(data)[0].goal
            wins(policy, snapshot, 0, 2)
    assert policy.collection['training'] and not resting(policy, party[0])
    heal_trip(policy, snapshot, party[0], 0)
    assert policy.collection['training'] is None and resting(policy, party[0])


def test_two_heal_trips_with_one_win_between_hand_the_lead_back(data):
    from pokesim.gen2.training import training_lead
    policy, top = walk(data)
    party = [mon(data, 3, top + 6), mon(data, 1, top + 30)]
    snapshot = train(policy, party, 0)
    # Two wins between its trips keep the lead with the trainee.
    heal_trip(policy, snapshot, party[0], 30)
    wins(policy, snapshot, 0, 2)
    heal_trip(policy, snapshot, party[0], 30)
    assert training_lead(policy, snapshot) == 0
    # One win between the next two hands it back to the partner.
    wins(policy, snapshot, 0, 1)
    heal_trip(policy, snapshot, party[0], 30)
    assert training_lead(policy, snapshot) == 1
    # Trips the partner's wear calls for, while the trainee is too low to lead, count nothing against it.
    policy, top = walk(data)
    party = [mon(data, 3, top), mon(data, 1, top + 30)]
    snapshot = train(policy, party, 0)
    for _ in range(2):
        heal_trip(policy, snapshot, party[1], 30)
    party[0].level = top + 6
    assert training_lead(policy, snapshot) == 0


def taught(data, member, move):
    member.moves, member.pp = (move,), (data.moves[move]['pp'],)


def electric(data):
    """A damaging Electric move."""
    return next(mid for mid, entry in sorted(data.moves.items()) if entry['type'] == data.types['ELECTRIC']
                and entry.get('power') and entry.get('effect') == 'EFFECT_PARALYZE_HIT')


def on_screen(policy, snapshot, top, text):
    """(snapshot, fake memory) of a wild battle against a Ground and Water foe, which no Electric move damages.
    A battle task returns its button."""
    from battle_fakes import reading
    data = policy.data
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.remedy = lambda *args, **kwargs: False
    ground_water = {data.types['GROUND'], data.types['WATER']}
    foe_species = next(sid for sid, entry in sorted(data.species.items()) if set(entry['types']) == ground_water)
    for name, value in dict(text=text, tiles=(), in_battle=1, enemy_species=foe_species, enemy_level=top,
                            enemy_max_hp=100, owned=frozenset({foe_species}), can_catch=False, money=0,
                            pockets={'balls': []}, box_counts=(0,) * 14, active_box=0, enemy_shiny=False,
                            bug_contest=False).items():
        setattr(snapshot, name, value)
    mem = SimpleNamespace(byte=lambda name: 0, read=lambda name, size: bytes(size))
    reading(policy, mem)
    return mem


def electric_walk(data, partner_electric):
    """The trainee leads with only an Electric move against a Ground and Water foe, which takes no damage from it."""
    policy, top = walk(data)
    party = [mon(data, 3, top + 6), mon(data, 1, top + 30)]
    for member in party[:2 if partner_electric else 1]:
        taught(data, member, electric(data))
    snapshot = train(policy, party, 0)
    return policy, snapshot, on_screen(policy, snapshot, top, 'FIGHT')


def test_a_trainee_that_cannot_damage_the_foe_gives_the_battle_to_one_that_can(data):
    from pokesim.gen2.menus import Send
    policy, snapshot, mem = electric_walk(data, partner_electric=False)
    assert policy.battle(snapshot, mem).button == Send(1).key()


def best_score(policy, snapshot, slot):
    member, opponent = snapshot.party[slot], policy.battle_target(snapshot, measured=False)
    return max((policy.move_score(move, member, opponent) for move, pp in zip(member.moves, member.pp) if pp),
               default=0)


def low_trainee_walk(data, fainted):
    """The lead has fainted or cannot damage the foe. The low trainee's Strength outscores the walk fighter's Tackle,
    so a pick by move score alone would send the trainee."""
    policy, top = walk(data)
    party = [mon(data, 1, top + 30, hp=0 if fainted else 100), mon(data, 3, top + 1), mon(data, 2, top + 10)]
    taught(data, party[1], next(mid for mid, entry in data.moves.items() if entry['constant'] == 'STRENGTH'))
    if not fainted:
        taught(data, party[0], electric(data))
    snapshot = train(policy, party, 1)
    mem = on_screen(policy, snapshot, top, 'CANCEL 0/100' if fainted else 'FIGHT')
    assert best_score(policy, snapshot, 1) > best_score(policy, snapshot, 2) > 0
    return policy, snapshot, mem


def test_the_switch_after_a_faint_sends_a_walk_fighter_from_the_party_screen(data):
    from pokesim.gen2.menus import Send
    policy, snapshot, mem = low_trainee_walk(data, fainted=True)
    assert policy.battle(snapshot, mem).button == Send(2).key()


def test_the_switch_from_a_lead_that_cannot_damage_the_foe_sends_a_walk_fighter(data):
    from pokesim.gen2.menus import Send
    policy, snapshot, mem = low_trainee_walk(data, fainted=False)
    assert best_score(policy, snapshot, 0) == 0
    assert policy.battle(snapshot, mem).button == Send(2).key()


def test_the_walk_runs_from_a_foe_no_member_can_damage(data):
    from pokesim.gen2.menus import Flee
    policy, snapshot, mem = electric_walk(data, partner_electric=True)
    assert policy.battle(snapshot, mem).button == Flee().key()
    assert policy.flees['attempts'] == 1
    # The FIGHT menu coming back means the run failed.
    assert policy.battle(snapshot, mem).button == Flee().key()
    assert policy.battle(snapshot, mem).button != Flee().key()
    assert (policy.flees['attempts'], policy.flees['failures'], policy.flee_tries) == (2, 2, 2)
    # Off the training walk the usual rule decides.
    policy.flee_tries, policy.fleeing, policy.goal = 0, False, None
    assert policy.battle(snapshot, mem).button != Flee().key()


def sleeper_walk(data, item='share'):
    """A low sleeper in front, a fighter in slot 1 and the trainee in slot 2, high enough to lead the walk.

    ``item`` is what the trainee holds: 'share' the Exp. Share, 'egg' the Lucky Egg with the share in the bag and
    the project's site on the walk's map, None nothing, with no share anywhere."""
    policy, top = walk(data)
    party = [mon(data, 9, 3), mon(data, 1, top + 30), mon(data, 2, top + 6)]
    snapshot = train(policy, party, 2)
    if item == 'egg':
        party[2].held_item = data.items['LUCKY_EGG']
        snapshot.items = ((data.items['EXP_SHARE'], 1),)
        snapshot.pockets = {'items': snapshot.items, 'balls': ()}
        policy.collection['training']['site'] = SITE
    elif item is None:
        party[2].held_item = 0
    return policy, top, party, snapshot


def stand(policy, snapshot, party, record):
    """Leave the record a roaming search ('roam'), a static legendary quest ('quest') or a prepared Battle Tower
    challenge ('tower') keeps while another goal runs."""
    if record == 'roam':
        policy.collection['roam_lead'] = True
        snapshot.roamers = ({'species': 243, 'map': snapshot.map},)
    elif record == 'quest':
        policy.static_sleeper = pokemon_key(party[0])
        policy.legend_decision = policy.decisions
    else:
        policy.collection['tower'] = {'preparation_center': True, 'returning': False}


@pytest.mark.parametrize('item', ['egg', 'share'])
@pytest.mark.parametrize('record', ['roam', 'quest', 'tower'])
def test_the_trainee_leads_its_walk_whatever_record_another_goal_left(data, record, item):
    from pokesim.gen2.menus import Lead
    policy, top, party, snapshot = sleeper_walk(data, item)
    assert policy.level_lead(snapshot) == Lead(2, (2, (2, 0, 0, 0)))
    stand(policy, snapshot, party, record)
    assert policy.level_lead(snapshot) == Lead(2, (2, (2, 0, 0, 0)))


@pytest.mark.parametrize('place', ['site', 'harder'])
def test_the_trainee_holds_the_lucky_egg_only_while_it_leads_its_walk(data, place):
    """The egg pays nothing to a trainee behind another member."""
    from dataclasses import replace
    from pokesim.gen2.training import held_wanted, wild_levels
    policy, top, party, snapshot = sleeper_walk(data, 'egg')
    if place == 'harder':
        # The walk's goal names the map whose wild Pokémon stand highest, while the project's site stays.
        levels = wild_levels(policy)
        policy.goal = replace(policy.goal, map_name=data.maps[max(levels, key=levels.get)]['constant'])
    egg = held_wanted(policy, snapshot, policy.collection['training'], party[2]) == data.items['LUCKY_EGG']
    lead = policy.level_lead(snapshot)
    assert egg == (lead is not None and lead.slot == 2)


@pytest.mark.parametrize('trainee, item', [('leads', 'LUCKY_EGG'), ('too low', 'EXP_SHARE'),
                                           ('no attack', 'EXP_SHARE')])
def test_the_lucky_egg_goes_to_the_trainee_the_walk_leads_with(data, trainee, item):
    """The Exp. Share is the only item that pays a member that does not fight."""
    from pokesim.gen2.training import LEAD_MARGIN, held_wanted
    policy, top, party, snapshot = sleeper_walk(data, 'egg')
    if trainee == 'too low':
        party[2].level = top + LEAD_MARGIN - 1
    elif trainee == 'no attack':
        transform = next(mid for mid, entry in data.moves.items() if entry['constant'] == 'TRANSFORM')
        party[2].species = party[2].dex = 132
        party[2].moves, party[2].pp = (transform,), (data.moves[transform]['pp'],)
    lead = policy.level_lead(snapshot)
    assert held_wanted(policy, snapshot, policy.collection['training'], party[2]) == data.items[item]
    assert (lead is not None and lead.slot == 2) == (item == 'LUCKY_EGG')


def test_a_walk_whose_only_tall_member_cannot_attack_heals_by_the_usual_rule(data):
    """Counted as a fighter with no room, a Ditto with only Transform would send the party to heal at full HP."""
    from pokesim.gen2.training import training_spent, walk_fighters
    policy, top = walk(data)
    transform = next(mid for mid, entry in data.moves.items() if entry['constant'] == 'TRANSFORM')
    party = [mon(data, 9, top), mon(data, 1, top + 30), mon(data, 2, top)]
    party[1].species = party[1].dex = 132
    party[1].moves, party[1].pp = (transform,), (data.moves[transform]['pp'],)
    snapshot = train(policy, party, 2)
    assert walk_fighters(policy, snapshot) is None and training_spent(policy, snapshot) is None
    goal, _ = policy.heal.offer(policy, snapshot)
    assert goal is None
    party[0].hp = 30
    goal, _ = policy.heal.offer(policy, snapshot)
    assert goal is not None and goal.key == 'heal'


@pytest.mark.parametrize('wear', ['hp', 'pp'])
def test_a_worn_trainee_with_the_egg_heals_before_another_walk_battle(data, wear):
    """A worn trainee gives the lead to a partner but keeps the egg, which pays nothing behind another member."""
    from pokesim.gen2.training import held_wanted, training_lead
    policy, top, party, snapshot = sleeper_walk(data, 'egg')
    egg = data.items['LUCKY_EGG']
    assert training_lead(policy, snapshot) == 2
    goal, _ = policy.heal.offer(policy, snapshot)
    assert goal is None
    if wear == 'hp':
        party[2].hp = 30
    else:
        party[2].pp = (0,)
    assert training_lead(policy, snapshot) != 2
    assert held_wanted(policy, snapshot, policy.collection['training'], party[2]) == egg
    goal, _ = policy.heal.offer(policy, snapshot)
    assert goal is not None and goal.key == 'heal'


@pytest.mark.parametrize('record', ['roam', 'quest', 'tower'])
def test_a_goal_with_no_lead_of_its_own_leads_with_the_shareless_trainee(data, record):
    """A trainee with no Exp. Share gains only from the battles it joins, so it leads."""
    from pokesim.gen2.menus import Lead
    from pokesim.gen2.policy import Goal
    policy, top, party, snapshot = sleeper_walk(data, None)
    policy.goal = Goal('collection_hunt', 'Hunt for a missing entry', SITE, 5, 5)
    assert policy.level_lead(snapshot) == Lead(2, (2, (2, 0, 0, 0)))
    stand(policy, snapshot, party, record)
    assert policy.level_lead(snapshot) == Lead(2, (2, (2, 0, 0, 0)))


@pytest.mark.parametrize('lead', ['roam_hunt', 'legend', 'static_lead', 'release', 'box'])
def test_a_goal_that_owns_the_lead_keeps_the_sleeper_beside_a_training_project(data, lead):
    from pokesim.gen2.policy import Goal
    policy, top, party, snapshot = sleeper_walk(data, 'egg')
    if lead == 'roam_hunt':
        stand(policy, snapshot, party, 'roam')
        policy.goal = Goal('collection_roam_hunt', 'Track the beast', SITE, 5, 5, lead='roam')
    elif lead == 'legend':
        policy.goal = Goal('legend_suicune', 'Suicune', SITE, 5, 5, 'up', lead='static')
    elif lead == 'static_lead':
        policy.goal = Goal('collection_static_lead', 'Lead with the sleeper', SITE, 5, 5, 'up', lead='static')
    else:
        policy.goal = Goal(f'collection_{lead}', 'Make room in storage', 'CHERRYGROVE_POKECENTER_1F', 3, 1, 'up',
                           lead='keep')
    assert policy.level_lead(snapshot) is None
    # Mid battle the sleeper stays in, even worn and facing a foe that traps.
    foe(policy, 'EFFECT_MEAN_LOOK')
    snapshot.enemy_level = top
    party[0].hp = 30
    assert policy.trainee_switch(snapshot, 0) is None


@pytest.mark.parametrize('postgame', [False, True])
def test_walk_wins_that_pay_the_trainee_nothing_stand_the_training_goal_down(data, postgame):
    """The run counts battles once they are over, not experience writes. The game pays teammates in party order,
    before or after the trainee, so a teammate's write alone is no idle win.

    kinds.project builds the real goal record, which refuses a write to a key its kind does not list as run state."""
    from pokesim.gen2 import kinds, training
    from pokesim.gen2.standdown import kind_key, rung_key, site_key, standing_down, train_key
    bound = getattr(training, 'IDLE_WINS', None)
    assert bound, 'nothing bounds the walk battles won while the trainee gains no experience'
    # A wrong stand-down costs the whole training project.
    assert bound >= 10
    policy, top, party, snapshot = sleeper_walk(data, 'egg')
    project = policy.collection['training']
    if postgame:
        project['postgame'] = True
    project = policy.collection['training'] = kinds.project(project)
    goal = kind_key('train') if postgame else rung_key('training')

    def battle(paid=False, trainee_first=False, close=True):
        # The two teammates always gain experience. The first decision after the battle closes it.
        snapshot.in_battle = 1
        training.observe(policy, snapshot)
        order = [0, 1]
        if paid:
            order = [2] + order if trainee_first else order + [2]
        for slot in order:
            party[slot].experience += 10
            training.observe(policy, snapshot)
        snapshot.in_battle = 0
        if close:
            training.observe(policy, snapshot)
    for _ in range(3 * bound):
        battle(paid=True, trainee_first=True)
    assert not standing_down(policy, goal)
    for _ in range(bound - 1):
        battle()
    battle(paid=True)
    for _ in range(bound - 1):
        battle()
    assert not standing_down(policy, goal)
    battle(close=False)
    assert not standing_down(policy, goal)
    training.observe(policy, snapshot)
    assert standing_down(policy, goal)
    assert not standing_down(policy, train_key(project['identity']))
    assert not standing_down(policy, site_key(data.map_ids[SITE]))


def test_a_walk_battle_begun_with_the_egg_behind_another_member_trips_an_invariant(data):
    """The Lucky Egg pays only the member that fights. A battle sends out the first member that can fight."""
    from pokesim.invariants import CLASSES, LIMITS, Invariants
    assert LIMITS[2].get('egg_behind') == 0 and 'egg_behind' in CLASSES
    policy, top, party, snapshot = sleeper_walk(data, 'egg')
    counters = Invariants(2)
    snapshot.in_battle = 0
    assert counters.observe(policy, snapshot, 0) == []
    snapshot.party = (party[2], party[1], party[0])
    snapshot.in_battle = 1
    assert counters.observe(policy, snapshot, 100) == []
    snapshot.in_battle = 0
    assert counters.observe(policy, snapshot, 200) == []
    # The sleeper goes out while the trainee holds the egg.
    snapshot.party = tuple(party)
    snapshot.in_battle = 1
    assert counters.observe(policy, snapshot, 300) == [CLASSES['egg_behind']]
