"""A running Gen II game takes a battle animations change from the settings page without a load.

Skips unless GEN2_CARTRIDGE_DIR (extracted gold.gbc) and GEN2_DATA_DIR (generated local game data) are set.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def test_a_running_gen2_game_takes_an_animations_change_without_a_load(tmp_path):
    cartridges, data = os.environ.get('GEN2_CARTRIDGE_DIR'), os.environ.get('GEN2_DATA_DIR')
    if not cartridges or not data:
        pytest.skip('Set GEN2_CARTRIDGE_DIR and GEN2_DATA_DIR to run a real Generation II game')
    rom = Path(cartridges) / 'gold.gbc'
    if not rom.is_file():
        pytest.skip('gold.gbc is not available')
    # A prepared library holds the shared Gen I tables beside the Gen II bundles.
    from test_gen2_only_library import _reference
    combined = tmp_path / 'game-data'
    shutil.copytree(_reference(tmp_path), combined)
    shutil.copytree(Path(data) / 'gen2', combined / 'gen2', dirs_exist_ok=True)
    code = f"""
import time
from pokesim import config
from pokesim.gen2.emulator import Emulator
from pokesim.runtime.settings import SimulationSettings
from pokesim.runtime.simulation import SimulationRuntime

loads = []
for name in ('_load_state_file', '_boot'):
    def counted(self, *args, real=getattr(Emulator, name), name=name, **kwargs):
        loads.append(name)
        return real(self, *args, **kwargs)
    setattr(Emulator, name, counted)


def wait(check, what, seconds):
    deadline = time.monotonic() + seconds
    while not runtime.call(check):
        assert time.monotonic() < deadline, what
        time.sleep(0.2)


settings = SimulationSettings(rom_path={str(rom)!r}, data_dir={str(tmp_path / 'adventure')!r},
                              game_data_dir={str(combined)!r}, speed=0)
with SimulationRuntime(settings) as runtime:
    emu = runtime.emulator
    bank, address = emu.data.symbols['wOptions']
    animations_off = lambda: emu.pb.memory[bank, address] & 0x80
    wait(lambda: emu.options_written is not None, 'the game never wrote its options', 600)
    assert not runtime.call(animations_off)
    before = list(loads)
    # What the settings page's play settings route does, on the game thread.
    runtime.call(lambda: setattr(config, 'BATTLE_ANIMATIONS', False))
    wait(animations_off, 'turning animations off never reached the game', 60)
    runtime.call(lambda: setattr(config, 'BATTLE_ANIMATIONS', True))
    wait(lambda: not animations_off(), 'turning animations on never reached the game', 60)
    assert loads == before, 'the change came with a load'
"""
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                            cwd=Path(__file__).parents[1], timeout=900)
    assert result.returncode == 0, result.stderr[-2000:]
