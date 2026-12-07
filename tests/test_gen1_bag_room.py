"""Gen I bag room: a wanted fetch into a full bag first stores key items whose use is over in the PC."""
from dataclasses import replace
from types import SimpleNamespace

from pokecore.shortcuts import DepositItem
from pokesim.invariants import stand_downs
from pokesim.planning.decide import BAG_FULL
from pokesim.planning.monitor import hold_key
from pokesim.planning.stance import TRAIN
from pokesim.policies import kinds
from pokesim.policies.collection import Collection
from pokesim.policies.ledger import first_sale
from pokesim.policies.progression import (LAPRAS_DEX, SPENT_KEY_ITEMS, bag_full_step, bicycle_goal, fly_goal,
                                          spent_items, story_goal)
from pokesim.policies.storage import StorageController
from pokesim.policies.strategic import ROOM_GOALS, StrategicPolicy
from pokesim.replay.rung import _goal_events
from pokesim.runtime.policy import PolicyContext
from pokesim.store import Store
from pokesim.strategy_data import ITEMS
from test_events import snap
from test_gen1_fly import ACE, CARRIER, PARTY
from test_replay_audit_rows import _mon, _snapshot
from test_strategy import flags, mon

TICKET, CARD_KEY, FLUTE = ITEMS['S_S_TICKET'], ITEMS['CARD_KEY'], ITEMS['POKE_FLUTE']
SPENT_IDS = {ITEMS[name] for name in SPENT_KEY_ITEMS}
FILLER = tuple((item, 1) for item in range(1, 100) if item in ITEMS.values() and item not in SPENT_IDS
               and item not in (ITEMS['BICYCLE'], ITEMS['BIKE_VOUCHER'], ITEMS['HM02'], FLUTE))
SAILED = flags('EVENT_SS_ANNE_LEFT')


def bag(*items, kinds=20):
    """``items`` as single entries, topped up with fillers to ``kinds`` entries."""
    entries = tuple((item, 1) for item in items)
    return entries + FILLER[:kinds - len(entries)]


def test_a_key_item_is_spent_only_once_nothing_reads_it_again():
    assert spent_items(snap(items=bag(TICKET))) == ()
    assert spent_items(snap(items=bag(TICKET), event_flags=SAILED)) == (TICKET,)
    # The rescued worker's Lapras waits behind a Card Key door, so the key stays until Lapras is owned.
    beaten = flags('EVENT_BEAT_SILPH_CO_GIOVANNI')
    assert spent_items(snap(items=bag(CARD_KEY), event_flags=beaten)) == ()
    assert spent_items(snap(items=bag(CARD_KEY), event_flags=beaten, owned=frozenset({1, LAPRAS_DEX}))) == (CARD_KEY,)
    # A walking return puts the Route 12 Snorlax back on the road after both are beaten, and only the
    # flute wakes it, so the flute is never stored.
    both_snorlax = flags('EVENT_BEAT_ROUTE12_SNORLAX', 'EVENT_BEAT_ROUTE16_SNORLAX')
    assert spent_items(snap(items=bag(FLUTE), event_flags=both_snorlax)) == ()
    assert bicycle_goal(snap(items=bag(ITEMS['BIKE_VOUCHER'], FLUTE), event_flags=both_snorlax)) is None
    # Table order, and an item with a use left (the Silph Scope, an HM, the Bicycle) is never in it.
    both = flags('EVENT_SS_ANNE_LEFT', 'EVENT_BEAT_SILPH_CO_GIOVANNI')
    owned = frozenset({1, LAPRAS_DEX})
    assert spent_items(snap(items=bag(CARD_KEY, TICKET), event_flags=both, owned=owned)) == (TICKET, CARD_KEY)
    assert not {'SILPH_SCOPE', 'HM01', 'BICYCLE', 'COIN_CASE', 'DOME_FOSSIL', 'OLD_AMBER'} & set(SPENT_KEY_ITEMS)


def test_hm02_into_a_full_bag_waits_on_a_visit_that_stores_a_spent_key_item():
    full = snap(party=PARTY, items=bag(TICKET), event_flags=SAILED)
    goal = fly_goal(full)
    assert goal.key == 'bag_room' and goal.interact and goal.targets
    assert fly_goal(full, room=False) is None
    # Nothing spent to store, so HM02 waits as before, and a free entry fetches it.
    assert fly_goal(snap(party=PARTY, items=bag(TICKET))) is None
    assert fly_goal(snap(party=PARTY, items=bag(TICKET, kinds=19), event_flags=SAILED)).key == 'fly'
    assert fly_goal(snap(party=(ACE, CARRIER), items=bag(ITEMS['HM02']))).key == 'teach_fly'


def test_the_bicycle_and_its_voucher_make_as_many_entries_as_they_need():
    voucher = ITEMS['BIKE_VOUCHER']
    assert bicycle_goal(snap(items=bag(voucher, TICKET), event_flags=SAILED)).key == 'bag_room'
    assert bicycle_goal(snap(items=bag(voucher, TICKET), event_flags=SAILED), room=False) is None
    # The voucher wants two entries. One spent item makes the second of them, never the first.
    assert bicycle_goal(snap(items=bag(TICKET, kinds=19), event_flags=SAILED)).key == 'bag_room'
    assert bicycle_goal(snap(items=bag(TICKET), event_flags=SAILED)) is None
    assert bicycle_goal(snap(items=bag(TICKET, kinds=18), event_flags=SAILED)).key == 'bike_voucher'


def test_a_gift_into_a_full_bag_waits_on_a_visit_that_stores_a_spent_key_item():
    # A Red run after the League walked to each Fishing Guru with a full bag and was turned away.
    projects = {'collect_rod': {'method': 'rod', 'item': 'GOOD_ROD', 'map': 140, 'room': 'FUCHSIA_GOOD_ROD_HOUSE'},
                'collect_amber': {'method': 'amber', 'item': 'OLD_AMBER', 'map': 104},
                'collect_coins': {'method': 'prize', 'species': 137, 'map': 0},
                'collect_pickup': {'method': 'return_fossil', 'map': 166, 'item': 'OLD_AMBER', 'event_return': 'fossil'}}
    for key, project in projects.items():
        collection = Collection()
        goal = lambda s: kinds.rules(project['method']).step(kinds.View(collection, s), project)
        assert goal(snap(party=PARTY, items=bag(TICKET), event_flags=SAILED)).key == 'bag_room'
        assert goal(snap(party=PARTY, items=bag(TICKET, kinds=19), event_flags=SAILED)).key == key
        # Nothing spent to store, so the gift waits, and so it does once a stall set the visit aside.
        assert goal(snap(party=PARTY, items=bag(TICKET))) is None
        collection.director.monitor.stand_down(hold_key('bag_room'), collection.clock)
        assert goal(snap(party=PARTY, items=bag(TICKET), event_flags=SAILED)) is None


def test_a_story_gift_into_a_full_bag_waits_on_a_visit_that_stores_a_spent_key_item():
    # The giver or the item ball refuses an item into a full bag and the step's event never sets, so the
    # walk to Mr. Fuji repeated.
    def story(items, *names, room=True):
        s = snap(party=PARTY, badges=0b1111, items=items,
                 event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_RESCUED_MR_FUJI', *names))
        return story_goal(s, room=room).key
    assert story(bag(TICKET), 'EVENT_SS_ANNE_LEFT') == 'bag_room'
    assert story(bag(TICKET, kinds=19), 'EVENT_SS_ANNE_LEFT') == 'flute'
    # Nothing spent to store, or a stall set the visit aside, and nothing to sell: the step stands down
    # and training takes its place. A bag with an entry to sell keeps the step, and the shop sells first.
    assert story(bag(TICKET)) == 'train_bag_full_flute'
    assert story(bag(TICKET), 'EVENT_SS_ANNE_LEFT', room=False) == 'train_bag_full_flute'
    assert story(bag(TICKET)[:19] + ((ITEMS['NUGGET'], 1),)) == 'flute'


KEPT = tuple((ITEMS[name], 1) for name in (
    'TOWN_MAP', 'OLD_ROD', 'GOOD_ROD', 'SUPER_ROD', 'COIN_CASE', 'ITEMFINDER', 'EXP_ALL', 'DOME_FOSSIL',
    'HELIX_FOSSIL', 'OLD_AMBER', 'S_S_TICKET', 'CARD_KEY', 'LIFT_KEY', 'SECRET_KEY', 'SILPH_SCOPE', 'BICYCLE',
    'GOLD_TEETH', 'BIKE_VOUCHER', 'POKE_DOLL', 'NUGGET'))


def test_a_story_gift_into_a_bag_with_nothing_to_store_or_sell_stands_down_and_the_run_trains():
    # Twenty entries the shop does not take and the PC does not store: the giver would refuse the flute on
    # every walk, so the step stands down for a full bag and the team trains until the bag has room.
    unsold = KEPT[:-2] + ((ITEMS['MOON_STONE'], 1), (ITEMS['HM01'], 1))
    fuji = flags('EVENT_GOT_POKEDEX', 'EVENT_RESCUED_MR_FUJI')
    s = snap(party=PARTY, badges=0b1111, items=unsold, event_flags=fuji)
    assert len(s.items) == 20 and first_sale(s, 'items', 'sale') is None and spent_items(s) == ()
    goal = story_goal(s)
    assert goal.key != 'flute' and bag_full_step(goal) == 'flute' and goal.kind == TRAIN and goal.targets
    assert story_goal(s, room=False).key == goal.key
    # A sellable entry goes at the shop first, and a spent key item goes to the PC.
    assert story_goal(replace(s, items=KEPT)).key == 'flute'
    sailed = flags('EVENT_GOT_POKEDEX', 'EVENT_RESCUED_MR_FUJI', 'EVENT_SS_ANNE_LEFT')
    assert story_goal(replace(s, event_flags=sailed)).key == 'bag_room'
    assert bag_full_step(story_goal(replace(s, items=unsold[:19]))) is None


def test_a_story_gift_that_stands_down_for_a_full_bag_is_in_the_record():
    policy = StrategicPolicy(7)
    policy.nav.guided = lambda *args, **kwargs: 'up'
    unsold = KEPT[:-2] + ((ITEMS['MOON_STONE'], 1), (ITEMS['HM01'], 1))
    fuji = flags('EVENT_GOT_POKEDEX', 'EVENT_RESCUED_MR_FUJI')
    for frame in (0, 60):
        policy.step(PolicyContext(snap(frame=frame, party=PARTY, badges=0b1111, items=unsold, event_flags=fuji),
                                  frame, bytearray(65536)))
    monitor = policy.collection.director.monitor
    assert monitor.failure('flute', policy.collection.clock) == BAG_FULL.kind
    assert policy.goal.key != 'flute' and policy.story_waits[0] == 'flute'


def test_the_journal_says_once_that_the_story_waits_on_bag_room(tmp_path):
    from pokesim.emulator import Emulator
    unsold = KEPT[:-2] + ((ITEMS['MOON_STONE'], 1), (ITEMS['HM01'], 1))
    s = snap(party=PARTY, badges=0b1111, items=unsold, event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_RESCUED_MR_FUJI'))
    policy = SimpleNamespace(story_waits=('flute', story_goal(s).reason))
    emulator = SimpleNamespace(policy=policy, store=Store(tmp_path))
    said = []
    for _ in range(3):
        events = []
        Emulator._bag_wait_journal(emulator, events, s)
        said.append([(event.type, event.title) for event in events])
    assert said == [[('bag_full', 'Story waits on bag room')], [], []]
    # A restored policy has not decided yet, so it waits on nothing, and the bag is still full: no repeat.
    policy.story_waits = None
    events = []
    Emulator._bag_wait_journal(emulator, events, s)
    assert events == []
    # A free entry clears it, so a later wait is said again.
    Emulator._bag_wait_journal(emulator, [], replace(s, items=unsold[:19]))
    policy.story_waits = ('flute', 'reason')
    events = []
    Emulator._bag_wait_journal(emulator, events, s)
    assert [event.type for event in events] == ['bag_full']


def test_the_journal_speaks_only_for_a_wait_this_decision_found(tmp_path):
    # Steps that return before the story is planned, such as the settle after a map change, decide nothing,
    # so a wait an earlier step found must not stand for them.
    from pokesim.emulator import Emulator
    policy = StrategicPolicy(7)
    policy.nav.guided = lambda *args, **kwargs: 'up'
    emulator = SimpleNamespace(policy=policy, store=Store(tmp_path))
    unsold = KEPT[:-2] + ((ITEMS['MOON_STONE'], 1), (ITEMS['HM01'], 1))
    fuji = flags('EVENT_GOT_POKEDEX', 'EVENT_RESCUED_MR_FUJI')
    said = []
    # Two full decisions, then a new map with a free entry, then the full bag again while the map settles.
    for frame, area, items in ((0, 1, unsold), (60, 1, unsold), (120, 2, unsold[:19]), (130, 2, unsold)):
        s = snap(frame=frame, map=area, party=PARTY, badges=0b1111, items=items, event_flags=fuji)
        policy.step(PolicyContext(s, frame, bytearray(65536)))
        events = []
        Emulator._bag_wait_journal(emulator, events, s)
        said += [event.type for event in events]
    assert said == ['bag_full']


def test_the_fossil_waits_for_a_bag_entry_like_every_story_gift():
    # The fossil's giver keeps it while the bag is full, and only a fossil received sets the step's event
    # (MtMoonB2F), so the step names the fossil chosen among what it adds.
    from pokesim.policies.progression import Goal, gift_room
    fossils = {ITEMS['DOME_FOSSIL'], ITEMS['HELIX_FOSSIL']}
    unsold = tuple(entry for entry in KEPT[:-2] if entry[0] not in fossils) + tuple(
        (ITEMS[name], 1) for name in ('MOON_STONE', 'HM01', 'HM03', 'HM04'))
    s = snap(party=PARTY, badges=0b1111, items=unsold, event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_RESCUED_MR_FUJI'))
    assert len(s.items) == 20 and first_sale(s, 'items', 'sale') is None and spent_items(s) == ()
    fossil = Goal('fossil', 'Take a fossil', 'The fossil revives at Cinnabar')
    assert bag_full_step(gift_room(s, fossil)) == 'fossil'
    assert bag_full_step(gift_room(s, fossil, fossil='DOME_FOSSIL')) == 'fossil'
    assert gift_room(replace(s, items=unsold[:19]), fossil, fossil='DOME_FOSSIL') is fossil
    # A bag that holds the chosen fossil already has its entry.
    held = unsold[:19] + ((ITEMS['DOME_FOSSIL'], 1),)
    assert gift_room(replace(s, items=held), fossil, fossil='DOME_FOSSIL') is fossil


def test_no_help_request_while_training_stands_in_for_a_story_step():
    # The stand-down writes a monitor failure and a journal line, and no director outcome, so no
    # goal_flap count and no help request come from it.
    policy = StrategicPolicy(7)
    policy.nav.guided = lambda *args, **kwargs: 'up'
    unsold = KEPT[:-2] + ((ITEMS['MOON_STONE'], 1), (ITEMS['HM01'], 1))
    fuji = flags('EVENT_GOT_POKEDEX', 'EVENT_RESCUED_MR_FUJI')
    seen = {}
    for frame in range(0, 600, 60):
        policy.step(PolicyContext(snap(frame=frame, party=PARTY, badges=0b1111, items=unsold, event_flags=fuji),
                                  frame, bytearray(65536)))
        assert stand_downs(1, policy, seen) == []
    assert not policy.boxes_full and bag_full_step(policy.goal) == 'flute'


def test_a_full_bag_makes_an_entry_for_hm05_or_walks_the_cave_dark():
    from test_gen1_flash import road
    # The aide refuses HM05 into a full bag and never sets its event.
    spent = flags('EVENT_GOT_POKEDEX', 'EVENT_SS_ANNE_LEFT')
    assert story_goal(road(items=bag(TICKET), event_flags=spent)).key == 'bag_room'
    assert story_goal(road(items=bag(TICKET, kinds=19), event_flags=spent)).key == 'flash'
    # Nothing spent to store, or a stall set the visit aside.
    assert story_goal(road(items=bag(TICKET))).key not in ('flash', 'teach_flash', 'bag_room')
    assert story_goal(road(items=bag(TICKET), event_flags=spent), room=False).key not in ('flash', 'bag_room')


def test_the_warden_takes_the_teeth_before_he_gives_hm04():
    surfer = mon(level=40, moves=(57, 33, 0, 0))
    s = snap(party=(surfer,), badges=0b111111, items=bag(ITEMS['GOLD_TEETH'], TICKET),
             event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_SS_ANNE_LEFT'))
    assert story_goal(s).key == 'strength'


def test_the_pc_stores_the_first_spent_item_and_no_other_goal_stores_any():
    pc = StorageController()
    full = snap(items=bag(TICKET), event_flags=SAILED)
    decision = pc.step(full, None, 'pc_root', 'bag_room', None, {})
    assert decision.request == ('deposit_item', TICKET)
    assert pc.step(full, None, 'pc_root', 'collect_plan', None, {}).request is None
    assert pc.step(snap(items=bag(TICKET)), None, 'pc_root', 'bag_room', None, {}).request is None


def test_the_deposit_runs_as_the_core_shortcut():
    policy = StrategicPolicy(7)
    started = []
    policy._start_shortcut = lambda s, machine, key, purpose: started.append((machine, key)) or ['a']
    assert policy._request(snap(), ('deposit_item', TICKET), 'Make room') == ['a']
    (machine, key), = started
    assert isinstance(machine, DepositItem) and machine.item == TICKET and key == ('deposit_item', TICKET)


def test_a_run_past_the_league_makes_room_for_hm02_and_a_stall_sets_the_visit_aside():
    assert 'bag_room' in ROOM_GOALS
    policy = StrategicPolicy(7)
    policy.collection.completed_champion = True
    policy.nav.guided = lambda *args, **kwargs: 'up'
    full = bag(ITEMS['BICYCLE'], TICKET)
    for frame in (0, 60):
        policy.step(PolicyContext(snap(frame=frame, party=PARTY, items=full, event_flags=SAILED), frame, bytearray(65536)))
    assert policy.goal.key == 'bag_room'
    policy._room_parked = lambda key: key == 'bag_room'
    policy.step(PolicyContext(snap(frame=120, party=PARTY, items=full, event_flags=SAILED), 120, bytearray(65536)))
    assert policy.goal.key != 'bag_room'


def test_a_visit_that_stores_a_spent_item_is_support_in_the_rung_audit():
    full, stored = _snapshot([_mon('Pikachu')], []), _snapshot([_mon('Pikachu')], [])
    full.items = tuple((item, 1) for item in range(20))
    stored.items = full.items[1:]
    assert [(event.kind, event.detail) for event in _goal_events('bag_room', full, stored)] == [('sold', 1)]
    assert _goal_events('bag_room', full, full) == []
