"""A Gold, Silver or Crystal hunt spares its frames under one number and stops at HUNT_CAP, through the order a
decision really runs in: the search read charges the record it reads (collection.observe_search), the journey
then takes its own copy of the postgame record (postgame.own), and only after the decision does
_report_marathon hand the charge to invariants.spare (docs/design/trained-out-adventure.md item 1)."""
from types import SimpleNamespace

import pytest

from tests.test_gen2_battle_start import Cartridge, data, policy_on_route  # noqa: F401

from pokesim.runtime.policy import Action, PolicyContext


def searching(data, monkeypatch, tmp_path):
    """A Policy whose better-DV search runs on the map it stands on, with its journey cut to what
    postgame.journey does first, and the emulator side that reports each decision."""
    from pokesim.gen2 import kinds, postgame
    from pokesim.play_clock import PlayClock
    from pokesim.store import Store
    policy, snapshot, hunt, _ = policy_on_route(data, monkeypatch)
    snapshot.event, snapshot.badges = lambda name: False, 0
    row = {'map': snapshot.map, 'method': 'grass', 'species': 16, 'time': 'any', 'chance': 30}
    record = {'kind': 'quality', 'species': 16, 'row': row, 'caught': 0, 'expected': 9, 'seen': [], 'shinies': 0}
    postgame.state(policy)['activity'] = kinds.start(kinds.activity(record), record)

    def journey(snapshot, mem):
        # postgame.journey takes the build's own copy of the record before it steps the activity.
        postgame.own(policy)
        return hunt
    policy.journey = journey
    # The walk itself is beside the point, so each decision ends in one wait.
    policy.follow = lambda *args: Action(None, 0, 24)
    policy.goal = hunt
    watch = SimpleNamespace(key='quality', healthy=lambda frames, price: True, trains=lambda goal: None,
                            observe=lambda *args, **kwargs: None)
    emu = SimpleNamespace(store=Store(tmp_path), policy=policy, play_clock=PlayClock({}), goal_watch=watch)
    return policy, snapshot, emu


def worker(emu, snapshot):
    """The live worker's report after a decision."""
    from pokesim.gen2.emulator import Emulator
    Emulator._report_marathon(emu, snapshot)


def headless(emu, snapshot):
    """A headless run's, which a replay, a stage run and the ladder gate all go through."""
    from pokesim.gen2.adapter import Gen2Adapter
    Gen2Adapter.decided(Gen2Adapter.__new__(Gen2Adapter), emu, snapshot)


def decide(data, policy, snapshot, emu, frames, report=worker):
    """One decision ``frames`` after the last, then its report, as the Gen II loop runs them."""
    emu.play_clock.frames += frames
    policy.step(PolicyContext(snapshot, emu.play_clock.frames, Cartridge(data, wMapWidth=20)))
    report(emu, snapshot)


@pytest.mark.parametrize('report', [worker, headless])
def test_a_postgame_search_spares_under_one_number_and_reaches_its_cap(data, monkeypatch, tmp_path, report):
    """Every read of one search charges the same hunt, so the frames it spares add up under one number and
    the cap lands on the activity the state holds after the decision, which then ends the search. A headless
    run reports its decisions through the worker's own step (invariants.reported), so a replay spares as the
    hosted app does."""
    from pokesim.gen2 import postgame
    from pokesim.invariants import HUNT_CAP
    from pokesim.progress_events import READ_FRAMES
    policy, snapshot, emu = searching(data, monkeypatch, tmp_path)
    try:
        for _ in range(4):
            decide(data, policy, snapshot, emu, READ_FRAMES, report)
        live = postgame.state(policy)['activity']
        # The first read after the start charges nothing, and each of the other three charged READ_FRAMES.
        assert emu.play_clock.exempt == 3 * READ_FRAMES
        assert list(emu.play_clock.spared.values()) == [3 * READ_FRAMES]
        number, = emu.play_clock.spared
        assert live['hunt_number'] == number and not live.get('capped')
        # The hunt has spared all but part of one read's frames, so the next read reaches the cap.
        emu.play_clock.spared[number] = HUNT_CAP - READ_FRAMES // 2
        decide(data, policy, snapshot, emu, READ_FRAMES, report)
        assert postgame.state(policy)['activity']['capped']
        assert emu.play_clock.spared == {number: HUNT_CAP}
    finally:
        emu.store.close()


def test_a_headless_run_judges_a_hunt_by_its_wild_battles_as_the_worker_does(data, monkeypatch, tmp_path):
    """A headless run builds the worker's goal watch on itself, its store and its policy, and hears each wild
    battle through the worker's hook, so a replay judges a hunt's health as the hosted app does: its frames
    are spared while a wild battle on its map came within SHARE paces, not after, and again from the next
    battle (progress_events.GoalWatch.healthy)."""
    from pokesim.gen2 import policy as policy_module, tracking
    from pokesim.gen2.adapter import Gen2Adapter
    from pokesim.gen2.collection import pace
    from pokesim.progress_events import READ_FRAMES, GoalWatch
    from tests.test_gen2_shiny import battle
    policy, snapshot, emu = searching(data, monkeypatch, tmp_path)
    emu.data, emu.store.clock = data, lambda: emu.play_clock.frames
    adapter = Gen2Adapter.__new__(Gen2Adapter)
    adapter.data = data
    monkeypatch.setattr(policy_module, 'Policy', lambda data, seed: policy)
    emu.policy = adapter.new_policy(emu, 1)
    hooks = []
    opened = battle(data, species=16)
    opened.hook_register = lambda bank, address, callback, context: hooks.append((callback, context))
    emu.pb = opened
    monkeypatch.setattr(tracking, 'encounter_hook', lambda memory, data: (0x0F, 0x7CBA))
    try:
        watch = emu.goal_watch
        assert isinstance(watch, GoalWatch) and watch is emu.store.goal_watch is policy.goal_watch
        assert watch.readiness is not None
        adapter.hear_wild_battles(emu)
        (callback, context), = hooks
        for _ in range(2):
            decide(data, policy, snapshot, emu, READ_FRAMES, headless)
        # The first read charges nothing, and the second is spared, the hunt having started a read ago.
        assert emu.play_clock.exempt == READ_FRAMES
        row = postgame_row(policy)
        decide(data, policy, snapshot, emu, watch.SHARE * pace(row), headless)
        # No wild battle came within SHARE paces, so the read is quiet.
        assert emu.play_clock.exempt == READ_FRAMES
        callback(context)
        assert watch.last == emu.play_clock.frames
        decide(data, policy, snapshot, emu, READ_FRAMES, headless)
        assert emu.play_clock.exempt == 2 * READ_FRAMES
    finally:
        emu.store.close()


def postgame_row(policy):
    from pokesim.gen2 import postgame
    return postgame.state(policy)['activity']['row']
