from dataclasses import replace
import json

import pytest

from pokesim.benchmark import Metrics, aggregate
from pokesim.runtime.policy import PolicyContext
from pokesim.policies.battle import (Decision, choose_battle, damage, effectiveness, healing_item,
                                    needs_healing, ranked_moves, replacement_slot, shopping_item)
from pokesim.policies.navigation import Navigator
from pokesim.planning.losses import Losses
from pokesim.policies.progression import Goal, boss_training, milestones, story_goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.ram import PartyMon, read_snapshot, W_PARTY_MONS, W_PARTY_COUNT, W_PARTY_SPECIES, W_EVENT_FLAGS
from pokesim.screen import Screen, W_CURRENT_MENU_ITEM, W_TOP_MENU_X, W_TOP_MENU_Y, W_TILEMAP
from pokesim.strategy_data import EVENTS, ITEMS, MAPS, MOVES, SPECIES, WORLD
from test_events import snap
from test_screen import fake_mem


def mon(**changes):
    return replace(PartyMon(0x99, 40, 40, 15, 'BULBASAUR', types=(22, 3),
                            moves=(33, 22, 45, 0), pp=(35, 10, 40, 0), attack=25,
                            defense=25, speed=25, special=35), **changes)


def flags(*names):
    data = bytearray(320)
    for name in names:
        bit = EVENTS[name]
        data[bit // 8] |= 1 << (bit % 8)
    return bytes(data)


def menu(lines, cursor, index=0, top=(9, 14)):
    mem = fake_mem(lines)
    x, y = cursor
    mem[W_TILEMAP + y * 20 + x] = 0xED
    mem[W_CURRENT_MENU_ITEM] = index
    mem[W_TOP_MENU_X], mem[W_TOP_MENU_Y] = top
    return mem


def test_generation_one_rules_and_move_choice():
    assert effectiveness(8, (24, 24)) == 0
    assert effectiveness(7, (3, 3)) == 2
    assert effectiveness(25, (20, 20)) == 1
    assert effectiveness(22, (5, 4)) == 4
    me = mon()
    onix = mon(species=34, types=(5, 4), defense=80)
    assert ranked_moves(me, onix)[0][1] == 1
    assert damage(69, me, mon(types=(8, 8))) == me.level
    assert damage(82, me, onix) == 40
    assert ranked_moves(replace(me, pp=(35, 0, 40, 0)), onix)[0][1] != 1


def test_gengar_uses_night_shade_and_saves_dream_eater_for_sleeping_targets():
    # Lick, Dream Eater, Night Shade, Hypnosis against a wild Gastly in Pokemon Tower.
    names = {MOVES[mid]['name']: mid for mid in MOVES}
    gengar = mon(species=0x0E, level=41, hp=120, max_hp=120, types=(8, 3), special=110,
                 moves=(names['LICK'], names['DREAM_EATER'], names['NIGHT_SHADE'], names['HYPNOSIS']),
                 pp=(30, 15, 15, 20))
    gastly = mon(species=0x19, level=20, hp=50, max_hp=50, types=(8, 3))
    assert damage(names['NIGHT_SHADE'], gengar, gastly) == 41
    assert damage(names['DREAM_EATER'], gengar, gastly) == 0
    assert damage(names['DREAM_EATER'], gengar, replace(gastly, status=2)) > 0
    assert ranked_moves(gengar, gastly)[0][1] == 2


def test_catching_conserves_balls_and_master_ball():
    me = mon(hp=100, max_hp=100, defense=100)
    enemy = mon(species=0x54, hp=3, max_hp=40, level=3, moves=(33,), pp=(35,))
    s = snap(party=(me,), in_battle=1, items=((ITEMS['MASTER_BALL'], 1), (ITEMS['POKE_BALL'], 4)))
    decision = choose_battle(s, me, enemy, 0)
    assert decision.kind == 'item' and decision.index == 1
    owned = replace(s, owned=frozenset({1, SPECIES[enemy.species]['dex']}))
    assert choose_battle(owned, me, enemy, 0).kind != 'item'
    assert choose_battle(replace(s, in_battle=2), me, enemy, 0).kind != 'item'
    assert choose_battle(replace(s, items=((ITEMS['MASTER_BALL'], 1),)), me, enemy, 0).kind != 'item'
    assert choose_battle(s, me, enemy, 0, catch_attempts=5).kind != 'item'


def test_heal_switch_run_and_resource_thresholds():
    me = mon(hp=4)
    enemy = mon(level=10)
    strong = mon(hp=100, max_hp=100, defense=100)
    s = snap(party=(me, strong), in_battle=2)
    assert choose_battle(s, me, enemy, 0).kind == 'switch'
    assert choose_battle(replace(s, party=(me,), in_battle=1), me, enemy, 0).kind == 'run'
    assert healing_item(((ITEMS['POTION'], 1),), me) == 0
    assert healing_item(((ITEMS['POTION'], 1),), replace(me, hp=39)) is None
    assert needs_healing((replace(me, hp=40, pp=(0, 0, 0, 0)),))
    assert needs_healing((replace(me, hp=40, status=8),))
    assert not needs_healing((strong,))


def test_shopping_respects_budget_and_inventory():
    stock = [ITEMS['POKE_BALL'], ITEMS['POTION'], ITEMS['ANTIDOTE']]
    assert shopping_item((), stock, 3000) == ITEMS['POKE_BALL']
    assert shopping_item((), stock, 300) is None
    items = ((ITEMS['POKE_BALL'], 5), (ITEMS['POTION'], 3), (ITEMS['ANTIDOTE'], 2))
    assert shopping_item(items, stock, 3000) is None
    full = tuple((50 + i, 1) for i in range(20))
    assert shopping_item(full, stock, 3000) is None


def test_move_learning_protects_hms_and_improves_moveset():
    me = mon(moves=(15, 33, 45, 73))
    assert replacement_slot(me, 22) in (1, 2, 3)
    assert replacement_slot(mon(moves=(15, 19, 57, 70)), 22) is None
    assert replacement_slot(me, 45) is None


def test_progression_uses_flags_and_training_prerequisite():
    assert story_goal(snap(party=())).key == 'meet_oak'
    assert story_goal(snap(party=(), event_flags=flags('EVENT_FOLLOWED_OAK_INTO_LAB'))).key == 'starter'
    assert story_goal(snap()).key == 'parcel'
    assert story_goal(snap(items=((ITEMS['OAKS_PARCEL'], 1),))).key == 'pokedex'
    ready = snap(party=(mon(),), event_flags=flags('EVENT_GOT_POKEDEX'))

    def journey(s):
        # The goal the policy takes: the story's, or the training the readiness oracle asks for first.
        goal = story_goal(s)
        return (boss_training(s, goal, Losses()) or goal).key

    assert journey(ready) == 'boulder'
    assert journey(replace(ready, party=(mon(level=5, hp=20, max_hp=20, attack=10, defense=10, special=10, moves=(33, 45), pp=(35, 40)),))) == 'train_boulder'
    assert journey(replace(ready, badges=1)) == 'moon_trainer'        # Misty's training route lies beyond Mt. Moon
    assert journey(replace(ready, badges=1, map=MAPS['CERULEAN_CITY'])) == 'train_cascade'
    assert journey(replace(ready, badges=1, map=MAPS['CERULEAN_CITY'], party=(mon(level=20, hp=60, max_hp=60, attack=40, defense=40, special=55),))) == 'cascade'


def test_directed_edges_observation_and_restore():
    nav = Navigator()
    nav.use_world = False
    a, b = (1, 3, 4), (2, 8, 9)
    nav.issued(a, 'up', 0)
    nav.observe(b, 30)
    assert list(nav.neighbors(a, 30)) == [('up', b)]
    assert list(nav.neighbors(b, 30)) == []
    assert nav.route(a, [b], 30) == 'up'
    saved = json.loads(json.dumps(nav.state_dict()))
    loaded = Navigator()
    loaded.use_world = False
    loaded.load_state_dict(saved)
    assert loaded.route(a, [b], 0) == 'up'
    loaded.issued(b, 'left', 0)
    loaded.observe(b, 30, interrupted=True)
    assert not loaded.failures


def test_failed_movement_expires_and_movement_is_not_a_wall():
    nav = Navigator()
    nav.use_world = False
    p = (1, 0, 0)
    nav.issued(p, 'up', 0)
    nav.observe(p, 30, walking=True)
    assert not nav.failures
    nav.observe(p, 40)
    nav.issued(p, 'up', 50)
    nav.observe(p, 80)
    nav.issued(p, 'up', 90)
    nav.observe(p, 120)
    assert nav.blocked[(p, 'up')] > 120
    assert nav.blocked[(p, 'up')] < 1000
    nav.restore()
    assert nav.attempt is None and not nav.blocked


PAD = (MAPS['SILPH_CO_5F'], 9, 15)
PAD_STEP = (PAD, 'down')


def pressed(nav, frame, after=PAD, interrupted=False):
    """Press down on a teleport pad at ``frame`` and see the player at ``after`` 20 frames later."""
    nav.observe(PAD, frame)
    nav.issued(PAD, 'down', frame)
    nav.observe(after, frame + 20, interrupted=interrupted)


@pytest.mark.parametrize('away', [
    pytest.param([(MAPS['SILPH_CO_5F'], 8, 15)], id='a step to the side'),
    pytest.param([(MAPS['SILPH_CO_9F'], 17, 15), (MAPS['SILPH_CO_9F'], 17, 16)], id='another floor'),
])
def test_leaving_the_tile_starts_the_count_of_dead_presses_over(away):
    nav = Navigator()
    pressed(nav, 0)
    pressed(nav, 20)
    assert nav.failures == {PAD_STEP: 2}
    for n, pos in enumerate(away):
        nav.observe(pos, 60 + 20 * n)
    pressed(nav, 9000)
    pressed(nav, 9020)
    assert not nav.blocked
    assert nav.failures == {PAD_STEP: 2}


@pytest.mark.parametrize('between', [
    pytest.param(None, id='a wall or a person in the way'),
    pytest.param(100, id='a battle on the same tile between them'),
])
def test_the_third_dead_press_in_a_row_blocks_the_step(between):
    nav = Navigator()
    pressed(nav, 0)
    if between is not None:
        nav.observe(PAD, between, interrupted=True)
    pressed(nav, 200)
    # One landing on a teleport pad can swallow two presses.
    assert not nav.blocked
    pressed(nav, 220)
    assert nav.blocked == {PAD_STEP: 840}


def test_a_step_a_trainer_interrupts_still_shows_the_way_is_open():
    nav = Navigator()
    pressed(nav, 0)
    pressed(nav, 20, after=(MAPS['SILPH_CO_5F'], 9, 16), interrupted=True)
    # The step taken while held teaches no edge.
    assert not nav.edges
    assert not nav.failures
    pressed(nav, 9000)
    assert nav.failures == {PAD_STEP: 1}
    assert not nav.blocked


@pytest.mark.parametrize('after, opened', [
    pytest.param((MAPS['SILPH_CO_5F'], 9, 16), True, id='walked through'),
    pytest.param(PAD, False, id='not moved'),
    pytest.param((MAPS['SILPH_CO_5F'], 8, 15), False, id='moved another way'),
    pytest.param((MAPS['SILPH_CO_5F'], 9, 17), False, id='two tiles by a script'),
    pytest.param((MAPS['SILPH_CO_9F'], 9, 16), False, id='another map'),
])
def test_an_interrupted_step_opens_a_block_only_when_it_went_its_way(after, opened):
    nav = Navigator()
    nav.observe(PAD, 0)
    nav.blocked[PAD_STEP], nav.failures[PAD_STEP] = 600, 3
    pressed(nav, 20, after=after, interrupted=True)
    assert nav.attempt is None
    assert nav.blocked == ({} if opened else {PAD_STEP: 600})
    # The count is of tries in a row, so it stays only while the player does.
    assert nav.failures == ({PAD_STEP: 3} if after == PAD else {})


def test_route_from_bedroom_through_doors_to_oak_and_mart():
    nav = Navigator()
    home = (MAPS['REDS_HOUSE_2F'], 3, 6)
    oak = (MAPS['PALLET_TOWN'], 10, 1)
    assert nav.route(home, [oak], 0) in ('up', 'right', 'left', 'down')
    assert len({p[0] for _, _, p in nav.path}) >= 3
    assert nav.route(oak, [(MAPS['VIRIDIAN_MART'], 2, 5)], 0) is not None
    assert any(a[0] != b[0] for a, _, b in nav.path)


def test_visible_menu_states_and_one_action_per_decision():
    s = snap(in_battle=1, party=(mon(),))
    mem = menu({14: '          FIGHT PKMN', 16: '          ITEM  RUN'}, (9, 14))
    assert Screen(mem).kind(s) == 'battle'
    # The strategic controller never emits a blind sequence of menu commands.
    pol = StrategicPolicy(1)
    actions = pol.step(PolicyContext(s, 0, mem))
    assert len(actions) == 1
    pol.intent = Decision('switch', 1)
    pol.on_restore()
    assert pol.intent is None
    mem = menu({13: '      TACKLE', 14: '      GROWL'}, (5, 13), 1, (5, 12))
    assert Screen(mem).kind(s) == 'moves'
    mem = menu({8: '      TACKLE', 14: 'Which move to forget'}, (5, 8), 0, (5, 8))
    assert Screen(mem).kind(s) == 'learn_move'
    mem = menu({0: '   BULBASAUR', 14: 'Choose a MON.'}, (0, 0), 0, (0, 0))
    assert Screen(mem).kind(s) == 'party'


def test_healing_prompt_and_shop_transition_do_not_cancel():
    s = snap(party=(mon(hp=8),), playtime=(0, 10, 0))
    mem = menu({8: '             HEAL', 10: '             CANCEL'}, (12, 8), 0, (12, 8))
    scr = Screen(mem)
    pol = StrategicPolicy(1)
    assert scr.kind(s) == 'heal'
    assert pol._dispatch(s, scr, 'heal', mem)[0].button == 'a'
    mem = fake_mem({1: '  BUY', 3: '  SELL', 5: '  QUIT', 14: 'May I help you?'})
    # The greeting and shop menu overlap before the cursor becomes active.
    assert pol._dispatch(s, Screen(mem), 'dialogue', mem)[0].button == 'a'


def test_reading_menus_close_with_b_under_a_collection_goal():
    # The link cable help in the Celadon Mansion Roof House and the Viridian school blackboard. A
    # reads a page and returns to the same menu, so a collection goal that pressed A on dialogue
    # never left it.
    s = snap(map=MAPS['CELADON_MANSION_ROOF_HOUSE'], x=3, y=1, textbox=True)
    link = menu({2: '  HOW TO LINK', 4: '  COLOSSEUM', 6: '  TRADE CENTER', 8: '  STOP READING',
                 14: 'the right in any'}, (1, 2), top=(1, 2))
    board = menu({2: '  SLP   BRN', 4: '  PSN   FRZ', 6: '  PAR   QUIT'}, (1, 2), top=(1, 2))
    for mem in (link, board):
        scr = Screen(mem)
        assert scr.kind(s) == 'reading'
        for key in ('collect_plan', 'collect_train'):
            pol = StrategicPolicy(1)
            pol.goal = Goal(key, 'Plan the next adventure project', 'Choose an objective')
            assert pol._dispatch(s, scr, scr.kind(s), mem)[0].button == 'b'
    # The mart menu also ends in QUIT and stays a shop.
    assert Screen(menu({1: '  BUY', 3: '  SELL', 5: '  QUIT'}, (1, 1), top=(1, 1))).kind(s) == 'shop'


def test_map_transition_does_not_record_mismatched_coordinates():
    pol = StrategicPolicy(1)
    mem = fake_mem({})
    s = snap(map=MAPS['VIRIDIAN_FOREST_NORTH_GATE'], x=3, y=43, frame=100)
    action = pol.step(PolicyContext(s, 0, mem))[0]
    assert action.button is None
    assert not pol.nav.visits and not pol.nav.edges


def test_faint_dialogue_at_map_edge_does_not_deadlock_transition():
    pol = StrategicPolicy(1)
    mem = fake_mem({14: 'FROGDEBT', 16: 'fainted!'})
    state = snap(map=MAPS['ROUTE_15'], x=255, y=9, frame=100, textbox=True,
                 party=(mon(hp=0), mon()), playtime=(10, 0, 0))
    # Still allow the usual brief settling period after a map change.
    assert pol.step(PolicyContext(state, 0, mem))[0].button is None
    state = replace(state, frame=160)
    action = pol.step(PolicyContext(state, 0, mem))[0]
    assert action.button == 'b'
    assert pol.mode == 'dialogue'
    assert not pol.nav.visits and not pol.nav.edges
    # Without text, an out-of-bounds transition must still receive no movement input.
    state = replace(state, frame=190, textbox=False)
    assert pol.step(PolicyContext(state, 0, fake_mem({})))[0].button is None
    assert not pol.nav.visits and not pol.nav.edges


def test_snapshot_reads_moves_stats_and_flags():
    mem = bytearray(65536)
    mem[W_PARTY_COUNT] = 1
    b = W_PARTY_MONS
    mem[b] = mem[W_PARTY_SPECIES] = 0x99
    mem[b + 4] = 8
    mem[b + 5:b + 7] = bytes((22, 3))
    mem[b + 8:b + 12] = bytes((33, 22, 45, 0))
    mem[b + 29:b + 33] = bytes((0xC4, 9, 40, 0))
    mem[b + 36:b + 44] = bytes((0, 20, 0, 30, 0, 40, 0, 50))
    mem[W_EVENT_FLAGS:W_EVENT_FLAGS + 320] = flags('EVENT_GOT_POKEDEX')
    s = read_snapshot(mem, 0)
    p = s.party[0]
    assert p.pp == (4, 9, 40, 0)
    assert (p.attack, p.defense, p.speed, p.special) == (20, 30, 40, 50)
    assert milestones(s)['pokedex']


def test_metrics_count_transitions_and_first_completion_only():
    m = Metrics()
    m.observe(snap(), 10)
    m.observe(snap(), 20)
    dead = snap(party=(mon(hp=0),))
    m.observe(dead, 30)
    m.observe(dead, 40)
    m.observe(dead, 60)
    assert m.blackouts == 1 and m.milestones['starter'] == 10
    m.observe(snap(), 70)
    m.observe(dead, 80)
    m.observe(dead, 110)
    assert m.blackouts == 2
    results = [dict(scenario='boot', policy='strategic', blackouts=0, recovery_reloads=0, milestones={'boulder': 100}),
               dict(scenario='boot', policy='strategic', blackouts=1, recovery_reloads=0, milestones={})]
    summary = aggregate(results)[0]
    assert summary['milestones']['boulder'] == {'completion_rate': 0.5, 'mean_frames_on_success': 100}
    failed = aggregate([dict(scenario='boot', policy='old', target='boulder', blackouts=0,
                             recovery_reloads=0, milestones={})])[0]
    assert failed['milestones']['boulder'] == {'completion_rate': 0, 'mean_frames_on_success': None}


def test_weak_partners_pp_does_not_hide_an_exhausted_lead():
    lead = mon(level=40, pp=(0, 0, 40, 0))
    reserve = mon(level=5)
    assert needs_healing((lead, reserve))

def test_strength_is_only_used_when_a_boulder_push_is_actually_planned():
    # Victory Road's floors are linked by ladders, so a boulder in another section cannot be
    # reached on foot. Reaching for Strength before planning meant every step reopened the menu.
    from unittest.mock import patch
    from pokesim.runtime.policy import PolicyContext
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.strategy_data import MAPS
    from shortcut_fakes import Recorder
    from test_events import snap

    memory = bytearray(65536)
    s = snap(map=MAPS['VICTORY_ROAD_2F'], x=29, y=7, frame=100,
             party=(mon(species=0x6E, level=40, hp=100, max_hp=100, moves=(70, 0, 0, 0), pp=(15, 0, 0, 0)),),
             event_flags=flags('EVENT_GOT_POKEDEX'))
    p = StrategicPolicy(7)
    recorder = Recorder.on(p)
    p.observed_map = s.map

    # No push available: the run must not use Strength.
    with patch.object(type(p.boulders), 'route', return_value=None):
        p.step(PolicyContext(s, 0, memory))
    assert not recorder.started

    # A push is available: Strength is activated so the boulder can be moved.
    with patch.object(type(p.boulders), 'route', return_value='left'):
        p.step(PolicyContext(s, 0, memory))
    assert recorder.last.kind == 'use_field_move' and recorder.last.move == 'STRENGTH'
    assert p.mode == 'shortcut: use_field_move'


def test_victory_road_climbs_only_after_this_floor_is_done():
    # The ascent used to fire on every visit to 2F, replacing whatever the run came for with
    # "climb to 3F" — unroutable from the entrance pocket, so it shuttled out and back instead.
    from pokesim.policies.strategic import ready_to_climb
    from test_events import snap

    fresh = snap(event_flags=flags('EVENT_GOT_POKEDEX'))
    assert not ready_to_climb(fresh), 'do this floor first, and leave other objectives alone'

    lower_done = snap(event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH1'))
    assert ready_to_climb(lower_done), 'climb once this floor is satisfied'

    all_done = snap(event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH1',
                                      'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2'))
    assert not ready_to_climb(all_done), 'nothing left to do upstairs'


def test_victory_road_does_not_ride_the_ladder_between_floors():
    # 2F sends the run up to 3F whenever 3F's switch is unset; if 3F sent it straight back down on
    # the same condition the two goals mirror each other and the run never leaves Victory Road.
    from pokesim.policies.strategic import ready_to_drop
    from test_events import snap

    neither = snap(event_flags=flags('EVENT_GOT_POKEDEX'))
    assert not ready_to_drop(neither), 'must not descend before this floor is done'

    upper_done = snap(event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2'))
    assert ready_to_drop(upper_done), 'descend once the upper switch is satisfied'

    both_done = snap(event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2',
                                       'EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH2'))
    assert not ready_to_drop(both_done), 'nothing left to do downstairs'


def test_returning_from_plateau_clears_the_east_corridor_boulder():
    from pokesim.policies.puzzles import BoulderPlanner
    from pokesim.strategy_data import WORLD
    s = snap(map=MAPS['VICTORY_ROAD_3F'], x=27, y=15,
             party=(mon(moves=(70, 0, 0, 0)),))
    nav = Navigator()
    nav.update_story(s)
    nav.live_map = s.map
    nav.live_positions = [(o[0], o[1]) for o in WORLD[s.map]['objects']]
    planner = BoulderPlanner()
    assert planner.route(s, nav, ('BOULDER1', (3, 5))) is None
    assert planner.route(s, nav, ('BOULDER3', (22, 10))) is not None
    assert planner.path[-1][0][2:] == (23, 10)
    assert planner.path[-1][1] == 'left'


def test_returning_through_victory_road_can_solve_the_second_switch_first():
    from pokesim.policies.puzzles import BoulderPlanner
    from pokesim.strategy_data import WORLD
    s = snap(map=MAPS['VICTORY_ROAD_2F'], x=22, y=16,
             party=(mon(moves=(70, 0, 0, 0)),),
             event_flags=flags('EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2'))
    nav = Navigator()
    nav.update_story(s)
    nav.live_map = s.map
    nav.live_positions = [(o[0], o[1]) for o in WORLD[s.map]['objects']]
    planner = BoulderPlanner()
    assert planner.route(s, nav, ('BOULDER1', (1, 16))) is None
    # Any boulder may take any switch, so the dropped one goes on the switch it can reach.
    assert planner.switch_push(s, nav)[0] == ('BOULDER3', (9, 16))
    assert planner.path[-1][0][2:] == (10, 16)
    assert planner.path[-1][1] == 'left'


def test_boulder_search_reads_each_square_once_per_plan():
    from collections import Counter
    from pokesim.policies.puzzles import BoulderPlanner
    from pokesim.strategy_data import WORLD
    s = snap(map=MAPS['VICTORY_ROAD_2F'], x=22, y=16,
             party=(mon(moves=(70, 0, 0, 0)),),
             event_flags=flags('EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2'))
    nav = Navigator()
    nav.update_story(s)
    nav.live_map = s.map
    nav.live_positions = [(o[0], o[1]) for o in WORLD[s.map]['objects']]
    reads = Counter()
    active_tile = nav.active_tile
    def counted(world, x, y):
        reads[x, y] += 1
        return active_tile(world, x, y)
    nav.active_tile = counted
    planner = BoulderPlanner()
    assert planner.route(s, nav, ('BOULDER3', (9, 16))) is not None
    assert planner.path[-1][0][2:] == (10, 16)
    assert reads and max(reads.values()) == 1


def test_boulder_search_that_failed_is_not_repeated_until_its_inputs_change():
    from dataclasses import replace
    from pokesim.policies.puzzles import BoulderPlanner
    from pokesim.strategy_data import WORLD
    s = snap(map=MAPS['VICTORY_ROAD_3F'], x=27, y=15, party=(mon(moves=(70, 0, 0, 0)),))
    nav = Navigator()
    nav.update_story(s)
    nav.live_map = s.map
    nav.live_positions = [(o[0], o[1]) for o in WORLD[s.map]['objects']]
    reads = []
    active_tile = nav.active_tile
    def counted(world, x, y):
        reads.append((x, y))
        return active_tile(world, x, y)
    nav.active_tile = counted
    planner = BoulderPlanner()
    task = ('BOULDER1', (3, 5))
    assert planner.route(s, nav, task) is None and reads
    # Another square of the area the search walked fails the same way without a search.
    moved = next(replace(s, x=x, y=y) for x, y in sorted(set(reads)) if (x, y) != (27, 15)
                 and planner.failed[(s.map, task)][1] and (x, y) in planner.failed[(s.map, task)][1])
    reads.clear()
    assert planner.route(moved, nav, task) is None and not reads
    # A changed tile searches again and still agrees with a fresh planner.
    nav.tile_overrides[(s.map, 0, 0)] = 0
    assert planner.route(moved, nav, task) == BoulderPlanner().route(moved, nav, task)
    assert reads


def test_boulder_searches_after_each_push_reuse_walks_and_match_a_fresh_planner():
    from pokesim.policies.puzzles import BoulderPlanner
    from pokesim.strategy_data import WORLD
    s = snap(map=MAPS['VICTORY_ROAD_2F'], x=22, y=16,
             party=(mon(moves=(70, 0, 0, 0)),),
             event_flags=flags('EVENT_VICTORY_ROAD_3_BOULDER_ON_SWITCH2'))
    nav = Navigator()
    nav.update_story(s)
    nav.live_map = s.map
    nav.live_positions = [(o[0], o[1]) for o in WORLD[s.map]['objects']]
    task = ('BOULDER3', (9, 16))
    index = next(i for i, obj in enumerate(WORLD[s.map]['objects']) if obj[4].endswith(task[0]))
    planner = BoulderPlanner()
    assert planner.route(s, nav, task) is not None
    plan = list(planner.path)
    walked = len(planner._walks)
    # The cartridge moves the boulder before the player, so a push leaves a state the plan never
    # named and the next step searches again. Every such search agrees with a fresh planner.
    for (x, y, rx, ry), _ in plan[1::3]:
        nav.live_positions[index] = (rx, ry)
        here = snap(map=s.map, x=x, y=y, party=s.party, event_flags=s.event_flags)
        planner.path.clear()
        fresh = BoulderPlanner()
        assert planner.route(here, nav, task) == fresh.route(here, nav, task)
        assert list(planner.path) == list(fresh.path)
    assert len(planner._walks) < walked * len(plan[1::3])


def test_learn_prompt_runs_the_core_shortcut_and_falls_back_to_the_menu():
    from shortcut_fakes import PRESS, Recorder
    s = snap(in_battle=1, party=(mon(moves=(33, 22, 45, 15)),))
    mem = menu({8: '      TACKLE', 14: 'Which move to forget'}, (5, 8), 0, (5, 8))
    pol = StrategicPolicy(1)
    recorder = Recorder.on(pol)
    actions = pol._dispatch(s, Screen(mem), 'learn_move', mem)
    assert actions[0] == PRESS and recorder.last.kind == 'learn_move'
    assert recorder.last.forget == 'keep' or 0 <= recorder.last.forget < 3
    pol = StrategicPolicy(1)
    Recorder.on(pol, refuse={'learn_move'})
    assert pol._dispatch(s, Screen(mem), 'learn_move', mem)[0].button in ('a', 'b', 'up', 'down')


def test_the_recovery_walk_never_reads_the_sign_it_faces():
    # A Fuchsia pen sign opens a Pokédex page. The recovery walk's random A read it again each time the walk stood
    # facing it, and reading a sign never clears the way. A person can still be talked to.
    import random
    from pokecore.gen1 import W_FACING
    from pokesim.policies.navigation import DIRS, FACING

    class Low(random.Random):
        def random(self):
            return 0.0

    fuchsia = MAPS['FUCHSIA_CITY']
    x, y, _ = next(b for b in WORLD[fuchsia]['backgrounds'] if 'SIGN' in b[2])
    for direction, (dx, dy) in DIRS.items():
        pol = StrategicPolicy(1)
        pol.rng, pol.mem = Low(1), bytearray(0x10000)
        pol.mem[W_FACING] = FACING[direction]
        assert pol._recovery_step(snap(map=fuchsia, x=x - dx, y=y - dy))[0].button != 'a'
        pol.mem[W_FACING] = FACING[{'up': 'down', 'down': 'up', 'left': 'right', 'right': 'left'}[direction]]
        assert pol._recovery_step(snap(map=fuchsia, x=x - dx, y=y - dy))[0].button == 'a'
