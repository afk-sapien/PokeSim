"""Every replay tool that takes --adventure installs the adventure's settings before anything reads the tables.

A Gen I table takes a patched cartridge's settings as it loads, and modules load their tables at import
(game_data.load), so a tool that imports one before use_adventure would play the patched cartridge with the
clean tables. use_adventure refuses that order. These tests run each tool's real main in a fresh interpreter
up to its first boot, so an import that reads the tables too early fails here, whichever tool it is in.

Without a Red cartridge, as in CI, a stand-in file plays Red and stands in for the patched build, which needs
the real cartridge. With one, the first boot must be handed the patched bytes.
"""
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys

from pokecore.emulator_state import checkpoint_metadata
import pytest

from pokesim import randomized

ROOT = Path(__file__).resolve().parents[1]
ROM = Path(os.environ.get('ROM_PATH', ROOT / 'roms' / 'pokered.gb'))
RED = 'ea9bcae617fdf159b045185467ae58b2e4a48b9a'
CODE = 'PSR1-RED-W-4242'
HAS_RED = ROM.is_file() and hashlib.sha1(ROM.read_bytes()).hexdigest() == RED

# Runs tools/<tool>'s main with the rest of argv, and stops it where the first replay boots: every boot asks
# randomized.rom_stream for its bytes, and that module reads no tables. Forked pool workers keep the stop.
DRIVER = """
import importlib, io, json, multiprocessing, os, sys
from pathlib import Path
from types import SimpleNamespace
from pokesim import randomized
tool, marker, mode, argv = sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4:]
if mode == 'stand-in':
    from pokesim import cartridges
    red = next(cartridge for cartridge in cartridges.CARTRIDGES if cartridge.version == 'red')
    stand_in = Path(os.environ['ROM_PATH']).read_bytes()
    identify = cartridges.identify
    cartridges.identify = lambda raw: red if raw == stand_in else identify(raw)
    plain = SimpleNamespace(wild=False, starters=False, trainers=False)
    randomized._run = lambda code, path, size, mtime: randomized.Run(
        code, 'red', plain, b'patched ' + stand_in, None, SimpleNamespace(generation=1))
stream = randomized.rom_stream

def first_boot(rom):
    given = stream(rom)
    patched = isinstance(given, io.BytesIO) and given.getvalue() != Path(rom).read_bytes()
    marker.write_text(json.dumps({'rom': str(Path(rom).resolve()), 'patched': patched,
                                  'settings': bool(os.environ.get(randomized.ENV))}), encoding='utf-8')
    raise RuntimeError('the first replay boots here')

randomized.rom_stream = first_boot
if 'fork' in multiprocessing.get_all_start_methods():
    multiprocessing.set_start_method('fork')
try:
    importlib.import_module('pokesim.replay.' + tool).main(argv)
except RuntimeError as error:
    if not marker.exists():
        raise
"""

# stuck_scenarios boots in a pool worker. A spawned worker starts a fresh interpreter without the stop, so its
# case needs fork. The tool itself runs on the platform's default start method.
TOOLS = (pytest.param('stuck_scenarios', marks=pytest.mark.skipif(
    'fork' not in multiprocessing.get_all_start_methods(), reason='no fork on this platform')),
         'find_stalls', 'validate_progress')
MODES = ('stand-in', pytest.param('cartridge', marks=pytest.mark.skipif(not HAS_RED, reason='private ROM unavailable')))


def checkpoint(folder, rom):
    folder.mkdir(parents=True)
    state = folder / 'start.state'
    state.write_bytes(b'save')
    manifest = dict(checkpoint_metadata(), format=1, rom_sha1=hashlib.sha1(rom.read_bytes()).hexdigest(), frame=0,
                    policy='strategic', policy_state={}, run_memory={}, sha256=hashlib.sha256(b'save').hexdigest())
    state.with_suffix('.json').write_text(json.dumps(manifest), encoding='utf-8')
    return state


@pytest.mark.parametrize('mode', MODES)
@pytest.mark.parametrize('tool', TOOLS)
def test_a_tool_installs_the_adventures_settings_before_it_reads_a_table(tool, mode, tmp_path):
    env = {key: value for key, value in os.environ.items()
           if key not in (randomized.ENV, 'POKESIM_GEN1_VARIANT', 'POKESIM_SCENARIOS')}
    if mode == 'stand-in':
        rom = tmp_path / 'red.gb'
        rom.write_bytes(bytes(1 << 20))
        for name in ('BLUE_ROM_PATH', 'YELLOW_ROM_PATH', 'GEN2_CARTRIDGE_DIR'):
            env.pop(name, None)
        env['ROM_PATH'] = str(rom)
    else:
        rom = ROM
    adventure = tmp_path / 'adventure.json'
    adventure.write_text(json.dumps({'settings': {'version': 'red', 'randomizer': CODE}}), encoding='utf-8')
    if tool == 'stuck_scenarios':
        # No --rom, so the tool looks for its cartridges as a plain run does.
        checkpoint(tmp_path / 'scenarios' / 'probe', rom)
        (tmp_path / 'scenarios' / 'probe' / 'scenario.json').write_text('{}', encoding='utf-8')
        argv = ['--adventure', adventure, '--root', tmp_path / 'scenarios', 'run', '--jobs', '1']
    elif tool == 'find_stalls':
        argv = ['--rom', rom, '--output', tmp_path / 'out', '--adventure', adventure]
    else:
        argv = ['--rom', rom, '--checkpoint', checkpoint(tmp_path / 'states', rom), '--output',
                tmp_path / 'out.json', '--adventure', adventure]
    marker = tmp_path / 'booted.json'
    done = subprocess.run([sys.executable, '-c', DRIVER, tool, str(marker), mode, *map(str, argv)], env=env,
                          capture_output=True, text=True, check=False, cwd=ROOT, timeout=300)
    assert '4242' not in done.stdout + done.stderr
    assert marker.exists(), (done.stdout + done.stderr)[-2000:]
    booted = json.loads(marker.read_text(encoding='utf-8'))
    assert booted == {'rom': str(rom.resolve()), 'patched': True, 'settings': True}
