import threading
from unittest.mock import Mock

import pytest

from test_managed_app import client, login
from pokesim.app.deletion import delete_adventure, deleted_if_cut_off, recover_deletions, PREFIX
from pokesim.app.registry import identifier


def adventure(manager, name='Disposable', archived=True):
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    row = manager.registry.create(name, 'fixture-rom', {}, identifier())
    path = manager.root / 'adventures' / row['id']
    (path / 'save.state').write_bytes(b'private save')
    # Only an archived adventure can be deleted, so most of these start in the archive.
    if archived:
        manager.registry.update(row['id'], archived=True)
    return row, path


def test_delete_refuses_an_adventure_that_is_not_archived(client):
    http, manager = client
    row, path = adventure(manager, archived=False)
    with pytest.raises(ValueError, match='Archive'):
        delete_adventure(manager, row['id'], row['name'])
    headers = login(http, manager)
    route = '/api/v1/adventures/' + row['id']
    refused = http.request('DELETE', route, headers=headers, json={'confirmation': row['name']})
    assert refused.status_code == 409
    assert 'Archive' in refused.json()['detail']
    assert path.exists() and not manager.registry.adventure(row['id'])['archived']
    assert http.post(route + '/archive', headers=headers).status_code == 200
    deleted = http.request('DELETE', route, headers=headers, json={'confirmation': row['name']})
    assert deleted.status_code == 200 and deleted.json() == {'deleted': row['id']}
    assert not path.exists()


def test_delete_preserves_other_adventures_roms_backups_and_is_idempotent(client):
    http, manager = client
    row, path = adventure(manager)
    other, other_path = adventure(manager, 'Keep')
    backups = manager.root / 'backups'
    backups.mkdir(exist_ok=True)
    (backups / 'keep.zip').write_bytes(b'backup')
    route = '/api/v1/adventures/' + row['id']
    assert http.request('DELETE', route, json={'confirmation': row['name']}).status_code == 403
    headers = login(http, manager)
    assert http.request('DELETE', route, headers=headers, json={'confirmation': 'wrong'}).status_code == 409
    for _ in range(2):
        response = http.request('DELETE', route, headers=headers, json={'confirmation': row['name']})
        assert response.status_code == 200
        assert response.json() == {'deleted': row['id']}
    assert not path.exists()
    assert other_path.exists() and (backups / 'keep.zip').read_bytes() == b'backup'
    assert manager.registry.roms()[0]['id'] == 'fixture-rom'
    assert [game['id'] for game in manager.registry.adventures()] == [other['id']]


@pytest.mark.parametrize('state,desired', [('running','running'), ('stopping','stopped'), ('failed','running'), ('recovering','stopped')])
def test_delete_rejects_unstopped_adventure(client, state, desired):
    _, manager = client
    row, path = adventure(manager)
    manager.registry.transition(row['id'], state, 'test setup', desired_state=desired)
    with pytest.raises(ValueError, match='stop'):
        delete_adventure(manager, row['id'], row['name'])
    assert path.exists()


def test_delete_rejects_reserved_or_live_worker(client, monkeypatch):
    _, manager = client
    row, path = adventure(manager)
    monkeypatch.setattr(manager.coordinator, 'reserved', lambda aid: True)
    with pytest.raises(ValueError, match='trade'):
        delete_adventure(manager, row['id'], row['name'])
    monkeypatch.setattr(manager.coordinator, 'reserved', lambda aid: False)
    manager.supervisor.children[row['id']] = Mock(process=Mock(poll=lambda: None))
    with pytest.raises(ValueError, match='worker'):
        delete_adventure(manager, row['id'], row['name'])
    manager.supervisor.children.clear()
    assert path.exists()


def test_interrupted_delete_is_archived_and_resumes(client, monkeypatch):
    _, manager = client
    row, path = adventure(manager)
    import pokesim.app.deletion as deletion
    original = deletion.shutil.rmtree
    monkeypatch.setattr(deletion.shutil, 'rmtree', Mock(side_effect=OSError('disk busy')))
    with pytest.raises(OSError):
        delete_adventure(manager, row['id'], row['name'])
    pending = manager.registry.adventure(row['id'])
    assert pending['archived'] and pending['state'] == 'deleting'
    assert not path.exists()
    monkeypatch.setattr(deletion.shutil, 'rmtree', original)
    recover_deletions(manager)
    assert manager.registry.setting(PREFIX + row['id']) == {'complete': True}
    assert not (manager.root / '.deleted-adventures' / row['id']).exists()
    assert manager.registry.adventures() == []


def test_a_late_write_never_brings_back_the_folder_a_deletion_moved(client, monkeypatch):
    """The new folder stood beside the moved one, and every later try to finish the deletion refused both."""
    _, manager = client
    row, path = adventure(manager)
    before = manager.registry.adventure(row['id'])
    with monkeypatch.context() as broken:
        broken.setattr('pokesim.app.deletion.shutil.rmtree', Mock(side_effect=OSError('disk busy')))
        with pytest.raises(OSError):
            delete_adventure(manager, row['id'], row['name'])
    with pytest.raises(ValueError, match='deleted'):
        manager.registry.set_owner(row['id'], identifier())
    assert manager.registry.adventure(row['id'])['owner_id'] == before['owner_id']
    # A change written just before the deletion reaches its manifest only now.
    manager.registry.write_manifest(before)
    assert not path.exists()
    assert delete_adventure(manager, row['id'], row['name']) == {'deleted': row['id']}
    assert manager.registry.adventures() == []


def test_nothing_revives_an_adventure_whose_delete_did_not_finish(client, monkeypatch):
    """A Stop used to turn its state to stopped. A Restore then worked, and the next start of PokeSim
    deleted the restored save."""
    http, manager = client
    row, path = adventure(manager)
    headers = login(http, manager)
    route = '/api/v1/adventures/' + row['id']
    with monkeypatch.context() as broken:
        broken.setattr('pathlib.Path.rename', Mock(side_effect=PermissionError('refused')))
        with pytest.raises(PermissionError):
            delete_adventure(manager, row['id'], row['name'])
    assert (path / 'save.state').exists()
    before = manager.registry.adventure(row['id'])
    for method, url, body in (
            ('POST', '/stop', {'request_id': identifier()}), ('POST', '/start', {'request_id': identifier()}),
            ('POST', '/archive', {}), ('PATCH', '', {'archived': False}), ('PATCH', '', {'name': 'Kept'}),
            ('PATCH', '', {'settings': {'auto_start': True}}), ('PATCH', '/play', {'battle_animations': True})):
        assert http.request(method, route + url, headers=headers, json=body).status_code == 409, (method, url, body)
    # The stop a request queued just before the delete lands after it.
    with pytest.raises(ValueError, match='deleted'):
        manager.supervisor.stop(row['id'])
    with pytest.raises(ValueError, match='deleted'):
        manager.registry.transition(row['id'], 'stopped', 'test')
    assert manager.registry.adventure(row['id']) == before
    assert manager.registry.setting(PREFIX + row['id']) == {'complete': False}
    assert delete_adventure(manager, row['id'], row['name']) == {'deleted': row['id']}
    assert not path.exists() and manager.registry.adventures() == []


def test_an_import_cut_off_and_not_yet_deleted_never_starts(tmp_path, monkeypatch):
    """Its files could not be removed at this start either. It is no game to play, and it must not
    keep the others from starting."""
    from pokesim.app.manager import Manager
    manager = Manager(tmp_path)
    try:
        row, _ = adventure(manager, archived=False)
        manager.registry.update(row['id'], settings={'auto_start': True})
        manager.registry.set_setting(PREFIX + row['id'], {'complete': False})
        monkeypatch.setattr('pathlib.Path.rename', Mock(side_effect=PermissionError('refused')))
        started = Mock()
        monkeypatch.setattr(manager.supervisor, 'start', started)
        monkeypatch.setattr(manager.supervisor, 'run_monitor', lambda: None)
        monkeypatch.setattr(manager.coordinator, 'start_scheduler', lambda: None)
        manager.start()
        started.assert_not_called()
    finally:
        manager.close()


def test_an_import_whose_mark_cannot_be_cleared_is_refused(client):
    """A full disk keeps the mark, so the next start deletes the import. It must not be played until then."""
    _, manager = client
    row, _ = adventure(manager, archived=False)
    manager.registry.db.execute("CREATE TRIGGER full BEFORE DELETE ON settings "
                                "BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    with pytest.raises(Exception, match='disk full'):
        with deleted_if_cut_off(manager, row['id']):
            manager.registry.update(row['id'], name='Imported')
    assert manager.registry.setting(PREFIX + row['id']) == {'complete': False}
    with pytest.raises(ValueError, match='deleted'):
        manager.registry.update(row['id'], name='Kept')
    with pytest.raises(ValueError, match='deleted'):
        manager.registry.request_lifecycle(row['id'], 'start', identifier())


def test_a_restore_during_close_viewer_keeps_the_save_and_the_row(client, monkeypatch):
    _, manager = client
    row, path = adventure(manager)

    # The restore lands after the archive check, while the viewer closes: the write PATCH makes.
    def restore(aid):
        manager.registry.update(aid, archived=False)
    monkeypatch.setattr(manager.supervisor, 'close_viewer', restore)
    with pytest.raises(ValueError, match='Archive'):
        delete_adventure(manager, row['id'], row['name'])
    assert (path / 'save.state').read_bytes() == b'private save'
    kept = manager.registry.adventure(row['id'])
    assert not kept['archived'] and kept['state'] == 'stopped'
    assert manager.registry.setting(PREFIX + row['id']) is None


def test_a_delete_waiting_on_a_restore_sees_it_and_refuses(client, monkeypatch):
    http, manager = client
    row, path = adventure(manager)
    headers = login(http, manager)
    entered, release = threading.Event(), threading.Event()
    real = manager.registry.update

    def held(aid, **values):
        if 'archived' in values:
            entered.set()
            release.wait(5)
        return real(aid, **values)
    monkeypatch.setattr(manager.registry, 'update', held)
    restored = {}
    restore = threading.Thread(target=lambda: restored.update(
        response=http.patch('/api/v1/adventures/' + row['id'], headers=headers, json={'archived': False})))
    restore.start()
    assert entered.wait(5)
    outcome = {}

    def delete():
        try:
            outcome['result'] = delete_adventure(manager, row['id'], row['name'])
        except ValueError as error:
            outcome['error'] = str(error)
    deleting = threading.Thread(target=delete)
    deleting.start()
    deleting.join(0.5)
    release.set()
    restore.join(5)
    deleting.join(5)
    assert restored['response'].status_code == 200
    assert 'Archive' in outcome.get('error', '')
    assert (path / 'save.state').read_bytes() == b'private save'
    assert not manager.registry.adventure(row['id'])['archived']


def test_delete_refuses_symlink(client, tmp_path):
    _, manager = client
    row, path = adventure(manager)
    moved = tmp_path / 'outside'
    path.rename(moved)
    path.symlink_to(moved, target_is_directory=True)
    with pytest.raises(ValueError, match='symbolic'):
        delete_adventure(manager, row['id'], row['name'])
    assert (moved / 'save.state').exists()
