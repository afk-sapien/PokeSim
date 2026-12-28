"""The install smoke reads a server error on a fresh install as one line, at once."""
import argparse
import sys
import textwrap

import pytest

from tools import check_install

# A launcher that writes manager.json like the real one, answers one request with a 500, logs the traceback and
# exits. A plain TCPServer, since HTTPServer looks up the host's name when it starts, which stalls on macOS.
BROKEN = textwrap.dedent('''
    import json, socketserver, sys, traceback
    from http.server import BaseHTTPRequestHandler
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
    server = socketserver.TCPServer(('127.0.0.1', 0), Broken)
    url = 'http://127.0.0.1:%d' % server.server_address[1]
    (root / 'manager.json').write_text(json.dumps({'url': url}), encoding='utf-8')
    server.handle_request()
''')


def test_a_server_error_fails_the_smoke_at_once_with_its_exception(tmp_path):
    launcher = tmp_path / 'broken.py'
    launcher.write_text(BROKEN, encoding='utf-8')
    with pytest.raises(RuntimeError) as failure:
        check_install.smoke(argparse.Namespace(launch=[sys.executable, str(launcher)]))
    # Only the branch that fails on the first 500 writes this message, so it also proves no wait.
    assert str(failure.value) == ('Library answered /health/ready with HTTP 500: '
                                  'TypeError: get_logger() takes 1 positional argument but 3 were given')
