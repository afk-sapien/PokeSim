"""A browser that drops its connection leaves no error in the app, keeps it reachable and does not hold up a quit.

asyncio's default event loop on Windows can fail at all three (issue 960). It raises while it closes such a connection,
which showed as "Needs attention". A drop before the app accepted the connection closes the app's own port.
"""
import contextlib
import os
import socket
import struct
import subprocess
import sys
import time
from urllib.parse import urlsplit

import pytest

from pokesim.app import cli


class App:
    def __init__(self, folder):
        self.root, self.log = folder / 'library', folder / 'app.log'
        self.client = None
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(('POKESIM_', 'AUTH', 'OIDC_')) and key not in {'HOST', 'PORT', 'PUBLIC_URL'}}
        with self.log.open('w', encoding='utf-8') as stream:
            self.server = subprocess.Popen([sys.executable, '-m', 'pokesim', 'serve', '--data-dir', str(self.root),
                                            '--host', '127.0.0.1', '--port', '0'],
                                           env=env, stdout=stream, stderr=subprocess.STDOUT)

    def connect(self):
        deadline = time.monotonic() + 60
        while not (self.root / 'cli.token').exists():
            assert self.server.poll() is None and time.monotonic() < deadline, self.text()
            time.sleep(0.1)
        self.client = cli.RunningApplication(self.root)
        url = urlsplit(str(self.client.client.base_url))
        self.address = url.hostname, url.port
        self.request = f'GET /health/live HTTP/1.1\r\nHost: {url.netloc}\r\n\r\n'.encode()

    def text(self):
        return self.log.read_text(encoding='utf-8', errors='replace')

    @contextlib.contextmanager
    def dropped(self):
        """A connection that ends with a reset, as one of a browser that goes away does."""
        try:
            connection = socket.create_connection(self.address, timeout=10)
        except OSError as error:
            pytest.fail(f'The app takes no more connections: {error}\n{self.text()[-4000:]}')
        with connection:
            with contextlib.suppress(ConnectionError):
                yield connection
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('hh' if os.name == 'nt' else 'ii', 1, 0))

    def check_healthy(self):
        time.sleep(0.5)
        with self.dropped() as connection:
            connection.sendall(self.request)
            assert b'200 OK' in connection.recv(65536), self.text()[-4000:]
        problems, text = self.client.request('GET', '/api/v1/watchdog')['problems'], self.text()
        assert problems == [] and 'ERROR' not in text and 'Traceback' not in text, text[-4000:]

    def close(self):
        if self.client:
            self.client.close()
        if self.server.poll() is None:
            self.server.kill()
            self.server.wait(timeout=10)


@pytest.fixture
def app(tmp_path):
    app = App(tmp_path)
    try:
        app.connect()
        yield app
    finally:
        app.close()


def test_the_app_stays_reachable_after_connections_dropped_at_once(app):
    for _ in range(100):
        with app.dropped():
            pass
    app.check_healthy()


def test_a_connection_dropped_in_use_leaves_no_problem_and_a_quick_quit(app):
    for turn in range(60):
        with app.dropped() as connection:
            # One whole answer first, so the app has accepted the connection.
            connection.sendall(app.request)
            assert connection.recv(65536)
            if turn % 3:
                connection.sendall(app.request * (1 if turn % 3 == 1 else 50))
    app.check_healthy()
    began = time.monotonic()
    app.client.request('POST', '/api/v1/shutdown', json={})
    app.server.wait(timeout=90)
    took = time.monotonic() - began
    assert took < 20, f'The app took {took:.0f} seconds to quit'
