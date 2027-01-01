"""A finished Gold, Silver or Crystal hunts a species of its Pokédex again once it holds no copy, as after the only one
evolved in training (collection.none_held)."""
import json
from types import SimpleNamespace

import pytest

from pokesim.gen2 import collection, jobs
from pokesim.gen2.policy import Goal, Policy
from pokesim.planning.jobs import BREED
from pokesim.planning.rotation import Work
from test_gen2_less_waiting import expedition, lead, mon, snapshot

PIDGEY, PIDGEOTTO, RATTATA, SENTRET, FURRET = 16, 17, 19, 161, 162
WORST = (0,) * 5


@pytest.fixture
def world(data, monkeypatch):
    """(policy, snapshot of) a finished run whose wild has only Pidgey, Rattata and Sentret, one map further each."""
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    monkeypatch.setattr(collection, 'usable', lambda *args: True)
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **options: [(5, 5, 0)])
    monkeypatch.setattr(collection, 'target_expected', lambda *args: 100)
    monkeypatch.setattr(collection, 'encounter_species', lambda policy: frozenset({PIDGEY, RATTATA, SENTRET}))
    monkeypatch.setattr('pokesim.gen2.swarms.left', lambda policy, kind, rows: [
        {'species': species, 'map': place, 'method': 'grass', 'time': 'any', 'chance': 30, 'level': 5}
        for place, species in enumerate((PIDGEY, RATTATA, SENTRET), 1)])
    monkeypatch.setattr(collection, 'hunt', lambda policy, snapshot, Goal: policy.collection['target']['species'])
    policy = expedition(data)
    del policy.pc_rated
    policy.completed, policy.collection['prerequisites'] = {'champion': 1, 'red': 1}, []
    policy.trade_preferences, policy.leaves_wild = (lambda: {}), (lambda *args: False)
    policy.nav = SimpleNamespace(walk=lambda snapshot, place: [0] * place,
                                 regions=SimpleNamespace(route=lambda *args, **options: []))
    return policy, lambda *stored, **fields: SimpleNamespace(**{**vars(snapshot([lead()], stored)), 'in_battle': 0, **fields})


def hunted(policy, state):
    policy.collection['target'] = None
    return collection.pokedex_hunt(policy, state, Goal, 'day')


def test_a_species_with_no_copy_left_is_hunted_again_and_one_held_is_not(world):
    policy, state = world
    assert hunted(policy, state(mon(PIDGEY), mon(RATTATA), mon(SENTRET))) is None
    assert hunted(policy, state(mon(PIDGEY), mon(SENTRET))) == RATTATA


def test_one_at_the_day_care_or_in_an_egg_counts_as_held(world):
    policy, state = world
    assert hunted(policy, state(mon(PIDGEY), mon(SENTRET), daycare=(mon(RATTATA), None))) is None
    assert hunted(policy, state(mon(PIDGEY), mon(SENTRET), mon(RATTATA, egg=True))) is None


def test_it_waits_for_red_and_for_a_place_beside_the_last_one(world):
    policy, state = world
    short = (20,) * 13 + (15,)
    here = mon(PIDGEY), mon(SENTRET)
    # Five places in the party and five in the box, and then one in all.
    assert hunted(policy, state(*here, box_counts=short)) == RATTATA
    full = tuple(mon(157, box=None, level=100, position=place) for place in range(6))
    assert hunted(policy, state(*here, party=full, box_counts=(20,) * 13 + (19,))) is None
    policy.completed = {'champion': 1}
    assert hunted(policy, state(*here)) is None


def test_a_missing_entry_and_a_wish_go_first_and_then_one_without_a_later_stage(world):
    policy, state = world
    # Pidgey is the nearest, and its next stage is held.
    here = state(mon(PIDGEOTTO))
    assert hunted(policy, here) == RATTATA
    missing = state(mon(PIDGEOTTO), owned=set(range(1, 252)) - {SENTRET})
    assert hunted(policy, missing) == SENTRET
    policy.demand = {SENTRET: 1}
    assert hunted(policy, here) == SENTRET


def test_the_species_take_turns(world):
    policy, state = world
    here, found = state(mon(PIDGEOTTO), mon(FURRET)), []
    for _ in range(4):
        species = hunted(policy, here)
        found.append(species)
        goal = SimpleNamespace(species=species, trip=None, map_name='ROUTE_1')
        policy.turns.rotation.begin(policy.turns.work(policy, here, 'catch', 'hunt', goal))
        policy.turns.rotation.stopped = True
    assert found == [RATTATA, PIDGEY, SENTRET, RATTATA]


def test_its_turn_is_a_catch_that_stands_behind_the_missing_entries(world):
    policy, state = world
    goal = SimpleNamespace(species=RATTATA, trip=None, map_name='ROUTE_1')
    here = state(mon(PIDGEY))
    work = policy.turns.work(policy, here, 'catch', 'hunt', goal)
    assert work.item.title == 'Get another Rattata' and not work.first
    assert policy.turns.work(policy, state(owned={PIDGEY}), 'catch', 'hunt', goal).first
    assert jobs.hunt(policy, state(mon(RATTATA)), RATTATA).kind == 'better'


# Two free places, three, and only the last one, with six in the party.
TWO, THREE, LAST = ((20,) * 13 + (20 - free,) for free in (2, 3, 1))


@pytest.mark.parametrize('counts, open_', [(TWO, False), (THREE, True), (LAST, False)])
def test_the_first_place_beside_the_last_one_is_for_a_species_none_is_held_of(world, monkeypatch, counts, open_):
    from pokesim.gen2 import postgame
    from pokesim.gen2.release import keeps_another
    policy, state = world
    monkeypatch.setattr(postgame, 'hunt_balls', lambda *args: 100)
    party = tuple(mon(157, box=None, level=100, position=place) for place in range(6))
    short = state(mon(PIDGEY), mon(SENTRET), party=party, box_counts=counts)
    # The hunts for a second copy, and a better Pidgey that turns up.
    assert [postgame.hunting(policy, short, kind) for kind in ('quality', 'shiny')] == [open_] * 2
    assert keeps_another(policy, short, PIDGEY, dvs=(15, 15, 15, 15, 14)) is open_
    # A Rattata, which none is held of, comes in there, and never on the last place.
    assert (hunted(policy, short) == RATTATA) is (counts != LAST) is keeps_another(policy, short, RATTATA, dvs=WORST)
    policy.demand = {PIDGEY: 1}
    assert keeps_another(policy, short, PIDGEY, dvs=(15, 15, 15, 15, 14)) is (counts != LAST)
    policy.demand = {}
    # With one held of each the second copies have the place again.
    whole = state(mon(PIDGEY), mon(SENTRET), mon(RATTATA), party=party, box_counts=counts)
    assert postgame.hunting(policy, whole) is (counts != LAST)


def test_a_second_copy_still_takes_the_place_of_one_that_goes(world):
    from pokesim.gen2.release import keeps_another
    policy, state = world
    party = tuple(mon(157, box=None, level=100, position=place) for place in range(6))
    spares = [mon(PIDGEY, position=place, level=5, dvs=(place, 2, 2, 2, 2)) for place in range(8)]
    short = state(*spares, mon(SENTRET), party=party, box_counts=TWO)
    assert keeps_another(policy, short, PIDGEY, dvs=(15, 15, 15, 15, 14))


def test_a_species_that_came_back_is_not_hunted_for_a_better_copy_or_a_shiny_for_two_game_days(world, monkeypatch):
    import json

    from pokesim.gen2 import postgame
    from pokesim.gen2.release import keeps_another
    policy, state = world
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {
        species: [{'species': species, 'map': 1, 'method': 'grass', 'time': 'any', 'chance': 30, 'level': 5}]
        for species in (PIDGEY, RATTATA)})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy.clock = 0

    def second():
        """What a hunt for a better copy and one for a shiny may go for."""
        found = set()
        monkeypatch.setattr(postgame, 'nearest', lambda policy, snapshot, kind, rows: found.update(rows))
        postgame.quality(policy, here, 'day')
        better, found = found, set()
        postgame.shiny(policy, here, 'day')
        return better, found
    here = state(mon(PIDGEY), mon(SENTRET))
    collection.note_filled(policy, here)
    here = state(mon(PIDGEY), mon(SENTRET), mon(RATTATA))
    collection.note_filled(policy, here)
    policy.collection = json.loads(json.dumps(policy.collection))
    assert second() == ({PIDGEY}, {PIDGEY})
    # One met by chance is still caught.
    assert keeps_another(policy, here, RATTATA, dvs=(15, 15, 15, 15, 14))
    policy.clock = 48 * 216000
    collection.note_filled(policy, here)
    assert second() == ({PIDGEY, RATTATA}, {PIDGEY, RATTATA}) and not policy.collection['filled']


@pytest.fixture
def after_a_wild_one(world, monkeypatch):
    """(policy, snapshot with FREE places) just after a wild Rattata filled a hole, with Sentret still missing and a pair
    that could breed."""
    policy, state = world
    monkeypatch.setattr('pokesim.gen2.breeding.next_pair', lambda *args: (SENTRET,))
    full = tuple(mon(157, box=None, level=100, position=place) for place in range(6))

    def view(*stored, free=3, **fields):
        return state(mon(PIDGEY), *stored, party=full, box_counts=(20,) * 13 + (20 - free,), **fields)
    policy.partners = ()
    collection.note_filled(policy, view())
    collection.note_filled(policy, view(mon(RATTATA)))
    policy.collection = json.loads(json.dumps(policy.collection))
    return policy, lambda *more, free=3, **fields: view(mon(RATTATA), *more, free=free, **fields)


def fills(policy, here):
    """Whether a Sentret is hunted and whether one met by chance is caught."""
    return hunted(policy, here) == SENTRET, Policy._asked_for(policy, here, SENTRET)


def test_after_a_wild_one_the_next_hole_belongs_to_an_egg(after_a_wild_one):
    policy, view = after_a_wild_one
    assert fills(policy, view(free=3)) == fills(policy, view(free=2)) == (False, False)
    # With a fourth place the egg keeps its three.
    assert fills(policy, view(free=4)) == (True, True)
    policy.turns.rotation.begin(Work(BREED, SENTRET))
    assert fills(policy, view(free=2)) == (True, True)


def test_an_egg_has_a_day_for_its_places_and_only_while_a_pair_can_breed(after_a_wild_one, monkeypatch):
    policy, view = after_a_wild_one
    start = policy.clock
    policy.clock = start + 24 * 216000 - 1
    assert fills(policy, view()) == (False, False)
    policy.clock = start + 24 * 216000
    assert fills(policy, view(free=2)) == (True, True)
    policy.clock = start
    monkeypatch.setattr('pokesim.gen2.breeding.next_pair', lambda *args: None)
    assert fills(policy, view()) == (True, True)


def test_a_missing_entry_and_a_wish_do_not_wait_for_an_egg(after_a_wild_one):
    policy, view = after_a_wild_one
    assert hunted(policy, view(owned=set(range(1, 252)) - {SENTRET})) == SENTRET
    policy.demand = {SENTRET: 1}
    assert fills(policy, view()) == (True, True)


def test_an_egg_has_the_first_hole_and_one_it_brought_leaves_the_next_to_the_wild(world):
    policy, state = world
    here = mon(PIDGEY), mon(SENTRET)
    collection.note_filled(policy, state(*here))
    assert collection.egg_waits(policy)
    policy.turns.rotation.begin(Work(BREED, RATTATA))
    for egg in ((mon(RATTATA, egg=True),), (mon(RATTATA),)):
        collection.note_filled(policy, state(*here, *egg))
    assert str(RATTATA) in policy.collection['filled'] and not collection.egg_waits(policy)


def test_one_back_while_an_egg_waits_does_not_start_its_day_again(after_a_wild_one):
    policy, view = after_a_wild_one
    start = policy.clock
    policy.clock = start + 23 * 216000
    collection.note_filled(policy, view())
    collection.note_filled(policy, view(mon(SENTRET)))
    policy.clock = start + 24 * 216000
    assert not collection.egg_waits(policy)


def test_one_back_after_the_last_place_is_noticed(world):
    policy, state = world
    full = tuple(mon(157, box=None, level=100, position=place) for place in range(6))
    last = state(mon(PIDGEY), mon(SENTRET), party=full, box_counts=(20,) * 13 + (19,))
    policy.turns.rotation.begin(Work(BREED, PIDGEY))
    collection.note_filled(policy, last)
    policy.clock += 24 * 216000
    assert collection.none_held(policy, last) == {} and not collection.egg_waits(policy)
    collection.note_filled(policy, state(mon(PIDGEY), mon(SENTRET), mon(RATTATA), party=full, box_counts=(20,) * 13 + (19,)))
    assert str(RATTATA) in policy.collection['filled'] and collection.egg_waits(policy)


def test_the_battle_takes_the_first_one_it_meets_however_common(world):
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.release import keeps_another
    policy, state = world
    policy.partners = ()
    here, held = state(mon(PIDGEY)), state(mon(RATTATA))
    assert Policy._asked_for(policy, here, RATTATA) and keeps_another(policy, here, RATTATA, dvs=WORST)
    assert not Policy._asked_for(policy, held, RATTATA)
