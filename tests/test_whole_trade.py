"""One automatic trade from its proposal to both games playing on, through the real app and its worker processes.

It runs on every system, Windows above all: automatic trading once froze both games there (issue 960). The
cartridges are our own (club_cartridge.py), so what is not covered is the behaviour of the real games in the Cable
Club. The app, both game workers and the trade worker are started as the app starts them and their code is
unchanged. Each only learns, before anything of PokeSim loads, that the two files are a Red and a Blue.
"""
import hashlib
import json
import os
import subprocess
import sys
import time

import pytest

from club_cartridge import build
from pokesim import game_data
from pokesim.app import cli

# Loaded by every Python the app starts. It may not load numpy: a first numpy import behind a waiting read of
# standard input was what froze, and loading it here would hide that.
KNOWN = '''
import sys
ROMS = {roms!r}
import pokecore.rom
import pokecore.gen1_link_metadata as link
import pokesim.cartridges as cartridges
red = next(build for build in link.BUILDS.values() if build['version'] == 'Red')
for version, sha1 in ROMS.items():
    real = next(cartridge for cartridge in cartridges.CARTRIDGES if cartridge.version == version)
    pokecore.rom.KNOWN_ROM_SHA1[sha1] = pokecore.rom.KNOWN_ROM_SHA1[real.sha1]
    link.BUILDS[sha1] = dict(red, version=version.capitalize(), signatures={{}})
    cartridges.CARTRIDGES += (cartridges.Cartridge(version, 1, sha1, real.title, real.starters),)
assert 'numpy' not in sys.modules and 'pokesim.config' not in sys.modules
'''
RUNS = int(os.environ.get('POKESIM_WHOLE_TRADES', '1'))


class Library:
    """The app as a user starts it, on an empty folder."""

    def __init__(self, folder):
        self.root, self.log = folder / 'library', folder / 'app.log'
        self.roms = {version: build(version) for version in ('red', 'blue')}
        site = folder / 'site'
        site.mkdir()
        (site / 'sitecustomize.py').write_text(KNOWN.format(
            roms={version: hashlib.sha1(raw).hexdigest() for version, raw in self.roms.items()}), encoding='utf-8')
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(('POKESIM_', 'AUTH', 'OIDC_', 'NTFY')) and key not in {'HOST', 'PORT', 'PUBLIC_URL'}}
        env['PYTHONPATH'] = os.pathsep.join(filter(None, (str(site), env.get('PYTHONPATH'))))
        with self.log.open('w', encoding='utf-8') as log:
            self.process = subprocess.Popen(
                [sys.executable, '-m', 'pokesim', 'serve', '--data-dir', str(self.root), '--host', '127.0.0.1',
                 '--port', '0', '--game-data-dir', str(game_data.directory())], env=env, stdout=log, stderr=subprocess.STDOUT)
        self.until(lambda: (self.root / 'cli.token').exists(), 90, 'The app did not start')
        self.app = cli.RunningApplication(self.root)

    def request(self, method, path, **kwargs):
        return self.app.request(method, path, **kwargs)

    def until(self, check, seconds, problem):
        """The first true answer of ``check``, or a failure that shows the logs."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and self.process.poll() is None:
            if found := check():
                return found
            time.sleep(0.25)
        trades = json.dumps(self.request('GET', '/api/v1/interactions'))[:3000] if hasattr(self, 'app') else ''
        pytest.fail(f'{problem}\n{trades}\n{self.logs()}')

    def logs(self):
        paths = [self.log, *self.root.glob('adventures/*/logs/worker.log'), *self.root.glob('interactions/*/attempts/*/*.json')]
        return '\n'.join(f'== {path.name}\n' + path.read_text(encoding='utf-8', errors='replace')[-3000:] for path in paths)

    def start_game(self, version):
        rom = self.request('POST', '/api/v1/cartridges', params={'slot': version}, content=self.roms[version],
                           headers={'Content-Type': 'application/octet-stream'})['rom']
        aid = self.request('POST', '/api/v1/adventures', json={'name': version.capitalize(), 'rom_id': rom['id']})['id']
        self.request('POST', f'/api/v1/adventures/{aid}/start', json={})
        return aid

    def game(self, aid):
        """What the game's own worker says of it, or None while it starts."""
        row = next(row for row in self.request('GET', '/api/v1/adventures')['adventures'] if row['id'] == aid)
        return self.request('GET', f'/games/{aid}/api/state') if row['state'] == 'running' else None

    def held(self, aid):
        """The names of the party, in order, and how many Pokémon are in the box."""
        game = (self.game(aid) or {}).get('game') or {}
        return [mon['nick'] for mon in game.get('party') or ()], (game.get('storage') or {}).get('count')

    def playing(self, aid):
        """The seconds on the game's own clock and where its trainer stands, or None while something holds it."""
        state = self.game(aid)
        if not state or not state['game'] or state['paused'] or state['manual_mode'] or not state['health']['ok']:
            return None
        return state['game']['playtime_seconds'], tuple(state['game'][key] for key in ('map', 'x', 'y'))

    def finished(self):
        """The first trade that ended, however it ended."""
        return next(iter(self.request('GET', '/api/v1/interactions')['history']), None)

    def close(self):
        if hasattr(self, 'app'):
            self.app.close()
        self.process.terminate()
        try:
            self.process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)


@pytest.fixture
def library(tmp_path):
    library = Library(tmp_path)
    try:
        yield library
    finally:
        library.close()


@pytest.mark.parametrize('run', range(1, RUNS + 1))
def test_an_automatic_trade_ends_with_both_games_playing_on(library, run):
    red, blue = library.start_game('red'), library.start_game('blue')
    library.until(lambda: library.held(red) == library.held(blue) == (['SNORLAX'], 3), 90, 'The two games did not start')
    # Nothing here asks for a trade. The app proposes it, and a trade that fails lands in the history too.
    trade = library.until(library.finished, 150, 'No automatic trade ended')
    assert (trade['phase'], trade['decision'], trade['failure_reason']) == ('completed', 'COMMIT', None), library.logs()
    assert {trade['left_id'], trade['right_id']} == {red, blue}
    library.until(lambda: library.held(red) == (['SNORLAX', 'SANDSHREW'], 2)
                  and library.held(blue) == (['SNORLAX', 'EKANS'], 2), 30, 'A game does not hold what it received')
    # Both play on: nobody holds them, their own clocks run and the bot walks them somewhere else.
    before = [library.playing(aid) for aid in (red, blue)]
    library.until(lambda: all(now and then and now[0] >= then[0] + 10 and now[1] != (41, 11, 3)
                              for now, then in zip([library.playing(aid) for aid in (red, blue)], before)),
                  90, f'A game does not play on after its trade: {before}')
    assert library.request('GET', '/api/v1/interactions')['active'] == []
