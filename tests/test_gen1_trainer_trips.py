"""A finished Red, Blue or Yellow run travels to the trainers it never beat (policies/collection.py)."""
import random
from dataclasses import replace
from unittest.mock import Mock

import pytest

from pokesim.policies import kinds
from pokesim.policies.collection import DATA, WORLD, Collection, Draw
from pokesim.policies.navigation import Navigator
from pokesim.strategy_data import MAPS, TOGGLES
from test_rotation_gen1 import postgame
from test_strategy import flags, mon

# The run stands on Route 1, which has no trainer.
NEAR, FAR, SILPH = MAPS['ROUTE_3'], MAPS['ROUTE_20'], MAPS['SILPH_CO_2F']


class Nav(Navigator):
    """Finds each map as many tiles away as ``away`` says, and none of the others."""

    def __init__(self, away):
        super().__init__()
        self.away = away
        self.visits = {(m, 0, 0): 1 for m in WORLD}

    def distance_lookup(self, pos, frame, limit=60000):
        return lambda targets: min((self.away[row[0]] for row in targets if row[0] in self.away), default=None)


def rows(map_id):
    return [row for row in DATA['trainers'] if row['map'] == map_id]


def person(row):
    return next(obj for obj in WORLD[row['map']]['objects'] if obj[4] == row['fragment'])


def run(beaten=(), **changes):
    snapshot = replace(postgame((mon(level=80),)), event_flags=flags(*beaten), **changes)
    collection = Collection()
    collection.observe(snapshot)
    return collection, snapshot


def trips(away, beaten=(), **changes):
    collection, snapshot = run(beaten, **changes)
    draw = Draw(snapshot, Nav(away), None, Mock(return_value=True))
    collection._draw_places(draw, random.Random(0))
    return [project['map'] for project in draw.candidates if project['method'] == 'trainer']


def test_each_map_in_reach_with_a_trainer_left_is_a_trip():
    assert set(trips({NEAR: 40, FAR: 90})) == {NEAR, FAR}
    assert trips({NEAR: 40, FAR: 90}, beaten=[row['flag'] for row in rows(NEAR)]) == [FAR]
    assert trips({FAR: 90}) == [FAR]
    assert trips({}) == []


def test_one_trip_goes_on_until_no_trainer_of_the_map_is_left():
    first, *rest = rows(NEAR)
    trip = {'method': 'trainer', 'map': NEAR}
    view = kinds.View(*run([first['flag']]))
    beside = {tuple(spot[:3]) for row in rest for spot in kinds.approaches_to(NEAR, person(row), person(row)[:2])}
    assert set(kinds.rules('trainer').target(view, trip).targets) == beside
    assert not kinds.rules('trainer').finished(view, trip)
    assert kinds.rules('trainer').finished(kinds.View(*run([row['flag'] for row in rows(NEAR)])), trip)


def test_a_trip_names_one_trainer_for_an_older_version_and_keeps_its_key():
    """Up to 949bfc09 a trip was one trainer's, and a save goes back to it on a rollback."""
    first, second, *_ = rows(NEAR)
    drawn = []
    for beaten in ([], [first['flag'], second['flag']]):
        collection, snapshot = run(beaten)
        draw = Draw(snapshot, Nav({NEAR: 40}), None, Mock(return_value=True))
        collection._draw_places(draw, random.Random(0))
        drawn += [project for project in draw.candidates if project['method'] == 'trainer']
    before, after = drawn
    assert before['flag'] != after['flag'] and before['fragment'] != after['fragment']
    assert all({'flag': trip['flag'], 'fragment': trip['fragment'], 'map': NEAR} in rows(NEAR) for trip in drawn)
    assert before['key'] == after['key'] == f'0:trainer:{NEAR}:'


def test_a_rider_on_cycling_road_is_met_from_above_where_their_body_stops_the_bicycle():
    hill = MAPS['ROUTE_17']
    *others, last = rows(hill)
    view, trip = kinds.View(*run()), {'method': 'trainer', 'map': hill}
    goal = kinds.rules('trainer').target(view, trip)
    assert {spot[3] for spot in goal.approaches} == {'down'} and len(goal.approaches) == len(others)
    # The tile above the last rider is a wall.
    beaten = [row['flag'] for row in others]
    assert kinds.rules('trainer').finished(kinds.View(*run(beaten)), trip)
    assert trips({hill: 5}, beaten) == []


def test_the_rockets_who_left_silph_co_are_no_trip():
    assert trips({SILPH: 5}) == [SILPH]
    assert trips({SILPH: 5}, hidden_objects=b'\xff' * (len(TOGGLES) // 8 + 1)) == []


@pytest.mark.parametrize('place', ['POWER_PLANT', 'CERULEAN_CAVE_B1F', 'SEAFOAM_ISLANDS_B4F', 'LORELEIS_ROOM'])
def test_a_standing_pokemon_and_the_league_are_no_trip(place):
    assert rows(MAPS[place]) and trips({MAPS[place]: 1}) == []
