"""Pinned data downloads retry brief outages, explain failures in words, and heal themselves."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
from types import SimpleNamespace
import threading
from urllib.error import HTTPError, URLError

import pytest

from pokesim import desktop_setup, downloads, prepare_data
from pokesim.app import supervisor as supervisor_module
from pokesim.app.assets import Assets
from pokesim.app.registry import Registry, identifier
from pokesim.app.supervisor import Supervisor
from pokesim.downloads import DataDownloadError, retrying
from tools import release
from test_managed_supervisor import FakeChild

DNS = URLError(OSError(-5, 'No address associated with hostname'))


def test_a_brief_outage_is_retried_with_backoff_and_then_succeeds():
    calls, waits, reports = [], [], []
    def read():
        calls.append(1)
        if len(calls) < 3:
            raise DNS
        return b'ok'
    assert retrying(read, 'Pokémon Silver', reports.append, waits.append) == b'ok'
    assert waits == [2, 5]
    assert len(reports) == 2


def test_a_lasting_outage_ends_in_a_plain_message_after_bounded_attempts():
    calls, waits = [], []
    def read():
        calls.append(1)
        raise DNS
    with pytest.raises(DataDownloadError) as caught:
        retrying(read, 'Pokémon Silver', sleep=waits.append)
    assert str(caught.value) == "Couldn't download the Pokémon Silver game data (no network). Retry."
    assert len(calls) == downloads.ATTEMPTS
    assert waits == [2, 5, 15]


def test_a_missing_archive_is_not_retried_and_names_the_server_answer():
    calls = []
    def read():
        calls.append(1)
        raise HTTPError('https://example.invalid', 404, 'Not Found', {}, None)
    with pytest.raises(DataDownloadError, match='server answered 404'):
        retrying(read, 'Pokémon Gold', sleep=lambda _: pytest.fail('retried'))
    assert len(calls) == 1


def test_gen2_data_download_uses_the_shared_retry(monkeypatch, tmp_path):
    from pokesim.gen2 import data
    def offline(*args, **kwargs):
        raise DNS
    monkeypatch.setattr(data, 'urlopen', offline)
    monkeypatch.setattr(downloads.time, 'sleep', lambda _: None)
    with pytest.raises(DataDownloadError, match='Pokémon Silver game data \\(no network\\)'):
        data.ensure(tmp_path, 'silver')


class Waits:
    """A cancel flag that notes each wait and returns at once. With `cancel` the user cancels in the first one."""
    def __init__(self, cancel=False):
        self.waits, self.cancel = [], cancel

    def is_set(self):
        return self.cancel and bool(self.waits)

    def wait(self, seconds):
        self.waits.append(seconds)


@pytest.fixture
def server(monkeypatch):
    """Gen I setup against a download server that answers with each of `answers` in turn."""
    server = SimpleNamespace(answers=[], calls=0, prepared=[])
    def urlopen(url, **kwargs):
        answer = server.answers[min(server.calls, len(server.answers) - 1)]
        server.calls += 1
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)
    monkeypatch.setattr(desktop_setup, 'urlopen', urlopen)
    monkeypatch.setattr(desktop_setup, 'prepare_archive', lambda raw, destination, variant: server.prepared.append(raw))
    return server


def test_first_setup_finishes_after_a_brief_dns_failure(server, tmp_path):
    server.answers = [DNS, HTTPError('https://example.invalid', 503, 'Unavailable', {}, None), b'archive']
    cancelled = Waits()
    desktop_setup.ensure_game_data(tmp_path, lambda message: None, cancelled)
    assert server.prepared == [b'archive'] and cancelled.waits == [2, 5]


def test_first_setup_tries_again_when_the_server_asks_it_to_slow_down(server, tmp_path):
    server.answers = [HTTPError('https://example.invalid', 429, 'Too Many Requests', {}, None), b'archive']
    cancelled = Waits()
    desktop_setup.ensure_game_data(tmp_path, lambda message: None, cancelled)
    assert server.prepared == [b'archive'] and cancelled.waits == [2]


@pytest.mark.parametrize('code', [403, 404])
def test_first_setup_gives_up_at_once_when_the_server_refuses(server, tmp_path, code):
    server.answers = [HTTPError('https://example.invalid', code, 'Refused', {}, None)]
    with pytest.raises(DataDownloadError, match=f'server answered {code}'):
        desktop_setup.ensure_game_data(tmp_path, lambda message: None, Waits())
    assert server.calls == 1


def test_first_setup_never_downloads_an_archive_with_a_bad_hash_again(monkeypatch, tmp_path):
    downloads = []
    monkeypatch.setattr(desktop_setup, 'urlopen', lambda *args, **kwargs: downloads.append(1) or io.BytesIO(b'wrong'))
    with pytest.raises(ValueError):
        desktop_setup.ensure_game_data(tmp_path, lambda message: None, Waits())
    assert len(downloads) == 1


@pytest.fixture
def cut_short():
    """The URL of a server that closes in the middle of its first body and sends the next ones whole."""
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(1)
            self.send_response(200)
            self.send_header('Content-Length', '100000')
            self.end_headers()
            self.wfile.write(b'x' * (70000 if len(calls) == 1 else 100000))

        def log_message(self, *args):
            pass
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as httpd:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        yield SimpleNamespace(url=f'http://127.0.0.1:{httpd.server_port}/', calls=calls)
        httpd.shutdown()


def test_first_setup_downloads_an_archive_cut_short_again(cut_short, monkeypatch, tmp_path):
    prepared = []
    monkeypatch.setattr(desktop_setup, 'reference', lambda variant: ('pokered', cut_short.url, ''))
    monkeypatch.setattr(desktop_setup, 'prepare_archive', lambda raw, destination, variant: prepared.append(raw))
    desktop_setup.ensure_game_data(tmp_path, lambda message: None, Waits())
    assert [len(raw) for raw in prepared] == [100000] and len(cut_short.calls) == 2


def test_gen2_setup_downloads_an_archive_cut_short_again(cut_short):
    from pokesim.gen2 import data
    assert len(data.download(cut_short.url, 200000, 'silver', sleep=lambda _: None)) == 100000
    assert len(cut_short.calls) == 2


def test_gen2_setup_does_not_download_an_oversized_archive_again(cut_short):
    from pokesim.gen2 import data
    assert len(data.download(cut_short.url, 50000, 'silver', sleep=lambda _: pytest.fail('retried'))) == 50001


def test_a_cancel_during_the_wait_ends_first_setup(server, tmp_path):
    server.answers = [DNS]
    desktop_setup.ensure_game_data(tmp_path, lambda message: None, Waits(cancel=True))
    assert server.calls == 1 and not server.prepared


def test_the_command_line_setup_words_a_lasting_outage(server, monkeypatch, tmp_path):
    server.answers = [DNS]
    monkeypatch.setattr(prepare_data.threading, 'Event', Waits)
    with pytest.raises(SystemExit, match='Cannot prepare game data: .*no network'):
        prepare_data.main(['--download', '--output', str(tmp_path)])
    assert server.calls == downloads.ATTEMPTS


def test_the_library_does_not_repeat_the_setup_retries(server, tmp_path):
    server.answers = [DNS]
    assets = Assets(SimpleNamespace(root=tmp_path))
    assets.cancelled = Waits()
    with pytest.raises(DataDownloadError):
        assets.prepare()
    assert server.calls == downloads.ATTEMPTS


def test_a_release_check_downloads_an_asset_again_after_a_brief_failure(monkeypatch):
    answers = [DNS, io.BytesIO(b'wheel')]
    def urlopen(url, **kwargs):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(release, 'urlopen', urlopen)
    monkeypatch.setattr(downloads.time, 'sleep', lambda _: None)
    assert release.fetch('https://example.invalid/wheel#sha256=0') == b'wheel'


@pytest.fixture
def supervisor(tmp_path):
    registry = Registry(tmp_path)
    registry.add_rom('digest', 'sha1', 'silver')
    rom = tmp_path / 'rom.gbc'
    rom.write_bytes(b'fake')
    state = {'offline': True}
    def prepare(version, report):
        if state['offline']:
            raise DataDownloadError("Couldn't download the Pokémon Silver game data (no network). Retry.")
    assets = SimpleNamespace(rom_path=lambda rid: rom, game_data_dir=tmp_path, prepare_gen2=prepare,
                             install_portraits=lambda raw: 0, cancelled=threading.Event())
    supervisor = Supervisor(registry, assets, 'http://127.0.0.1:8000', FakeChild)
    supervisor.state = state
    yield supervisor
    supervisor.close()
    registry.close()


def start_offline(supervisor):
    row = supervisor.registry.create('Cozy Escape', 'digest', {'starter': 'random'}, identifier())
    supervisor.registry.request_lifecycle(row['id'], 'start', identifier())
    with pytest.raises(DataDownloadError):
        supervisor.start(row['id'])
    return row['id']


def test_a_failed_download_is_retried_automatically_until_the_network_returns(supervisor):
    aid = start_offline(supervisor)
    row = supervisor.registry.adventure(aid)
    assert row['state'] == 'failed' and 'no network' in row['error']
    assert row['summary']['next_retry'] > 0
    supervisor.setup_retries[aid] = (0, 1)
    supervisor.run_setup_retries()
    assert supervisor.registry.adventure(aid)['state'] == 'failed'
    assert supervisor.setup_retries[aid][1] == 2
    supervisor.state['offline'] = False
    supervisor.setup_retries[aid] = (0, 2)
    supervisor.run_setup_retries()
    assert supervisor.registry.adventure(aid)['state'] == 'running'
    assert aid not in supervisor.setup_retries


def test_automatic_retries_are_bounded_and_skipped_for_a_stopped_adventure(supervisor):
    aid = start_offline(supervisor)
    for attempt in range(supervisor_module.SETUP_RETRIES + 1):
        supervisor.setup_retries[aid] = (0, supervisor_module.SETUP_RETRIES)
        supervisor.run_setup_retries()
    assert aid not in supervisor.setup_retries
    assert supervisor.registry.adventure(aid)['state'] == 'failed'
    supervisor.setup_retries[aid] = (0, 1)
    supervisor.registry.update(aid, desired_state='stopped')
    supervisor.run_setup_retries()
    assert aid not in supervisor.setup_retries
