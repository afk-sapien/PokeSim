"""A Gold, Silver or Crystal hunt spares its frames under one number and stops at HUNT_CAP, through the order a
decision really runs in: the search read charges the record it reads (collection.observe_search), the journey
then takes its own copy of the postgame record (postgame.own), and only after the decision does
_report_marathon hand the charge to invariants.spare (docs/design/trained-out-adventure.md item 1)."""
from types import SimpleNamespace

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
    watch = SimpleNamespace(key='quality', healthy=lambda frames, price: True, observe=lambda *args, **kwargs: None)
    emu = SimpleNamespace(store=Store(tmp_path), policy=policy, play_clock=PlayClock({}), goal_watch=watch)
    return policy, snapshot, emu


def decide(data, policy, snapshot, emu, frames):
    """One decision ``frames`` after the last, then its report, as the Gen II loop runs them."""
    from pokesim.gen2.emulator import Emulator
    emu.play_clock.frames += frames
    policy.step(PolicyContext(snapshot, emu.play_clock.frames, Cartridge(data, wMapWidth=20)))
    Emulator._report_marathon(emu, snapshot)


def test_a_postgame_search_spares_under_one_number_and_reaches_its_cap(data, monkeypatch, tmp_path):
    """Every read of one search charges the same hunt, so the frames it spares add up under one number and
    the cap lands on the activity the state holds after the decision, which then ends the search."""
    from pokesim.gen2 import postgame
    from pokesim.invariants import HUNT_CAP
    from pokesim.progress_events import READ_FRAMES
    policy, snapshot, emu = searching(data, monkeypatch, tmp_path)
    try:
        for _ in range(4):
            decide(data, policy, snapshot, emu, READ_FRAMES)
        live = postgame.state(policy)['activity']
        # The first read after the start charges nothing, and each of the other three charged READ_FRAMES.
        assert emu.play_clock.exempt == 3 * READ_FRAMES
        assert list(emu.play_clock.spared.values()) == [3 * READ_FRAMES]
        number, = emu.play_clock.spared
        assert live['hunt_number'] == number and not live.get('capped')
        # The hunt has spared all but part of one read's frames, so the next read reaches the cap.
        emu.play_clock.spared[number] = HUNT_CAP - READ_FRAMES // 2
        decide(data, policy, snapshot, emu, READ_FRAMES)
        assert postgame.state(policy)['activity']['capped']
        assert emu.play_clock.spared == {number: HUNT_CAP}
    finally:
        emu.store.close()
