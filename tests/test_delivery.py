"""Pages load from cache where they safely can, and the plumbing never stalls a request."""
import os
import re
import shutil
import socket

from fastapi.testclient import TestClient
import pytest

from pokesim.app.access import cache_policy
from pokesim.app.manager import Manager, create_app as manager_app
from pokesim.build_info import build_info
from pokesim.web import pages
from test_web_routes import app as adventure_app


def test_stamped_assets_are_immutable_and_live_data_is_not_cached():
    panel, pc = pages.fingerprint('panel.css'), pages.fingerprint('pc.js')
    assert cache_policy('/static/panel.css', f'v={panel}', 'text/css') == 'public, max-age=31536000, immutable'
    assert cache_policy('/games/a1/static/pc.js', f'v={pc}', 'text/javascript').endswith('immutable')
    # A page from before a push asks for the new bytes by the old stamp, which must not stick for a year.
    assert cache_policy('/static/panel.css', f'v={pc}', 'text/css') == 'no-cache'
    assert cache_policy('/static/../pages.py', 'v=abc', 'text/plain') == 'no-cache'
    assert cache_policy('/static/fonts/pokesim-panel.woff2', 'v=2', 'font/woff2').endswith('immutable')
    assert cache_policy('/games/a1/static/fonts/pokesim-panel.woff2', '', 'font/woff2') == 'public, max-age=604800'
    assert cache_policy('/games/a1/static/panel.css', '', 'text/css') == 'no-cache'
    assert cache_policy('/games/a1/sprites/25.png', '', 'image/png') == 'private, no-cache'
    assert cache_policy('/games/a1/sprites/25.png', 'v=rom-portraits-1', 'image/png') == 'private, no-cache'
    # A stamp of the portraits an adventure shows changes whenever they could.
    assert cache_policy('/games/a1/sprites/25.png', 'v=p0123456789ab', 'image/png') == 'public, max-age=31536000, immutable'
    assert cache_policy('/view/a1/sprites/25.png', 'v=p0123456789ab', 'image/png').endswith('immutable')
    assert cache_policy('/api/v1/item-artwork/images/4.png', 'v=abc', 'image/png') == 'private, max-age=86400'
    assert cache_policy('/api/v1/item-artwork/images/4.png', '', 'image/png') == 'no-store'
    # A placeholder portrait is replaced once the cartridge is read.
    assert cache_policy('/games/a1/sprites/25.png', '', 'image/svg+xml') == 'no-store'
    assert cache_policy('/games/a1/shots/7.png', '', 'image/png') == 'private, no-cache'
    for path in ('/games/a1/api/state', '/games/a1/frame.jpg', '/games/a1/', '/api/v1/adventures', '/'):
        assert cache_policy(path, 'v=1', 'application/json') == 'no-store'


def test_the_stamp_follows_the_file(tmp_path, monkeypatch):
    (tmp_path / 'a.css').write_text('one', encoding='utf-8')
    monkeypatch.setattr(pages, 'STATIC', tmp_path)
    first = pages.stamp('<link href="/static/a.css?v=old"><script src="/static/missing.js"></script>')
    assert '/static/missing.js"' in first
    (tmp_path / 'a.css').write_text('two', encoding='utf-8')
    os.utime(tmp_path / 'a.css', ns=(1, 1))
    second = pages.stamp('<link href="/static/a.css">')
    assert first.split('"')[1] != second.split('"')[1]
    assert second.split('"')[1].startswith('/static/a.css?v=')


@pytest.fixture
def pushed(tmp_path, monkeypatch):
    """The pages folder a host serves this build from, beside the commit its pages came from."""
    folder = tmp_path / 'pages' / ('a' * 40)
    shutil.copytree(pages.PACKAGED, folder / 'static')
    (folder / 'commit').write_text('b' * 40 + '\n', encoding='utf-8')
    monkeypatch.setenv('POKESIM_PAGES_DIR', str(tmp_path / 'pages'))
    monkeypatch.setattr(pages, 'STATIC', pages.static_folder('a' * 40))
    return folder


def replace(path, text):
    """Swap a file as tools/push_static.sh does, by a temporary name and a rename."""
    fresh = path.with_name(path.name + '.pushing')
    fresh.write_text(text, encoding='utf-8')
    fresh.replace(path)


def test_only_a_whole_folder_for_this_build_replaces_the_packaged_pages(pushed, monkeypatch):
    assert pages.static_folder('a' * 40) == pushed / 'static'
    assert pages.pages_revision() == 'b' * 40
    # Pages pushed onto another build never sit on this one.
    assert pages.static_folder('c' * 40) == pages.PACKAGED
    (pushed / 'static' / 'library.html').unlink()
    assert pages.static_folder('a' * 40) == pages.PACKAGED
    monkeypatch.delenv('POKESIM_PAGES_DIR')
    assert pages.static_folder('a' * 40) == pages.PACKAGED
    monkeypatch.setattr(pages, 'STATIC', pages.PACKAGED)
    assert pages.pages_revision() == build_info()['revision']


@pytest.mark.parametrize('where', ['library', 'adventure'])
def test_pushed_files_show_on_the_next_load_with_no_restart(tmp_path, pushed, monkeypatch, where):
    if where == 'library':
        manager = Manager(tmp_path / 'data', 'http://testserver')
        monkeypatch.setattr(manager, 'start', lambda: None)
        application, base, page, asset = manager_app(manager), '', 'library.html', 'library.js'
    else:
        manager = None
        application = adventure_app(tmp_path, base_path='/games/red', adventure_id='red')
        base, page, asset = '/games/red', 'index.html', 'app.js'
    try:
        with TestClient(application) as client:
            def load():
                text = client.get('/').text
                address = re.search(rf'"{base}(/static/{re.escape(asset)}\?v=[0-9a-f]+)"', text)[1]
                return text, address, client.get(address).text

            _, first, _ = load()
            # Only the asset changes. The page that names it keeps its bytes and its time.
            replace(pushed / 'static' / asset, '// pushed script')
            _, second, script = load()
            assert second != first and script == '// pushed script'
            text = (pushed / 'static' / page).read_text(encoding='utf-8')
            replace(pushed / 'static' / page, text.replace('</body>', '<p>pushed page</p></body>'))
            assert '<p>pushed page</p>' in load()[0]
    finally:
        if manager:
            manager.close()


def test_every_page_preloads_the_panel_font():
    # The preload only helps if it names the exact address tokens.css asks for,
    # version included; bump both together when the font changes.
    font = re.search(r'url\("(fonts/pokesim-panel\.woff2[^"]*)"\)', (pages.STATIC / 'tokens.css').read_text(encoding='utf-8'))[1]
    for name in ('index.html', 'pc.html', 'pokedex.html', 'journal.html', 'event.html',
                 'adventure-trading.html', 'library.html'):
        assert f'{font}" as="font"' in (pages.STATIC / name).read_text(encoding='utf-8')


def test_accepted_sockets_inherit_no_delay():
    # The listeners rely on Linux and Windows passing TCP_NODELAY to accepted sockets.
    with socket.socket() as listener:
        listener.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        with socket.create_connection(listener.getsockname()):
            accepted, _ = listener.accept()
            with accepted:
                assert accepted.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
