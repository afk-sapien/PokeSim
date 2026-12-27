import json
import random
from collections import Counter
from dataclasses import asdict, replace
from unittest.mock import Mock

from pokesim.policies.battle import choose_battle
from pokesim.planning import values
from pokesim.planning.stance import TRAIN
from pokesim.policies.collection import EVOS, Collection, candidate
from pokesim.policies.director import AdventureDirector
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.policies.team import reserve_to_deposit
from pokesim.ram import StoredMon
from pokesim.strategy_data import ITEMS, MAPS, SPECIES, WORLD
from pokesim.trade.preferences import identity
from test_collection import sid, state
from test_strategy import mon


def individual(level, trainer, species=113):
    return mon(species=sid(species), level=level, trainer_id=trainer, dvs=(15, 1, 3, 5, 7))


def candidates(snapshot, searches=0):
    c = Collection()
    c.quality_searches = {str(mon.species): searches for mon in snapshot.party}
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    c.observe(snapshot)
    c.director.select = Mock(wraps=c.director.select)
    c.choose(snapshot, nav, random.Random(4), Goal('collect_plan', 'Plan', 'Plan'))
    options, projects = c.director.select.call_args.args
    return [(option, projects[option.key]) for option in options]


def pick(*projects, short=False, tails=None, owned=frozenset(range(1, 152))):
    """The director's pick among ``projects`` as the collection prices them, each ten tiles away."""
    options = [candidate(project, 10, tails or {}, short, owned) for project in projects]
    return AdventureDirector.select(options, {project['key']: project for project in projects})['key']


def postgame(**changes):
    return state(map=MAPS['ROUTE_1'], money=100000, hall_of_fame_count=1,
                 owned=frozenset(range(1, 152)),
                 items=tuple((ITEMS[item], 10) for item in ('POKE_BALL', 'OLD_ROD', 'GOOD_ROD', 'SUPER_ROD')),
                 **changes)


PIDGEY, PIDGEOTTO, PIDGEOT = 16, 17, 18
PERFECT = (15,) * 5


def trained_species(*party, demand=(), given=(), offered=(), missing=()):
    """The Pokédex numbers of the training steps drawn for a party led by a level 100 Chansey. A trade would
    hand over the ``given`` copies, the owner set the ``offered`` ones to Prefer to trade, and the ``missing``
    numbers are not registered."""
    snapshot = postgame(party=(individual(100, 1), *party))
    snapshot = replace(snapshot, owned=snapshot.owned - set(missing))
    c = Collection()
    c.trade_preferences = lambda: {identity(asdict(mon)): {'state': 'offered'} for mon in offered}
    c.quality_searches = {str(mon.species): 3 for mon in snapshot.party}
    c.peer_demand = dict(demand)
    c.trade_gives = lambda snapshot: frozenset(identity(asdict(mon)) for mon in given)
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    c.observe(snapshot)
    projects = c.offers(snapshot, nav, random.Random(4))[1].values()
    return [SPECIES[p['parent']]['dex'] for p in projects if p['method'] == 'train']


def test_the_only_copy_of_an_early_stage_is_not_trained_into_a_spare():
    # A Red run trained each early copy into a stage a better copy already held, let it go and caught the next.
    pidgey = individual(15, 2, PIDGEY)
    better = {sid: replace(individual(100, 3, sid), dvs=PERFECT) for sid in (PIDGEOTTO, PIDGEOT)}
    assert trained_species(pidgey) == [PIDGEY]
    assert trained_species(pidgey, better[PIDGEOT]) == []
    # The project ends every ten levels, so a stage on the way counts too.
    assert trained_species(pidgey, better[PIDGEOTTO]) == []
    # A linked adventure that lacks the last stage keeps one more copy of it, so the levels are for the trade.
    assert trained_species(pidgey, better[PIDGEOT], demand={PIDGEOT: 1}) == [PIDGEY]
    # So are those of a copy a trade will hand over.
    assert trained_species(pidgey, better[PIDGEOT], given=[pidgey]) == [PIDGEY]


def test_a_copy_that_leads_to_a_missing_species_trains_past_a_better_copy_on_the_way():
    # The stronger Wartortle is offered for trade, so it never evolves and Squirtle is the way to Blastoise.
    squirtle = individual(14, 2, 7)
    wartortle = replace(individual(30, 3, 8), dvs=PERFECT)
    assert trained_species(squirtle, wartortle, offered=[wartortle]) == []
    assert trained_species(squirtle, wartortle, offered=[wartortle], missing=[9]) == [7]


def test_a_second_draw_on_the_same_world_walks_no_map_again(monkeypatch):
    """With every species owned and no search for a better copy spent, a draw prices a high DV hunt
    at every place one is found. Each hunt walked its map's whole grid for the tiles, every draw."""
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
    # A map swapped for another is read afresh, so a test that swaps the world needs no clearing step.
    route = {'map': MAPS['ROUTE_1'], 'method': 'grass'}
    assert collection.tiles(route)
    monkeypatch.setitem(collection.WORLD, route['map'], dict(collection.WORLD[route['map']], tiles=Rows()))
    assert collection.tiles(route) == ()


def test_completed_equal_potential_partner_prevents_redundant_training():
    rows = candidates(postgame(party=(individual(100, 1), individual(95, 2), individual(60, 3))))
    assert not any(p['method'] == 'train' for _, p in rows)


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
            'target_level': min(100, level - level % 10 + 10), 'mastery_needed': mastery}


REPEAT = {'method': 'grass', 'key': 'repeat', 'species': sid(16), 'map': 12, 'repeat': True}
MONEY = {'method': 'rematch', 'key': 'money'}


def test_director_prioritizes_training_but_keeps_other_activities():
    rows = [train('near100', 95), train('low', 10), REPEAT, MONEY]
    # A low partner's step needs the least experience, so it buys the most of the climb per frame.
    assert pick(*rows) == 'low'
    # A hunt for another copy waits for training toward a level 100 credit, however long the climb.
    assert pick(rows[0], REPEAT, MONEY) == 'near100' and pick(*rows[1:]) == 'low'
    assert pick(REPEAT, MONEY) == 'repeat'
    # Once the family has its credit, training is filler and the hunt goes first.
    assert pick(train('done', 50, mastery=False), REPEAT) == 'repeat'
    # A rematch only gets a turn when money is short or nothing else is on offer.
    assert pick(train('low', 10), MONEY) == 'low' and pick(MONEY) == 'money'
    assert pick(*rows, short=True) == 'money'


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
    # Training goals fight on, so a worn party switches rather than running (planner design S5).
    assert choose_battle(replace(snapshot, party=(unsafe, veteran)), unsafe, enemy, 0, training_index=0,
                         kind=TRAIN).kind == 'switch'


def test_a_new_pokedex_entry_comes_before_the_level_100_grind():
    # Two adventures spent most of 400 game hours training in Pokémon Mansion while 27 entries they
    # could have had, most of them one evolution away, went missing.
    victreebel = {'method': 'evolve', 'key': 'victreebel'}
    tauros = {'method': 'safari', 'key': 'tauros', 'species': sid(128), 'map': 220}
    assert pick(train('grind', 59), victreebel, tauros, MONEY) == 'tauros'
    assert pick(train('grind', 59), victreebel, MONEY) == 'victreebel'
    # An evolution that only improves a registered species is no new entry, so the last level to a
    # level 100 credit leads again.
    better = {'method': 'evolve', 'key': 'better', 'upgrade_evolution': True}
    assert candidate(better, 0, {}, False, set()).value == values.SMALL
    assert pick(train('grind', 99), better, REPEAT) == 'grind'


def test_a_partner_with_too_few_attacks_between_heals_is_not_trained():
    from pokesim.policies.collection import can_train
    # Double Slap, 10 uses, was a Red Chansey's only attack, and it walked to the Pokémon Center
    # a hundred times in one training step.
    chansey = replace(individual(53, 1), moves=(39, 135, 3, 107), pp=(30, 10, 10, 20))
    rows = candidates(postgame(party=(chansey,)), searches=3)
    assert not [p for _, p in rows if p['method'] == 'train']
    fighter = replace(chansey, moves=(34, 3), pp=(15, 10))
    rows = candidates(postgame(party=(fighter,)), searches=3)
    assert [p['initial_level'] for _, p in rows if p['method'] == 'train'] == [53]
    assert can_train({'species': 1})


def test_a_step_is_priced_by_the_experience_it_needs():
    from pokesim.policies.collection import FRAMES_PER_EXPERIENCE, training_frames
    # Red trained a level 50 Dragonair on Route 23 ahead of level 25 partners, since a flat price per
    # level made its step look as cheap, and it walked to the Pokémon Center every few battles.
    dragonair = {**train('dragonair', 50), 'parent': sid(148)}
    pidgeotto = {**train('pidgeotto', 25), 'parent': sid(17)}
    assert training_frames(dragonair) == (5 * 60 ** 3 // 4 - 5 * 50 ** 3 // 4) * FRAMES_PER_EXPERIENCE
    assert training_frames(dragonair) > 4 * training_frames(pidgeotto)
    assert pick(dragonair, pidgeotto) == 'pidgeotto'


def test_the_party_trainee_trains_before_a_boxed_one_comes_out():
    from pokesim.policies.collection import party_first
    # After step 5 Yellow withdrew a new low level partner every few minutes, since its step needs
    # little experience, and each swap took a PC trip the price did not show.
    party = {**train('party', 60), 'parent': sid(17)}
    boxed = {**train('boxed', 5), 'parent': sid(17), 'box': 3}
    rows = (party, boxed, REPEAT)
    projects = {row['key']: row for row in rows}

    def chosen(*rows):
        options = party_first([candidate(row, 10, {}, False, frozenset(range(1, 152))) for row in rows], projects)
        return AdventureDirector.select(options, projects)['key']
    assert pick(party, boxed) == 'boxed'
    assert chosen(party, boxed, REPEAT) == 'party'
    # With no trainee in the party the boxed one comes out as before.
    assert chosen(boxed, REPEAT) == 'boxed'
    # A boxed trainee short of a level 100 credit still beats a party trainee whose family has its credit.
    done = {**train('done', 60, mastery=False), 'parent': sid(17)}
    projects['done'] = done
    assert chosen(done, boxed) == 'boxed'


def test_training_climbs_in_steps_of_ten_and_resumes_from_where_it_stopped():
    """A finished step re-enters selection aiming ten higher, not at 100 again."""
    for level, expected in ((37, 40), (40, 50), (60, 70), (95, 100), (99, 100)):
        rows = candidates(postgame(party=(individual(level, 1),)), searches=3)
        projects = [p for _, p in rows if p['method'] == 'train']
        assert [p['target_level'] for p in projects] == [expected], (level, projects)


def test_a_missing_species_always_wins_over_hunts_rematches_and_the_grind():
    # Red and Blue passed 1,500 game hours with Dragonite one evolution away: DV hunts, rematches
    # and the variety rule kept taking turns from the Dragonair.
    rows = [{'method': 'evolve', 'key': 'dragonite'}, train('grind', 90),
            {'method': 'safari', 'key': 'hunt', 'species': sid(128), 'map': 220, 'repeat': True, 'dv_hunt': True},
            MONEY]
    assert pick(*rows, tails={sid(128): 100}) == 'dragonite'
    # Money still comes first when it has run out.
    assert pick(*rows, short=True) == 'money'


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
    # The experience is progress, so the budget is whole again. It runs out once no more comes.
    assert c.project and c.remaining == 180000
    c.remaining = 120
    c.observe(replace(snapshot, frame=240, party=(stronger,)))
    assert c.project is None
    assert c.director.outcomes[-1]['status'] == 'advanced'
    from pokesim.planning.monitor import STAND_DOWNS
    assert 'dragonite' not in c.director.monitor.rows(STAND_DOWNS)
    assert not c.director.waiting('dragonite', c.clock)   # free to take the next turn straight away
