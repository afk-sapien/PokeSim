"""The journal says once that the PC is full and nothing in it may go."""
from types import SimpleNamespace

from pokesim import pcvalue
from pokesim.store import Store
from test_release_origins import snapshot, stored


def test_the_full_notice_clears_only_when_a_slot_is_free(tmp_path):
    store = Store(tmp_path)
    frames = iter(range(1, 20 * pcvalue.FULL_WAIT, pcvalue.FULL_WAIT))
    store.clock = lambda: next(frames)
    assert not pcvalue.full_notice(store, True, 0) and pcvalue.full_notice(store, True, 0)
    # A League reload restores the policy with its flag clear while the PC is still full.
    assert not pcvalue.full_notice(store, False, 0) and not pcvalue.full_notice(store, True, 0)
    assert not pcvalue.full_notice(store, False, 1)
    assert not pcvalue.full_notice(store, True, 0) and pcvalue.full_notice(store, True, 0)


def test_a_swap_that_fills_the_last_place_for_a_moment_is_no_full_pc(tmp_path):
    """Putting one away before another is taken out filled it, and each training turn sent an alert."""
    store = Store(tmp_path)
    store.clock = lambda: frame
    for start in range(0, 10 * pcvalue.FULL_WAIT, pcvalue.FULL_WAIT):
        for frame, free in ((start, 1), (start + 60, 0), (start + 3600, 0), (start + 3660, 1)):
            assert not pcvalue.full_notice(store, not free, free)


def test_a_restored_policy_journals_the_gen1_pc_full_alert_once(tmp_path):
    from pokesim.emulator import Emulator
    policy = SimpleNamespace(pc_deadlock=True, details=lambda: {'objective': {'title': 'Catch Mew'}})
    emulator = SimpleNamespace(policy=policy, store=Store(tmp_path))
    full = snapshot([stored(0, level=60)], box_counts=(20,) * 12)
    roomy = snapshot([stored(0, level=60)], box_counts=(19,) + (20,) * 11)
    seen = []
    for turn, (flag, snap) in enumerate(((True, full), (True, full), (False, full), (True, full), (False, full),
                                         (True, roomy), (True, full), (True, full)), 1):
        policy.pc_deadlock = flag
        emulator.store.clock = lambda now=turn * pcvalue.FULL_WAIT: now
        events = []
        Emulator._release_journal(emulator, events, snap)
        seen.append([event.type for event in events])
    assert seen == [[], ['pc_full'], [], [], [], [], [], ['pc_full']]
