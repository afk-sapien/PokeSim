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
    """A policy on the training walk at SITE and that map's top wild level. The walk is the one the real
    training.walk_goal builds on one grass tile, so it carries the walk's own lead owner."""
    from unittest.mock import patch
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    here = SimpleNamespace(map=data.map_ids[SITE], x=5, y=5)
    with patch.object(training, 'walk_points', lambda policy, snapshot, mid: [(5, 5, 0)]):
        policy.goal = training.walk_goal(policy, here, Goal, lambda: 'Train the partner', map_name=SITE)
    return policy, training.wild_levels(policy)[data.map_ids[SITE]]


def train(policy, party, slot):
    """The training project raises ``party[slot]``, which holds the Exp. Share."""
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
    # fighter with the most room.
    snapshot.enemy_species = next(sid for sid, entry in data.species.items() if entry['constant'] == 'GASTLY')
    assert policy.trainee_switch(snapshot, 0) == 2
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
    """A partner that cannot damage the foe would be sent straight back for a trainee that can by the zero-score
    switch on the next turn, so the race sends only one that can, else that trainee stays in. A trainee that
    cannot damage it either gives way to the fighter with the most room (the trap test above)."""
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
    # An ordinary wild foe runs the same race. The trainee needs 22 turns to the foe's 8, so it gives way to the
    # fighter with the most room however far above the foe it stands.
    foe(policy, 'EFFECT_CONFUSE', 'EFFECT_NORMAL_HIT')
    assert policy.trainee_switch(snapshot, 0) == 2
    # It knocks out a weak foe first, so it stays and keeps all the experience.
    foe(policy, 'EFFECT_SELFDESTRUCT', 'EFFECT_NORMAL_HIT')
    snapshot.enemy_hp = 20
    assert policy.trainee_switch(snapshot, 0) is None
    # With no partner that can fight on the walk, the race has no one to send, and the rule below decides as it
    # did before: it fights out.
    snapshot.enemy_hp = 300
    party[1].hp = party[2].hp = 0
    assert policy.trainee_switch(snapshot, 0) is None


def race_walk(data, trainee_hp, enemy_hp, over=16):
    """A trainee at full HP ``over`` levels above a wild foe on the walk whose one move is Double-Edge, and two
    partners whose Tackle can damage it."""
    policy, top = walk(data)
    move = next(mid for mid, entry in data.moves.items() if entry['constant'] == 'DOUBLE_EDGE')
    policy.reads = SimpleNamespace(enemy=SimpleNamespace(moves=(move,), stats=(100, 50, 50, 50, 50, 50), status=0,
                                                         dvs=(0, 0, 0, 0, 0)))
    party = [mon(data, 3, top + 16, hp=trainee_hp), mon(data, 1, top + 40), mon(data, 2, top + 10)]
    party[0].max_hp = trainee_hp
    snapshot = train(policy, party, 0)
    snapshot.enemy_level, snapshot.enemy_hp = top + 16 - over, enemy_hp
    return policy, party, snapshot


def test_a_leading_trainee_leaves_a_wild_foe_it_loses_the_race_to_however_far_above_it(data):
    """Three Crystal trainees 16 or 17 levels above a wild foe stayed in by level, needed 4 turns to knock it out
    against its 2, and fainted before any experience. The faint alone sent the party to heal. On the walk every
    wild foe now runs the race the trap and self-KO foes run, so a lost race hands the battle to a partner that
    can damage the foe before its next hit."""
    # 28 HP takes 2 Double-Edges, and a 40 HP foe takes 4 Tackles.
    policy, party, snapshot = race_walk(data, 28, 40)
    assert policy.trainee_switch(snapshot, 0) == 1
    # A trainer that stops the walk is left to the level rule, as the self-KO race leaves it.
    snapshot.in_battle = 2
    assert policy.trainee_switch(snapshot, 0) is None
    # With no partner that can damage the foe, the race has no one to send and the level rule decides: Tackle
    # cannot touch a Gastly, and the trainee's Water move can.
    snapshot.in_battle, snapshot.enemy_hp = 1, 400
    snapshot.enemy_species = next(sid for sid, entry in data.species.items() if entry['constant'] == 'GASTLY')
    water = next(mid for mid, entry in sorted(data.moves.items()) if entry['type'] == data.types['WATER']
                 and entry.get('power') and entry.get('effect') == 'EFFECT_NORMAL_HIT')
    party[0].moves, party[0].pp = (water,), (data.moves[water]['pp'],)
    assert policy.trainee_switch(snapshot, 0) is None


def test_a_leading_trainee_that_wins_the_race_keeps_the_level_rule(data):
    """A won race changes nothing: the trainee far enough above the foe fights it out and keeps all the experience,
    as the Kingler in trainee_switch's docstring did, and one closer than LEAD_MARGIN still gives way."""
    # A 12 HP foe falls to one Tackle, and 40 HP takes 3 Double-Edges.
    policy, _, snapshot = race_walk(data, 40, 12)
    assert policy.trainee_switch(snapshot, 0) is None
    policy, _, snapshot = race_walk(data, 40, 12, over=4)
    assert policy.trainee_switch(snapshot, 0) == 1


def test_a_switch_on_the_walk_sends_a_fighter_and_never_a_trainee_below_the_margin(data):
    """The switch after a faint and the switch away from a member that cannot damage the foe pick by move score.
    On the walk they pick among its fighters that can damage the foe, so a trainee too low to lead, which holds
    its Exp. Share behind them, is never sent into a battle it may not survive. Its faint alone would send the
    party to heal (training_spent)."""
    policy, top = walk(data)
    party = [mon(data, 1, top + 30, hp=0), mon(data, 3, top + 1), mon(data, 2, top + 10)]
    snapshot = train(policy, party, 1)
    # The trainee's move scores best, as a stronger move than the fighter's would.
    assert policy.walk_send(snapshot, [0, 30, 10], [1, 2]) == 2
    # With no fighter there that can damage the foe, the best score decides as before.
    assert policy.walk_send(snapshot, [0, 30, 0], [1, 2]) == 1
    # So it does off the training walk.
    policy.goal = None
    assert policy.walk_send(snapshot, [0, 30, 10], [1, 2]) == 1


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


def taught(data, member, move):
    """``member`` knowing only ``move``, with its full PP."""
    member.moves, member.pp = (move,), (data.moves[move]['pp'],)


def electric(data):
    """A damaging Electric move, picked by its type from the cartridge data."""
    return next(mid for mid, entry in sorted(data.moves.items()) if entry['type'] == data.types['ELECTRIC']
                and entry.get('power') and entry.get('effect') == 'EFFECT_PARALYZE_HIT')


def on_screen(policy, snapshot, top, text):
    """``snapshot`` showing ``text`` in a wild battle against a Ground and Water foe at the map's top level, which
    takes no damage from an Electric move, and the fake memory the battle reads. A battle task returns its button."""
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
    """A wild battle on the training walk: the trainee leads with only a damaging Electric move against a Ground
    and Water foe, which takes no damage from it. Both are picked by their types from the cartridge data."""
    policy, top = walk(data)
    party = [mon(data, 3, top + 6), mon(data, 1, top + 30)]
    for member in party[:2 if partner_electric else 1]:
        taught(data, member, electric(data))
    snapshot = train(policy, party, 0)
    return policy, snapshot, on_screen(policy, snapshot, top, 'FIGHT')


def test_a_trainee_that_cannot_damage_the_foe_gives_the_battle_to_one_that_can(data):
    # The zero-score switch already sends the member that can damage the foe, on the walk as anywhere.
    from pokesim.gen2.menus import Send
    policy, snapshot, mem = electric_walk(data, partner_electric=False)
    assert policy.battle(snapshot, mem).button == Send(1).key()


def best_score(policy, snapshot, slot):
    """The move score the battle's switches pick ``snapshot.party[slot]`` by."""
    member, opponent = snapshot.party[slot], policy.battle_target(snapshot, measured=False)
    return max((policy.move_score(move, member, opponent) for move, pp in zip(member.moves, member.pp) if pp),
               default=0)


def low_trainee_walk(data, fainted):
    """A wild battle on the walk whose lead has fainted, or else knows only an Electric move the foe takes no
    damage from. Behind it a trainee too low to lead the walk, with its Exp. Share, knows Strength, which scores
    better than the Tackle of the walk fighter behind it, so a pick by move score alone would send the trainee."""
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
    """The battle's switch after a faint picks through walk_send (the helper test above), so the low trainee stays
    behind the fighter."""
    from pokesim.gen2.menus import Send
    policy, snapshot, mem = low_trainee_walk(data, fainted=True)
    assert policy.battle(snapshot, mem).button == Send(2).key()


def test_the_switch_from_a_lead_that_cannot_damage_the_foe_sends_a_walk_fighter(data):
    """The battle's switch away from a lead that cannot damage the foe picks through walk_send too, so the fighter
    takes the lead's place and the low trainee stays behind it."""
    from pokesim.gen2.menus import Send
    policy, snapshot, mem = low_trainee_walk(data, fainted=False)
    assert best_score(policy, snapshot, 0) == 0
    assert policy.battle(snapshot, mem).button == Send(2).key()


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


def sleeper_walk(data, item='share'):
    """The training walk with a low sleeper in front, a fighter far above the map in slot 1 and the trainee in
    slot 2, LEAD_MARGIN and one above the map's top wild level, so the walk leads with the trainee.

    ``item`` is what the trainee holds: 'share' the Exp. Share, 'egg' the Lucky Egg with the share in the bag and
    the project's site on the walk's map (the Gold save's shape), None nothing, with no share anywhere."""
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
    challenge ('tower') keeps while another goal runs, with the sleeper in front."""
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
    """While the training walk runs, training decides the lead, and no record another goal left vetoes it. Gold's
    trainee held the Lucky Egg on the walk while a roaming search's record kept its low sleeper in front, so the
    sleeper fought every battle and the trainee gained no experience for 55 game minutes."""
    from pokesim.gen2.menus import Lead
    policy, top, party, snapshot = sleeper_walk(data, item)
    assert policy.level_lead(snapshot) == Lead(2, (2, (2, 0, 0, 0)))
    stand(policy, snapshot, party, record)
    assert policy.level_lead(snapshot) == Lead(2, (2, (2, 0, 0, 0)))


@pytest.mark.parametrize('place', ['site', 'harder'])
def test_the_trainee_holds_the_lucky_egg_only_while_it_leads_its_walk(data, place):
    """The egg pays a trainee that leads and wins its battles, and nothing to one behind another member. One
    decision gives both the item and the lead, so the trainee never holds the egg while another member leads."""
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
    """One rule picks both the walk's lead and the trainee's item. A trainee that can fight on the walk's map
    leads and holds the egg. One too low for the map, or with no attack, walks behind a partner and holds the
    Exp. Share, the only item that pays a member that does not fight. A Gold replay trained a Ditto that knew
    only Transform: the egg went on it while a partner led, and it gained nothing in 28 battles."""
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
    """A member that knows no attack is no fighter however tall (walk_fit), so a party whose only tall member is
    a Transform-only Ditto has no walk fighters and heals by the rule for any party with none that far above the
    map: at the usual line, not at full HP. Counting the Ditto as a fighter with no room sent the party to the
    nurse at full HP on every decision."""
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
    """Wear is the one thing that parts the lead from the item: a worn trainee gives the lead to a partner, while
    the egg stays on it. Its own wear sends the party to heal (training_spent), so no walk battle begins with the
    egg behind another member."""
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
    """A hunt, a story step and every other goal with no lead of its own fall to one rule: a trainee with no
    Exp. Share leads so it joins every battle, then the level reorder. No record another goal left vetoes it."""
    from pokesim.gen2.menus import Lead
    from pokesim.gen2.policy import Goal
    policy, top, party, snapshot = sleeper_walk(data, None)
    policy.goal = Goal('collection_hunt', 'Hunt for a missing entry', SITE, 5, 5)
    assert policy.level_lead(snapshot) == Lead(2, (2, (2, 0, 0, 0)))
    stand(policy, snapshot, party, record)
    assert policy.level_lead(snapshot) == Lead(2, (2, (2, 0, 0, 0)))


@pytest.mark.parametrize('lead', ['roam_hunt', 'legend', 'static_lead', 'release', 'box'])
def test_a_goal_that_owns_the_lead_keeps_the_sleeper_beside_a_training_project(data, lead):
    """The roaming search and the static trips lead with their sleeper while they run, and a PC errand keeps
    whoever leads, even with a training project whose trainee could lead the walk. Each goal names its owner
    (Goal.lead), as the journeys that return them stamp it."""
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
    # Mid battle the walk never sends the sleeper out either, even worn and facing a foe that traps.
    foe(policy, 'EFFECT_MEAN_LOOK')
    snapshot.enemy_level = top
    party[0].hp = 30
    assert policy.trainee_switch(snapshot, 0) is None


@pytest.mark.parametrize('postgame', [False, True])
def test_walk_wins_that_pay_the_trainee_nothing_stand_the_training_goal_down(data, postgame):
    """Each Gold stint spent its whole decision budget before it dropped its trainee and stood its site down,
    and the next trainee walked into the same fault on a fresh site, so training never stood down. Won walk
    battles in a row that pay the trainee nothing stand the training goal itself down, and leave the trainee
    and the site to train later. A win that pays the trainee starts the run again. The goal that stands down
    is the one that drafted the walk: the collection's training rung, or the postgame activity.

    The run counts battles, not experience writes. A battle that pays the trainee pays its teammates in party
    order too, before or after the trainee, and none of those writes is an idle win. A battle that pays two
    teammates and not the trainee is one idle win. Each battle counts once it is over.

    The project is the goal record a save or an offer builds, which refuses a write to a key its kind does not
    list as run state."""
    from pokesim.gen2 import kinds, training
    from pokesim.gen2.standdown import kind_key, rung_key, site_key, standing_down, train_key
    bound = getattr(training, 'IDLE_WINS', None)
    assert bound, 'nothing bounds the walk battles won while the trainee gains no experience'
    # A wrong stand-down costs the whole training project, so the bound never drops under 10 battles.
    assert bound >= 10
    policy, top, party, snapshot = sleeper_walk(data, 'egg')
    project = policy.collection['training']
    if postgame:
        project['postgame'] = True
    project = policy.collection['training'] = kinds.project(project)
    goal = kind_key('train') if postgame else rung_key('training')

    def battle(paid=False, trainee_first=False, close=True):
        # The sleeper in front and the fighter behind it each gain experience, and the trainee too when ``paid``,
        # ahead of them when ``trainee_first``. The first decision after the battle closes it.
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
    """The Lucky Egg pays only the member that fights. A walk battle that begins with the trainee holding it
    while another member goes out is the waste behind Gold's 55 game minutes, so one trips the ladder gate and
    the stuck replays. A battle sends out the first member that can fight."""
    from pokesim.invariants import CLASSES, LIMITS, Invariants
    assert LIMITS[2].get('egg_behind') == 0 and 'egg_behind' in CLASSES
    policy, top, party, snapshot = sleeper_walk(data, 'egg')
    counters = Invariants(2)
    snapshot.in_battle = 0
    assert counters.observe(policy, snapshot, 0) == []
    # The trainee in front with the egg is the walk working.
    snapshot.party = (party[2], party[1], party[0])
    snapshot.in_battle = 1
    assert counters.observe(policy, snapshot, 100) == []
    snapshot.in_battle = 0
    assert counters.observe(policy, snapshot, 200) == []
    # The sleeper goes out while the trainee holds the egg.
    snapshot.party = tuple(party)
    snapshot.in_battle = 1
    assert counters.observe(policy, snapshot, 300) == [CLASSES['egg_behind']]
