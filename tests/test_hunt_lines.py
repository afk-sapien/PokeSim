"""A hunt's pick line and its end line name its encounter method, so the hosted log gives each method's pace
from its own hunts (values.PICK_LINE, progress_events.END_LINE).

On Dec 15 a hunt's pace was priced per method (planning.cost.GEN2_PACE), from three Gold rod hunts and two
grass hunts. The hosted pick line named no method, so no more could be counted per method. The pick line now
names it, and a hunt that ends writes one line with its method, its frames, its wild battles on its map and
the frames from the first of them to the last.
"""
import logging
from types import SimpleNamespace

import pytest

from pokesim import progress_events
from pokesim.gen2 import collection as gen2_collection
from pokesim.policies.collection import hunt_method
from test_gen2_running_goal import decide, worker
from test_hunt_gap import RARE, hunter


@pytest.fixture(autouse=True)
def rows(monkeypatch):
    """No database: the goal watch's rows and encounter counts are dropped."""
    monkeypatch.setattr(progress_events, 'write', lambda store, kind, **fields: None)
    monkeypatch.setattr(progress_events.GoalWatch, 'flush', lambda self, store: self.pending.clear())


def messages(caplog, start):
    return [record.getMessage() for record in caplog.records if record.getMessage().startswith(start)]


def test_a_gen2_hunt_pick_names_its_method(caplog):
    policy = SimpleNamespace(collection={'target': {'species': 129, 'method': 'good rod', 'hunt_chance': 0.5,
                                                    'hunt_F': 0.25}},
                             data=SimpleNamespace(species={129: {'name': 'MAGIKARP'}}))
    with caplog.at_level(logging.INFO, logger='pokesim.gen2.collection'):
        gen2_collection.hunt_noted(policy, SimpleNamespace(source='hunt'))
    assert messages(caplog, 'A hunt was picked: ') == ['A hunt was picked: hunt, MAGIKARP, good rod, chance 0.5, F 0.25']


def test_a_gen2_quality_pick_names_its_rows_method(caplog):
    activity = {'kind': 'quality', 'species': 129, 'row': {'method': 'super rod', 'map': 5}, 'hunt_chance': 0.2,
                'hunt_F': 0.1}
    policy = SimpleNamespace(collection={'postgame': {'activity': activity, 'searches': {}, 'shiny_maps': [],
                                                      'finished': []}},
                             data=SimpleNamespace(species={129: {'name': 'MAGIKARP'}}))
    with caplog.at_level(logging.INFO, logger='pokesim.gen2.collection'):
        gen2_collection.hunt_noted(policy, SimpleNamespace(source='postgame'))
    assert messages(caplog, 'A hunt was picked: ') == ['A hunt was picked: quality, MAGIKARP, super rod, chance 0.2, F 0.1']


@pytest.mark.parametrize('project, method', [({'method': 'grass'}, 'grass'), ({'method': 'surf'}, 'surf'),
                                             ({'method': 'fish', 'rod': 'GOOD_ROD'}, 'good rod'),
                                             ({'method': 'fish', 'rod': 'SUPER_ROD'}, 'super rod'),
                                             ({'method': 'fish'}, 'fish'), (None, None)])
def test_a_gen1_hunt_names_its_rod_as_gen2_does(project, method):
    assert hunt_method(project) == method


def run(owner, store, host, frames, met):
    """Decide each 60 frames on the hunt's map for ``frames`` frames, with a wild battle each ``met`` frames."""
    here = SimpleNamespace(map=RARE['map'], in_battle=0)
    start = host.play_clock.frames
    while host.play_clock.frames - start < frames:
        decide(owner, host, store, here)
        if (host.play_clock.frames - start) % met == 0:
            progress_events.encounter(store, 19)
    return here


def test_a_gen2_hunt_that_ends_writes_its_method_frames_and_battles(caplog):
    owner = hunter({**RARE, 'method': 'good rod'})
    host, store = worker()
    here = SimpleNamespace(map=RARE['map'], in_battle=0)
    with caplog.at_level(logging.INFO, logger='pokesim.progress_events'):
        decide(owner, host, store, here, frames=0)
        run(owner, store, host, 30_000, 3_000)
        assert messages(caplog, 'A hunt ended: ') == []
        # The next pick hunts another species, so the rod hunt ends at this decision.
        owner.collection['target'] = {**RARE, 'species': 129}
        decide(owner, host, store, here)
    assert messages(caplog, 'A hunt ended: ') == [
        'A hunt ended: hunt, 113, good rod, 30060 frames, 10 wild battles, 27000 frames from the first to the last, catch']


def test_a_new_method_at_the_same_map_ends_the_hunt(caplog):
    """The same species and map by another method is another pace, so its battles start a hunt of their own."""
    owner = hunter({**RARE, 'method': 'surf'})
    host, store = worker()
    here = SimpleNamespace(map=RARE['map'], in_battle=0)
    with caplog.at_level(logging.INFO, logger='pokesim.progress_events'):
        decide(owner, host, store, here, frames=0)
        run(owner, store, host, 6_000, 1_500)
        owner.collection['target'] = {**RARE, 'method': 'old rod'}
        decide(owner, host, store, here)
        run(owner, store, host, 6_000, 3_000)
        owner.collection['target'] = None
        decide(owner, host, store, here)
    assert messages(caplog, 'A hunt ended: ') == [
        'A hunt ended: hunt, 113, surf, 6060 frames, 4 wild battles, 4500 frames from the first to the last, catch',
        'A hunt ended: hunt, 113, old rod, 6060 frames, 2 wild battles, 3000 frames from the first to the last, catch']


def test_a_hunt_with_no_battle_on_its_map_ends_with_none(caplog):
    owner = hunter({**RARE, 'method': 'headbutt'})
    host, store = worker()
    here = SimpleNamespace(map=RARE['map'], in_battle=0)
    with caplog.at_level(logging.INFO, logger='pokesim.progress_events'):
        decide(owner, host, store, here, frames=0)
        for _ in range(10):
            decide(owner, host, store, here)
        owner.collection['target'] = None
        decide(owner, host, store, here)
    assert messages(caplog, 'A hunt ended: ') == [
        'A hunt ended: hunt, 113, headbutt, 660 frames, 0 wild battles, 0 frames from the first to the last, catch']


def test_a_goal_that_is_no_hunt_writes_no_end_line(caplog):
    watch, store = progress_events.GoalWatch(), SimpleNamespace(clock=lambda: 100)
    with caplog.at_level(logging.INFO, logger='pokesim.progress_events'):
        watch.observe(store, 'train:1', hunt=None)
        watch.observe(store, 'train:2', hunt=None)
    assert messages(caplog, 'A hunt ended: ') == []
