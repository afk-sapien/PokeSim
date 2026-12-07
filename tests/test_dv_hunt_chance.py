"""A Gen I DV hunt is offered only while a wild copy could pass the catch rule, and it is priced at the
chance a met copy passes: RARITY_STEP times rarer than the held best, and at least as rare as the rarest
copy its PC visit would release.
"""
from dataclasses import asdict

from pokesim.investment import SEARCH_BUDGET, rarity
from pokesim.pcvalue import RARITY_STEP
from pokesim.planning import values
from pokesim.policies import collection
from pokesim.policies.collection import NO_BETTER, candidate, hunt_chance
from pokesim.strategy_data import MAPS
from test_collection import sid
from test_comeback_hunts import PERFECT, draw, hunts
from test_strategy import mon


def test_a_dv_hunt_no_wild_copy_could_pass_is_never_offered():
    common = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    perfect = mon(species=sid(16), level=100, trainer_id=2, dvs=PERFECT, hp=100, max_hp=100)
    # Spent or not, a species whose held best not even a perfect wild copy would beat is left out.
    for searches in (0, SEARCH_BUDGET):
        skipped = {}
        assert {project['species'] for project in hunts((common, perfect), searches, skipped)} == {common.species}
        reasons = {why for project, why, _ in skipped.values()
                   if project.get('species') == perfect.species and project['method'] == 'grass'}
        assert reasons == {NO_BETTER}


def test_a_dv_hunt_is_priced_at_the_chance_a_met_copy_is_kept():
    hunt = {'method': 'grass', 'key': 'hunt', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True,
            'dv_hunt': True, 'catch_goal': 3}
    tails = {sid(16): 40.0}
    step = 0.4 / RARITY_STEP
    assert hunt_chance(tails, sid(16)) == step
    assert candidate(hunt, 0, tails, False, set()).value == 3 * values.rarer_catch(0.4, step)
    # A release bar below the step binds, and one above it changes nothing.
    assert hunt_chance(tails, sid(16), {sid(16): 0.05}) == 0.05
    assert candidate(hunt, 0, tails, False, set(), bars={sid(16): 0.05}).value == 3 * values.rarer_catch(0.4, 0.05)
    assert candidate(hunt, 0, tails, False, set(), bars={sid(16): 0.3}).value == 3 * values.rarer_catch(0.4, step)


def test_the_draw_prices_each_hunt_on_its_species_release_bar(monkeypatch):
    common = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    monkeypatch.setattr(collection, 'hunt_rating', lambda s, species, rated=None: (True, 0.001))
    options, projects = draw((common,), 0)[:2]
    priced = [option for option in options
              if projects[option.key].get('dv_hunt') and projects[option.key]['species'] == common.species]
    odds = rarity(asdict(common)) * 100 / 100
    assert priced and all(option.value == 3 * values.rarer_catch(odds, 0.001) for option in priced)
