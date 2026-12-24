"""Choosing a Pokémon Center to heal at."""
from types import SimpleNamespace

import pytest


def policy_at(data, monkeypatch, walks):
    from pokesim.gen2 import ledger
    from pokesim.gen2.policy import Policy
    monkeypatch.setattr(ledger, 'walk_spent', lambda data, snapshot, goal='walk': True)
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.completed['ice_path'] = 0
    policy.heal.map = data.map_ids['BLACKTHORN_POKECENTER_1F']
    # Each center's walk, as the maps it passes. A center left out has no known walk.
    steps = {data.map_ids[center]: [(None, (data.map_ids[name], 0, 0)) for name in names]
             for center, names in walks.items()}
    monkeypatch.setattr(policy.nav.regions, 'route', lambda snapshot, mid, targets, **flags: steps.get(mid))
    return policy


def snapshot(data, name, x, y):
    return SimpleNamespace(map=data.map_ids[name], x=x, y=y, frame=0, badges=255,
                           party=(SimpleNamespace(egg=False, moves=()),), event=lambda name: True)


def test_a_center_past_ice_path_is_never_the_healing_trip(data, monkeypatch):
    # Randomized Gold, badges_8 rung: the trip kept Blackthorn, whose walk goes through Ice Path, where
    # healing stands down. The party stepped into the cave, stepped out again for Will and chose
    # Blackthorn again, for 29000 frames.
    policy = policy_at(data, monkeypatch, {
        'BLACKTHORN_POKECENTER_1F': ['ROUTE_42', 'MAHOGANY_TOWN', 'ROUTE_44', 'ICE_PATH_1F', 'ICE_PATH_B1F',
                                     'BLACKTHORN_CITY', 'BLACKTHORN_POKECENTER_1F'],
        'VIOLET_POKECENTER_1F': ['VIOLET_POKECENTER_1F']})
    goal, _ = policy.heal.offer(policy, snapshot(data, 'VIOLET_CITY', 31, 25))
    assert goal is not None and goal.map_name == 'VIOLET_POKECENTER_1F'
    assert policy.heal.map == data.map_ids['VIOLET_POKECENTER_1F']


def test_a_center_with_no_known_walk_is_chosen_by_the_map_links(data, monkeypatch):
    policy = policy_at(data, monkeypatch, {})
    goal, _ = policy.heal.offer(policy, snapshot(data, 'BLACKTHORN_CITY', 21, 30))
    assert goal.map_name == 'BLACKTHORN_POKECENTER_1F'


def mon(data, species, level, moves, pp):
    ids = {entry['constant']: mid for mid, entry in data.moves.items()}
    return SimpleNamespace(egg=False, species=species, level=level, hp=200, max_hp=200, status=0,
                           moves=tuple(ids[name] for name in moves), pp=tuple(pp))


def test_a_spare_weak_attack_does_not_hide_spent_strong_ones(data):
    # Gold after the League: a lone level 84 Typhlosion carried Kanto with Flamethrower and Strength.
    # Both ran out, but 30 PP of Cut kept the heal walk away, so it met Misty and Brock with Cut and
    # Swift alone. It fainted and the weak rest of the party could not finish either battle.
    from pokesim.gen2.ledger import battle_room, walk_spent
    from pokesim.planning.ledger import PP
    moves = ('FLAMETHROWER', 'STRENGTH', 'CUT', 'SWIFT')
    farfetchd = mon(data, 83, 18, ('PECK', 'SAND_ATTACK', 'LEER', 'FLY'), (35, 15, 30, 15))
    spent = SimpleNamespace(party=(mon(data, 157, 84, moves, (0, 0, 30, 20)), farfetchd))
    assert battle_room(data, spent)[PP] == 0
    assert walk_spent(data, spent)
    # One use of Strength left is still an attack worth fighting with.
    left = SimpleNamespace(party=(mon(data, 157, 84, moves, (0, 1, 30, 20)), farfetchd))
    assert battle_room(data, left)[PP] == 1
    assert not walk_spent(data, left)
    # A Pokémon whose attacks are all weak counts every one of them.
    assert battle_room(data, SimpleNamespace(party=(farfetchd,)))[PP] == 50


def test_one_spent_member_does_not_turn_a_strong_party_back(data):
    # Crystal after Red: the level 100 lead's one strong attack had 5 uses, so five wild battles sent the party
    # from a deep cave to the nurse, about 590 times in a row, while two more level 100 members held 45 and 30.
    from pokesim.gen2.ledger import battle_room, walk_spent
    from pokesim.planning.ledger import PP
    lead = mon(data, 157, 100, ('FIRE_BLAST', 'CUT'), (0, 30))
    second = mon(data, 157, 96, ('FLAMETHROWER', 'CUT'), (15, 30))
    party = SimpleNamespace(party=(lead, second))
    assert battle_room(data, party)[PP] == 15
    assert not walk_spent(data, party)
    # Its own wear still counts: HP and status are as they were.
    second.hp = 20
    assert walk_spent(data, party)
    second.hp, second.pp = 200, (0, 30)
    assert walk_spent(data, party)


def test_the_level_line_starts_at_the_strongest_member_even_with_no_attack(data):
    # level_lead_slot puts the level 100 member in front though it only transforms, so the level 90 one never leads.
    from pokesim.gen2.ledger import battle_room, walk_spent
    from pokesim.planning.ledger import PP
    ditto = mon(data, 132, 100, ('TRANSFORM',), (10,))
    second = mon(data, 157, 95, ('FLAMETHROWER', 'CUT'), (0, 30))
    third = mon(data, 157, 90, ('FLAMETHROWER', 'CUT'), (15, 30))
    party = SimpleNamespace(party=(ditto, second, third))
    assert battle_room(data, party)[PP] == 0
    assert walk_spent(data, party)
    second.pp = (3, 30)
    assert battle_room(data, party)[PP] == 3
    # With no attack inside the line the others count, or a healed party would be sent back to the nurse for good.
    party = SimpleNamespace(party=(ditto, third))
    assert battle_room(data, party)[PP] == 15
    assert not walk_spent(data, party)
    third.pp = (0, 30)
    assert walk_spent(data, party)


@pytest.mark.parametrize('moves', (('COUNTER', 'MIRROR_COAT'), ('BIDE',), ('DREAM_EATER',), ('SNORE',)))
def test_a_move_the_battle_scores_zero_is_no_pp_for_a_walk(data, moves):
    from pokesim.gen2.ledger import battle_room, fighter, members_room, walk_spent
    from pokesim.planning.ledger import PP
    lead = mon(data, 157, 40, ('FLAMETHROWER', 'CUT'), (0, 30))
    second = mon(data, 202, 38, moves, (20,) * len(moves))
    party = SimpleNamespace(party=(lead, second))
    assert battle_room(data, party)[PP] == 0
    assert walk_spent(data, party)
    # Alone it has no attack, and no nurse gives it one.
    assert members_room(data, [second])[PP] == 1
    # The boss check reads its moves as before.
    if moves != ('BIDE',):
        assert fighter(data, second).strong_pp > 0


@pytest.mark.parametrize('level', (5, 40, 94))
def test_a_member_too_low_to_lead_never_keeps_a_spent_party_walking(data, level):
    # A partner or a field-move carrier the level reorder would never leave in front (level_lead_slot).
    from pokesim.gen2.ledger import battle_room, walk_spent
    from pokesim.gen2.training import level_lead_slot
    from pokesim.planning.ledger import PP
    lead = mon(data, 157, 100, ('FIRE_BLAST', 'CUT'), (0, 30))
    carrier = mon(data, 83, level, ('FLY', 'CUT'), (15, 30))
    party = SimpleNamespace(party=(lead, carrier))
    assert level_lead_slot((carrier, lead)) == 1
    assert battle_room(data, party)[PP] == 0
    assert walk_spent(data, party)
