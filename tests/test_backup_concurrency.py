from contextlib import closing
from pathlib import Path
import sqlite3
import threading
import time
import zipfile

import pytest

from pokesim.app.backup import create_backup
from pokesim.app.manager import Manager
from pokesim.app.registry import identifier
from test_managed_supervisor import FakeChild


def test_queued_start_waits_until_backup_finishes_copying(tmp_path, monkeypatch):
    import pokesim.app.backup as backup
    copying = threading.Event()
    release_copy = threading.Event()
    starting = threading.Event()
    started = threading.Event()
    errors = []

    class ObservedChild(FakeChild):
        def start(self):
            super().start()
            started.set()

    manager = Manager(tmp_path, child_factory=ObservedChild)
    manager.registry.add_rom('rom', 'sha1', 'red')
    row = manager.registry.create('Red', 'rom', {'starter': 'random'}, identifier())
    manager.registry.request_lifecycle(row['id'], 'start', identifier())
    monkeypatch.setattr(manager.assets, 'rom_path', lambda rid: tmp_path / 'fixture.gb')
    monkeypatch.setattr(manager.assets, 'prepare', lambda report: tmp_path)
    monkeypatch.setattr(manager.assets, 'install_portraits', lambda raw: 0)
    (tmp_path / 'fixture.gb').write_bytes(b'fake')
    original_copy = backup.shutil.copytree

    def copytree(source, destination, *args, **kwargs):
        if source.name == 'adventures':
            copying.set()
            assert release_copy.wait(5)
        return original_copy(source, destination, *args, **kwargs)

    monkeypatch.setattr(backup.shutil, 'copytree', copytree)

    def run_backup():
        try:
            create_backup(manager)
        except BaseException as error:
            errors.append(error)

    def run_start():
        starting.set()
        try:
            manager.supervisor.start(row['id'])
        except BaseException as error:
            errors.append(error)

    saving = threading.Thread(target=run_backup)
    spawning = threading.Thread(target=run_start)
    try:
        saving.start()
        assert copying.wait(5)
        spawning.start()
        assert starting.wait(5)
        assert not started.wait(0.2)
        release_copy.set()
        saving.join(5)
        spawning.join(5)
        assert not saving.is_alive() and not spawning.is_alive()
        assert not errors
        assert started.is_set()
    finally:
        release_copy.set()
        saving.join(5)
        if spawning.ident is not None:
            spawning.join(5)
        manager.close()


def test_a_stopped_view_asked_for_during_a_backup_never_wedges_it(tmp_path, monkeypatch):
    """A page asks for the stopped view of an adventure a backup has just stopped.

    The backup holds the registry's lock until it has started the worker again, which takes the
    adventure's lock. A view that took the adventure's lock and then waited for the registry left the
    two waiting on each other, and every start, stop, backup and monitor pass waited behind them.
    The view reads the registry without its lock, so it answers while the backup still copies.
    """
    import pokesim.app.backup as backup
    from pokesim.app.errors import Refused
    copying = threading.Event()
    viewed = threading.Event()
    outcomes = {}

    class QuietChild(FakeChild):
        def request(self, method, path, body=None, **kwargs):
            return {}

    manager = Manager(tmp_path, child_factory=QuietChild)
    manager.registry.add_rom('rom', 'sha1', 'red')
    aid = manager.registry.create('Red', 'rom', {'starter': 'random'}, identifier())['id']
    manager.registry.request_lifecycle(aid, 'start', identifier())
    monkeypatch.setattr(manager.assets, 'rom_path', lambda rid: tmp_path / 'fixture.gb')
    monkeypatch.setattr(manager.assets, 'prepare', lambda report: tmp_path)
    monkeypatch.setattr(manager.assets, 'install_portraits', lambda raw: 0)
    (tmp_path / 'fixture.gb').write_bytes(b'fake')
    original_copy = backup.shutil.copytree

    def copytree(source, destination, *args, **kwargs):
        if source.name == 'adventures':
            copying.set()
            # The copy goes on only once the view has answered, so a view that waited for the backup fails here.
            assert viewed.wait(5)
        return original_copy(source, destination, *args, **kwargs)

    monkeypatch.setattr(backup.shutil, 'copytree', copytree)

    def run(name, call):
        try:
            outcomes[name] = call()
        except BaseException as error:
            outcomes[name] = error
        if name == 'view':
            viewed.set()

    saving = threading.Thread(target=run, args=('backup', lambda: create_backup(manager)), daemon=True)
    viewing = threading.Thread(target=run, args=('view', lambda: manager.supervisor.viewer(aid)),
                               name='view-request', daemon=True)
    try:
        manager.supervisor.start(aid)
        saving.start()
        assert copying.wait(5)
        # The backup has stopped the worker, so the page finds the adventure stopped and asks for its view.
        viewing.start()
        saving.join(5)
        viewing.join(5)
        assert not saving.is_alive() and not viewing.is_alive(), 'the backup and the view wait on each other'
        assert isinstance(outcomes['backup'], dict), outcomes['backup']
        # The adventure was stopped when the view answered, and this one has no save to show.
        assert isinstance(outcomes['view'], Refused) and 'no save' in str(outcomes['view']), outcomes['view']
        assert manager.registry.adventure(aid)['state'] == 'running'
    finally:
        # A wedged pair keeps the registry's lock for good, and closing the registry would wait for it.
        if not saving.is_alive() and not viewing.is_alive():
            manager.close()


def test_an_archive_asked_for_during_a_backup_waits_and_neither_blocks_the_other(tmp_path, monkeypatch):
    """The backup holds the registry's lock until it has started the worker again, which takes the
    adventure's lock. An archive that took the adventure's lock and then waited for the registry left
    the two waiting on each other."""
    import pokesim.app.backup as backup
    from pokesim.app.deletion import write_archived
    from pokesim.app.errors import Conflict
    outcomes = {}

    class QuietChild(FakeChild):
        def request(self, method, path, body=None, **kwargs):
            return {}

    manager = Manager(tmp_path, child_factory=QuietChild)
    manager.registry.add_rom('rom', 'sha1', 'red')
    aid = manager.registry.create('Red', 'rom', {'starter': 'random'}, identifier())['id']
    manager.registry.request_lifecycle(aid, 'start', identifier())
    monkeypatch.setattr(manager.assets, 'rom_path', lambda rid: tmp_path / 'fixture.gb')
    monkeypatch.setattr(manager.assets, 'prepare', lambda report: tmp_path)
    monkeypatch.setattr(manager.assets, 'install_portraits', lambda raw: 0)
    (tmp_path / 'fixture.gb').write_bytes(b'fake')

    def run(name, call):
        try:
            outcomes[name] = call()
        except BaseException as error:
            outcomes[name] = error

    values = {'archived': True, 'desired_state': 'stopped'}
    archiving = threading.Thread(target=run, daemon=True, args=(
        'archive', lambda: write_archived(manager, aid, lambda: manager.registry.update(aid, **values), 'Stop it first')))
    saving = threading.Thread(target=run, args=('backup', lambda: create_backup(manager)), daemon=True)
    original_copy = backup.shutil.copytree

    def copytree(source, destination, *args, **kwargs):
        if source.name == 'adventures':
            # The worker is stopped here, so the archive gets as far as the locks let it.
            archiving.start()
            archiving.join(0.5)
            outcomes['waited'] = archiving.is_alive()
        return original_copy(source, destination, *args, **kwargs)

    monkeypatch.setattr(backup.shutil, 'copytree', copytree)
    try:
        manager.supervisor.start(aid)
        saving.start()
        saving.join(10)
        archiving.join(10)
        assert not saving.is_alive() and not archiving.is_alive(), 'the backup and the archive wait on each other'
        assert outcomes['waited'], 'the archive did not wait for the backup'
        assert isinstance(outcomes['backup'], dict), outcomes['backup']
        # The backup started the game again, so the archive that waited for it is refused.
        assert isinstance(outcomes['archive'], Conflict), outcomes['archive']
        assert str(outcomes['archive']) == 'Stop it first'
        row = manager.registry.adventure(aid)
        assert row['state'] == 'running' and not row['archived']
    finally:
        if not saving.is_alive() and not archiving.is_alive():
            manager.close()


@pytest.mark.parametrize('opened', ['before the walk', 'during the walk'])
def test_a_stopped_view_open_during_the_copy_leaves_a_backup_that_restores(tmp_path, monkeypatch, opened):
    """A page asks for the stopped view, again and again, of an adventure the backup stopped.

    The view opens the adventure's database read-only, and in WAL that adds the -wal and -shm files
    beside it while the copy walks the folder. The archive must still restore to a database that
    passes its integrity check with the same rows. A request that lands while the backup starts the
    worker again never leaves a view open beside it, and never keeps the worker from starting.
    """
    import pokesim.app.backup as backup
    from pokesim.app.backup import restore_backup
    from pokesim.app.supervisor import AdventureRunning
    from pokesim.store import Store
    go, view_open, finished = threading.Event(), threading.Event(), threading.Event()
    views, workers, answers, outcomes = [], [], [], {}

    class Child(FakeChild):
        """A worker, or a view that holds the adventure's database open read-only as the real one does."""
        def __init__(self, bootstrap):
            super().__init__(bootstrap)
            self.store = None
            (views if bootstrap.get('frozen') else workers).append(self)

        def start(self):
            super().start()
            if self.bootstrap.get('frozen'):
                self.store = Store(tmp_path / 'adventures' / self.bootstrap['adventure_id'], read_only=True)
                view_open.set()

        def stop(self, timeout=None):
            super().stop(timeout)
            if self.store is not None:
                self.store.close()
                self.store = None

        def request(self, method, path, body=None, **kwargs):
            return {}

    manager = Manager(tmp_path, child_factory=Child)
    manager.registry.add_rom('rom', 'sha1', 'red')
    aid = manager.registry.create('Red', 'rom', {'starter': 'random'}, identifier())['id']
    folder = tmp_path / 'adventures' / aid
    store = Store(folder)
    for number in range(50):
        store.set(f'row {number}', number)
    store.close()
    (folder / 'states').mkdir(exist_ok=True)
    (folder / 'states' / 'auto-1.state').write_bytes(b'save')
    database = folder / 'pokesim.sqlite'
    assert not database.with_name('pokesim.sqlite-wal').exists()
    with closing(sqlite3.connect(database)) as db:
        tables = [name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        counts = {name: db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in tables}
    manager.registry.request_lifecycle(aid, 'start', identifier())
    monkeypatch.setattr(manager.assets, 'rom_path', lambda rid: tmp_path / 'fixture.gb')
    monkeypatch.setattr(manager.assets, 'prepare', lambda report: tmp_path)
    monkeypatch.setattr(manager.assets, 'install_portraits', lambda raw: 0)
    (tmp_path / 'fixture.gb').write_bytes(b'fake')
    original_copy = backup.shutil.copytree

    def copytree(source, destination, *args, **kwargs):
        # With its own copy function, copytree goes down the folders by path, not by folder entry.
        if Path(source).name != 'adventures':
            return original_copy(source, destination, *args, **kwargs)
        if opened == 'before the walk':
            go.set()
            assert view_open.wait(5)
            return original_copy(source, destination, *args, **kwargs)
        first = []

        def copy(source_file, target, **options):
            # Every folder above this file is listed already, so the files the view adds come too late for it.
            if not first:
                first.append(source_file)
                go.set()
                assert view_open.wait(5)
            return backup.shutil.copy2(source_file, target, **options)
        return original_copy(source, destination, *args, copy_function=copy, **kwargs)

    monkeypatch.setattr(backup.shutil, 'copytree', copytree)

    def ask():
        go.wait(5)
        while not finished.is_set():
            try:
                manager.supervisor.viewer(aid)
                answers.append('view')
            except AdventureRunning:
                answers.append('running')
            except BaseException as error:
                answers.append(error)
            time.sleep(0.001)

    def save():
        try:
            outcomes['backup'] = create_backup(manager)
        except BaseException as error:
            outcomes['backup'] = error

    asking = threading.Thread(target=ask, daemon=True)
    saving = threading.Thread(target=save, daemon=True)
    try:
        manager.supervisor.start(aid)
        asking.start()
        saving.start()
        saving.join(10)
        assert not saving.is_alive(), 'the backup waits on the page'
        # A few more requests land on the worker the backup started again.
        deadline = time.monotonic() + 5
        while answers[-1:] != ['running'] and time.monotonic() < deadline:
            time.sleep(0.01)
        finished.set()
        asking.join(5)
        assert isinstance(outcomes['backup'], dict), outcomes['backup']
        assert views and set(answers) == {'view', 'running'}, answers
        # The worker runs, and every view that opened was closed before it started.
        assert len(workers) == 2 and manager.supervisor.children.get(aid) is workers[-1]
        assert workers[-1].starts == 1 and manager.registry.adventure(aid)['state'] == 'running'
        assert aid not in manager.supervisor.viewers and all(view.stops and view.store is None for view in views)
        with zipfile.ZipFile(outcomes['backup']['path']) as archive:
            names = set(archive.namelist())
        sidecars = {f'adventures/{aid}/pokesim.sqlite-wal', f'adventures/{aid}/pokesim.sqlite-shm'}
        assert sidecars <= names if opened == 'before the walk' else not sidecars & names
        restored = restore_backup(outcomes['backup']['path'], tmp_path / 'restored')
        with closing(sqlite3.connect(restored / 'adventures' / aid / 'pokesim.sqlite')) as db:
            assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
            assert {name: db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in tables} == counts
    finally:
        finished.set()
        if not saving.is_alive():
            manager.close()


@pytest.mark.parametrize('auth,state,expected', [
    ('none', {'paused': True, 'manual_mode': False}, 'pause'),
    ('none', {'paused': True, 'manual_mode': True}, 'take_control'),
    ('none', {'paused': False, 'manual_mode': False}, None),
    ('accounts', {'paused': True, 'manual_mode': False}, 'pause'),
    # With accounts a backup ends playing by hand, so the autopilot plays again afterwards.
    ('accounts', {'paused': True, 'manual_mode': True}, None),
    ('accounts', {'paused': False, 'manual_mode': False}, None),
])
def test_backup_restores_previous_playback_mode(tmp_path, monkeypatch, auth, state, expected):
    controls = []

    class PlaybackChild(FakeChild):
        def request(self, method, path, body=None, **kwargs):
            if path == '/api/summary':
                return state
            if path == '/api/control':
                controls.append(body['action'])
            return {}

    manager = Manager(tmp_path, child_factory=PlaybackChild, auth=auth)
    manager.registry.add_rom('rom', 'sha1', 'red')
    row = manager.registry.create('Red', 'rom', {'starter': 'random'}, identifier())
    manager.registry.request_lifecycle(row['id'], 'start', identifier())
    monkeypatch.setattr(manager.assets, 'rom_path', lambda rid: tmp_path / 'fixture.gb')
    monkeypatch.setattr(manager.assets, 'prepare', lambda report: tmp_path)
    monkeypatch.setattr(manager.assets, 'install_portraits', lambda raw: 0)
    (tmp_path / 'fixture.gb').write_bytes(b'fake')
    try:
        manager.supervisor.start(row['id'])
        original = manager.supervisor.child(row['id'])
        result = create_backup(manager)
        assert result['id']
        assert original.stops == 1
        assert manager.supervisor.child(row['id']) is not original
        assert controls == ([expected] if expected else [])
        assert manager.registry.adventure(row['id'])['desired_state'] == 'running'
    finally:
        manager.close()


def test_a_backup_stays_suspended_until_its_workers_are_back(tmp_path, monkeypatch):
    """No lease or trade may land on a worker that is still starting after a backup."""
    seen = []

    class QuietChild(FakeChild):
        def request(self, method, path, body=None, **kwargs):
            return {}
    manager = Manager(tmp_path, child_factory=QuietChild)
    manager.registry.add_rom('rom', 'sha1', 'red')
    row = manager.registry.create('Red', 'rom', {'starter': 'random'}, identifier())
    manager.registry.request_lifecycle(row['id'], 'start', identifier())
    monkeypatch.setattr(manager.assets, 'rom_path', lambda rid: tmp_path / 'fixture.gb')
    monkeypatch.setattr(manager.assets, 'prepare', lambda report: tmp_path)
    monkeypatch.setattr(manager.assets, 'install_portraits', lambda raw: 0)
    (tmp_path / 'fixture.gb').write_bytes(b'fake')
    try:
        manager.supervisor.start(row['id'])
        start = manager.supervisor.start

        def watched(aid, *args, **kwargs):
            seen.append(manager.suspended)
            return start(aid, *args, **kwargs)
        monkeypatch.setattr(manager.supervisor, 'start', watched)
        create_backup(manager)
        assert seen == [True] and manager.suspended is False
    finally:
        manager.close()


def test_backup_and_import_stage_inside_the_library_not_tmp(tmp_path, monkeypatch):
    """The container mounts /tmp as a 256 MB tmpfs, so staging a library there fails in RAM.

    Every backup and import copies the whole library before it writes anything, which is
    far larger than 256 MB on any adventure that has been running for a while.
    """
    import tempfile

    from pokesim.app import backup as backup_module
    from pokesim.app import migration as migration_module

    manager = Manager(tmp_path, child_factory=FakeChild)
    staged = []
    original = tempfile.TemporaryDirectory

    def record(*args, **kwargs):
        staged.append(kwargs.get('dir'))
        return original(*args, **kwargs)

    monkeypatch.setattr(backup_module.tempfile, 'TemporaryDirectory', record)
    monkeypatch.setattr(migration_module.tempfile, 'TemporaryDirectory', record)
    create_backup(manager)
    assert staged, 'create_backup did not stage anything'
    for directory in staged:
        assert directory is not None, 'staging fell back to /tmp'
        assert tmp_path in Path(directory).resolve().parents or Path(directory).resolve() == tmp_path

    with pytest.raises(Exception):
        migration_module.import_archive(manager, tmp_path / 'missing.zip')
    assert all(entry is not None for entry in staged)


def test_a_shutdown_during_a_backup_waits_for_it_instead_of_wedging(tmp_path, monkeypatch):
    """A shutdown lands while a backup is stopping the workers.

    The backup holds the registry's lock and stops each worker under its adventure's lock. A
    shutdown stop that took the next adventure's lock and then waited for the registry left the two
    waiting on each other, so neither the backup nor the shutdown ever finished.
    """
    stopping = threading.Event()
    release_stop = threading.Event()
    asking = threading.Event()
    outcomes = {}

    class SlowChild(FakeChild):
        blocked = []

        def request(self, method, path, body=None, **kwargs):
            return {}

        def stop(self, timeout=None):
            # The first worker the backup stops takes its time.
            if not SlowChild.blocked:
                SlowChild.blocked.append(self)
                stopping.set()
                assert release_stop.wait(10)
            super().stop(timeout)

    manager = Manager(tmp_path, child_factory=SlowChild)
    manager.registry.add_rom('rom', 'sha1', 'red')
    ids = []
    for name in ('Red', 'Blue'):
        aid = manager.registry.create(name, 'rom', {'starter': 'random'}, identifier())['id']
        manager.registry.request_lifecycle(aid, 'start', identifier())
        ids.append(aid)
    monkeypatch.setattr(manager.assets, 'rom_path', lambda rid: tmp_path / 'fixture.gb')
    monkeypatch.setattr(manager.assets, 'prepare', lambda report: tmp_path)
    monkeypatch.setattr(manager.assets, 'install_portraits', lambda raw: 0)
    (tmp_path / 'fixture.gb').write_bytes(b'fake')
    read = manager.registry.adventure

    def adventure(key):
        if key == ids[1] and threading.current_thread().name != 'backup':
            asking.set()
        return read(key)

    def run(name, call):
        try:
            outcomes[name] = call()
        except BaseException as error:
            outcomes[name] = error

    saving = threading.Thread(target=run, args=('backup', lambda: create_backup(manager)), name='backup',
                              daemon=True)
    closing = threading.Thread(target=run, args=('close', manager.supervisor.close), name='closing', daemon=True)
    try:
        for aid in ids:
            manager.supervisor.start(aid)
        monkeypatch.setattr(manager.registry, 'adventure', adventure)
        saving.start()
        assert stopping.wait(5)
        closing.start()
        # Give the shutdown's stop of the second adventure the time to reach the registry.
        asking.wait(2)
        release_stop.set()
        saving.join(5)
        closing.join(5)
        assert not saving.is_alive() and not closing.is_alive(), 'the backup and the shutdown wait on each other'
        assert isinstance(outcomes['backup'], dict), outcomes['backup']
        assert outcomes['close'] == [], outcomes['close']
        assert all(not manager.supervisor.children.get(aid) for aid in ids)
    finally:
        release_stop.set()
        # A wedged pair keeps the registry's lock for good, and closing the registry would wait for it.
        if not saving.is_alive() and not closing.is_alive():
            manager.close()


def test_the_startup_sweep_clears_cut_off_copies_and_never_blocks_a_start(tmp_path):
    backups = tmp_path / 'backups'
    stuck = backups / '.pokesim-backup-cut' / 'adventures'
    for folder in (stuck, tmp_path / '.pokesim-verify-cut', tmp_path / '.pokesim-import-cut', tmp_path / 'linked'):
        folder.mkdir(parents=True)
        (folder / 'save').write_bytes(b'x')
    for path in (backups / 'cut.pending', backups / 'kept.zip', backups / 'notes.txt', tmp_path / 'notes.txt'):
        path.write_bytes(b'x')
    # A link with a swept name goes, and the folder it points to keeps its files.
    (tmp_path / '.pokesim-import-link').symlink_to(tmp_path / 'linked', target_is_directory=True)
    # A folder the sweep cannot empty, as a file in a read-only folder is for anyone but root.
    stuck.chmod(0o500)
    try:
        Manager(tmp_path, child_factory=FakeChild).close()
    finally:
        stuck.chmod(0o700)
    assert {path.name for path in backups.iterdir()} - {'.pokesim-backup-cut'} == {'kept.zip', 'notes.txt'}
    assert not list(tmp_path.glob('.pokesim-verify-*')) and not list(tmp_path.glob('.pokesim-import-*'))
    assert (tmp_path / 'notes.txt').exists() and (tmp_path / 'linked' / 'save').exists()


@pytest.mark.parametrize('kind, phase', [('cable_trade', 'preparing'), ('cable_trade', 'recovering'),
                                         ('cable_session', 'in_session')])
def test_a_backup_during_an_exchange_says_what_is_under_way_and_when_to_try_again(tmp_path, kind, phase):
    """Every pending interaction is a Cable Club exchange: a trade, automatic or manual, or a manual
    session. A trade that cannot finish keeps recovering until someone looks, so the message points
    at the trading page as well as saying to wait."""
    from pokesim.app.errors import Conflict

    manager = Manager(tmp_path, child_factory=FakeChild)
    try:
        row = manager.registry.create_transaction(identifier(), {'kind': kind, 'participants': ['one', 'two']})
        manager.registry.update_transaction(row['id'], phase=phase)
        with pytest.raises(Conflict) as refused:
            create_backup(manager)
        assert str(refused.value) == ('A Cable Club trade or session is still under way. Try the backup again '
                                      "when it finishes. Each adventure's trading page shows how it is going.")
        assert manager.suspended is False
    finally:
        manager.close()


def committed_trade(manager):
    """Two adventures and a committed trade between them whose recovery keeps failing, with its files."""
    manager.registry.add_rom('rom', 'sha1', 'red')
    games = [manager.registry.create(name, 'rom', {}, identifier())['id'] for name in ('First Red', 'Second Red')]
    tid = identifier()
    plan = {'kind': 'cable_trade', 'participants': games, 'attempt_id': identifier(), 'plan_digest': 'plan'}
    manager.registry.create_transaction(tid, plan)
    result = {'participants': {aid: {'adventure_id': aid, 'checkpoint_sha256': 'new-' + aid} for aid in games}}
    manager.registry.update_transaction(tid, decision='COMMIT', phase='recovering', result=result,
                                        error='Adventure worker is not running')
    attempt = manager.root / 'interactions' / tid / 'attempts' / plan['attempt_id']
    attempt.mkdir(parents=True)
    (attempt / 'plan.json').write_text('{"left": "kept"}', encoding='utf-8')
    return tid


def test_a_backup_goes_ahead_while_a_committed_trade_waits_to_finish(tmp_path):
    """A committed trade that cannot finish keeps recovering until someone looks, and it refused every
    backup meanwhile. The archive keeps its row and files, so a restored library finishes it too."""
    manager = Manager(tmp_path, child_factory=FakeChild)
    try:
        tid = committed_trade(manager)
        made = create_backup(manager)
        assert manager.suspended is False and not manager.coordinator.execution.locked()
        with zipfile.ZipFile(made['path']) as archive:
            assert any(name.startswith(f'interactions/{tid}/') for name in archive.namelist())
        assert manager.registry.transaction(tid)['phase'] == 'recovering'
    finally:
        manager.close()


def test_a_restored_backup_finishes_the_committed_trade_it_kept(tmp_path):
    from pokesim.app.backup import restore_backup
    manager = Manager(tmp_path / 'library', child_factory=FakeChild)
    try:
        tid = committed_trade(manager)
        before = manager.registry.transaction(tid)
        made = create_backup(manager)
    finally:
        manager.close()
    restored = restore_backup(made['path'], tmp_path / 'restored')
    manager = Manager(restored, child_factory=FakeChild)
    try:
        row = manager.registry.transaction(tid)
        assert {key: row[key] for key in ('plan', 'decision', 'phase', 'result', 'error')} == {
            key: before[key] for key in ('plan', 'decision', 'phase', 'result', 'error')}
        attempt = restored / 'interactions' / tid / 'attempts' / row['plan']['attempt_id']
        assert (attempt / 'plan.json').read_text(encoding='utf-8') == '{"left": "kept"}'
        # Both sides answer now, so recovery applies and releases the trade on each.
        told = []

        def answer(aid, operation, data=None, recovery=False):
            told.append((operation, aid))
            return {'apply': {'phase': 'applied', 'decision': 'COMMIT'}, 'release': {'phase': 'released'}}[operation]
        manager.coordinator._request = answer
        assert manager.coordinator.recover_one(tid)['phase'] == 'completed'
        games = row['plan']['participants']
        assert told == [('apply', aid) for aid in games] + [('release', aid) for aid in games]
    finally:
        manager.close()


def test_a_committed_trade_that_waits_still_holds_trades_cancel_and_a_running_recovery(tmp_path):
    from pokesim.app.coordinator import Waiting
    from pokesim.app.errors import Conflict
    manager = Manager(tmp_path, child_factory=FakeChild)
    try:
        tid = committed_trade(manager)
        create_backup(manager)
        left, right = manager.registry.transaction(tid)['plan']['participants']
        selection = {'left_id': left, 'right_id': right, 'left_key': '0', 'right_key': '1'}
        with pytest.raises(Waiting, match='Resolve the current Cable Club exchange'):
            manager.coordinator._admit(identifier(), selection)
        with pytest.raises(Conflict, match='committed and must finish recovery'):
            manager.coordinator.cancel(tid)
        # A recovery that is running now is under way, so the backup waits for it.
        with manager.coordinator.execution:
            with pytest.raises(Conflict, match='still under way'):
                create_backup(manager)
        assert manager.suspended is False and manager.registry.transaction(tid)['phase'] == 'recovering'
    finally:
        manager.close()
