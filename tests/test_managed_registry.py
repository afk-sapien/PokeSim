from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import zipfile

import pytest

from pokesim.app.registry import Registry, identifier
from pokesim.app.backup import extract_archive, restore_backup


def registry(tmp_path):
    result = Registry(tmp_path)
    result.add_rom('digest', 'sha1', 'red')
    return result


def test_create_is_durable_idempotent_and_rejects_changed_request(tmp_path):
    store = registry(tmp_path)
    request = identifier()
    first = store.create('Red one', 'digest', {'starter': 'random'}, request)
    assert store.create('Red one', 'digest', {'starter': 'random'}, request)['id'] == first['id']
    with pytest.raises(ValueError, match='different'):
        store.create('Red two', 'digest', {'starter': 'random'}, request)
    second = store.create('Red one', 'digest', {'starter': 'random'}, identifier())
    assert second['id'] != first['id']
    store.close()
    reopened = Registry(tmp_path)
    assert len(reopened.adventures()) == 2
    assert json.loads((tmp_path / 'adventures' / first['id'] / 'adventure.json').read_text(
        encoding='utf-8'))['campaign_id'] == first['campaign_id']
    reopened.close()


def test_commit_decision_cannot_reverse_after_restart(tmp_path):
    store = registry(tmp_path)
    tid = identifier()
    store.create_transaction(tid, {'participants': ['one', 'two']})
    store.update_transaction(tid, decision='COMMIT', phase='applying', result={'verified': True})
    store.close()
    store = Registry(tmp_path)
    with pytest.raises(ValueError, match='cannot change'):
        store.update_transaction(tid, decision='ABORT')
    assert store.transactions(True)[0]['decision'] == 'COMMIT'
    store.close()


def test_rejects_newer_schema(tmp_path):
    with sqlite3.connect(tmp_path / 'app.sqlite') as db:
        db.execute('PRAGMA user_version=999')
    with pytest.raises(ValueError, match='newer'):
        Registry(tmp_path)


def test_a_copy_that_fails_partway_leaves_nothing_under_the_rollback_name(tmp_path, monkeypatch):
    import time
    # Both starts below fall in the same second.
    moment = time.gmtime()
    monkeypatch.setattr(time, 'gmtime', lambda *args: moment)
    registry = Registry(tmp_path)
    registry.add_rom('kept', 'sha1', 'red')
    registry.db.execute('PRAGMA user_version=1')
    registry.db.close()
    real = sqlite3.connect

    class Full(sqlite3.Connection):
        # The disk fills while the copy is written: some pages land, then SQLITE_FULL.
        def backup(self, target, **options):
            target.execute('CREATE TABLE partial (x)')
            target.commit()
            raise sqlite3.OperationalError('database or disk is full')
    monkeypatch.setattr(sqlite3, 'connect', lambda *args, **options: real(*args, factory=Full, **options))
    with pytest.raises(sqlite3.OperationalError, match='full'):
        Registry(tmp_path)
    assert [path.name for path in tmp_path.iterdir() if path.name.startswith('app.sqlite.')] == []
    # A retry in the same second makes the copy and opens the Library.
    monkeypatch.setattr(sqlite3, 'connect', real)
    Registry(tmp_path).db.close()
    [copy] = [path for path in tmp_path.iterdir() if path.name.startswith('app.sqlite.')]
    assert copy.name.startswith('app.sqlite.pre-schema-2-') and not copy.name.endswith('.partial')
    kept = real(copy)
    assert kept.execute('SELECT id FROM roms').fetchall() == [('kept',)]
    kept.close()


def test_an_upgrade_keeps_the_older_database_to_go_back_to(tmp_path, caplog):
    import logging
    import os
    first = registry(tmp_path)
    first.set_setting('kept', 'from 0.6')
    # A Library from 0.6.x has schema 1.
    first.db.execute('PRAGMA user_version=1')
    first.db.close()
    caplog.set_level(logging.WARNING, logger='pokesim.app.registry')
    Registry(tmp_path).db.close()
    copies = sorted(tmp_path.glob('app.sqlite.pre-schema-2-*'))
    assert len(copies) == 1 and str(copies[0]) in caplog.text
    # Closed, since the copy of a WAL Library is in WAL too, and an open reader keeps its -wal and -shm.
    with closing(sqlite3.connect(copies[0])) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 1
        assert json.loads(db.execute("SELECT value FROM settings WHERE key='kept'").fetchone()[0]) == 'from 0.6'
    if os.name != 'nt':  # Windows has no POSIX permission bits.
        assert copies[0].stat().st_mode & 0o077 == 0
    # Once upgraded, and for a new Library, there is nothing to keep.
    Registry(tmp_path).db.close()
    Registry(tmp_path / 'new').db.close()
    assert sorted(tmp_path.glob('app.sqlite.pre-schema-2-*')) == copies
    assert list((tmp_path / 'new').glob('app.sqlite.pre-*')) == []


@pytest.mark.parametrize('name', ['../escape', '/absolute', 'x/../../escape', 'x\\escape', 'C:escape'])
def test_import_cannot_escape_destination(tmp_path, name):
    archive = tmp_path / 'bad.zip'
    with zipfile.ZipFile(archive, 'w') as output:
        member = zipfile.ZipInfo('placeholder')
        member.filename = name
        output.writestr(member, b'invalid')
    with pytest.raises(ValueError, match='unsafe'):
        extract_archive(archive, tmp_path / 'output')


def test_restore_checks_content_before_publishing(tmp_path):
    archive = tmp_path / 'bad.zip'
    with zipfile.ZipFile(archive, 'w') as output:
        output.writestr('backup.json', json.dumps({'format': 1, 'files': {'app.sqlite': 'wrong'}}))
        output.writestr('app.sqlite', b'not-a-database')
    destination = tmp_path / 'restore'
    with pytest.raises(ValueError, match='verification'):
        restore_backup(archive, destination)
    assert not destination.exists()


@pytest.mark.parametrize('speed', [None, 0, 4])
def test_legacy_global_speed_migrates_once_and_preserves_other_settings(tmp_path, speed):
    store = registry(tmp_path)
    first = store.create('Red', 'digest', {'speed': 8, 'mew_event': True}, identifier())
    second = store.create('Blue', 'digest', {}, identifier())
    store.update(second['id'], archived=True)
    with store.db:
        store.db.execute("DELETE FROM settings WHERE key='per_adventure_speed_v1'")
    if speed is not None:
        store.set_setting('speed', speed)
    store.set_setting('max_running', 1)
    store.close()
    store = Registry(tmp_path)
    expected = 1 if speed is None else speed
    assert store.adventure(first['id'])['settings'] == {'speed': expected, 'mew_event': True}
    assert store.adventure(second['id'])['settings']['speed'] == expected
    assert store.adventure(second['id'])['archived']
    assert store.setting('max_running') is None
    assert store.setting('speed') is None
    manifest = json.loads((tmp_path / 'adventures' / first['id'] / 'adventure.json').read_text(encoding='utf-8'))
    assert manifest['settings']['speed'] == expected
    store.update(first['id'], settings={'speed': 0.5})
    store.close()
    store = Registry(tmp_path)
    assert store.adventure(first['id'])['settings']['speed'] == 0.5
    assert store.create('New', 'digest', {}, identifier())['settings']['speed'] == 1
    store.close()


def test_the_interaction_reads_on_every_pass_walk_an_index_not_the_whole_history(tmp_path):
    # The scheduler reads the newest interactions and the open ones on every pass, and the history
    # only grows, so neither read may scan and sort every finished trade.
    store = registry(tmp_path)
    reads = []
    store.db.set_trace_callback(lambda sql: reads.append(sql) if 'FROM interactions' in sql else None)
    # Under the lock, so the reads go through the write connection the callback watches.
    with store.lock:
        store.transactions()
        store.transactions(unresolved=True)
    store.db.set_trace_callback(None)
    assert len(reads) == 2
    for sql in reads:
        plan = ' | '.join(row[3] for row in store.db.execute('EXPLAIN QUERY PLAN ' + sql))
        assert 'USING INDEX' in plan and 'TEMP B-TREE' not in plan, (sql, plan)
    store.close()


def test_a_read_on_another_thread_answers_while_a_thread_holds_the_lock(tmp_path):
    # A backup holds the lock from start to end, and pages read the registry on every refresh.
    store = registry(tmp_path)
    store.set_setting('probe', 1)
    with store.lock, store.db:
        store.db.execute("UPDATE settings SET value='2' WHERE key='probe'")
        # The thread inside the write reads through it and sees its own write before it commits.
        assert store.setting('probe') == 2
        with ThreadPoolExecutor(1) as pool:
            # Any other thread reads the last commit at once.
            assert pool.submit(store.setting, 'probe').result(timeout=5) == 1
            assert pool.submit(store.has_rom, 'digest').result(timeout=5)
    assert store.setting('probe') == 2
    store.close()


def _open_files(path):
    """How many of this process's open files are the database or its WAL files, where Linux names them."""
    count = 0
    for fd in os.listdir('/proc/self/fd'):
        with suppress(OSError):
            count += os.readlink(f'/proc/self/fd/{fd}').startswith(str(path))
    return count


def test_read_connections_close_when_their_thread_ends_and_when_the_registry_closes(tmp_path):
    store = registry(tmp_path)
    path = tmp_path / 'app.sqlite'
    readers = len(store._readers)
    linux = Path('/proc/self/fd').is_dir()
    files = []
    for _ in range(2):
        for _ in range(30):
            thread = threading.Thread(target=store.adventures)
            thread.start()
            thread.join()
        deadline = time.monotonic() + 5
        while len(store._readers) > readers and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(store._readers) == readers
        files.append(_open_files(path) if linux else 0)
    # SQLite keeps a closed connection's file open while another connection holds a lock on it, and reuses
    # it for the next. So the count stays where the first 30 threads left it.
    assert files[1] == files[0]
    # A thread still alive keeps its reader until the registry closes it, and an open handle would stop
    # Windows from deleting or replacing the file.
    ready, done = threading.Event(), threading.Event()

    def hold():
        store.setting('application_id')
        ready.set()
        done.wait(5)
    holder = threading.Thread(target=hold)
    holder.start()
    assert ready.wait(5)
    assert len(store._readers) == readers + 1
    store.close()
    try:
        if linux:
            assert _open_files(path) == 0
        for name in ('app.sqlite', 'app.sqlite-wal', 'app.sqlite-shm'):
            (tmp_path / name).unlink(missing_ok=True)
        assert not path.exists()
        with pytest.raises(sqlite3.ProgrammingError):
            store.setting('application_id')
    finally:
        done.set()
        holder.join()
