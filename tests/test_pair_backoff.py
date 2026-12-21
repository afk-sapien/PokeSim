"""Two adventures whose link cable sessions keep failing stop trying each other for a while (#960)."""
import time

import pytest

from pokesim.app.coordinator import FAILURE_BACKOFF_SECONDS, Coordinator, failure_backoff, pair_backoff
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


def test_a_worker_that_cannot_use_its_files_says_so(tmp_path, capsys):
    with pytest.raises(SystemExit) as stopped:
        link_worker.main(['--plan', str(tmp_path / 'missing.json'), '--out', str(tmp_path)])
    assert stopped.value.code == 1
    assert capsys.readouterr().err.startswith(FILE_FAILURE + ': ')


def test_a_session_that_could_not_use_its_files_has_a_named_reason():
    reason = Coordinator._generic_failure_reason({'plan': {'kind': 'cable_trade'}, 'error': WINDOWS})
    assert reason.startswith('The link cable session could not read or write its working files')
    assert 'kept their Pokémon' in reason
