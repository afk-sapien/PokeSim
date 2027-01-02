"""A finished Red, Blue or Yellow run also evolves Pokémon it has to spare (policies/collection.py)."""
import random
from dataclasses import asdict, replace

import pytest

from pokesim.planning import jobs
from pokesim.planning.goals import GoalRun
from pokesim.planning.rotation import Rotation, Work
from pokesim.policies import collection as gen1, kinds
from pokesim.policies.collection import turn, turn_kind
from pokesim.policies.ledger import funds_needed
from pokesim.ram import StoredMon
from pokesim.strategy_data import ITEMS, PRICES
from pokesim.trade.preferences import identity
from test_collection import sid
from test_rotation_gen1 import done

PIDGEY, PIDGEOTTO, VULPIX, CLEFAIRY, CATERPIE, METAPOD = (sid(number) for number in (16, 17, 37, 35, 10, 11))
FIRE, MOON = ITEMS['FIRE_STONE'], ITEMS['MOON_STONE']


def boxed(species, position, level=15, dvs=(5, 5, 5, 5, 5)):
    return StoredMon(0, position, species, level, '', (33, 0, 0, 0), level ** 3, dvs, (0,) * 5, 7, pp=(35, 0, 0, 0))


def key_of(mon):
    return identity(asdict(mon))


def two(species=PIDGEY, **first):
    """A copy and the better one that stays."""
    return boxed(species, 0, **first), boxed(species, 1, level=40, dvs=(13,) * 5)


def spares(*mons, items=(), change=None, collection=None, **state):
    """The spare evolutions a run with ``mons`` in the PC draws. ``change`` goes to the PC entry of the first one."""
    c, s, nav = done(**state)
    s = replace(s, items=(*s.items, *items), stored_details=mons,
                stored_pokemon=tuple((mon.box, mon.species, mon.level, mon.nick) for mon in mons),
                box_counts=(len(mons),) + (0,) * 11)
    rate = c.pc_rated

    def rated(snapshot, extra=()):
        rows = rate(snapshot, extra)
        if change:
            row = next(row for row in rows if row.entry.slot == (0, 0))
            row.entry = replace(row.entry, **change)
        return rows
    c.pc_rated = rated
    for key, value in (collection or {}).items():
        setattr(c, key, value)
    found = c.offers(s, nav, random.Random(0))[1].values()
    return [project for project in found if project['method'] == 'evolve' and project.get('spare')]


def test_a_copy_past_the_first_evolves_though_every_entry_is_owned():
    copy, best = two()
    project, = spares(copy, best)
    assert (project['parent'], project['species'], project['trainee_key']) == (PIDGEY, PIDGEOTTO, key_of(copy))
    assert turn_kind(project) == jobs.EVOLVE
    assert spares(boxed(PIDGEY, 0)) == []


@pytest.mark.parametrize('change', [{'locked': True}, {'role': True}, {'friend': True}, {'requested': 'release'}])
def test_a_pokemon_somebody_counts_on_does_not_evolve(change):
    assert spares(*two(), change=change) == []


@pytest.mark.parametrize('dvs', [(10,) * 5, (15,) * 5])
def test_a_shiny_and_a_perfect_one_do_not_evolve(dvs):
    kept = boxed(PIDGEY, 0, dvs=dvs)
    assert key_of(kept) not in [project['trainee_key'] for project in spares(kept, boxed(PIDGEY, 1, level=40, dvs=(13,) * 5))]


def test_a_league_winner_and_the_pokemon_of_a_next_turn_do_not_evolve():
    key = key_of(two()[0])
    assert spares(*two(), collection={'league_appearances': {key: 1}}) == []
    training = {'method': 'train', 'trainee_key': key, 'parent': PIDGEY}
    assert spares(*two(), collection={'ranking': [training]}) == []


def test_a_level_100_copy_stays_as_it_is():
    best = boxed(VULPIX, 1, level=100, dvs=(13,) * 5)
    assert len(spares(boxed(VULPIX, 0, level=99), best)) == 1
    assert spares(boxed(VULPIX, 0, level=100), best) == []


def test_a_species_a_linked_game_lacks_does_not_evolve():
    assert spares(*two(), collection={'peer_demand': {16: 1}}) == []


def test_only_an_evolution_without_a_new_entry_counts_as_a_third_training_turn():
    project, = spares(*two())
    assert turn(project).third and not turn({**project, 'upgrade_evolution': False}).third


def after_a_turn(species):
    """The rotation of a run whose latest turn evolved a Pokémon into ``species``, and then one of another kind."""
    rotation = Rotation()
    for work in (Work(jobs.EVOLVE, species), Work(jobs.EXPLORE, 'somewhere')):
        rotation.begin(work)
        rotation.stopped = True
    return rotation


def test_the_spares_take_turns_by_the_form_that_waited_longest():
    near, far = two(level=17), (boxed(VULPIX, 2, level=5), boxed(VULPIX, 3, level=40, dvs=(13,) * 5))
    turns = {'items': ((FIRE, 1),)}
    first, = spares(*near, *far, **turns)
    second, = spares(*near, *far, **turns, collection={'rotation': after_a_turn(first['species'])})
    assert {first['parent'], second['parent']} == {PIDGEY, VULPIX}


def test_a_spare_whose_form_is_held_at_level_100_comes_last():
    near, far = two(level=17), (boxed(CATERPIE, 2, level=3), boxed(CATERPIE, 3, level=40, dvs=(13,) * 5))
    raised = boxed(METAPOD, 4, level=100, dvs=(15, 15, 15, 15, 14)), boxed(METAPOD, 5, level=100, dvs=(14,) * 5)
    waited = {'rotation': after_a_turn(PIDGEOTTO)}
    assert [project['parent'] for project in spares(*near, *far, collection=waited)] == [CATERPIE]
    assert [project['parent'] for project in spares(*near, *far, *raised, collection=waited)] == [PIDGEY]


def test_a_spare_begun_is_finished_before_another_starts():
    far = boxed(PIDGEY, 0, level=5), boxed(PIDGEY, 1, level=40, dvs=(13,) * 5)
    near = boxed(VULPIX, 2), boxed(VULPIX, 3, level=40, dvs=(13,) * 5)
    assert [project['parent'] for project in spares(*far, *near)] == [VULPIX]
    assert [project['parent'] for project in spares(*far, *near, collection={'begun_spare': key_of(far[0])})] == [PIDGEY]


def test_the_spare_begun_goes_on_from_the_party_and_after_a_reload():
    c, s, nav = done()
    raised = replace(s.party[0], species=PIDGEY, level=15, experience=15 ** 3, dvs=(5,) * 5)
    stays = boxed(PIDGEY, 0, level=40, dvs=(13,) * 5)
    s = replace(s, party=(*s.party[1:], raised), stored_details=(stays,), box_counts=(1,) + (0,) * 11,
                stored_pokemon=((0, PIDGEY, 40, ''),))
    found = lambda c: [project for project in c.offers(s, nav, random.Random(0))[1].values() if project.get('spare')]
    assert found(c) == []
    c.begun_spare = key_of(raised)
    again = gen1.Collection()
    again.load(c.state_dict())
    again.completed_champion = True
    for one in (c, again):
        project, = found(one)
        assert project['trainee_key'] == key_of(raised) and project['box'] is None


def raised_past_the_other():
    """The one begun, back in a box as the best copy of its species, and the copy it passed."""
    return boxed(PIDGEY, 0, level=17, dvs=(9,) * 5), boxed(PIDGEY, 1, level=5, dvs=(3,) * 5)


def test_the_spare_begun_goes_on_from_a_box_though_its_levels_made_it_the_best_copy():
    begun, other = raised_past_the_other()
    assert [project['trainee_key'] for project in spares(begun, other)] != [key_of(begun)]
    project, = spares(begun, other, collection={'begun_spare': key_of(begun)})
    assert project['trainee_key'] == key_of(begun)


@pytest.mark.parametrize('change', [{'locked': True}, {'role': True}, {'friend': True}, {'requested': 'release'}])
def test_the_spare_begun_stops_for_whoever_counts_on_it(change):
    begun, other = raised_past_the_other()
    collection = {'begun_spare': key_of(begun)}
    assert key_of(begun) not in [project['trainee_key'] for project in spares(begun, other, change=change, collection=collection)]
    assert spares(begun, other, collection={**collection, 'peer_demand': {16: 1}}) == []
    top = replace(begun, level=100, experience=100 ** 3)
    assert key_of(top) not in [project['trainee_key'] for project in spares(top, other, collection={'begun_spare': key_of(top)})]


def test_a_spare_begun_that_only_rode_along_is_no_league_member():
    """The party of a rematch counts as its team, and a spare waits in the party between its turns."""
    c, s, _ = done()
    rider = replace(s.party[0], species=PIDGEY, level=15, experience=15 ** 3, dvs=(5,) * 5)
    s = replace(s, party=(s.party[0], rider))
    c.begun_spare = key_of(rider)
    member = key_of(s.party[0])
    c.league_rotation_goal(s, {'league_rotation': True, 'trainee_key': member, 'parent': s.party[0].species,
                               'family': [s.party[0].species], 'scoped_partner': True, 'box': None})
    assert c.league_appearances == {member: 1}
    assert set(c.league_rotation(s, {}, {})) == {member}


def test_a_turn_evolves_one_spare():
    c, _, _ = done()
    c.project = GoalRun.start({**spares(*two())[0], 'initial_owned': []}, kinds.rules('evolve'))
    c.rotation.begin(turn(c.project))
    assert not c.rotation.over
    c._end_project(c.project, True)
    assert c.rotation.over


def test_a_stone_comes_from_the_bag_or_from_money_no_league_run_has_to_replace():
    assert len(spares(*two(VULPIX))) == 1
    need = funds_needed(done()[1]) + PRICES[FIRE]
    assert len(spares(*two(VULPIX), money=need)) == 1
    assert spares(*two(VULPIX), money=need - 1) == []
    assert len(spares(*two(VULPIX), money=need - 1, items=((FIRE, 1),))) == 1
    assert spares(*two(CLEFAIRY)) == []
    assert len(spares(*two(CLEFAIRY), items=((MOON, 1),))) == 1
