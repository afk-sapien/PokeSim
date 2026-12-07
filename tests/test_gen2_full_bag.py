"""A reward, gift or pickup offered into a full Gen II pocket gets room made first, or stands down.

A giver keeps an item the pocket refuses. The Crystal Battle Tower receptionist then answers every talk
with the owed prize and never offers a new challenge, so a won challenge with 20 Items entries left no
next step but the same talk.
"""
import os
from types import SimpleNamespace

import pytest

from pokesim.gen2 import ledger, quests, training
from pokesim.gen2.data import GameData
from pokesim.gen2.menus import PutAway
from pokesim.gen2.standdown import stand_down, standing_down
from pokesim.gen2.teams import key
from pokesim.planning.decide import BAG_FULL
from pokesim.planning.monitor import Monitor
from pokesim.stalls import runs_ended


def game(version):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, version)


@pytest.fixture(scope='module')
def crystal():
    return game('crystal')


@pytest.fixture(scope='module')
def gold():
    return game('gold')


class Cartridge:
    """Raw memory with the Tower bytes and any other named bytes set, every other byte zero."""

    def __init__(self, data, state=0, reward=0, **values):
        values.update(sBattleTowerChallengeState=state, sBattleTowerReward=reward)
        self.bytes = {tuple(data.symbols[name]): value for name, value in values.items()}

    def __getitem__(self, index):
        bank, span = index if isinstance(index, tuple) else (0, index)
        return [self.bytes.get((bank, address), 0) for address in range(span.start, span.stop)]


class Named:
    """Work memory read by symbol name, as item_sources reads it, zero unless set."""

    def __init__(self, **values):
        self.values = values

    def read(self, name, size=1, offset=0):
        raw = self.values.get(name, b'')
        raw = bytes([raw]) if isinstance(raw, int) else bytes(raw)
        return (raw + bytes(offset + size))[offset:offset + size]

    def byte(self, name, offset=0):
        return self.read(name, 1, offset)[0]


def mon(trainer_id, level=50):
    dvs = (1, 2, 3, 4, 5)
    return SimpleNamespace(trainer_id=trainer_id, dvs=dvs, level=level, stats=(60,) * 6, moves=(33,), species=16,
                           egg=False, held_item=0, box=None, to_dict=lambda **_: {'trainer_id': trainer_id, 'dvs': list(dvs)})


def spares(data, count, skip=()):
    """``count`` single copies of items no plan uses, from the Items pocket."""
    wanted = ledger.wanted_items(data)
    found = sorted(item for item, row in data.item_attributes.items()
                   if row.get('pocket') == 'ITEM' and row.get('price') and item not in wanted and item not in skip)
    return [(item, 1) for item in found[:count]]


def kept(data, skip=()):
    """Twenty single copies of Items pocket entries a plan uses, such as medicine and evolution items."""
    found = sorted(item for item in ledger.wanted_items(data) - set(skip)
                   if data.item_attributes.get(item, {}).get('pocket') == 'ITEM')[:20]
    assert len(found) == 20
    return [(item, 1) for item in found]


def item_mon(species, *, box=0, moves=()):
    return SimpleNamespace(species=species, egg=False, box=box, position=0, shiny=False, dvs=(1, 2, 3, 4, 5),
                           held_item=0, stat_exp=(0,) * 5, level=40, moves=moves, trainer_id=1)


def view(data, items, balls=(), party=(), area='BATTLE_TOWER_1F', event=lambda flag: True):
    items, balls = tuple(items), tuple(balls)
    return SimpleNamespace(map=data.map_ids[area], party=tuple(party), stored=(), items=items + balls,
                           pockets={'items': items, 'balls': balls}, x=7, y=7, frame=1, text='', tiles=[],
                           event=event, objects=(), box_counts=(0,) * 14, active_box=0, money=0)


def policy_for(data, monkeypatch, memory=None):
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.memory = memory
    pc = Goal('storage', 'PC', 'OLIVINE_POKECENTER_1F', 5, 1, 'up')
    monkeypatch.setattr(policy, 'storage_goal', lambda snapshot: pc, raising=False)
    monkeypatch.setattr(policy, 'person', lambda snapshot, key, label, *args: Goal(key, label, *args[:1], 0, 0),
                        raising=False)
    return policy


def prepared(policy, team, monkeypatch):
    """A challenge whose team stands ready in the Tower lobby, one talk from entering."""
    from pokesim.gen2 import tower
    policy.collection['tower'] = {'team': [key(row) for row in team], 'original': [key(mon(9))], 'cap': 50,
                                  'entered': False, 'returning': False, 'trained': True,
                                  'preparation_center': True, 'previous_training': None}
    monkeypatch.setattr(tower, 'assemble', lambda *args: None)
    monkeypatch.setattr(tower, 'assembled', lambda *args: True)


def test_an_owed_prize_into_a_full_items_pocket_puts_a_spare_away_first(crystal, monkeypatch):
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal
    prize = crystal.items['PROTEIN']
    policy = policy_for(crystal, monkeypatch, Cartridge(crystal, state=3, reward=prize))
    team = [mon(1), mon(2), mon(3)]
    prepared(policy, team, monkeypatch)
    goal = tower.journey(policy, view(crystal, spares(crystal, 20, {prize}), party=team), Goal)
    assert goal.key == 'collection_tidy'
    assert policy.collection['tidy_for'] == tower.ROOM_KEY
    # The tidy puts away a whole entry, since only a free entry takes the prize into a pocket of 20.
    assert not policy.collection['tidy_one']
    # A free entry takes it, so the talk goes on.
    assert tower.journey(policy, view(crystal, spares(crystal, 19, {prize}), party=team), Goal).key == 'tower_enter'


def test_a_prize_stack_under_95_takes_the_prize_into_a_full_pocket(crystal, monkeypatch):
    # The receptionist's check (BattleTower_GiveReward): fewer than 20 entries, or an entry of the prize
    # with room for all five copies.
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal
    prize = crystal.items['PROTEIN']
    policy = policy_for(crystal, monkeypatch, Cartridge(crystal, state=3, reward=prize))
    team = [mon(1), mon(2), mon(3)]
    prepared(policy, team, monkeypatch)
    items = spares(crystal, 19, {prize})
    assert tower.journey(policy, view(crystal, items + [(prize, 94)], party=team), Goal).key == 'tower_enter'
    assert tower.journey(policy, view(crystal, items + [(prize, 95)], party=team), Goal).key == 'collection_tidy'


def test_an_owed_prize_with_nothing_to_put_away_stands_the_challenge_down(crystal, monkeypatch):
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal
    prize = crystal.items['PROTEIN']
    policy = policy_for(crystal, monkeypatch, Cartridge(crystal, state=3, reward=prize))
    team = [mon(1), mon(2), mon(3)]
    prepared(policy, team, monkeypatch)
    goal = tower.journey(policy, view(crystal, kept(crystal), party=team), Goal)
    assert goal is None or goal.key != 'tower_enter'
    assert standing_down(policy, tower.ROOM_KEY)
    assert 'tower' not in policy.collection or policy.collection['tower'].get('abandoned')


def test_a_new_challenge_makes_room_for_an_owed_prize_before_choosing_a_team(crystal, monkeypatch):
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal
    prize = crystal.items['PROTEIN']
    policy = policy_for(crystal, monkeypatch, Cartridge(crystal, state=3, reward=prize))
    chosen = []
    monkeypatch.setattr(tower, 'select_team', lambda *args: chosen.append(1))
    goal = tower.journey(policy, view(crystal, spares(crystal, 20, {prize}), party=[mon(1)]), Goal)
    assert goal.key == 'collection_tidy' and not chosen
    assert 'tower' not in policy.collection


def test_a_won_prize_already_taken_leaves_the_challenge_alone(crystal, monkeypatch):
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal
    prize = crystal.items['PROTEIN']
    policy = policy_for(crystal, monkeypatch, Cartridge(crystal, state=4, reward=prize))
    team = [mon(1), mon(2), mon(3)]
    prepared(policy, team, monkeypatch)
    assert tower.journey(policy, view(crystal, spares(crystal, 20, {prize}), party=team), Goal).key == 'tower_enter'


def test_a_tidy_for_a_prize_runs_with_no_training_project(crystal, monkeypatch):
    from pokesim.gen2 import tower
    policy = policy_for(crystal, monkeypatch)
    spare = spares(crystal, 1)[0][0]
    policy.collection.update(tidy_item=spare, tidy_one=False, tidy_for=tower.ROOM_KEY)
    policy.goal = SimpleNamespace(key='collection_tidy')
    assert policy.collection.get('training') is None
    snapshot = view(crystal, [(spare, 3)])
    assert training.arrive(policy, snapshot) == 'a'
    assert policy.menu == PutAway(spare, 3)
    # The PC refuses it. A gift is never worth a toss, so the spare stays and the tidy ends.
    policy.menu = None
    monkeypatch.setattr(policy, 'allowed', lambda task, snapshot: not isinstance(task, PutAway), raising=False)
    assert training.arrive(policy, snapshot) == 'b'
    assert policy.menu is None
    assert 'tidy_item' not in policy.collection
    # The prize asks again. That spare is the only one, so nothing stores and the prize stands down.
    prize = spares(crystal, 2)[1][0]
    assert ledger.make_room(policy, view(crystal, kept(crystal)[:19] + [(spare, 3)]), prize, tower.ROOM_KEY) is False
    assert standing_down(policy, tower.ROOM_KEY)


def test_a_prize_tidy_never_puts_the_prize_itself_away(crystal, monkeypatch):
    # 95 copies leave no room for five more, and every other entry is one a plan uses, so the prize's own
    # stack is the only entry worth least. A tidy for a gift never picks the item it collects.
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal
    prize = spares(crystal, 1)[0][0]
    policy = policy_for(crystal, monkeypatch, Cartridge(crystal, state=3, reward=prize))
    team = [mon(1), mon(2), mon(3)]
    prepared(policy, team, monkeypatch)
    goal = tower.journey(policy, view(crystal, kept(crystal)[:19] + [(prize, 95)], party=team), Goal)
    assert policy.collection.get('tidy_item') != prize
    assert goal is None or goal.key != 'collection_tidy'
    assert standing_down(policy, tower.ROOM_KEY)


def test_an_active_challenge_asks_no_tidy_while_the_prize_stands_down(crystal, monkeypatch):
    # A tidy with no spare that stores stands the prize down (make_room). The challenge under way then asks again, and a tidy
    # goal back would send the same walk to the PC over and over.
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal
    prize = crystal.items['PROTEIN']
    policy = policy_for(crystal, monkeypatch, Cartridge(crystal, state=3, reward=prize))
    team = [mon(1), mon(2), mon(3)]
    prepared(policy, team, monkeypatch)
    stand_down(policy, tower.ROOM_KEY, failure=BAG_FULL.kind)
    goal = tower.journey(policy, view(crystal, spares(crystal, 20, {prize}), party=team), Goal)
    assert goal is None or goal.key not in ('collection_tidy', 'tower_enter')
    assert 'tidy_for' not in policy.collection


def test_make_room_asks_nothing_while_its_asker_stands_down(crystal, monkeypatch):
    policy = policy_for(crystal, monkeypatch)
    items = spares(crystal, 21)
    gift = items[20][0]
    stand_down(policy, 'gift', failure=BAG_FULL.kind)
    assert ledger.make_room(policy, view(crystal, items[:20]), gift, 'gift') is False
    assert 'tidy_for' not in policy.collection
    # A bag that takes the gift needs no room, stand-down or not.
    assert ledger.make_room(policy, view(crystal, items[:19]), gift, 'gift') is None


def test_an_owed_prize_that_is_no_known_item_is_no_prize(crystal, monkeypatch, caplog):
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal
    tower.unknown_prize.cache_clear()
    # The item tables cover every byte but 0, no item at all.
    unknown = 0
    assert unknown not in crystal.item_attributes
    policy = policy_for(crystal, monkeypatch, Cartridge(crystal, state=3, reward=unknown))
    team = [mon(1), mon(2), mon(3)]
    prepared(policy, team, monkeypatch)
    snapshot = view(crystal, spares(crystal, 20), party=team)
    with caplog.at_level('WARNING'):
        assert tower.journey(policy, snapshot, Goal).key == 'tower_enter'
        assert tower.journey(policy, snapshot, Goal).key == 'tower_enter'
    assert sum('no known item' in record.getMessage() for record in caplog.records) == 1


def test_a_gift_takes_a_copy_past_a_full_stack_into_a_free_entry(crystal, monkeypatch):
    # The cartridge puts a copy past 99 into a free entry of its pocket (PutItemInPocket). Core's shortcuts
    # refuse it (fits), but a gift is the game's own script, so it needs no walk to the PC first.
    policy = policy_for(crystal, monkeypatch)
    items = spares(crystal, 20)
    gift = items[0][0]
    roomy = view(crystal, [(gift, 99)] + items[1:19])
    assert not ledger.fits(crystal, roomy, gift)
    assert ledger.make_room(policy, roomy, gift, 'gift') is None
    # With every entry taken, one copy goes to the PC and the stack stays.
    goal = ledger.make_room(policy, view(crystal, [(gift, 99)] + items[1:20]), gift, 'gift')
    assert goal.key == 'collection_tidy' and policy.collection['tidy_one']


def test_a_tidy_the_game_refuses_for_every_spare_stands_its_asker_down(crystal, monkeypatch):
    from pokesim.gen2 import tower
    policy = policy_for(crystal, monkeypatch)
    items = spares(crystal, 21)
    spare, prize = items[0][0], items[20][0]
    policy.collection.update(tidy_item=spare, tidy_one=False, tidy_for=tower.ROOM_KEY)
    policy.goal = SimpleNamespace(key='collection_tidy')
    monkeypatch.setattr(policy, 'allowed', lambda task, snapshot: False, raising=False)
    assert training.arrive(policy, view(crystal, [(spare, 3)])) == 'b'
    assert 'tidy_item' not in policy.collection and 'tidy_for' not in policy.collection
    assert ledger.make_room(policy, view(crystal, items[:20]), prize, tower.ROOM_KEY) is False
    assert standing_down(policy, tower.ROOM_KEY)
    assert Monitor(policy.monitor_tables).failure(tower.ROOM_KEY, policy.clock) == 'bag_full'
    assert 'tidy_item' not in policy.collection and 'tidy_for' not in policy.collection


def test_a_gift_tidy_skips_a_spare_the_pc_refused(crystal, monkeypatch):
    # The PC refuses a spare it already holds 99 of, and blocks that store for a while. The gift asks again and
    # its tidy picks another spare, so the gift stands down only when no spare stores.
    from pokesim.gen2.menus import StoreOne
    policy = policy_for(crystal, monkeypatch)
    items = spares(crystal, 21)
    gift, bag = items[20][0], view(crystal, items[:20])
    refused = set()
    monkeypatch.setattr(policy, 'allowed', lambda task, snapshot: not (isinstance(task, PutAway) and task.item in refused),
                        raising=False)
    assert ledger.make_room(policy, bag, gift, 'gift').key == 'collection_tidy'
    first = policy.collection['tidy_item']
    policy.goal = SimpleNamespace(key='collection_tidy')
    refused.add(first)
    assert training.arrive(policy, bag) == 'b'
    assert not standing_down(policy, 'gift')
    assert ledger.make_room(policy, bag, gift, 'gift').key == 'collection_tidy'
    second = policy.collection['tidy_item']
    assert second != first
    assert training.arrive(policy, bag) == 'a' and policy.menu == PutAway(second, 1)
    # With every spare refused, nothing stores and the gift stands down.
    refused.update(item for item, _ in items[:20])
    assert ledger.make_room(policy, bag, gift, 'gift') is False
    assert standing_down(policy, 'gift')
    # A copy past a full stack the PC refuses frees an entry instead.
    policy = policy_for(crystal, monkeypatch)
    monkeypatch.setattr(policy, 'allowed', lambda task, snapshot: not isinstance(task, StoreOne), raising=False)
    goal = ledger.make_room(policy, view(crystal, [(gift, 99)] + items[1:20]), gift, 'gift')
    assert goal.key == 'collection_tidy'
    assert policy.collection['tidy_item'] != gift and not policy.collection['tidy_one']


def test_a_trainee_that_reaches_its_goal_on_the_egg_fetch_ends_a_run(crystal, monkeypatch):
    # The project's first decision fetches stored eggs (breeding.hatching), and the trainee reaches its level goal
    # on that walk. Its start level is the one it had when the project began, so the run counts.
    from pokesim.gen2 import breeding, postgame
    from pokesim.gen2.policy import Goal
    policy = policy_for(crystal, monkeypatch)
    trainee = mon(1, level=40)
    activity = {'kind': 'train', 'identity': training.identity(trainee), 'species': 16, 'level_goal': 41}
    fetch = Goal('collection_egg', 'Fetch an egg', 'OLIVINE_POKECENTER_1F', 5, 1)
    monkeypatch.setattr(breeding, 'hatching', lambda *args: fetch)
    assert postgame.train(policy, view(crystal, [], party=[trainee]), Named(), Goal, activity) is fetch
    monkeypatch.setattr(breeding, 'hatching', lambda *args: None)
    assert training.journey(policy, view(crystal, [], party=[mon(1, level=41)]), Named(), Goal, terminal=True) is None
    assert runs_ended(policy) == 1


def test_a_gift_into_a_full_items_pocket_puts_a_spare_away_first(crystal, monkeypatch):
    from pokesim.gen2.policy import Goal
    policy = policy_for(crystal, monkeypatch)
    snapshot = view(crystal, spares(crystal, 20), area='SILPH_CO_1F', event=lambda flag: False)
    goal = quests.trade_items(policy, snapshot, Goal)
    assert goal.key == 'collection_tidy'
    assert policy.collection['tidy_for'] == quests.gift_key('collection_trade_item', 'SILPH_CO_1F')
    # With room the walk goes to the giver.
    assert quests.trade_items(policy, view(crystal, spares(crystal, 19), area='SILPH_CO_1F',
                                           event=lambda flag: False), Goal).key == 'collection_trade_item'


def test_a_ball_gift_into_a_full_balls_pocket_stands_down(crystal, monkeypatch):
    # Nothing puts a Balls pocket entry away, so the Master Ball waits rather than pressing at Elm.
    from pokesim.gen2.policy import Goal
    policy = policy_for(crystal, monkeypatch)
    # Eleven kinds besides the Master Ball, so a second Poké Ball entry past a full stack fills the twelfth.
    balls = [(item, 1) for item, row in sorted(crystal.item_attributes.items())
             if row.get('pocket') == 'BALL' and item != crystal.items['MASTER_BALL']]
    balls += [(crystal.items['POKE_BALL'], 99)]
    assert len(balls) == 12
    snapshot = view(crystal, (), balls, area='ELMS_LAB', event=lambda flag: flag != 'EVENT_GOT_MASTER_BALL_FROM_ELM')
    assert quests.gifts(policy, snapshot, Goal) is None
    name = quests.gift_key('gift_master_ball', 'ELMS_LAB')
    assert standing_down(policy, name)
    assert Monitor(policy.monitor_tables).failure(name, policy.clock) == 'bag_full'


def test_the_tower_leftovers_wait_for_a_free_items_entry(crystal, monkeypatch):
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal
    policy = policy_for(crystal, monkeypatch, Cartridge(crystal))
    found = 'EVENT_FOUND_LEFTOVERS_IN_CELADON_CAFE'
    unfound = lambda flag: flag != found
    goal = tower.journey(policy, view(crystal, spares(crystal, 20), party=[mon(1)], event=unfound), Goal)
    assert goal.key == 'collection_tidy' and policy.collection['tidy_for'] == tower.ROOM_KEY
    goal = tower.journey(policy, view(crystal, spares(crystal, 19), party=[mon(1)], event=unfound), Goal)
    assert goal.key == 'tower_leftovers'


def test_a_phone_trainers_stone_waits_for_a_free_items_entry(crystal, monkeypatch):
    from pokesim.gen2 import item_sources
    from pokesim.gen2.policy import Goal
    policy = policy_for(crystal, monkeypatch)
    # A peer asks for an Exeggutor, and the stored Exeggcute needs Gina's Leaf Stone.
    policy.demand = {103: 1}
    called = Named(wPhoneList=[1, 4, 21], wDailyPhoneItemFlags=[1 << 3])

    def snapshot(items):
        return SimpleNamespace(**{**vars(view(crystal, items, event=lambda flag: flag == 'EVENT_BEAT_PICNICKER_GINA')),
                                  'party': (item_mon(103, box=None),), 'stored': (item_mon(102),),
                                  'owned': frozenset({102, 103})})
    goal = item_sources.pickups(policy, snapshot(spares(crystal, 20)), called, Goal)
    assert goal.key == 'collection_tidy'
    assert policy.collection['tidy_for'] == item_sources.phone_key('LEAF_STONE')
    assert item_sources.pickups(policy, snapshot(spares(crystal, 19)), called, Goal).key == 'collection_phone_gift'
    # Nothing to put away: the trainer is not visited, and the stone waits for another call.
    assert item_sources.pickups(policy, snapshot(kept(crystal, {crystal.items['LEAF_STONE']})), called, Goal) is None
    assert standing_down(policy, item_sources.phone_key('LEAF_STONE'))


def test_the_moon_square_stone_waits_for_a_free_items_entry(crystal, monkeypatch):
    from pokesim.gen2 import item_sources
    from pokesim.gen2.policy import Goal
    policy = policy_for(crystal, monkeypatch)
    monday_night = Named(wCurDay=1, wTimeOfDay=2)

    def snapshot(items):
        # A Clefairy with Rock Smash, and no Clefable yet.
        return SimpleNamespace(**{**vars(view(crystal, items, event=lambda flag: False)),
                                  'party': (item_mon(35, box=None, moves=(249,)),), 'owned': frozenset({35})})
    goal = item_sources.pickups(policy, snapshot(spares(crystal, 20)), monday_night, Goal)
    assert goal.key == 'collection_tidy'
    assert item_sources.pickups(policy, snapshot(spares(crystal, 19)), monday_night, Goal).key == 'collection_square'


def test_a_contest_for_the_sun_stone_makes_room_before_entering(crystal, monkeypatch):
    from pokesim.gen2 import contest
    from pokesim.gen2.policy import Goal
    # A contest day, with Bellossom and Sunflora still missing.
    policy = policy_for(crystal, monkeypatch, Cartridge(crystal, wCurDay=2))

    def snapshot(items):
        return SimpleNamespace(**{**vars(view(crystal, items, area='GOLDENROD_CITY')), 'owned': set(), 'can_catch': True})
    goal = contest.journey(policy, snapshot(spares(crystal, 20)), Goal)
    assert goal.key == 'collection_tidy' and policy.collection['tidy_for'] == contest.CONTEST_KEY
    assert 'contest' not in policy.collection
    assert contest.journey(policy, snapshot(spares(crystal, 19)), Goal).key == 'contest_enter'


def test_the_red_scale_swap_waits_for_a_free_items_entry(crystal, monkeypatch):
    from pokesim.gen2.policy import Goal
    policy = policy_for(crystal, monkeypatch)
    scale = (crystal.items['RED_SCALE'], 1)

    def snapshot(items):
        # The Red Scale sits in the Key Items pocket, so swapping it frees no Items entry.
        bag = view(crystal, items, party=[mon(1)], area='MR_POKEMONS_HOUSE')
        return SimpleNamespace(**{**vars(bag), 'items': bag.items + (scale,)})
    goal = training.journey(policy, snapshot(spares(crystal, 20)), Named(), Goal)
    assert goal.key == 'collection_tidy' and policy.collection['tidy_for'] == training.RED_SCALE_KEY
    assert training.journey(policy, snapshot(spares(crystal, 19)), Named(), Goal).key == 'exp_share'


def test_the_dragon_fang_waits_for_a_free_items_entry_and_the_story_goes_on(gold, monkeypatch):
    from pokesim.gen2.policy import story
    policy = policy_for(gold, monkeypatch)
    monkeypatch.setattr(policy, 'story_step', lambda snapshot, key, title, row=None: SimpleNamespace(key=key),
                        raising=False)
    monkeypatch.setattr(policy, 'partner_goal', lambda *args: None, raising=False)
    fang = 'EVENT_DRAGONS_DEN_B1F_DRAGON_FANG'

    def snapshot(items):
        # Clair is beaten and the fang still lies in its ball.
        return SimpleNamespace(**{**vars(view(gold, items, area='BLACKTHORN_CITY', event=lambda flag: flag != fang)),
                                  'badges': 127, 'hall_of_fame_count': 0, 'can_catch': True})
    goal = policy.story(snapshot(spares(gold, 20)), None)
    assert goal.key == 'collection_tidy' and policy.collection['tidy_for'] == story.DRAGON_FANG_KEY
    assert policy.story(snapshot(spares(gold, 19)), None).key == 'rising'
    # With nothing to put away the walk to the fang goes on, since the story never stops.
    assert policy.story(snapshot(kept(gold)), None).key == 'rising'
    assert standing_down(policy, story.DRAGON_FANG_KEY)


def test_a_level_goal_ends_a_run_only_when_the_trainee_rose_inside_the_project(crystal, monkeypatch):
    from pokesim.gen2 import kinds
    from pokesim.gen2.policy import Goal
    policy = policy_for(crystal, monkeypatch)
    # Two copies alike in species, trainer and DVs, with the one at level 100 first (training.find), so the
    # goal reads as reached on the first decision though the project never ran.
    party = [mon(1, level=100), mon(1, level=40)]
    project = {'identity': training.identity(party[1]), 'target': 16, 'item': None, 'species': 16,
               'terminal': True, 'level_goal': 100}
    training.begin(policy, kinds.project(project))
    assert training.journey(policy, view(crystal, [], party=party), Named(), Goal) is None
    assert runs_ended(policy) == 0
    # A trainee that began below its goal and reached it ended a run.
    training.begin(policy, kinds.project(project))
    policy.collection['training']['start_level'] = 99
    assert training.journey(policy, view(crystal, [], party=party), Named(), Goal) is None
    assert runs_ended(policy) == 1
