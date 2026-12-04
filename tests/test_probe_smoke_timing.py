"""Temporary, removed before merge: times each step of the old and new install smoke fakes on this runner."""
import json
import socket
import subprocess
import sys
import textwrap
import time
import warnings
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

HANDLER = '''
    import json, socketserver, sys, traceback
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from pathlib import Path

    class Broken(BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                raise TypeError('get_logger() takes 1 positional argument but 3 were given')
            except TypeError:
                traceback.print_exc()
                sys.stderr.flush()
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b'Internal Server Error')

        def log_message(self, *args):
            pass

    root = Path(sys.argv[sys.argv.index('--data-dir') + 1])
'''
OLD = textwrap.dedent(HANDLER + '''
    server = HTTPServer(('127.0.0.1', 0), Broken)
    url = 'http://127.0.0.1:%d' % server.server_address[1]
    (root / 'manager.json').write_text(json.dumps({'url': url}), encoding='utf-8')
    server.serve_forever()
''')
NEW = textwrap.dedent(HANDLER + '''
    server = socketserver.TCPServer(('127.0.0.1', 0), Broken)
    url = 'http://127.0.0.1:%d' % server.server_address[1]
    (root / 'manager.json').write_text(json.dumps({'url': url}), encoding='utf-8')
    server.handle_request()
''')


def timed(call):
    start = time.monotonic()
    try:
        call()
        return f'{time.monotonic() - start:.2f} s'
    except Exception as error:
        return f'{time.monotonic() - start:.2f} s ({type(error).__name__})'


def steps(name, text, folder):
    folder.mkdir()
    launcher = folder / 'fake.py'
    launcher.write_text(text, encoding='utf-8')
    with (folder / 'process.log').open('w', encoding='utf-8') as log:
        begin = time.monotonic()
        process = subprocess.Popen([sys.executable, str(launcher), '--no-browser', '--data-dir', str(folder)],
                                   stdout=log, stderr=subprocess.STDOUT)
        try:
            url = None
            while url is None:
                if process.poll() is not None:
                    return f'{name}: exited before it started'
                if time.monotonic() - begin > 90:
                    return f'{name}: not started in 90 s'
                try:
                    url = json.loads((folder / 'manager.json').read_text(encoding='utf-8'))['url']
                except (OSError, ValueError, KeyError):
                    time.sleep(0.05)
            started = time.monotonic()
            code = None
            try:
                build_opener(ProxyHandler({})).open(url + '/health/ready', timeout=60)
            except HTTPError as error:
                code = error.code
            answered = time.monotonic()
            try:
                process.wait(timeout=2)
                own = 'exited by itself'
            except subprocess.TimeoutExpired:
                own = 'still running 2 s later'
            checked = time.monotonic()
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            ended = time.monotonic()
            return (f'{name}: start {started - begin:.2f} s, request {answered - started:.2f} s (HTTP {code}), '
                    f'{own}, terminate to exit {ended - checked:.2f} s')
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def test_probe_smoke_fake_timing(tmp_path):
    lines = [f'getfqdn(127.0.0.1) {timed(lambda: socket.getfqdn("127.0.0.1"))}',
             f'gethostbyaddr(127.0.0.1) {timed(lambda: socket.gethostbyaddr("127.0.0.1"))}']
    for name, text in (('old HTTPServer fake', OLD), ('new TCPServer fake', NEW)):
        try:
            lines.append(steps(name, text, tmp_path / name.replace(' ', '-')))
        except Exception as error:
            lines.append(f'{name}: probe error {type(error).__name__}: {error}')
    warnings.warn(f'{sys.platform} smoke timing probe: ' + ' | '.join(lines), RuntimeWarning)
