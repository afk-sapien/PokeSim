"""Red, Blue and Yellow League wins past the cartridge's cap count as progress (events.league_wins).

pokered's hall_of_fame.asm stops counting Hall of Fame entries at 255. A live Red run went on winning
the League, and its quiet stretch, which read only the cartridge's count, reported it every few game
hours. The run's own count of League wins (RunMemory.championships) has no cap. The quiet stretch and
the League call-off read the higher of the two, which never goes down and is never below the cartridge's.
"""
from types import SimpleNamespace

import pytest

from pokesim import invariants, rewards
from pokesim.adapter import Gen1Adapter
from pokesim.events import RunMemory, league_wins
from pokesim.invariants import Invariants
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE
from pokesim.store import Store
from test_events import snap
from test_release import metadata, restore_emulator

CAP = 255


def test_a_league_win_past_the_cartridge_cap_ends_the_quiet_stretch():
    host = SimpleNamespace(play_clock=SimpleNamespace(frames=0), policy=SimpleNamespace(), invariants=Invariants(1))
    memory = RunMemory(championships=8805)
    for minutes, won in ((0, 0), (10, 1), (20, 0)):
        memory.championships += won
        host.play_clock.frames = minutes * MINUTE
        invariants.decided(host, snap(hall_of_fame_count=CAP), memory)
    assert host.invariants.quiet.since == 10 * MINUTE


@pytest.mark.parametrize('saved, ledger, cartridge, reads, won', [
    # A save from before the run counted, and no gift ledger: the cartridge's count, until the run's passes it.
    ({}, 0, CAP, CAP, CAP),
    ({'championships': 3}, 0, CAP, CAP, CAP),     # a run count below the cartridge's, the same
    ({}, 300, CAP, 300, 301),                     # the same save, with the gift ledger's count of 300 wins
    ({'championships': 8805}, 8831, CAP, 8831, 8832),  # a rewind to a checkpoint 26 wins back
    ({'championships': 250}, 8831, 250, 8831, 8832),   # a rewind to a checkpoint from before the cap
])
def test_a_load_reads_the_run_count_or_the_cartridge_count_whichever_is_higher(
        tmp_path, monkeypatch, saved, ledger, cartridge, reads, won):
    store = Store(tmp_path)
    try:
        if ledger:
            rewards.initialize(store, ledger)
        path = store.write_checkpoint(b'saved', dict(metadata(), run_memory=saved))
        emu = restore_emulator(store)
        monkeypatch.setattr('pokesim.emulator.read_snapshot', lambda *args: snap(frame=900, hall_of_fame_count=cartridge))
        emu._load_state_file(path)
        assert league_wins(emu.snapshot, emu.mem) == reads
        emu.mem.championships += 1
        assert league_wins(emu.snapshot, emu.mem) == won
    finally:
        store.close()


def test_a_headless_rewind_keeps_the_run_count_as_the_application_load_does():
    run = SimpleNamespace(frame=0, memory=RunMemory(championships=8831))
    Gen1Adapter.after_load(SimpleNamespace(), run, {'run_memory': {'championships': 8805}}, False)
    assert league_wins(snap(hall_of_fame_count=CAP), run.memory) == 8831
