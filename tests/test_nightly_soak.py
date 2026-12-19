"""tools/nightly_soak.py: the budgets, the load gate's locks and the yield, the floors, the wall limit, the
verdict, and one real child on a deep fixture when the private data is there."""
import argparse
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))

import nightly_soak  # noqa: E402

# A child that plays its fixture's fake.seconds of unpaused time, records the signals it gets, and then
# does what fake asks: trip a class, end on a fatal error, fail to load, exit early or play until stopped.
FAKE = '''
import argparse, json, signal, sys, time
from pathlib import Path
parser = argparse.ArgumentParser()
for name in ('--fixture', '--work', '--report', '--keep', '--frames'):
    parser.add_argument(name)
args = parser.parse_args(sys.argv[1:])
fake = json.loads((Path(args.fixture) / 'fixture.json').read_text())['fake']
frames = int(args.frames)
report = {'fixture': Path(args.fixture).name, 'frames': frames, 'finished': False, 'trips': {}, 'signals': []}
if fake.get('load_error'):
    report['load_error'] = 'RuntimeError: no ROM'
    Path(args.report).write_text(json.dumps(report))
    sys.exit(1)
state = {'paused': False, 'stop': False, 'paused_seconds': 0.0}
def note(name):
    report['signals'].append(name)
    state['paused'] = name == 'pause' if name != 'stop' else state['paused']
    state['stop'] = state['stop'] or name == 'stop'
signal.signal(signal.SIGUSR1, lambda *_: note('pause'))
signal.signal(signal.SIGUSR2, lambda *_: note('resume'))
signal.signal(signal.SIGTERM, lambda *_: note('stop'))
played = 0.0
while (fake.get('forever') or played < fake.get('seconds', 0.2)) and not state['stop']:
    time.sleep(0.02)
    if state['paused']:
        state['paused_seconds'] += 0.02
    else:
        played += 0.02
if fake.get('exit'):
    sys.exit(fake['exit'])
report.update(finished=True, stopped='parent' if state['stop'] else 'budget', paused_seconds=state['paused_seconds'],
              executed_frames=0 if state['stop'] else frames, game_hours=0.0 if state['stop'] else frames / 216000,
              fatal_error='boom' if fake.get('fatal') else None,
              trips={fake['trip']: {'frame': 5, 'message': 'x', 'kept': None}} if fake.get('trip') else {})
Path(args.report).write_text(json.dumps(report))
'''
SLOWEST = min(nightly_soak.RATES.values())
COPIES_FLOOR_MB = nightly_soak.COPIES_FLOOR_MB  # read before the quick fixture sets it to 1


@pytest.fixture
def quick(monkeypatch):
    for name, value in (('TICK_SECONDS', 0.05), ('FREE_SECONDS', 0.3), ('GRACE_SECONDS', 5),
                        ('FIRST_TAKE_SECONDS', 0.3), ('COPIES_FLOOR_MB', 1), ('MEMORY_FLOOR_MB', 1),
                        ('START_MEMORY_MB', 1)):
        monkeypatch.setattr(nightly_soak, name, value)


def fixtures(tmp_path, **fakes):
    root = tmp_path / 'fixtures'
    for name, fake in fakes.items():
        (root / name).mkdir(parents=True)
        (root / name / 'fixture.json').write_text(json.dumps({'fake': fake}), encoding='utf-8')
    root.mkdir(exist_ok=True)
    return root


def soak(tmp_path, root, **extra):
    (tmp_path / 'fake_child.py').write_text(FAKE, encoding='utf-8')
    (tmp_path / 'copies').mkdir(exist_ok=True)
    args = argparse.Namespace(fixtures=root, results=tmp_path / 'results', day='day', copies=tmp_path / 'copies',
                              gate=tmp_path / 'gate')
    code = nightly_soak.run(args, child=[sys.executable, str(tmp_path / 'fake_child.py')], **extra)
    record = json.loads((tmp_path / 'results' / 'day-soak.json').read_text(encoding='utf-8'))
    assert not list((tmp_path / 'copies').iterdir()), 'the copies stay behind'
    return code, record


def wait_for(check, seconds=10):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, 'timed out'
        time.sleep(0.05)


def test_each_budget_fills_ninety_minutes_at_its_games_measured_rate():
    for game, rate in nightly_soak.RATES.items():
        assert 89 < nightly_soak.budget_hours(game) / rate * 60 <= 90
    assert nightly_soak.budget_hours(None) == nightly_soak.budget_hours('crystal') == int(SLOWEST * 1.5)


@pytest.mark.linux_host
def test_the_soak_sees_who_holds_and_who_waits_on_the_heavy_lock(tmp_path):
    heavy = tmp_path / 'heavy'
    heavy.touch()
    assert nightly_soak.lockers(heavy) == (set(), set())
    # -o keeps the lock in flock itself, so killing it frees the lock at once.
    holder = subprocess.Popen(['flock', '-o', str(heavy), 'sleep', '30'])
    try:
        wait_for(lambda: holder.pid in nightly_soak.lockers(heavy)[0])
        waiter = subprocess.Popen(['flock', str(heavy), 'true'])
        wait_for(lambda: waiter.pid in nightly_soak.lockers(heavy)[1])
        assert nightly_soak.lockers(heavy, exclude=waiter.pid) == ({holder.pid}, set())
    finally:
        holder.kill()
        holder.wait()
    assert waiter.wait(timeout=10) == 0


@pytest.mark.linux_host
def test_the_gate_takes_the_locks_in_order_and_holds_what_it_has_while_a_slot_is_busy(tmp_path):
    import fcntl
    gate = nightly_soak.Gate(tmp_path)
    tmp_path.joinpath('slot3').touch()
    with open(tmp_path / 'slot3', 'a', encoding='utf-8') as busy:
        fcntl.flock(busy, fcntl.LOCK_EX)
        assert not gate.take()
        assert [Path(handle.name).name for handle in gate.held] == ['heavy', 'slot1', 'slot2']
        # /proc/locks comes a page per read, so a read can skip a line while other tests take and drop
        # locks. The lock stays held, so a later read sees it.
        wait_for(lambda: nightly_soak.lockers(tmp_path / 'heavy') == ({os.getpid()}, set()))
    assert gate.take()
    assert len(gate.held) == 6
    gate.release()
    assert nightly_soak.lockers(tmp_path / 'heavy') == (set(), set())


@pytest.mark.linux_host
def test_a_clean_soak_adds_nothing_and_each_failure_names_its_class_and_fixture(tmp_path, quick):
    code, record = soak(tmp_path, fixtures(tmp_path, d={}))
    assert (code, record['verdict'], record['broken']) == (0, '', None)
    assert record['children']['d']['finished'] and record['budget_hours'] == {'d': int(SLOWEST * 1.5)}
    code, record = soak(tmp_path / 'again', fixtures(tmp_path / 'again', a={'trip': 'pc_churn'},
                                                     b={'fatal': True}, c={'exit': 3}, d={}))
    assert (code, record['verdict']) == (1, ' | SOAK pc_churn a | SOAK fatal_error b | SOAK died c')
    assert record['children']['c']['exit_code'] == 3 and 'log_tail' in record['children']['c']


def test_an_adventure_found_finished_is_named_last_and_fails_nothing():
    done = {'finished': True, 'exit_code': 0, 'stopped': 'budget', 'executed_frames': 10, 'frames': 10}
    finished = dict(done, reported={'finished': [15, 'rematch']})
    assert nightly_soak.verdict({'a': finished, 'b': done}, None, False) == (
        ' | SOAK report finished a 15 rematch', False)
    assert nightly_soak.verdict({'a': dict(finished, trips={'pc_churn': {}}), 'b': done}, None, False) == (
        ' | SOAK pc_churn a | SOAK report finished a 15 rematch', True)
    assert nightly_soak.verdict({'a': dict(done, reported={})}, None, False) == ('', False)


@pytest.mark.linux_host
def test_the_children_pause_while_a_heavy_run_waits_and_resume_once_the_lock_is_free(tmp_path, quick):
    (tmp_path / 'gate').mkdir()
    (tmp_path / 'gate' / 'heavy').touch()
    # A heavy run that comes a second in, holds the lock for half a second and leaves.
    waiter = subprocess.Popen(['sh', '-c', 'sleep 1; exec flock "$0/heavy" sleep 0.5', str(tmp_path / 'gate')])
    code, record = soak(tmp_path, fixtures(tmp_path, a={'seconds': 2}))
    assert waiter.wait(timeout=10) == 0
    assert (code, record['verdict']) == (0, '')
    assert len(record['yields']) == 1 and record['yields'][0]['seconds'] >= 0.8
    child = record['children']['a']
    assert child['signals'] == ['pause', 'resume'] and child['paused_seconds'] >= 0.5


@pytest.mark.linux_host
def test_the_wall_limit_stops_every_child_and_makes_the_night_short_not_failed(tmp_path, quick, monkeypatch):
    monkeypatch.setattr(nightly_soak, 'WALL_SECONDS', 0.5)
    code, record = soak(tmp_path, fixtures(tmp_path, a={'forever': True}, b={'forever': True}))
    budget = 2 * int(SLOWEST * 1.5)
    assert (code, record['verdict']) == (0, f' | SOAK SHORT 0.0 of {budget} game hours')
    assert all(child['stopped'] == 'parent' for child in record['children'].values())


@pytest.mark.linux_host
@pytest.mark.parametrize('setup, why', [
    ('none', 'no fixture'),
    ('load', 'b does not load'),
    ('busy', 'the heavy lock stayed busy for 0.005 minutes'),
    ('copies', 'MB free for the copies, under'),
    ('memory', 'available memory fell to 1000 MB'),
    ('start', 'available memory is 3000 MB, under 4096'),
])
def test_a_soak_that_cannot_play_breaks_the_night(tmp_path, quick, monkeypatch, setup, why):
    import fcntl
    fakes = {'none': {}, 'load': {'a': {}, 'b': {'load_error': True}}}.get(setup, {'a': {'forever': True}})
    root = fixtures(tmp_path, **fakes)
    if setup == 'copies':
        monkeypatch.setattr(nightly_soak, 'COPIES_FLOOR_MB', 2 ** 40)
    if setup == 'memory':
        readings = iter([5000] * 3)
        monkeypatch.setattr(nightly_soak, 'available_mb', lambda: next(readings, 1000))
        monkeypatch.setattr(nightly_soak, 'MEMORY_FLOOR_MB', 2048)
    if setup == 'start':
        monkeypatch.setattr(nightly_soak, 'available_mb', lambda: 3000)
        monkeypatch.setattr(nightly_soak, 'START_MEMORY_MB', 4096)
    (tmp_path / 'gate').mkdir()
    with open(tmp_path / 'gate' / 'heavy', 'a', encoding='utf-8') as heavy:
        if setup == 'busy':
            fcntl.flock(heavy, fcntl.LOCK_EX)
        code, record = soak(tmp_path, root)
    assert code == 1
    assert record['verdict'].startswith(' | SOAK BROKE ') and why in record['verdict']


@pytest.mark.linux_host
def test_a_disk_without_room_for_twice_a_full_nights_copies_breaks_the_night(tmp_path, quick, monkeypatch):
    # A full night's six copies peaked at 2,867 MB on the RAM disk, so 4,000 MB free holds one night with
    # less than half of it to spare.
    monkeypatch.setattr(nightly_soak, 'COPIES_FLOOR_MB', COPIES_FLOOR_MB)
    monkeypatch.setattr(nightly_soak.shutil, 'disk_usage',
                        lambda path: argparse.Namespace(total=8000 * nightly_soak.MB, used=0, free=4000 * nightly_soak.MB))
    code, record = soak(tmp_path, fixtures(tmp_path, a={}))
    assert (code, record['verdict']) == (1, f' | SOAK BROKE 4000 MB free for the copies, under {COPIES_FLOOR_MB}')


@pytest.mark.linux_host
def test_a_stop_from_outside_breaks_the_night(tmp_path, quick):
    code, record = soak(tmp_path, fixtures(tmp_path, a={'forever': True}), stopping=[signal.SIGTERM])
    assert (code, record['verdict']) == (1, ' | SOAK BROKE stopped from outside')


def test_a_trip_keeps_the_newest_autosave_played_before_it(tmp_path):
    states = tmp_path / 'states'
    states.mkdir()
    for stamp, played in (('1', 10), ('2', 20), ('3', 30)):
        (states / f'auto-v1-{stamp}.state').write_bytes(stamp.encode())
        (states / f'auto-v1-{stamp}.json').write_text(json.dumps({'play_clock': {'frames': played}}), encoding='utf-8')
    (states / 'auto-v1-4.state').write_bytes(b'no metadata')
    assert nightly_soak.keep(states, 25, tmp_path / 'kept') == 'auto-v1-2.state'
    assert sorted(path.name for path in (tmp_path / 'kept').iterdir()) == ['auto-v1-2.json', 'auto-v1-2.state']
    assert nightly_soak.keep(states, 5, tmp_path / 'none') is None


def test_a_child_counts_only_the_stall_rows_it_added(tmp_path):
    database = tmp_path / 'pokesim.sqlite'
    assert (nightly_soak.last_row(database), nightly_soak.new_rows(database, 0)) == (0, {})
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE stall_truth (id INTEGER PRIMARY KEY AUTOINCREMENT, frame INTEGER, ts REAL NOT NULL, '
                   "kind TEXT NOT NULL, source TEXT NOT NULL DEFAULT '', detail_json TEXT NOT NULL DEFAULT '{}')")
        db.executemany('INSERT INTO stall_truth (frame, ts, kind) VALUES (?, 0, ?)', [(9, 'ledger'), (1, 'stuck')])
    first = nightly_soak.last_row(database)
    with sqlite3.connect(database) as db:
        db.executemany('INSERT INTO stall_truth (frame, ts, kind) VALUES (?, 0, ?)',
                       [(0, 'ledger'), (2, 'ledger'), (3, 'stuck')])
    assert first == 2 and nightly_soak.new_rows(database, first) == {'ledger': 2, 'stuck': 1}


@pytest.mark.slow
@pytest.mark.parametrize('name', ['red-deep', 'gold-deep'])
def test_a_real_child_plays_its_budget_through_a_pause_and_reports_its_counters(tmp_path, name):
    fixture = Path(os.environ.get('DATA_DIR', '')) / 'speed-fixtures' / name
    if not (fixture / 'fixture.json').exists():
        pytest.skip(f'no {name} fixture in the private data folder')
    if name.startswith('gold') and not os.environ.get('GEN2_DATA_DIR'):
        pytest.skip('a Gen II child needs GEN2_DATA_DIR')
    (tmp_path / 'work').mkdir()
    report, output = tmp_path / 'report.json', tmp_path / 'child.log'
    with open(output, 'wb') as log:
        child = subprocess.Popen([sys.executable, str(TOOLS / 'nightly_soak.py'), 'child', '--fixture', str(fixture),
                                  '--work', str(tmp_path / 'work'), '--report', str(report),
                                  '--keep', str(tmp_path / 'kept'), '--frames', '36000'], stderr=log)
    # The pause comes once the child plays, not while it copies and loads.
    wait_for(lambda: b' playing ' in output.read_bytes() or child.poll() is not None, seconds=300)
    child.send_signal(signal.SIGUSR1)
    time.sleep(2)
    child.send_signal(signal.SIGUSR2)
    assert child.wait(timeout=600) == 0
    result = json.loads(report.read_text(encoding='utf-8'))
    assert result['finished'] and result['stopped'] == 'budget' and result['executed_frames'] >= 36000
    assert result['signals'] == ['pause', 'resume'] and result['paused_seconds'] >= 1.5
    assert result['fatal_error'] is None and 'quiet_unclimbed' in result['invariants']
    assert 'pick_repeat' in result['invariants'] and isinstance(result['reported'], dict)
    assert isinstance(result['torn_party_reads'], int)
