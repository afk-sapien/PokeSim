"""A hunt's price carries the chance its pass turns up inside its bound.

A met copy passes with chance p, and the hunt meets ``tries`` targets before its bound ends, so a pass turns
up with F = 1 - (1 - p) ** tries. The catch is worth values.passing_catch times F, and the hunt is expected
to take per_target x F / p frames plus the catch.
"""
from dataclasses import replace
import logging
from types import SimpleNamespace

import pytest

from pokesim.planning import cost
from pokesim.policies import collection
from pokesim.policies.collection import HUNT_TIER, Collection, candidate
from pokesim.policies.navigation import Navigator
from pokesim.strategy_data import MAPS
from test_collection import sid
from test_rotation_gen1 import draw, postgame
from test_strategy import mon

HUNT = {'method': 'grass', 'key': 'hunt', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True,
        'dv_hunt': True, 'catch_goal': 1}
# Frames per target met. With no walk the bound's room holds 3 + 60,000 / 4,365 = 16.75 targets.
EACH = 4365


def per_target(monkeypatch, each=EACH):
    monkeypatch.setattr(collection, 'kind_frames', lambda project, wild=None: each + cost.FRAMES_PER_CATCH)


def test_a_hunt_catch_is_its_passing_catch_times_the_chance_a_pass_turns_up():
    from pokesim.planning.values import hunt_catch
    assert hunt_catch(0.02, 0.01, 16.75) == pytest.approx(0.00116, rel=0.01)


@pytest.mark.parametrize('tail, value, frames', [(2.0, 0.00116, 97_600), (15.0, 0.0410, 72_400)])
def test_a_hunt_is_priced_for_a_pass_inside_its_bound(monkeypatch, tail, value, frames):
    # F is 0.155 at 1% and 0.729 at 7.5%.
    per_target(monkeypatch)
    option = candidate(HUNT, 0, {sid(16): tail}, set())
    assert option.value == pytest.approx(value, rel=0.01)
    assert option.expected_frames == pytest.approx(frames, rel=0.001)


def test_a_dv_hunt_with_no_tail_is_refused_while_the_pc_would_keep_no_copy_it_meets(monkeypatch):
    # No Pidgey is held, so the hunt has no tail. With every box full even a perfect copy is not kept.
    from pokesim.policies.collection import KEEPS_NONE
    import test_rotation_gen1
    party = tuple(mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
                  for _ in range(6))
    plain = test_rotation_gen1.postgame
    for counts, refused in (((0,) * 12, False), ((20,) * 12, True)):
        monkeypatch.setattr(test_rotation_gen1, 'postgame',
                            lambda p, counts=counts: replace(plain(p), box_counts=counts, active_box=0))
        skipped = {}
        options, projects = draw(party, skipped)[:2]
        offered = [option for option in options
                   if projects[option.key].get('dv_hunt') and projects[option.key]['species'] == sid(16)]
        left = {why for project, why, _ in skipped.values()
                if project.get('dv_hunt') and project['species'] == sid(16)}
        if refused:
            assert not offered and left == {KEEPS_NONE}
        else:
            assert offered and all(option.tier == HUNT_TIER and option.value == 0.25 for option in offered)


def test_a_picked_hunt_keeps_its_pass_chance_and_f_in_its_project(monkeypatch, caplog):
    per_target(monkeypatch)
    hunt, tails = dict(HUNT), {sid(16): 15.0}
    snapshot = postgame((mon(species=sid(113), level=100, hp=100, max_hp=100),))
    c = Collection()
    view = SimpleNamespace(s=snapshot, travel={'hunt': 0}, best_tails=tails, bars={})
    assert c._hunt_refusal(view, hunt, candidate(hunt, 0, tails, set())) is None
    with caplog.at_level(logging.INFO, logger='pokesim.policies.collection'):
        c._start(snapshot, Navigator(), hunt, None, None)
    assert c.project['hunt_chance'] == 0.075 and c.project['hunt_F'] == pytest.approx(0.729, abs=0.001)
    assert any(record.getMessage().startswith('A hunt was picked: dv_hunt, ')
               and record.getMessage().endswith(', grass, chance 0.075, F 0.729') for record in caplog.records)
