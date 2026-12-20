"""A Gen I DV hunt is offered only while a wild copy could pass the catch rule and its chance of a passing
copy inside its budget is above PASS_FLOOR. It hunts one copy that passes, each met copy passing at RARITY_STEP
times rarer than the held best, and at least as rare as the rarest copy its PC visit would release. The next
hunt is priced against the new best, as Gen II's search is.
"""
from dataclasses import asdict

import pytest

from pokesim.investment import SEARCH_BUDGET, rarity
from pokesim.pcvalue import RARITY_STEP
from pokesim.planning import cost, values
from pokesim.policies import collection
from pokesim.policies.collection import (FRAMES_PER_TILE, NO_BETTER, PASS_FLOOR, UNLIKELY, Collection, candidate,
                                         hunt_bound, hunt_chance, kind_frames, pass_chance)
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


def tries(hunt, travel):
    """The targets a DV hunt's bound holds once the walk of ``travel`` tiles and a catch are paid."""
    each = kind_frames(hunt) - cost.FRAMES_PER_CATCH
    return (hunt_bound(hunt, travel) - travel * FRAMES_PER_TILE - cost.FRAMES_PER_CATCH) / each


def test_a_dv_hunt_is_priced_at_the_chance_a_met_copy_is_kept():
    # The catch a kept copy makes is weighed by F, the chance one turns up in the targets the bound holds.
    hunt = {'method': 'grass', 'key': 'hunt', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True,
            'dv_hunt': True, 'catch_goal': 1}
    tails = {sid(16): 40.0}
    step = 0.4 / RARITY_STEP

    def priced(chance):
        return pytest.approx(values.passing_catch(0.4, chance) * (1 - (1 - chance) ** tries(hunt, 0)))
    assert hunt_chance(tails, sid(16)) == step
    assert candidate(hunt, 0, tails, False, set()).value == priced(step)
    # A release bar below the step binds, and one above it changes nothing.
    assert hunt_chance(tails, sid(16), {sid(16): 0.05}) == 0.05
    assert candidate(hunt, 0, tails, False, set(), bars={sid(16): 0.05}).value == priced(0.05)
    assert candidate(hunt, 0, tails, False, set(), bars={sid(16): 0.3}).value == priced(step)


def test_a_dv_hunt_is_priced_for_one_copy_that_passes():
    # The hunt waits for a met copy that passes, so it pays the targets met until one does or its bound
    # ends, F over the chance of them, and the catch is worth the drop in the species' best tail that a
    # passing copy brings, times F.
    hunt = {'method': 'grass', 'key': 'hunt', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True,
            'dv_hunt': True, 'catch_goal': 1}
    tails = {sid(16): 40.0}
    step = 0.4 / RARITY_STEP
    each = kind_frames(hunt) - cost.FRAMES_PER_CATCH
    option = candidate(hunt, 5, tails, False, set())
    full = 1 - (1 - step) ** tries(hunt, 5)
    assert option.expected_frames == pytest.approx(each * full / step + cost.FRAMES_PER_CATCH + 5 * FRAMES_PER_TILE)
    assert option.value == pytest.approx(values.QUALITY * (0.4 - step / 2) * full)
    barred = candidate(hunt, 0, tails, False, set(), bars={sid(16): 0.05})
    full = 1 - (1 - 0.05) ** tries(hunt, 0)
    assert barred.expected_frames == pytest.approx(each * full / 0.05 + cost.FRAMES_PER_CATCH)


def test_the_draw_hunts_one_passing_copy_at_a_time():
    # A second copy must pass the first one's tail, so the next hunt is priced against it (as Gen II's
    # search ends at its first better copy).
    common = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    fresh = hunts((common,), 0)
    assert fresh and all(project['catch_goal'] == 1 for project in fresh)


def test_a_dv_hunt_unlikely_to_meet_a_passing_copy_in_its_budget_is_left_out(monkeypatch):
    common = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)

    def hunts_drawn(bar):
        monkeypatch.setattr(collection, 'hunt_rating', lambda s, species, rated=None, partner=False: (True, bar))
        skipped = {}
        options, projects = draw((common,), 0, skipped)[:2]
        kept = [option for option in options if projects[option.key].get('species') == common.species]
        left = {why for project, why, _ in skipped.values() if project.get('species') == common.species}
        return kept, left

    # A copy passes about once in a million meetings, so no budget holds one.
    kept, left = hunts_drawn(0.000001)
    assert not kept and UNLIKELY in left
    # Without the release bar a met copy passes often enough.
    kept, left = hunts_drawn(None)
    assert kept and UNLIKELY not in left


def test_the_floor_reads_the_budget_the_pick_would_give():
    hunt = {'method': 'grass', 'key': 'hunt', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True,
            'dv_hunt': True, 'catch_goal': 1}
    each = kind_frames(hunt) - cost.FRAMES_PER_CATCH
    # project_budget gives a project three times its expected frames.
    budget = 3 * (4 * FRAMES_PER_TILE + each + cost.FRAMES_PER_CATCH)
    room = budget - 4 * FRAMES_PER_TILE - cost.FRAMES_PER_CATCH
    tails = {sid(16): 40.0}
    for bar in (0.01, 0.1):
        option = candidate(hunt, 4, tails, False, set(), bars={sid(16): bar})
        kept = Collection().passing_hunts([option], {'hunt': hunt}, {'hunt': 4}, tails, gain=0,
                                          bars={sid(16): bar})
        assert bool(kept) == (pass_chance(bar, room, each) > PASS_FLOOR)
    assert pass_chance(0.01, room, each) <= PASS_FLOOR < pass_chance(0.1, room, each)


def test_a_dv_hunt_whose_species_has_no_dv_tail_is_priced_for_one_met_copy():
    # With no copy held, or no table to rate one, there is no best to beat, so any met copy passes: the
    # hunt is drawn at the frames for one met copy, worth 0.25, a passing catch at odds 1
    # (tests/test_hunt_price.py), and the floor does not read it.
    hunt = {'method': 'grass', 'key': 'hunt', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True,
            'dv_hunt': True, 'catch_goal': 1}
    priced = [candidate(hunt, 0, {}, False, set())]
    refused = {}
    assert Collection().passing_hunts(priced, {'hunt': hunt}, {'hunt': 0}, {}, gain=0, refused=refused) == priced
    assert not refused and priced[0].expected_frames == kind_frames(hunt)


def test_the_draw_prices_each_hunt_on_its_species_release_bar(monkeypatch):
    common = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    monkeypatch.setattr(collection, 'hunt_rating', lambda s, species, rated=None, partner=False: (True, 0.001))
    skipped = {}
    options, projects = draw((common,), 0, skipped)[:2]
    # A bar that low leaves every hunt under the floor, so the draw's prices are read where it left them out.
    priced = [option for option in options + [option for _, _, option in skipped.values() if option]
              if projects[option.key].get('dv_hunt') and projects[option.key]['species'] == common.species]
    odds = rarity(asdict(common)) * 100 / 100
    # Each is worth its catch times F, which its project keeps with the chance.
    assert priced and all(projects[option.key]['hunt_chance'] == 0.001 for option in priced)
    assert all(option.value == pytest.approx(values.passing_catch(odds, 0.001) * projects[option.key]['hunt_F'])
               for option in priced)


def test_the_draw_prices_a_hunt_for_an_unheld_species_on_its_release_bar(monkeypatch):
    # No Pidgey is held, so no tail sets a chance: the release bar alone does, as the battle's rule keeps
    # only a met copy at least as rare as the copy its PC visit would release.
    common = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    monkeypatch.setattr(collection, 'hunt_rating', lambda s, species, rated=None, partner=False: (True, 0.001))
    projects = draw((common,), 0, {})[1]
    unheld = [project for project in projects.values()
              if project.get('dv_hunt') and project['species'] == sid(16) and project.get('map') == MAPS['ROUTE_1']]
    assert unheld and all(project['hunt_chance'] == 0.001 for project in unheld)


def test_a_trainee_waits_only_for_a_hunt_the_draw_offers(monkeypatch):
    # A common copy below level 80 waits for a better one while a hunt for one is offered
    # (training_investment). A hunt the floor leaves out is never offered, so the copy trains.
    trainee = mon(species=sid(113), level=50, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)

    def trains(bar):
        monkeypatch.setattr(collection, 'hunt_rating', lambda s, species, rated=None, partner=False: (True, bar))
        projects = draw((trainee,), 0)[1]
        return any(project['method'] == 'train' and project['parent'] == trainee.species
                   for project in projects.values())

    assert not trains(None)
    assert trains(0.000001)
