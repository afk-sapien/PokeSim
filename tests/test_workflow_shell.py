"""A workflow step that pipes a test run into a log must still fail when the tests fail, and the main rerun
step must tell a job that never got a runner from one that ran and failed."""
import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
# How GitHub runs a step's script on Linux: an unnamed shell is `bash -e {0}`, `bash` adds pipefail.
SHELLS = {None: ['bash', '-e'], 'bash': ['bash', '--noprofile', '--norc', '-eo', 'pipefail']}


def step(workflow, name):
    jobs = yaml.safe_load((ROOT / '.github/workflows' / workflow).read_text(encoding='utf-8'))['jobs']
    return next(step for job in jobs.values() for step in job.get('steps', []) if step.get('name') == name)


@pytest.mark.linux_host
@pytest.mark.parametrize('workflow', ['ci.yml', 'pokecore-release.yml'])
def test_the_pokecore_suite_step_fails_when_a_test_fails(workflow, tmp_path):
    found = step(workflow, 'Run the pokecore suite without silent skips')
    tools = tmp_path / 'bin'
    tools.mkdir()
    # A pytest run with one failure and no skips, which the skip check alone lets through.
    uv = tools / 'uv'
    uv.write_text('#!/bin/sh\necho "1 failed, 40 passed in 0.50s"\nexit 1\n', encoding='utf-8')
    uv.chmod(0o755)
    script = tmp_path / 'step.sh'
    script.write_text(found['run'], encoding='utf-8')
    env = {**os.environ, 'PATH': f'{tools}{os.pathsep}{os.environ["PATH"]}', 'RUNNER_TEMP': str(tmp_path)}
    result = subprocess.run([*SHELLS[found.get('shell')], str(script)], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode != 0, result.stdout


def job(name, conclusion, runner='GitHub Actions 1', steps=3):
    return {'name': name, 'conclusion': conclusion, 'runner_name': runner,
            'steps': [{'number': n + 1} for n in range(steps)]}


NO_RUNNER = job('native tests (macos-15, 1/2)', 'cancelled', runner='', steps=0)
RAN = job('native tests (ubuntu-latest, 1/2)', 'failure')
GATE = job('install gate', 'failure')
PASSED = job('install', 'success')


def rerun_step(failed, attempt, tmp_path, event=None):
    """Run the rerun step on a failed attempt and return the gh calls it made past reading the jobs."""
    found = yaml.safe_load((ROOT / '.github/workflows/rerun-failed-main.yml').read_text(encoding='utf-8'))
    # The step holds the whole attempt rule, so the job runs on every failed attempt that asks for it.
    assert 'if' not in found['jobs']['rerun']
    # The input defaults to push, so the CI gate, which never passes it, keeps the push rule.
    assert found[True]['workflow_dispatch']['inputs']['event']['default'] == 'push'
    found = found['jobs']['rerun']['steps'][0]
    assert found['env']['EVENT'] == '${{ inputs.event }}'
    tools = tmp_path / 'bin'
    tools.mkdir()
    # The gate fails whenever a job it waits on fails, and a passed job is no failure.
    (tmp_path / 'jobs.json').write_text(json.dumps({'jobs': [*failed, GATE, PASSED]}), encoding='utf-8')
    gh = tools / 'gh'
    gh.write_text('#!/bin/sh\nif [ "$1" = api ]; then cat "$JOBS"; else echo "$@" >> "$CALLS"; fi\n', encoding='utf-8')
    gh.chmod(0o755)
    script = tmp_path / 'step.sh'
    script.write_text(found['run'], encoding='utf-8')
    env = {**os.environ, 'PATH': f'{tools}{os.pathsep}{os.environ["PATH"]}', 'JOBS': str(tmp_path / 'jobs.json'),
           'CALLS': str(tmp_path / 'calls'), 'GITHUB_STEP_SUMMARY': str(tmp_path / 'summary'),
           'GITHUB_REPOSITORY': 'owner/repo', 'RUN': '7', 'ATTEMPT': str(attempt), 'NAME': 'CI', 'SHA': 'abc',
           'EVENT': event or 'push'}
    result = subprocess.run([*SHELLS[found.get('shell')], str(script)], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return (tmp_path / 'calls').read_text(encoding='utf-8') if (tmp_path / 'calls').exists() else ''


@pytest.mark.linux_host
@pytest.mark.parametrize('failed, attempt, reruns', [
    # A job GitHub found no runner for is tried again, up to three times.
    ([NO_RUNNER], 1, True), ([NO_RUNNER, NO_RUNNER], 3, True), ([NO_RUNNER], 4, False),
    # A job that ran and failed gets one rerun, also beside a job that never got a runner.
    ([RAN], 1, True), ([RAN], 2, False), ([NO_RUNNER, RAN], 1, True), ([NO_RUNNER, RAN], 2, False),
])
def test_rerun_failed_main_retries_only_jobs_that_never_got_a_runner(failed, attempt, reruns, tmp_path):
    # The run asks from its gate, so the step waits for it to finish before reading its jobs.
    assert rerun_step(failed, attempt, tmp_path) == ('run watch 7 --repo owner/repo --interval 10\n'
                                                     + ('run rerun 7 --failed --repo owner/repo\n' if reruns else ''))


@pytest.mark.linux_host
@pytest.mark.parametrize('failed, attempt, reruns', [
    # A nightly run whose macOS job never got a runner is tried once more, and only once.
    ([NO_RUNNER], 1, True), ([NO_RUNNER], 2, False),
    # A nightly job that ran and failed is a real failure and stays failed, also beside one with no runner.
    ([RAN], 1, False), ([NO_RUNNER, RAN], 1, False),
])
def test_rerun_failed_main_retries_a_scheduled_run_once_only_when_no_job_ran(failed, attempt, reruns, tmp_path):
    assert rerun_step(failed, attempt, tmp_path, event='schedule') == (
        'run watch 7 --repo owner/repo --interval 10\n'
        + ('run rerun 7 --failed --repo owner/repo\n' if reruns else ''))
