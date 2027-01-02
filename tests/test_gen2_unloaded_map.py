"""A cartridge that restarted to its opening, and a goal that keeps failing for want of a route.

After a reset the main menu reads the save, so party and place look like a started run with no map loaded (width 0).
"""
from types import SimpleNamespace

from pokesim.runtime.policy import PolicyContext


class Cartridge:
    """Zeroed RAM with chosen bytes by symbol name."""

    def __init__(self, data, **values):
        self.values = {tuple(data.symbols[name]): value for name, value in values.items()}

    def __getitem__(self, key):
        bank, window = key if isinstance(key, tuple) else (0, key)
        return [self.values.get((bank, address), 0) for address in range(window.start, window.stop)]


def snapshot_at(data, constant, map_width=0):
    return SimpleNamespace(started=True, valid=True, in_battle=0, hall_of_fame_count=0, map=data.map_ids[constant],
                           x=7, y=7, party=(), stored=(), items=(), badges=0, owned=frozenset(), step_count=0,
                           breeding_compatible=False, event_flags=bytes(256), map_width=map_width, tiles=(), text='')


def test_policy_continues_the_save_instead_of_walking_an_unloaded_map(data, monkeypatch):
    from pokesim.gen2 import contest, policy as module, ruins, tower
    from pokesim.gen2.policy import Policy
    monkeypatch.setattr(module, 'update_world', lambda *args: None)
    for part in (ruins, contest, tower):
        monkeypatch.setattr(part, 'control', lambda *args: None)
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.naming.step = lambda snapshot, mem: None
    snapshot = snapshot_at(data, 'BATTLE_TOWER_1F' if data.game == 'crystal' else 'OLIVINE_CITY')
    action, = policy.step(PolicyContext(snapshot, policy.clock, Cartridge(data)))
    assert policy.mode == 'opening'
    assert action.button in {'start', 'a'}
    assert not policy.unloaded(snapshot_at(data, 'OLIVINE_CITY', map_width=8))


def test_a_policy_recovery_does_not_make_the_same_tile_look_like_progress(data):
    """Each recovery starts a fresh navigator with no visits."""
    from pokesim.gen2.emulator import Emulator
    from pokesim.gen2.policy import Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    snapshot = snapshot_at(data, 'ROUTE_29')
    emu = SimpleNamespace(policy=policy, history={'maps': [snapshot.map]}, explored=set(), progress_keys=[],
                          progress_frame=0, stuck_frame=0, frame=100, failure_streak=0,
                          play_clock=SimpleNamespace(exempt=0))
    Emulator._watch_progress(emu, snapshot)
    for frame in (200, 300, 400):
        policy.nav.visits[(snapshot.map, snapshot.x, snapshot.y)] = 1
        policy.fail('no route to a goal')
        emu.failure_streak += 1
        emu.frame = frame
        Emulator._watch_progress(emu, snapshot)
    assert emu.failure_streak == 3
    assert emu.progress_frame == 100


def test_two_party_members_that_trade_places_at_a_pc_are_no_progress(data):
    from pokesim.gen2.emulator import Emulator
    snapshot = snapshot_at(data, 'ROUTE_29')
    first, second = (SimpleNamespace(species=species, level=30, experience=27000, egg=False, friendship=70)
                     for species in (16, 19))
    emu = SimpleNamespace(history={'maps': [snapshot.map]}, explored=set(), progress_keys=[], progress_frame=0,
                          stuck_frame=0, frame=0, failure_streak=0, play_clock=SimpleNamespace(exempt=0))
    for party in [(first,), (first, second), (second,)] * 4:
        emu.frame += 100
        snapshot.party = party
        Emulator._watch_progress(emu, snapshot)
    assert emu.progress_frame == 300
    first.experience += 1
    snapshot.party = (first,)
    Emulator._watch_progress(emu, snapshot)
    assert emu.progress_frame == 1200
