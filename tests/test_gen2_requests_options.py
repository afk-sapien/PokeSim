"""What the pages offer for a request in Gen II (gen2/request_options.py)."""
from copy import deepcopy
from dataclasses import replace

import pytest

from pokesim import config
from pokesim.gen2 import collection, places, request_options, requests, stones
from pokesim.planning.cost import FRAMES_PER_CATCH
from pokesim.planning.queue import EVOLVE, HUNT, TRAIN
from pokesim.trade.preferences import assign
from tests.game_data import gen2_game
from tests.test_gen2_battle_start import Cartridge
from tests.test_gen2_requests import adventure, key_of, mon

KEYS = ['any', 'shiny', 'dvs2', 'dvs3', 'dvs4']


@pytest.fixture
def gold(monkeypatch):
    monkeypatch.setattr(config, 'EXTRA_STORE_ITEMS', False, raising=False)
    return gen2_game('gold')


def ask(policy, snapshot, kind, **target):
    return policy.request_options(snapshot, kind, target)


def test_a_place_sums_its_rows_by_time_of_day(gold):
    policy, _, _ = adventure(gold)
    found = {place.key: place for place in places.places(policy, 16)}
    route = found[f'grass:{gold.map_ids["ROUTE_29"]}']
    rows = [row for row in gold.encounters if row['species'] == 16 and row['map'] == route.map and row['method'] == 'grass']
    assert route.chances == {time: sum(row['chance'] for row in rows if collection.matching_time(row['time'], time))
                             for time in ('morning', 'day', 'night')}
    assert route.when == 'in the morning and by day' and route.chances['morning'] > max(row['chance'] for row in rows)
    owl = places.places(policy, 163)[0]
    assert owl.when == 'at night' and places.label(gold, owl).endswith(', at night')


def test_every_way_to_meet_a_wild_pokemon_is_a_place(gold):
    policy, _, _ = adventure(gold)
    methods = {place.method for species in gold.species for place in places.places(policy, species)}
    assert methods == {'grass', 'surf', 'old rod', 'good rod', 'super rod', 'headbutt', 'rock smash'}
    # A roaming beast has no place of its own.
    assert not places.places(policy, 243)


def test_a_hunt_lists_its_places_best_first_with_the_frames_of_each_success(gold):
    policy, snapshot, _ = adventure(gold, x=30, y=8)
    got = ask(policy, snapshot, HUNT, species=16)
    assert (got['offered'], got['why'], got['name']) == (True, None, 'Pidgey')
    assert got['success'] == dict.fromkeys(KEYS[1:]) and all(list(row['frames']) == KEYS for row in got['places'])
    ready = [row for row in got['places'] if row['why'] is None]
    assert ready and got['places'][:len(ready)] == ready
    assert [row['frames']['any'] for row in ready] == sorted(row['frames']['any'] for row in ready)
    # The walk, the balls and the catch itself take most of an ordinary hunt.
    assert all(row['frames']['any'] > FRAMES_PER_CATCH for row in ready)
    for row in got['places']:
        frames = [row['frames'][key] for key in ('any', 'dvs2', 'dvs3', 'shiny', 'dvs4')]
        assert frames == sorted(frames)
    # A species already caught and one of another time of day are offered, and one with no place in the wild is not.
    assert ask(policy, snapshot, HUNT, species=163)['offered']
    never = ask(policy, snapshot, HUNT, species=1)
    assert (never['offered'], never['places'], never['why']) == (False, [], places.NOT_WILD)


def test_a_place_that_needs_a_tool_says_so(gold):
    policy, snapshot, _ = adventure(gold)
    why = {row['key'].split(':')[0]: row['why'] for species in (129, 214, 213)
           for row in ask(policy, snapshot, HUNT, species=species)['places']}
    assert why['old_rod'] == 'Needs an Old Rod' and why['surf'] == 'Needs Surf'
    assert why['headbutt_rare'] == 'Needs Headbutt' and why['rock_smash'] == 'Needs Rock Smash'


def test_a_blocked_unown_success_has_its_reason_and_no_frames(gold):
    policy, snapshot, _ = adventure(gold)
    policy.memory = Cartridge(gold, wTimeOfDay=1, wUnlockedUnowns=0b0010)
    got = ask(policy, snapshot, HUNT, species=201)
    row = got['places'][0]
    assert set(row['blocked']) == {'shiny', 'dvs4'} and row['frames']['shiny'] is None and row['frames']['any']
    assert got['success']['shiny'] == row['blocked']['shiny'] and got['success']['dvs2'] is None


def test_a_training_lists_the_levels_ahead_and_what_each_takes(gold, monkeypatch):
    monkeypatch.setattr(request_options, 'site', lambda *args: 'ROUTE_29')
    asked = mon(gold, 16, 45)
    policy, snapshot, _ = adventure(gold, mon(gold, 157, 80), asked, x=30, y=8)
    got = ask(policy, snapshot, TRAIN, key=key_of(snapshot, asked), box=None, position=2)
    assert (got['offered'], got['why'], got['level'], got['evolves']) == (True, None, 45, True)
    assert got['levels'] == [50, 60, 70, 80, 90, 100] and list(got['frames']) == list(map(str, got['levels']))
    assert list(got['frames'].values()) == sorted(got['frames'].values()) and got['frames']['50'] > 0
    young = mon(gold, 16, 7)
    small = replace(snapshot, party=(snapshot.party[0], young))
    assert ask(policy, small, TRAIN, key=key_of(small, young), box=None, position=2)['levels'] == list(range(10, 101, 10))
    done = replace(asked, level=100)
    top = replace(snapshot, party=(snapshot.party[0], done))
    assert not ask(policy, top, TRAIN, key=key_of(top, done), box=None, position=2)['offered']
    monkeypatch.setattr(request_options, 'site', lambda *args: None)
    assert set(ask(policy, snapshot, TRAIN, key=key_of(snapshot, asked), box=None, position=2)['frames'].values()) == {None}


def test_an_evolution_lists_each_target_and_the_ones_only_a_trade_gives(gold):
    gloom, poliwhirl, haunter, pidgey = (mon(gold, species, 30, trainer_id=species) for species in (44, 61, 93, 16))
    leaf = gold.items['LEAF_STONE']
    policy, snapshot, _ = adventure(gold, mon(gold, 157, 80), gloom, poliwhirl, haunter, pidgey, items=((leaf, 1),))
    object.__setattr__(snapshot, 'event', lambda name: True)

    def options(row):
        return ask(policy, snapshot, EVOLVE, key=key_of(snapshot, row), box=None, position=1)
    got = options(gloom)
    assert [(row['into'], row['item'], row['why']) for row in got['choices']] == [
        (45, leaf, None), (182, gold.items['SUN_STONE'], None)]
    assert all(row['frames'] > 0 for row in got['choices']) and got['trade'] == [] and got['offered']
    got = options(poliwhirl)
    assert got['trade'] == ['Politoed'] and got['why'] is None
    assert [(row['name'], row['why'], row['frames']) for row in got['choices']] == [('Poliwrath', stones.NO_SOURCE, None)]
    got = options(haunter)
    assert (got['offered'], got['why'], got['trade'], got['choices']) == (True, request_options.BY_TRADE, ['Gengar'], [])
    got = options(pidgey)
    assert (got['offered'], got['why'], got['choices']) == (False, None, [])


def test_the_named_copy_is_the_one_shown_and_a_gone_one_is_refused(gold):
    asked, other = mon(gold, 16, 45, box=1, position=3), mon(gold, 16, 20, trainer_id=7, box=1, position=4)
    policy, snapshot, _ = adventure(gold, stored=(other, asked))
    got = ask(policy, snapshot, TRAIN, key=key_of(snapshot, asked), box=2, position=4)
    assert got['level'] == 45
    with pytest.raises(ValueError, match=request_options.GONE):
        ask(policy, replace(snapshot, stored=(other,)), TRAIN, key=key_of(snapshot, asked), box=2, position=4)


@pytest.mark.parametrize('fields', [{'level': 60}, {'nick': 'TWO'}, {}])
def test_a_copy_that_cannot_be_told_from_another_is_refused(gold, fields):
    first = mon(gold, 133, 30)
    asked = replace(first, **fields)
    policy, snapshot, _ = adventure(gold, mon(gold, 157, 80), first, asked)
    rows = [row.to_dict(egg_view=True) for row in snapshot.party]
    assign(rows)
    for kind in (TRAIN, EVOLVE):
        got = ask(policy, snapshot, kind, key=rows[2]['trade_key'], box=None, position=3)
        assert (got['offered'], got['why']) == (True, requests.ALIKE)
    alone = replace(snapshot, party=(snapshot.party[0], asked))
    assert ask(policy, alone, TRAIN, key=key_of(alone, asked), box=None, position=2)['why'] is None


def test_asking_changes_nothing_and_draws_no_random_number(gold):
    asked = mon(gold, 44, 45)
    policy, snapshot, _ = adventure(gold, mon(gold, 157, 80), asked)

    def state():
        tables = {name: dict(table) for name, table in policy.monitor_tables.items() if table}
        return (policy.rng.getstate(), deepcopy(policy.collection), tables, policy.requests.queue, dict(policy.requests.waits))
    before = state()
    key = key_of(snapshot, asked)
    for kind, target in ((HUNT, {'species': 16}), (TRAIN, {'key': key}), (EVOLVE, {'key': key})):
        ask(policy, snapshot, kind, **target)
    assert state() == before
