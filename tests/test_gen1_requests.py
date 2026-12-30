"""Hunts of the request queue in Red, Blue and Yellow, and how a request takes its turn."""
import json
import random
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.invariants import HUNT_CAP, allowance
from pokesim.pcvalue import rate
from pokesim.planning import queue as q
from pokesim.planning.cost import FRAMES_PER_CATCH
from pokesim.policies import requests as asking
from pokesim.policies.battle import choose_battle
from pokesim.policies.collection import IDLE_BUDGET, project_budget
from pokesim.policies.pipeline import Ballot
from pokesim.policies.progression import Goal
from pokesim.policies.shopping import hunting
from pokesim.policies.storage import StorageController
from pokesim.policies.strategic import StrategicPolicy, goal_candidate
from pokesim.runtime.game_loop import Decider, GameLoop
from pokesim.runtime.requests import Requests
from pokesim.strategy_data import ITEMS, MAPS, SPECIES
from pokesim.trade.preferences import KEEP, identity
from red_postgame import PLAN, SPECIES_ID, postgame
from test_strategy import mon

RATTATA, TENTACOOL, MAGIKARP, MEWTWO = 19, 72, 129, 150
SHINY, PLAIN, FINE, PERFECT = (0, 10, 10, 10, 10), (0, 2, 2, 2, 2), (6, 14, 15, 13, 12), (15,) * 5
SETTING = 'Fair wild DVs'


def hunt(ident='h', species=RATTATA, success=q.ANY, rating=None, place=None, **fields):
    return q.Request(ident, q.HUNT, {'species': species, 'success': success, 'rating': rating, 'place': place,
                                     'method': q.WILD}, label=f'Hunt {species}', **fields)


def ask(c, *requests, store=None):
    """The queue ``c`` follows, holding ``requests``."""
    asked = Requests(store)
    for request in requests:
        asked.edit({'op': 'add', 'request': request.to_dict()})
    c.requests = lambda: asked
    return asked


def draw(c, s, nav):
    return c.choose(s, nav, random.Random(3), PLAN)


def step(c, s, overworld=True):
    """The part of a decision before the plan is drawn."""
    c.observe(s, overworld=overworld)
    c.follow_requests(s, overworld)


def test_a_request_waits_until_the_champion_is_beaten():
    c, s, nav = postgame()
    c.completed_champion = False
    asked = ask(c, hunt(), hunt('b', 16))
    step(c, s)
    draw(c, s, nav)
    assert asked.waits == {'h': q.AFTER_CHAMPION, 'b': q.AFTER_CHAMPION}
    assert asked.running is None and c.project is None


def test_a_request_goes_before_the_bots_own_project_which_resumes_intact_after_it():
    c, s, nav = postgame()
    draw(c, s, nav)
    own = c.project
    own.setdefault('gains', {})['catches'] = 2
    c.idle_frames, before = 500, (c.project_key, c.remaining)
    asked = ask(c, hunt())
    goal = draw(c, s, nav)
    assert goal.key == 'collect_hunt' and c.project['request'] == asked.running == 'h'
    assert c.paused['project'] is own and c.asks()
    draw(c, s, nav)
    assert c.project['request'] == 'h'
    asked.edit({'op': 'cancel', 'id': 'h'})
    step(c, s)
    assert c.project is None and not c.director.waiting(before[0], c.clock)
    draw(c, s, nav)
    assert c.project is own and own['gains']['catches'] == 2 and c.paused is None
    assert (c.idle_frames, (c.project_key, c.remaining)) == (500, before)
    assert asked.running is None and not c.asks()


def test_a_request_offered_but_not_picked_leaves_the_bots_project_running():
    c, s, nav = postgame()
    draw(c, s, nav)
    own = c.project
    asked = ask(c, hunt())
    goal, inner, start = c.pick(s, nav, random.Random(3), PLAN)
    assert c.project is own and c.paused is None and asked.running is None and c.asks(inner)
    start()
    assert c.project['request'] == 'h' and c.paused['project'] is own


def test_a_request_takes_the_lane_after_upkeep_and_before_every_other_goal():
    c, s, nav = postgame()
    ask(c, hunt())
    goal, inner, _ = c.pick(s, nav, random.Random(3), PLAN)
    ballot = Ballot(PLAN, replace(goal_candidate(PLAN, c), tier=0, value=9.0))
    assert ballot.offer(goal, goal_candidate(goal, c, 'collection', inner), site='project',
                        pinned=c.asks(inner)) is goal
    rest = ballot.errand_candidate('heal', 'heal')
    heal = replace(PLAN, key='heal')
    assert ballot.offer(heal, rest, site='heal') is heal


def test_a_moved_request_takes_over_and_the_bots_project_stays_aside():
    c, s, nav = postgame()
    draw(c, s, nav)
    own = c.project
    asked = ask(c, hunt('a', 19), hunt('b', 16))
    draw(c, s, nav)
    assert c.project['request'] == 'a'
    asked.edit({'op': 'move', 'id': 'b', 'place': 0})
    draw(c, s, nav)
    assert c.project['request'] == asked.running == 'b' and c.paused['project'] is own
    assert not c.director.waiting(c.project_key, c.clock)


def test_a_request_that_cannot_run_waits_with_why_and_the_next_one_runs():
    c, s, nav = postgame()
    asked = ask(c, hunt('a', MAGIKARP, place='super_rod:23'), hunt('b', TENTACOOL), hunt('c', RATTATA))
    draw(c, s, nav)
    assert asked.waits['a'] == 'Needs the Super Rod'
    assert asked.waits['b'].startswith('Needs ')
    assert asked.running == 'c' == c.project['request']


def test_a_stuck_request_waits_with_why_and_is_tried_again_after_the_stand_down():
    c, s, nav = postgame()
    asked = ask(c, hunt(place=f'grass:{MAPS["ROUTE_1"]}'))
    draw(c, s, nav)
    key = c.project_key
    c.abandon('The run was stationary too long')
    draw(c, s, nav)
    assert asked.waits['h'] == 'It got stuck and is tried again later'
    assert asked.running is None and len(asked) == 1 and 'request' not in (c.project or {})
    c.clock = c.director.monitor.stood_down()[key] + 10 ** 7
    draw(c, s, nav)
    assert c.project_key == key and asked.running == 'h'


def test_the_best_place_moves_on_when_one_place_got_stuck():
    c, s, nav = postgame()
    asked = ask(c, hunt())
    draw(c, s, nav)
    first = c.project_key
    c.abandon('No route to the hunt')
    draw(c, s, nav)
    assert asked.running == 'h' and c.project_key != first


def test_a_load_keeps_the_queue_and_a_project_whose_request_is_gone_ends():
    c, s, nav = postgame()
    draw(c, s, nav)
    own = c.project_key
    asked = ask(c, hunt())
    draw(c, s, nav)
    saved = json.loads(json.dumps(c.state_dict()))
    c.paused = None
    c.load(saved)
    assert c.paused['project']['key'] == own
    asked.loaded(None)
    assert len(asked) == 1 and c.project['request'] == 'h' and asked.running is None
    step(c, s)
    assert asked.running == 'h'
    ask(c)
    step(c, replace(s, in_battle=1), overworld=False)
    assert c.project is not None
    step(c, s)
    assert c.project is None


@pytest.mark.parametrize('success,rating,taken', [
    (q.ANY, None, {SHINY, PLAIN, FINE, PERFECT}), (q.SHINY, None, {SHINY}),
    (q.DVS, 2, {SHINY, FINE, PERFECT}), (q.DVS, 3, {FINE, PERFECT}), (q.DVS, 4, {PERFECT})])
def test_the_hunt_takes_the_copies_its_goal_names_and_leaves_the_rest_to_the_usual_rules(success, rating, taken):
    for dvs in (SHINY, PLAIN, FINE, PERFECT):
        c, s, nav = postgame()
        c.fair_dvs = lambda: True
        asked = ask(c, hunt(success=success, rating=rating))
        draw(c, s, nav)
        battle = replace(s, in_battle=1, owned=s.owned | {RATTATA})
        found = c.repeat_target(SPECIES_ID[RATTATA], s.map, battle, dvs)
        assert (found == SPECIES_ID[RATTATA]) == (dvs in taken) == bool(c.met), dvs
        assert asked.active.seen == 1


def test_each_wild_copy_counts_once_and_other_species_do_not():
    c, s, nav = postgame()
    asked = ask(c, hunt(success=q.SHINY))
    c.fair_dvs = lambda: True
    draw(c, s, nav)
    battle = replace(s, in_battle=1)
    for _ in range(3):
        c.repeat_target(SPECIES_ID[RATTATA], s.map, battle, PLAIN)
    c.repeat_target(SPECIES_ID[16], s.map, battle, SHINY)
    c.repeat_target(SPECIES_ID[RATTATA], s.map, replace(s, in_battle=2), PLAIN)
    assert asked.active.seen == 1
    step(c, s)
    c.repeat_target(SPECIES_ID[RATTATA], s.map, battle, PLAIN)
    assert asked.active.seen == 2


def test_a_request_drawn_past_victory_road_first_walks_back_to_kanto(monkeypatch):
    c, s, nav = postgame()
    draw(c, s, nav)
    own = c.project
    out = Goal('collect_passage', 'Return', 'Return')
    monkeypatch.setattr(c, 'passage', lambda *args: out)
    asked = ask(c, hunt())
    goal, _, start = c.pick(s, nav, random.Random(3), PLAN)
    assert goal is out and c.project is own
    start()
    assert asked.running == 'h' and c.project is None and c.paused['project'] is own


class Store(dict):
    def __bool__(self):
        return True

    def set(self, key, value):
        self[key] = value

    def set_trade_preference(self, key, value):
        self.setdefault('kept', []).append((key, value['state']))


def test_a_matching_catch_ends_the_hunt_and_is_set_to_never_trade():
    c, s, nav = postgame()
    c.fair_dvs = lambda: True
    store = Store()
    asked = ask(c, hunt(success=q.SHINY), store=store)
    draw(c, s, nav)
    battle = replace(s, in_battle=1)
    c.repeat_target(SPECIES_ID[RATTATA], s.map, battle, SHINY)
    caught = mon(species=SPECIES_ID[RATTATA], level=4, dvs=SHINY, trainer_id=77, nick='RATTATA')
    held = replace(s, party=(*s.party, caught))
    # The nickname screen comes before the battle ends, and the key depends on the name.
    step(c, replace(held, in_battle=1), overworld=False)
    assert len(asked) == 1
    step(c, held)
    assert not len(asked) and asked.queue.ended[0].how == q.DONE and c.project is None
    assert store['kept'] == [(identity({'species': caught.species, 'dvs': SHINY, 'trainer_id': 77}), KEEP)]


class Decisions:
    """A StrategicPolicy that only follows the queue, with the screen each decision finds."""

    def __init__(self, c):
        self.policy = StrategicPolicy(3)
        self.policy.collection, self.policy.requests = c, c.requests()
        self.policy.step = lambda ctx: step(c, ctx.snapshot, self.overworld) or []
        self.overworld, self.frames = True, 0
        self.loop = GameLoop(SimpleNamespace(pb=SimpleNamespace(memory=None, register_file=SimpleNamespace(SP=0)),
                                             policy=self.policy, frame=0), Decider(self.clock), None)

    def clock(self):
        self.frames += 60
        return self.frames

    def decide(self, s, overworld):
        self.overworld = overworld
        self.loop.decide(s)


@pytest.mark.parametrize('boxed', [False, True])
def test_a_catch_on_the_last_allowed_encounter_is_done_and_not_at_its_limit(boxed):
    c, s, nav = postgame()
    c.fair_dvs = lambda: True
    store = Store()
    asked = ask(c, hunt(success=q.SHINY, encounters=1), store=store)
    draw(c, s, nav)
    play = Decisions(c)
    battle = replace(s, in_battle=1)
    c.repeat_target(SPECIES_ID[RATTATA], s.map, battle, SHINY)
    play.decide(battle, False)
    caught = mon(species=SPECIES_ID[RATTATA], level=4, dvs=SHINY, trainer_id=77, nick='RATTATA')
    held = replace(s, party=(*s.party, caught))
    if boxed:
        # The catch took the last place of the PC.
        held = replace(held, box_counts=(20,) * 12, party=(s.party * 5 + (caught,))[:6])
    # Text still covers the map at the first decision after the battle.
    play.decide(held, False)
    assert len(asked) == 1 and asked.running == 'h'
    play.decide(held, True)
    assert asked.queue.ended[0].how == q.DONE and [state for _, state in store['kept']] == [KEEP]


def test_a_wanted_copy_that_got_away_on_the_last_encounter_is_at_the_limit():
    c, s, nav = postgame()
    c.fair_dvs = lambda: True
    asked = ask(c, hunt(success=q.SHINY, encounters=1))
    draw(c, s, nav)
    play = Decisions(c)
    battle = replace(s, in_battle=1)
    c.repeat_target(SPECIES_ID[RATTATA], s.map, battle, SHINY)
    play.decide(battle, False)
    play.decide(s, True)
    assert asked.resting and asked.queue.ended == () and next(iter(asked)).seen == 1


def test_after_its_turn_a_lone_shiny_hunt_lets_the_bot_do_one_job_and_goes_on():
    c, s, nav = postgame()
    c.fair_dvs = lambda: True
    asked = ask(c, hunt(success=q.SHINY, hours=1))
    draw(c, s, nav)
    assert c.project['request'] == 'h'
    asked.queue = q.charge(asked.queue, 'h', frames=q.HOUR)
    asked.tick(1000)
    for _ in range(3):
        step(c, s)
        draw(c, s, nav)
        assert not c.project.get('request') and asked.running is None
    assert asked.waits == {'h': q.RESTS}
    own = c.project
    asked.own('a job', 1, 1060)
    asked.own('another', 1, 1120)
    # A new project of the bot has the queue weighed again at once.
    c.weighed_requests = None
    step(c, s)
    draw(c, s, nav)
    assert c.project['request'] == 'h' and asked.running == 'h' and c.paused['project'] is own


def test_a_lost_match_and_a_kept_plain_copy_leave_the_hunt_running():
    c, s, nav = postgame()
    c.fair_dvs = lambda: True
    asked = ask(c, hunt(success=q.SHINY))
    draw(c, s, nav)
    c.repeat_target(SPECIES_ID[RATTATA], s.map, replace(s, in_battle=1), SHINY)
    step(c, s)
    assert 'met' not in c.project
    c.repeat_target(SPECIES_ID[RATTATA], s.map, replace(s, in_battle=1), PLAIN)
    step(c, replace(s, party=(*s.party, mon(species=SPECIES_ID[RATTATA], dvs=PLAIN)), owned=s.owned | {RATTATA}))
    assert len(asked) == 1 and c.project['request'] == 'h'


def test_a_wanted_copy_gets_every_ball_and_waits_for_no_box_or_reserve():
    target = SPECIES_ID[RATTATA]
    me = mon(level=100, hp=200, max_hp=200, moves=(33,), pp=(35,))
    enemy = mon(species=target, level=5, hp=10, max_hp=10, moves=(), pp=())
    _, s, _ = postgame()
    s = replace(s, party=(me,), owned=frozenset({1, RATTATA}), in_battle=1)
    assert choose_battle(s, me, enemy, 0, repeat_species=target, catch_attempts=9).kind != 'item'
    assert choose_battle(s, me, enemy, 0, repeat_species=target, catch_attempts=9, prized=True).kind == 'item'
    missing = replace(s, owned=frozenset({1}))
    refused = dict(repeat_species=target, collect_missing=True, reserve=lambda: False)
    assert choose_battle(missing, me, enemy, 0, **refused).kind != 'item'
    assert choose_battle(missing, me, enemy, 0, prized=True, **refused).kind == 'item'


def test_shiny_and_perfect_need_the_setting_or_a_rod():
    c, s, nav = postgame()
    options = c.request_options(s, nav, q.HUNT, {'species': RATTATA})
    assert options['offered'] and options['why'] is None and options['name'] == 'Rattata'
    # The form names both in one note.
    assert SETTING in options['success']['shiny'] and options['success']['shiny'] == options['success']['dvs4']
    assert options['success']['dvs2'] is options['success']['dvs3'] is None
    for place in options['places']:
        assert set(place['blocked']) == {'shiny', 'dvs4'} and place['frames']['dvs2'] is None
    rods = c.request_options(s, nav, q.HUNT, {'species': MAGIKARP})
    assert all(why is None for why in rods['success'].values())
    for place in rods['places']:
        assert bool(place['blocked']) == ('rod' not in place['key'])
        assert place['frames']['shiny'] is None
    asked = ask(c, hunt(success=q.SHINY))
    draw(c, s, nav)
    assert SETTING in asked.waits['h'] and asked.running is None
    c.fair_dvs = lambda: True
    fair = c.request_options(s, nav, q.HUNT, {'species': RATTATA})
    assert not any(fair['success'].values()) and not any(place['blocked'] for place in fair['places'])


class Odds:
    """A tenth of the encounters on Route 1 and a hundredth elsewhere."""

    def encounter(self, method, map_id, species):
        return (10 if map_id == MAPS['ROUTE_1'] else 1), 10

    def cast(self, rod, map_id, species):
        return 1, 0.5


def test_places_come_best_first_with_their_mean_frames():
    c, s, nav = postgame()
    c.fair_dvs = lambda: True
    assert all(place['frames']['any'] is None
               for place in c.request_options(s, nav, q.HUNT, {'species': RATTATA})['places'])
    c.wild = Odds()
    places = c.request_options(s, nav, q.HUNT, {'species': RATTATA})['places']
    assert places[0]['key'] == f'grass:{MAPS["ROUTE_1"]}' and places[0]['label'] == 'Route 1, grass'
    means = [place['frames']['any'] for place in places if place['frames']['any'] is not None]
    assert means == sorted(means)
    # No way there, so no time, and it comes last.
    shut = [place for place in places if place['frames']['any'] is None]
    assert shut == places[len(means):] and all(place['why'] for place in shut)
    each = places[0]['frames']['any'] - FRAMES_PER_CATCH
    # The walk there counts once.
    assert places[0]['frames']['shiny'] == pytest.approx(each * 8192 + FRAMES_PER_CATCH, rel=0.02)
    assert places[0]['frames']['dvs4'] == pytest.approx(each * 65536 + FRAMES_PER_CATCH, rel=0.02)
    assert each < places[0]['frames']['dvs2'] - FRAMES_PER_CATCH < places[0]['frames']['dvs3']
    ask(c, hunt())
    draw(c, s, nav)
    assert c.project['map'] == MAPS['ROUTE_1']


def test_a_rare_success_is_worth_a_longer_walk_to_the_better_place():
    c, s, nav = postgame()
    s = replace(s, map=MAPS['ROUTE_2'], x=8, y=60)
    c.fair_dvs = lambda: True
    c.wild = SimpleNamespace(encounter=lambda method, map_id, species: (10.1 if map_id == MAPS['ROUTE_1'] else 10, 10),
                             cast=lambda *args: (1, 0.5))
    places = asking.Places(c, s, nav)
    assert places.of(RATTATA)[0].key != f'grass:{MAPS["ROUTE_1"]}' == places.of(RATTATA, q.SHINY)[0].key


def test_a_species_with_no_wild_place_is_not_offered():
    c, s, nav = postgame()
    options = c.request_options(s, nav, q.HUNT, {'species': MEWTWO})
    assert not options['offered'] and options['places'] == []


def test_reading_the_options_changes_nothing():
    c, s, nav = postgame()
    policy = StrategicPolicy(3)
    policy.collection, policy.nav = c, nav
    before = policy.rng.getstate(), json.dumps(c.state_dict())
    policy.request_options(s, q.HUNT, {'species': RATTATA})
    assert (policy.rng.getstate(), json.dumps(c.state_dict())) == before
    with pytest.raises(ValueError, match='Not available now'):
        policy.request_options(None, q.HUNT, {'species': RATTATA})


@pytest.mark.parametrize('hours, budget', [(72, 72), (None, 999)])
def test_a_long_hunt_ends_by_its_request_and_never_by_the_project_budget(hours, budget):
    c, s, nav = postgame()
    ask(c, hunt(hours=hours))
    draw(c, s, nav)
    assert project_budget(c.project) == budget * q.HOUR
    c.remaining = -1
    step(c, replace(s, frame=60))
    assert c.project is not None
    # A walk that finds nothing at all is still a stall.
    for frame in range(120, IDLE_BUDGET + 600, 120):
        step(c, replace(s, frame=frame))
    assert c.project is None


def test_a_long_hunt_is_no_stall_and_no_repeated_pick():
    clock = SimpleNamespace(hunts=0, spared={})
    record = {'request': 'h'}
    assert sum(allowance(clock, record, HUNT_CAP // 2) for _ in range(5)) == HUNT_CAP // 2 * 5
    assert 'capped' not in record
    c, s, nav = postgame()
    began = []
    c.repeats = SimpleNamespace(ended=lambda *args: None, began=lambda *args: began.append(args), dry={}, run=None)
    ask(c, hunt())
    draw(c, s, nav)
    assert c.project['request'] == 'h' and not began


def test_a_full_pc_makes_the_hunt_wait_and_stops_a_running_one():
    c, s, nav = postgame()
    asked = ask(c, hunt())
    draw(c, s, nav)
    full = replace(s, party=s.party * 6, box_counts=(20,) * 12)
    step(c, full)
    assert c.project is None
    draw(c, full, nav)
    assert asked.waits == {'h': asking.FULL_PC} and asked.running is None
    c.clock += asking.LOOK_AGAIN
    draw(c, s, nav)
    assert asked.running == 'h'


@pytest.mark.parametrize('success, runs', [(q.SHINY, True), (q.ANY, False)])
def test_only_a_shiny_hunt_a_person_asked_for_runs_at_the_last_place(success, runs):
    c, s, nav = postgame()
    s = replace(s, owned=s.owned | {RATTATA})
    last = replace(s, party=s.party * 6, box_counts=(19,) + (20,) * 11)
    c.pc_rated = lambda *args, **kwargs: rate([])
    c.fair_dvs = lambda: True
    asked = ask(c, hunt(success=success))
    draw(c, last, nav)
    assert (asked.running == 'h') is runs
    c, _, nav = postgame()
    c.fair_dvs = lambda: True
    asked = ask(c, hunt(success=success))
    draw(c, s, nav)
    c.pc_rated = lambda *args, **kwargs: rate([])
    step(c, last)
    assert (c.project is not None) is runs


def test_a_hunt_with_no_ball_buys_some_and_waits_only_without_the_money():
    c, s, nav = postgame()
    asked = ask(c, hunt())
    draw(c, replace(s, items=(), money=50), nav)
    assert asked.waits == {'h': 'Needs money for Poké Balls'}
    c.clock += asking.LOOK_AGAIN
    draw(c, replace(s, items=(), money=90000), nav)
    assert asked.running == 'h' and hunting(c.project)


def test_a_pokemon_in_the_queue_is_not_released_traded_or_left_at_the_day_care():
    c, s, nav = postgame()
    kept = mon(species=SPECIES_ID[RATTATA], level=5, dvs=PLAIN, trainer_id=77, moves=(33, 0, 0, 0))
    s = replace(s, party=(*s.party, kept))
    give = {'give': kept.species}
    assert c.trade_candidate(s, give) is not None
    key = identity({'species': kept.species, 'dvs': PLAIN, 'trainer_id': 77})
    ask(c, q.Request('t', q.TRAIN, {'key': key, 'level': 50, 'evolve': True}))
    assert c.trade_candidate(s, give) is None
    assert key in StorageController.plan_inputs({}, c, s)[1]
    assert c.asked_for({'species': kept.species, 'dvs': PLAIN, 'trainer_id': 77})
    assert SPECIES[kept.species]['dex'] == RATTATA and ITEMS['POKE_BALL']
