"""Reproduce issue #960 without a game cartridge: does the link cable worker freeze on Windows?

Run with the Python of an installed PokeSim. The cartridge is the free demo that ships with pyboy-rs,
widened to a Game Boy cartridge with save memory and given one party Pokemon. The worker's own code runs
unchanged. A sitecustomize module, loaded only in the child, adds the demo to the list of known cartridges
and writes every thread's stack to a file after a while.

Each arm starts the worker the way Coordinator._run_cable does, except where its name says otherwise.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

SITE = '''
import faulthandler, os, sys
if os.environ.get('PROBE_STACKS') and 'link_worker' in ' '.join(sys.orig_argv):
    faulthandler.dump_traceback_later(float(os.environ['PROBE_AFTER']), file=open(os.environ['PROBE_STACKS'], 'w'))
    if os.environ.get('PROBE_NUMPY_FIRST'):
        import numpy
    import hashlib
    from pokecore.gen1_link_metadata import BUILDS
    build = next(value for value in BUILDS.values() if value['version'] == 'Red')
    BUILDS[os.environ['PROBE_SHA1']] = {**build, 'signatures': {}}
'''

BLOCKED = '''
import faulthandler, sys, threading, time
faulthandler.dump_traceback_later({after}, file=sys.stderr)
threading.Thread(target=lambda: sys.stdin.read(1), daemon=True).start()
time.sleep(0.5)
start = time.monotonic()
import {module}
print('imported after', round(time.monotonic() - start, 2), flush=True)
'''


def cartridge():
    from pokecore.emulator import demo_rom
    raw = bytearray(demo_rom().read_bytes().ljust(1 << 20, b'\0'))
    raw[0x147:0x14a] = bytes([0x13, 5, 3])
    raw[0x3ff0:0x3ff2] = bytes(2)
    checksum = 0
    for value in raw[0x134:0x14d]:
        checksum = checksum - value - 1 & 255
    raw[0x14d] = checksum
    return bytes(raw)


def checkpoint(rom):
    """A demo state whose memory reads as a trainer standing in a Pokemon Center with one Pokemon."""
    import io
    from pokecore.emulator import Emulator
    from pokesim.interactions.verification import individual_key, party
    from pokecore.gen1_link_metadata import BUILDS
    symbols = next(value for value in BUILDS.values() if value['version'] == 'Red')['symbols']
    game = Emulator(io.BytesIO(rom), ram_file=io.BytesIO(bytes(32768)))
    game.tick(30)
    game.memory[0xd163] = 1
    game.memory[0xd164] = 84
    game.memory[0xd165] = 255
    struct = bytearray(44)
    struct[0], struct[2], struct[33], struct[35] = 84, 20, 5, 20
    struct[12:14] = bytes([12, 34])
    for index, value in enumerate(struct):
        game.memory[0xd16b + index] = value
    for address in range(0xc3a0, 0xc508):
        game.memory[address] = 0x7f
    for address, value in ((0xd35e, 41), (0xd361, 7), (0xd362, 3), (0xcfcb, 1), (0xd057, 0), (0xcc26, 0), (0xd12b, 0)):
        game.memory[address] = value
    stream = io.BytesIO()
    game.save_state(stream)
    return stream.getvalue(), individual_key(party(game, symbols)[0])


def plan(root, rom, state, key, seconds=900):
    (root / 'demo.gb').write_bytes(rom)
    (root / 'demo.state').write_bytes(state)
    side = {'rom_path': str(root / 'demo.gb'), 'checkpoint_path': str(root / 'demo.state'), 'selected_key': key}
    return {'interaction_id': 'probe', 'attempt_id': 'probe', 'timeout_seconds': seconds, 'speed': 1,
            'left': {'adventure_id': 'left', **side}, 'right': {'adventure_id': 'right', **side}}


def native_stacks(pid):
    """Every native and Python stack of the worker and its children, when py-spy is installed."""
    for tool in ('py-spy', 'py-spy.exe'):
        try:
            text = subprocess.run([tool, 'dump', '--native', '--subprocesses', '--pid', str(pid)],
                                  capture_output=True, text=True, timeout=60)
            return (text.stdout + text.stderr)[-6000:]
        except (OSError, subprocess.TimeoutExpired) as error:
            result = repr(error)
    return result


def arm(name, root, value, limit, *, stdin='open', numpy_first=False, nudge=False):
    folder = root / name
    folder.mkdir()
    (folder / 'plan.json').write_text(json.dumps(value), encoding='utf-8')
    site = root / 'site'
    site.mkdir(exist_ok=True)
    (site / 'sitecustomize.py').write_text(SITE, encoding='utf-8')
    import hashlib
    env = {**os.environ, 'PYTHONPATH': str(site), 'PROBE_STACKS': str(folder / 'stacks.txt'),
           'PROBE_AFTER': str(limit / 2), 'PROBE_SHA1': hashlib.sha1((root / 'demo.gb').read_bytes()).hexdigest()}
    if numpy_first:
        env['PROBE_NUMPY_FIRST'] = '1'
    command = [sys.executable, '-m', 'pokesim.interactions.link_worker', '--plan', str(folder / 'plan.json'),
               '--out', str(folder / 'outputs')]
    if stdin == 'open':
        command.append('--watch-parent')
    started = time.monotonic()
    process = subprocess.Popen(command, stdin=subprocess.PIPE if stdin == 'open' else subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=env)
    lines = []
    reader = threading.Thread(target=lambda: lines.extend(process.stdout), daemon=True)
    reader.start()
    try:
        process.wait(limit)
        frozen, state = False, f'ended with {process.returncode}'
    except subprocess.TimeoutExpired:
        # The demo has no attendant to reach, so a healthy worker is still walking and still reporting.
        before = len(lines)
        time.sleep(5)
        frozen = len(lines) == before
        state = 'FROZEN' if frozen else 'healthy, still reporting'
    print(f'\n== {name}: {state} after {time.monotonic() - started:.1f} s, {len(lines)} reports', flush=True)
    if frozen:
        print('-- python stacks\n' + (folder / 'stacks.txt').read_text(errors='replace')[:5000])
        print('-- native stacks\n' + native_stacks(process.pid))
        if nudge:
            process.stdin.write('x')
            process.stdin.flush()
            try:
                process.wait(20)
            except subprocess.TimeoutExpired:
                pass
            print(f'-- one byte on stdin: lines now {len(lines)}, exit {process.poll()}')
    if process.stdin:
        process.stdin.close()
    if process.poll() is None:
        process.terminate()
    process.wait(20)
    reader.join(5)
    print('-- last output:', [line.strip()[:300] for line in lines[-2:]], flush=True)
    return frozen


def imports(limit):
    for module in ('numpy', 'PIL.Image, PIL._imaging', 'pyboy_rs', 'sqlite3', 'ssl'):
        process = subprocess.Popen([sys.executable, '-c', BLOCKED.format(module=module, after=limit / 2)],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            process.wait(limit)
            state = f'ended with {process.returncode}'
        except subprocess.TimeoutExpired:
            state = 'FROZEN'
        if process.poll() is None:
            process.kill()
        print(f'== import {module} behind a blocked stdin read: {state}. {process.stdout.read()[-700:].strip()}', flush=True)


def coordinator(root, value, limit):
    """The app's own Coordinator starts the worker and is the one to give up on it."""
    import hashlib
    from types import SimpleNamespace
    from pokesim.app.coordinator import Coordinator
    folder = root / 'coordinator'
    folder.mkdir()
    os.environ.update(PYTHONPATH=str(root / 'site'), PROBE_STACKS=str(folder / 'stacks.txt'), PROBE_AFTER='1000',
                      PROBE_SHA1=hashlib.sha1((root / 'demo.gb').read_bytes()).hexdigest())
    row = {'id': 'probe', 'plan': {'participants': ['left', 'right'], 'attempt_id': 'probe'}}
    registry = SimpleNamespace(adventure=lambda aid: {'version': 'red'}, update_transaction=lambda *a, **k: row,
                               transaction=lambda tid: {'decision': None})
    app = Coordinator(SimpleNamespace(registry=registry, root=folder,
                                      assets=SimpleNamespace(game_data_dir=os.environ['GAME_DATA_DIR'])))
    print('\n== coordinator: its own limit is', app.session_timeout, 's, shortened here to', limit)
    app.session_timeout = limit
    started = time.monotonic()
    try:
        app._run_cable(row, value)
    except Exception as error:
        print(f'== coordinator gave up after {time.monotonic() - started:.1f} s: {type(error).__name__}: {error}')
    kept = next(folder.rglob('diagnostics.json'), None)
    print('-- reports the coordinator kept:', len(json.loads(kept.read_text())) if kept else 'no file')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--limit', type=float, default=60)
    limit = parser.parse_args().limit
    import importlib.metadata
    print(sys.version, sys.platform, 'pokesim', importlib.metadata.version('pokesim'),
          'numpy', importlib.metadata.version('numpy'), 'pyboy-rs', importlib.metadata.version('pyboy-rs'))
    with tempfile.TemporaryDirectory(prefix='trade-probe-', ignore_cleanup_errors=True) as temporary:
        root = Path(temporary)
        rom = cartridge()
        state, key = checkpoint(rom)
        value = plan(root, rom, state, key)
        arm('as-the-app-starts-it', root, value, limit, nudge=True)
        arm('without-the-stdin-watch', root, value, limit, stdin='none')
        arm('numpy-loaded-first', root, value, limit, numpy_first=True)
        imports(limit / 2)
        coordinator(root, value, limit)


if __name__ == '__main__':
    main()
