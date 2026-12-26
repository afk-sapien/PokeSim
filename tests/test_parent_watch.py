"""The two worker processes and the pipe that tells them the app is still there (#960).

On Windows, waiting in a read of that pipe froze the trade worker at its first import of numpy. These
start the real workers as the app does, with the free demo cartridge of pyboy-rs, so they run on
every system."""
import hashlib
import io
import json
import subprocess
import sys
import threading
import time

import pytest
from pokecore.emulator import Emulator, demo_rom
from pokecore.gen1_link_metadata import BUILDS
from pokesim.interactions.verification import individual_key, party

RED = next(build for build in BUILDS.values() if build['version'] == 'Red')

# The trade worker, with the demo cartridge among the ones it knows.
TRADE = '''
import sys
from pokecore.gen1_link_metadata import BUILDS
build = next(value for value in BUILDS.values() if value['version'] == 'Red')
BUILDS[sys.argv.pop(1)] = {**build, 'signatures': {}}
from pokesim.interactions.link_worker import main
main()
'''

# The game worker, with a game that loads numpy, says so and then takes so many seconds to start.
# The second number is how long it may take to end by itself.
GAME = '''
import sys, time
from pokesim.runtime import parent_watch, simulation, worker
parent_watch.GRACE_SECONDS = float(sys.argv[2])
class Game:
    def __init__(self, *args, **options):
        pass
    def start(self):
        import numpy
        print('loaded', file=sys.stderr, flush=True)
        time.sleep(float(sys.argv[1]))
    def close(self):
        pass
simulation.SimulationRuntime = Game
worker.main()
'''


class Worker:
    def __init__(self, code, *arguments):
        self.lines = []
        self.process = subprocess.Popen([sys.executable, '-c', code, *arguments], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.reader = threading.Thread(target=lambda: self.lines.extend(self.process.stdout), daemon=True)
        self.reader.start()

    def wait_for(self, enough, seconds=60):
        deadline = time.monotonic() + seconds
        while not enough(self.lines) and self.process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert enough(self.lines), (self.process.poll(), self.lines[-3:])

    def lose_the_parent(self, seconds=30):
        self.process.stdin.close()
        self.process.wait(seconds)
        return self.process.returncode


@pytest.fixture
def start():
    workers = []

    def begin(*arguments):
        workers.append(Worker(*arguments))
        return workers[-1]
    yield begin
    for worker in workers:
        worker.process.kill()
        worker.process.wait(10)
        worker.reader.join(10)
        worker.process.stdout.close()


def cartridge():
    """The demo cartridge, widened to the size of Red and with save memory."""
    rom = bytearray(demo_rom().read_bytes().ljust(1 << 20, b'\0'))
    rom[0x147:0x14a] = bytes([0x13, 5, 3])
    rom[0x3ff0:0x3ff2] = bytes(2)
    rom[0x14d] = -sum(value + 1 for value in rom[0x134:0x14d]) & 255
    return bytes(rom)


def in_a_pokemon_center(rom):
    """A state whose memory reads as a trainer in a Pokémon Center with one Pokémon, and that Pokémon's key."""
    game = Emulator(io.BytesIO(rom), ram_file=io.BytesIO(bytes(32768)))
    game.tick(30)
    struct = bytearray(44)
    struct[0], struct[2], struct[33], struct[35] = 84, 20, 5, 20
    struct[12:14] = bytes([12, 34])
    values = {0xd163: 1, 0xd164: 84, 0xd165: 255, 0xd35e: 41, 0xd361: 7, 0xd362: 3, 0xcfcb: 1, 0xd057: 0,
              0xcc26: 0, 0xd12b: 0, **{0xd16b + index: value for index, value in enumerate(struct)},
              **dict.fromkeys(range(0xc3a0, 0xc508), 0x7f)}
    for address, value in values.items():
        game.memory[address] = value
    state = io.BytesIO()
    game.save_state(state)
    return state.getvalue(), individual_key(party(game, RED['symbols'])[0])


def test_the_trade_worker_keeps_reporting_and_ends_with_its_parent(start, tmp_path):
    rom = cartridge()
    state, key = in_a_pokemon_center(rom)
    (tmp_path / 'demo.gb').write_bytes(rom)
    (tmp_path / 'demo.state').write_bytes(state)
    side = {'rom_path': str(tmp_path / 'demo.gb'), 'checkpoint_path': str(tmp_path / 'demo.state'), 'selected_key': key}
    (tmp_path / 'plan.json').write_text(json.dumps({
        'interaction_id': 'demo', 'attempt_id': 'demo', 'speed': 1,
        'left': {'adventure_id': 'left', **side}, 'right': {'adventure_id': 'right', **side}}), encoding='utf-8')
    worker = start(TRADE, hashlib.sha1(rom).hexdigest(), '--plan', str(tmp_path / 'plan.json'),
                   '--out', str(tmp_path / 'out'), '--watch-parent')
    worker.wait_for(lambda lines: sum('"phase"' in line for line in lines) >= 10)
    assert worker.lose_the_parent() == 1
    failure = json.loads((tmp_path / 'out' / 'failure.json').read_text(encoding='utf-8'))
    assert 'parent disconnected' in failure['error']


@pytest.mark.parametrize('starting, grace, code', [(1, 10, 0), (600, 3, 2)])
def test_the_game_worker_ends_with_its_parent(start, tmp_path, starting, grace, code):
    """By itself when it can, and by force when its game hangs."""
    (tmp_path / 'demo.gb').write_bytes(cartridge())
    worker = start(GAME, str(starting), str(grace))
    # The second line stays in the reader's own buffer. It must not look like a parent that left.
    worker.process.stdin.write(json.dumps({
        'protocol': 1, 'adventure_id': 'demo', 'generation': 'demo', 'token': 'x' * 32,
        'settings': {'rom_path': str(tmp_path / 'demo.gb'), 'data_dir': str(tmp_path / 'data'),
                     'game_data_dir': str(tmp_path / 'game-data')}}) + '\nmore\n')
    worker.process.stdin.flush()
    worker.wait_for(lambda lines: 'loaded\n' in lines)
    assert worker.lose_the_parent() == code
