"""Two adventures whose link cable sessions keep failing stop trying each other for a while (#960)."""
import json
import logging
import sys
import threading
import time

import pytest

from pokesim.app.coordinator import FAILURE_BACKOFF_SECONDS, Coordinator, failure_backoff, pair_backoff
from pokesim.app.errors import Refused
from pokesim.app.registry import identifier
from pokesim.interactions import link_worker
from pokesim.interactions.cable_metadata import FILE_FAILURE

from test_managed_coordinator import setup  # noqa: F401  (fixture)

# How the Windows report's sessions ended: the preview Windows would not replace ended each one.
WINDOWS = (f'Cable Club session failed: {FILE_FAILURE}: [WinError 5] Access is denied: '
           "'.left.jpg.pending' -> 'left.jpg'")


def row(when, left='a' * 32, right='b' * 32, error=WINDOWS, phase='aborted', decision='ABORT'):
    # Each try picked different Pokémon, so no Pokémon failed twice.
    return {'updated_at': when, 'phase': phase, 'decision': decision, 'error': error,
            'plan': {'left_id': left, 'right_id': right, 'left_key': identifier() + '-1',
                     'right_key': identifier() + '-1'}}


def test_repeated_session_failures_keep_the_pair_apart_and_double_the_wait():
    now = 10_000
    pair = frozenset(('a' * 32, 'b' * 32))
    tries = [row(now - 400), row(now - 10)]
    assert failure_backoff(tries, now) == {}
    assert pair_backoff([row(now - 10)], now) == {}
    assert pair_backoff(tries, now) == {pair: now - 10 + FAILURE_BACKOFF_SECONDS}
    # Either way round is the same pair, and a deadline counts as a failed session too.
    swapped = [row(now - 800, left='b' * 32, right='a' * 32,
                   error='Cable Club session exceeded its deadline'), *tries]
    assert pair_backoff(swapped, now)[pair] == now - 10 + 2 * FAILURE_BACKOFF_SECONDS
    many = [row(now - 360 * index) for index in range(16)]
    assert pair_backoff(many, now)[pair] == now + 86400
    assert pair_backoff(many, now + 86401) == {}


def test_only_failed_sessions_since_the_pair_last_traded_count():
    now = 10_000
    done = row(now - 20, phase='completed', decision='COMMIT')
    assert pair_backoff([row(now - 30), done, row(now - 10)], now) == {}
    owner = [row(now - 30, error='Cancelled by the owner'), row(now - 20, error='Cable Club session was cancelled'),
             row(now - 15, error='The PC is full'), row(now - 10)]
    assert pair_backoff(owner, now) == {}
    # Another partner's failures leave this pair alone.
    assert pair_backoff([row(now - 30, right='c' * 32), row(now - 10)], now) == {}


def test_the_scheduler_stops_pairing_two_adventures_whose_sessions_keep_failing(setup, monkeypatch):  # noqa: F811
    """The loop in the report: walk to the Cable Club, fail, walk back, and try again five minutes later."""
    c = setup.coordinator
    left, right = setup.data['left_id'], setup.data['right_id']
    for index in range(2):
        setup.peers[left].key, setup.peers[right].key = f'L{index}', f'R{index}'
        tx = c.propose({**setup.data, 'left_key': f'L{index}', 'right_key': f'R{index}', 'request_id': identifier()})
        setup.registry.update_transaction(tx['id'], phase='aborted', decision='ABORT', error=WINDOWS)
    # The next pass offers two Pokémon that never failed, past the five minute cooldown.
    setup.peers[left].key, setup.peers[right].key = 'L-new', 'R-new'
    real = time.time
    monkeypatch.setattr(time, 'time', lambda: real() + 400)
    assert c.schedule_once() is None
    assert setup.cable_calls == []
    monkeypatch.setattr(time, 'time', lambda: real() + 400 + FAILURE_BACKOFF_SECONDS)
    assert c.schedule_once()['phase'] == 'completed'


def two_failed_sessions_then_later(setup, monkeypatch):
    """The scheduler's clock moved past the five minute cooldown, and two Pokémon that never failed on offer."""
    left, right = setup.data['left_id'], setup.data['right_id']
    setup.peers[left].key, setup.peers[right].key = 'L-new', 'R-new'
    real = time.time
    monkeypatch.setattr(time, 'time', lambda: real() + 400)
    return lambda: monkeypatch.setattr(time, 'time', lambda: real() + 400 + FAILURE_BACKOFF_SECONDS)


@pytest.mark.parametrize('code', [1, 0])
def test_a_diagnostics_file_windows_will_not_write_leaves_the_session_result(setup, monkeypatch, caplog, code):  # noqa: F811
    """The coordinator keeps the worker's lines in diagnostics.json after every session. When Windows
    denies that write, a failed session still names its own failure, which is what the history and the
    pair's wait read, and a session that worked still trades. The denied write is only logged."""
    from pokesim.app import coordinator as module
    from pokesim.checkpoints import CheckpointStore
    popen, write = module.subprocess.Popen, CheckpointStore.atomic_write
    worker = ('import json, pathlib, sys\n'
              'out = pathlib.Path(sys.argv[1])\n'
              'if sys.argv[2] == "1":\n'
              f'    print({FILE_FAILURE!r} + ": [WinError 5] Access is denied", flush=True)\n'
              '    sys.exit(1)\n'
              'out.mkdir()\n'
              '(out / "manifest.json").write_text(json.dumps({"status": "verified"}))\n')
    monkeypatch.setattr(module.subprocess, 'Popen', lambda command, **kwargs: popen(
        [sys.executable, '-c', worker, command[command.index('--out') + 1], str(code)], **kwargs))

    def denied(path, data):
        if path.name == 'diagnostics.json':
            raise PermissionError(13, 'Access is denied', str(path))
        return write(path, data)
    monkeypatch.setattr(CheckpointStore, 'atomic_write', staticmethod(denied))
    caplog.set_level(logging.WARNING, logger='pokesim.app.coordinator')
    c = setup.coordinator
    tx = c.propose(setup.data)
    if code:
        with pytest.raises(Refused) as failed:
            Coordinator._run_cable(c, tx, {})
        error = str(failed.value)
        assert error.startswith(f'Cable Club session failed: {FILE_FAILURE}: [WinError 5]')
        now = 10_000
        assert pair_backoff([row(now - 400, error=error), row(now - 10, error=error)], now)
    else:
        assert Coordinator._run_cable(c, tx, {}) == {'status': 'verified'}
    assert 'diagnostics.json' in caplog.text


@pytest.fixture
def unkillable(monkeypatch):
    """Starts cable workers that outlive a kill, as one blocked in the kernel does, until the test ends."""
    from pokesim.app import coordinator as module
    popen = module.subprocess.Popen
    started = []

    class Stuck(popen):
        def terminate(self):
            pass

        kill = terminate

        def wait(self, timeout=None):
            return super().wait(timeout=timeout and 0.01)

    def start(command, **kwargs):
        started.append(Stuck([sys.executable, '-c', 'import time; time.sleep(60)'], **kwargs))
        return started[-1]
    monkeypatch.setattr(module.subprocess, 'Popen', start)
    yield start
    for process in started:
        popen.kill(process)
        popen.wait(process)


def test_a_cable_worker_that_outlives_its_kill_leaves_the_session_result(setup, unkillable):  # noqa: F811
    c = setup.coordinator
    c._run_cable = lambda row, plan: Coordinator._run_cable(c, row, plan)
    c.session_timeout = 0
    done = c.execute(c.propose(setup.data)['id'])
    assert (done['phase'], done['error']) == ('aborted', 'Cable Club session exceeded its deadline')
    assert c.process is None


REPORT = 'print(json.dumps({"phase": "connecting", "steps": 0}), flush=True)'


@pytest.mark.parametrize('worker', [
    'time.sleep(60)',
    # What Windows showed: the session says nothing of its own, and only a library's lines arrive.
    'while True: print("a warning", json.dumps({"level": "info"}), 7, flush=True); time.sleep(0.05)',
    f'{REPORT}; time.sleep(60)',
])
def test_a_session_that_stops_reporting_frees_both_games_and_counts_as_failed(setup, monkeypatch, worker):  # noqa: F811
    from pokesim.app import coordinator as module
    popen = module.subprocess.Popen
    monkeypatch.setattr(module.subprocess, 'Popen', lambda command, **kwargs: popen(
        [sys.executable, '-c', f'import json, time\n{worker}'], **kwargs))
    c = setup.coordinator
    c._run_cable = lambda row, plan: Coordinator._run_cable(c, row, plan)
    c.session_timeout, c.session_silence = 20, 1
    started = time.monotonic()
    done = c.execute(c.propose(setup.data)['id'])
    assert time.monotonic() - started < 15
    assert (done['phase'], done['error']) == ('aborted', 'Cable Club session stopped responding')
    assert c.process is None
    assert c._failure_reason(done) == (
        'The trade stopped responding, so PokeSim ended it. Both adventures kept their Pokémon.')
    now = 10_000
    assert pair_backoff([row(now - 400, error=done['error']), row(now - 10, error=done['error'])], now)


def test_a_session_that_keeps_reporting_runs_past_the_silence_limit(setup, monkeypatch):  # noqa: F811
    from pokesim.app import coordinator as module
    popen = module.subprocess.Popen
    worker = ('import json, pathlib, sys, time\n'
              f'for _ in range(15): {REPORT}; time.sleep(0.2)\n'
              'out = pathlib.Path(sys.argv[1]); out.mkdir()\n'
              '(out / "manifest.json").write_text(json.dumps({"status": "verified"}))\n')
    monkeypatch.setattr(module.subprocess, 'Popen', lambda command, **kwargs: popen(
        [sys.executable, '-c', worker, command[command.index('--out') + 1]], **kwargs))
    c = setup.coordinator
    c.session_silence = 2
    assert Coordinator._run_cable(c, c.propose(setup.data), {}) == {'status': 'verified'}


def test_closing_with_a_cable_worker_that_outlives_its_kill_still_ends_the_scheduler(setup, unkillable):  # noqa: F811
    c = setup.coordinator
    c.process = unkillable([])
    ended = threading.Event()
    c.scheduler = threading.Thread(target=lambda: ended.wait(0.2) or ended.set())
    c.scheduler.start()
    c.close()
    assert ended.is_set()


def test_an_abort_a_game_cannot_take_at_first_keeps_the_reason_the_session_failed(setup, monkeypatch, caplog):  # noqa: F811
    """Each session failed on its files, and one game could not take the abort the first two times.
    Once the abort lands, the history still names the files and both failures count towards the wait."""
    c = setup.coordinator
    left, right = setup.data['left_id'], setup.data['right_id']

    def failed(row, plan):
        raise Refused(WINDOWS)
    c._run_cable = failed
    caplog.set_level(logging.WARNING, logger='pokesim.app.coordinator')
    for index in range(2):
        setup.peers[left].key, setup.peers[right].key = f'L{index}', f'R{index}'
        tx = c.propose({**setup.data, 'left_key': f'L{index}', 'right_key': f'R{index}', 'request_id': identifier()})
        setup.peers[right].failures['abort'] = 2
        stuck = c.execute(tx['id'])
        assert (stuck['phase'], stuck['error']) == ('recovering', WINDOWS)
        stuck = c.recover_one(tx['id'])
        assert (stuck['phase'], stuck['error']) == ('recovering', WINDOWS)
        done = c.recover_one(tx['id'])
        assert (done['phase'], done['error']) == ('aborted', WINDOWS)
        assert c._failure_reason(done).startswith('The link cable session could not read or write its working files')
    assert caplog.text.count('Injected abort failure') == 4
    later = two_failed_sessions_then_later(setup, monkeypatch)
    assert c.schedule_once() is None
    later()
    assert c.schedule_once()['phase'] == 'aborted'


def test_cancelling_an_exchange_that_already_failed_keeps_why_it_failed(setup, monkeypatch):  # noqa: F811
    """The owner cancels while one game still cannot take the abort of a failed session. The failure
    counts towards the pair's wait as before, so the pair does not try again five minutes later."""
    c = setup.coordinator
    left, right = setup.data['left_id'], setup.data['right_id']

    def failed(row, plan):
        raise Refused(WINDOWS)
    c._run_cable = failed
    for index in range(2):
        setup.peers[left].key, setup.peers[right].key = f'L{index}', f'R{index}'
        tx = c.propose({**setup.data, 'left_key': f'L{index}', 'right_key': f'R{index}', 'request_id': identifier()})
        setup.peers[right].failures['abort'] = index
        row = c.execute(tx['id'])
    assert row['phase'] == 'recovering'
    done = c.cancel(tx['id'])
    assert (done['phase'], done['error']) == ('aborted', WINDOWS)
    two_failed_sessions_then_later(setup, monkeypatch)
    assert c.schedule_once() is None


@pytest.mark.parametrize('first', ['Cancelled by the owner', WINDOWS, 'Injected abort failure'])
def test_a_cancel_and_a_failure_at_the_same_moment_keep_the_first_reason(setup, monkeypatch, first):  # noqa: F811
    """The one that writes first has read the exchange and is held there while the other one runs."""
    c, registry = setup.coordinator, setup.registry
    tid = c.propose(setup.data)['id']
    held, other_wrote, reasons = threading.Event(), threading.Event(), []
    write = registry.update_transaction

    def update(tid, **values):
        reason = values.get('error')
        if reason == first and not held.is_set():
            held.set()
            other_wrote.wait(0.5)
        row = write(tid, **values)
        if reason:
            reasons.append(reason)
            if reason != first:
                other_wrote.set()
        return row
    monkeypatch.setattr(registry, 'update_transaction', update)

    def cancel():
        if first != 'Cancelled by the owner':
            held.wait(5)
        c.cancel(tid)
    owner = threading.Thread(target=cancel)

    def failed(row, plan):
        owner.start()
        if first == 'Cancelled by the owner':
            held.wait(5)
        raise Refused(WINDOWS)
    c._run_cable = failed
    if first == 'Injected abort failure':
        # An exchange a restart left with no decision, whose game cannot take the abort at first.
        setup.peers[setup.data['right_id']].failures['abort'] = 1
        owner.start()
        c.recover_one(tid)
    else:
        c.execute(tid)
    owner.join(5)
    assert set(reasons) == {first}
    done = registry.transaction(tid)
    assert (done['phase'], done['error']) == ('aborted', first)


def test_a_pair_kept_apart_offers_each_other_no_supply(setup, monkeypatch):  # noqa: F811
    """A Gen II store purchase waits while a linked game offers the species it would buy. While the
    pair's sessions keep failing, the trade cannot happen, so the purchase must not wait for it."""
    c = setup.coordinator
    left, right = setup.data['left_id'], setup.data['right_id']
    for index in range(2):
        setup.peers[left].key, setup.peers[right].key = f'L{index}', f'R{index}'
        tx = c.propose({**setup.data, 'left_key': f'L{index}', 'right_key': f'R{index}', 'request_id': identifier()})
        setup.registry.update_transaction(tx['id'], phase='aborted', decision='ABORT', error=WINDOWS)
    later = two_failed_sessions_then_later(setup, monkeypatch)
    assert c.schedule_once() is None
    assert setup.peers[left].collection_payload['supply'] == []
    assert setup.peers[right].collection_payload['supply'] == []
    later()
    assert c.schedule_once()['phase'] == 'completed'
    # Each misses the Ivysaur the other offers.
    assert setup.peers[left].collection_payload['supply'] == [2]


def test_failures_behind_a_thousand_other_exchanges_still_keep_the_pair_apart(setup, monkeypatch):  # noqa: F811
    """The two failures need not be among the library's newest 1,000 exchanges, only the pair's own since it last traded."""
    c, registry = setup.coordinator, setup.registry
    left, right = setup.data['left_id'], setup.data['right_id']
    others = identifier(), identifier()

    def plan(first, second, key):
        return {'participants': [first, second], 'left_id': first, 'right_id': second,
                'left_key': 'L' + key, 'right_key': 'R' + key}
    start = time.time() - 60
    rows = [(plan(left, right, '0'), 'ABORT', 'aborted', WINDOWS, start)]
    rows += [(plan(*others, str(index)), 'COMMIT', 'completed', None, start + 1 + index / 1000) for index in range(1000)]
    rows += [(plan(right, left, '1'), 'ABORT', 'aborted', WINDOWS, start + 2)]
    with registry.lock, registry.db:
        registry.db.executemany('INSERT INTO interactions VALUES (?, ?, ?, ?, NULL, ?, ?, ?)',
                                [(identifier(), json.dumps(item), decision, phase, error, when, when)
                                 for item, decision, phase, error, when in rows])
    later = two_failed_sessions_then_later(setup, monkeypatch)
    assert c.schedule_once() is None
    assert setup.cable_calls == []
    later()
    assert c.schedule_once()['phase'] == 'completed'
    # The pair's own history ends at its newest completed trade.
    assert [row['phase'] for row in registry.pair_transactions(left, right)] == ['completed']


def test_a_pass_reads_only_its_own_pairs_and_only_after_they_changed(setup, monkeypatch):  # noqa: F811
    """The pass runs every ten seconds, and each pair's history is a search through every exchange."""
    c, registry = setup.coordinator, setup.registry
    left, right = setup.data['left_id'], setup.data['right_id']
    stopped = identifier()

    def fail(first, second):
        tid = identifier()
        registry.create_transaction(tid, {'participants': [first, second], 'left_id': first, 'right_id': second,
                                          'left_key': identifier(), 'right_key': identifier()})
        registry.update_transaction(tid, decision='ABORT', phase='aborted', error=WINDOWS)
    for _ in range(2):
        fail(left, right)
        fail(left, stopped)
    searched = []
    registry.db.set_trace_callback(lambda sql: searched.append(sql) if 'instr(plan' in sql else None)
    try:
        # The other pair's game is not in this pass, so nothing asks about it.
        assert set(c.pairs_apart([left, right])) == {frozenset((left, right))}
        assert len(searched) == 1 and stopped not in searched[0]
        assert set(c.pairs_apart([left, right])) == {frozenset((left, right))}
        assert len(searched) == 1
        fail(right, left)
        assert len(registry.pair_transactions(left, right)) == 3
        assert len(searched) == 2
        # Another pair's exchange leaves this one's history as it was read.
        fail(left, stopped)
        assert len(registry.pair_transactions(right, left)) == 3
        assert len(searched) == 2
    finally:
        registry.db.set_trace_callback(None)


def test_a_worker_that_cannot_use_its_files_says_so(tmp_path, capsys):
    with pytest.raises(SystemExit) as stopped:
        link_worker.main(['--plan', str(tmp_path / 'missing.json'), '--out', str(tmp_path)])
    assert stopped.value.code == 1
    assert capsys.readouterr().err.startswith(FILE_FAILURE + ': ')


def test_a_session_that_could_not_use_its_files_has_a_named_reason():
    reason = Coordinator._generic_failure_reason({'plan': {'kind': 'cable_trade'}, 'error': WINDOWS})
    assert reason.startswith('The link cable session could not read or write its working files')
    assert 'kept their Pokémon' in reason
