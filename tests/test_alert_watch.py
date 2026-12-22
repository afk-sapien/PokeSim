"""tools/alert_watch.py hands each new main-page alert over once, and again after it clears."""
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))

import alert_watch  # noqa: E402

pytestmark = pytest.mark.linux_host


def run(monkeypatch, state, problems, command=()):
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps(problems)))
    return alert_watch.main(['alert_watch.py', str(state), *command])


def problem(key, kind='help_request', message='Wandering Training Camp asked for help.'):
    return {'key': key, 'kind': kind, 'adventure_id': 'a' * 32, 'message': message, 'since': 0}


def test_each_alert_is_handed_over_once_and_again_after_it_clears(tmp_path, monkeypatch, capsys):
    state = tmp_path / 'alerts.json'
    out = tmp_path / 'tasks.txt'
    command = [sys.executable, '-c', f'import sys; open({str(out)!r}, "a").write(sys.stdin.read() + "\\n")']
    assert run(monkeypatch, state, [problem('help:a')], command) == 0
    assert run(monkeypatch, state, [problem('help:a'), problem('trade:x', 'trade')], command) == 0
    assert run(monkeypatch, state, [], command) == 0
    assert run(monkeypatch, state, [problem('help:a')], command) == 0
    tasks = out.read_text(encoding='utf-8').splitlines()
    assert len(tasks) == 3
    assert tasks[0].startswith('PokeSim alert, help_request (adventure aaaa')
    assert 'Wandering Training Camp asked for help.' in tasks[0]
    assert 'trade' in tasks[1]


def test_an_alert_the_command_could_not_hand_over_is_tried_again(tmp_path, monkeypatch):
    state = tmp_path / 'alerts.json'
    assert run(monkeypatch, state, [problem('help:a')], [sys.executable, '-c', 'raise SystemExit(1)']) == 1
    assert json.loads(state.read_text(encoding='utf-8')) == []
    assert run(monkeypatch, state, [problem('help:a')], [sys.executable, '-c', '']) == 0
    assert json.loads(state.read_text(encoding='utf-8')) == ['help:a']


def hanging_command(out, word='trade'):
    """Records each alert it was given, then never returns for one that says `word`."""
    return [sys.executable, '-c', 'import sys, time; text = sys.stdin.read()\n'
            f'print(text, file=open({str(out)!r}, "a"), flush=True)\n'
            f'if {word!r} in text: time.sleep(60)']


def test_a_hung_hand_off_keeps_the_others_and_is_tried_again(tmp_path, monkeypatch):
    # The timed out command may have delivered its alert already, so that one can arrive twice.
    monkeypatch.setattr(alert_watch, 'HANDOVER_SECONDS', 2)
    state, out = tmp_path / 'alerts.json', tmp_path / 'tasks.txt'
    problems = [problem('help:a', message='first'), problem('trade:x', 'trade'), problem('help:b', message='last')]
    assert run(monkeypatch, state, problems, hanging_command(out)) == 1
    assert json.loads(state.read_text(encoding='utf-8')) == ['help:a', 'help:b']
    assert run(monkeypatch, state, problems, hanging_command(out)) == 1
    tasks = out.read_text(encoding='utf-8')
    assert [tasks.count(word) for word in ('first', 'last', 'alert, trade')] == [1, 1, 2]


def test_an_alert_handed_over_is_seen_even_if_the_run_is_then_stopped(tmp_path, monkeypatch):
    state = tmp_path / 'alerts.json'
    state.write_text(json.dumps(['help:old', 'help:gone']), encoding='utf-8')
    handed = []

    def stopped_at_the_second(command, **kwargs):
        handed.append(command)
        if len(handed) == 2:
            raise KeyboardInterrupt
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(alert_watch.subprocess, 'run', stopped_at_the_second)
    with pytest.raises(KeyboardInterrupt):
        run(monkeypatch, state, [problem('help:old'), problem('help:a'), problem('help:b')], ['hand-over'])
    assert json.loads(state.read_text(encoding='utf-8')) == ['help:a', 'help:old']


def test_a_save_cut_short_keeps_the_last_whole_state(tmp_path, monkeypatch):
    state = tmp_path / 'alerts.json'
    state.write_text(json.dumps(['help:a']), encoding='utf-8')
    write = Path.write_text

    def cut_short(path, content, **kwargs):
        write(path, content[:5], **kwargs)
        raise OSError('No space left on device')
    monkeypatch.setattr(Path, 'write_text', cut_short)
    with pytest.raises(OSError, match='No space'):
        run(monkeypatch, state, [problem('help:a'), problem('help:b')], ['hand-over'])
    assert json.loads(state.read_text(encoding='utf-8')) == ['help:a']


def test_hand_offs_that_all_hang_end_before_the_timer_stops_the_run(tmp_path, monkeypatch):
    unit = (TOOLS.parent / 'deploy' / 'systemd' / 'pokesim-alerts.service').read_text(encoding='utf-8')
    assert 'TimeoutStartSec=5min' in unit
    clock = [0.0]
    monkeypatch.setattr(alert_watch.time, 'monotonic', lambda: clock[0])

    def hang(command, timeout, **kwargs):
        clock[0] += timeout
        raise subprocess.TimeoutExpired(command, timeout)
    monkeypatch.setattr(alert_watch.subprocess, 'run', hang)
    state = tmp_path / 'alerts.json'
    assert run(monkeypatch, state, [problem(f'help:{n}') for n in range(50)], ['hand-over']) == 1
    # Several are tried, and a minute is left for the SSH read before them.
    assert 3 * alert_watch.HANDOVER_SECONDS <= clock[0] <= 240
    assert json.loads(state.read_text(encoding='utf-8')) == []


def test_alerts_that_keep_failing_wait_behind_the_ones_not_tried_yet(tmp_path, monkeypatch):
    clock, tried = [0.0], []
    monkeypatch.setattr(alert_watch.time, 'monotonic', lambda: clock[0])

    def slow_failure(command, input, **kwargs):
        clock[0] += 40
        tried.append(input.split()[-1])
        return subprocess.CompletedProcess(command, 0 if tried[-1] == 'good' else 1)
    monkeypatch.setattr(alert_watch.subprocess, 'run', slow_failure)
    state = tmp_path / 'alerts.json'
    bad = [problem(f'bad:{n}', message=f'bad{n}') for n in range(7)]
    problems = [*bad, problem('good', message='good')]
    assert run(monkeypatch, state, problems, ['hand-over']) == 1
    assert tried == ['bad0', 'bad1', 'bad2', 'bad3', 'bad4']
    # The app going down hides the alerts for a while and forgets nothing about them.
    assert run(monkeypatch, state, [problem('app-down', 'app_down', 'down')], ['hand-over']) == 1
    tried.clear()
    assert run(monkeypatch, state, problems, ['hand-over']) == 1
    assert tried == ['bad5', 'bad6', 'good', 'bad0', 'bad1']
    assert json.loads(state.read_text(encoding='utf-8')) == ['good']
    tried.clear()
    # One that cleared and came back is new again.
    run(monkeypatch, state, problems[:6], ['hand-over'])
    tried.clear()
    run(monkeypatch, state, problems, ['hand-over'])
    assert tried[:2] == ['bad6', 'good']


def test_a_failed_app_down_hand_off_keeps_the_earlier_alerts_seen(tmp_path, monkeypatch):
    state = tmp_path / 'alerts.json'
    state.write_text(json.dumps(['help:a']), encoding='utf-8')
    down = problem('app-down', 'app_down', 'The app is not running.')
    assert run(monkeypatch, state, [down], [sys.executable, '-c', 'raise SystemExit(1)']) == 1
    assert json.loads(state.read_text(encoding='utf-8')) == ['help:a']


def test_a_run_with_no_command_prints_alerts_but_marks_none_seen(tmp_path, monkeypatch, capsys):
    # The overnight watch runs without a command and shares the timer's state file.
    state = tmp_path / 'alerts.json'
    assert run(monkeypatch, state, [problem('help:a')]) == 0
    assert 'asked for help' in capsys.readouterr().out and not state.exists()
    out = tmp_path / 'tasks.txt'
    command = [sys.executable, '-c', f'import sys; open({str(out)!r}, "a").write(sys.stdin.read())']
    assert run(monkeypatch, state, [problem('help:a')], command) == 0
    assert 'asked for help' in out.read_text(encoding='utf-8')


def test_alerts_handed_over_before_the_app_went_down_stay_seen(tmp_path, monkeypatch):
    state = tmp_path / 'alerts.json'
    out = tmp_path / 'tasks.txt'
    command = [sys.executable, '-c', f'import sys; open({str(out)!r}, "a").write(sys.stdin.read() + "\\n")']
    run(monkeypatch, state, [problem('help:a')], command)
    run(monkeypatch, state, [problem('app-down', 'app_down', 'The app is not running.')], command)
    run(monkeypatch, state, [problem('help:a')], command)
    assert [line.split(',')[1].split()[0] for line in out.read_text(
            encoding='utf-8').splitlines()] == ['help_request', 'app_down']


@pytest.fixture
def host(tmp_path):
    """A fake ssh whose remote command prints what ANSWER says, or fails when ANSWER is empty."""
    ssh = tmp_path / 'bin' / 'ssh'
    ssh.parent.mkdir()
    ssh.write_text('#!/bin/sh\n[ -n "$ANSWER" ] || exit 255\nprintf "%s" "$ANSWER"\n', encoding='utf-8')
    ssh.chmod(0o755)

    def check(answer):
        env = {**os.environ, 'PATH': f'{ssh.parent}{os.pathsep}{os.environ["PATH"]}', 'ANSWER': answer,
               'POKESIM_WATCH_HOST': 'apphost', 'POKESIM_WATCH_APP_DIR': '/srv/app', 'POKESIM_WATCH_LOGS': str(tmp_path / 'logs')}
        env.pop('POKESIM_WATCH_ALERT_COMMAND', None)
        return subprocess.run(['bash', str(TOOLS / 'alert_watch.sh')], env=env, capture_output=True, text=True).stdout
    return check


def test_a_down_or_unreachable_app_is_one_alert_and_a_deploy_is_quiet(host):
    assert 'a deploy is running' in host('DEPLOYING')
    assert 'app_down' in host('DOWN') and 'is not running' in host('DOWN')
    assert 'alerts file cannot be read' in host('UNREADABLE')
    assert 'cannot be reached' in host('')
    assert 'asked for help' in host(json.dumps([problem('help:a')]))
