import json
import random
from collections import Counter
from dataclasses import asdict, replace
from unittest.mock import Mock

from pokesim.policies.battle import choose_battle
from pokesim.planning import values
from pokesim.planning.rotation import KINDS, Rotation
from pokesim.planning.stance import TRAIN
from pokesim.policies.collection import EVOS, Collection, candidate, turn
from pokesim.policies.navigation import Navigator
from pokesim.policies.strategic import StrategicPolicy
from pokesim.policies.team import reserve_to_deposit
from pokesim.ram import StoredMon
from pokesim.strategy_data import ITEMS, MAPS, SPECIES, WORLD
from pokesim.trade.preferences import identity
from test_collection import sid, state
from test_strategy import mon


def individual(level, trainer, species=113):
    return mon(species=sid(species), level=level, trainer_id=trainer, dvs=(15, 1, 3, 5, 7))


def candidates(snapshot):
    c = Collection()
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    c.observe(snapshot)
    return offered(c, snapshot, nav)


def offered(c, snapshot, nav):
    """What the draw offers, as (candidate, project). The first is the pick."""
    options, projects, _, _ = c.offers(snapshot, nav, random.Random(4))
    return [(option, projects[option.key]) for option in options]


def waited(c, kind):
    """Give every other kind of work a turn before, so ``kind`` is next, with no visit to make first."""
    c._visits_ready = lambda draw: []
    c.rotation.turns, c.rotation.last = 1, dict.fromkeys(set(KINDS) - {kind}, 1)


def turns(*projects, tails=None, owned=frozenset(range(1, 152))):
    """The keys of ``projects`` in the order a new rotation gives them, each ten tiles away."""
    works = [turn(project, candidate(project, 10, tails or {}, owned)) for project in projects]
    return [work.item[1]['key'] for work in Rotation().order(works)]


def postgame(**changes):
    return state(map=MAPS['ROUTE_1'], money=100000, hall_of_fame_count=1,
                 owned=frozenset(range(1, 152)),
                 items=tuple((ITEMS[item], 10) for item in ('POKE_BALL', 'OLD_ROD', 'GOOD_ROD', 'SUPER_ROD')),
                 **changes)


PIDGEY, PIDGEOTTO, PIDGEOT = 16, 17, 18
PERFECT = (15,) * 5


def trained_species(*party, demand=(), offered=()):
    """The Pokédex numbers of the training drawn. The owner set the ``offered`` copies to Prefer to trade."""
    snapshot = postgame(party=(individual(100, 1), *party))
    c = Collection()
    c.trade_preferences = lambda: {identity(asdict(mon)): {'state': 'offered'} for mon in offered}
    c.peer_demand = dict(demand)
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    c.observe(snapshot)
    projects = c.offers(snapshot, nav, random.Random(4))[1].values()
    return [SPECIES[p['parent']]['dex'] for p in projects if p['method'] == 'train']


def test_an_early_stage_trains_whatever_the_later_stages_are():
    pidgey = individual(15, 2, PIDGEY)
    for later in (PIDGEOTTO, PIDGEOT):
        assert trained_species(pidgey, replace(individual(100, 3, later), dvs=PERFECT)) == [PIDGEY]


def test_a_copy_offered_or_needed_by_a_linked_game_is_not_trained():
    pidgey = individual(15, 2, PIDGEY)
    assert trained_species(pidgey) == [PIDGEY]
    assert trained_species(pidgey, offered=[pidgey]) == []
    assert trained_species(pidgey, demand={PIDGEY: 1}) == []


def test_a_second_draw_on_the_same_world_walks_no_map_again(monkeypatch):
    """With every species owned, a draw prices a high DV hunt at every place one is found."""
    from pokesim.policies import collection
    walks = []

    class Rows(list):
        def __iter__(self):
            walks.append(1)
            return super().__iter__()

    monkeypatch.setattr(collection, 'WORLD', {map_id: dict(w, tiles=Rows(w['tiles']))
                                              for map_id, w in collection.WORLD.items()})
    snapshot = postgame(party=(individual(100, 1),))
    c = Collection()
    c.observe(snapshot)
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    hunts = [p for p in c.offers(snapshot, nav, random.Random(0))[1].values() if p.get('dv_hunt')]
    first = len(walks)
    c.offers(snapshot, nav, random.Random(0))
    assert hunts and first and len(walks) == first
    route = {'map': MAPS['ROUTE_1'], 'method': 'grass'}
    assert collection.tiles(route)
    monkeypatch.setitem(collection.WORLD, route['map'], dict(collection.WORLD[route['map']], tiles=Rows()))
    assert collection.tiles(route) == ()


def test_one_copy_of_a_species_trains_at_a_time_and_a_copy_at_100_never_stops_it():
    equal = individual(100, 1), individual(95, 2), individual(60, 3)
    for best in equal[1:]:
        party = [replace(mon, dvs=PERFECT) if mon is best else mon for mon in equal]
        rows = candidates(postgame(party=tuple(party)))
        assert [p['initial_level'] for _, p in rows if p['method'] == 'train'] == [best.level]


def test_training_identity_survives_evolution_and_does_not_match_another_copy():
    target = individual(92, 1, 1)
    c = Collection()
    c.project = {'method': 'train', 'parent': target.species, 'family': [target.species],
                 'trainee_key': identity(asdict(target)), 'target_level': 100, 'initial_level': 92}
    restored = Collection()
    restored.load(json.loads(json.dumps(c.state_dict())))
    evolved = replace(target, species=sid(3), nick='EVOLVED')
    snapshot = postgame(party=(individual(100, 2, 3), evolved))
    assert restored.trainee(snapshot, restored.project) == 1
    assert restored.goal(snapshot).title == 'Train EVOLVED to level 100'


def test_exact_boxed_duplicate_is_withdrawn_and_not_its_level100_peer():
    target = individual(92, 1)
    key = identity(asdict(target))
    boxed = StoredMon(4, 1, target.species, 92, 'TARGET', (), 0, target.dvs, (0,) * 5, 1)
    other = replace(boxed, position=0, level=100, nick='OTHER', trainer_id=2)
    snapshot = postgame(party=(individual(100, 3),), active_box=4,
                        stored_details=(other, boxed),
                        stored_pokemon=((4, target.species, 100, 'OTHER'), (4, target.species, 92, 'TARGET')),
                        boxed_pokemon=((target.species, 100), (target.species, 92)))
    policy = StrategicPolicy(1)
    policy.collection.project = {'method': 'train', 'parent': target.species, 'trainee_key': key, 'box': 4, 'target_level': 100}
    policy.goal = policy.collection.goal(snapshot)
    policy.pc.operation = 'withdraw'
    assert policy.goal.key == 'party_collection'
    assert policy.pc.target(snapshot, policy.goal.key, policy.collection.project, {}, policy.collection) == 1
    assert policy.collection.goal(replace(snapshot, stored_pokemon=(), stored_details=())) is None


def test_ambiguous_individuals_are_not_selected_for_training():
    target = individual(92, 1)
    rows = candidates(postgame(party=(target, replace(target))))
    assert not any(p['method'] == 'train' for _, p in rows)


def train(key, level, mastery=True):
    return {'method': 'train', 'key': key, 'initial_level': level,
            'target_level': 100, 'mastery_needed': mastery}


def test_a_missing_level_100_credit_trains_before_a_spare_copy():
    near = {**train('near100', 95), 'parent': sid(17)}
    low = {**train('low', 10), 'parent': sid(20)}
    spare = {**train('spare', 5, mastery=False), 'parent': sid(22)}
    # A partner near 100 needs the least experience, so it goes first among those that waited equally long.
    assert turns(spare, near, low) == ['near100', 'low', 'spare']


def test_completed_reserve_yields_party_space_while_field_move_carrier_stays():
    snapshot = postgame(party=(individual(100, 1), individual(100, 2), individual(70, 3),
                              replace(individual(100, 4), moves=(57,), pp=(15,))))
    assert reserve_to_deposit(snapshot, prefer_completed=True) == 1
    assert reserve_to_deposit(snapshot) == 2


def test_safe_trainee_keeps_experience_instead_of_an_unneeded_level100_switch():
    trainee = individual(90, 1)
    trainee = replace(trainee, hp=200, max_hp=200, defense=200, attack=100, special=100, moves=(33,), pp=(35,))
    veteran = replace(trainee, level=100, attack=400, special=400, trainer_id=2)
    enemy = replace(trainee, level=20, species=sid(16), hp=500, max_hp=500, attack=20, defense=100)
    snapshot = postgame(party=(trainee, veteran), in_battle=1)
    assert choose_battle(snapshot, trainee, enemy, 0).kind == 'switch'
    assert choose_battle(snapshot, trainee, enemy, 0, training_index=0).kind == 'fight'
    unsafe = replace(trainee, hp=1)
    assert choose_battle(replace(snapshot, party=(unsafe, veteran)), unsafe, enemy, 0, training_index=0,
                         kind=TRAIN).kind == 'switch'


def test_an_evolution_for_a_new_entry_goes_before_one_that_only_makes_a_better_copy():
    victreebel = {'method': 'evolve', 'key': 'victreebel', 'species': sid(71)}
    better = {'method': 'evolve', 'key': 'better', 'species': sid(12), 'upgrade_evolution': True}
    assert candidate(better, 0, {}, set()).value == values.SMALL
    assert turns(better, victreebel) == ['victreebel', 'better']


def test_a_partner_with_too_few_attacks_between_heals_is_not_trained():
    from pokesim.policies.collection import can_train
    # Double Slap, 10 uses, is this Chansey's only attack, so it would walk to a Center every few battles.
    chansey = replace(individual(53, 1), moves=(39, 135, 3, 107), pp=(30, 10, 10, 20))
    rows = candidates(postgame(party=(chansey,)))
    assert not [p for _, p in rows if p['method'] == 'train']
    fighter = replace(chansey, moves=(34, 3), pp=(15, 10))
    rows = candidates(postgame(party=(fighter,)))
    assert [p['initial_level'] for _, p in rows if p['method'] == 'train'] == [53]
    assert can_train({'species': 1})


def test_a_climb_is_priced_by_the_experience_it_needs():
    from pokesim.policies.collection import FRAMES_PER_EXPERIENCE, training_frames
    # Dragonair needs 5/4 of the cube of its level in experience.
    dragonair = {**train('dragonair', 50), 'parent': sid(148)}
    pidgeotto = {**train('pidgeotto', 50), 'parent': sid(17)}
    assert training_frames(dragonair) == (5 * 100 ** 3 // 4 - 5 * 50 ** 3 // 4) * FRAMES_PER_EXPERIENCE
    assert turns(dragonair, pidgeotto) == ['pidgeotto', 'dragonair']


def test_training_aims_at_level_100_from_any_level_and_a_better_copy_at_100_does_not_stop_it():
    champion = replace(individual(100, 2), dvs=(15,) * 5)
    for level in (5, 37, 60, 99):
        rows = candidates(postgame(party=(individual(level, 1), champion)))
        projects = [p for _, p in rows if p['method'] == 'train']
        assert [(p['initial_level'], p['target_level']) for p in projects] == [(level, 100)]


def test_a_level_evolution_turn_that_gains_experience_is_progress_not_a_failure():
    dragonair = individual(44, 1, 148)
    c = Collection()
    c.completed_champion = True
    project = {'species': sid(149), 'parent': dragonair.species, 'method': 'evolve',
               'evolution': EVOS[dragonair.species][0], 'box': None,
               'trainee_key': identity(asdict(dragonair)), 'family': [dragonair.species, sid(149)],
               'scoped_partner': True, 'key': 'dragonite'}
    c.project, c.remaining = project, 120
    snapshot = replace(postgame(party=(dragonair,)), owned=frozenset(range(1, 152)) - {149})
    c.observe(replace(snapshot, frame=0))
    stronger = replace(dragonair, experience=dragonair.experience + 5000)
    c.observe(replace(snapshot, frame=120, party=(stronger,)))
    # The experience is progress, so the budget is whole again.
    assert c.project and c.remaining == 180000
    c.remaining = 120
    c.observe(replace(snapshot, frame=240, party=(stronger,)))
    assert c.project is None
    assert c.director.outcomes[-1]['status'] == 'advanced'
    from pokesim.planning.monitor import STAND_DOWNS
    assert 'dragonite' not in c.director.monitor.rows(STAND_DOWNS)
    assert not c.director.waiting('dragonite', c.clock)   # free to take the next turn straight away
