"""A swarm changes the chances of the hunts and nothing else, until the date changes."""
from copy import copy
from types import SimpleNamespace

import pytest

from pokecore.romdata import SWARMS
from pokesim.events import Event
from pokesim.gen2 import item_sources, postgame, sights, swarms
from pokesim.planning.cost import gen2_swarms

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
    day.policy = SimpleNamespace(data=data, collection={}, plan_events=[], monitor_tables={}, clock=0)
    monkeypatch.setattr(swarms, 'read_swarms', lambda memory, game: day.now)

    def follow(*now):
        day.now = now
        swarms.follow(day.policy, None)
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
