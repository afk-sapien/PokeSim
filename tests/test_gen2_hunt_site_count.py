"""A Pokédex hunt's spent count belongs to the site its bound is priced for: its species, map and method.

On Dec 15 a Gold Good Rod hunt spent 881 decisions on one map without a catch. Its build stood it down for
having no tile there, but another rung's goal was picked, so draft() threw that stand-down away and the
count stayed. The target was later dropped while still wanted and not refused, which touches no count. The
next pick sent the hunt to another map with a bound of 643, and its first read made 882, so it stood down at
once. The count was kept per species while each pick's bound is priced for its own site. Now a pick at
another site starts at 0, and the same site picked again keeps its count, so a hunt dropped and picked again
each night still reaches its bound.
"""
from types import SimpleNamespace

import pytest

from pokesim.gen2 import collection
from pokesim.gen2.standdown import bound, hunt_key, migrate, monitor, standing_down
from test_gen2_release import prerequisite_hunt

# Pidgey's two sites: a near map by day and a far one at night, so the time of day alone moves the pick.
NEAR, FAR = 1, 3
# The decisions each pick is priced at, three times which is its bound.
EXPECTED = 10


@pytest.fixture
def hunting(monkeypatch):
    """A Crystal Pokédex hunt for Pidgey, whose plan needs it, with tiles on every map but those in ``bare``."""
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    monkeypatch.setattr(collection, 'usable', lambda policy, snapshot, row, items: True)
    monkeypatch.setattr(collection, 'deferred', lambda policy, snapshot, species: False)
    bare = set()
    monkeypatch.setattr(collection, 'encounter_points',
                        lambda policy, snapshot, mid, method, rare=False: [] if mid in bare else [(5, 5, 0)])
    walk = collection.hunt
    # The walk itself needs a map's tiles and paths, so a map with tiles stands for it with the species.
    monkeypatch.setattr(collection, 'hunt', lambda policy, snapshot, Goal: (
        walk(policy, snapshot, Goal) if policy.collection['target']['map'] in bare
        else policy.collection['target']['species']))
    policy, view, _ = prerequisite_hunt('roomy')
    policy.data.encounters[:] = [{'species': 16, 'time': 'day', 'map': NEAR, 'method': 'grass', 'chance': 30},
                                 {'species': 16, 'time': 'night', 'map': FAR, 'method': 'grass', 'chance': 30}]
    policy.data.maps = {mid: {'constant': f'MAP_{mid}'} for mid in (NEAR, FAR)}
    policy.nav = SimpleNamespace(walk=lambda snapshot, mid: [0] * mid,
                                 regions=SimpleNamespace(route=lambda *args, **kwargs: []))
    policy.goal = SimpleNamespace(key='collection_hunt')
    return SimpleNamespace(policy=policy, bare=bare,
                           view=SimpleNamespace(**{**vars(view), 'map': NEAR, 'in_battle': 0, 'x': 0, 'y': 0}))


def pick(hunt, time):
    """The hunt rung's build for this decision, its writes landed, and the pick priced at EXPECTED."""
    hunt.policy.decisions += 1
    found = collection.pokedex_hunt(hunt.policy, hunt.view, Goal, time)
    target = hunt.policy.collection.get('target')
    if target is not None:
        target['expected'] = EXPECTED
    return found


def search(hunt, reads):
    """``reads`` decisions searching the target's map."""
    view = SimpleNamespace(**{**vars(hunt.view), 'map': hunt.policy.collection['target']['map']})
    for _ in range(reads):
        hunt.policy.clock, hunt.policy.decisions = hunt.policy.clock + 60, hunt.policy.decisions + 1
        collection.observe_search(hunt.policy, view)


def Goal(key, *args, **kwargs):
    return SimpleNamespace(key=key)


def test_a_build_stand_down_another_rung_outranked_carries_no_count_to_the_next_site(hunting):
    """Path 1, the Dec 15 Magikarp hunt: the build that stood the hunt down was not picked, so its writes
    were thrown away and the count stayed. The hunt then moved on to its next site, which starts from 0."""
    hunt = hunting
    assert pick(hunt, 'day') == 16 and hunt.policy.collection['target']['map'] == NEAR
    search(hunt, bound(EXPECTED) - 1)
    hunt.bare.add(NEAR)
    goal, writes = collection.draft(hunt.policy, lambda: collection.pokedex_hunt(hunt.policy, hunt.view, Goal, 'day'))
    assert goal.key == 'collection_wait' and writes
    # Another rung's goal was picked, so nothing the build wrote lands.
    assert hunt.policy.collection['target']['map'] == NEAR and not standing_down(hunt.policy, hunt_key(16))
    # A full PC drops the target while it is still wanted and refused nothing, and the next pick, with room
    # again, finds no tile near.
    hunt.policy.no_room = lambda snapshot: True
    assert pick(hunt, 'day') is None and hunt.policy.collection['target'] is None
    hunt.policy.no_room = lambda snapshot: False
    hunt.policy.data.encounters[1]['time'] = 'any'
    assert pick(hunt, 'day') == 16 and hunt.policy.collection['target']['map'] == FAR
    search(hunt, 1)
    assert not standing_down(hunt.policy, hunt_key(16))
    search(hunt, bound(EXPECTED) - 2)
    assert not standing_down(hunt.policy, hunt_key(16))
    search(hunt, 1)
    assert standing_down(hunt.policy, hunt_key(16))


def test_a_target_dropped_still_wanted_and_not_refused_carries_no_count_to_the_next_site(hunting):
    """Path 2: night falls on the day site, which drops the target while it is still wanted and refused
    nothing, and the night pick at the far site starts from 0."""
    hunt = hunting
    assert pick(hunt, 'day') == 16 and hunt.policy.collection['target']['map'] == NEAR
    search(hunt, bound(EXPECTED) - 1)
    assert pick(hunt, 'night') == 16 and hunt.policy.collection['target']['map'] == FAR
    search(hunt, 1)
    assert not standing_down(hunt.policy, hunt_key(16))
    search(hunt, bound(EXPECTED) - 1)
    assert standing_down(hunt.policy, hunt_key(16))


def test_the_same_site_picked_again_each_night_still_reaches_its_bound(hunting):
    """The count stays with its site across a drop, so a night hunt dropped each morning and picked again
    each night stands down once its nights together spent its bound, and not before."""
    hunt = hunting
    for night in range(3):
        assert pick(hunt, 'night') == 16 and hunt.policy.collection['target']['map'] == FAR
        assert not standing_down(hunt.policy, hunt_key(16))
        search(hunt, bound(EXPECTED) // 3)
        if night < 2:
            assert pick(hunt, 'day') == 16 and hunt.policy.collection['target']['map'] == NEAR
    assert standing_down(hunt.policy, hunt_key(16))


def test_an_older_saves_count_by_species_alone_is_dropped_on_load():
    """A save from before the count moved to its site kept it under the species alone. It belongs to no site,
    so loading drops it and keeps every other count."""
    from pokesim.runtime.supervision import Tables
    policy = SimpleNamespace(collection={}, clock=1000)
    policy.monitor_tables = Tables(clock=lambda: policy.clock)
    policy.monitor_tables['progress_frames'] = {hunt_key(129): 881, 'train:[1]': 4, 'setup:hunt:hunt:129': 2}
    migrate(policy, 1000)
    assert policy.monitor_tables['progress_frames'] == {'train:[1]': 4, 'setup:hunt:hunt:129': 2}
    assert monitor(policy).spent(hunt_key(129)) == 0
