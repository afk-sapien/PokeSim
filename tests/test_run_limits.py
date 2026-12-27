"""A test run ends by itself when it stalls, runs too long or loses a worker, and says what it was running.

Each case runs pytest in a fresh process on a small test file with this repository's pytest settings and the
limits plugin (tools/run_limits.py), and checks the run ends long before its test would, or that a long setup
does not end it.
"""
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]
WAITS = 'import time\n\ndef test_quick():\n    pass\n\ndef test_waits():\n    time.sleep(300)\n'
BEFORE = 'import faulthandler\n\n' +''.join(f'def test_before_{n}():\n    pass\n\n' for n in range(3))
AFTER = ''.join(f'\ndef test_after_{n}():\n    pass\n' for n in range(3))


def run(tmp_path, source, *args):
    probe = tmp_path / 'test_probe.py'
    probe.write_text(source, encoding='utf-8')
    env = {key: value for key, value in os.environ.items()
           if key != 'PYTEST_ADDOPTS' and not key.startswith('PYTEST_XDIST')}
    env['PYTHONPATH'] = os.pathsep.join(filter(None, (str(ROOT), env.get('PYTHONPATH'))))
    began = time.monotonic()
    done = subprocess.run([sys.executable, '-m', 'pytest', '-c', str(ROOT / 'pyproject.toml'), '-p', 'tools.run_limits',
                           '-p', 'no:cacheprovider', '-q', str(probe), *args], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=150, check=False)
    return done.returncode, done.stdout + done.stderr, time.monotonic() - began


def test_every_run_has_the_limits(request):
    assert request.config.pluginmanager.has_plugin('tools.run_limits')


def test_a_run_where_no_test_finishes_ends_and_shows_what_each_worker_was_running(tmp_path):
    code, output, seconds = run(tmp_path, WAITS, '-n', '2', '--stall-minutes', '0.25')
    assert code == pytest.ExitCode.INTERRUPTED, output[-3000:]
    assert 'run limits: no test or replay finished in 0.25 minutes, so the run ends here' in output
    # A test file outside the repository has no path in its test names.
    assert re.search(r'\[gw[01]\] ::test_waits for 0\.\d minutes', output), output[-3000:]
    if hasattr(signal, 'SIGUSR1'):
        # The worker's own stack: the main process runs no test under xdist.
        assert re.search(r'test_probe\.py", line 7 in test_waits', output), output[-3000:]
    assert seconds < 100


def test_a_run_that_stalls_ends_in_one_process_too(tmp_path):
    # The stall clock starts when collection ends, so a slow start cannot fire it before ::test_waits runs.
    code, output, seconds = run(tmp_path, WAITS, '-n', '0', '--stall-minutes', '0.1', '--wall-minutes', '0')
    assert code == pytest.ExitCode.INTERRUPTED, output[-3000:]
    assert 'run limits: no test or replay finished in 0.1 minutes, so the run ends here' in output, output[-3000:]
    assert re.search(r'\[main\] ::test_waits for 0\.\d minutes', output), output[-3000:]
    assert re.search(r'test_probe\.py", line 7 in test_waits', output), output[-3000:]
    assert seconds < 100


def test_a_run_past_its_time_limit_ends(tmp_path):
    # The wall clock starts at configure, so it also ends a run hung in collection. On a slow runner it can fire
    # during collection too (the macOS Intel job of run 50289115481), so only what holds in any phase is checked.
    code, output, seconds = run(tmp_path, WAITS, '-n', '0', '--stall-minutes', '0', '--wall-minutes', '0.1')
    assert code == pytest.ExitCode.INTERRUPTED, output[-3000:]
    assert 'run limits: the run passed its 0.1 minute limit, so the run ends here' in output, output[-3000:]
    assert seconds < 100


def test_a_hung_test_fails_alone_at_its_own_time_limit(tmp_path):
    # One hung test held the whole run until the stall limit ended it. Each test now has a time limit of its own,
    # shrunk here to 2 seconds, and the tests after it on the same worker still run.
    settings = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    assert settings['tool']['pytest']['ini_options']['timeout'] > 0
    hangs = f'import time\n{BEFORE}def test_hangs():\n    time.sleep(300)\n{AFTER}'
    code, output, seconds = run(tmp_path, hangs, '-n', '1', '-o', 'timeout=2')
    assert code == pytest.ExitCode.TESTS_FAILED, output[-3000:]
    if hasattr(signal, 'SIGALRM'):
        assert re.search(r'\b1 failed, 6 passed in ', output), output[-3000:]
        assert 'Timeout (>2.0s) from pytest-timeout' in output, output[-3000:]
    else:
        # Windows has no SIGALRM, so pytest-timeout ends the worker, and a worker that crashes is not replaced.
        # The run still ends at the hung test's own limit and names it.
        assert "crashed while running '::test_hangs'" in output, output[-3000:]
    assert seconds < 100


def test_a_test_that_fakes_the_clock_does_not_trip_the_limits(tmp_path):
    # Some tests replace the time module's clock and sleep. In one process the limits share that module.
    fakes = ('import threading, time\n\ndef test_fakes(monkeypatch):\n    clock = [1e9]\n'
             "    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])\n"
             "    monkeypatch.setattr(time, 'sleep', lambda seconds: clock.__setitem__(0, clock[0] + seconds))\n"
             '    threading.Event().wait(3)\n')
    code, output, _ = run(tmp_path, fakes, '-n', '0', '--stall-minutes', '1', '--wall-minutes', '1')
    assert code == pytest.ExitCode.OK, output[-3000:]
    assert 'run limits' not in output


@pytest.mark.parametrize('workers', ('0', '1'))
def test_a_long_setup_does_not_end_the_run(tmp_path, workers):
    # The private replays play in one module fixture's setup of about 11 minutes. pytest's timeout for one test,
    # shrunk here to 2 seconds, may print the stacks but must leave the run going.
    slow = ("import time\n\nimport pytest\n\n@pytest.fixture(scope='module')\ndef slow():\n    time.sleep(4)\n\n"
            'def test_first(slow):\n    pass\n\ndef test_second(slow):\n    pass\n')
    code, output, _ = run(tmp_path, slow, '-n', workers, '-o', 'faulthandler_timeout=2')
    assert code == pytest.ExitCode.OK, output[-3000:]
    assert re.search(r'\b2 passed in ', output), output[-3000:]


@pytest.mark.parametrize('workers', ('0', '1'))
def test_replays_finishing_inside_one_setup_keep_the_run_going(tmp_path, workers):
    # Every private replay plays in one fixture's setup, so a slow night had no finished test for 15 minutes
    # and the run ended although it was still working. One that stops finishing replays still ends the run.
    batch = ("import time\n\nimport pytest\n\nfrom tools import run_limits\n\n@pytest.fixture(scope='module')\n"
             'def replays():\n    for _ in range(12):\n        time.sleep(1)\n        run_limits.progress()\n{hang}\n'
             'def test_replay(replays):\n    pass\n')
    limit = ('-n', workers, '--stall-minutes', '0.1')
    code, output, _ = run(tmp_path, batch.format(hang=''), *limit)
    assert code == pytest.ExitCode.OK, output[-3000:]
    assert 'run limits' not in output, output[-3000:]
    code, output, seconds = run(tmp_path, batch.format(hang='    time.sleep(300)\n'), *limit)
    assert code != pytest.ExitCode.OK and seconds < 100
    assert 'run limits: no test or replay finished in 0.1 minutes' in output, output[-3000:]


@pytest.mark.parametrize('workers', ('0', '2'))
def test_a_slow_collection_does_not_end_the_run(tmp_path, workers):
    # The stall clock started when pytest did, so a runner slower to collect than the stall limit ended the run
    # before its first test (PR 940's macOS Intel job). The clock now starts when collection ends.
    slow = 'import time\n\ntime.sleep(10)\n\ndef test_quick():\n    pass\n'
    code, output, _ = run(tmp_path, slow, '-n', workers, '--stall-minutes', '0.1')
    assert code == pytest.ExitCode.OK, output[-3000:]
    assert 'run limits' not in output, output[-3000:]


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows reports an access violation')
def test_a_worker_that_segfaults_ends_the_run_with_its_text_and_its_last_tests(tmp_path):
    code, output, seconds = run(tmp_path, f'{BEFORE}def test_dies():\n    faulthandler._sigsegv()\n{AFTER}', '-n', '1')
    assert code == pytest.ExitCode.TESTS_FAILED, output[-3000:]
    assert 'Fatal Python error: Segmentation fault' in output, output[-3000:]
    assert "worker 'gw0' crashed while running '::test_dies'" in output
    # No worker takes gw0's place, so the three tests after it never run.
    assert re.search(r'\b1 failed, 3 passed in ', output), output[-3000:]
    assert re.search(r'run limits: gw0 went down\. The last 3 tests it finished, oldest first:\s+'
                     r'::test_before_0\s+::test_before_1\s+::test_before_2\s', output), output[-3000:]
    assert 'run limits: 3 of 7 tests did not run, since gw0 went down' in output, output[-3000:]
    assert seconds < 100
