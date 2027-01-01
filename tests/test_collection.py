from dataclasses import replace
import logging
import random
from types import SimpleNamespace

import pytest
from pokecore.gen1_battle_power import Battler

from pokesim.policies import kinds
from pokesim.policies.collection import COINS_PRICE, Collection, DATA, EVOS, can_wake, dex, kind_frames, project_budget
from pokesim.planning.goals import GoalRun
from pokesim.planning import cost
from pokesim.planning.cost import FRAMES_PER_TILE
from pokesim.policies.ledger import funds_needed
from pokesim.policies.battle import choose_battle, needs_healing
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.ram import read_snapshot, read_stored_pokemon, W_CURRENT_BOX, W_BOX_COUNT
from pokesim.strategy_data import MAPS, ITEMS, SPECIES
from pokesim.screen import Screen
from test_events import snap
from test_strategy import mon, flags, menu
from shortcut_fakes import PRESS, Recorder


def sid(d):
    return next(i for i,m in SPECIES.items() if m['dex']==d)


def state(**kw):
    base=dict(party=(mon(hp=100,max_hp=100,level=40),), owned=frozenset({1}),
              event_flags=flags('EVENT_GOT_POKEDEX'), items=((ITEMS['POKE_BALL'],10),))
    base.update(kw)
    return snap(**base)


def reloaded(c):
    """The save carries no stand-downs or spent frames. They sit in the supervisor's tables, which a reload keeps."""
    import json
    restored = Collection()
    restored.director.attach(c.director.progress)
    restored.load(json.loads(json.dumps(c.state_dict())))
    return restored


def test_data_is_version_specific_and_has_evolution_methods():
    red=DATA['versions']['red']
    blue=DATA['versions']['blue']
    assert str(sid(43)) in red and str(sid(43)) not in blue
    assert str(sid(69)) in blue and str(sid(69)) not in red
    assert EVOS[sid(10)][0]['requirement']==7
    assert EVOS[sid(64)][0]['method']=='trade'
    assert EVOS[sid(44)][0]['requirement']=='LEAF_STONE'
    assert any(r['method']=='fish' for r in red[str(sid(147))])


def test_missing_low_level_species_gets_balls_without_a_lethal_attack():
    me=mon(level=80,hp=200,max_hp=200,attack=200,special=200)
    enemy=mon(species=sid(16),level=2,hp=10,max_hp=10,moves=(33,),pp=(35,))
    s=state(party=(me,),in_battle=1)
    assert choose_battle(s,me,enemy,0,collect_missing=True).kind=='item'


def test_catcher_uses_non_damaging_status_and_preserves_legendary():
    me=mon(moves=(79,33,0,0),pp=(15,35,0,0),hp=200,max_hp=200)
    enemy=mon(species=sid(16),level=2,hp=10,max_hp=10,moves=(33,),pp=(35,))
    s=state(party=(me,),in_battle=1)
    decision=choose_battle(s,me,enemy,0,collect_missing=True)
    assert (decision.kind,decision.index)==('fight',0)
    enemy=replace(enemy,species=sid(144))
    s=replace(s,items=((ITEMS['MASTER_BALL'],1),))
    assert choose_battle(s,me,enemy,0,collect_missing=True).kind=='item'
    s=replace(s,boxed_pokemon=((sid(16),2),)*20,party=(me,)*6)
    assert choose_battle(s,me,enemy,0,collect_missing=True).kind!='item'


def test_low_level_catcher_is_not_switched_into_certain_damage():
    me=mon(level=80,hp=200,max_hp=200,defense=200,moves=(33,),pp=(35,))
    weak=mon(level=2,hp=10,max_hp=10,defense=3,moves=(79,),pp=(15,))
    enemy=mon(species=sid(16),level=40,hp=100,max_hp=100,attack=100,moves=(63,),pp=(5,))
    s=state(party=(me,weak),in_battle=1)
    assert choose_battle(s,me,enemy,0,collect_missing=True).kind!='switch'


def test_hunt_deadline_survives_restart_and_yields_to_story():
    c=Collection()
    c.project={'species':sid(16),'method':'grass','map':MAPS['ROUTE_1'],'key':'hunt'}
    c.remaining=50
    saved=c.state_dict()
    restored=Collection()
    restored.load(saved)
    restored.observe(state(frame=100))
    restored.observe(state(frame=160))
    assert restored.project is None
    assert restored.director.waiting('hunt', restored.clock)
    assert restored.idle_token is None


def test_capture_completes_project_and_records_progress():
    c=Collection()
    c.project={'species':sid(16),'method':'grass','map':MAPS['ROUTE_1'],'key':'hunt'}
    c.remaining=100
    c.observe(state(owned=frozenset({1,16})))
    assert c.project is None and c.history[-1]=='Completed: Pidgey'


def test_readiness_for_postgame_uses_saved_hall_of_fame_count():
    c=Collection()
    c.observe(state(hall_of_fame_count=1))
    assert c.completed_champion
    assert c.details()['phase']=='Pokédex expeditions'


def test_restricted_entries_are_not_counted_as_available():
    c=Collection()
    report=c.describe(state())
    entries={e['dex']:e for e in report['entries']}
    assert entries[151]['status']=='external'
    assert entries[65]['status']=='external'
    assert entries[4]['status']=='external'
    assert entries[69]['status']=='unavailable'
    assert entries[137]['status']=='available'


def test_legacy_style_uses_automatic_collection():
    restored = Collection()
    restored.load({'pace': 'focused', 'completed_champion': True})
    fresh = Collection()
    fresh.completed_champion = True
    s = state(map=MAPS['ROUTE_1'])
    nav = Navigator()
    nav.update_story(s)
    main = Goal('boulder', 'Brock', 'Earn a badge')
    expected = fresh.choose(s, nav, random.Random(3), main)
    assert expected is not None
    assert restored.choose(s, nav, random.Random(3), main) == expected
    assert restored.remaining == fresh.remaining
    assert 'pace' not in restored.state_dict()
    assert 'pace' not in restored.describe(s)


def test_legacy_style_preserves_active_project_and_progress():
    original = Collection()
    original.project = {'species': sid(16), 'method': 'grass',
                        'map': MAPS['ROUTE_1'], 'key': 'hunt'}
    original.remaining = 500
    original.cooldown = 120
    original.history = ['Completed: Caterpie']
    saved = original.state_dict()
    restored = Collection()
    restored.load({**saved, 'pace': 'focused'})
    assert restored.state_dict() == saved


def test_nonattacking_evolution_partner_does_not_cause_healing_loop():
    magikarp=mon(species=sid(129),moves=(150,),pp=(40,))
    fighter=mon()
    assert not needs_healing((magikarp,fighter))


def test_training_withdraws_a_boxed_partner_before_evolution():
    c=Collection()
    parent=sid(10)
    c.project={'method':'evolve','parent':parent,'species':sid(11),'box':2,'evolution':EVOS[parent][0],'key':'evo'}
    s=state(stored_pokemon=((2,parent,6,'MOSS'),))
    assert c.goal(s).key=='party_collection'
    s=replace(s,party=s.party+(mon(species=parent,level=6),))
    assert c.goal(s).key=='collect_train'


def test_collection_can_use_the_indigo_lobby_pc_for_withdrawals_and_gifts():
    c = Collection()
    s = state(map=MAPS['INDIGO_PLATEAU_LOBBY'], x=8, y=10)
    c.project = {'method': 'evolve', 'parent': sid(10), 'species': sid(11),
                 'box': 2, 'evolution': EVOS[sid(10)][0]}
    target = (s.map, 15, 8)
    nav = Navigator()
    nav.update_story(s)
    goal = c.goal(s)
    assert nav.route((s.map, s.x, s.y), goal.targets, s.frame) is not None
    assert nav.path[-1][2] == target
    c.project = {'method': 'gift', 'species': sid(133)}
    assert target in c.goal(replace(s, party=s.party * 6)).targets


def test_stone_project_buys_then_uses_the_correct_stone():
    c=Collection()
    parent=sid(44)
    c.project={'method':'evolve','parent':parent,'species':sid(45),'box':None,'evolution':EVOS[parent][0],'key':'evo'}
    s=state(party=(mon(species=parent, level=60),))
    assert c.goal(s).key=='collect_stone'
    s=replace(s,items=s.items+((ITEMS['LEAF_STONE'],1),))
    assert c.goal(s).key=='collect_evolve'


def test_pc_deposits_before_switching_to_a_full_source_box():
    p=StrategicPolicy(1)
    recorder=Recorder.on(p)
    p.collection.project={'method':'evolve','parent':sid(10),'box':2}
    p.goal=Goal('party_collection','Withdraw','Evolution')
    s=state(party=(mon(),)*6,active_box=1,boxed_pokemon=())
    mem=menu({1:'  WITHDRAW',3:'  DEPOSIT',5:'  RELEASE',7:'  CHANGE BOX'},(1,1),top=(1,1))
    assert p._dispatch(s,Screen(mem),'pc',mem)[0]==PRESS
    assert p.pc.operation=='deposit' and recorder.last.kind=='deposit_pokemon'


def test_fossil_quest_walks_outside_while_lab_works():
    c=Collection()
    c.project={'method':'fossil','species':sid(138),'item':'HELIX_FOSSIL','fragment':'SCIENTIST1','map':MAPS['CINNABAR_LAB_FOSSIL_ROOM'],'key':'fossil'}
    s=state(party=(mon(),),event_flags=flags('EVENT_GOT_POKEDEX','EVENT_GAVE_FOSSIL_TO_LAB','EVENT_LAB_STILL_REVIVING_FOSSIL'))
    assert c.goal(s).key=='collect_fossil_walk'


def test_coin_project_stages_and_cash_reserve():
    c=Collection()
    c.project={'method':'prize','species':sid(137),'key':'prize'}
    assert c.goal(state()).key=='collect_coins'
    # The man in the diner's top left corner gives the case. The Fisher by the counter only talks.
    case=c.goal(state())
    assert case.approaches==((MAPS['CELADON_DINER'],1,1,'left'),) and case.interact
    s=state(items=((ITEMS['COIN_CASE'],1),),money=20000,coins=9999)
    assert c.goal(s).key=='collect_prize'
    c.remaining=100
    assert c.goal(replace(s,coins=0,money=9000)) is None
    assert c.remaining==0


def test_coin_purchase_never_takes_the_purse_under_the_rematch_floor():
    c=Collection()
    c.project={'method':'prize','species':sid(137),'key':'prize'}
    s=state(items=((ITEMS['COIN_CASE'],1),),coins=0)
    floor=funds_needed(s)
    assert floor > 10000
    assert c.goal(replace(s,money=floor+COINS_PRICE)).key=='collect_coins'
    c.remaining=100
    assert c.goal(replace(s,money=floor+COINS_PRICE-1)) is None
    assert c.remaining==0


def coin_visit(money, stop=None):
    """A prize visit at the coin counter, 50 coins for 1,000 a read, until the goal or ``stop`` ends it. Returns
    the collection and its last read."""
    c = Collection()
    c.project = {'method': 'prize', 'species': sid(137), 'map': MAPS['GAME_CORNER_PRIZE_ROOM'], 'key': 'prize'}
    c.remaining = 100000
    s = state(items=((ITEMS['COIN_CASE'], 1),), coins=0, money=money, map=MAPS['GAME_CORNER'], frame=0)
    c.observe(s)
    while c.goal(s) is not None and not (stop and stop(s)):
        s = replace(s, coins=s.coins + 50, money=s.money - COINS_PRICE, frame=s.frame + 120)
        c.observe(s)
    return c, s


@pytest.mark.parametrize('end', ['floor', 'abandon'])
def test_a_coin_visit_that_bought_coins_is_progress_and_does_not_stand_down(end):
    # The coins a visit buys are its gain. A visit that stops on the rematch floor after buying comes back at its
    # offer line, a purse of 20,000.
    c, s = coin_visit(20000, stop=(lambda s: s.coins == 100) if end == 'abandon' else None)
    if end == 'floor':
        assert s.money - COINS_PRICE < funds_needed(s) <= s.money and c.remaining == 0
        c.observe(replace(s, frame=s.frame + 120))
    else:
        c.abandon('No encounter, training gain, or new route in two minutes')
    assert c.project is None and s.coins > 0
    outcome = c.director.outcomes[-1]
    assert outcome['key'] == 'prize' and outcome['status'] == 'advanced'
    assert outcome['gains']['coins'] == s.coins
    assert 'prize' not in c.director.monitor.stood_down()
    assert not c.director.waiting('prize', c.clock)


def test_a_coin_visit_whose_first_buy_is_under_the_floor_stands_down(monkeypatch):
    # The first buy would already take the purse under the rematch floor.
    import pokesim.policies.ledger as ledger
    monkeypatch.setattr(ledger, 'funds_needed', lambda s: 19500)
    c, s = coin_visit(20000)
    assert s.coins == 0 and c.remaining == 0
    c.observe(replace(s, frame=s.frame + 120))
    assert c.project is None
    outcome = c.director.outcomes[-1]
    assert outcome['key'] == 'prize' and outcome['status'] == 'deferred' and not outcome['gains']
    assert c.director.waiting('prize', c.clock)


@pytest.mark.parametrize('version,cost', [('red',9999),('blue',6500),('yellow',9999)])
def test_porygon_prize_cost_follows_the_cartridge(version,cost):
    c=Collection()
    c.version=version
    c.project={'method':'prize','species':sid(137),'key':'prize'}
    s=state(items=((ITEMS['COIN_CASE'],1),),money=20000,coins=6500)
    assert c.goal(s).key==('collect_prize' if cost==6500 else 'collect_coins')
    assert c.goal(replace(s,coins=cost)).key=='collect_prize'


def test_snapshot_reads_coin_and_completion_bytes():
    mem=bytearray(65536)
    mem[0xD5A2]=2
    mem[0xD5A4:0xD5A6]=bytes([0x65,0x00])
    s=read_snapshot(mem,0)
    assert s.coins==6500 and s.hall_of_fame_count==2


def test_storage_records_read_banked_species_levels_and_names():
    class Memory:
        def __getitem__(self,key):
            if key==W_CURRENT_BOX: return 0x80
            if key==W_BOX_COUNT: return 0
            if isinstance(key,tuple):
                bank,address=key
                if (bank,address)==(3,0xA000): return 1
                if (bank,address)==(3,0xA016): return sid(10)
                if (bank,address)==(3,0xA019): return 6
                if 0xA386 <= address < 0xA391: return 0x50
            return 0
    assert read_stored_pokemon(Memory())==((6,sid(10),6,''),)


@pytest.mark.parametrize('action,value', [
    ('adventure_pace', 'focused'), ('exploration', 0.12),
])
def test_api_rejects_removed_behavior_controls(tmp_path, action, value):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from fastapi import HTTPException
    from pokesim.web.app import create_app
    from pokesim.web.control_routes import Control
    emu = Mock()
    app = create_app(emu, SimpleNamespace(shots=tmp_path, get=lambda *args: None))
    endpoint = next(r.endpoint for r in app.routes if getattr(r, 'path', None) == '/api/control')
    with pytest.raises(HTTPException) as error:
        endpoint(Control(action=action, value=value))
    assert error.value.status_code == 400
    emu.command.assert_not_called()


def test_evolution_project_does_not_block_restocking_at_another_mart():
    p=StrategicPolicy(7)
    parent=sid(44)
    p.collection.project={'method':'evolve','parent':parent,'species':sid(45),'evolution':EVOS[parent][0]}
    p.goal=Goal('collect_stone','Buy a stone','Evolve')
    s=state(map=MAPS['LAVENDER_MART'],money=10000)
    assert p.shop.item_for(s,[ITEMS['SUPER_POTION']],p.goal.key,p.collection.project)==ITEMS['SUPER_POTION']
    s=replace(s,map=MAPS['CELADON_MART_4F'])
    assert p.shop.item_for(s,[ITEMS['LEAF_STONE']],p.goal.key,p.collection.project)==ITEMS['LEAF_STONE']


def test_stone_vendor_goal_is_reachable_from_the_shop_floor():
    c=Collection()
    parent=sid(44)
    c.project={'method':'evolve','parent':parent,'species':sid(45),'evolution':EVOS[parent][0]}
    s=state(map=MAPS['CELADON_MART_4F'],x=12,y=2,party=(mon(species=parent, level=60),))
    goal=c.goal(s)
    nav=Navigator()
    nav.update_story(s)
    assert nav.route((s.map,s.x,s.y),goal.targets,s.frame) is not None
    assert goal.facing=='down'


def test_evolution_training_leaves_gym_without_competing_lead_swaps():
    from unittest.mock import Mock
    p=StrategicPolicy(7)
    recorder=Recorder.on(p)
    parent=sid(17)
    p.collection.project={'method':'evolve','parent':parent,'species':sid(18),'evolution':EVOS[parent][0]}
    p.goal=Goal('collect_train','Train Pidgeotto','Evolution',((MAPS['ROUTE_1'],10,10),))
    p.collection.pick=Mock(return_value=(p.goal,None,None))
    p.readiness={'lead':1}
    p.detour.development_index=1
    p.detour.excursion=(Goal('train_partner','Train','Train',((MAPS['ROUTE_1'],10,10),)),None,'development')
    s=state(map=MAPS['VIRIDIAN_GYM'],x=3,y=1,
            party=(mon(species=parent,level=33),mon(species=sid(3),level=57)),
            items=((ITEMS['POKE_BALL'],10),(ITEMS['SUPER_POTION'],5)))
    p.nav.update_story(s)
    p.detour.chat=Mock(return_value=None)
    action=p._overworld(s,bytearray(65536))
    assert not recorder.started
    assert action[0].button in ('up','down','left','right')
    s=replace(s,party=s.party[::-1])
    assert p._overworld(s,bytearray(65536))[0]==PRESS
    assert recorder.last.kind=='reorder_party' and recorder.last.first==1


def test_grass_targets_use_the_tilesets_own_grass_tile():
    # Route 23 is PLATEAU, whose grass tile is 0x45. Its other walkable tiles never produce an encounter.
    from pokesim.policies.collection import tiles, GRASS_TILES
    from pokesim.strategy_data import WORLD

    route23 = MAPS['ROUTE_23']
    world = WORLD[route23]
    assert world['tileset'] == 'PLATEAU'
    targets = tiles({'map': route23, 'method': 'grass'})
    walkable = sum(1 for row in world['tiles'] for tile in row if tile in world['passable'])
    assert len(targets) == sum(1 for row in world['tiles'] for tile in row if tile == GRASS_TILES['PLATEAU'])
    assert 0 < len(targets) < walkable / 10
    assert all(world['tiles'][y][x] == 0x45 for _, x, y, _ in targets)

    # Generation I has encounters on every floor tile of a cave.
    assert all(WORLD[MAPS['ROUTE_1']]['tiles'][y][x] == 0x52
               for _, x, y, _ in tiles({'map': MAPS['ROUTE_1'], 'method': 'grass'}))
    cave = MAPS['VICTORY_ROAD_2F']
    assert WORLD[cave]['tileset'] not in GRASS_TILES
    assert len(tiles({'map': cave, 'method': 'grass'})) > 100


def test_reload_rewind_does_not_silence_the_planner():
    """An in-memory guard that outlives a reload would keep choose() from planning."""
    c=Collection()
    c.idle_token=('as if the last plan', 'found nothing')
    c.load(dict(c.state_dict(),elapsed=1_400_000))
    assert c.idle_token is None


def test_an_empty_plan_is_not_drawn_again_until_the_game_changes():
    from unittest.mock import Mock
    c = Collection()
    c.completed_champion = True
    nav = Navigator()
    nav.distance_lookup = Mock(return_value=lambda targets: 0 if targets else None)
    c.offers = Mock(return_value=([], {}, {}, {}))
    s = state(map=MAPS['ROUTE_1'], money=100000)
    c.observe(s)
    main = Goal('collect_plan', 'Plan', 'Plan')
    assert c.choose(s, nav, random.Random(1), main) is None
    assert c.choose(s, nav, random.Random(1), main) is None
    assert c.offers.call_count == 1
    # A new item in the bag can open a project.
    more = replace(s, items=s.items + ((ITEMS['OLD_ROD'], 1),))
    assert c.choose(more, nav, random.Random(1), main) is None
    assert c.offers.call_count == 2


def test_an_empty_plan_drawn_beside_a_blocked_move_is_drawn_again_when_the_block_ends():
    """The run stands in a dead end on Route 13 with the only way out blocked. Nothing in the game changes when
    the block ends."""
    from unittest.mock import Mock
    c = Collection()
    c.completed_champion = True
    nav = Navigator()
    nav.distance_lookup = Mock(return_value=lambda targets: 0 if targets else None)
    c.offers = Mock(return_value=([], {}, {}, {}))
    s = state(map=MAPS['ROUTE_13'], money=100000, frame=1000)
    c.observe(s)
    main = Goal('collect_plan', 'Plan', 'Plan')
    nav.blocked[((MAPS['ROUTE_13'], 27, 8), 'left')] = 4000
    nav.blocked[((MAPS['ROUTE_13'], 26, 8), 'left')] = 900
    at = lambda frame: c.choose(replace(s, frame=frame), nav, random.Random(1), main)
    assert at(1000) is None and at(3999) is None
    assert c.offers.call_count == 1
    assert at(4000) is None
    assert c.offers.call_count == 2
    # The last plan was drawn with no move blocked, and a new block only cuts routes.
    nav.blocked[((MAPS['ROUTE_13'], 27, 8), 'left')] = 5000
    assert at(4500) is None and at(6000) is None
    assert c.offers.call_count == 2


def test_moving_between_familiar_maps_cannot_extend_a_failed_expedition():
    c = Collection()
    c.project = {'method': 'grass', 'species': sid(132), 'key': 'ditto', 'request': 'h'}
    c.remaining = 36000
    for frame in range(0, 7500, 120):
        c.observe(state(frame=frame, map=MAPS['ROUTE_1'] if frame % 240 else MAPS['ROUTE_2'], x=frame % 20))
    assert c.project is None
    assert c.director.waiting('ditto', c.clock)
    assert 'No encounter' in c.history[-1]


HUNTS = {'grass': ('ROUTE_2', 132), 'surf': ('ROUTE_21', 72), 'fish': ('ROUTE_6', 60), 'safari': ('SAFARI_ZONE_CENTER', 111)}
MINUTES = 7200


def bots_hunt(method, **fields):
    """A hunt of the bot's own on a walk over maps it has seen, and the game at a tile where it can meet something."""
    from pokesim.policies.collection import tiles
    route, number = HUNTS[method]
    c = Collection()
    c.project = {'method': method, 'species': sid(number), 'key': 'hunted', 'map': MAPS[route], 'limit': 3600 * 60, **fields}
    c.project_maps = [MAPS['ROUTE_1'], MAPS[route]]
    spot = next(iter(tiles(c.project)))
    return c, dict(zip(('map', 'x', 'y'), spot))


def stay(c, frame, frames, **kw):
    """Observe ``c`` for ``frames`` at one place, until its project ends, and return the last frame."""
    observed = {name: kw.pop(name) for name in ('support', 'suspended') if name in kw}
    for frame in range(frame + 120, frame + frames + 1, 120):
        c.observe(state(frame=frame, **kw), **observed)
        if c.project is None:
            break
    return frame


@pytest.mark.parametrize('method', HUNTS)
def test_the_two_minutes_of_a_hunt_start_where_it_can_meet_something(method):
    c, spot = bots_hunt(method)
    frame = stay(c, 0, 2 * MINUTES, map=MAPS['ROUTE_1'])
    # On its own map it still walks to its spot. No tile lies outside the map.
    frame = stay(c, frame, 2 * MINUTES, **{**spot, 'x': 250})
    assert c.project is not None and c.idle_frames == 0
    frame = stay(c, frame, MINUTES - 240, **spot)
    assert c.project is not None
    # A step off the tile is no walk back.
    stay(c, frame, 480, **{**spot, 'x': 250})
    assert c.project is None and 'No encounter' in c.history[-1]


@pytest.mark.parametrize('away', [{'support': True}, {'suspended': True}, {'map': MAPS['ROUTE_1']}])
def test_the_walk_back_to_a_hunt_is_not_idle_time(away):
    c, spot = bots_hunt('grass')
    frame = stay(c, 0, 1200, **spot)
    idle = c.idle_frames
    frame = stay(c, frame, 240, **{**spot, **away})
    frame = stay(c, frame, 2 * MINUTES, **{**spot, 'x': 250})
    assert c.project is not None and c.idle_frames == idle
    stay(c, frame, MINUTES, **spot)
    assert c.project is None


def test_a_battle_on_its_map_starts_the_two_minutes_of_a_hunt_and_a_restart_keeps_them_running():
    c, spot = bots_hunt('fish')
    frame = stay(c, 0, 240, **{**spot, 'x': 250}, in_battle=1)
    c = reloaded(c)
    stay(c, frame, MINUTES + 240, **{**spot, 'x': 250})
    assert c.project is None


def test_a_persons_hunt_still_ends_after_two_minutes_of_walking():
    c, _ = bots_hunt('grass', request='h')
    stay(c, 0, MINUTES + 240, map=MAPS['ROUTE_1'])
    assert c.project is None


def support_trip(walk_back):
    """A person's grass hunt that walked to Route 2, searched there, left on a trip of 5000 frames over a familiar
    route, then walked back on it for ``walk_back`` frames."""
    c = Collection()
    c.project = {'method': 'grass', 'species': sid(132), 'key': 'ditto', 'request': 'h'}
    c.remaining = 36000
    frame = 0
    for route, frames, support in (('ROUTE_1', 1200, False), ('ROUTE_2', 1800, False), ('ROUTE_2', 120, True),
                                   ('ROUTE_1', 4880, True), ('ROUTE_1', walk_back, False)):
        for _ in range(frames // 120):
            frame += 120
            c.observe(state(frame=frame, map=MAPS[route], x=frame % 20), support=support)
    return c, frame


def test_support_trips_and_the_walk_back_are_not_idle_time():
    # Only the search itself spends the two minutes and the expedition budget, not a support trip. Reaching
    # Route 2 was the last progress. Its search spent 1680 frames, the whole hunt 2880.
    c, frame = support_trip(2000)
    assert c.project is not None
    assert c.director.monitor.spent('ditto') == 1680
    assert c.director.monitor.spent('budget:ditto') == 2880
    for _ in range(3000 // 120):
        frame += 120
        c.observe(state(frame=frame, map=MAPS['ROUTE_2'], x=frame % 20))
    assert c.project is not None
    assert c.director.monitor.spent('ditto') == 4680
    for _ in range(3000 // 120):
        frame += 120
        c.observe(state(frame=frame, map=MAPS['ROUTE_2'], x=frame % 20))
    assert c.project is None
    assert 'No encounter' in c.history[-1]


def test_a_walk_back_that_never_arrives_counts_again():
    c, _ = support_trip(7000)
    assert c.project is not None
    assert c.director.monitor.spent('ditto') == 1680
    c, _ = support_trip(14000)
    assert c.project is None


def walk(c, frame, *legs, **kw):
    """Observe ``c`` for each (route, frames, support) leg in 120-frame steps and return the last frame."""
    for route, frames, support in legs:
        for _ in range(frames // 120):
            frame += 120
            c.observe(state(frame=frame, map=MAPS[route], x=frame % 20, **kw), support=support)
    return frame


def test_a_walk_back_ends_on_the_hunt_map_when_the_trip_left_from_another():
    # The hunt first heals from Route 1, on its way in to Route 2, so its walk back must end on Route 2.
    c = Collection()
    c.project = {'method': 'grass', 'species': sid(132), 'key': 'ditto', 'map': MAPS['ROUTE_2']}
    walk(c, 0, ('ROUTE_1', 1200, False), ('ROUTE_1', 2400, True), ('ROUTE_2', 3000, False))
    assert 'support_trip' not in c.project
    # The first step has no frames before it, so Route 1 counts 1080.
    assert c.director.monitor.spent('budget:ditto') == 1080 + 3000


def test_two_long_trips_from_a_deep_cave_count_nothing():
    # Two long trips with no catch between them, both the hunt's own errands.
    c = Collection()
    c.project = {'method': 'grass', 'species': sid(132), 'key': 'ditto', 'map': MAPS['ROUTE_2']}
    walk(c, 0, ('ROUTE_2', 1200, False), ('ROUTE_1', 14520, True), ('ROUTE_3', 4320, False),
         ('ROUTE_2', 1200, False), ('ROUTE_1', 24360, True), ('ROUTE_3', 9600, False), ('ROUTE_2', 120, False))
    assert c.project is not None
    # The first step has no frames before it. Each arrival on the hunt's map counts.
    assert c.director.monitor.spent('budget:ditto') == 1080 + 1200 + 120


def test_a_trip_that_heals_again_and_again_away_from_the_hunt_is_cut():
    # A trip ends 36,000 frames after it started. A heal on the way back does not start it over, and no new trip
    # starts before the hunt is back on its map.
    c = Collection()
    c.project = {'method': 'grass', 'species': sid(132), 'key': 'ditto', 'map': MAPS['ROUTE_2']}
    frame = walk(c, 0, ('ROUTE_2', 120, False), *[('ROUTE_1', 2400, True), ('ROUTE_3', 2400, False)] * 8)
    assert c.project is not None
    # The trip started at frame 240, so from frame 36,240 to 38,520 its 20 steps count.
    assert c.director.monitor.spent('budget:ditto') == 2400
    frame = walk(c, frame, ('ROUTE_1', 1200, True), ('ROUTE_2', 120, False))
    assert c.director.monitor.spent('budget:ditto') == 2400 + 1200 + 120
    assert 'support_trip' not in c.project
    walk(c, frame, ('ROUTE_1', 1200, True))
    assert c.director.monitor.spent('budget:ditto') == 3720


def test_a_read_says_the_frames_it_charged_to_the_hunts_budget():
    # A frame a healthy hunt spends from its budget is no quiet (invariants.spare). A charge carries the hunt it
    # was charged to, that hunt's pace at the read and its record (invariants.allowance). The pace is one wild
    # battle of any species on the hunt's map, not one Ditto.
    c = Collection()
    c.project = {'method': 'grass', 'species': sid(132), 'key': 'ditto', 'map': MAPS['ROUTE_2']}
    project = c.project
    price = c.encounter_frames()
    assert price == cost.encounter_frames(c.wild, 'grass', MAPS['ROUTE_2'])
    charged, frame = [], 0
    for route, frames, kw in (('ROUTE_2', 240, {}), ('ROUTE_1', 240, {'support': True}), ('ROUTE_3', 240, {}),
                              ('ROUTE_2', 240, {}), ('ROUTE_2', 240, {'suspended': True})):
        for _ in range(frames // 120):
            frame += 120
            c.observe(state(frame=frame, map=MAPS[route], x=frame % 20), **kw)
            charged.append(c.charged)
    hunt = (120, 'ditto', price, project)
    assert charged == [None, hunt] + [None] * 4 + [hunt] * 2 + [None] * 2
    assert all(charge[3] is project for charge in charged if charge)
    c.remaining = 120
    frame += 120
    c.observe(state(frame=frame, map=MAPS['ROUTE_2'], x=frame % 20))
    assert c.project is None and c.charged == hunt and c.charged[3] is project
    frame += 120
    c.observe(state(frame=frame, map=MAPS['ROUTE_2'], x=frame % 20))
    assert c.charged is None


def test_a_hunt_logs_its_frames_by_why_when_its_budget_resets_or_it_ends(caplog):
    c = Collection()
    c.project = {'method': 'grass', 'species': sid(132), 'key': 'ditto', 'map': MAPS['ROUTE_2']}
    budget = round(project_budget(c.project))
    with caplog.at_level(logging.INFO, logger='pokesim.policies.collection'):
        # The first step has no frames before it, so the search counts 1080. The heal leaves from Route 1,
        # and the walk back crosses Route 3 to the hunt's own map.
        frame = walk(c, 0, ('ROUTE_2', 1200, False), ('ROUTE_1', 2400, True), ('ROUTE_3', 600, False),
                     ('ROUTE_2', 120, False))
        for _ in range(5):
            frame += 120
            c.observe(state(frame=frame, map=MAPS['ROUTE_2']), suspended=True)
        # A read 600 frames after the last counts 120 of them.
        frame = walk(c, frame + 480, ('ROUTE_2', 120, False))
        frame = walk(c, frame, ('ROUTE_2', 360, False), owned=frozenset({1, 2}))
        c.abandon('No encounter, training gain, or new route in two minutes')
    assert [r.getMessage() for r in caplog.records if r.getMessage().startswith('budget:')] == [
        f'budget:ditto reset by dex: budget {budget}, counted 1440, not counted 4080 '
        '(support 2400, walk 600, suspended 600, gap 480)',
        f'budget:ditto ended (No encounter, training gain, or new route in two minutes): budget {budget}, '
        'counted 240, not counted 0 (support 0, walk 0, suspended 0, gap 0)']


def test_a_lap_stands_down_after_three_times_its_price_and_its_walk():
    # A lap is priced at the median frames from one lap draw to the next less the median walk to the League.
    lap = {'method': 'rematch', 'key': 'rematch'}
    lap['expected_frames'] = 463 * FRAMES_PER_TILE + kind_frames({**lap, 'catch_goal': 1})
    assert project_budget(lap) == 193224


def test_training_gains_keep_an_expedition_alive_and_a_reload_keeps_the_idle_count():
    c = Collection()
    c.project = {'method': 'grass', 'species': sid(132), 'key': 'ditto', 'request': 'h'}
    c.remaining = 36000
    for frame in range(0, 9000, 120):
        c.observe(state(frame=frame, party=(mon(experience=frame // 3000),)))
    assert c.project is not None
    idle = c.idle_frames
    assert idle
    restored = reloaded(c)
    assert restored.idle_frames == idle
    assert restored.project_maps == c.project_maps


def test_stationary_recovery_abandons_project_without_losing_game_progress():
    p = StrategicPolicy(7)
    p.collection.project = {'method': 'grass', 'species': sid(132), 'key': 'ditto'}
    p.collection.clock = 10000
    p.recover_stall(state(frame=300))
    assert p.collection.project is None
    assert p.collection.director.waiting('ditto', p.collection.clock)
    assert p.collection.idle_token is None
    assert p.recoveries == 1


def test_repeated_flags_do_not_count_as_fresh_expedition_progress():
    c = Collection()
    c.project = {'method': 'grass', 'species': sid(132), 'key': 'ditto', 'request': 'h'}
    c.remaining = 36000
    for frame in range(0, 7800, 120):
        events = flags('EVENT_GOT_POKEDEX', 'EVENT_VICTORY_ROAD_2_BOULDER_ON_SWITCH1') if frame % 240 else flags('EVENT_GOT_POKEDEX')
        c.observe(state(frame=frame, event_flags=events, x=frame % 20))
    assert c.project is None
    assert c.director.waiting('ditto', c.clock)


def test_unreachable_evolution_and_trainer_candidates_are_not_selected():
    from unittest.mock import Mock
    c = Collection()
    c.completed_champion = True
    nav = Navigator()
    nav.distance_lookup = Mock(return_value=lambda targets: None)
    s = state(map=MAPS['VICTORY_ROAD_2F'], money=100000)
    c.observe(s)
    assert c.choose(s, nav, random.Random(2), Goal('collect_plan', 'Plan', 'Plan')) is None
    assert c.project is None


def test_old_exploration_preferences_do_not_change_restored_adventures():
    from copy import deepcopy
    original = StrategicPolicy(7)
    original.decisions = 123
    original.collection.project = {'species': sid(16), 'method': 'grass',
                                   'map': MAPS['ROUTE_1'], 'key': 'hunt'}
    original.collection.remaining = 500
    saved = original.state_dict()
    expected = StrategicPolicy(7)
    expected.load_state_dict(deepcopy(saved))
    restored = StrategicPolicy(7)
    restored.load_state_dict({**deepcopy(saved), 'exploration': 0.12})
    assert restored.state_dict() == expected.state_dict()
    assert restored.collection.project == original.collection.project
    assert restored.decisions == 123
    assert 'exploration' not in restored.state_dict()
    assert 'exploration' not in restored.details()


def test_training_destinations_share_tiles_without_changing_level_or_version_rules(monkeypatch):
    from pokesim.policies import collection
    world = {map_id: {'symbol': symbol, 'tileset': 'CAVERN', 'tiles': [[0, 1, 0]],
                     'passable': [0], 'warps': [[2, 0, 0, 0]]}
             for map_id, symbol in ((900, 'EASY'), (901, 'HARD'), (902, 'CERULEAN_CAVE_1F'))}
    sources = {'red': {'1': [{'method': 'grass', 'map': 900, 'level': 2},
                            {'method': 'grass', 'map': 901, 'level': 20},
                            {'method': 'grass', 'map': 902, 'level': 60}]},
               'blue': {'1': [{'method': 'grass', 'map': 901, 'level': 2}]}}
    monkeypatch.setattr(collection, 'WORLD', world)
    monkeypatch.setattr(collection, 'DATA', {'versions': sources})
    caches = (collection.training_targets, collection._training_map_targets, collection._training_tiles)
    for cache in caches:
        cache.cache_clear()
    try:
        low = collection.training_targets('red', 5)
        assert low == ((900, 0, 0),)
        assert collection.training_targets('red', 6) is low
        high = collection.training_targets('red', 23)
        assert high == ((901, 0, 0),)
        assert collection.training_targets('red', 100) is high
        assert collection.training_targets('blue', 5) is high
        combined = collection._training_map_targets((900, 901))
        assert combined == ((900, 0, 0), (901, 0, 0))
        assert combined[0] is low[0]
        assert combined[1] is high[0]
    finally:
        for cache in caches:
            cache.cache_clear()


def test_evolution_training_reuses_destinations_and_preserves_level_filters(monkeypatch):
    from pokesim.policies import collection
    world = {map_id: {'symbol': symbol, 'tileset': 'CAVERN', 'tiles': [[0, 1, 0]],
                     'passable': [0], 'warps': [[2, 0, 0, 0]]}
             for map_id, symbol in ((900, 'EASY'), (901, 'HARD'), (902, 'CERULEAN_CAVE_1F'))}
    sources = {'red': {'1': [{'method': 'grass', 'map': 900, 'level': 2},
                            {'method': 'grass', 'map': 901, 'level': 20},
                            {'method': 'grass', 'map': 902, 'level': 20},
                            {'method': 'surf', 'map': 900, 'level': 20}],
                       '2': [{'method': 'grass', 'map': 900, 'level': 2}]},
               'blue': {'1': [{'method': 'grass', 'map': 901, 'level': 2}]}}
    monkeypatch.setattr(collection, 'WORLD', world)
    monkeypatch.setattr(collection, 'DATA', {'versions': sources})
    caches = (collection.evolution_training_targets,
              collection._evolution_training_map_targets, collection._training_tiles)
    for cache in caches:
        cache.cache_clear()
    try:
        low = collection.evolution_training_targets('red', 5)
        assert low == ((900, 0, 0),)
        assert collection.evolution_training_targets('red', 6) is low
        assert collection.evolution_training_targets('blue', 5) == ((901, 0, 0),)
        assert collection.evolution_training_targets('red', 23) == ((901, 0, 0),)
        assert collection.evolution_training_targets('red', 100) == ()
        monkeypatch.setattr(collection, 'tiles', lambda source: pytest.fail('Repeated tile scan'))
        assert collection.evolution_training_targets('red', 5) is low
        assert collection.evolution_training_targets('red', 7) is low
    finally:
        for cache in caches:
            cache.cache_clear()


def snorlax_world(**kw):
    from pokesim.policies.collection import SNORLAX_SOURCE
    c = Collection()
    c.completed_champion = True
    c.returned_events = {'snorlax': {'dex': 143, 'room': MAPS['ROUTE_12'], 'item': None}}
    items = tuple((ITEMS[n], q) for n, q in (('POKE_BALL', 10), ('ULTRA_BALL', 10), ('POKE_FLUTE', 1),
                                             ('OLD_ROD', 1), ('GOOD_ROD', 1), ('SUPER_ROD', 1)))
    base = dict(map=MAPS['ROUTE_12'], x=10, y=70, hall_of_fame_count=1, items=items,
                owned=frozenset(range(1, 152)) - {143}, party=(mon(hp=200, max_hp=200, level=60),))
    base.update(kw)
    return c, state(**base), SNORLAX_SOURCE


def test_returning_snorlax_needs_the_league_and_the_flute():
    c, s, source = snorlax_world()
    assert c.available(s, source)
    assert not c.available(replace(s, items=tuple(i for i in s.items if i[0] != ITEMS['POKE_FLUTE'])), source)
    c.completed_champion = False
    assert not c.available(s, source)


def test_missing_returning_snorlax_is_a_new_pokedex_entry():
    from pokesim.policies.director import new_entry
    c, s, _ = snorlax_world()
    nav = Navigator()
    nav.update_story(s)
    c.clock = 10000
    goal = c.choose(s, nav, random.Random(1), Goal('collect_plan', 'Plan', 'Plan'))
    assert goal.key == 'collect_static' and c.project['event_return'] == 'snorlax'
    assert new_entry(c.project)
    # The flute tiles beside Snorlax.
    assert set(goal.targets) == {(MAPS['ROUTE_12'], 10, 63), (MAPS['ROUTE_12'], 11, 62),
                                 (MAPS['ROUTE_12'], 10, 61), (MAPS['ROUTE_12'], 9, 62)}


@pytest.mark.parametrize('beaten, offered', [((), True), (('EVENT_BEAT_ROUTE16_SNORLAX',), False)])
def test_the_snorlax_the_story_walked_around_is_woken_once_though_one_is_owned(beaten, offered):
    c, s, _ = snorlax_world(map=MAPS['ROUTE_16'], x=30, y=10, owned=frozenset(range(1, 152)),
                            event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_BEAT_ROUTE12_SNORLAX', *beaten))
    c.returned_events = {}
    nav = Navigator()
    nav.update_story(s)
    c.clock = 10000
    found = [project for project in c.offers(s, nav, random.Random(1))[1].values() if project.get('fragment') == 'SNORLAX']
    assert [(project['map'], project['repeat']) for project in found] == [(MAPS['ROUTE_16'], True)] * offered


def test_snorlax_battle_without_a_catch_ends_the_project():
    c, s, _ = snorlax_world()
    nav = Navigator()
    nav.update_story(s)
    c.clock = 10000
    c.choose(s, nav, random.Random(1), Goal('collect_plan', 'Plan', 'Plan'))
    c.observe(replace(s, event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_BEAT_ROUTE12_SNORLAX')))
    assert c.project is None
    assert c.history[-1].endswith('Snorlax battle ended without a catch')


@pytest.mark.parametrize('money, balls, offered', [(100, 14, False), (100, 15, True), (90000, 5, True)])
def test_snorlax_waits_for_fifteen_balls_or_the_money_for_them(money, balls, offered):
    c, s, _ = snorlax_world(money=money, items=((ITEMS['POKE_FLUTE'], 1), (ITEMS['POKE_BALL'], balls)))
    nav = Navigator()
    nav.update_story(s)
    c.clock = 10000
    found = c.offers(s, nav, random.Random(1))[1].values()
    assert any(project.get('fragment') == 'SNORLAX' for project in found) is offered


@pytest.mark.parametrize('changes', [dict(items=((ITEMS['POKE_FLUTE'], 1), (ITEMS['POKE_BALL'], 14))),
                                     dict(party=(mon(hp=200, max_hp=200, level=60),) * 6, boxed_pokemon=((16, 5, ''),) * 20)])
def test_the_flute_waits_for_balls_and_room_at_snorlax(monkeypatch, changes):
    c, s, source = snorlax_world(x=10, y=63)
    policy, used = StrategicPolicy(1), []
    policy.nav.update_story(s)
    monkeypatch.setattr(policy, '_use_item', lambda s, item, *args, **kw: used.append(item))
    project = dict(source, species=sid(143), key='snorlax')
    goal = c.goal(s, project)
    policy.collection.project = GoalRun.start(dict(project), kinds.rules('static'))
    s = replace(s, **changes)
    assert not can_wake(s)
    policy._arrived(s, bytearray(65536), goal, project, (s.map, s.x, s.y))
    assert used == [] and policy.collection.project is None


def test_a_woken_snorlax_gets_every_ball_though_a_better_one_is_held(monkeypatch):
    """The PC keeps no worse second copy, so the bot knocked out the only one the game has."""
    _, s, source = snorlax_world(map=MAPS['ROUTE_16'], owned=frozenset(range(1, 152)), in_battle=1,
                                 enemy_species=sid(143), enemy_level=30)
    policy = StrategicPolicy(1)
    refused = SimpleNamespace(keep=False, reason='worse', rarity=None)
    monkeypatch.setattr('pokesim.policies.collection.catch_worth', lambda *args, **kw: refused)
    project = dict(source, map=MAPS['ROUTE_16'], species=sid(143), repeat=True, key='snorlax')
    policy.collection.project = GoalRun.start(project, kinds.rules('static'))
    ask = lambda species, m: policy.collection.repeat_target(species, m, s, (1,) * 5)
    assert ask(sid(143), MAPS['ROUTE_16']) == sid(143)
    assert ask(sid(143), MAPS['CERULEAN_CAVE_1F']) is None
    strong = dict(moves=(53,), pp=(15,), attack=250, defense=250, speed=250, special=250)
    me, foe = Battler(sid(6), 300, 300, 90, **strong), Battler(sid(143), 140, 140, 30, moves=(33,), pp=(35,))
    woken = lambda attempts: choose_battle(s, me, foe, 0, collect_missing=True, repeat_species=sid(143),
                                           catch_attempts=attempts, prized=policy.collection.woke(foe.species, s.map))
    assert woken(0).kind == woken(12).kind == 'item'


@pytest.mark.parametrize('balls, woken', [((), False), ((('MASTER_BALL', 1),), False), ((('POKE_BALL', 14),), False),
                                          ((('MASTER_BALL', 1), ('POKE_BALL', 15)), True)])
def test_the_flute_wakes_snorlax_only_with_the_balls_the_battle_throws_at_it(monkeypatch, balls, woken):
    # The battle keeps the Master Ball for a legendary, and a Snorlax beaten is gone until a return.
    _, s, source = snorlax_world(x=10, y=63, money=100, items=tuple(
        (ITEMS[name], qty) for name, qty in (('POKE_FLUTE', 1), ('POTION', 3), ('OLD_ROD', 1), ('GOOD_ROD', 1),
                                             ('SUPER_ROD', 1), *balls)))
    policy = StrategicPolicy(1)
    policy.goal = Goal('collect_plan', 'Plan', 'Plan')
    policy.nav.update_story(s)
    policy.collection.completed_champion = True
    policy.collection.returned_events = {'snorlax': {'dex': 143, 'room': MAPS['ROUTE_12'], 'item': None}}
    monkeypatch.setattr(policy.collection, 'sources', lambda: {sid(143): [source]})
    used, use = [], policy._use_item
    monkeypatch.setattr(policy, '_use_item', lambda s, item, *args, **kw: used.append(item) or use(s, item, *args, **kw))
    policy._overworld(s, bytearray(65536))
    assert (ITEMS['POKE_FLUTE'] in used) is woken
    assert (policy.goal.key == 'collect_static') is woken


def test_the_flute_stays_in_the_bag_once_snorlax_left(monkeypatch):
    # Each use runs a shortcut, and no project is judged while one runs.
    c, s, source = snorlax_world(x=10, y=63, event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_BEAT_ROUTE12_SNORLAX'))
    policy, used = StrategicPolicy(1), []
    policy.nav.update_story(s)
    monkeypatch.setattr(policy, '_use_item', lambda s, item, *args, **kw: used.append(item))
    project = dict(source, species=sid(143))
    policy._arrived(s, bytearray(65536), c.goal(s, project), project, (s.map, s.x, s.y))
    assert used == []


@pytest.mark.parametrize('dex, fragment, offered', [(143, 'SNORLAX', False), (150, 'MEWTWO', True)])
def test_a_lone_master_ball_starts_only_a_legendary(dex, fragment, offered):
    from pokesim.planning.conditions import feasible
    from pokesim.policies.collection import CollectionWorld, source_requires
    s = state(items=((ITEMS['MASTER_BALL'], 1),))
    source = {'method': 'static', 'fragment': fragment, 'species': sid(dex)}
    assert bool(feasible(source_requires(source, False), CollectionWorld(s, None))) is offered


def test_story_comes_before_side_projects_until_the_champion():
    from pokesim.policies.director import new_entry
    from pokesim.policies.progression import story_goal
    caterpie = mon(species=sid(10), level=6, hp=30, max_hp=30)
    s = state(map=MAPS['ROUTE_3'], x=10, y=10, badges=1, owned=frozenset({1, 10}),
              party=(mon(hp=100, max_hp=100, level=20), caterpie))
    main = story_goal(s)
    assert main.key == 'moon_trainer'
    nav = Navigator()
    nav.update_story(s)
    before = Collection()
    assert before.choose(s, nav, random.Random(3), main) is None
    assert before.project is None
    # A side project carried in an older save.
    before.project = {'method': 'evolve', 'parent': sid(10), 'species': sid(11),
                      'evolution': EVOS[sid(10)][0], 'key': 'evo'}
    assert before.choose(s, nav, random.Random(3), main) is None
    assert before.project is None and before.history[-1].startswith('Changed plan')
    chosen = []
    for seed in range(8):
        after = Collection()
        after.completed_champion = True
        assert after.choose(s, nav, random.Random(seed), main) is not None
        chosen.append(after.project)
    assert all(new_entry(project) for project in chosen)
    assert {project['method'] for project in chosen} & {'grass', 'evolve'}


def test_a_dv_hunt_catches_only_a_copy_twice_as_rare_as_the_one_held():
    from pokesim.investment import dex_rarity
    from pokesim.policies.collection import improves
    from test_duplicates import snapshot, stored
    held, rarer, rarest = (0, 8, 8, 8, 8), (0, 0, 0, 13, 15), (0, 0, 1, 11, 15)
    assert 1.5 <= dex_rarity(1, held) / dex_rarity(1, rarer) < 2 <= dex_rarity(1, held) / dex_rarity(1, rarest)
    s = snapshot([stored(0, dvs=held)])
    assert not improves(s, 0x99, rarer)
    assert improves(s, 0x99, rarest)
    assert improves(replace(s, owned=frozenset()), 0x99, (0, 2, 2, 2, 2))
    assert improves(s, 0x99, (0, 2, 10, 10, 10))
    assert not improves(s, 0x99, (0, 2, 2, 2, 2))


def test_a_gen1_copy_the_pc_still_needs_is_caught_whatever_its_rank():
    # Two linked adventures lack Bulbasaur, so the PC needs three. Once it holds what it needs, a copy must be
    # twice as rare as the held one (pcvalue.rate).
    from pokesim.policies.collection import improves
    from pokesim.policies.team import release_rated
    from test_duplicates import snapshot, stored
    # Rarer than the held copy of 8s, but not twice as rare (the DV hunt test above), and commoner than it.
    held, better, worse = (0, 8, 8, 8, 8), (0, 0, 0, 13, 15), (0, 2, 2, 2, 2)

    def pc(*dvs):
        held = snapshot([stored(position, dvs=each) for position, each in enumerate(dvs)])
        return replace(held, box_counts=(10,) * 12, hall_of_fame_count=1)

    def keeps(s, dvs):
        return improves(s, 0x99, dvs, rated=lambda extra=(): release_rated(s, demand={1: 2}, extra=extra))

    assert keeps(pc(held), better) and keeps(pc(held), worse)
    assert not keeps(pc(held, worse, worse), better)


def test_a_gen1_trade_gains_a_copy_the_family_still_needs_whatever_its_rank():
    # A trade rates an offered copy by the rule a catch follows (trade.worth.gain). With Wartortle and Blastoise
    # missing, one held Squirtle is short of what its family needs. With a full Pokédex the PC needs one.
    from pokesim.trade.worth import gain
    # Rarer than the held copy of 8s, but not twice as rare (the test above).
    held, better = [0, 8, 8, 8, 8], [0, 0, 0, 13, 15]

    def offered(owned):
        inventory = {'version': 'red', 'owned': sorted(owned), 'party': [],
                     'storage': {'pokemon': [{'dex': 7, 'name': 'Squirtle', 'level': 10, 'dvs': held}]}}
        found = gain(inventory, {'dex': 7, 'name': 'Squirtle', 'level': 10, 'dvs': better})
        return found.points, found.reason

    assert offered(set(range(1, 152)) - {8, 9}) == (5, 'Needed')
    assert offered(set(range(1, 152))) == (0, 'Not rare enough')


def test_a_gen1_visit_takes_every_owner_request_before_a_spare_or_a_catch():
    from pokesim.policies.collection import improves
    from pokesim.policies.team import release_rated, release_target
    from pokesim.trade.preferences import identity
    from test_duplicates import snapshot, stored
    best, plain = stored(0, dvs=(0, 10, 10, 10, 10), trainer_id=7), stored(1, dvs=(0, 4, 4, 4, 4), trainer_id=7)
    rare = stored(2, dvs=(0, 2, 10, 10, 10), trainer_id=7)
    common = replace(stored(0, dvs=(0, 2, 2, 2, 2), trainer_id=7), box=2)
    s = replace(snapshot([best, plain, rare, common]), box_counts=(3, 0, 1) + (0,) * 9, active_box=0)
    rows = {(mon['box'], mon['position']): identity(mon) for mon in s.storage_entries()}
    asked = {rows[0, 2]: 'release', rows[2, 0]: 'release'}
    # Both requests are in the visit, so it starts in the open box though the other request scores lower.
    assert release_target(s, requested=asked) == (0, 2)
    full = replace(s, box_counts=(17, 20, 19) + (20,) * 9)
    assert improves(full, 0x99, (0, 15, 15, 15, 15), rated=lambda extra: release_rated(full, requested=asked, extra=extra))
