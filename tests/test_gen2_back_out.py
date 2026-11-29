"""A Gen II back-out reads the screen from the memory each host really hands a decision.

The hosts boot pokecore's emulators, which serve memory between steps from a snapshot. The decision gets
``pb.memory`` through ``Decider.ask``. These tests boot the demo cartridge the same way, so they run where no
cartridge is installed.
"""
import os

import pytest

from pokecore.emulator import Emulator as CoreEmulator
from pokecore.emulator import demo_rom
from pokecore.gen2.clock import boot
from pokecore.shortcuts import current_screen
from pokecore.trace import Recorder
from pokesim.gen2.data import GameData
from pokesim.randomized import rom_stream
from pokesim.runtime.game_loop import Decider
from pokesim.yellow import open_emulator
from test_gen2_robustness import screen

GEN2_DATA = os.environ.get('GEN2_DATA_DIR')
pytestmark = pytest.mark.skipif(not GEN2_DATA, reason='Set GEN2_DATA_DIR to generated local game data')


def headless():
    # The headless adapter's boot (gen2/adapter.py) for a run that keeps no trace.
    return boot(rom_stream(demo_rom()), sound=False), None


def traced():
    # The app's boot, and a traced headless run's: the tracer's Recorder swaps in a traced memory view.
    pb, _ = headless()
    return pb, Recorder(pb)


def gen1():
    # The Gen I hosts' boot (emulator.py and adapter.py), whose view the same Decider hands on.
    pb = open_emulator(rom_stream(demo_rom()), default=CoreEmulator, yellow=False, window='null',
                       sound_emulated=False, snapshot=True)
    return pb, None


@pytest.fixture(scope='module')
def data():
    return GameData.load(GEN2_DATA, 'crystal')


@pytest.mark.parametrize('host', [headless, traced, gen1], ids=['headless', 'traced', 'gen1'])
def test_a_back_out_names_the_screen_of_the_memory_the_host_hands(data, host):
    from pokesim.gen2.policy import Policy, back_out
    pb, recorder = host()
    policy = Policy(data, seed=1, starter='cyndaquil')
    # A rescue under way, so the decision plays its next button and reads nothing more of the demo cartridge.
    policy.recover(1)
    snapshot = screen(['Huh?'] * 18, started=True, valid=True, in_battle=0)
    assert [action.button for action in Decider(lambda: 0).ask(policy, snapshot, pb)] == ['b']
    back_out(policy)
    assert policy.backed_out == (current_screen(pb.memory, data.game), 'screen unchanged', None)
    if recorder is not None:
        recorder.detach()


def test_a_back_out_before_the_first_decision_names_no_screen(data):
    from pokesim.gen2.policy import Policy, back_out
    policy = Policy(data, seed=1, starter='cyndaquil')
    assert back_out(policy) == 1
    assert policy.backed_out == (None, 'screen unchanged', None)
