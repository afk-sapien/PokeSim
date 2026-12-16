"""The goal watch holds the goal the run charges.

A better-DV or shiny search is suspended while other work holds the plan (policy.story), and the Pokédex hunt
keeps its target meanwhile. The search read charges the running goal (collection.observe_search, through
postgame.running_search), and the goal watch takes the running goal for the no-progress guards
(standdown.goal_key and standdown.hunt, through kinds.running). With a search suspended on one map and the
target hunted on another, the watch held the search, so the frames charged to the hunt spared nothing
(invariants.spare) and the battles on the hunt's map never kept it healthy (progress_events.encounter).
"""
from types import SimpleNamespace

import pytest

from pokesim import invariants, progress_events
from pokesim.gen2 import collection, postgame, standdown
from pokesim.gen2.standdown import hunt_key, search_expected
from pokesim.play_clock import PlayClock
from pokesim.runtime.supervision import Tables

# The Pokédex hunt keeps a Dratini target on map 50. The search stands on map 5.
KEPT = {'species': 147, 'map': 50, 'method': 'grass', 'chance': 10, 'time': 'any', 'expected': search_expected(10)}
SEARCH_MAP, TARGET_MAP = 5, 50


@pytest.fixture(autouse=True)
def rows(monkeypatch):
    """The progress rows the goal watch writes, kept in a list in place of the database."""
    written = []
    monkeypatch.setattr(progress_events, 'write', lambda store, kind, **fields: written.append((kind, fields)))
    monkeypatch.setattr(progress_events.GoalWatch, 'flush', lambda self, store: self.pending.clear())
    return written


def policy():
    owner = SimpleNamespace(collection={'target': dict(KEPT)}, decisions=1000, clock=1000, menu=None, completed={},
                            goal=SimpleNamespace(key='collection_hunt'), data=SimpleNamespace(map_ids={}))
    owner.monitor_tables = Tables(clock=lambda: owner.clock)
    return owner


def search(kind, **run):
    """A better-DV or shiny search for Pidgey on SEARCH_MAP."""
    return {'kind': kind, 'species': 16, 'row': {'map': SEARCH_MAP, 'method': 'grass', 'species': 16, 'chance': 30,
                                                 'time': 'any'},
            'started': 0, 'shinies': 0, 'caught': 0, 'encounters': 0, 'maps': 0, 'expected': search_expected(30), **run}


def worker():
    """A host's PlayClock and a store whose goal watch the decisions feed, as Emulator wires them."""
    host = SimpleNamespace(play_clock=PlayClock())
    host.play_clock.frames = 1000
    store = SimpleNamespace(clock=lambda: host.play_clock.frames, goal_watch=progress_events.GoalWatch())
    return host, store


def decide(owner, host, store, here, frames=60):
    """One decision ``frames`` after the last: the search read charges the running goal, then invariants.spare
    and the goal watch take it, in the order Emulator runs them."""
    owner.clock += frames
    host.play_clock.frames += frames
    collection.observe_search(owner, here)
    invariants.spare(host, store.goal_watch, owner)
    store.goal_watch.observe(store, *standdown.goal_key(owner), hunt=standdown.hunt(owner, here), place=here.map,
                             method=standdown.hunt_method(owner))


@pytest.mark.parametrize('kind', ['shiny', 'quality'])
def test_a_suspended_search_is_never_the_goal_watchs_key(kind):
    """The watch takes what the read charges: the kept target's key, species and map, not the suspended
    search's."""
    owner = policy()
    owner.collection['postgame'] = {'activity': search(kind, suspended=True)}
    here = SimpleNamespace(map=TARGET_MAP, in_battle=0)
    row, activity = postgame.running_search(owner)
    assert activity is None and row is owner.collection['target']
    assert standdown.goal_key(owner) == (hunt_key(147), '')
    assert standdown.hunt(owner, here) == (147, None, TARGET_MAP, 'hunt')


def test_the_kept_targets_frames_spare_and_its_meetings_count_while_a_search_is_suspended():
    """End to end: a shiny search suspended on its map and the target hunted on another. The hunt's charge
    goes to the key the watch holds, so a healthy hunt spares its frames, and a battle on the hunt's own map
    is its last battle."""
    owner = policy()
    owner.collection['postgame'] = {'activity': search('shiny', suspended=True)}
    host, store = worker()
    here = SimpleNamespace(map=TARGET_MAP, in_battle=0)
    decide(owner, host, store, here, frames=0)
    met = host.play_clock.frames
    for _ in range(3):
        progress_events.encounter(store, 147, (1, 2))
    decide(owner, host, store, here)
    watch = store.goal_watch
    assert watch.key == hunt_key(147)
    assert watch.last == met
    assert host.play_clock.exempt == 60


@pytest.mark.parametrize('kind', ['shiny', 'marathon', 'train', 'league'])
def test_every_activity_resumes_only_through_its_own_step(monkeypatch, kind):
    """policy.story suspends every activity at the start of a decision. Only the search's goal took it up
    again, so a Marathon or postgame training activity stayed suspended for good once read through
    kinds.running. postgame.step resumes any kind whose own step gives a goal, and leaves it suspended when
    the step gives none."""
    from pokesim.gen2 import kinds
    owner = policy()
    record = kinds.start(kinds.activity({'kind': kind}), {**search(kind), 'suspended': True})
    owner.collection['postgame'] = {'activity': record, 'searches': {}, 'shiny_maps': [], 'finished': 0}
    monkeypatch.setattr(postgame, 'done', lambda *_: False)
    monkeypatch.setattr(postgame, 'outranked', lambda *_: False)
    goal = SimpleNamespace(key='collection_marathon', label='')
    monkeypatch.setattr(type(kinds.activity(record)), 'step', lambda self, *_: goal)
    assert postgame.step(owner, None, None, None, 'day') is goal
    assert record['suspended'] is False and kinds.running(owner.collection)[1] is record
    record['suspended'] = True
    assert kinds.running(owner.collection)[1] is owner.collection['target']
    monkeypatch.setattr(type(kinds.activity(record)), 'step', lambda self, *_: None)
    assert postgame.step(owner, None, None, None, 'day') is None
    assert record['suspended'] is True


def test_a_search_that_holds_the_plan_is_the_watchs_key_on_its_own_map():
    """A shiny search that holds the plan is charged and watched on its own map, any wild battle there its
    target met, though the Pokédex hunt keeps its target."""
    owner = policy()
    owner.collection['postgame'] = {'activity': search('shiny')}
    host, store = worker()
    here = SimpleNamespace(map=SEARCH_MAP, in_battle=0)
    decide(owner, host, store, here, frames=0)
    met = host.play_clock.frames
    for _ in range(3):
        progress_events.encounter(store, 19, (1, 2))
    decide(owner, host, store, here)
    watch = store.goal_watch
    assert watch.key == 'shiny' and watch.hunt[2] == SEARCH_MAP
    assert watch.last == met
    assert host.play_clock.exempt == 60
