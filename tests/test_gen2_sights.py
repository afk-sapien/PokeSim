"""A finished Gold, Silver or Crystal run visits a place for the sight of it now and then (gen2/sights.py)."""
import json
from types import SimpleNamespace

import pytest

from pokesim.gen2 import collection, explore, postgame, sights
from pokesim.gen2.policy import Goal
from pokesim.gen2.policy.state import Saved
from pokesim.gen2.turns import LOOK as LOOK_AGAIN
from pokesim.planning.jobs import CATCH, MARATHON
from pokesim.planning.sights import DAY, LIMIT, LOOK, PICTURE, SETTLE
from pokesim.policies.marathon import INTERVAL
from test_gen2_requests import hunt, queue
from test_gen2_turns import ALL, Run

EVENING = {'wCurDay': 1, 'hHours': 20}
BOX = [''] * 12 + ['┌──────────────────┐'] + [''] * 5


@pytest.fixture
def run(data, monkeypatch):
    run = Run(data, monkeypatch)
    run.open, policy, state = dict(ALL), run.policy, run.state
    policy.clock, policy.menu = 10 * DAY, None
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 1, 1, 'up')
    policy.reachable_path = lambda *args: []
    # A finished game but for the gifts of the rows.
    run.events, run.bytes = set(data.events) - {row.flag for row in sights.BY_KEY.values()}, dict(EVENING)
    state.event, state.pockets['items'] = run.events.__contains__, []
    for member in state.party:
        member.friendship = 255
    state.text, state.tiles, state.script_running = '', [''] * 18, False
    run.mem = SimpleNamespace(byte=lambda name: run.bytes.get(name, 0), memory=None, data=data)
    monkeypatch.setattr(sights, 'clock_hour', lambda *_: run.bytes['hHours'])

    def walk():
        found = []
        sights.offer(SimpleNamespace(policy=policy, snapshot=state, survey=False, active=lambda: False,
                                     offer=lambda *args: found.append(args[-1]())), run.mem, Goal)
        return found[0] if found else None
    run.journey = walk
    run.arrive = lambda: sights.arrive(policy, state)
    return run


def only(monkeypatch, *keys):
    monkeypatch.setattr(sights, 'ROWS', tuple(sights.BY_KEY[key] for key in keys))


def look(run, text=None, frames=12, tiles=None):
    """The press for a box with ``text``, or for the overworld."""
    run.policy.clock += frames
    run.state.text, run.state.tiles = text or '', tiles or (BOX if text else [''] * 18)
    return sights.control(run.policy, run.state, run.mem)


@pytest.mark.parametrize('row', sights.BY_KEY.values(), ids=lambda row: row.key)
def test_every_row_names_a_person_of_the_cartridge_and_plain_words(row, data):
    stop, = row.stops
    entry = data.maps[data.map_ids[stop.map]]
    assert isinstance(stop.who, tuple) or stop.who in {person['script'] for person in entry['objects']}
    assert row.flag is None or '.' in row.flag or row.flag in data.events
    assert not any(word in (row.title + row.told).lower() for word in ('outing', 'sight'))


def test_the_diploma_comes_first_then_oak_and_then_one_place_a_day(run):
    assert run.decide() == 'sight' and run.policy.goal.label == 'Fetching the diploma for a finished Pokédex'
    assert run.policy.collection['sights'] == {'diploma': [run.policy.clock, 0]}
    run.policy.collection['sight'].update(stop=1, told=True)
    assert run.decide(60) != 'sight' and run.policy.collection['sights']['diploma'][1] == 1
    assert run.decide(LOOK_AGAIN) == 'sight' and run.policy.goal.map_name == 'OAKS_LAB'
    run.policy.collection['sight'].update(stop=1, told=True)
    run.decide(60)
    assert run.policy.collection['sight'] is None
    assert run.decide(LOOK_AGAIN) != 'sight'
    run.policy.clock += DAY
    assert run.decide() == 'sight'
    assert run.policy.goal.label == sights.BY_KEY[run.policy.collection['sight']['sight']].title
    assert run.policy.collection['sight']['sight'] not in ('diploma', 'oak')


@pytest.fixture
def left_over(run, monkeypatch):
    """A run with no work left whose places and race all rest."""
    policy, now = run.policy, run.policy.clock
    policy.completed['champion'] = 1
    # Every place was seen today and the race was run six hours ago, so all of them rest.
    seen = {row.key: [now - 100 - place, 1] for place, row in enumerate(sights.ROWS)}
    # One place has had no way there for days, which must not keep the race waiting.
    seen['oak'] = [1, 1]
    policy.collection.update(sights=dict(seen), marathon={'records': {}, 'next': now + INTERVAL // 2, 'clock': 'play'})
    monkeypatch.setattr(collection, 'league_verdict', lambda *args: None)
    monkeypatch.setattr(collection, 'league_funding', lambda policy, snapshot, Goal: Goal('funds_will', 'Meet Will', 'WILLS_ROOM', 1, 1))
    run.open = {}

    def race(policy, snapshot, mem, Goal, time, kind, start=True):
        if kind != 'marathon' or policy.clock < policy.collection['marathon']['next']:
            return None
        policy.collection['postgame'] = {**postgame.state(policy), 'activity': {'kind': 'marathon', 'checkpoint': 0}}
        return run.goal('postgame_marathon')
    monkeypatch.setattr(postgame, 'journey', race)
    return run


def test_with_no_work_left_visits_and_marathons_take_turns_and_a_finished_team_never_meets_the_league(left_over):
    run, had = left_over, []
    for _ in range(6):
        had.append(run.decide(LOOK_AGAIN))
        # The race or the visit is over.
        if had[-1] == MARATHON:
            run.policy.collection['marathon'] = {'records': {}, 'next': run.policy.clock + INTERVAL, 'clock': 'play'}
        run.policy.collection.update(postgame=None, sight=None)
        run.policy.turns.end(run.policy)
    assert had == [MARATHON, 'sight'] * 3


def test_with_no_work_left_the_league_runs_only_to_train_the_one_that_leads_and_once_a_day_also_after_a_reload(left_over):
    run, policy = left_over, left_over.policy
    run.state.party[0].level = 99
    before = dict(policy.collection)
    assert run.decide() == 'funding' and policy.goal.key == 'funds_will'
    assert policy.collection['funding'] == run.state.hall_of_fame_count + 1
    # The reload brings the collection of the older save back, and the monitor's tables stay.
    policy.collection = dict(before)
    assert run.decide() == MARATHON
    # A day later, with the places and the race at rest again.
    policy.clock += DAY
    policy.collection = {**before, 'sights': {key: [policy.clock, 1] for key in before['sights']},
                         'marathon': {**before['marathon'], 'next': policy.clock + DAY}}
    policy.turns.end(policy)
    assert run.decide() == 'funding'


def test_a_trade_that_can_run_goes_before_visits_marathons_and_the_league(left_over):
    left_over.state.party[0].level = 99
    left_over.due = {'npc_trades'}
    assert left_over.decide() == 'npc_trades'


def test_a_turn_goes_on_after_a_visit_and_the_queue_never_names_one(run, monkeypatch):
    only(monkeypatch, 'happiness')
    run.policy.collection['sights'] = {'happiness': [7 * DAY + 2 * LOOK_AGAIN, 1], 'oak': [8 * DAY, 1]}
    kind, job = run.decide(60), run.policy.turns.job
    assert run.decide(2 * LOOK_AGAIN) == 'sight' and run.policy.turns.job is job
    assert all(entry is not None for entry in run.policy.turns.coming)
    run.policy.collection['sight'].update(stop=1, told=True)
    assert run.decide(60) == kind and run.policy.turns.job == job
    run.policy.collection['sights'] = {}
    offers, *_ = collection.survey(run.policy, run.state, run.mem, Goal)
    assert not any(offer.key.startswith('sight') for offer in offers)


def test_a_request_and_other_short_work_go_first(run):
    run.due = {'stones'}
    assert run.decide() == 'stones' and not run.policy.collection.get('sight')
    run.due = set()
    run.policy.requests = queue(hunt('a'))
    assert run.decide() == 'request' and not run.policy.collection.get('sight')


def test_other_short_work_is_looked_for_once_a_minute_during_a_visit(run):
    run.policy.collection['sights'] = {'oak': [9 * DAY + 2 * LOOK_AGAIN, 1], 'diploma': [0, 1]}
    assert run.decide(60) == CATCH and run.decide(2 * LOOK_AGAIN) == 'sight'
    run.due = {'stones', 'gifts'}
    assert run.decide(60) == 'sight'
    assert run.decide(LOOK_AGAIN) == 'gifts'


@pytest.mark.parametrize('state', [
    {'tower': {'team': []}}, {'contest': {'day': 2}},
    {'postgame': {**postgame.state(SimpleNamespace(collection={})), 'activity': {'kind': 'marathon', 'checkpoint': 0}}}],
    ids=['tower', 'contest', 'marathon'])
def test_no_visit_starts_in_the_tower_a_contest_or_a_marathon(run, state):
    run.policy.collection.update(state)
    assert run.journey() is None


def test_no_visit_starts_in_the_league_or_before_red(run):
    run.policy.in_league = lambda snapshot: True
    assert run.journey() is None
    run.policy.in_league = lambda snapshot: False
    assert run.journey()
    run.policy.collection['sight'] = None
    del run.policy.completed['red']
    assert run.journey() is None


@pytest.mark.parametrize('key, bytes, is_open', [
    ('sibling_1', {}, True), ('sibling_1', {'wCurDay': 2}, False), ('tea', {}, False), ('tea', {'hHours': 15}, True),
    ('coins', {'hHours': 9}, False), ('coins', {'hHours': 10}, True), ('curse', {'hHours': 17}, False), ('curse', {}, True),
    ('trainer_house', {}, True), ('trainer_house', {'wDailyFlags1': 128}, False),
    ('older_barber', {'wCurDay': 9}, True), ('older_barber', {'wCurDay': 9, 'wDailyFlags2': 4}, False)])
def test_a_place_opens_on_its_day_at_its_hour_and_once_a_day(run, key, bytes, is_open):
    run.bytes.update(bytes)
    assert sights.ready(run.state, run.mem, sights.BY_KEY[key]) == is_open


def test_a_gift_waits_for_room_as_a_berry_does_and_comes_once(run):
    nugget, machine = sights.BY_KEY['nugget'], sights.BY_KEY['roar']
    run.state.pockets['items'] = [(9, 1)] * (explore.POCKET - explore.SPARE)
    assert sights.ready(run.state, run.mem, nugget)
    run.state.pockets['items'].append((9, 1))
    assert not sights.ready(run.state, run.mem, nugget) and sights.ready(run.state, run.mem, machine)
    run.events.add(machine.flag)
    assert not sights.ready(run.state, run.mem, machine)


def test_a_place_with_no_way_is_passed_over(run, monkeypatch):
    only(monkeypatch, 'happiness', 'roar')
    ids = run.policy.data.map_ids
    run.policy.reachable_path = lambda snapshot, mid, point: None if mid == ids['GOLDENROD_HAPPINESS_RATER'] else []
    assert run.journey().map_name == 'ROUTE_32'


def test_two_people_of_one_place_never_come_in_a_row(run, monkeypatch):
    only(monkeypatch, 'younger_barber', 'roar')
    run.bytes['wCurDay'] = 3
    run.policy.collection['sights'] = {'older_barber': [8 * DAY, 1], 'happiness': [7 * DAY, 1]}
    assert run.journey().map_name == 'ROUTE_32'


@pytest.mark.parametrize('counted, priority', [(0, 2), (1, 1)])
def test_a_talk_is_pictured_once_answered_yes_and_left_with_b(run, monkeypatch, counted, priority):
    only(monkeypatch, 'older_barber')
    run.policy.collection['sights'] = {'older_barber': [0, counted], 'roar': [7 * DAY, 1]}
    run.bytes['wCurDay'] = 2
    run.policy.goal = run.journey()
    assert look(run, 'A PASSER-BY') is None
    assert run.arrive() == 'a'
    assert look(run, 'Welcome!') == 'b'
    question = [''] * 8 + ['│ YES│', '', '│▶NO │', ''] + BOX[12:]
    assert look(run, 'Would you like me to do that? YES NO', tiles=question) == 'up'
    run.bytes['wMenuCursorY'] = 2
    assert look(run, 'Choose a POKéMON. CANCEL') == 'up'
    run.state.script_running = True
    assert look(run) == 'wait'
    presses = [look(run, 'There! All done!') for _ in range(LOOK // 12 + 1)]
    assert set(presses[:-1]) == {'wait'} and presses[-1] == 'b'
    entry, = run.policy.plan_events
    assert entry['title'] == 'The older barber in the Goldenrod Underground gave a haircut' and entry['type'] == 'visit'
    assert entry['priority'] == priority
    assert PICTURE < LOOK
    run.state.script_running = False
    look(run)
    look(run, frames=SETTLE)
    run.bytes['wDailyFlags2'] = 4
    assert run.journey() is None and run.policy.collection['sights']['older_barber'][1] == counted + 1


def test_a_tile_starts_its_scene_before_the_bot_arrives_and_the_battle_is_left_to_the_battle_code(run, monkeypatch):
    only(monkeypatch, 'trainer_house')
    goal = run.journey()
    assert (goal.x, goal.y, goal.face) == (7, 3, None)
    run.state.map, run.state.x, run.state.y = run.policy.data.map_ids['TRAINER_HOUSE_B1F'], 7, 3
    assert look(run, 'Hi. Welcome') == 'b' and run.policy.collection['sight']['opened']
    run.state.in_battle = 2
    assert look(run, 'FIGHT') is None


def test_someone_who_is_gone_is_looked_for_again_and_then_given_up(run, monkeypatch):
    only(monkeypatch, 'happiness')
    run.policy.goal, visits = run.journey(), 0
    while run.policy.collection['sight'] and visits < 10:
        visits += 1
        run.arrive()
        look(run)
        look(run, 'RING RING')
        look(run)
        look(run, frames=SETTLE)
        run.journey()
    assert visits == sights.TRIES + 1 and run.policy.collection['sights'] == {'happiness': [10 * DAY, 0]}
    assert run.journey() is None and not getattr(run.policy, 'plan_events', None)


def test_a_visit_ends_at_its_limit_even_in_a_talk_that_never_ends(run, monkeypatch):
    only(monkeypatch, 'happiness')
    run.policy.goal = run.journey()
    run.arrive()
    assert look(run, 'Again') == 'b'
    assert look(run, 'Again', frames=LIMIT) is None
    assert run.journey() is None and run.policy.collection['sight'] is None


def test_a_visit_under_way_goes_on_the_same_from_a_save(run):
    run.policy.goal = run.journey()
    run.arrive()
    look(run, 'Certifies')
    saved = json.loads(json.dumps(Saved(collection=run.policy.collection).to_dict()))
    kept = run.policy.collection
    run.policy.collection = Saved.read(saved).collection
    assert run.policy.collection == kept and run.journey() == run.policy.goal
