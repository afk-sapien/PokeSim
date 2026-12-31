import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

pytestmark = pytest.mark.linux_host

ROOT = Path(__file__).resolve().parents[1]
UV = '''#!/bin/sh
printf '%s | UV_OFFLINE=%s\\n' "$*" "${UV_OFFLINE:-}" >>"$FAKE_UV_CALLS"
case "$*" in
  *' sync '*) [ -z "${FAKE_SYNC_ERROR:-}" ] || { printf '%s\\n' "$FAKE_SYNC_ERROR" >&2; exit 2; } ;;
  *pytest*)
    printf '%s: %s\\n' "${TMPDIR:-}" "$(ls "${TMPDIR:-/dev/null/none}" 2>/dev/null)" >>"${FAKE_UV_CALLS%/*}/tmpdir.txt"
    echo '9 passed in 1.00s' ;;
esac
'''
GIT = '''#!/bin/sh
case "$*" in
  *' fetch '*) if [ -n "${FAKE_FETCH_ERROR:-}" ]; then printf '%s\\n' "$FAKE_FETCH_ERROR" >&2; exit 128; fi ;;
esac
exec REAL_GIT "$@"
'''
# What git and uv print with no network.
FETCH_OFFLINE = ("fatal: unable to access 'https://github.com/afk-sapien/PokeSim.git/': Failed to connect to "
                 'github.com port 443 after 134 ms: Could not connect to server')
SYNC_OFFLINE = '''error: Failed to generate package metadata for `pyboy-rs==0.2.0 @ direct+https://github.com/afk-sapien/pyboy-rs/releases/download/v0.2.0/pyboy_rs-0.2.0-cp311-abi3-macosx_10_12_x86_64.whl`
  Caused by: Request failed after 3 retries
  Caused by: tcp connect error
  Caused by: Network is unreachable (os error 101)'''


def tool(folder, name, text):
    (folder / name).write_text(text, encoding='utf-8')
    (folder / name).chmod(0o755)


def watch(tmp_path, **extra):
    """Runs the watch on local clones with the extra environment. Returns (log lines, uv's calls, exit code)."""
    for name in ('core-src', 'pokesim-src'):
        repo = tmp_path / name
        repo.mkdir()
        (repo / 'README.md').write_text(name, encoding='utf-8')
        for args in (['init', '-q', '-b', 'main'], ['add', 'README.md'],
                     ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'one']):
            subprocess.run(['git', '-C', str(repo), *args], check=True)
        subprocess.run(['git', 'clone', '-q', str(repo), str(tmp_path / name.removesuffix('-src'))], check=True)
    bin_ = tmp_path / 'bin'
    bin_.mkdir()
    tool(bin_, 'uv', UV)
    tool(bin_, 'git', GIT.replace('REAL_GIT', shutil.which('git')))
    tool(bin_, 'ssh', '#!/bin/sh\nexit 0\n')
    tool(bin_, 'free', '#!/bin/sh\necho "Mem: 30985 0 0 0 0 ${FAKE_AVAILABLE_MB:-16000}"\n')
    # No dev instance: the unit is not loaded, so the tests run at origin/main and no quality hunt is read.
    tool(bin_, 'systemctl', '#!/bin/sh\nexit 0\n')
    (tmp_path / 'data' / 'scenarios').mkdir(parents=True)
    (tmp_path / 'shortcuts').mkdir()
    (tmp_path / 'shortcuts' / 'shortcuts.json').write_text('{}', encoding='utf-8')
    # The nightly runs this suite with UV_OFFLINE=1 after its own sync. The watch's own timer never sets it,
    # so the watch here starts without it too.
    inherited = {key: value for key, value in os.environ.items() if key != 'UV_OFFLINE'}
    env = dict(inherited, PATH=f'{bin_}{os.pathsep}{os.environ["PATH"]}', FAKE_UV_CALLS=str(tmp_path / 'uv.txt'),
               POKESIM_WATCH_HOST='host', POKESIM_WATCH_CORE=str(tmp_path / 'core'),
               POKESIM_WATCH_POKESIM=str(tmp_path / 'pokesim'), POKESIM_WATCH_DEPLOYED=str(tmp_path / 'deployed'),
               POKESIM_WATCH_DATA=str(tmp_path / 'data'), POKESIM_WATCH_ROMS=str(tmp_path / 'roms'),
               POKESIM_CORE_SHORTCUT_STATES=str(tmp_path / 'shortcuts'), POKESIM_WATCH_LOGS=str(tmp_path / 'logs'),
               POKESIM_LOAD_GATE=str(tmp_path / 'gate'), POKESIM_WATCH_ALERT_COMMAND='cat >/dev/null',
               POKESIM_TEST_CGROUP=str(tmp_path / 'no-limit'), **extra)
    done = subprocess.run(['bash', str(ROOT / 'tools' / 'overnight_watch.sh')], env=env, check=False, timeout=60)
    log = next((tmp_path / 'logs').glob('*.log')).read_text(encoding='utf-8').splitlines()
    calls = tmp_path / 'uv.txt'
    return log, calls.read_text(encoding='utf-8').splitlines() if calls.exists() else [], done.returncode


def test_each_test_step_syncs_once_and_runs_offline_after(tmp_path):
    # uv run --locked asks GitHub again for every platform's pyboy-rs wheel once its cached copy goes stale.
    log, calls, code = watch(tmp_path)
    assert calls == [
        f'--directory {tmp_path / "core"} sync -q --locked --extra dev --extra emulator | UV_OFFLINE=',
        'run -q --locked --extra dev --extra emulator pytest -q -rs -p no:cacheprovider tests/test_real_roms.py'
        ' | UV_OFFLINE=1',
        f'--directory {tmp_path / "deployed"} sync -q --locked --extra dev | UV_OFFLINE=',
        'run -q --locked python tools/prepare_gen2_test_data.py .release-local/gen2-data | UV_OFFLINE=1',
        'run -q --locked --extra dev pytest -q -rfE --tb=short -p no:cacheprovider --ignore=tests/browser -n 5'
        ' | UV_OFFLINE=1',
    ]
    assert log[-1] == '== passed'
    assert code == 0


@pytest.mark.parametrize('killed', [False, True])
def test_the_tests_wait_for_a_deploy_and_run_once_it_is_over_or_died(tmp_path, killed):
    (tmp_path / 'gate').mkdir()
    deploy = subprocess.Popen(['flock', '-o', str(tmp_path / 'gate' / 'deploy'), 'sleep', '50' if killed else '3'])
    if killed:
        threading.Timer(3, deploy.kill).start()
    log, calls, code = watch(tmp_path, POKESIM_WATCH_GATE_WAIT='40')
    assert '-- a deploy is under way, so the tests wait for it' in log
    assert len([call for call in calls if ' pytest ' in call]) == 2 and log[-1] == '== passed' and code == 0
    deploy.wait()


def test_a_night_whose_wait_ends_in_a_deploy_leaves_the_tests_out_and_says_so(tmp_path):
    (tmp_path / 'gate').mkdir()
    deploy = subprocess.Popen(['flock', '-o', str(tmp_path / 'gate' / 'deploy'), 'sleep', '50'])
    try:
        log, calls, code = watch(tmp_path, POKESIM_WATCH_GATE_WAIT='4')
    finally:
        deploy.kill()
    assert not [call for call in calls if ' pytest ' in call]
    assert log[-1] == '== a deploy went first, tests not run: core pokesim' and code == 0
    assert not [line for line in log if line.startswith('== FAILED')]


def test_a_night_without_the_memory_for_two_workers_leaves_the_suite_out_and_says_so(tmp_path):
    log, calls, code = watch(tmp_path, FAKE_AVAILABLE_MB='8700', POKESIM_TEST_MEMORY_WAIT='0')
    assert not [call for call in calls if '--ignore=tests/browser' in call]
    assert log[-1] == '== too little memory, tests not run: pokesim'
    assert not [line for line in log if line.startswith('== FAILED')]
    assert code == 1


def test_the_suites_test_files_go_to_a_fresh_folder_on_disk(tmp_path):
    # /tmp is held in memory on the test machine, so test files there count against the run.
    folder = tmp_path / 'deployed-tmp'
    folder.mkdir()
    (folder / 'left-by-the-night-before').write_bytes(b'')
    watch(tmp_path)
    assert (tmp_path / 'tmpdir.txt').read_text(encoding='utf-8').splitlines()[-1] == f'{folder}: '
    assert not folder.exists()


@pytest.mark.parametrize('fetch', [FETCH_OFFLINE, ''], ids=['fetch-and-sync', 'sync-only'])
def test_a_night_without_network_runs_no_tests_and_says_so(tmp_path, fetch):
    # The app check needs no network outside the house.
    log, calls, code = watch(tmp_path, FAKE_FETCH_ERROR=fetch, FAKE_SYNC_ERROR=SYNC_OFFLINE)
    assert not [call for call in calls if call.startswith('run ')]
    assert log[-1] == '== no network, tests not run: core pokesim'
    assert not [line for line in log if line.startswith('== FAILED')]
    assert ('-- no network, so the PokeSim clone stays at' in '\n'.join(log)) == bool(fetch)
    assert code == 1


def test_a_sync_that_breaks_for_another_reason_still_fails_the_night(tmp_path):
    log, calls, code = watch(tmp_path, FAKE_SYNC_ERROR='error: The lockfile at `uv.lock` needs to be updated, '
                                                     'but `--locked` was provided.')
    assert not [call for call in calls if call.startswith('run ')]
    assert log[-1] == '== FAILED: core pokesim'
    assert code == 1
