"""A hunt's price carries the full chance its pass turns up inside its bound (rule two).

A met copy passes with chance p, and the hunt meets ``tries`` targets before its bound ends, so a pass turns
up with F = 1 - (1 - p) ** tries. The catch is worth values.passing_catch times F, and the hunt is expected
to take the targets met until a pass or the bound, per_target x F / p, plus the catch. The floors stay as
counted backstops: a hunt a floor refuses is still priced, and one the price would have ranked first is
logged and counted.
"""
from dataclasses import replace
import logging
import random

import pytest

from pokesim.planning import arbiter, cost
from pokesim.planning.arbiter import Candidate
from pokesim.policies import collection
from pokesim.policies.collection import HUNT_TIER, UNLIKELY, Collection, candidate, hunt_chance
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.strategy_data import MAPS
from test_collection import sid
from test_comeback_hunts import draw, postgame
from test_strategy import flags, mon

HUNT = {'method': 'grass', 'key': 'hunt', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True,
        'dv_hunt': True, 'catch_goal': 1}
# The hosted median frames per target met. With no walk the bound's room holds 3 + 60,000 / 4,365 = 16.75 targets.
EACH = 4365
# A training step in the hunt's own tier, so the value per frame decides: 0.01 per 73,557 frames.
TRAINING = Candidate('train', HUNT_TIER, 0.01, 73_557)


def per_target(monkeypatch, each=EACH):
    monkeypatch.setattr(collection, 'kind_frames', lambda project, wild=None: each + cost.FRAMES_PER_CATCH)


def test_a_hunt_catch_is_its_passing_catch_times_the_chance_a_pass_turns_up():
    from pokesim.planning.values import hunt_catch
    assert hunt_catch(0.02, 0.01, 16.75) == pytest.approx(0.00116, rel=0.01)


def test_a_one_percent_hunt_loses_to_a_training_step(monkeypatch):
    per_target(monkeypatch)
    tails = {sid(16): 2.0}
    assert hunt_chance(tails, sid(16)) == 0.01
    assert arbiter.rank([candidate(HUNT, 0, tails, False, set()), TRAINING])[0] is TRAINING


def test_a_seven_and_a_half_percent_hunt_beats_the_same_training_step(monkeypatch):
    per_target(monkeypatch)
    tails = {sid(16): 15.0}
    assert hunt_chance(tails, sid(16)) == 0.075
    hunt = candidate(HUNT, 0, tails, False, set())
    assert arbiter.rank([hunt, TRAINING])[0] is hunt


@pytest.mark.parametrize('tail, value, frames', [(2.0, 0.00116, 97_600), (15.0, 0.0410, 72_400)])
def test_a_hunt_is_priced_for_a_pass_inside_its_bound(monkeypatch, tail, value, frames):
    # F is 0.155 at 1% and 0.729 at 7.5%. The frames are the targets met until a pass or the bound.
    per_target(monkeypatch)
    option = candidate(HUNT, 0, {sid(16): tail}, False, set())
    assert option.value == pytest.approx(value, rel=0.01)
    assert option.expected_frames == pytest.approx(frames, rel=0.001)


def test_a_dv_hunt_with_no_tail_is_refused_while_the_pc_would_keep_no_copy_it_meets(monkeypatch):
    # No Pidgey is held, so the hunt has no tail. With every box full the keep rule refuses even a perfect
    # copy, and the hunt is refused for that. With room it keeps one, so a met copy passes and the hunt
    # is worth hunt_catch(1, 1, tries), a quarter, in the hunt tier.
    from pokesim.policies.collection import KEEPS_NONE
    import test_comeback_hunts
    party = tuple(mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
                  for _ in range(6))
    plain = test_comeback_hunts.postgame
    for counts, refused in (((0,) * 12, False), ((20,) * 12, True)):
        monkeypatch.setattr(test_comeback_hunts, 'postgame',
                            lambda p, counts=counts: replace(plain(p), box_counts=counts, active_box=0))
        skipped = {}
        options, projects = draw(party, 0, skipped)[:2]
        offered = [option for option in options
                   if projects[option.key].get('dv_hunt') and projects[option.key]['species'] == sid(16)]
        left = {why for project, why, _ in skipped.values()
                if project.get('dv_hunt') and project['species'] == sid(16)}
        if refused:
            assert not offered and left == {KEEPS_NONE}
        else:
            assert offered and all(option.tier == HUNT_TIER and option.value == 0.25 for option in offered)


def drawn(c, options, projects, floored=None):
    """``c``'s pick from a draw of ``options``, each walk free, that left out ``floored`` by key."""
    def offers(s, nav, rng, skipped=None):
        if skipped is not None:
            skipped.update(floored or {})
        return options, projects, dict.fromkeys(projects, 0), {}
    c.offers = offers
    c.plan_token = lambda s: 'drawn'
    c.completed_champion = True
    snapshot = replace(postgame((mon(species=sid(113), level=100, hp=100, max_hp=100),)),
                       event_flags=flags('EVENT_GOT_POKEDEX'))
    picked = c.pick(snapshot, Navigator(), random.Random(4), Goal('collect_plan', 'Plan', 'Plan'))
    if picked is not None and picked[2] is not None:
        picked[2]()
    return picked


def test_a_floor_refusal_of_a_hunt_the_price_ranks_first_is_logged_and_counted(monkeypatch, caplog):
    per_target(monkeypatch)
    hunt, tails, bars = dict(HUNT), {sid(16): 15.0}, {sid(16): 0.005}
    option = candidate(hunt, 0, tails, False, set(), bars=bars)
    refused = {}
    assert not Collection().passing_hunts([option], {'hunt': hunt}, {'hunt': 0}, tails, gain=0, bars=bars,
                                          refused=refused)
    # At 0.5% a pass turns up in 16.75 targets with F 0.0805, under PASS_FLOOR.
    assert refused == {'hunt': UNLIKELY}
    other = {**HUNT, 'key': 'other', 'species': sid(19)}
    pick = replace(candidate(other, 0, {}, False, set()), value=1e-9)
    c, counted = Collection(), []
    c.floor_refused = counted.append
    with caplog.at_level(logging.INFO, logger='pokesim.policies.collection'):
        drawn(c, [pick], {'other': other}, {'hunt': (hunt, UNLIKELY, option)})
    lines = [record.getMessage() for record in caplog.records
             if record.getMessage().startswith('A floor refused a hunt the price ranked first: ')]
    assert len(lines) == 1 and 'PASS_FLOOR' in lines[0] and 'chance 0.005, F 0.0805' in lines[0]
    assert counted == ['PASS_FLOOR']
    # A pick the refused hunt does not outrank writes nothing.
    c, counted = Collection(), []
    c.floor_refused = counted.append
    drawn(c, [replace(TRAINING, key='other')], {'other': other}, {'hunt': (hunt, UNLIKELY, option)})
    assert counted == []


def test_a_picked_hunt_keeps_its_pass_chance_and_f_in_its_project(monkeypatch, caplog):
    per_target(monkeypatch)
    hunt, tails = dict(HUNT), {sid(16): 15.0}
    option = candidate(hunt, 0, tails, False, set())
    assert Collection().passing_hunts([option], {'hunt': hunt}, {'hunt': 0}, tails, gain=0) == [option]
    c = Collection()
    with caplog.at_level(logging.INFO, logger='pokesim.policies.collection'):
        drawn(c, [option], {'hunt': hunt})
    assert c.project['hunt_chance'] == 0.075 and c.project['hunt_F'] == pytest.approx(0.729, abs=0.001)
    assert any(record.getMessage().startswith('A hunt was picked: dv_hunt, ')
               and record.getMessage().endswith(', grass, chance 0.075, F 0.729') for record in caplog.records)


def test_a_floor_refusal_count_is_kept_per_floor(tmp_path):
    from pokesim.store import Store
    store = Store(tmp_path)
    try:
        for floor in ('PASS_FLOOR', 'PASS_FLOOR', 'REFUSED_BELOW'):
            store.note_floor_refusal(floor)
        assert store.get('floor-refusals-v1') == {'PASS_FLOOR': 2, 'REFUSED_BELOW': 1}
    finally:
        store.close()
