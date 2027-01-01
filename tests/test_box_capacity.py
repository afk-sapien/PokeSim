from dataclasses import replace
import random
from types import SimpleNamespace

import pytest

from pokesim.pcvalue import TRADE_HOLD
from pokesim.runtime.policy import PolicyContext
from pokesim.policies.battle import Decision, choose_battle
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.ram import read_box_counts, W_CURRENT_BOX, W_BOX_COUNT
from pokesim.policies.team import release_target, spare_copies, storage_headroom
from pokesim.screen import Screen, W_TILEMAP
from pokesim.strategy_data import ITEMS, MAPS
from test_events import snap
from test_strategy import fake_mem, flags, mon, menu
from shortcut_fakes import PRESS, Recorder


def full_box(**changes):
    base = dict(party=(mon(hp=100, max_hp=100, defense=100),) * 6,
                boxed_pokemon=((165, 3),) * 20, box_counts=(20,) + (0,) * 11,
                map=MAPS['LAVENDER_POKECENTER'], x=13, y=4, frame=100,
                event_flags=flags('EVENT_GOT_POKEDEX'))
    base.update(changes)
    return snap(**base)


def test_capture_requires_party_or_active_box_space():
    s = full_box(in_battle=1, items=((ITEMS['POKE_BALL'], 4),))
    enemy = mon(species=0x54, hp=3, max_hp=40, level=30, moves=(33,), pp=(35,))
    assert choose_battle(s, s.party[0], enemy, 0, required_move=57).kind != 'item'
    assert choose_battle(replace(s, party=s.party[:5]), s.party[0], enemy, 0).kind == 'item'
    assert choose_battle(replace(s, boxed_pokemon=s.boxed_pokemon[:19]), s.party[0], enemy, 0).kind == 'item'


def test_bank_counts_use_live_active_box_and_skip_full_boxes():
    class Memory:
        def __getitem__(self, key):
            if key == W_CURRENT_BOX:
                return 0x80
            if key == W_BOX_COUNT:
                return 20
            bank, address = key
            return 7 if (bank, address) == (3, 0xA000) else 20
    counts = read_box_counts(Memory())
    s = full_box(box_counts=counts)
    assert counts == (20,) * 6 + (7,) + (20,) * 5
    assert s.next_free_box == 6


def test_first_box_change_treats_uninitialized_sram_as_empty():
    memory = bytearray(65536)
    memory[W_BOX_COUNT] = 20
    assert read_box_counts(memory) == (20,) + (0,) * 11


def test_full_storage_does_not_offer_another_full_box():
    s = full_box(box_counts=(20,) * 12)
    assert s.next_free_box is None
    assert not s.can_catch


def test_full_box_routes_to_pc_and_overrides_pending_upgrade():
    p = StrategicPolicy(7)
    p.pc.species = 17
    p.pc.destination = MAPS['LAVENDER_POKECENTER']
    s = full_box(textbox=True)
    p.observed_map = s.map
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'}, (1, 1), top=(1, 1))
    action = p.step(PolicyContext(s, 0, memory))[0]
    assert p.goal.key == 'party_box'
    assert p.pc.species is None
    assert all(m != MAPS['LAVENDER_MART'] for m, x, y in p.goal.targets)
    assert action.button == 'down'


def test_change_box_menu_selects_space_and_then_exits_after_success():
    p = StrategicPolicy(7)
    p.goal = Goal('party_box', 'Switch boxes', 'Make room')
    memory = menu({1: '             BOX 1', 2: '             BOX 2', 12: '             BOX12'}, (12, 1), top=(12, 1))
    memory[W_TILEMAP + 1 * 20 + 17] = 0xF7
    memory[W_TILEMAP + 12 * 20 + 16] = 0xF7
    memory[W_TILEMAP + 12 * 20 + 17] = 0xF8
    scr = Screen(memory)
    s = full_box()
    assert scr.kind(s) == 'change_box'
    assert p._dispatch(s, scr, 'change_box', memory)[0].button == 'down'
    p.goal = Goal('secret_key', 'Continue', 'Resume the adventure')
    s = replace(s, active_box=1, boxed_pokemon=(), box_counts=(20,) + (0,) * 11)
    assert p._dispatch(s, scr, 'change_box', memory)[0].button == 'b'


def test_pc_change_box_never_selects_release():
    p = StrategicPolicy(7)
    p.goal = Goal('party_box', 'Switch boxes', 'Make room')
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'}, (1, 5), index=2, top=(1, 1))
    assert p._dispatch(full_box(), Screen(memory), 'pc', memory)[0].button == 'down'
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'}, (1, 7), index=3, top=(1, 1))
    assert p._dispatch(full_box(), Screen(memory), 'pc', memory)[0].button == 'a'


def test_pc_change_box_runs_the_core_shortcut():
    p = StrategicPolicy(7)
    p.goal = Goal('party_box', 'Switch boxes', 'Make room')
    recorder = Recorder.on(p)
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'}, (1, 1), top=(1, 1))
    s = full_box()
    assert p._dispatch(s, Screen(memory), 'pc', memory)[0] == PRESS
    assert recorder.last.kind == 'change_box' and recorder.last.box == s.next_free_box


def test_pending_ball_intent_is_cancelled_when_box_is_full():
    from pokesim.policies.battle import W_BATTLE_MON, W_ENEMY_MON, read_battler
    p = StrategicPolicy(7)
    shortcuts = Recorder.on(p)
    p.intent = Decision('item', 0)
    memory = bytearray(65536)
    s = full_box(in_battle=1, items=((ITEMS['POKE_BALL'], 3),))
    p._battle_shortcut(s, read_battler(memory, W_BATTLE_MON), read_battler(memory, W_ENEMY_MON))
    assert 'use_item' not in shortcuts.kinds() and p.catch_attempts == 0


def test_no_deposit_when_active_box_is_full():
    p = StrategicPolicy(7)
    p.pc.operation = 'deposit'
    assert p.pc.target(full_box(), p.goal.key, None, {}) is None


def test_seafoam_current_cannot_be_used_as_a_route_to_the_pc():
    from pokesim.policies.navigation import Navigator
    nav = Navigator()
    s = full_box(map=MAPS['SEAFOAM_ISLANDS_B4F'])
    nav.update_story(s)
    exit_tile = (s.map, 20, 17)
    assert exit_tile in nav.story_blocks
    nav.update_story(replace(s, event_flags=flags('EVENT_SEAFOAM3_BOULDER1_DOWN_HOLE',
                                                 'EVENT_SEAFOAM3_BOULDER2_DOWN_HOLE')))
    assert exit_tile not in nav.story_blocks


def collection_with_full_box(party_size=5):
    from pokesim.policies.collection import EVOS
    p = StrategicPolicy(7)
    # Projects start once the Champion is beaten.
    p.collection.completed_champion = True
    p.collection.project = {'method': 'evolve', 'parent': 124, 'species': 125,
                            'box': 0, 'evolution': EVOS[124][0], 'key': 'butterfree'}
    p.collection.remaining = 36000
    s = full_box(party=(mon(hp=100, max_hp=100, defense=100),) * party_size,
                 boxed_pokemon=((124, 8),) + ((165, 3),) * 19, textbox=True)
    p.observed_map = s.map
    return p, s


def test_full_source_box_allows_withdrawal_instead_of_switching_away():
    p, s = collection_with_full_box()
    shortcuts = Recorder.on(p)
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'},
                  (1, 1), top=(1, 1))
    action = p.step(PolicyContext(s, 0, memory))[0]
    assert p.goal.key == 'party_collection'
    assert p.pc.operation == 'withdraw'
    assert action == PRESS and (shortcuts.last.kind, shortcuts.last.position) == ('withdraw_pokemon', 0)
    assert p.pc.target(s, p.goal.key, p.collection.project, {}, p.collection) == 0
    shortcuts.finish(True)

    s = replace(s, frame=s.frame + 100, party=s.party + (mon(species=124, level=8),),
                boxed_pokemon=s.boxed_pokemon[1:], box_counts=(19,) + (0,) * 11)
    p.step(PolicyContext(s, 0, memory))
    # The withdrawal fills the party and leaves the box one slot.
    assert p.goal.key == 'party_box' and p.goal.reason.endswith('switch to Box 2')

    s = replace(s, frame=s.frame + 100, active_box=1, boxed_pokemon=())
    action = p.step(PolicyContext(s, 0, memory))[0]
    assert p.goal.key == 'collect_train'
    assert action.button == 'b'


def test_full_party_still_makes_deposit_space_before_retrieving_partner():
    p, s = collection_with_full_box(party_size=6)
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'},
                  (1, 1), top=(1, 1))
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key == 'party_box'


def test_a_full_party_opens_a_box_with_room_when_the_box_change_is_set_aside(monkeypatch):
    p, s = collection_with_full_box(party_size=6)
    # As after a walk to the PC that found no route for a moment.
    monkeypatch.setattr(p, '_room_parked', lambda key: key == 'party_box')
    shortcuts = Recorder.on(p)
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'}, (1, 1), top=(1, 1))
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key == 'party_collection' and p.collection.project['box'] == 0
    assert (shortcuts.last.kind, shortcuts.last.box) == ('change_box', 1)
    shortcuts.finish(True)
    s = replace(s, frame=s.frame + 100, active_box=1, boxed_pokemon=())
    p.step(PolicyContext(s, 0, memory))
    assert shortcuts.last.kind == 'deposit_pokemon'


def test_full_box_without_requested_partner_still_switches_to_free_space():
    p, s = collection_with_full_box()
    s = replace(s, boxed_pokemon=((165, 3),) * 20)
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'},
                  (1, 1), top=(1, 1))
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key == 'party_box'


def test_collection_leaves_box_selector_when_source_box_is_already_active():
    p, s = collection_with_full_box()
    p.goal = p.collection.goal(s)
    memory = bytearray(65536)
    assert p._dispatch(s, Screen(memory), 'change_box', memory)[0].button == 'b'


def test_full_box_can_reach_the_indigo_plateau_pc_from_route_23():
    p = StrategicPolicy(7)
    s = full_box(map=MAPS['ROUTE_23'], x=18, y=20, badges=255)
    p.observed_map = s.map
    p.step(PolicyContext(s, 0, bytearray(65536)))
    target = (MAPS['INDIGO_PLATEAU_LOBBY'], 15, 8)
    assert target in p.goal.targets
    assert p.nav.route((s.map, s.x, s.y), p.goal.targets, s.frame) is not None
    assert p.nav.path[-1][2] == target

def test_completely_full_storage_abandons_a_withdrawal_instead_of_reopening_the_pc():
    p, s = collection_with_full_box(party_size=6)
    s = replace(s, box_counts=(20,) * 12)
    assert s.next_free_box is None and not s.can_catch
    assert p.collection.goal(s) is None
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'},
                  (1, 1), top=(1, 1))
    p.observed_map = s.map
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key not in ('party_collection', 'party_collection_space', 'party_box')


def test_a_free_party_slot_still_retrieves_a_partner_from_completely_full_storage():
    p, s = collection_with_full_box(party_size=5)
    s = replace(s, box_counts=(20,) * 12)
    assert p.collection.goal(s).key == 'party_collection'


def test_full_storage_stops_offering_projects_that_need_the_pc():
    from pokesim.policies.collection import EVOS
    p, s = collection_with_full_box(party_size=6)
    p.collection.completed_champion = True
    boxed = replace(s, box_counts=(20,) * 12, boxed_pokemon=((124, 8),) * 20)
    for seed in range(12):
        p.collection.project = None
        p.collection.last_choice = -100000
        goal = p.collection.choose(boxed, p.nav, random.Random(seed), Goal('idle', 'Idle', 'Idle'))
        assert (p.collection.project or {}).get('box') is None, 'chose a project needing a withdrawal'
        assert goal is None or not goal.key.startswith('party_')

    p.collection.project = {'method': 'evolve', 'parent': 124, 'species': 125,
                            'box': 0, 'evolution': EVOS[124][0], 'key': 'butterfree'}
    assert p.collection.goal(replace(boxed, box_counts=(20,) * 11 + (19,))).key == 'party_collection'

def stuffed(**changes):
    """Every box full, with duplicates of a common species and one unique Pokémon."""
    base = dict(party=(mon(hp=100, max_hp=100, defense=100),) * 6,
                boxed_pokemon=((165, 3),) * 19 + ((171, 40),),
                stored_pokemon=tuple((box, 165, 3 + box, '') for box in range(11) for _ in range(20))
                               + tuple((11, 165, 3, '') for _ in range(19)) + ((11, 171, 40, ''),),
                box_counts=(20,) * 12, active_box=11,
                map=MAPS['LAVENDER_POKECENTER'], x=13, y=4, frame=100,
                event_flags=flags('EVENT_GOT_POKEDEX'))
    base.update(changes)
    return snap(**base)


def test_one_copy_of_every_species_always_survives_a_release():
    s = stuffed()
    spare = spare_copies(s)
    assert storage_headroom(s) == 0
    assert (11, 19) not in [entry[:2] for entry in spare], 'the only Aerodactyl must never be offered'
    # 239 copies of one species, minus one keeper.
    assert len(spare) == 238
    box, position = release_target(s)
    assert (box, position) == (11, 0), 'among equal copies the open box goes first'
    assert release_target(stuffed(active_box=4)) == (4, 0), 'copies close in value go from the open box first'


@pytest.mark.parametrize('doubles', [2, 4, 5, 8, 11])
@pytest.mark.parametrize('free', range(1, 10))
def test_the_visit_lets_go_what_the_catch_rule_expects_of_it(doubles, free):
    """A visit picks one copy at a time until its refill ends (StrategicPolicy._make_room)."""
    from pokesim.pcvalue import visit
    from pokesim.planning.ledger import box_wanted
    from pokesim.policies.team import release_note, release_rated
    species = (165, 36, 123, 112, 108, 45, 5, 57, 77, 84, 185)[:doubles]
    rows = [(0, sid, level, '') for sid in species for level in (30, 3)]

    def view():
        return stuffed(stored_pokemon=tuple(rows), boxed_pokemon=tuple(row[1:3] for row in rows), active_box=0,
                       box_counts=(20,) * 11 + (20 - room,))
    room = free
    expected, gone = len(visit(release_rated(view()), free, 0)), 0
    while box_wanted(room, gone > 0) and (slot := release_target(view())) and not (release_note()[2] and not box_wanted(room, False)):
        del rows[slot[1]]
        gone, room = gone + 1, room + 1
    assert gone == (expected if box_wanted(free, False) else 0)


def test_a_party_member_counts_as_the_surviving_copy():
    s = snap(party=(mon(species=165, level=50),), stored_pokemon=((0, 165, 9, ''),),
             box_counts=(1,) + (0,) * 11, boxed_pokemon=((165, 9),))
    assert release_target(s) == (0, 0)


def test_a_lone_stored_species_is_never_released():
    s = snap(party=(mon(),), stored_pokemon=((0, 171, 9, ''),), box_counts=(1,) + (0,) * 11,
             boxed_pokemon=((171, 9),))
    assert release_target(s) is None and spare_copies(s) == []


def test_equal_level_duplicates_keep_exactly_one():
    s = snap(party=(mon(),), stored_pokemon=((0, 171, 9, ''), (0, 171, 9, ''), (0, 171, 9, '')),
             box_counts=(3,) + (0,) * 11, boxed_pokemon=((171, 9),) * 3)
    assert len(spare_copies(s)) == 2


def test_an_evolution_partner_goes_after_every_plain_spare():
    s = snap(party=(mon(),), stored_pokemon=((0, 124, 8, ''), (0, 124, 5, ''), (0, 165, 9, ''), (0, 165, 6, '')),
             box_counts=(4,) + (0,) * 11, boxed_pokemon=((124, 8), (124, 5), (165, 9), (165, 6)))
    assert release_target(s) == (0, 1)
    assert release_target(s, {124}) == (0, 3)


def test_storage_buffer_sends_the_run_to_a_pc_to_free_slots():
    p = StrategicPolicy(7)
    s = stuffed(textbox=True)
    p.observed_map = s.map
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'}, (1, 1), top=(1, 1))
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key == 'party_release'
    # Trading reads the spare it is about to let go, so it never offers that one.
    assert p.release_spare == release_target(s) is not None

    roomy = stuffed(box_counts=(20,) * 11 + (10,))
    assert storage_headroom(roomy) >= 5
    p2 = StrategicPolicy(7)
    p2.observed_map = roomy.map
    p2.step(PolicyContext(roomy, 0, memory))
    assert p2.goal.key != 'party_release'
    assert p2.release_spare is None


@pytest.mark.parametrize('key, counts', [('party_box', (20,) + (0,) * 11), ('party_release', (20,) * 12)])
def test_a_room_trip_that_found_no_route_gives_way_until_its_wait_ends(key, counts):
    p = StrategicPolicy(7)
    s = stuffed(map=MAPS['CINNABAR_ISLAND'], x=8, y=10, box_counts=counts, items=((ITEMS['ULTRA_BALL'], 50),))
    p.observed_map = s.map
    p.nav.guided = lambda *args, **kwargs: None
    memory = bytearray(65536)
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key == key and p.mode == 'no route'
    p.step(PolicyContext(replace(s, frame=s.frame + 20), 20, memory))
    assert p.goal.key != key
    p.step(PolicyContext(replace(s, frame=s.frame + 3600), 3600, memory))
    assert p.goal.key == key


@pytest.mark.parametrize('key, counts', [('party_box', (20,) + (0,) * 11), ('party_release', (20,) * 12)])
def test_no_room_trip_starts_during_a_league_run(key, counts):
    p = StrategicPolicy(7)
    s = stuffed(map=MAPS['VICTORY_ROAD_1F'], x=7, y=16, box_counts=counts, items=((ITEMS['ULTRA_BALL'], 50),))
    p.observed_map = s.map
    p.collection.completed_champion = True
    memory = bytearray(65536)
    p.collection.project = {'method': 'rematch', 'hof_count': 1, 'key': 'league'}
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key == 'collect_rematch' and p.release_spare is None
    p.collection.project = None
    p.step(PolicyContext(replace(s, frame=s.frame + 20), 20, memory))
    assert p.goal.key == key


def test_a_release_visit_under_way_finishes_before_the_league_run():
    p, s = StrategicPolicy(7), stuffed(items=((ITEMS['ULTRA_BALL'], 50),))
    p.observed_map, p.release_spare = s.map, release_target(s)
    p.collection.completed_champion = True
    p.collection.project = {'method': 'rematch', 'hof_count': 1, 'key': 'league'}
    p.step(PolicyContext(s, 0, bytearray(65536)))
    assert p.goal.key == 'party_release'


@pytest.mark.parametrize('method, free, releasing, first', [
    ('fossil', 4, False, True), ('fossil', 0, False, False), ('fossil', 4, True, False), ('grass', 4, False, False)])
def test_a_visit_under_way_ends_before_a_trip_to_the_pc_while_a_catch_has_a_place(method, free, releasing, first):
    p, s = StrategicPolicy(7), stuffed(box_counts=(20,) * 11 + (20 - free,), boxed_pokemon=((165, 14),) * (20 - free))
    p.collection.project = {'method': method, 'key': method, 'map': s.map}
    p.release_spare = (0, 1) if releasing else None
    assert p._goes_first(s, SimpleNamespace(key='collect_plan')) is first


@pytest.mark.parametrize('since, free, going', [(0, 4, False), (0, 0, True), (-TRADE_HOLD, 4, True)])
def test_the_trade_a_copy_is_held_for_goes_before_the_visit_that_makes_room(since, free, going):
    p, s = StrategicPolicy(7), stuffed(items=((ITEMS['ULTRA_BALL'], 50),), box_counts=(20,) * 11 + (20 - free,),
                                       stored_pokemon=tuple((box, 165, 3 + box, '') for box in range(12) for _ in range(20))[free:],
                                       boxed_pokemon=((165, 14),) * (20 - free))
    p.observed_map = s.map
    p.collection.returned_events = {'trade_1': {'dex': 122, 'room': MAPS['ROUTE_2_TRADE_HOUSE']}}
    p.collection.trade_holds = {'trade_1': {'copy': 'a key', 'since': p.collection.clock + since, 'give': 148, 'before': 1}}
    p.step(PolicyContext(s, 0, bytearray(65536)))
    assert (p.goal.key == 'party_release') is going


@pytest.mark.parametrize('stock, wanted, counts, going', [
    (0, 0, 14, True), (300, 0, 14, False), (300, 0, 17, True), (0, 300, 14, False), (0, 300, 17, True)])
def test_a_refill_leaves_the_trade_stock_and_kept_copies_alone_until_the_boxes_run_short(monkeypatch, stock, wanted, counts, going):
    monkeypatch.setattr('pokesim.pcvalue.TRADE_STOCK', stock)
    p, s = StrategicPolicy(7), stuffed(textbox=True, box_counts=(20,) * 11 + (counts,))
    # Linked adventures want that many Rattata.
    p.collection.set_demand({19: wanted})
    p.observed_map, p.release_spare = s.map, release_target(s)
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'}, (1, 1), top=(1, 1))
    p.step(PolicyContext(s, 0, memory))
    assert (p.goal.key == 'party_release') is going


def test_a_release_visit_frees_slots_to_the_refill_mark_in_one_go():
    # Releasing one spare per visit would send every later catch back to the PC.
    from pokesim.planning.ledger import BOX_REFILL, BOX_RESERVE, box_wanted
    assert box_wanted(BOX_RESERVE, False) == 0 and box_wanted(BOX_RESERVE - 1, False) == 1
    assert box_wanted(BOX_RESERVE, True) == BOX_REFILL - BOX_RESERVE and box_wanted(BOX_REFILL, True) == 0
    p = StrategicPolicy(7)
    s = stuffed(textbox=True, box_counts=(20,) * 11 + (14,))
    assert storage_headroom(s) == 6
    p.observed_map = s.map
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'}, (1, 1), top=(1, 1))
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key != 'party_release'
    p.release_spare = release_target(s)
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key == 'party_release'


def test_a_release_the_heal_overrides_leaves_no_spare_and_keeps_the_swap():
    # A source writes only when its goal is picked (decide pipeline rule A).
    p = StrategicPolicy(7)
    p.pc.species = 17
    p.pc.destination = MAPS['LAVENDER_POKECENTER']
    p.heal.latched = True
    s = stuffed(textbox=True)
    p.observed_map = s.map
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'}, (1, 1), top=(1, 1))
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key == 'heal'
    assert p.release_spare is None and p.pc.species == 17
    p.heal.latched = False
    p.step(PolicyContext(s, 0, memory))
    assert p.goal.key == 'party_release'
    assert p.release_spare == release_target(s) is not None and p.pc.species is None


def test_an_upgrade_the_restock_overrides_starts_no_swap(monkeypatch):
    from pokesim.policies import strategic
    from pokesim.policies.shopping import SupplyPlan
    monkeypatch.setattr(strategic, 'reserve_to_deposit', lambda s: 0)
    monkeypatch.setattr(strategic, 'potential', lambda species, party: 500 if species == 17 else 0)
    s = snap(party=(mon(level=20),) * 6, boxed_pokemon=((17, 20),), box_counts=(1,) + (0,) * 11,
             map=MAPS['LAVENDER_POKECENTER'], x=13, y=4, frame=100, event_flags=flags('EVENT_GOT_POKEDEX'))
    p = StrategicPolicy(7)
    p._overworld(s, fake_mem({}))
    assert p.goal.key == 'party_upgrade' and p.pc.species == 17
    restock = Goal('restock', 'Restock', 'Buy what the goal needs')
    q = StrategicPolicy(7)
    q.shop.plan = lambda *args, **kwargs: SupplyPlan(restock)
    q._overworld(s, fake_mem({}))
    assert q.goal.key == 'restock' and q.pc.species is None


def test_release_menu_is_only_opened_for_the_release_goal():
    p = StrategicPolicy(7)
    memory = menu({1: '  WITHDRAW', 3: '  DEPOSIT', 5: '  RELEASE', 7: '  CHANGE BOX'}, (1, 1), top=(1, 1))
    s = stuffed(textbox=True, boxed_pokemon=((171, 40),), box_counts=(20,) * 11 + (1,),
                stored_pokemon=tuple((box, 165, 3 + box, '') for box in range(11) for _ in range(20)) + ((11, 171, 40, ''),))
    p.goal = Goal('party_release', 'Make room in storage', 'Free a slot')
    # The open box holds no spare. The duplicate to give up is in box 0.
    assert p._dispatch(s, Screen(memory), 'pc', memory)[0].button == 'down'
    here = stuffed(stored_pokemon=tuple((11, 165, 3 + i, '') for i in range(19)) + ((11, 171, 40, ''),),
                   box_counts=(0,) * 11 + (20,), textbox=True)
    assert p._release_target(here)[0] == here.active_box
    # The four in front are the trade stock.
    assert p.pc.target(here, p.goal.key, None, {}, p.collection) == 4
    p.goal = Goal('party_box', 'Switch boxes', 'Make room')
    assert p.pc.target(here, p.goal.key, None, {}, p.collection) is None


def test_release_confirmation_is_refused_unless_the_policy_asked_for_it():
    p = StrategicPolicy(7)
    memory = menu({0: 'Once released, RATTATA', 1: 'is gone forever. OK?', 12: '  YES', 13: '  NO'},
                  (1, 12), top=(1, 12))
    scr = Screen(memory)
    assert scr.yes_no
    p.goal = Goal('secret_key', 'Continue', 'Resume the adventure')
    assert p._dispatch(stuffed(), scr, 'yes_no', memory)[0].button == 'down', 'must land on NO'
    p.goal = Goal('party_release', 'Make room in storage', 'Free a slot')
    assert p._dispatch(stuffed(), scr, 'yes_no', memory)[0].button == 'down', 'untracked release must be refused'

def test_the_box_change_confirmation_is_answered_yes():
    # Gen I asks "data will be saved. Is that okay?" with the PC menu still drawn behind it, so the
    # prompt carries CHANGE BOX and RELEASE PKMN. Answering no reopens the menu forever.
    behind = {1: '  WITHDRAW PKMN', 3: '  DEPOSIT PKMN', 5: '  RELEASE PKMN', 7: '  CHANGE BOX',
              14: 'Is that okay?'}
    memory = menu({**behind, 11: '  YES', 12: '  NO'}, (1, 12), index=1, top=(1, 11))
    p = StrategicPolicy(7)
    p.goal = Goal('party_box', 'Make room for new catches', 'Switch to a box with space')
    p.menu_context = 'pc'
    assert p._dispatch(full_box(), Screen(memory), 'yes_no', memory)[0].button == 'up'


def test_a_release_confirmation_is_still_refused_outside_a_release():
    # The real prompt says the Pokémon is gone forever. The PC menu's RELEASE entry must not count.
    confirm = {5: '  RELEASE PKMN', 13: 'Once released, RATTATA', 14: 'is gone forever. OK?'}
    memory = menu({**confirm, 11: '  YES', 12: '  NO'}, (1, 11), index=0, top=(1, 11))
    p = StrategicPolicy(7)
    p.menu_context = 'pc'
    p.goal = Goal('party_box', 'Make room for new catches', 'Switch to a box with space')
    assert p._dispatch(full_box(), Screen(memory), 'yes_no', memory)[0].button == 'down'
    p.goal = Goal('party_release', 'Make room in storage', 'Free a slot')
    assert p._dispatch(full_box(), Screen(memory), 'yes_no', memory)[0].button == 'down'


def test_a_party_with_nothing_to_deposit_does_not_fetch_a_stored_partner(monkeypatch):
    # A strong lead, four sole holders of a field move and Yellow's starter Pikachu: no reserve may leave, though
    # storage has room.
    from pokesim.policies import team
    from pokesim.policies.team import reserve_to_deposit
    monkeypatch.setattr(team, 'STAYS_IN_PARTY', {0x54})
    p, s = collection_with_full_box(party_size=6)
    lead = mon(level=100, hp=100, max_hp=100, defense=100)
    keepers = tuple(mon(moves=(hm, 33, 0, 0), pp=(15, 35, 0, 0)) for hm in (15, 19, 57, 70)) + (
        mon(species=0x54, moves=(84, 33, 0, 0), pp=(30, 35, 0, 0)),)
    s = replace(s, party=(lead,) + keepers, box_counts=(20,) + (0,) * 11)
    assert s.next_free_box is not None and reserve_to_deposit(s) is None
    assert p.collection.goal(s) is None
    p.collection.completed_champion = True
    for seed in range(12):
        p.collection.project = None
        p.collection.last_choice = -100000
        goal = p.collection.choose(s, p.nav, random.Random(seed), Goal('idle', 'Idle', 'Idle'))
        assert (p.collection.project or {}).get('box') is None, 'chose a project needing a withdrawal'
        assert goal is None or not goal.key.startswith('party_')

    from pokesim.policies.collection import EVOS
    p.collection.project = {'method': 'evolve', 'parent': 124, 'species': 125,
                            'box': 0, 'evolution': EVOS[124][0], 'key': 'butterfree'}
    assert p.collection.goal(replace(s, party=(lead,) + keepers[:4] + (mon(),))).key == 'party_collection'


def test_a_party_member_trains_when_its_stronger_copy_cannot_leave_the_box(monkeypatch):
    # A better-DV Slowbro sits in a box, and the full party has no one to deposit for it.
    from pokesim.policies import team
    from pokesim.ram import StoredMon
    monkeypatch.setattr(team, 'STAYS_IN_PARTY', {0x54})   # The Pikachu below is Yellow's starter.
    p, s = collection_with_full_box(party_size=6)
    p.collection.completed_champion = True
    lead = mon(level=100, hp=100, max_hp=100, defense=100, trainer_id=1, dvs=(9,) * 5)
    keepers = [mon(moves=(hm, 33, 0, 0), pp=(15, 35, 0, 0), level=100, trainer_id=1, dvs=(9,) * 5,
                   species=species) for hm, species in zip((15, 19, 57, 70, 84), (0x85, 0x31, 0x23, 0x76, 0x54))]
    keepers[0] = replace(keepers[0], species=0x08, level=48, dvs=(5,) * 5)
    stronger = StoredMon(1, 0, 0x08, 30, 'BOX', (33, 0, 0, 0), 0, (15,) * 5, (0,) * 5, 1)
    s = replace(s, party=(lead, *keepers), box_counts=(20, 1) + (0,) * 10,
                stored_pokemon=((1, 0x08, 30, 'BOX'),), stored_details=(stronger,))
    # A linked adventure lacks Slowbro, so the PC keeps both copies.
    p.collection.set_demand({80: 1})
    trained = []
    goal = p.collection.goal
    def spy(snapshot, project=None, appearances=None):
        if project and project.get('method') == 'train':
            trained.append((project['parent'], project['box']))
        return goal(snapshot, project, appearances)
    p.collection.goal = spy
    p.collection.project = None
    p.collection.last_choice = -100000
    p.collection.choose(s, p.nav, random.Random(1), Goal('idle', 'Idle', 'Idle'))
    assert (0x08, None) in trained
    assert (0x08, 1) not in trained
