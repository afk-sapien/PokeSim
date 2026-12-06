"""The training walk heals and leads by the members that can still fight on its map."""
import os
from types import SimpleNamespace

import pytest

from pokesim.gen2.data import GameData
from pokesim.runtime.ledger import pokemon_key

SITE = 'ROUTE_29'


@pytest.fixture(scope='module', params=['gold', 'crystal'])
def data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


def mon(data, trainer_id, level, hp=100, held=0):
    tackle = next(mid for mid, entry in data.moves.items() if entry['constant'] == 'TACKLE')
    return SimpleNamespace(egg=False, species=16, dex=16, level=level, hp=hp, max_hp=100, status=0, moves=(tackle,),
                           pp=(data.moves[tackle]['pp'],), held_item=held, trainer_id=trainer_id,
                           dvs=(trainer_id, 0, 0, 0), stats=(100, 50, 50, 50, 50, 50), name=str(trainer_id), experience=0)


def walk(data):
    """A policy on the training walk at SITE and that map's top wild level."""
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2.training import wild_levels
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.goal = Goal('collection_train', 'Train the partner', SITE, 5, 5, 'up')
    return policy, wild_levels(policy)[data.map_ids[SITE]]


def train(policy, party, slot):
    """The training project raises ``party[slot]``, which holds the Exp. Share."""
    from pokesim.gen2.training import identity
    party[slot].held_item = policy.data.items['EXP_SHARE']
    policy.collection['training'] = {'identity': identity(party[slot])}
    return SimpleNamespace(party=tuple(party), stored=(), items=(), map=policy.data.map_ids[SITE], x=5, y=5, frame=0,
                           badges=0, event=lambda name: True, owned=frozenset(), roamers=(), enemy_level=0,
                           enemy_species=16, enemy_hp=100)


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
    # Once the lead is worn too no fighter is left, and the party heals.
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
    # A worn lead gives way to the fighter with the most room.
    party[0].hp = 30
    assert training_lead(policy, snapshot) == 1
    assert policy.level_lead(snapshot) == Lead(1, (2, (2, 0, 0, 0)))


def foe(policy, *effects):
    """The wild foe's moves as the battle reads them: one move of each effect in ``effects``."""
    moves = tuple(next(mid for mid, entry in policy.data.moves.items() if entry.get('effect') == effect)
                  for effect in effects)
    policy.reads = SimpleNamespace(enemy=SimpleNamespace(moves=moves, stats=(100, 50, 50, 50, 50, 50), status=0,
                                                         dvs=(0, 0, 0, 0, 0)))


def test_a_trainee_leading_the_walk_switches_out_of_a_close_battle(data):
    policy, top = walk(data)
    foe(policy)
    party = [mon(data, 3, top + 5), mon(data, 1, top + 20), mon(data, 2, top + 10)]
    snapshot = train(policy, party, 0)
    snapshot.enemy_level = top + 2
    assert policy.trainee_switch(snapshot, 0) == 1
    # Far enough above the foe it fights the battle out.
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
    # Far above an ordinary foe it fights the battle out.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) is None
    # It beats a foe with Mean Look in fewer turns than the foe needs, so it stays and keeps all the experience.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_MEAN_LOOK', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) is None
    # Its Tackle cannot touch a Gastly, so the trap would hold it in a fight it loses, and it gives way to the
    # fighter with the most room among those whose Water move can.
    snapshot.enemy_species = next(sid for sid, entry in data.species.items() if entry['constant'] == 'GASTLY')
    water = next(mid for mid, entry in sorted(data.moves.items()) if entry['type'] == data.types['WATER']
                 and entry.get('power') and entry.get('effect') == 'EFFECT_NORMAL_HIT')
    for partner in party[1:]:
        partner.moves, partner.pp = (water,), (data.moves[water]['pp'],)
    assert policy.trainee_switch(snapshot, 0) == 2
    # A partner that cannot touch it either would be sent straight back, so with none that can it stays.
    for partner in party[1:]:
        partner.moves, partner.pp = party[0].moves, party[0].pp
    assert policy.trainee_switch(snapshot, 0) is None
    # Without Mean Look it can still leave once its HP runs low, so it fights on.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) is None
    # A foe that cannot hurt it never wins, trap or not.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_MEAN_LOOK')
    assert policy.trainee_switch(snapshot, 0) is None
    # Off the training walk the usual rule decides.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_MEAN_LOOK', 'EFFECT_NORMAL_HIT')
    policy.goal = None
    assert policy.trainee_switch(snapshot, 0) is None


def self_ko_walk(data):
    """A trainee far above a foe LEAD_MARGIN below it, with more HP than the trainee takes in the turns the foe
    needs, and two partners that can fight on the walk."""
    policy, top = walk(data)
    party = [mon(data, 3, top + 20), mon(data, 1, top + 10, hp=70), mon(data, 2, top + 10)]
    snapshot = train(policy, party, 0)
    snapshot.enemy_level, snapshot.enemy_hp, snapshot.in_battle = top + 15, 300, 1
    return policy, party, snapshot


def test_a_leading_trainee_leaves_a_foe_that_would_knock_itself_out_on_it_first(data):
    policy, _, snapshot = self_ko_walk(data)
    # A foe that knows a move that knocks out its user can take it from over half its HP to none in one move,
    # before it could leave at half, so it runs the race as against a trap, loses it, and gives way to the
    # fighter with the most room.
    foe(policy, 'EFFECT_SELFDESTRUCT', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) == 2


def test_the_self_ko_race_runs_only_in_a_wild_battle_and_the_trap_race_in_any(data):
    """A trainer that stops the walk is no wild battle of the map, so the self-KO race leaves it to the usual rule.
    A trainer's Mean Look traps the trainee as a wild one's does, so that race runs in every battle."""
    policy, party, snapshot = self_ko_walk(data)
    foe(policy, 'EFFECT_SELFDESTRUCT', 'EFFECT_NORMAL_HIT')
    snapshot.in_battle = 2
    assert policy.trainee_switch(snapshot, 0) is None
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_MEAN_LOOK', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) == 2
    snapshot.in_battle = 1
    assert policy.trainee_switch(snapshot, 0) == 2


def test_a_lost_race_sends_only_a_partner_that_can_damage_the_foe(data):
    """A partner that cannot damage the foe would be sent straight back for the trainee by the zero-score switch
    on the next turn, so the race sends only one that can, else the trainee stays in."""
    from pokesim.gen2.ledger import fight_room
    policy, party, snapshot = self_ko_walk(data)
    foe(policy, 'EFFECT_SELFDESTRUCT', 'EFFECT_NORMAL_HIT')
    # Tackle cannot touch a Gastly, and the trainee's Water move can.
    snapshot.enemy_species = next(sid for sid, entry in data.species.items() if entry['constant'] == 'GASTLY')
    water = next(mid for mid, entry in sorted(data.moves.items()) if entry['type'] == data.types['WATER']
                 and entry.get('power') and entry.get('effect') == 'EFFECT_NORMAL_HIT')
    party[0].moves, party[0].pp = (water,), (data.moves[water]['pp'],)
    assert policy.trainee_switch(snapshot, 0) is None
    # The partner with less room that can damage the foe takes the battle over the one with more that cannot.
    party[1].moves, party[1].pp = (water,), (data.moves[water]['pp'],)
    assert fight_room(data, party[2]) > fight_room(data, party[1])
    assert policy.trainee_switch(snapshot, 0) == 1


def test_a_leading_trainee_still_fights_out_a_foe_it_beats_or_has_no_one_to_leave_to(data):
    """Guards that pass before the self-KO race too: it changes nothing in these cases."""
    policy, party, snapshot = self_ko_walk(data)
    # Over half HP and far enough above the foe, it fights an ordinary foe out and can still leave once low.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) is None
    # It knocks out a weak foe first, so it stays and keeps all the experience.
    foe(policy, 'EFFECT_SELFDESTRUCT', 'EFFECT_NORMAL_HIT')
    snapshot.enemy_hp = 20
    assert policy.trainee_switch(snapshot, 0) is None
    # With no partner that can fight on the walk, the race has no one to send, and the rule below decides as it
    # did before: it fights out.
    snapshot.enemy_hp = 300
    party[1].hp = party[2].hp = 0
    assert policy.trainee_switch(snapshot, 0) is None


def test_a_trainee_losing_on_the_walk_hands_the_battle_to_the_fighter_with_most_room(data):
    policy, top = walk(data)
    foe(policy)
    # The highest member is worn below the heal line, so the walk would pull it again a turn later.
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
    # Its last strong PP went this battle, so the fighter with room takes over before it is left with
    # nothing but a move that knocks itself out.
    party[0].pp = (0,)
    assert policy.trainee_switch(snapshot, 0) == 1
    # Below the heal line it gives way the same way.
    party[0].pp, party[0].hp = (35,), 40
    assert policy.trainee_switch(snapshot, 0) == 1
    # A member no higher than the foe is no fighter here, so it is left as it is.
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
    # Worn below the heal line it fights on at a loss, so the party heals while the partner is still fresh.
    party[0].hp = 30
    assert training_spent(policy, snapshot) is True
    # So it does once its strong PP is gone.
    party[0].hp, party[0].pp = 100, (0,)
    assert training_spent(policy, snapshot) is True
    # A trainee too low for the map never leads, so its wear alone keeps the party on the walk.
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
    """The worn member falls to ``hp``, the walk sends the party to heal, and the nurse heals it."""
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
    # The partner leads again, and the trainee heals only once it faints, as it did before it led.
    assert training_lead(policy, snapshot) == 1
    assert policy.level_lead(snapshot) == Lead(1, (1, (1, 0, 0, 0)))
    party[0].hp = 30
    assert training_spent(policy, snapshot) is False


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


def electric_walk(data, partner_electric):
    """A wild battle on the training walk: the trainee leads with only a damaging Electric move against a Ground
    and Water foe, which takes no damage from it. Both are picked by their types from the cartridge data."""
    from battle_fakes import reading
    policy, top = walk(data)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.remedy = lambda *args, **kwargs: False
    electric = next(mid for mid, entry in sorted(data.moves.items()) if entry['type'] == data.types['ELECTRIC']
                    and entry.get('power') and entry.get('effect') == 'EFFECT_PARALYZE_HIT')
    ground_water = {data.types['GROUND'], data.types['WATER']}
    foe_species = next(sid for sid, entry in sorted(data.species.items()) if set(entry['types']) == ground_water)
    party = [mon(data, 3, top + 6), mon(data, 1, top + 30)]
    for member in party[:2 if partner_electric else 1]:
        member.moves, member.pp = (electric,), (data.moves[electric]['pp'],)
    snapshot = train(policy, party, 0)
    for name, value in dict(text='FIGHT', tiles=(), in_battle=1, enemy_species=foe_species, enemy_level=top,
                            enemy_max_hp=100, owned=frozenset({foe_species}), can_catch=False, money=0,
                            pockets={'balls': []}, box_counts=(0,) * 14, active_box=0, enemy_shiny=False,
                            bug_contest=False).items():
        setattr(snapshot, name, value)
    mem = SimpleNamespace(byte=lambda name: 0, read=lambda name, size: bytes(size))
    reading(policy, mem)
    return policy, snapshot, mem


def test_a_trainee_that_cannot_damage_the_foe_gives_the_battle_to_one_that_can(data):
    # The zero-score switch already sends the member that can damage the foe, on the walk as anywhere.
    from pokesim.gen2.menus import Send
    policy, snapshot, mem = electric_walk(data, partner_electric=False)
    assert policy.battle(snapshot, mem).button == Send(1).key()


def test_the_walk_runs_from_a_foe_no_member_can_damage(data):
    from pokesim.gen2.menus import Flee
    policy, snapshot, mem = electric_walk(data, partner_electric=True)
    assert policy.battle(snapshot, mem).button == Flee().key()
    assert policy.flees['attempts'] == 1
    # The FIGHT menu comes back, so the run failed, and the walk runs again.
    assert policy.battle(snapshot, mem).button == Flee().key()
    # Once two runs failed the battle is fought out, as every other run is.
    assert policy.battle(snapshot, mem).button != Flee().key()
    assert (policy.flees['attempts'], policy.flees['failures'], policy.flee_tries) == (2, 2, 2)
    # Off the training walk the usual rule decides.
    policy.flee_tries, policy.fleeing, policy.goal = 0, False, None
    assert policy.battle(snapshot, mem).button != Flee().key()


@pytest.mark.parametrize('lead', ['roam', 'tower', 'legend', 'static_lead', 'quest', 'release', 'box'])
def test_the_training_walk_keeps_each_deliberate_lead(data, lead):
    from pokesim.gen2.policy import Goal
    policy, top = walk(data)
    # A low sleeper leads, and the trainee in slot 2 could fight on the map, so the walk would lead with it.
    party = [mon(data, 9, 3), mon(data, 1, top + 30), mon(data, 2, top + 6)]
    snapshot = train(policy, party, 2)
    assert policy.level_lead(snapshot) is not None
    sleeper = pokemon_key(party[0])
    if lead == 'roam':
        policy.collection['roam_lead'] = True
        snapshot.roamers = ({'species': 243, 'map': snapshot.map},)
    elif lead == 'tower':
        policy.collection['tower'] = {'preparation_center': True, 'returning': False}
    elif lead == 'legend':
        policy.goal = Goal('legend_suicune', 'Suicune', SITE, 5, 5, 'up')
    elif lead == 'static_lead':
        policy.goal = Goal('collection_static_lead', 'Lead with the sleeper', SITE, 5, 5, 'up')
    elif lead == 'quest':
        policy.static_sleeper = sleeper
        policy.legend_decision = policy.decisions
    else:
        policy.static_sleeper = sleeper
        policy.goal = Goal(f'collection_{lead}', 'Make room in storage', 'CHERRYGROVE_POKECENTER_1F', 3, 1, 'up')
    assert policy.level_lead(snapshot) is None
    # Mid battle the walk never sends the sleeper out either, even worn and facing a foe that traps.
    foe(policy, 'EFFECT_MEAN_LOOK')
    snapshot.enemy_level = top
    party[0].hp = 30
    assert policy.trainee_switch(snapshot, 0) is None
