"""How likely a Gen I DV hunt meets a copy that passes. A met copy passes at RARITY_STEP times rarer than the held best."""
import pytest

from pokesim.pcvalue import RARITY_STEP
from pokesim.planning import cost, values
from pokesim.policies import collection
from pokesim.policies.collection import FRAMES_PER_TILE, NO_BETTER, candidate, hunt_bound, hunt_chance, kind_frames
from pokesim.strategy_data import MAPS
from test_collection import sid
from test_rotation_gen1 import PERFECT, hunts
from test_strategy import mon


def test_a_dv_hunt_no_wild_copy_could_pass_is_never_offered():
    common = mon(species=sid(113), level=50, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    perfect = mon(species=sid(16), level=50, trainer_id=2, dvs=PERFECT, hp=100, max_hp=100)
    # A shiny or one on its way to level 100 stays whatever comes in.
    trained = mon(species=sid(19), level=51, trainer_id=3, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    shiny = mon(species=sid(21), level=90, trainer_id=4, dvs=(15, 10, 10, 10, 10), hp=100, max_hp=100)
    skipped = {}
    assert {project['species'] for project in hunts((common, perfect, trained, shiny), skipped)} == {common.species}
    for done in (perfect, trained, shiny):
        assert {why for project, why, _ in skipped.values()
                if project.get('species') == done.species and project['method'] == 'grass'} == {NO_BETTER}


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
    assert hunt_chance(tails, sid(16)) == step
    assert candidate(hunt, 0, tails, set()).value == pytest.approx(
        values.passing_catch(0.4, step) * (1 - (1 - step) ** tries(hunt, 0)))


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


def test_a_hunt_that_rarely_meets_a_passing_copy_is_still_offered(monkeypatch):
    # A turn ends the hunt, so its small chance keeps no other work waiting.
    common = mon(species=sid(113), level=50, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    monkeypatch.setattr(collection, 'hunt_chance', lambda tails, species: 0.000001)
    assert hunts((common,))


def test_a_dv_hunt_whose_species_has_no_dv_tail_is_priced_for_one_met_copy():
    # With no copy held, or no table to rate one, any met copy passes.
    hunt = {'method': 'grass', 'key': 'hunt', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True,
            'dv_hunt': True, 'catch_goal': 1}
    assert candidate(hunt, 0, {}, set()).expected_frames == kind_frames(hunt)
