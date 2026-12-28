"""A browser that drops its connection leaves no error in the app and does not hold up a quit.

On Windows, asyncio's default event loop failed while it closed such a connection. The app showed the error as
"Needs attention", and a quit waited out the server's whole shutdown limit of a minute (issue 960).
"""
import os
import socket
import struct
import subprocess
import sys
import time
from urllib.parse import urlsplit

from pokesim.app import cli


def drop(address, request, wait):
    """Send ``request`` and end the connection with a reset, as a browser that goes away does."""
    with socket.create_connection(address, timeout=10) as connection:
        connection.sendall(request)
        time.sleep(wait)
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('hh' if os.name == 'nt' else 'ii', 1, 0))


def test_dropped_connections_show_no_problem_and_a_quit_stays_quick(tmp_path):
    root, log = tmp_path / 'library', tmp_path / 'app.log'
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('POKESIM_', 'AUTH', 'OIDC_')) and key not in {'HOST', 'PORT', 'PUBLIC_URL'}}
    with log.open('w', encoding='utf-8') as stream:
        server = subprocess.Popen([sys.executable, '-m', 'pokesim', 'serve', '--data-dir', str(root), '--host', '127.0.0.1',
                                   '--port', '0'], env=env, stdout=stream, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 60
        while not (root / 'cli.token').exists():
            assert server.poll() is None and time.monotonic() < deadline, log.read_text(encoding='utf-8')
            time.sleep(0.1)
        app = cli.RunningApplication(root)
        try:
            url = urlsplit(str(app.client.base_url))
            whole = f'GET /health/live HTTP/1.1\r\nHost: {url.netloc}\r\n\r\n'.encode()
            for wait in (0, 0.001, 0.02) * 10:
                # While the app reads the request, writes the answer or waits for the next request.
                drop((url.hostname, url.port), whole, wait)
                drop((url.hostname, url.port), whole * 20, wait)
                drop((url.hostname, url.port), whole[:20], wait)
            time.sleep(1)
            assert app.request('GET', '/api/v1/watchdog')['problems'] == []
            began = time.monotonic()
            app.request('POST', '/api/v1/shutdown', json={})
        finally:
            app.close()
        server.wait(timeout=90)
        took = time.monotonic() - began
    finally:
        if server.poll() is None:
            server.kill()
            server.wait(timeout=10)
    text = log.read_text(encoding='utf-8')
    assert 'ERROR' not in text and 'Traceback' not in text, text[-3000:]
    assert took < 20, f'The app took {took:.0f} seconds to quit'
