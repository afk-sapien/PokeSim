"""A Pokédex hunt's spent count belongs to the site its bound is priced for: its species, map and method.

A pick at another site starts at 0, and the same site picked again keeps its count.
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
    view = SimpleNamespace(**{**vars(hunt.view), 'map': hunt.policy.collection['target']['map']})
    for _ in range(reads):
        hunt.policy.clock, hunt.policy.decisions = hunt.policy.clock + 60, hunt.policy.decisions + 1
        collection.observe_search(hunt.policy, view)


def Goal(key, *args, **kwargs):
    return SimpleNamespace(key=key)


def test_a_build_stand_down_another_rung_outranked_carries_no_count_to_the_next_site(hunting):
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
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr('pokesim.gen2.presents.full', lambda policy, snapshot, takes_last: True)
        assert pick(hunt, 'day') is None and hunt.policy.collection['target'] is None
    hunt.policy.data.encounters[1]['time'] = 'any'
    assert pick(hunt, 'day') == 16 and hunt.policy.collection['target']['map'] == FAR
    search(hunt, 1)
    assert not standing_down(hunt.policy, hunt_key(16))
    search(hunt, bound(EXPECTED) - 2)
    assert not standing_down(hunt.policy, hunt_key(16))
    search(hunt, 1)
    assert standing_down(hunt.policy, hunt_key(16))


def test_the_same_site_picked_again_each_night_still_reaches_its_bound(hunting):
    hunt = hunting
    for night in range(3):
        assert pick(hunt, 'night') == 16 and hunt.policy.collection['target']['map'] == FAR
        assert not standing_down(hunt.policy, hunt_key(16))
        search(hunt, bound(EXPECTED) // 3)
        if night < 2:
            assert pick(hunt, 'day') == 16 and hunt.policy.collection['target']['map'] == NEAR
    assert standing_down(hunt.policy, hunt_key(16))


def test_an_older_saves_count_by_species_alone_is_dropped_on_load():
    from pokesim.runtime.supervision import Tables
    policy = SimpleNamespace(collection={}, clock=1000)
    policy.monitor_tables = Tables(clock=lambda: policy.clock)
    policy.monitor_tables['progress_frames'] = {hunt_key(129): 881, 'train:[1]': 4, 'setup:hunt:hunt:129': 2}
    migrate(policy, 1000)
    assert policy.monitor_tables['progress_frames'] == {'train:[1]': 4, 'setup:hunt:hunt:129': 2}
    assert monitor(policy).spent(hunt_key(129)) == 0
