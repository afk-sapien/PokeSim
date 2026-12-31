"""A swarm changes the chances of the hunts and nothing else, until the date changes."""
from copy import copy
from types import SimpleNamespace

import pytest

from pokecore.identity import family
from pokecore.romdata import SWARMS
from pokesim.events import Event
from pokesim.gen2 import item_sources, kinds, postgame, requests, sights, swarms
from pokesim.gen2.policy import Goal
from pokesim.gen2.standdown import hunt_key, stand_down, standing_down
from pokesim.gen2.turns import Turns, take
from pokesim.planning.cost import gen2_swarms
from pokesim.planning.jobs import BETTER, CATCH, MARATHON, SHINY, TRAIN
from pokesim.planning.rotation import HUNT_TURN, Work
from pokesim.planning.sights import DAY
from test_gen2_requests import adventure, hunt
from test_gen2_turns import ALL, Run

YANMA, DUNSPARCE, QWILFISH = 193, 206, 211


@pytest.fixture
def day(real_data, monkeypatch):
    """A day of a finished game on which nothing swarms yet. ``day.now`` is what the cartridge says swarms."""
    data = copy(real_data)
    data.days = {}
    data.route, data.water = data.map_ids['ROUTE_35'], data.map_ids['ROUTE_32']
    data.swarms = {
        data.route: [{'map': data.route, 'species': YANMA, 'level': 12, 'method': 'grass', 'time': 'day', 'chance': 30}],
        'qwilfish': [{'map': data.water, 'species': QWILFISH, 'level': 40, 'method': 'super rod', 'time': 'any', 'chance': 100}]}
    day = SimpleNamespace(now=(), data=data)
    day.policy = SimpleNamespace(data=data, collection={}, plan_events=[], monitor_tables={}, clock=0, demand={})
    day.view = SimpleNamespace(party=(), stored=(), owned=frozenset(), items=(), in_battle=0, map=0)
    monkeypatch.setattr(swarms, 'read_swarms', lambda memory, game: day.now)
    monkeypatch.setattr('pokesim.gen2.turns.full', lambda *args: False)

    def follow(*now):
        day.now = now
        swarms.follow(day.policy, day.view, None)
        return data.encounters
    day.follow = follow
    return day


def chance(rows, species, mid):
    return max((row['chance'] for row in rows if row['species'] == species and row['map'] == mid), default=0)


def test_the_rows_of_the_day_replace_the_table_of_the_place_and_come_back(day):
    data, usual = day.data, day.follow()
    swarm = day.follow(data.route, 'qwilfish')
    assert chance(swarm, YANMA, data.route) == 30 and chance(swarm, QWILFISH, data.water) == 100
    assert {row['species'] for row in swarm if row['map'] == data.route and row['method'] == 'grass'} == {YANMA}
    # The other rods and Surf there keep their rows.
    assert [row for row in swarm if row['map'] == data.water and row['method'] == 'old rod']
    # One list for each day, so the answers kept for it (facts.py) hold until the swarm changes.
    assert day.follow(data.route, 'qwilfish') is swarm and data.usual is usual
    assert day.follow() is usual


def test_a_swarm_is_told_once_with_who_called_and_again_the_next_time(day):
    day.follow(day.data.route)
    day.follow(day.data.route)
    assert [(row['title'], row['body']) for row in day.policy.plan_events] == [
        ('Yanma are swarming on Route 35', 'Arnie called about it.')]
    assert not Event(**day.policy.plan_events[0]).notable
    day.follow(day.data.route, 'qwilfish')
    assert day.policy.plan_events[-1]['title'] == 'Qwilfish are swarming on Route 32'
    day.follow()
    day.follow(day.data.route)
    assert len(day.policy.plan_events) == 3


def test_a_reload_during_a_swarm_tells_nothing_again(day):
    day.follow(day.data.route)
    day.data.days, day.data.encounters = {}, day.data.usual
    day.policy.plan_events.clear()
    assert chance(day.follow(day.data.route), YANMA, day.data.route) == 30 and not day.policy.plan_events


def test_the_hunts_there_are_dropped_when_the_swarm_ends(day):
    row = {'map': day.data.route, 'species': YANMA, 'method': 'grass', 'time': 'day', 'chance': 30}
    elsewhere = {**row, 'map': day.data.water}
    state = day.policy.collection
    day.follow(day.data.route)
    for hunted, stays in ((row, False), (elsewhere, True), ({**row, 'method': 'headbutt'}, True)):
        day.follow(day.data.route)
        state['target'] = hunted
        state['postgame'] = {'activity': {'kind': 'shiny', 'species': YANMA, 'row': hunted, 'shinies': 0}, 'finished': 0}
        day.follow()
        assert bool(state['target']) == bool(postgame.state(day.policy)['activity']) == stays


def test_a_hunt_goes_to_the_swarm_before_a_place_that_waited_longer(day, monkeypatch):
    from pokesim.gen2 import collection
    policy, view = day.policy, SimpleNamespace(map=0)
    policy.nav = SimpleNamespace(walk=lambda snapshot, mid: [], regions=SimpleNamespace(route=lambda *args, **options: []))
    policy.turns = SimpleNamespace(rotation=SimpleNamespace(place=lambda name: name == 'ROUTE_32'))
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **options: [(1, 1, None)])
    rows = [{'map': mid, 'species': QWILFISH, 'level': 40, 'method': 'super rod', 'time': 'any', 'chance': chance}
            for mid, chance in ((day.data.water, 100), (day.data.map_ids['ROUTE_34'], 10))]
    day.follow()
    assert postgame.reachable(policy, view, rows) == rows[1]
    day.follow('qwilfish')
    assert postgame.reachable(policy, view, rows) == rows[0]
    # A species that only lives there too gains nothing.
    assert not swarms.swarming(policy, {**rows[0], 'species': 129})


@pytest.mark.parametrize('owned, rests, species', [(set(), [], YANMA), ({YANMA}, [], 191), (set(), [[CATCH, YANMA]], 191)])
def test_a_missing_entry_that_swarms_goes_before_every_other_hunt(data, monkeypatch, owned, rests, species):
    from pokesim.gen2 import collection
    run = Run(data, monkeypatch)
    run.open, run.state.owned = dict(ALL), frozenset(owned)
    # Another missing species is there only at this hour.
    monkeypatch.setattr(collection, 'fleeting', lambda *args: {191})
    run.policy.collection.update(swarms=[data.map_ids['ROUTE_35']], swarm_rests=rests)
    assert run.decide() == 'hunt' and run.policy.goal.species == species


def test_a_hunt_elsewhere_for_a_species_that_begins_to_swarm_looks_for_its_place_anew(day):
    state, row = day.policy.collection, {'map': day.data.water, 'species': YANMA, 'method': 'grass'}
    day.follow()
    state['target'] = row
    day.follow('qwilfish')
    assert state['target'] is row
    day.follow('qwilfish', day.data.route)
    assert state['target'] is None


def test_a_missing_entry_that_swarms_out_of_reach_leaves_the_hour_to_the_others(data, monkeypatch):
    from pokesim.gen2 import collection
    run = Run(data, monkeypatch)
    run.open, run.state.owned = dict(ALL), frozenset()
    monkeypatch.setattr(collection, 'fleeting', lambda *args: {191})
    monkeypatch.setattr(collection, 'pokedex_hunt', lambda *args, only=None, **options: (
        run.goal('collection_hunt', 191) if only == {191} else None))
    run.policy.collection['swarms'] = [data.map_ids['ROUTE_35']]
    assert run.decide() == 'hunt' and run.policy.goal.species == 191


def turn(day, kind, frames, stopped=False):
    """A turn of ``kind`` for the swarming Qwilfish that had ``frames`` and is looked at once more."""
    row = {'map': day.data.water, 'species': QWILFISH, 'level': 40, 'method': 'super rod', 'time': 'any', 'chance': 100}
    state = day.policy.collection
    if kind == CATCH:
        state['target'] = row
    else:
        record = {'kind': postgame.ACTIVITY[kind], 'species': QWILFISH, 'row': {**row, 'species': None if kind == SHINY else QWILFISH},
                  'shinies': 0, 'seen': [], 'caught': 0}
        state['postgame'] = {'activity': kinds.start(kinds.activity(record), record), 'finished': 0}
    end_turn(day, kind, frames, stopped)


def end_turn(day, kind, frames, stopped=False):
    policy = day.policy
    policy.turns = Turns()
    policy.turns.rotation.begin(Work(kind, family(QWILFISH), 'ROUTE_32'))
    policy.turns.rotation.charge(frames)
    policy.turns.rotation.stopped = stopped
    policy.turns.rung = 'hunt' if kind == CATCH else 'postgame'
    take(SimpleNamespace(policy=policy, snapshot=day.view, survey=False, active=lambda: False, works={}, settle=lambda works: None),
         lambda *args: None, lambda: None)


def places_left(day, kind):
    rows = [{'map': mid, 'species': QWILFISH} for mid in (day.data.water, day.data.map_ids['ROUTE_34'])]
    return [day.data.maps[row['map']]['constant'] for row in swarms.left(day.policy, kind, rows)]


@pytest.mark.parametrize('kind', [CATCH, BETTER, SHINY])
def test_a_hunt_whose_turn_brought_nothing_starts_no_more_at_that_swarm_today(day, kind):
    day.follow('qwilfish')
    turn(day, kind, HUNT_TURN)
    assert places_left(day, kind) == ['ROUTE_34']
    # The other kinds of hunt had no turn there yet.
    assert all(len(places_left(day, other)) == 2 for other in {CATCH, BETTER, SHINY} - {kind})
    # Another swarm that starts or ends the same day changes nothing.
    day.follow('qwilfish', day.data.route)
    assert places_left(day, kind) == ['ROUTE_34']
    day.follow()
    day.follow('qwilfish')
    assert places_left(day, kind) == ['ROUTE_32', 'ROUTE_34']


@pytest.mark.parametrize('kind, frames, stopped, bring', [
    (BETTER, HUNT_TURN, False, 'better'), (CATCH, HUNT_TURN, False, 'better'), (SHINY, HUNT_TURN, False, 'shiny'),
    (BETTER, HUNT_TURN - 1, False, None), (BETTER, HUNT_TURN, True, None)])
def test_a_hunt_that_brought_something_or_was_cut_short_may_start_there_again(day, kind, frames, stopped, bring):
    day.follow('qwilfish')
    if bring:
        day.view.party = (SimpleNamespace(species=QWILFISH, egg=False, shiny=bring == 'shiny', trainer_id=1, dvs=(15,) * 5),)
        day.view.owned = frozenset({QWILFISH})
    turn(day, kind, frames, stopped)
    assert places_left(day, kind) == ['ROUTE_32', 'ROUTE_34']


@pytest.mark.parametrize('kind', [TRAIN, MARATHON])
def test_the_end_of_a_turn_that_hunts_nothing_rests_no_hunt(day, monkeypatch, kind):
    day.follow('qwilfish')
    monkeypatch.setattr(postgame, 'finish', lambda policy: None)
    record = {'kind': postgame.ACTIVITY[kind], 'species': QWILFISH}
    day.policy.collection['postgame'] = {'activity': kinds.start(kinds.activity(record), record), 'finished': 0}
    end_turn(day, kind, 2 * HUNT_TURN)
    assert not day.policy.collection['swarm_rests']


@pytest.mark.parametrize('kind', [CATCH, BETTER])
def test_a_hunt_whose_budget_ran_out_starts_no_more_there_today_once_its_rest_is_over(day, kind):
    policy = day.policy
    day.follow('qwilfish')
    row = {'map': day.data.water, 'species': QWILFISH, 'method': 'super rod'}
    record = {'kind': 'quality', 'species': QWILFISH, 'row': row, 'shinies': 0, 'seen': [], 'caught': 0}
    policy.collection.update({'target': row} if kind == CATCH else {'postgame': {
        'activity': kinds.start(kinds.activity(record), record), 'finished': 0}})
    day.follow('qwilfish')
    assert len(places_left(day, kind)) == 2
    until = stand_down(policy, hunt_key(QWILFISH))
    day.follow('qwilfish')
    # The rest of the species is over the same day.
    assert until < DAY
    policy.clock = until
    assert not standing_down(policy, hunt_key(QWILFISH)) and places_left(day, kind) == ['ROUTE_34']


def test_both_choices_of_a_hunt_leave_out_a_swarm_that_rests(day, monkeypatch):
    from pokesim.gen2 import collection
    policy, view = day.policy, day.view
    day.follow('qwilfish')
    policy.collection['swarm_rests'] = [[CATCH, QWILFISH], [SHINY, QWILFISH]]
    policy.nav = SimpleNamespace(walk=lambda snapshot, mid: [], regions=SimpleNamespace(route=lambda *args, **options: []))
    policy.turns, policy.demand, policy.decisions = Turns(), {}, 0
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **options: [(1, 1, None)])
    monkeypatch.setattr(postgame, 'unfinished_leads', lambda *args: {})
    rows = [{'map': day.data.water, 'species': QWILFISH, 'method': 'super rod', 'time': 'any', 'chance': 100}]
    assert postgame.nearest(policy, view, SHINY, {QWILFISH: rows}) is None
    for name, value in (('hunt_wanted', lambda *args: {QWILFISH}.__contains__), ('lift_refusals', lambda *args: None),
                        ('usable', lambda *args: True), ('deferred', lambda *args: False), ('item_hunts', lambda *args: {}),
                        ('target_expected', lambda *args: 100), ('hunt', lambda policy, *args: policy.collection['target'])):
        monkeypatch.setattr(collection, name, value)
    monkeypatch.setattr('pokesim.gen2.release.full', lambda *args: False)
    policy.leaves_wild, policy.collection['prerequisites'] = (lambda *args: False), []
    day.data.encounters = rows
    assert collection.pokedex_hunt(policy, view, None, 'day') is None
    policy.collection['swarm_rests'] = []
    assert collection.pokedex_hunt(policy, view, None, 'day')['map'] == day.data.water
    assert postgame.nearest(policy, view, SHINY, {QWILFISH: rows})[1]['map'] == day.data.water


@pytest.mark.parametrize('place', [None, 'grass'])
def test_a_hunt_a_person_asked_for_keeps_its_count_and_moves_as_the_swarm_comes_and_goes(real_data, monkeypatch, place):
    from pokesim.gen2 import collection, places
    data = copy(real_data)
    here, other = data.map_ids['ROUTE_35'], data.map_ids['ROUTE_34']

    def row(mid, chance):
        return {'map': mid, 'species': YANMA, 'level': 12, 'method': 'grass', 'time': 'any', 'chance': chance}
    data.encounters, data.days, data.swarms = [row(here, 1), row(other, 5)], {}, {here: [row(here, 30)]}
    chosen = place and f'{place}:{here}'
    policy, snapshot, mem = adventure(data, rows=[hunt(species=YANMA, success='shiny', place=chosen)])
    now = [()]
    monkeypatch.setattr(swarms, 'read_swarms', lambda memory, game: now[0])
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **options: [(30, 9, None)])
    monkeypatch.setattr(places, 'closed', lambda *args: None)
    monkeypatch.setattr(places, 'travel', lambda *args: 0)

    def step():
        swarms.follow(policy, snapshot, None)
        asked = next(iter(policy.requests))
        assert requests._hunt(policy, snapshot, mem, Goal, asked)[1] is None
        policy.requests.run('a')
        return policy.collection['request']['row']
    first = step()
    assert (first['map'], first['chance']) == ((here, 1) if place else (other, 5))
    policy.requests.saw()
    before = policy.requests.view()
    # The swarm starts while the hunt runs elsewhere.
    now[0] = (here,)
    moved = step()
    assert (moved['map'], moved['chance']) == (here, 30)
    assert policy.requests.view() == before and policy.requests.running == 'a'
    # The bot's own turn waits under the request, at the same swarm.
    record = {'kind': 'quality', 'species': YANMA, 'row': row(here, 30), 'suspended': True, 'seen': [], 'caught': 0}
    policy.collection['postgame'] = {'activity': kinds.start(kinds.activity(record), record), 'finished': 0}
    now[0] = ()
    moved = step()
    assert (moved['map'], moved['chance']) == ((here, 1) if place else (other, 5))
    assert policy.requests.view() == before and policy.requests.running == 'a'
    assert postgame.state(policy)['activity'] is None and kinds.running(policy.collection)[0] is kinds.REQUEST_HUNT


def test_the_end_of_a_swarm_never_ends_a_race_a_person_asked_for(day):
    race = {'kind': 'marathon', 'request': 'a'}
    day.follow(day.data.route)
    day.policy.collection['postgame'] = {'activity': kinds.start(kinds.activity(race), race), 'finished': 0}
    day.follow()
    assert postgame.state(day.policy)['activity'] == race


def test_a_swarm_that_goes_on_drops_no_hunt(day):
    day.follow(day.data.route)
    day.policy.collection['target'] = {'map': day.data.route, 'species': YANMA, 'method': 'grass'}
    day.follow(day.data.route, 'qwilfish')
    assert day.policy.collection['target']


def test_the_swarm_tables_of_the_cartridge_become_rows():
    slots = [[12, 32], [12, 29], [12, YANMA], [14, YANMA], [14, 16], [10, 132], [10, 132]]
    fish = [{'level': 40, 'species': QWILFISH, 'probability': 0.6}, {'level': 40, 'species': 129, 'probability': 0.4}]
    night = [fish[0], {**fish[1], 'species': 72}]

    def cast(rod, mid, *, time, swarm):
        assert mid == 2561 and swarm == 'qwilfish'
        return {'bite': 0.5, 'slots': night if time == 'nite' else fish} if rod == 'super_rod' else None
    tables = SimpleNamespace(encounters={
        'johto_grass:2562': {'map': 2562, 'kind': 'johto_grass', 'slots': {'day': slots}},
        'swarm_grass:2562': {'map': 2562, 'kind': 'swarm_grass', 'slots': {'day': slots}}},
        fish_groups={2561: SWARMS['qwilfish'][0], 2562: 1}, fishing_slots=cast)
    found = gen2_swarms(tables)
    assert set(found) == {2562, 'qwilfish'}
    assert sum(row['chance'] for row in found[2562] if row['species'] == YANMA) == 30
    assert found['qwilfish'] == [
        {'map': 2561, 'species': QWILFISH, 'level': 40, 'method': 'super rod', 'time': 'any', 'chance': 60},
        {'map': 2561, 'species': 129, 'level': 40, 'method': 'super rod', 'time': 'morning', 'chance': 40},
        {'map': 2561, 'species': 129, 'level': 40, 'method': 'super rod', 'time': 'day', 'chance': 40},
        {'map': 2561, 'species': 72, 'level': 40, 'method': 'super rod', 'time': 'night', 'chance': 40}]


def test_every_caller_is_a_person_of_the_cartridge_and_every_swarm_has_one(real_data):
    for row in item_sources.CALLERS:
        if real_data.game in row.games:
            assert row.beaten in real_data.events and row.route in real_data.map_ids
            assert any(entry.get('script') == row.script for entry in real_data.maps[real_data.map_ids[row.route]]['objects'])
    assert len({row.contact for row in item_sources.CALLERS}) == len(item_sources.CALLERS)
    swarming = [row for row in item_sources.CALLERS if row.swarm and real_data.game in row.games]
    assert len(swarming) == (3 if real_data.game == 'crystal' else 6)


@pytest.fixture
def numbers(real_data):
    """Whether the number of a caller can be asked for, with ``held`` contacts and all trainers beaten but ``unbeaten``."""
    def ask(key, held, unbeaten=()):
        mem = SimpleNamespace(data=real_data, read=lambda name, size: [*held, *[0] * (size - len(held))])
        snapshot = SimpleNamespace(event=lambda name: name not in unbeaten)
        return item_sources.can_register(sights.CALLERS[key], snapshot, mem)
    return ask


def test_only_the_number_of_a_beaten_trainer_not_held_yet_is_asked_for(numbers):
    assert numbers('number_ralph', [1, 4])
    assert not numbers('number_ralph', [1, 4, 17])
    assert not numbers('number_ralph', [1, 4], unbeaten={'EVENT_BEAT_FISHER_RALPH'})


def test_the_stone_givers_keep_their_places(numbers, real_data):
    crystal = real_data.game == 'crystal'
    six = [1, 4, 11, 12, 13, 14]
    assert numbers('number_ralph', six) != crystal
    assert numbers('number_ralph', [1, 4, 21, 24, 26, 29, 11, 12, 13])
    assert not numbers('number_ralph', [1, 4, 21, 24, 26, 29, 11, 12, 13, 14])
    assert numbers('number_chad', [1, 4]) != crystal
