"""A Red, Blue or Yellow hunt for a field-move partner with no ball the battle throws buys some, or goes on and says so."""
from dataclasses import replace

import pytest

from pokesim.policies import collection
from pokesim.policies.collection import LEGENDARY_BALL, SPARE_BALL, legendary_project, source_requires
from pokesim.policies.progression import teaching_goal
from pokesim.policies.shopping import ShoppingController
from pokesim.policies.strategic import StrategicPolicy
from pokesim.strategy_data import ITEMS, MAPS, SPECIES
from test_entry_fee import plan
from test_strategy import flags, mon, snap

RATTATA = next(sid for sid, row in SPECIES.items() if row.get('name') == 'RATTATA')


def bag(*rows):
    return tuple((ITEMS[name], count) for name, count in rows)


def hunting(*rows, money=100, **changes):
    """A run on Route 6 whose team cannot learn Cut, and the hunt for a partner that can."""
    values = dict(map=MAPS['ROUTE_6'], x=5, y=5, money=money, badges=3, party=(mon(species=RATTATA, level=20),),
                  items=bag(('HM01', 1), ('POTION', 3), *rows), event_flags=flags('EVENT_GOT_POKEDEX'))
    state = snap(**{**values, **changes})
    goal = teaching_goal('teach_cut', 'Teach Cut', 'Open the route', state)
    assert goal.key == 'catch_cut'
    return state, goal


def test_the_master_ball_is_no_ball_for_a_partner():
    state, hunt = hunting(('MASTER_BALL', 1), money=3000, map=MAPS['MT_MOON_B1F'])
    shop = ShoppingController()
    assert plan(shop, state, hunt).goal.key == 'restock'
    mart = replace(state, map=MAPS['VERMILION_MART'], x=2, y=5)
    assert shop.step(mart, 'restock', None).request[:2] == ('buy', ITEMS['POKE_BALL'])


@pytest.mark.parametrize('balls, named', [(0, True), (3, False)])
def test_a_partner_hunt_nothing_can_arm_goes_on_and_says_so(balls, named):
    state, hunt = hunting(*((('POKE_BALL', balls),) if balls else ()))
    room, x, y = next(spot for spot in hunt.targets if spot[0] == MAPS['ROUTE_6'])
    state = replace(state, x=x, y=y)
    policy = StrategicPolicy(1)
    policy.goal = teaching_goal('teach_cut', 'Teach Cut', 'Open the route', state)
    policy.nav.update_story(state)
    policy._overworld(state, bytearray(65536))
    assert policy.goal.key == 'catch_cut'
    assert ('no ball' in policy.mode) is named


def test_every_standing_encounter_that_is_no_legend_asks_for_a_ball_the_battle_throws():
    # Voltorb and Electrode of the Power Plant are hunted in its wild encounters, never as standing ones.
    policy = StrategicPolicy(1)
    for version in collection.DATA['versions']:
        policy.collection.version = version
        rows = [row for found in policy.collection.sources().values() for row in found if row['method'] == 'static']
        assert any(row['fragment'] == 'SNORLAX' for row in rows)
        for row in rows:
            assert (LEGENDARY_BALL if legendary_project(row) else SPARE_BALL) in source_requires(row, False).conditions
        assert not any(row['fragment'].startswith(('VOLTORB', 'ELECTRODE')) for row in rows)
