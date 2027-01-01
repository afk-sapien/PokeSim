"""A finished Red, Blue or Yellow run visits the Safari Zone as a turn of its own: one paid entry, played to its end."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokecore.gen1 import W_SAFARI_STEPS
from pokesim.planning import jobs, rotation
from pokesim.policies import collection, kinds
from pokesim.policies import jobs as gen1_jobs
from pokesim.policies.collection import DATA, Collection, Draw
from pokesim.policies.strategic import StrategicPolicy
from pokesim.screen import Screen
from pokesim.strategy_data import MAPS
from test_rotation_gen1 import anywhere, postgame
from test_strategy import flags, menu, mon

EAST = MAPS['SAFARI_ZONE_EAST']
VISIT = {'method': 'safari_visit', 'map': EAST, 'key': '0:safari_visit:217:'}
INSIDE = flags('EVENT_GOT_POKEDEX', 'EVENT_IN_SAFARI_ZONE')
OUTSIDE = flags('EVENT_GOT_POKEDEX')


def living(map_id=EAST):
    """The species that live in an area."""
    return sorted(int(number) for number, rows in DATA['versions']['red'].items()
                  if any(row['method'] == 'safari' and row['map'] == map_id for row in rows))


def run(**changes):
    snapshot = replace(postgame((mon(level=80),)), **{'event_flags': OUTSIDE, 'box_counts': (0,) * 12, **changes})
    c = Collection()
    c.completed_champion = True
    return c, snapshot


def drawn(better=False, monkeypatch=None, demand=None, **changes):
    c, snapshot = run(**changes)
    c.demand = lambda: demand or {}
    c.keeps_worst_copy = Mock(return_value=True)
    monkeypatch.setattr(collection, 'catch_worth', lambda *args, **options: SimpleNamespace(keep=better))
    draw = Draw(snapshot, anywhere(), {}, Mock(return_value=()))
    c._draw_sources(draw)
    return draw.candidates


def twice(species):
    return tuple((0, one, 25, '') for one in species for _ in range(2))


def visits(rows):
    return {row['map']: row for row in rows if row['method'] == 'safari_visit'}


def test_the_visit_is_offered_only_for_something_worth_catching(monkeypatch):
    here = {one for name in ('EAST', 'NORTH', 'WEST', 'CENTER') for one in living(MAPS[f'SAFARI_ZONE_{name}'])}
    full = twice(here)
    assert visits(drawn(monkeypatch=monkeypatch, stored_pokemon=full)) == {}
    # A species with one copy left has no spare to trade.
    one = living()[0]
    short = tuple(row for row in full if row[1] != one) + ((0, one, 25, ''),)
    found = visits(drawn(monkeypatch=monkeypatch, stored_pokemon=short))
    assert EAST in found and not found[EAST]['needed_capture']
    # The boxes keep their free places.
    assert visits(drawn(monkeypatch=monkeypatch, stored_pokemon=short, box_counts=(20,) * 11 + (19,))) == {}
    # Another game's wish and a missing entry go first inside the kind.
    asked = visits(drawn(monkeypatch=monkeypatch, stored_pokemon=full, demand={collection.dex(one): 1}))
    assert asked[EAST]['needed_capture'] and collection.turn(asked[EAST]).first
    # A better copy starts none, nor a hunt of its own there.
    rows = drawn(better=True, monkeypatch=monkeypatch, stored_pokemon=full)
    assert not [row for row in rows if row['method'] in ('safari', 'safari_visit') and not row.get('shiny')]
    # Without the places for a visit, the hunt stays, so a full PC does not end the Safari Zone.
    crowded = drawn(better=True, monkeypatch=monkeypatch, stored_pokemon=full, party=(mon(level=80),) * 6,
                    boxed_pokemon=((0, 25, ''),) * 18, box_counts=(18,) + (20,) * 11)
    assert not visits(crowded) and [row for row in crowded if row['method'] == 'safari' and not row.get('shiny')]
    assert visits(drawn(monkeypatch=monkeypatch, stored_pokemon=short, money=700)) == {}


@pytest.mark.parametrize('boxes, offered, switch', [
    ((9,), True, False), ((10,), False, False), ((18,) * 6, True, False), ((18, 18, 19), False, False), ((18, 11), True, True),
    ((15, 10), True, False), ((19,) * 11, True, False)])
def test_a_visit_needs_eleven_free_places_and_opens_the_box_with_the_most_before_it_pays(monkeypatch, boxes, offered, switch):
    counts = (*boxes, *(20,) * (12 - len(boxes)))
    room = dict(party=(mon(level=80),) * 6, active_box=0, box_counts=counts, boxed_pokemon=((16, 5),) * counts[0])
    full = twice({one for name in ('EAST', 'NORTH', 'WEST', 'CENTER') for one in living(MAPS[f'SAFARI_ZONE_{name}'])})
    rows = drawn(better=True, monkeypatch=monkeypatch, stored_pokemon=full[1:], **room)
    assert bool(visits(rows)) == offered
    # With no visit, the hunts for a better copy stay.
    assert bool([row for row in rows if row['method'] == 'safari' and not row.get('shiny')]) == (not offered)
    policy = StrategicPolicy(7)
    c, snapshot = run(map=MAPS['FUCHSIA_CITY'], **room)
    policy.collection = c
    monkeypatch.setattr(policy, '_release_target', lambda s: None)
    monkeypatch.setattr(policy, 'release_pending', lambda s: False)
    for project, asked in ((dict(VISIT), switch), ({**VISIT, 'entered': True}, False)):
        c.project, choice = project, Mock()
        policy._make_room(snapshot, choice)
        assert choice.offer.called == asked
        if asked:
            assert choice.offer.call_args[0][0].key == 'party_box'
            assert policy.pc.box_target(snapshot, 'party_box', project, {}) == 1


def test_a_visit_lasts_one_paid_entry():
    c, snapshot = run()
    c.project = dict(VISIT)
    rules = kinds.rules('safari_visit')
    assert not rules.finished(kinds.View(c, snapshot), c.project)
    assert not rules.finished(kinds.View(c, replace(snapshot, event_flags=INSIDE)), c.project)
    # The balls or the steps ran out and the game ended the entry at the gate.
    assert rules.finished(kinds.View(c, snapshot), c.project)


def test_nothing_cuts_into_a_paid_entry():
    assert collection.leaves_for_visit(VISIT)
    assert not collection.leaves_for_visit({**VISIT, 'entered': True})
    c, snapshot = run()
    c.requests = Mock(side_effect=AssertionError('a request waits for the end of the entry'))
    c.project = {**VISIT, 'entered': True}
    assert c.pick_request(snapshot, None) is None


@pytest.mark.parametrize('entered, boxed, leaves', [(False, 19, True), (True, 19, False), (True, 20, True)])
def test_the_box_is_changed_only_once_no_catch_has_a_place(entered, boxed, leaves):
    policy = StrategicPolicy(7)
    c, snapshot = run(map=EAST, party=(mon(level=80),) * 6, active_box=0, box_counts=(boxed,) + (0,) * 11,
                      boxed_pokemon=tuple(mon(level=5) for _ in range(boxed)))
    policy.collection = c
    c.project = {**VISIT, 'entered': entered}
    choice = Mock()
    policy._make_room(snapshot, choice)
    assert choice.offer.called == leaves


def test_the_turn_ends_with_its_entry_and_another_kind_comes_next():
    turns, visit = rotation.Rotation(), collection.turn(VISIT)
    turns.begin(visit)
    turns.charge(rotation.TURN * 2)
    assert visit.kind == jobs.SAFARI and not turns.over
    assert turns.order([visit, rotation.Work(jobs.TRAIN, 7)])[0].kind == jobs.TRAIN
    turns.steer({'op': jobs.SKIP, 'turn': visit.name, 'running': True})
    assert turns.over


def test_the_page_names_the_visit():
    assert gen1_jobs.job(VISIT, set()).title == 'Visit the Safari Zone'


def test_a_visit_catches_one_the_pc_would_let_go_and_leaves_the_rest(monkeypatch):
    """Not the species of the last visit, so visits differ. With a missing species in the area the balls wait for it."""
    one, other = living()[:2]
    policy, keeps = StrategicPolicy(7), Mock(return_value=False)
    c, _ = run()
    policy.collection = c
    c.repeat_target = Mock(return_value=None)
    monkeypatch.setattr(policy, '_keeps', lambda *args: keeps)
    memory = menu({12: 'BALL', 14: 'ROCK'}, (1, 12), top=(1, 12))

    def inside(*held, **changes):
        return run(map=EAST, event_flags=INSIDE, stored_pokemon=tuple((0, sid, 25, '') for sid in held), **changes)[1]

    def throws(species, *held, **changes):
        snapshot = inside(*held, enemy_species=species, enemy_level=25, in_battle=1, **changes)
        return policy._dispatch(snapshot, Screen(memory), 'safari', memory)[0].button == 'a'
    c.project = {**VISIT, 'entered': True, 'needed_capture': True}
    assert not throws(one, one, other)
    c.project = {**VISIT, 'entered': True, 'needed_capture': False}
    # The last place inside waits for a better one until the steps run out, since a visit without a place ends.
    for steps, last in ((101, False), (100, True)):
        memory[W_SAFARI_STEPS + 1] = steps
        room = dict(party=(mon(level=80),) * 6, boxed_pokemon=((0, 25),) * 19)
        assert throws(one, one, other, enemy_shiny=True, **room)
        assert throws(one, one, other, **room) == last
    assert throws(one, one, other) and throws(one, one, other)       # a ball that missed
    assert throws(other, one, other)                                 # the first one fled
    assert not throws(one, one, other, other) and not throws(other, one, other, other)
    keeps.return_value = True
    assert throws(one, one, other, other)
    keeps.return_value = False
    c._keep_plain(c.project, inside(one, other, other))
    policy.collection = c = Collection()
    c.load({'last_plain': other})
    c.repeat_target = Mock(return_value=None)
    c.project = {**VISIT, 'entered': True, 'needed_capture': False}
    assert not throws(other, one, other) and throws(one, one, other)


def test_the_species_of_a_visit_is_in_the_save():
    one = living()[0]
    c, snapshot = run(stored_pokemon=((0, one, 25, ''),) * 2)
    c._keep_plain({**VISIT, 'plain': [one, 2]}, snapshot)            # it fled
    assert c.state_dict()['last_plain'] is None
    c._keep_plain({**VISIT, 'plain': [one, 1]}, snapshot)
    again = Collection()
    again.load(c.state_dict())
    assert again.last_plain == one


def test_the_walk_goes_to_the_grass_of_the_area():
    c, snapshot = run()
    goal = kinds.rules('safari_visit').target(kinds.View(c, snapshot), VISIT)
    assert goal.title == 'Visit the Safari Zone' and {spot[0] for spot in goal.targets} == {EAST}
