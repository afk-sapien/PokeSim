"""A wrong or damaged upload and a control request of the wrong kind are refused in words, not with a 500."""
import errno
import io
from types import SimpleNamespace
import zipfile

import pytest

from pokesim.app import backup
from pokesim.app.errors import Conflict
from pokesim.app.registry import identifier

from test_accounts import library, people  # noqa: F401  (fixtures)
from test_managed_app import client as opened, login  # noqa: F401  (fixture)


@pytest.fixture
def client(opened):  # noqa: F811
    client, manager = opened
    client.headers.update(login(client, manager))
    return client, manager


def archive(kind=zipfile.ZIP_DEFLATED, **files):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, 'w', kind) as bundle:
        for name, data in files.items():
            bundle.writestr(name, data)
    return bytearray(raw.getvalue())


def damaged(damage, first):
    """A ZIP of two files with one damage. A damage inside a file is in `first`, and every header stays whole."""
    kind = {'broken bzip2': zipfile.ZIP_BZIP2, 'broken lzma': zipfile.ZIP_LZMA,
            'wrong checksum': zipfile.ZIP_STORED}.get(damage, zipfile.ZIP_DEFLATED)
    raw = archive(kind, **{first: b'file' * 200, 'pokesim.sqlite': b'state' * 200})
    entry = raw.index(b'PK\x01\x02')
    if damage == 'not a zip':
        return b'a photo or a game file'
    if damage == 'empty':
        return b''
    if damage == 'cut off':
        return bytes(raw[:-40])
    if damage == 'encrypted':
        raw[6] |= 1
        raw[entry + 8] |= 1
    elif damage == 'unknown method':
        raw[8] = raw[entry + 10] = 77
    else:
        raw[30 + len(first):38 + len(first)] = b'\xff' * 8
    return bytes(raw)


DAMAGES = pytest.mark.parametrize('damage', [
    'not a zip', 'empty', 'cut off', 'encrypted', 'unknown method', 'broken deflate', 'broken bzip2', 'broken lzma',
    'wrong checksum'])


@DAMAGES
def test_an_import_of_a_damaged_archive_is_refused_in_words(client, damage):
    client, manager = client
    response = client.post('/api/v1/imports', content=damaged(damage, 'rom.gb'))
    assert response.status_code == 400
    assert response.json() == {'detail': 'This file is not a complete, valid ZIP. Choose an undamaged copy.'}
    assert manager.registry.adventures() == [] and not list((manager.root / 'imports').iterdir())


@DAMAGES
def test_an_upload_of_a_damaged_backup_is_refused_in_words(client, damage):
    client, manager = client
    # The check of an upload unpacks only backup.json and app.sqlite.
    response = client.post('/api/v1/backups/upload', content=damaged(damage, 'backup.json'))
    assert response.status_code == 409
    assert response.json() == {'detail': 'Choose a complete, valid PokeSim backup ZIP'}
    assert not list((manager.root / 'backups').iterdir())


def test_an_import_whose_game_data_is_no_database_is_refused_in_words(client):
    client, manager = client
    raw = archive(**{'rom.gb': b'rom', 'pokesim.sqlite': b'not a database, but long enough to look at' * 40})
    response = client.post('/api/v1/imports', content=bytes(raw))
    assert response.status_code == 400
    assert response.json() == {'detail': 'The adventure data in this import cannot be read'}
    assert not manager.suspended


def test_a_full_disk_is_not_called_a_damaged_archive(tmp_path, monkeypatch):
    def full(*args):
        raise OSError(errno.ENOSPC, 'No space left on device')
    source = tmp_path / 'good.zip'
    source.write_bytes(archive(**{'rom.gb': b'rom'}))
    monkeypatch.setattr(backup.shutil, 'copyfileobj', full)
    with pytest.raises(OSError) as refused:
        backup.extract_archive(source, tmp_path / 'out')
    assert refused.value.errno == errno.ENOSPC and not isinstance(refused.value, Conflict)


NOT_TEXT = pytest.mark.parametrize('action', [['press'], {'press': 1}, 5, True])


@NOT_TEXT
@pytest.mark.parametrize('path', ['api/control', 'api/lease'])
def test_an_action_that_is_no_text_is_refused_with_accounts(library, people, action, path):  # noqa: F811
    response = library.login('alice').post(f'/games/{people.red}/{path}', json={'action': action})
    assert response.status_code == 400 and response.json() == {'detail': 'Send the action as text'}
    assert library.forwarded == []


@NOT_TEXT
def test_an_action_that_is_no_text_is_refused_without_accounts(client, monkeypatch, action):
    client, manager = client
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    aid = manager.registry.create('Red', 'fixture-rom', {}, identifier())['id']
    manager.registry.transition(aid, 'running', 'test setup')
    monkeypatch.setattr(manager.supervisor, 'child', lambda aid: SimpleNamespace(url='http://127.0.0.1:1', token='t'))
    response = client.post(f'/games/{aid}/api/control', json={'action': action})
    assert response.status_code == 400 and response.json() == {'detail': 'Send the action as text'}
