"""The monitor checks workers side by side, and a start downloads data without the admission lock."""
from types import SimpleNamespace
import threading

import pytest

from pokesim.app import supervisor as supervisor_module
from pokesim.app.backup import create_backup
from pokesim.app.manager import Manager
from pokesim.app.registry import Registry, identifier
from pokesim.app.supervisor import Supervisor
from test_managed_supervisor import FakeChild


class Gate:
    """A data download that waits until the test lets it finish."""
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def prepare(self, report, *args):
        self.calls += 1
        if self.calls == 1:
            report('Downloading game data')
            self.entered.set()
            assert self.release.wait(10)
        return None


@pytest.fixture
def gate():
    gate = Gate()
    yield gate
    gate.release.set()


@pytest.fixture
def supervisor(tmp_path, gate):
    registry = Registry(tmp_path)
    registry.add_rom('digest', 'sha1', 'red')
    rom = tmp_path / 'rom.gb'
    rom.write_bytes(b'fake')
    assets = SimpleNamespace(rom_path=lambda rid: rom, game_data_dir=tmp_path,
                             prepare=gate.prepare, install_portraits=lambda raw: 0,
                             cancelled=threading.Event())
    supervisor = Supervisor(registry, assets, 'http://127.0.0.1:8000', FakeChild)
    yield supervisor
    gate.release.set()
    supervisor.close()
    registry.close()


def adventure(registry):
    row = registry.create('Red', 'digest', {'starter': 'random'}, identifier())
    registry.request_lifecycle(row['id'], 'start', identifier())
    return row['id']


def started(supervisor, gate):
    """Start an adventure past its data download."""
    aid = adventure(supervisor.registry)
    gate.calls = max(gate.calls, 1)
    supervisor.start(aid)
    return aid, supervisor.child(aid)


def answering(child):
    """Make the fake worker answer like a live game whose frame count keeps going up."""
    frames = iter(range(100, 100000, 60))

    def request(method, path, data=None, timeout=None):
        if path == '/api/summary':
            frame = next(frames)
            return {'speed': 1, 'frame': frame, 'performance': {'frames': frame},
                    'game': {'map_name': 'Pallet Town', 'playtime': frame // 60}, 'manual_mode': child.manual,
                    'play_clock': {'seconds': child.played + frame // 60, 'lower_bound': True},
                    **({'collection': child.figures} if child.figures else {})}
        return {'ok': True}

    child.manual, child.played, child.figures = False, 7200, None
    child.request = request
    child.pace = SimpleNamespace(observe=lambda value: None)


def in_thread(target, *args):
    outcome = {}

    def run():
        try:
            outcome['result'] = target(*args)
        except BaseException as error:
            outcome['error'] = error
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


def test_a_stuck_check_does_not_hold_up_another_workers_check(supervisor, gate):
    (stuck_id, stuck), (live_id, live) = started(supervisor, gate), started(supervisor, gate)
    answering(live)
    hung, asked = threading.Event(), []

    def hangs(method, path, data=None, timeout=None):
        asked.append(path)
        # Only this check reads as past its time. A shorter CHECK_SECONDS would hold the live worker's
        # check to it too, and a loaded runner took longer than that.
        supervisor.check_started[stuck_id] -= supervisor_module.CHECK_SECONDS
        assert hung.wait(60)
        return {}
    stuck.request = hangs
    try:
        supervisor.check_all(list(supervisor.children.items()))
        assert supervisor.registry.adventure(live_id)['summary']['manual_mode'] is False
        # The stuck check is held until this test lets it go, so a pass that waited for it would
        # find it done. How long the pass took is not judged, since a slow runner takes longer.
        assert not supervisor.checks[stuck_id].done()
        # The next pass leaves the stuck check alone and checks the live worker again.
        live.manual = True
        supervisor.check_all(list(supervisor.children.items()))
        assert asked == ['/healthz']
        assert supervisor.registry.adventure(live_id)['summary']['manual_mode'] is True
    finally:
        hung.set()
    supervisor.checks[stuck_id].result(timeout=5)


def test_the_summary_is_written_only_when_what_the_library_shows_changes(supervisor, gate, monkeypatch):
    aid, child = started(supervisor, gate)
    answering(child)
    writes = []
    update = supervisor.registry.update

    def counted(adventure_id, **values):
        if 'summary' in values:
            writes.append(values['summary'])
        return update(adventure_id, **values)
    monkeypatch.setattr(supervisor.registry, 'update', counted)
    for _ in range(3):
        supervisor.check(aid, child)
    assert len(writes) == 1
    # The place changes all the time and no page reads it from here, so it writes nothing.
    assert set(writes[0]) == {'paused', 'manual_mode', 'trading', 'stalled', 'settings_errors'}
    child.manual = True
    supervisor.check(aid, child)
    supervisor.check(aid, child)
    assert len(writes) == 2 and writes[1]['manual_mode'] is True
    # The monitor still saw every frame, it only kept them out of the registry.
    assert child.watch[1]['frame'] == 100 + 60 * 4


def test_the_collection_figures_are_stored_by_the_hour_and_outlast_a_stop(supervisor, gate, monkeypatch):
    aid, child = started(supervisor, gate)
    answering(child)
    child.figures = {'registered': 40, 'dex_total': 151, 'shinies_held': 1, 'league_wins': 2, 'level100_species': 3}
    # The play clock is stored in whole hours beside them, with whether it is only a lower bound.
    figures = {**child.figures, 'played_hours': 2, 'played_at_least': True}
    clock = [7 * 3600 + 1200.0]
    monkeypatch.setattr(supervisor_module.time, 'time', lambda: clock[0])
    supervisor.check(aid, child)
    stored = supervisor.registry.adventure(aid)['summary']['collection']
    assert stored == {**figures, 'as_of': 7 * 3600}
    writes = []
    update = supervisor.registry.update
    monkeypatch.setattr(supervisor.registry, 'update', lambda adventure_id, **values: writes.append(values) or update(adventure_id, **values))
    # The same figures later in the hour write nothing, and the next hour moves the date once.
    clock[0] += 1800
    supervisor.check(aid, child)
    assert not writes
    clock[0] += 3600
    supervisor.check(aid, child)
    assert [values['summary']['collection']['as_of'] for values in writes] == [8 * 3600]
    # An hour of play writes once too.
    child.played += 3600
    supervisor.check(aid, child)
    supervisor.check(aid, child)
    assert [values['summary']['collection']['played_hours'] for values in writes] == [2, 3]
    figures['played_hours'] = 3
    # A worker that has not read its game yet sends no figures, and its clock may not be the save's
    # yet, so the last ones stay.
    child.figures, child.played = None, 0
    supervisor.check(aid, child)
    assert supervisor.registry.adventure(aid)['summary']['collection'] == {**figures, 'as_of': 8 * 3600}
    # A stop message replaces the summary and keeps them, so a stopped adventure still shows them.
    supervisor.registry.update(aid, summary={'message': 'Stopped'})
    assert supervisor.registry.adventure(aid)['summary'] == {'message': 'Stopped', 'collection': {**figures, 'as_of': 8 * 3600}}


def test_a_stopped_adventures_hours_are_there_after_the_database_is_reopened(supervisor, gate, tmp_path):
    aid, child = started(supervisor, gate)
    answering(child)
    child.figures = {'registered': 40}
    supervisor.check(aid, child)
    supervisor.stop(aid)
    supervisor.registry.close()
    reopened = Registry(tmp_path)
    try:
        row = reopened.adventure(aid)
    finally:
        reopened.close()
    figures = row['summary']['collection']
    assert row['state'] == 'stopped' and (figures['played_hours'], figures['played_at_least']) == (2, True)


def test_a_starts_download_leaves_the_admission_lock_free(supervisor, gate):
    aid = adventure(supervisor.registry)
    thread, outcome = in_thread(supervisor.start, aid)
    try:
        assert gate.entered.wait(5)
        assert supervisor.admission.acquire(timeout=1), 'the download held the admission lock'
        supervisor.admission.release()
        assert supervisor._lock(aid).acquire(timeout=1), "the download held the adventure's lock"
        supervisor._lock(aid).release()
        assert supervisor.registry.adventure(aid)['summary']['setup'] == 'Downloading game data'
        # A second start while the first downloads joins it rather than starting a second worker.
        assert supervisor.start(aid)['state'] == 'starting'
    finally:
        gate.release.set()
        thread.join(5)
    assert 'error' not in outcome and outcome['result']['state'] == 'running'
    assert supervisor.children[aid].starts == 1


def test_a_stop_during_the_download_wins_and_the_worker_never_boots(supervisor, gate):
    aid = adventure(supervisor.registry)
    thread, outcome = in_thread(supervisor.start, aid)
    try:
        assert gate.entered.wait(5)
        child = supervisor.children[aid]
        assert supervisor.stop(aid)['state'] == 'stopped'
    finally:
        gate.release.set()
        thread.join(5)
    assert 'error' not in outcome and outcome['result']['state'] == 'stopped'
    assert child.starts == 0 and aid not in supervisor.children
    assert supervisor.registry.adventure(aid)['desired_state'] == 'stopped'


def test_a_backup_runs_while_a_start_downloads(tmp_path, gate, monkeypatch):
    class QuietChild(FakeChild):
        def request(self, method, path, body=None, **kwargs):
            return {}

    manager = Manager(tmp_path, child_factory=QuietChild)
    manager.registry.add_rom('rom', 'sha1', 'red')
    row = manager.registry.create('Red', 'rom', {'starter': 'random'}, identifier())
    manager.registry.request_lifecycle(row['id'], 'start', identifier())
    monkeypatch.setattr(manager.assets, 'rom_path', lambda rid: tmp_path / 'fixture.gb')
    monkeypatch.setattr(manager.assets, 'prepare', gate.prepare)
    monkeypatch.setattr(manager.assets, 'install_portraits', lambda raw: 0)
    (tmp_path / 'fixture.gb').write_bytes(b'fake')
    starting, started_outcome = in_thread(manager.start_adventure, row['id'])
    try:
        assert gate.entered.wait(5)
        first = manager.supervisor.children[row['id']]
        saving, saved = in_thread(create_backup, manager)
        saving.join(10)
        assert not saving.is_alive(), 'the backup waited behind the download'
        assert 'error' not in saved and saved['result']['id']
        # The backup stopped the downloading worker and started the adventure again itself.
        assert manager.supervisor.child(row['id']) is not first
    finally:
        gate.release.set()
        starting.join(5)
        try:
            assert 'error' not in started_outcome
            assert first.starts == 0
            assert manager.registry.adventure(row['id'])['state'] == 'running'
            assert manager.supervisor.child(row['id']).starts == 1
        finally:
            manager.close()
