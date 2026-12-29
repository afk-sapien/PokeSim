"""A hunt is healthy while its last wild battle of any species on its map, or its start, lies within SHARE
times its pace, the frames a wild battle takes there (progress_events.GoalWatch.healthy)."""
import random
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokesim import config, progress_events
from pokesim.gen2.standdown import hunt_key, monitor, search_expected, standing_down
from pokesim.planning.cost import FRAMES_PER_BATTLE
from pokesim.runtime.supervision import Tables
from test_gen2_running_goal import decide, search, worker

# The Gen II no-progress guard's limit in frames.
LIMIT = 3 * config.STUCK_RELOAD_SECONDS * 60
# A rare species the hunt's map gives in one battle in a hundred.
RARE = {'species': 113, 'map': 50, 'method': 'grass', 'chance': 1, 'time': 'any', 'expected': search_expected(1)}
# Frames per wild battle, about what real Gen II shiny sessions take.
MET_EVERY = 1200


@pytest.fixture(autouse=True)
def rows(monkeypatch):
    written = []
    monkeypatch.setattr(progress_events, 'write', lambda store, kind, **fields: written.append((kind, fields)))
    monkeypatch.setattr(progress_events.GoalWatch, 'flush', lambda self, store: self.pending.clear())
    return written


def hunter(row=RARE, activity=None):
    """A Gen II policy hunting ``row`` as its Pokédex target, or running the postgame ``activity``."""
    owner = SimpleNamespace(collection={'target': dict(row)}, decisions=1000, clock=1000, menu=None, completed={},
                            goal=SimpleNamespace(key='collection_hunt'), data=SimpleNamespace(map_ids={}))
    if activity is not None:
        owner.collection['postgame'] = {'activity': activity}
    owner.monitor_tables = Tables(clock=lambda: owner.clock)
    return owner


def hunt(owner, frames, met=None, species=19, place=RARE['map']):
    """Decide each 60 frames, meeting a wild ``species`` once each ``met`` frames and fleeing it. A postgame
    activity counts each battle as its encounter, as kinds.Shiny.observe does. Returns the worker's host."""
    host, store = worker()
    here = SimpleNamespace(map=place, in_battle=0)
    decide(owner, host, store, here, frames=0)
    start = host.play_clock.frames
    while host.play_clock.frames - start < frames:
        decide(owner, host, store, here)
        if met and (host.play_clock.frames - start) % met == 0:
            progress_events.encounter(store, species)
            if 'postgame' in owner.collection:
                owner.collection['postgame']['activity']['encounters'] += 1
    return host


def reloads(host, progress):
    """What one pass of the Gen II guards reloads for at the host's frame, with progress last at ``progress``.
    The quiet the no-progress guard counts only grows, so the last pass sees the most."""
    from pokesim.gen2.emulator import Emulator
    why = []
    frame = host.play_clock.frames
    policy = SimpleNamespace(recoveries=0, backouts=0, take_failure=lambda: None, idle=lambda snapshot: False,
                             waiting=lambda snapshot: False, recover=lambda level: None)
    emu = SimpleNamespace(paused=False, manual_mode=False, preparation=None, store=SimpleNamespace(read=lambda key: None),
                          snapshot=SimpleNamespace(valid=True, started=True), frame=frame, last_reload_frame=0,
                          policy=policy, failure_streak=0, invalid_frame=None, battle_frame=None, stuck_frame=frame,
                          screen_frame=frame, progress_frame=progress, progress_exempt=0, play_clock=host.play_clock,
                          stall=SimpleNamespace(frame=None), waiting=False)
    emu._unstick = lambda since, reason: why.append(reason)
    emu._check_stall = lambda: None
    Emulator._check_guards(emu)
    return why


def test_a_rare_hunt_that_flees_every_other_foe_on_its_map_is_not_reloaded():
    owner = hunter()
    host = hunt(owner, LIMIT + 42_000, met=MET_EVERY)
    assert host.play_clock.exempt == LIMIT + 42_000
    assert reloads(host, 1000) == []


def test_a_hunt_whose_map_gives_no_battles_is_still_reloaded():
    owner = hunter()
    host = hunt(owner, LIMIT + 42_000)
    assert host.play_clock.exempt == progress_events.GoalWatch.SHARE * FRAMES_PER_BATTLE
    assert reloads(host, 1000) == ['no progress']


def test_a_hunt_that_stops_meeting_foes_spares_up_to_share_paces_after_the_last():
    window = progress_events.GoalWatch.SHARE * FRAMES_PER_BATTLE
    owner = hunter()
    host, store = worker()
    here = SimpleNamespace(map=RARE['map'], in_battle=0)
    decide(owner, host, store, here, frames=0)
    for _ in range(window // 60):
        decide(owner, host, store, here)
    progress_events.encounter(store, 19)
    met = host.play_clock.frames
    for _ in range(400):
        decide(owner, host, store, here)
    assert store.goal_watch.last == met
    assert host.play_clock.exempt == 2 * window


@pytest.mark.parametrize('method, exempt', [('headbutt', 21 * 7_200), ('grass', 21 * 6_000)])
def test_a_headbutt_hunt_at_a_bad_tree_is_judged_at_its_own_pace(method, exempt):
    """A bad tree gives a battle on one Headbutt in ten, about 7,500 frames a battle. A walk's window is
    6,000 frames."""
    owner = hunter({**RARE, 'method': method})
    host = hunt(owner, 21 * 7_200, met=7_200)
    assert host.play_clock.exempt == exempt


@pytest.mark.parametrize('method, exempt', [('old rod', 21 * 9_000), ('good rod', 21 * 9_000),
                                            ('super rod', 21 * 9_000), ('grass', 21 * 6_000)])
def test_a_rod_hunt_at_its_normal_rate_reads_healthy(method, exempt):
    """A rod hunt meets a battle about each 3,100 frames, and a run of casts with no bite can last three
    times that. A walk's window is 6,000 frames."""
    owner = hunter({**RARE, 'method': method})
    host = hunt(owner, 21 * 9_000, met=9_000)
    assert host.play_clock.exempt == exempt


def test_a_battle_off_the_hunts_map_keeps_nothing_healthy():
    owner = hunter()
    host = hunt(owner, LIMIT + 42_000, met=MET_EVERY, place=RARE['map'] + 1)
    assert host.play_clock.exempt == progress_events.GoalWatch.SHARE * FRAMES_PER_BATTLE
    assert reloads(host, 1000) == ['no progress']


def test_a_shiny_session_that_flees_every_battle_is_not_reloaded():
    owner = hunter(activity=search('shiny'))
    host = hunt(owner, LIMIT + 42_000, met=MET_EVERY, place=5)
    assert reloads(host, 1000) == []
    # The search itself is still up, so the guard passed it as a live session, not as one stood down.
    assert monitor(owner).since('shiny:5') is None


@pytest.mark.parametrize('end', ['bound', 'cap'])
def test_a_gen2_hunt_that_stands_down_at_its_bound_or_cap_takes_other_work_next(monkeypatch, end):
    from pokesim.gen2 import collection
    from test_gen2_release import prerequisite_hunt
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    monkeypatch.setattr(collection, 'hunt', lambda policy, snapshot, Goal: policy.collection['target']['species'])
    monkeypatch.setattr(collection, 'usable', lambda policy, snapshot, row, items: True)
    monkeypatch.setattr(collection, 'deferred', lambda policy, snapshot, species: False)
    monkeypatch.setattr(collection, 'encounter_points', lambda policy, snapshot, mid, method, rare=False: [(5, 5, 0)])
    policy, view, _ = prerequisite_hunt('roomy')
    # Spearow, a missing entry, on a map farther off than the plan's Pidgey.
    policy.data.species[21] = {'name': 'Spearow'}
    policy.data.encounters.append({'species': 21, 'time': 'any', 'map': 2, 'method': 'grass', 'chance': 30})
    policy.nav = SimpleNamespace(walk=lambda snapshot, mid: [0] * mid,
                                 regions=SimpleNamespace(route=lambda *args, **kwargs: []))
    policy.goal = SimpleNamespace(key='collection_hunt')
    view = SimpleNamespace(**{**vars(view), 'map': 1, 'in_battle': 0})
    assert collection.pokedex_hunt(policy, view, None, 'day') == 16
    target = policy.collection['target']
    if end == 'cap':
        # The mark invariants.allowance sets once the hunt spared HUNT_CAP frames.
        target['capped'] = True
    else:
        # A budget is three times the expected decisions.
        target['expected'] = 1
    for _ in range(1 if end == 'cap' else 3):
        policy.clock, policy.decisions = policy.clock + 60, policy.decisions + 1
        collection.observe_search(policy, view)
    assert standing_down(policy, hunt_key(16))
    for _ in range(3):
        policy.clock, policy.decisions = policy.clock + 60, policy.decisions + 1
        assert collection.pokedex_hunt(policy, view, None, 'day') == 21


def gen1_draw(c, snapshot, skipped=None):
    from pokesim.policies.navigation import Navigator
    from pokesim.strategy_data import WORLD
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    return c.offers(snapshot, nav, random.Random(0), skipped)


@pytest.mark.parametrize('end', ['bound', 'cap'])
def test_a_gen1_hunt_that_ends_at_its_bound_or_cap_is_left_out_of_the_next_draws(end):
    from pokesim.policies.collection import Collection
    from test_collection import sid
    from test_long_term_hunts import postgame
    from test_strategy import mon
    snapshot = postgame((mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100),))
    c = Collection()
    c.observe(snapshot)
    _, projects, *_ = gen1_draw(c, snapshot)
    key, project = next((key, project) for key, project in projects.items() if project.get('dv_hunt'))
    c.project = project
    c.remaining = 36000 if end == 'cap' else 120
    for frame in (120, 240):
        c.observe(replace(snapshot, frame=frame, in_battle=1))
    if end == 'cap':
        assert c.project is not None
        c.project['capped'] = True
        c.observe(replace(snapshot, frame=360, in_battle=1))
    assert c.project is None
    assert c.director.outcomes[-1]['reason'] == 'Expedition time budget reached'
    for frame in (480, 600):
        c.observe(replace(snapshot, frame=frame))
        skipped = {}
        _, projects, *_ = gen1_draw(c, replace(snapshot, frame=frame), skipped)
        assert key not in projects and key in skipped
        assert projects
