"""A PC deposit never sends away the one party member the policy would fetch straight back.

A Crystal replay at Ecruteak's PC moved Pokémon 29 times in 60 game minutes. Training made room for its boxed
trainee by depositing Goldeen, the party's only Waterfall user, since it ranked members by the field moves only
they knew and Goldeen tied Meganium on one. With Waterfall owned and no one left who knew or could learn it, the
policy's HM loop (policy.partner_goal) withdrew Goldeen again, and training deposited it again.
"""
import os
from types import SimpleNamespace

import pytest

from pokesim.gen2.data import GameData

SURF, WHIRLPOOL, WATERFALL, CUT, FLY, STRENGTH, FLASH = 57, 250, 127, 15, 19, 70, 148
WATER = {SURF, WHIRLPOOL, WATERFALL}
NOCTOWL, FARFETCHD, GOLDEEN, TENTACOOL, CHARMANDER, MEGANIUM, JYNX = 164, 83, 118, 72, 4, 154, 124


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


@pytest.fixture(autouse=True)
def walk(monkeypatch):
    """These fakes carry no navigation, so every walk trains on Route 29 and is taken as reachable."""
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    monkeypatch.setattr(training, 'site', lambda policy, snapshot, project, mon: 'ROUTE_29')
    monkeypatch.setattr(training, 'walk_goal', lambda policy, snapshot, Goal_, label, map_name='ROUTE_29': Goal(
        'collection_train', label(), map_name, 5, 5))


def member(species, level, moves, trainer_id, box=None, position=0):
    moves = tuple(moves)
    return SimpleNamespace(egg=False, species=species, name=str(species), gender='Male', level=level, hp=100,
                           max_hp=100, status=0, moves=moves, pp=(10,) * len(moves), held_item=0,
                           trainer_id=trainer_id, dvs=(trainer_id, 0, 0, 0), friendship=70, experience=0,
                           stat_exp=(0,) * 5, box=box, position=position)


def ecruteak_party():
    """The traced party: Noctowl leads, and Charmander is a copy another rung withdrew (carried)."""
    return [member(NOCTOWL, 36, (95, 93, FLASH, 29), 1), member(FARFETCHD, 19, (64, 31, CUT, FLY), 2),
            member(GOLDEEN, 22, (64, WATERFALL, 48, 30), 3), member(TENTACOOL, 16, (40, WHIRLPOOL, 132, SURF), 4),
            member(CHARMANDER, 10, (10, 45, 52, 0), 5), member(MEGANIUM, 100, (156, 89, 76, STRENGTH), 6)]


def owns(*moves):
    """An event reader for which only the HMs of ``moves`` are in hand."""
    events = {'EVENT_GOT_HM01_CUT': CUT, 'EVENT_GOT_HM02_FLY': FLY, 'EVENT_GOT_HM03_SURF': SURF,
              'EVENT_GOT_HM04_STRENGTH': STRENGTH, 'EVENT_GOT_HM05_FLASH': FLASH, 'EVENT_GOT_HM06_WHIRLPOOL': WHIRLPOOL,
              'EVENT_GOT_HM07_WATERFALL': WATERFALL}
    return lambda name: events.get(name) in moves


def covered(data, party, move):
    return any(not row.egg and (move in row.moves or move in data.species[row.species]['machines']) for row in party)


def test_the_only_member_that_covers_an_owned_water_hm_ranks_after_every_other(data):
    from pokesim.gen2.field_keep import FETCHED, fetched, field_keep
    assert set(FETCHED) == WATER
    party = ecruteak_party()
    assert covered(data, party, WATERFALL) and not covered(data, party[:2] + party[3:], WATERFALL)
    snapshot = SimpleNamespace(event=owns(SURF, WHIRLPOOL, WATERFALL, FLASH))
    owned = fetched(snapshot)
    assert owned == {SURF, WHIRLPOOL, WATERFALL}
    keep = {row.species: field_keep(data, party, row, owned) for row in party}
    # Goldeen alone covers Waterfall and Tentacool alone Whirlpool, so both go after Meganium, whose
    # Strength is no fetched HM. Goldeen's Surf is no reason, since Tentacool knows it.
    assert keep[GOLDEEN] == (True, 1) and keep[TENTACOOL] == (True, 2)
    assert keep[MEGANIUM] == (False, 1) and keep[FARFETCHD] == (False, 2) and keep[CHARMANDER] == (False, 0)
    # Without Waterfall in hand the policy fetches no one for it, so Goldeen ranks by what it knows alone.
    assert field_keep(data, party, party[2], fetched(SimpleNamespace(event=owns(SURF)))) == (False, 1)
    egg = SimpleNamespace(**{**vars(party[2]), 'egg': True})
    assert field_keep(data, party[:2] + [egg] + party[3:], egg, owned) == (False, 0)


def training_at_the_pc(data):
    """The traced state: a full party at the PC, and training's trainee Jynx waiting in the active box."""
    from pokesim.gen2 import kinds
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2.release import NPC_TRADE_CLAIM, claim
    from pokesim.gen2.training import identity
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.storage_goal = lambda snapshot: Goal('storage', 'PC', 'ECRUTEAK_POKECENTER_1F', 1, 1, 'up')
    policy.release_target = lambda snapshot: None
    party, jynx = ecruteak_party(), member(JYNX, 34, (8, 122, 1, 3), 7, box=0, position=0)
    claim(policy.collection, NPC_TRADE_CLAIM, party[4])
    policy.collection['training'] = kinds.project({'identity': identity(jynx), 'target': JYNX, 'item': None,
                                                   'species': JYNX, 'terminal': True, 'level_goal': 100})
    policy.goal = Goal('collection_train_pc', 'Prepare Jynx for training', 'ECRUTEAK_POKECENTER_1F', 1, 1, 'up')
    snapshot = SimpleNamespace(party=tuple(party), stored=(jynx,), items=(), pockets={'items': [], 'balls': []},
                               daycare=(None, None), egg_ready=False, owned=set(range(1, 252)), money=50000,
                               box_counts=(5,) * 14, active_box=0, map=data.map_ids['ECRUTEAK_POKECENTER_1F'], x=1,
                               y=1, can_catch=True, hall_of_fame_count=3, badges=65535,
                               event=owns(SURF, WHIRLPOOL, WATERFALL, FLASH))
    return policy, snapshot


def test_training_never_deposits_the_member_the_policy_would_fetch_straight_back(data):
    from pokesim.gen2.menus import Storage
    from pokesim.gen2.training import arrive
    policy, snapshot = training_at_the_pc(data)
    assert arrive(policy, snapshot) == 'a'
    task = policy.menu
    assert isinstance(task, Storage) and task.operation == 'DEPOSIT'
    left = [row for i, row in enumerate(snapshot.party) if i != task.slot]
    # Every owned water HM is still covered by the party that stays, so the HM loop fetches no partner back.
    assert all(covered(data, left, move) for move in WATER), f'deposited species {snapshot.party[task.slot].species}'
    assert snapshot.party[task.slot].species == MEGANIUM
