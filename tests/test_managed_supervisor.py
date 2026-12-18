from contextlib import closing, contextmanager
import sqlite3
from types import SimpleNamespace
import threading
import time

import pytest

from pokesim.app.errors import NotReady, Refused
from pokesim.app.registry import Registry, identifier
from pokesim.app.supervisor import Supervisor


class FakeChild:
    def __init__(self, bootstrap):
        self.bootstrap = bootstrap
        self.generation = bootstrap['generation']
        self.url = None
        self.process = SimpleNamespace(poll=lambda: None)
        self.stops = 0
        self.starts = 0

    def start(self):
        self.starts += 1
        self.url = 'http://127.0.0.1:12345'

    def stop(self, timeout=None):
        self.stops += 1
        self.process.poll = lambda: 0


@pytest.fixture
def supervisor(tmp_path):
    registry = Registry(tmp_path)
    registry.add_rom('digest', 'sha1', 'red')
    rom = tmp_path / 'rom.gb'
    rom.write_bytes(b'fake')
    assets = SimpleNamespace(rom_path=lambda rid: rom, game_data_dir=tmp_path,
                             prepare=lambda report: tmp_path, install_portraits=lambda raw: 0,
                             cancelled=threading.Event())
    supervisor = Supervisor(registry, assets, 'http://127.0.0.1:8000', FakeChild)
    yield supervisor
    supervisor.close()
    registry.close()


def adventure(supervisor):
    row = supervisor.registry.create('Red', 'digest', {'starter': 'random'}, identifier())
    supervisor.registry.request_lifecycle(row['id'], 'start', identifier())
    return row['id']


def test_multiple_red_games_have_separate_workers_and_one_start_each(supervisor):
    first, second = adventure(supervisor), adventure(supervisor)
    supervisor.start(first)
    supervisor.start(first)
    supervisor.start(second)
    assert len(supervisor.children) == 2
    assert supervisor.children[first].starts == 1
    assert supervisor.children[first].generation != supervisor.children[second].generation
    assert supervisor.children[first].bootstrap['settings']['data_dir'] != supervisor.children[second].bootstrap['settings']['data_dir']
    supervisor.stop(first)
    assert second in supervisor.children


def test_stopped_view_is_one_frozen_worker_that_closes_before_a_start(supervisor):
    aid = adventure(supervisor)
    with pytest.raises(RuntimeError, match='no save'):
        supervisor.viewer(aid)
    data = supervisor.registry.root / 'adventures' / aid
    (data / 'states').mkdir(parents=True)
    (data / 'states' / 'auto-1.state').write_bytes(b'save')
    (data / 'pokesim.sqlite').write_bytes(b'')
    view = supervisor.viewer(aid)
    assert supervisor.viewer(aid) is view and view.starts == 1
    assert view.bootstrap['frozen'] is True
    assert aid not in supervisor.children
    supervisor.start(aid)
    assert view.stops == 1 and aid not in supervisor.viewers
    with pytest.raises(RuntimeError, match='running'):
        supervisor.viewer(aid)
    supervisor.stop(aid)
    idle = supervisor.viewer(aid)
    supervisor.close_idle_viewers(idle=3600)
    assert aid in supervisor.viewers
    supervisor.close_idle_viewers(idle=0)
    assert idle.stops == 1 and aid not in supervisor.viewers


def test_unlimited_workers_and_latest_desired_state(supervisor):
    first, second, third = [adventure(supervisor) for _ in range(3)]
    supervisor.start(first)
    supervisor.start(second)
    supervisor.start(third)
    assert len(supervisor.children) == 3
    supervisor.stop(third)
    supervisor.registry.request_lifecycle(third, 'stop', identifier())
    assert supervisor.start(third)['desired_state'] == 'stopped'
    assert third not in supervisor.children


def test_old_duplicate_stop_cannot_override_later_start(supervisor):
    aid = adventure(supervisor)
    stop_id = identifier()
    assert supervisor.registry.request_lifecycle(aid, 'stop', stop_id)
    assert supervisor.registry.request_lifecycle(aid, 'start', identifier())
    assert not supervisor.registry.request_lifecycle(aid, 'stop', stop_id)
    assert supervisor.registry.adventure(aid)['desired_state'] == 'running'


def test_healthy_http_with_stalled_game_state_still_reaches_watchdog(supervisor, monkeypatch):
    aid = adventure(supervisor)
    supervisor.start(aid)
    child = supervisor.child(aid)
    stops = []

    def request(method, path, **kwargs):
        if path == '/api/summary':
            raise RuntimeError('Emulator state is stalled')
        return {'ok': True}

    child.request = request
    child.stop = lambda timeout: stops.append(timeout)
    waits = iter([False, False, True])
    moments = iter([0, 0, 61, 61])
    original_closed = supervisor.closed
    supervisor.closed = SimpleNamespace(wait=lambda seconds: next(waits), is_set=lambda: False)
    try:
        with monkeypatch.context() as patch:
            patch.setattr('pokesim.app.supervisor.time.monotonic', lambda: next(moments))
            supervisor._monitor()
        assert stops == [5]
        assert supervisor.registry.adventure(aid)['state'] == 'failed'
    finally:
        supervisor.closed = original_closed
        child.stop = lambda: None


def test_individual_pace_applies_only_to_its_worker_and_survives_restart(supervisor):
    first, second = adventure(supervisor), adventure(supervisor)
    supervisor.registry.update(first, settings={'speed': 8})
    supervisor.start(first)
    supervisor.start(second)
    assert supervisor.children[first].bootstrap['settings']['speed'] == 8
    received = {}
    for aid in (first, second):
        def request(method, path, data, timeout, aid=aid):
            assert path == '/internal/speed'
            received[aid] = data['speed']
            return data
        supervisor.children[aid].request = request
    supervisor.registry.update(first, settings={'speed': 0})
    assert supervisor.push_speed(first) is False
    assert received == {first: 0}
    assert supervisor.children[second].bootstrap['settings']['speed'] == 1
    supervisor.stop(first)
    supervisor.registry.request_lifecycle(first, 'start', identifier())
    supervisor.start(first)
    assert supervisor.children[first].bootstrap['settings']['speed'] == 0
    supervisor.stop(second)
    third = adventure(supervisor)
    supervisor.start(third)
    assert supervisor.children[third].bootstrap['settings']['speed'] == 1


def test_individual_pace_retries_unavailable_worker(supervisor):
    aid = adventure(supervisor)
    supervisor.start(aid)
    child = supervisor.children[aid]
    def fail(*args, **kwargs):
        raise RuntimeError('Worker reconnecting')
    child.request = fail
    supervisor.registry.update(aid, settings={'speed': 4})
    assert supervisor.push_speed(aid) is True
    calls = []
    def request(method, path, data, timeout):
        calls.append(data['speed'])
        return data
    child.request = request
    supervisor.sync_speed(aid, child, 1)
    assert calls == [4]
    supervisor.sync_speed(aid, child, 4)
    assert calls == [4]


def test_observed_pace_is_live_per_worker_and_resets_when_restarted(supervisor, monkeypatch):
    first, second = adventure(supervisor), adventure(supervisor)
    supervisor.start(first)
    supervisor.start(second)
    monkeypatch.setattr('pokesim.app.resources.time.monotonic', lambda: 20)
    child = supervisor.children[first]
    child.usage = SimpleNamespace(sample=lambda: {'cpu_percent': 50, 'memory_bytes': 100})
    child.pace.observe({'frames': 0, 'sampled_at': 10})
    child.pace.observe({'frames': 1380, 'sampled_at': 20})
    assert supervisor.resources(first)['observed_speed'] == 2.3
    assert supervisor.resources(second)['observed_speed'] is None
    assert 'resources' not in supervisor.registry.adventure(first)
    supervisor.stop(first)
    assert supervisor.resources(first) is None
    supervisor.registry.request_lifecycle(first, 'start', identifier())
    supervisor.start(first)
    assert supervisor.resources(first)['observed_speed'] is None


def test_no_configured_or_fixed_running_limit(supervisor):
    supervisor.registry.set_setting('max_running', 1)
    for _ in range(35):
        supervisor.start(adventure(supervisor))
    assert len(supervisor.children) == 35


def test_nickname_settings_reach_new_workers_and_retry_live_workers(supervisor):
    values = {'nickname_prefixes': ['CHAOS'], 'nickname_suffixes': []}
    supervisor.registry.set_setting('nickname_parts', values)
    aid = adventure(supervisor)
    supervisor.start(aid)
    child = supervisor.children[aid]
    assert child.bootstrap['settings']['nickname_prefixes'] == ['CHAOS']
    calls = []
    child.request = lambda *args, **kwargs: calls.append((args, kwargs))
    assert supervisor.update_nicknames() == []
    assert calls[0][0] == ('POST', '/internal/nicknames', values)
    supervisor.update_nicknames()
    assert len(calls) == 1
    supervisor.registry.set_setting('nickname_parts', {'nickname_prefixes': [], 'nickname_suffixes': []})
    child.request = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError('reconnecting'))
    assert supervisor.update_nicknames() == [aid]
    child.request = lambda *args, **kwargs: calls.append((args, kwargs))
    supervisor.sync_nicknames(child)
    assert calls[-1][0][2]['nickname_prefixes'] == []


def test_fair_wild_dvs_reaches_a_running_worker_and_retries(supervisor):
    aid = adventure(supervisor)
    supervisor.start(aid)
    child = supervisor.children[aid]
    supervisor.registry.update(aid, settings={'fair_wild_dvs': True})
    def fail(*args, **kwargs):
        raise RuntimeError('Worker reconnecting')
    child.request = fail
    assert supervisor.push_fair_wild_dvs(aid) is True
    calls = []
    def request(method, path, data, timeout):
        assert path == '/internal/fair-wild-dvs'
        calls.append(data['fair_wild_dvs'])
        return data
    child.request = request
    supervisor.sync_fair_wild_dvs(aid, child, False)
    supervisor.sync_fair_wild_dvs(aid, child, True)
    # Generation II workers report no such setting.
    supervisor.sync_fair_wild_dvs(aid, child, None)
    assert calls == [True]
    # Off is stored as absent.
    supervisor.registry.update(aid, settings={})
    assert supervisor.push_fair_wild_dvs(aid) is False
    assert calls == [True, False]


def test_play_settings_reach_a_running_worker_and_retry(supervisor):
    aid = adventure(supervisor)
    supervisor.start(aid)
    child = supervisor.children[aid]
    assert child.play_settings == {'nicknames': True, 'battle_animations': True}
    supervisor.registry.update(aid, settings={'nicknames': False})
    def fail(*args, **kwargs):
        raise RuntimeError('Worker reconnecting')
    child.request = fail
    assert supervisor.push_play(aid) is True
    calls = []
    def request(method, path, data, timeout):
        assert path == '/internal/play'
        calls.append(dict(data))
        return data
    child.request = request
    # The monitor retries until the worker acknowledges, then sends nothing more.
    supervisor.sync_play(aid, child)
    supervisor.sync_play(aid, child)
    assert calls == [{'nicknames': False, 'battle_animations': True}]
    # A play style an older release stored never reaches the worker, and On is stored as absent.
    supervisor.registry.update(aid, settings={'play_style': 'collector'})
    assert supervisor.push_play(aid) is False
    assert calls[-1] == {'nicknames': True, 'battle_animations': True}
    # Battle animations reach a running worker the same way.
    supervisor.registry.update(aid, settings={'battle_animations': False})
    assert supervisor.push_play(aid) is False
    assert calls[-1] == {'nicknames': True, 'battle_animations': False}
    # A stopped adventure reads the saved setting when it next starts.
    assert supervisor.push_play(adventure(supervisor)) is False


def test_palette_is_independent_retries_and_survives_worker_restart(supervisor):
    first, second = adventure(supervisor), adventure(supervisor)
    supervisor.start(first)
    supervisor.start(second)
    child = supervisor.children[first]
    supervisor.registry.update(first, settings={'palette': 'blue'})
    def fail(*args, **kwargs):
        raise RuntimeError('Worker reconnecting')
    child.request = fail
    assert supervisor.push_palette(first) is True
    calls = []
    def request(method, path, data, timeout):
        assert path == '/internal/palette'
        calls.append(data['palette'])
        return data
    child.request = request
    supervisor.sync_palette(first, child, 'original')
    supervisor.sync_palette(first, child, 'blue')
    assert calls == ['blue']
    supervisor.registry.update(first, settings={'palette': 'red'})
    assert supervisor.push_palette(first) is False
    assert calls == ['blue', 'red']
    assert supervisor.children[second].bootstrap['settings'].get('palette', 'original') == 'original'
    supervisor.stop(first)
    assert supervisor.push_palette(first) is False
    supervisor.registry.request_lifecycle(first, 'start', identifier())
    supervisor.start(first)
    assert supervisor.children[first].bootstrap['settings']['palette'] == 'red'
    supervisor.sync_palette(first, child, 'blue')
    assert calls == ['blue', 'red']


def test_readiness_timeout_names_the_last_cause_and_the_log_not_forty_lines(tmp_path):
    import sys
    from pokesim.app.supervisor import Child
    script = ("import sys,time\n"
              "[print('noise %d' % i, file=sys.stderr, flush=True) for i in range(60)]\n"
              "print('ROM header checksum is wrong', file=sys.stderr, flush=True)\n"
              "time.sleep(30)\n")
    import queue
    import time

    class TimesOutOnceTheCauseIsLogged(queue.Queue):
        """A fixed 1.5 second wait raced the child's start. A loaded macOS Intel runner had not printed one line by then."""

        def get(self, timeout=None):
            deadline = time.monotonic() + 30
            while not any('checksum' in line for line in child.logs) and time.monotonic() < deadline:
                time.sleep(0.02)
            raise queue.Empty

    bootstrap = {'token': 't', 'generation': 1, 'adventure_id': 'a', 'settings': {'data_dir': str(tmp_path)}}
    child = Child(bootstrap, command=[sys.executable, '-c', script])
    child.ready = TimesOutOnceTheCauseIsLogged(maxsize=1)
    with pytest.raises(NotReady) as caught:
        child.start(timeout=1.5)
    message = str(caught.value)
    assert message.startswith('Worker was not ready after 1.5 seconds')
    assert 'ROM header checksum is wrong' in message
    assert str(tmp_path / 'logs' / 'worker.log') in message
    assert 'noise 10' not in message and ' | ' not in message and len(message) < 400


@contextmanager
def booted(tmp_path, monkeypatch, failures):
    """Run the app's startup over one adventure that should run, and give the manager, the adventure
    and every worker it made. Its worker starts raise `failures` in turn."""
    from pokesim.app.manager import Manager
    from pokesim.store import Store
    children = []

    class BootChild(FakeChild):
        def start(self):
            children.append(self)
            if failures:
                # A real Child stops its own process before a failed start raises.
                self.stop()
                raise failures.pop(0)
            super().start()

    manager = Manager(tmp_path, child_factory=BootChild)
    manager.registry.add_rom('rom', 'sha1', 'red')
    aid = manager.registry.create('Red', 'rom', {'starter': 'random'}, identifier())['id']
    manager.registry.request_lifecycle(aid, 'start', identifier())
    # An adventure that has run has a database, which holds a row for each start.
    store = Store(tmp_path / 'adventures' / aid)
    store.set('play_clock', {'frames': 3600, 'initialized': True})
    store.close()
    (tmp_path / 'fixture.gb').write_bytes(b'fake')
    monkeypatch.setattr(manager.assets, 'rom_path', lambda rid: tmp_path / 'fixture.gb')
    monkeypatch.setattr(manager.assets, 'prepare', lambda report: tmp_path)
    monkeypatch.setattr(manager.assets, 'install_portraits', lambda raw: 0)
    # Only the startup loop over the adventures is under test, so the background loops stay off.
    for owner, name in ((manager.watchdog, 'install'), (manager.watchdog, 'run'),
                        (manager.supervisor, 'run_monitor'), (manager.coordinator, 'start_scheduler')):
        monkeypatch.setattr(owner, name, lambda: None)
    try:
        manager.start()
        yield manager, aid, children
    finally:
        manager.close()


def not_ready():
    return NotReady('Worker was not ready after 45 seconds (still running). Last output: none.')


def due_after(delay, before, due, after):
    """Whether a restart planned between the monotonic readings `before` and `after` is due `delay`
    seconds after it was planned. The bounds come from the clock, so a slow runner cannot fail it."""
    return before + delay <= due <= after + delay


def start_reasons(folder):
    """Why each start in the adventure's database was made, oldest first."""
    from pokesim import stall_truth
    with closing(sqlite3.connect(folder / 'pokesim.sqlite')) as db:
        return [(row['source'], row.get('why')) for row in stall_truth.rows(db, 'restart') if row['action'] == 'start']


def test_a_startup_start_not_ready_in_time_restarts_with_a_wait_that_doubles(tmp_path, monkeypatch):
    # Over two reboots in a row, a deep save was not ready within 45 seconds in three startup
    # starts. Its later starts took 7 to 28 seconds, so the host needed only time.
    from pokesim.app.supervisor import restart_delay
    # The startup plans the first restart, and each run_restarts below that starts too late plans the next.
    before = time.monotonic()
    with booted(tmp_path, monkeypatch, [not_ready(), not_ready(), not_ready()]) as (manager, aid, children):
        supervisor = manager.supervisor
        after = time.monotonic()
        for made in range(1, 4):
            row = manager.registry.adventure(aid)
            assert row['state'] == 'failed' and 'not ready after 45 seconds' in row['error']
            assert row['summary']['next_retry'] > time.time()
            count, due, _ = supervisor.restarts[aid]
            assert count == made and due_after(restart_delay(made - 1), before, due, after)
            assert len(children) == made and aid not in supervisor.children
            # Nothing starts before the wait is over.
            supervisor.run_restarts()
            assert len(children) == made
            supervisor.restarts[aid][1] = time.monotonic() - 1
            before = time.monotonic()
            supervisor.run_restarts()
            after = time.monotonic()
        row = manager.registry.adventure(aid)
        assert row['state'] == 'running' and row['error'] is None
        assert len(children) == 4 and supervisor.children[aid] is children[3] and children[3].starts == 1
        assert all(child.stops == 1 for child in children[:3])
        assert start_reasons(tmp_path / 'adventures' / aid) == [
            ('boot', None), ('supervisor', 'it was not ready in time at startup'),
            ('supervisor', 'its restart did not start'), ('supervisor', 'its restart did not start')]


def test_a_startup_start_that_fails_another_way_is_not_tried_again(tmp_path, monkeypatch):
    with booted(tmp_path, monkeypatch, [Refused('Worker exited before becoming ready')]) as (manager, aid, children):
        row = manager.registry.adventure(aid)
        assert row['state'] == 'failed' and row['error'] == 'Worker exited before becoming ready'
        assert len(children) == 1 and aid not in manager.supervisor.children
        assert aid not in manager.supervisor.restarts


def test_a_worker_that_fails_to_start_reports_why_instead_of_a_bare_exit(tmp_path):
    import sys
    from pokesim.app.supervisor import Child
    # Issue #321: a worker that could restore no save only said it exited before becoming ready.
    bootstrap = {'token': 't', 'generation': 1, 'adventure_id': 'a', 'settings': {'data_dir': str(tmp_path)}}
    child = Child(bootstrap, command=[sys.executable, '-m', 'pokesim.runtime.worker'])
    with pytest.raises(RuntimeError, match='Unsupported worker bootstrap protocol'):
        child.start(timeout=60)


def test_a_worker_that_survives_a_kill_fails_its_stop_with_a_runtime_error(tmp_path):
    """The monitor only catches RuntimeError from a stop, so a stuck worker must not escape as a timeout."""
    import subprocess
    from pokesim.app.supervisor import Child

    class Unkillable:
        stdin = None
        returncode = None
        signals = []

        def poll(self):
            return None

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired('worker', timeout)

        def terminate(self):
            self.signals.append('terminate')

        def kill(self):
            self.signals.append('kill')

    bootstrap = {'token': 't', 'generation': 1, 'adventure_id': 'a', 'settings': {'data_dir': str(tmp_path)}}
    child = Child(bootstrap)
    child.process = Unkillable()
    with pytest.raises(RuntimeError, match='shutdown deadline'):
        child.stop(timeout=0.1)
    assert child.process.signals == ['terminate', 'kill']


def test_a_worker_that_survives_its_stop_keeps_its_place_until_it_exits(supervisor):
    """A worker that outlived its kill may still hold its store, so no start may boot a second one beside it."""
    from pokesim.app.errors import Conflict
    aid = adventure(supervisor)
    supervisor.start(aid)
    survivor = supervisor.children[aid]

    def stuck(timeout=None):
        raise Refused('Worker exceeded the shutdown deadline. Its previous safe save was retained.')
    survivor.stop = stuck
    with pytest.raises(Refused, match='shutdown deadline'):
        supervisor.stop(aid)
    assert supervisor.children.get(aid) is survivor
    assert supervisor.registry.adventure(aid)['state'] == 'failed'
    supervisor.registry.request_lifecycle(aid, 'start', identifier())
    with pytest.raises(Conflict, match='has not exited'):
        supervisor.start(aid)
    assert supervisor.children[aid] is survivor and survivor.starts == 1
    # Once it exits, a start boots a new worker.
    survivor.process.poll = lambda: -9
    supervisor.start(aid)
    assert supervisor.children[aid] is not survivor and supervisor.children[aid].starts == 1


def test_a_worker_keeps_one_client_and_closes_it_even_after_exiting_by_itself(tmp_path):
    from types import SimpleNamespace
    from pokesim.app.supervisor import Child
    sent, closed = [], []
    response = SimpleNamespace(is_error=False, json=lambda: {'ok': True})
    client = SimpleNamespace(request=lambda *args, **kwargs: sent.append(args[1]) or response,
                             close=lambda: closed.append(True))
    bootstrap = {'token': 't', 'generation': 1, 'adventure_id': 'a', 'settings': {'data_dir': str(tmp_path)}}
    child = Child(bootstrap)
    child.process = SimpleNamespace(poll=lambda: None, returncode=0)
    child.client, child.url = client, 'http://127.0.0.1:1'
    child.request('GET', '/api/summary')
    child.request('GET', '/api/summary')
    assert sent == ['http://127.0.0.1:1/api/summary'] * 2
    child.process = SimpleNamespace(poll=lambda: 0, returncode=0)
    child.stop()
    assert closed == [True]

def run_monitor_once(supervisor, aid, child, requests):
    child.request = requests
    child.pace = SimpleNamespace(observe=lambda value: None)
    waits = iter([False, True])
    original = supervisor.closed
    supervisor.closed = SimpleNamespace(wait=lambda seconds: next(waits), is_set=lambda: False)
    try:
        supervisor._monitor()
    finally:
        supervisor.closed = original


def test_one_failing_child_check_is_logged_and_the_next_child_is_still_checked(supervisor, caplog):
    first, second = adventure(supervisor), adventure(supervisor)
    supervisor.start(first)
    supervisor.start(second)
    broken, healthy = supervisor.child(first), supervisor.child(second)

    def fails(method, path, data=None, timeout=None):
        raise KeyError('a typo in the monitor')

    def answers(method, path, data=None, timeout=None):
        return {'speed': 1, 'game': {}, 'frame': 7} if path == '/api/summary' else {'ok': True}

    broken.request, healthy.request = fails, answers
    for child in (broken, healthy):
        child.pace = SimpleNamespace(observe=lambda value: None)
    beats = []
    supervisor.monitor.clock = lambda: beats.append(1) or 0.0
    waits = iter([False, False, True])
    original = supervisor.closed
    supervisor.closed = SimpleNamespace(wait=lambda seconds: next(waits), is_set=lambda: False)
    try:
        with caplog.at_level('ERROR', 'pokesim.app.supervisor'):
            supervisor._monitor()
    finally:
        supervisor.closed = original
    assert healthy.watch[1]['frame'] == 7
    assert supervisor.registry.adventure(second)['summary']['activity'] == 'Adventure in progress'
    assert supervisor.registry.adventure(first)['state'] == 'running'
    # Two passes failed the same way, and the second one is held back as a repeat.
    errors = [record for record in caplog.records if record.levelname == 'ERROR']
    assert [record.getMessage() for record in errors] == [f'The supervisor check of adventure {first} failed']
    assert errors[0].exc_info[0] is KeyError
    # A beat after the pass setup, after each child and at the end of each pass.
    assert len(beats) == 8


def test_worker_without_a_palette_is_never_sent_one_and_stays_healthy(supervisor):
    aid = adventure(supervisor)
    supervisor.start(aid)
    child = supervisor.child(aid)
    paths = []

    def request(method, path, data=None, timeout=None):
        paths.append(path)
        if path == '/api/summary':
            return {'speed': 1, 'game': {}, 'frame': 1}   # Generation II reports no palette
        if path == '/internal/palette':
            raise RuntimeError('Gen II has no palette')
        return {'ok': True}

    run_monitor_once(supervisor, aid, child, request)
    assert '/internal/palette' not in paths
    assert supervisor.registry.adventure(aid)['state'] == 'running'
    assert supervisor.registry.adventure(aid)['summary']['settings_errors'] == {}
    assert aid not in supervisor.unhealthy_since


def test_refused_optional_setting_is_reported_and_never_fails_health(supervisor):
    aid = adventure(supervisor)
    supervisor.start(aid)
    child = supervisor.child(aid)
    supervisor.registry.update(aid, settings={'palette': 'blue', 'speed': 4})

    def request(method, path, data=None, timeout=None):
        if path == '/api/summary':
            return {'speed': 1, 'palette': 'original', 'game': {}, 'frame': 1}
        if path in {'/internal/palette', '/internal/speed'}:
            raise RuntimeError('refused')
        return {'ok': True}

    run_monitor_once(supervisor, aid, child, request)
    row = supervisor.registry.adventure(aid)
    assert row['state'] == 'running'
    assert row['summary']['settings_errors'] == {'speed': 'refused', 'palette': 'refused'}
    assert aid not in supervisor.unhealthy_since


def test_palette_choice_is_ignored_for_generation_ii_adventures(tmp_path):
    registry = Registry(tmp_path)
    registry.add_rom('gold', 'sha1', 'gold')
    rom = tmp_path / 'gold.gbc'
    rom.write_bytes(b'fake')
    assets = SimpleNamespace(rom_path=lambda rid: rom, game_data_dir=tmp_path, prepare_gen2=lambda game, report: tmp_path,
                             install_portraits=lambda raw: 0, cancelled=threading.Event())
    supervisor = Supervisor(registry, assets, 'http://127.0.0.1:8000', FakeChild)
    try:
        row = registry.create('Johto', 'gold', {'starter': 'random', 'palette': 'blue'}, identifier())
        registry.request_lifecycle(row['id'], 'start', identifier())
        supervisor.start(row['id'])
        supervisor.children[row['id']].request = lambda *args, **kwargs: pytest.fail('no palette request expected')
        assert supervisor.push_palette(row['id']) is False
    finally:
        supervisor.close()
        registry.close()
