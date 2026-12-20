"""The overnight watch hands each test over on its first failing night, and keeps known failures quiet."""
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))

import alert_watch  # noqa: E402
import nightly_failures  # noqa: E402

PASSING = ['........................................................................ [ 99%]',
           '...                                                                      [100%]',
           '7415 passed, 112 skipped in 733.08s (0:12:13)']


def night(*tests):
    lines = ['......F.................................................................. [  1%]',
             '_____________________________ test_scene[silver] _____________________________',
             'tests/test_scenarios.py:88: in test_scene',
             'E   AssertionError: the player never got going again',
             '------------------------------ Captured log call -------------------------------',
             'ERROR    pokesim.app.registry:registry.py:429 Adventure 0f went from stopped to running, a move '
             'the lifecycle does not allow: test setup',
             '=========================== short test summary info ============================']
    lines += [f'FAILED {test} - AssertionError: the player never got going again' for test in tests]
    return lines + [f'{len(tests)} failed, 7414 passed, 112 skipped in 733.08s (0:12:13)']


def hand_over(monkeypatch, tmp_path, lines, now):
    problems = nightly_failures.failures(lines, 'c120ef6', now)
    out = tmp_path / 'handed.txt'
    out.write_text('', encoding='utf-8')
    command = [sys.executable, '-c', f'import sys; open({str(out)!r}, "a").write(sys.stdin.read() + "\\n")']
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps(problems)))
    assert alert_watch.main(['alert_watch.py', str(tmp_path / 'nightly-failures.json'), *command]) == 0
    return out.read_text(encoding='utf-8').splitlines()


def test_each_failed_or_errored_test_is_one_problem_named_with_its_night():
    now = time.mktime((2026, 12, 2, 3, 30, 0, 0, 0, -1))
    lines = night('tests/test_scenarios.py::test_scene[silver mahogany]@scenario-replays', 'tests/test_a.py::test_x')
    lines += ['FAILED tests/test_a.py::test_x', 'ERROR tests/test_b.py::test_y - fixture broke', 'ERROR tests/test_c.py']
    problems = nightly_failures.failures(lines, 'c120ef6', now)
    assert [row['key'] for row in problems] == [
        'test:tests/test_scenarios.py::test_scene[silver mahogany]@scenario-replays', 'test:tests/test_a.py::test_x',
        'test:tests/test_b.py::test_y', 'test:tests/test_c.py']
    assert problems[1]['message'] == 'tests/test_a.py::test_x fails in the nightly suite at c120ef6, first on the night of 2026-12-02.'
    assert nightly_failures.failures(PASSING, 'c120ef6', now) == []


def test_a_captured_log_error_line_is_not_a_failed_test():
    # A failure's captured log sits above the summary, and its error lines also begin with ERROR.
    lines = night('tests/test_managed_app.py::test_stop[preview]')
    log_line = next(line for line in lines if line.startswith('ERROR    pokesim.app'))
    problems = nightly_failures.failures(lines, 'c120ef6', 1.0)
    assert [row['key'] for row in problems] == ['test:tests/test_managed_app.py::test_stop[preview]']
    assert nightly_failures.failures([*PASSING[:2], log_line, PASSING[2]], 'c120ef6', 1.0) == []


def test_a_new_failure_is_handed_over_once_and_a_known_one_stays_quiet(tmp_path, monkeypatch):
    known, new = 'tests/test_scenarios.py::test_scene[silver]', 'tests/test_fair_dvs.py::test_on'
    assert len(hand_over(monkeypatch, tmp_path, night(known), 1.0)) == 1
    # The next nights: the known failure stays quiet, and the new one is handed over on its first night only.
    handed = hand_over(monkeypatch, tmp_path, night(known, new), 2.0)
    assert len(handed) == 1 and handed[0].startswith('PokeSim alert, nightly_test_failed') and new in handed[0]
    assert hand_over(monkeypatch, tmp_path, night(known, new), 3.0) == []
    # A test that passed a night is new again when it fails after that.
    assert hand_over(monkeypatch, tmp_path, night(known), 4.0) == []
    assert [new in line for line in hand_over(monkeypatch, tmp_path, night(known, new), 5.0)] == [True]


@pytest.mark.linux_host
def test_an_unset_or_failing_command_fails_the_night_and_keeps_the_test_new(tmp_path):
    # The watch's own hand-off lines, run as the watch runs them, against a night with one failing test.
    script = (TOOLS / 'overnight_watch.sh').read_text(encoding='utf-8')
    start = script.index('        failures=$(python3')
    lines = script[start:script.index('          || failed+=(handover)', start)] + '          || failed+=(handover)\n'
    failing = '\n'.join(night('tests/test_a.py::test_x')) + '\n'
    logs, handed = tmp_path / 'logs', tmp_path / 'handed.txt'
    logs.mkdir()

    def run(command, out=failing):
        body = ('failed=()\n' + lines.replace('$(git -C "$DEPLOYED" rev-parse --short HEAD)', 'c120ef6')
                + 'echo "failed: ${failed[*]}"\n')
        env = {'PATH': os.environ['PATH'], 'HERE': str(TOOLS), 'LOGS': str(logs), 'COMMAND': command, 'out': out}
        done = subprocess.run(['bash', '-c', body], env=env, text=True, capture_output=True)
        return done.stdout.splitlines()[-1].split()[1:]

    # A night with no failing test passes without a command, since there is nothing to hand over.
    assert run('', '\n'.join(PASSING) + '\n') == []
    assert run('') == ['handover']
    assert run('exit 3') == ['handover']
    assert not handed.exists()
    # Once a command takes it, the test is handed over that night, and quiet the next.
    assert run(f'cat >> {handed}') == []
    assert 'tests/test_a.py::test_x' in handed.read_text(encoding='utf-8')
    assert run(f'cat >> {handed}') == []
    assert handed.read_text(encoding='utf-8').count('tests/test_a.py::test_x') == 1
