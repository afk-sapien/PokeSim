"""A PC deposit never sends away the one party member the policy would fetch straight back.

A Crystal replay at Ecruteak's PC moved Pokémon 29 times in 60 game minutes. Training made room for its boxed
trainee by depositing Goldeen, the party's only Waterfall user, since it ranked members by the field moves only
they knew and Goldeen tied Meganium on one. With Waterfall owned and no one left who knew or could learn it, the
policy's HM loop (policy.partner_goal) withdrew Goldeen again, and training deposited it again.
"""
from types import SimpleNamespace

import pytest

SURF, WHIRLPOOL, WATERFALL, CUT, FLY, STRENGTH, FLASH = 57, 250, 127, 15, 19, 70, 148
WATER = {SURF, WHIRLPOOL, WATERFALL}
NOCTOWL, FARFETCHD, GOLDEEN, TENTACOOL, CHARMANDER, MEGANIUM, JYNX = 164, 83, 118, 72, 4, 154, 124


@pytest.fixture(autouse=True)
def walk(monkeypatch):
    """These fakes carry no navigation, so every walk trains on Route 29 and is taken as reachable."""
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    monkeypatch.setattr(training, 'site', lambda policy, snapshot, project, mon: 'ROUTE_29')
    monkeypatch.setattr(training, 'walk_goal', lambda policy, snapshot, Goal_, label, map_name='ROUTE_29', choice=None: Goal(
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


SEAKING, PIDGEOT, AMPHAROS, LAPRAS, LUGIA, SING = 119, 18, 181, 131, 249, 47
CHARIZARD, KINGLER, BELLSPROUT, PIDGEY = 6, 99, 69, 16


@pytest.mark.parametrize('key', ['collection_npc_trade_pc', 'collection_gift_room'])
def test_a_deposit_stores_an_egg_brought_to_hatch_before_the_only_waterfall_member(data, key):
    """A lead, two members that each alone cover a water HM and three eggs a hatching trip brought. A deposit put
    the eggs last, so it stored Seaking, and the HM loop fetched it straight back, without end."""
    from pokesim.gen2 import npc_trades, quests
    from pokesim.gen2.breeding import egg_key
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    party = [member(CHARIZARD, 100, (52, 10, 45, 7), 1), member(KINGLER, 40, (SURF, WHIRLPOOL, 11, 12), 2),
             member(SEAKING, 30, (WATERFALL, 64, 48, 30), 3), *(member(PIDGEY, 5, (33,), 10 + i) for i in range(3))]
    for row in party[3:]:
        row.egg, row.friendship = True, 20
    boxed = member(BELLSPROUT, 12, (22,), 20, box=0, position=0)
    snapshot = SimpleNamespace(party=tuple(party), stored=(boxed,), items=(), pockets={'items': [], 'balls': []},
                               daycare=(None, None), egg_ready=False, owned=set(range(1, 252)) - {95, PIDGEY},
                               money=50000, box_counts=(1,) + (5,) * 13, active_box=0, badges=65535,
                               map=data.map_ids['ECRUTEAK_POKECENTER_1F'], x=1, y=1, can_catch=True,
                               hall_of_fame_count=3, event=owns(SURF, WHIRLPOOL, WATERFALL))
    policy.collection.update(hatching=[egg_key(row) for row in party[3:]], npc_trade=1)
    policy.goal = Goal(key, 'PC', 'ECRUTEAK_POKECENTER_1F', 1, 1, 'up')
    assert (npc_trades if key == 'collection_npc_trade_pc' else quests).arrive(policy, snapshot) == 'a'
    assert policy.menu.operation == 'DEPOSIT'
    stored = snapshot.party[policy.menu.slot]
    assert stored.egg, f'stored species {stored.species}'


def test_a_trade_stores_an_egg_while_its_partner_keeps_the_hatching_trip_waiting(data):
    """Two brought eggs, a trip that still fills the party, and a copy the Stone show claimed. The trip waits for
    the trade's boxed partner, so it cannot fetch the egg back, but the egg stayed and Kingler went in its place."""
    from pokesim.gen2 import npc_trades
    from pokesim.gen2.breeding import egg_key
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2.release import STONE_SHOW_CLAIM, claim
    policy = Policy(data, seed=1, starter='cyndaquil')
    party = [member(CHARIZARD, 100, (52, 10, 45, 7), 1), member(KINGLER, 40, (SURF, WHIRLPOOL, 11, 12), 2),
             member(SEAKING, 30, (WATERFALL, 64, 48, 30), 3), member(PIDGEOT, 40, (33,), 4),
             *(member(PIDGEY, 5, (33,), 10 + i) for i in range(2))]
    for row in party[4:]:
        row.egg, row.friendship = True, 20
    snapshot = SimpleNamespace(party=tuple(party), stored=(member(BELLSPROUT, 12, (22,), 20, box=0, position=0),),
                               items=(), pockets={'items': [], 'balls': []}, daycare=(None, None), egg_ready=False,
                               owned=set(range(1, 252)) - {95, PIDGEY}, money=50000, box_counts=(1,) + (5,) * 13,
                               active_box=0, badges=65535, map=data.map_ids['ECRUTEAK_POKECENTER_1F'], x=1, y=1,
                               can_catch=True, hall_of_fame_count=3, event=owns(SURF, WHIRLPOOL, WATERFALL))
    policy.collection.update(hatching=[egg_key(row) for row in party[4:]], hatch_fill=True, npc_trade=1)
    claim(policy.collection, STONE_SHOW_CLAIM, party[3])
    policy.goal = Goal('collection_npc_trade_pc', 'PC', 'ECRUTEAK_POKECENTER_1F', 1, 1, 'up')
    assert npc_trades.arrive(policy, snapshot) == 'a'
    assert policy.menu.operation == 'DEPOSIT'
    stored = snapshot.party[policy.menu.slot]
    assert stored.egg, f'stored species {stored.species}'


@pytest.mark.parametrize('eggs,filling,egg_goes', [(2, True, False), (2, False, True), (3, True, True)],
                         ids=['the trip would fetch it back', 'the trip is over', 'the party has all its eggs'])
def test_an_egg_stays_past_an_hm_member_only_while_the_hatching_trip_fills_the_party(data, eggs, filling, egg_goes):
    from pokesim.gen2.breeding import egg_key, put_away_rank
    from pokesim.gen2.field_keep import fetched
    from pokesim.gen2.policy import Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    team = (member(CHARIZARD, 100, (52, 10, 45, 7), 1), member(SEAKING, 30, (WATERFALL, 64, 48, 30), 3),
            *(member(PIDGEY, 5, (33,), 10 + i) for i in range(eggs)))
    for row in team[2:]:
        row.egg, row.friendship = True, 20
    snapshot = SimpleNamespace(party=team, stored=(), owned=set(range(1, 252)) - {PIDGEY},
                               event=owns(WATERFALL), daycare=(None, None))
    policy.collection.update(hatching=[egg_key(row) for row in team[2:]], hatch_fill=filling)
    stored = min(team[1:], key=lambda row: put_away_rank(policy, snapshot, team, row, fetched(snapshot)))
    assert stored.egg is egg_goes


def test_the_static_lead_team_brings_its_sleeper_without_the_hm_loop_undoing_the_deposit(data, monkeypatch):
    """A full party whose only Whirlpool user is a low level member, and a boxed sleeper for the static legendary
    that knows Whirlpool too. The team step deposits first, since the party is full, and the sleeper is
    withdrawn only at a later decision. Between them the HM loop must not fetch the deposited member back."""
    # The tower module keeps the teams.key it finds when first imported, so it is imported before the patch.
    from pokesim.gen2 import flight, teams, tower  # noqa: F401
    from pokesim.gen2.menus import ChangeBox, Storage
    from pokesim.gen2.pipeline import offer, story_candidate
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import static_lead
    from pokesim.runtime.policy import PolicyContext
    from tests.test_gen2_battle_start import Cartridge, policy_on_route
    monkeypatch.setattr(teams, 'key', lambda mon: mon.name)
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)

    def mon(species, level, moves, trainer_id):
        row = member(species, level, moves, trainer_id)
        row.stats = (3 * level,) * 6
        return row
    whirlpool_user = mon(TENTACOOL, 16, (40, WHIRLPOOL, 132, 51), 4)
    party = [mon(MEGANIUM, 100, (75, 89, 76, STRENGTH), 1), mon(SEAKING, 50, (64, WATERFALL, SURF, 30), 2),
             mon(FARFETCHD, 30, (64, 31, CUT, FLY), 3), whirlpool_user, mon(PIDGEOT, 45, (16, 98, 17, 28), 5),
             mon(AMPHAROS, 50, (84, 85, 86, 9), 6)]
    sleeper = mon(LAPRAS, 45, (SING, WHIRLPOOL, SURF, 58), 7)
    sleeper.box, sleeper.position = 1, 0
    assert not any(WHIRLPOOL in data.species[row.species]['machines'] for row in party if row is not whirlpool_user)
    pc = 'ECRUTEAK_POKECENTER_1F'
    snapshot.party, snapshot.stored, snapshot.box_counts, snapshot.active_box = party, [sleeper], [0, 1] + [0] * 12, 0
    snapshot.map, snapshot.x, snapshot.y = data.map_ids[pc], 1, 1
    for name, value in dict(event=owns(SURF, WHIRLPOOL, WATERFALL), items=(), pockets={'items': [], 'balls': []},
                            daycare=(None, None), egg_ready=False, owned=set(range(1, 252)), money=50000, flash=False,
                            hall_of_fame_count=3, badges=65535, can_catch=True, roamers=(), bug_contest=False,
                            objects=()).items():
        setattr(snapshot, name, value)
    policy.storage_goal = lambda snapshot: Goal('storage', 'PC', pc, 1, 1)
    policy.heal.offer = lambda policy, snapshot: (None, None)
    policy.shop.offer = lambda policy, snapshot: (None, None)
    policy.nav.toward = lambda *args, **kwargs: []
    monkeypatch.setattr(flight, 'shortcut', lambda *args: None)

    def journey(snapshot, mem):
        # The legendary trip's team step, offered as the collection rung offers it.
        goal = static_lead(policy, snapshot, LUGIA, Goal)
        assert goal is not None and goal.key == 'collection_activity_team', moves
        return policy.ballot.extend([offer('rung', goal, story_candidate(goal, 'legend'), source='legend')])
    policy.journey = journey
    moves = []
    for _ in range(8):
        if sleeper in snapshot.party:
            break
        policy.menu, policy.interaction = None, 'storage'
        policy.step(PolicyContext(snapshot, policy.clock, Cartridge(data, wMapWidth=20)))
        task = policy.menu
        if isinstance(task, ChangeBox):
            snapshot.active_box = task.box
            moves.append(('box', task.box))
            continue
        assert isinstance(task, Storage), (policy.goal.key, moves)
        box = [row for row in snapshot.stored if row.box == snapshot.active_box]
        if task.operation == 'DEPOSIT':
            row = snapshot.party.pop(task.slot)
            row.box, row.position = snapshot.active_box, len(box)
            snapshot.stored.append(row)
        else:
            row = next(row for row in box if row.position == task.slot)
            snapshot.stored.remove(row)
            for other in box:
                if other.position > row.position:
                    other.position -= 1
            row.box = row.position = None
            snapshot.party.append(row)
        snapshot.stored.sort(key=lambda row: (row.box, row.position))
        snapshot.box_counts[snapshot.active_box] = sum(row.box == snapshot.active_box for row in snapshot.stored)
        moves.append((policy.goal.key, task.operation, row.species))
    assert sleeper in snapshot.party, moves
