"""How likely a Gen I DV hunt meets a copy that passes. A met copy passes at RARITY_STEP times rarer than the held best,
and at least as rare as the rarest copy its PC visit would release.
"""
from dataclasses import asdict

import pytest

from pokesim.investment import rarity
from pokesim.pcvalue import RARITY_STEP
from pokesim.planning import cost, values
from pokesim.policies import collection
from pokesim.policies.collection import FRAMES_PER_TILE, NO_BETTER, candidate, hunt_bound, hunt_chance, kind_frames
from pokesim.strategy_data import MAPS
from test_collection import sid
from test_rotation_gen1 import PERFECT, draw, hunts
from test_strategy import mon


def test_a_dv_hunt_no_wild_copy_could_pass_is_never_offered():
    common = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    perfect = mon(species=sid(16), level=100, trainer_id=2, dvs=PERFECT, hp=100, max_hp=100)
    skipped = {}
    assert {project['species'] for project in hunts((common, perfect), skipped)} == {common.species}
    assert {why for project, why, _ in skipped.values()
            if project.get('species') == perfect.species and project['method'] == 'grass'} == {NO_BETTER}


def tries(hunt, travel):
    """The targets a DV hunt's bound holds once the walk of ``travel`` tiles and a catch are paid."""
    each = kind_frames(hunt) - cost.FRAMES_PER_CATCH
    return (hunt_bound(hunt, travel) - travel * FRAMES_PER_TILE - cost.FRAMES_PER_CATCH) / each


def test_a_dv_hunt_is_priced_at_the_chance_a_met_copy_is_kept():
    # F is the chance a kept copy turns up in the targets the bound holds.
    hunt = {'method': 'grass', 'key': 'hunt', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True,
            'dv_hunt': True, 'catch_goal': 1}
    tails = {sid(16): 40.0}
    step = 0.4 / RARITY_STEP

    def priced(chance):
        return pytest.approx(values.passing_catch(0.4, chance) * (1 - (1 - chance) ** tries(hunt, 0)))
    assert hunt_chance(tails, sid(16)) == step
    assert candidate(hunt, 0, tails, set()).value == priced(step)
    # A release bar below the step binds, and one above it changes nothing.
    assert hunt_chance(tails, sid(16), {sid(16): 0.05}) == 0.05
    assert candidate(hunt, 0, tails, set(), bars={sid(16): 0.05}).value == priced(0.05)
    assert candidate(hunt, 0, tails, set(), bars={sid(16): 0.3}).value == priced(step)


def test_a_dv_hunt_is_priced_for_one_copy_that_passes():
    # The hunt pays the targets met until one passes or its bound ends, F over the chance of them. The catch is
    # worth the drop in the species' best tail, times F.
    hunt = {'method': 'grass', 'key': 'hunt', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True,
            'dv_hunt': True, 'catch_goal': 1}
    tails = {sid(16): 40.0}
    step = 0.4 / RARITY_STEP
    each = kind_frames(hunt) - cost.FRAMES_PER_CATCH
    option = candidate(hunt, 5, tails, set())
    full = 1 - (1 - step) ** tries(hunt, 5)
    assert option.expected_frames == pytest.approx(each * full / step + cost.FRAMES_PER_CATCH + 5 * FRAMES_PER_TILE)
    assert option.value == pytest.approx(values.QUALITY * (0.4 - step / 2) * full)
    barred = candidate(hunt, 0, tails, set(), bars={sid(16): 0.05})
    full = 1 - (1 - 0.05) ** tries(hunt, 0)
    assert barred.expected_frames == pytest.approx(each * full / 0.05 + cost.FRAMES_PER_CATCH)


def test_a_hunt_that_rarely_meets_a_passing_copy_is_still_offered(monkeypatch):
    # A turn ends the hunt, so its small chance keeps no other work waiting.
    common = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    monkeypatch.setattr(collection, 'hunt_rating', lambda s, species, rated=None, partner=False: (True, 0.000001))
    assert hunts((common,))


def test_a_dv_hunt_whose_species_has_no_dv_tail_is_priced_for_one_met_copy():
    # With no copy held, or no table to rate one, any met copy passes.
    hunt = {'method': 'grass', 'key': 'hunt', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True,
            'dv_hunt': True, 'catch_goal': 1}
    assert candidate(hunt, 0, {}, set()).expected_frames == kind_frames(hunt)


def test_the_draw_prices_each_hunt_on_its_species_release_bar(monkeypatch):
    common = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    monkeypatch.setattr(collection, 'hunt_rating', lambda s, species, rated=None, partner=False: (True, 0.001))
    options, projects = draw((common,))[:2]
    priced = [option for option in options
              if projects[option.key].get('dv_hunt') and projects[option.key]['species'] == common.species]
    odds = rarity(asdict(common)) * 100 / 100
    assert priced and all(projects[option.key]['hunt_chance'] == 0.001 for option in priced)
    assert all(option.value == pytest.approx(values.passing_catch(odds, 0.001) * projects[option.key]['hunt_F'])
               for option in priced)


def test_the_draw_prices_a_hunt_for_an_unheld_species_on_its_release_bar(monkeypatch):
    # No Pidgey is held, so no tail sets a chance and the release bar alone does.
    common = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    monkeypatch.setattr(collection, 'hunt_rating', lambda s, species, rated=None, partner=False: (True, 0.001))
    projects = draw((common,))[1]
    unheld = [project for project in projects.values()
              if project.get('dv_hunt') and project['species'] == sid(16)]
    assert unheld and all(project['hunt_chance'] == 0.001 for project in unheld)
