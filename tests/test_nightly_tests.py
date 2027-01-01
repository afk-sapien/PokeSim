import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.linux_host

ROOT = Path(__file__).resolve().parents[1]
# What pytest prints for a run with one failed replay.
PYTEST = '''short test summary info
FAILED tests/test_scenarios.py::test_the_player_gets_going_again[gold-b] - stuck
1 failed, 9 passed in 1.00s
'''
UV = '''#!/bin/sh
printf '%s\\n' "$*" >>"$FAKE_UV_CALLS"
case "$*" in
  *' sync '*) [ -z "${FAKE_SYNC_ERROR:-}" ] || { printf '%s\\n' "$FAKE_SYNC_ERROR" >&2; exit 2; } ;;
  *nightly_soak.py*)
    printf 'GEN2_DATA_DIR=%s\\n' "$GEN2_DATA_DIR" >>"$FAKE_UV_CALLS"
    printf 'UV_OFFLINE=%s\\n' "${UV_OFFLINE:-}" >>"$FAKE_UV_CALLS"
    if [ -n "${FAKE_SOAK_READY:-}" ]; then
      trap 'printf "%s\\\\n" " | SOAK BROKE stopped from outside"; exit 1' TERM
      : >"$FAKE_SOAK_READY"
      sleep 30 & wait
    fi
    printf '%s' "${FAKE_SOAK:-}"; exit "${FAKE_SOAK_EXIT:-0}" ;;
  *main_checks.py' --wait'*) printf '%s' "${FAKE_LATER_CHECKS:-}"; exit "${FAKE_LATER_CHECKS_EXIT:-0}" ;;
  *main_checks.py*) printf '%s' "${FAKE_MAIN_CHECKS:-}"; exit "${FAKE_MAIN_CHECKS_EXIT:-0}" ;;
  *pytest*)
    printf 'TMPDIR=%s\\n' "$TMPDIR" >>"$FAKE_UV_CALLS"
    ls "$TMPDIR" >>"$FAKE_UV_CALLS"
    : >"$TMPDIR/left-by-pytest"
    printf '%s' "$FAKE_PYTEST"; exit "${FAKE_PYTEST_EXIT:-1}" ;;
  'run -q --locked python -c '*) shift 4; exec "$FAKE_PYTHON" "$@" ;;
esac
'''
FREE = '''#!/bin/sh
echo '               total        used        free      shared  buff/cache   available'
echo "Mem:           30985           0           0           0           0 ${FAKE_AVAILABLE_MB:-16000}"
'''
SUITE = 'nightly day abc1234: 9 passed, none failed\nlog: day.log\n9 passed in 1.00s\n'


def scripts(tmp_path):
    """Copies the nightly scripts to tmp_path/clone with a fake uv first on PATH. Returns (clone, environment)."""
    clone = tmp_path / 'clone'
    (clone / 'tools').mkdir(parents=True, exist_ok=True)
    for name in ('nightly_tests.sh', 'load_gate.sh', 'test_workers.sh', 'preflight.py', 'nightly_soak.py'):
        shutil.copy(ROOT / 'tools' / name, clone / 'tools' / name)
    (tmp_path / 'bin').mkdir(exist_ok=True)
    (tmp_path / 'bin' / 'free').write_text(FREE, encoding='utf-8')
    (tmp_path / 'bin' / 'free').chmod(0o755)
    (tmp_path / 'bin' / 'uv').write_text(UV, encoding='utf-8')
    (tmp_path / 'bin' / 'uv').chmod(0o755)
    return clone, dict(os.environ, PATH=f'{tmp_path / "bin"}{os.pathsep}{os.environ["PATH"]}',
                       FAKE_UV_CALLS=str(tmp_path / 'uv.txt'), FAKE_PYTHON=sys.executable,
                       POKESIM_NIGHTLY_ENV=str(tmp_path / 'none.env'), POKESIM_TEST_CGROUP=str(tmp_path / 'no-limit'),
                       POKESIM_NIGHTLY_RESULTS=str(tmp_path / 'results'), POKESIM_NIGHTLY_DAY='day',
                       POKESIM_NIGHTLY_DATA=str(tmp_path / 'data'))


def outcome(tmp_path, day, done):
    """(lines of the night's verdict file, uv's calls, the step's exit code)."""
    calls = tmp_path / 'uv.txt'
    return ((tmp_path / 'results' / f'{day}.txt').read_text(encoding='utf-8').splitlines(),
            calls.read_text(encoding='utf-8').splitlines() if calls.exists() else [], done.returncode)


def suite(tmp_path, **extra):
    """Runs the suite step from tmp_path/clone with the extra environment and returns what ``outcome`` does."""
    clone, env = scripts(tmp_path)
    (tmp_path / 'roms').mkdir()
    (tmp_path / 'roms' / 'red.gb').write_bytes(b'')
    (tmp_path / 'data' / 'scenarios').mkdir(parents=True, exist_ok=True)
    env.update(FAKE_PYTEST=PYTEST, POKESIM_NIGHTLY_ROMS=str(tmp_path / 'roms'),
               POKESIM_NIGHTLY_SCENARIOS=str(tmp_path / 'data' / 'scenarios'),
               POKESIM_LOAD_GATE=str(tmp_path / 'gate'), POKESIM_LOAD_GATE_HEAVY='1')
    env.update(extra)
    done =subprocess.run(['bash', str(clone / 'tools' / 'nightly_tests.sh'), 'suite'], env=env, check=False,
                          timeout=60)
    return outcome(tmp_path, 'day', done)


def soak(tmp_path, suite_verdict=None, step='soak-play', **extra):
    """Runs a soak step after a suite that wrote ``suite_verdict`` or none, and returns what ``outcome`` does."""
    clone, env = scripts(tmp_path)
    (tmp_path / 'data' / 'speed-fixtures').mkdir(parents=True, exist_ok=True)
    (tmp_path / 'results').mkdir(exist_ok=True)
    env.update(extra)
    if suite_verdict is not None:
        (tmp_path / 'results' / f'{env["POKESIM_NIGHTLY_DAY"]}.txt').write_text(suite_verdict, encoding='utf-8')
    done = subprocess.run(['bash', str(clone / 'tools' / 'nightly_tests.sh'), step], env=env, check=False,
                          timeout=60)
    return outcome(tmp_path, env['POKESIM_NIGHTLY_DAY'], done)


def known_gold_b(tmp_path):
    (tmp_path / 'data' / 'scenarios').mkdir(parents=True)
    (tmp_path / 'data' / 'scenarios' / 'known-failures.txt').write_text('gold-b  # since today\n', encoding='utf-8')


def test_the_suite_lets_the_helper_check_gen2_data_it_already_has(tmp_path):
    # A folder left by a broken preparation must still go through the helper, which checks each game's manifest.
    (tmp_path / 'clone' / '.release-local' / 'gen2-data' / 'gen2').mkdir(parents=True)
    _, calls, _ = suite(tmp_path)
    assert 'run -q --locked python tools/prepare_gen2_test_data.py .release-local/gen2-data' in calls


@pytest.mark.parametrize('listed', ['clone/scenarios/index.toml', 'data/scenarios/known-failures.txt'])
def test_a_replay_in_the_preflight_baseline_is_a_known_failure(tmp_path, listed):
    (tmp_path / listed).parent.mkdir(parents=True)
    (tmp_path / listed).write_text('[[scenario]]\nname = "gold-b"\nexpect = "stuck"\n' if listed.endswith('.toml')
                                   else 'gold-b  # since today\n', encoding='utf-8')
    verdict, calls, code = suite(tmp_path)
    assert verdict[0].endswith(': 9 passed, only the known 1 failed')
    assert 'run -q --locked python tools/main_checks.py' in calls
    assert code == 0


RED = 'ci gate is red on main at bbbbbbb: failure in schedule run 3.'


def test_a_red_main_joins_the_verdict_line_and_fails_the_night(tmp_path):
    # A job that passes only on the rerun keeps the gate green, so the night is the one place it shows.
    # The verdict's first line is what the notify command sends.
    known_gold_b(tmp_path)
    rerun = 'tests (3.12) passed only on a rerun, attempt 2 of ci.yml run 4 on main at ccccccc.'
    verdict, calls, code = suite(tmp_path, FAKE_MAIN_CHECKS=f'{rerun}\n{RED}\n', FAKE_MAIN_CHECKS_EXIT='1')
    assert verdict[0].endswith(f': 9 passed, only the known 1 failed | RED MAIN {rerun} {RED}')
    assert code == 1 and not any('--wait' in call for call in calls)


@pytest.mark.parametrize('later, later_exit, added, failed', [
    ('', 0, '', 0),
    (RED + '\n', 1, f' | RED MAIN {RED}', 1),
    ('', 2, ' | checks on main not read', 0),
])
def test_checks_github_refused_are_read_again_after_the_tests(tmp_path, later, later_exit, added, failed):
    known_gold_b(tmp_path)
    verdict, calls, code = suite(tmp_path, FAKE_MAIN_CHECKS_EXIT='2', FAKE_LATER_CHECKS=later,
                                 FAKE_LATER_CHECKS_EXIT=str(later_exit))
    assert verdict[0].endswith(f': 9 passed, only the known 1 failed{added}')
    assert code == failed
    assert next(i for i, call in enumerate(calls) if 'main_checks.py --wait' in call) > next(
        i for i, call in enumerate(calls) if ' pytest ' in call)


def test_a_red_main_rides_along_when_the_run_breaks(tmp_path):
    verdict, _, code = suite(tmp_path, FAKE_MAIN_CHECKS='ci gate is red on main at bbbbbbb: failure in push run 3.\n',
                             FAKE_MAIN_CHECKS_EXIT='1', POKESIM_NIGHTLY_ROMS=str(tmp_path / 'no-roms'))
    assert 'NEW FAILURES (the run broke: no ROM folder' in verdict[0]
    assert verdict[0].endswith('| RED MAIN ci gate is red on main at bbbbbbb: failure in push run 3.')
    assert code == 1


@pytest.mark.parametrize('reason, limit', [('no test or replay finished in 15 minutes', 'stall'),
                                           ('the run passed its 60 minute limit', 'time')])
@pytest.mark.parametrize('failed, summary, counts', [
    ('', '9 passed, 2 skipped in 1207.69s (0:20:07)', '9 passed, none failed'),
    ('FAILED tests/test_new.py::test_new - broken\n', '1 failed, 9 passed in 1.00s',
     'NEW FAILURES tests/test_new.py::test_new'),
])
def test_a_run_ended_by_a_limit_says_so(tmp_path, reason, limit, failed, summary, counts):
    output = (f'run limits: {reason}, so the run ends here. Still running:\n  no test\n'
              f'short test summary info\n{failed}{summary}\n')
    verdict, _, code = suite(tmp_path, FAKE_PYTEST=output, FAKE_PYTEST_EXIT='2')
    assert verdict[0].endswith(f': ended by the {limit} limit ({reason}), {counts}')
    assert code == 1


@pytest.mark.parametrize('failed, counts', [
    ('FAILED tests/test_new.py::test_new - broken\n', 'NEW FAILURES tests/test_new.py::test_new'), ('', '9 passed, none failed')])
def test_a_run_that_lost_a_worker_says_how_many_tests_did_not_run(tmp_path, failed, counts):
    output = f'run limits: 2159 of 10800 tests did not run, since gw1 went down\nshort test summary info\n{failed}9 passed in 1.00s\n'
    verdict, _, code = suite(tmp_path, FAKE_PYTEST=output, FAKE_PYTEST_EXIT='1')
    assert verdict[0].endswith(f': 2159 of 10800 tests did not run, since gw1 went down, {counts}')
    assert code == 1


def test_a_run_stopped_by_something_else_is_still_broken(tmp_path):
    verdict, _, code = suite(tmp_path, FAKE_PYTEST_EXIT='2')
    assert 'NEW FAILURES (the run broke: pytest exited with 2)' in verdict[0]
    assert code == 1


@pytest.mark.parametrize('available, workers', [('16000', 5), ('11500', 4), ('8800', 2)])
def test_the_suite_starts_only_the_workers_that_fit_in_the_free_memory(tmp_path, available, workers):
    # Six workers alone fill the 8G and the swap of pokesim-tests.slice, so five is the most.
    _, calls, _ = suite(tmp_path, FAKE_AVAILABLE_MB=available)
    assert [call.split()[-1] for call in calls if ' pytest ' in call] == [str(workers)]


def limited(tmp_path, slice_mb, used_mb=0, cache_mb=0, outer_mb='max'):
    """A job's folder in a fake control group tree whose slice holds ``slice_mb``, as systemd lays it out."""
    outer = tmp_path / 'limited'
    job = outer / 'tests.slice' / 'nightly.service'
    job.mkdir(parents=True)
    for folder, most, used in ((outer, outer_mb, used_mb), (job.parent, slice_mb, used_mb), (job, 'max', 0)):
        (folder / 'memory.max').write_text(f'{most if most == "max" else most * 1048576}\n', encoding='utf-8')
        (folder / 'memory.current').write_text(f'{(used + cache_mb) * 1048576}\n', encoding='utf-8')
        (folder / 'memory.stat').write_text(f'anon 5\ninactive_file {cache_mb * 1048576}\nactive_file 7\n', encoding='utf-8')
    return str(job)


@pytest.mark.parametrize('slice_mb, used_mb, cache_mb, outer_mb, workers', [
    (8192, 0, 0, 'max', 3), (8192, 360, 0, 'max', 3), (8192, 0, 3000, 'max', 3), (8192, 1500, 0, 'max', 2),
    (20000, 0, 0, 'max', 5), (20000, 0, 0, 7000, 3)])
def test_the_workers_and_the_replays_fit_in_what_the_slice_has_left(tmp_path, slice_mb, used_mb, cache_mb, outer_mb, workers):
    # The machine has 21 GB free, but the kernel ends a worker once the slice passes its own limit.
    group = limited(tmp_path, slice_mb, used_mb, cache_mb, outer_mb)
    _, calls, _ = suite(tmp_path, FAKE_AVAILABLE_MB='21311', POKESIM_TEST_CGROUP=group)
    assert [call.split()[-1] for call in calls if ' pytest ' in call] == [str(workers)]


def test_a_suite_without_the_replays_leaves_them_no_room_in_the_slice(tmp_path):
    _, env = scripts(tmp_path)
    env.update(FAKE_AVAILABLE_MB='21311', POKESIM_TEST_CGROUP=limited(tmp_path, 8192), POKESIM_SCENARIO_TESTS='')
    done = subprocess.run(['sh', str(ROOT / 'tools' / 'test_workers.sh'), 'echo', 'pytest'], env=env,
                          check=True, capture_output=True, text=True)
    assert done.stdout == 'pytest -n 5\n'


def deploying(gate):
    """A fake deploy that holds its lock in the folder ``gate`` as a real one does."""
    gate.mkdir(exist_ok=True)
    process = subprocess.Popen(['flock', '-o', str(gate / 'deploy'), 'sh', '-c', 'echo ready; exec sleep 50'],
                               stdout=subprocess.PIPE, text=True)
    assert process.stdout.readline() == 'ready\n'
    return process


def test_a_night_with_a_deploy_runs_no_tests_and_says_so(tmp_path):
    deploy = deploying(tmp_path / 'gate')
    try:
        verdict, calls, code = suite(tmp_path, POKESIM_NIGHTLY_DEPLOY_WAIT='1')
    finally:
        deploy.kill()
    assert not [call for call in calls if ' pytest ' in call]
    assert ': a deploy went first, tests not run (one still ran after 1 seconds)' in verdict[0]
    assert code == 1


def test_a_night_runs_its_tests_once_the_deploy_died(tmp_path):
    deploy = deploying(tmp_path / 'gate')
    killer = threading.Timer(1, deploy.kill)
    killer.start()
    began = time.monotonic()
    verdict, calls, _ = suite(tmp_path, POKESIM_NIGHTLY_DEPLOY_WAIT='40')
    assert len([call for call in calls if ' pytest ' in call]) == 1 and 'tests not run' not in verdict[0]
    assert 1 <= time.monotonic() - began < 30


def test_a_deploy_that_came_while_the_night_waited_for_the_heavy_lock_goes_first(tmp_path):
    gate = tmp_path / 'gate'
    gate.mkdir()
    heavy = subprocess.Popen(['flock', '-o', str(gate / 'heavy'), 'sleep', '50'])
    deploys = []

    def deploy():
        deploys.append(deploying(gate))
        heavy.kill()
    threading.Timer(2, deploy).start()
    # Outside the heavy lock, unlike the other tests, and with no scope of its own.
    verdict, calls, code = suite(tmp_path, POKESIM_LOAD_GATE_HEAVY='', POKESIM_LOAD_GATE_SLICE='',
                                 POKESIM_NIGHTLY_DEPLOY_WAIT='5')
    deploys[0].kill()
    assert ': a deploy went first, tests not run (' in verdict[0] and code == 1
    assert not [call for call in calls if ' pytest ' in call]


@pytest.mark.parametrize('available, used', [('8700', 0), ('21311', 3000)])
def test_a_night_without_the_memory_for_two_workers_runs_no_tests_and_says_so(tmp_path, available, used):
    verdict, calls, code = suite(tmp_path, FAKE_AVAILABLE_MB=available, POKESIM_TEST_MEMORY_WAIT='0',
                                 POKESIM_TEST_CGROUP=limited(tmp_path, 8192, used))
    assert not [call for call in calls if ' pytest ' in call]
    assert ': too little memory, tests not run (' in verdict[0]
    assert code == 1


def test_the_suites_test_files_go_to_a_fresh_folder_on_disk(tmp_path):
    # /tmp is held in memory on the test machine, so test files there count against the run.
    folder = tmp_path / 'clone-tmp'
    folder.mkdir()
    (folder / 'left-by-the-night-before').write_bytes(b'')
    _, calls, _ = suite(tmp_path)
    assert f'TMPDIR={folder}' in calls
    assert 'left-by-the-night-before' not in calls
    assert not folder.exists()


GREEN = 'nightly day abc1234: 9 passed, none failed'


def test_a_soak_trip_joins_the_suites_verdict_line_and_fails_the_night(tmp_path):
    # The notify command sends the first line only, so what the soak found must ride on it.
    verdict, calls, code = soak(tmp_path, SUITE, FAKE_SOAK=' | SOAK stalled red\n', FAKE_SOAK_EXIT='1')
    results, fixtures = tmp_path / 'results', tmp_path / 'data' / 'speed-fixtures'
    assert verdict[0] == f'{GREEN} | SOAK stalled red'
    assert verdict[1:3] == ['log: day.log', '9 passed in 1.00s']
    assert verdict[-1].startswith(f'soak: {results / "day-soak.json"} at ')
    assert verdict[-1].endswith(f', log {results / "day-soak" / "soak.log"}')
    assert f'run -q --locked python tools/nightly_soak.py run --fixtures {fixtures} --results {results} --day day' in calls
    assert 'run -q --locked python tools/prepare_gen2_test_data.py .release-local/gen2-data' in calls
    assert f'GEN2_DATA_DIR={tmp_path / "clone" / ".release-local" / "gen2-data"}' in calls
    assert code == 1


@pytest.mark.parametrize('found, line', [
    ('\n', GREEN),
    (' | SOAK SHORT 600.0 of 878 game hours\n', f'{GREEN} | SOAK SHORT 600.0 of 878 game hours'),
])
def test_a_clean_or_short_soak_leaves_a_green_night_green(tmp_path, found, line):
    verdict, _, code = soak(tmp_path, SUITE, FAKE_SOAK=found)
    assert verdict[0] == line
    assert code == 0


def test_a_soak_without_a_suite_verdict_starts_the_line(tmp_path):
    verdict, _, code = soak(tmp_path, FAKE_SOAK=' | SOAK stalled red\n', FAKE_SOAK_EXIT='1')
    assert verdict[0].startswith('nightly day ')
    assert verdict[0].endswith(': no suite verdict | SOAK stalled red')
    assert len(verdict) == 2 and verdict[1].startswith('soak: ')
    assert code == 1


def test_a_second_soak_on_the_same_day_replaces_the_first(tmp_path):
    soak(tmp_path, SUITE, FAKE_SOAK=' | SOAK BROKE stopped from outside\n', FAKE_SOAK_EXIT='1')
    verdict, _, code = soak(tmp_path, FAKE_SOAK=' | SOAK stalled red\n', FAKE_SOAK_EXIT='1')
    assert verdict[0] == f'{GREEN} | SOAK stalled red'
    assert sum(line.startswith('soak: ') for line in verdict) == 1
    assert code == 1


@pytest.mark.parametrize('found, exit_code, broke', [
    ('', '2', 'nightly_soak.py exited with 2'),
    ('\n', '1', 'the soak failed but printed no verdict'),
])
def test_a_soak_that_ends_without_its_verdict_breaks_the_night(tmp_path, found, exit_code, broke):
    verdict, _, code = soak(tmp_path, SUITE, FAKE_SOAK=found, FAKE_SOAK_EXIT=exit_code)
    assert verdict[0] == f'{GREEN} | SOAK BROKE {broke}'
    assert code == 1


def test_a_missing_fixtures_folder_breaks_the_soak_before_it_plays(tmp_path):
    verdict, calls, code = soak(tmp_path, SUITE, POKESIM_NIGHTLY_SOAK=str(tmp_path / 'none'))
    assert verdict[0] == (f'{GREEN} | SOAK BROKE no fixtures folder at {tmp_path / "none"}: '
                          f'set POKESIM_NIGHTLY_SOAK or POKESIM_NIGHTLY_DATA in {tmp_path / "none.env"}')
    assert not any('nightly_soak.py' in call for call in calls)
    assert code == 1


def test_a_stop_from_outside_still_writes_the_soak_verdict(tmp_path):
    # systemd stops a service with SIGTERM to every process in it. The soak prints its verdict after that, so
    # the step must wait for it rather than die with the signal.
    clone, env = scripts(tmp_path)
    (tmp_path / 'data' / 'speed-fixtures').mkdir(parents=True)
    (tmp_path / 'results').mkdir()
    (tmp_path / 'results' / 'day.txt').write_text(SUITE, encoding='utf-8')
    ready = tmp_path / 'ready'
    env['FAKE_SOAK_READY'] = str(ready)
    step = subprocess.Popen(['bash', str(clone / 'tools' / 'nightly_tests.sh'), 'soak-play'], env=env,
                            start_new_session=True)
    try:
        deadline = time.monotonic() + 30
        while not ready.exists() and step.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready.exists()
        os.killpg(step.pid, signal.SIGTERM)
        assert step.wait(timeout=30) == 1
    finally:
        if step.poll() is None:
            os.killpg(step.pid, signal.SIGKILL)
    verdict = (tmp_path / 'results' / 'day.txt').read_text(encoding='utf-8').splitlines()
    assert verdict[0] == f'{GREEN} | SOAK BROKE stopped from outside'
    assert '-- stopped from outside' in (tmp_path / 'results' / 'day-soak' / 'soak.log').read_text(encoding='utf-8')


def test_the_soak_keeps_the_newest_reports_and_leaves_the_suites_alone(tmp_path):
    results = tmp_path / 'results'
    results.mkdir()
    (results / '2026-11-04-soak.json').write_text('{}', encoding='utf-8')
    for age, day in enumerate(['2026-11-03', '2026-11-02', '2026-11-01'], start=1):
        paths = (results / f'{day}-soak.json', results / f'{day}-soak', results / f'{day}.txt')
        paths[0].write_text('{}', encoding='utf-8')
        paths[1].mkdir()
        paths[2].write_text(SUITE, encoding='utf-8')
        when = time.time() - 86400 * age
        for path in paths:
            os.utime(path, (when, when))
    _, _, code = soak(tmp_path, SUITE, POKESIM_NIGHTLY_DAY='2026-11-04', POKESIM_NIGHTLY_KEEP='2')
    assert sorted(path.name for path in results.glob('*-soak.json')) == ['2026-11-03-soak.json', '2026-11-04-soak.json']
    assert sorted(path.name for path in results.glob('*-soak')) == ['2026-11-03-soak', '2026-11-04-soak']
    assert len(list(results.glob('2026-11-0?.txt'))) == 4
    assert code == 0


def source(tmp_path):
    """A repository whose main holds the nightly scripts. Returns main's short sha."""
    repo = tmp_path / 'src'
    (repo / 'tools').mkdir(parents=True)
    for name in ('nightly_tests.sh', 'nightly_soak.py'):
        shutil.copy(ROOT / 'tools' / name, repo / 'tools' / name)

    def git(*args):
        return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout

    git('init', '-q', '-b', 'main')
    git('add', 'tools')
    git('-c', 'user.name=test', '-c', 'user.email=test@example.com', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'main')
    return git('rev-parse', '--short=7', 'HEAD').strip()


def test_the_soak_plays_from_the_clone_moved_to_main(tmp_path):
    sha = source(tmp_path)
    night = tmp_path / 'night'
    verdict, calls, code = soak(tmp_path, SUITE, step='soak', POKESIM_NIGHTLY_REPO=str(tmp_path / 'src'),
                                POKESIM_NIGHTLY_CLONE=str(night), FAKE_SOAK='\n')
    results = tmp_path / 'results'
    assert verdict[0] == GREEN
    assert verdict[-1] == f'soak: {results / "day-soak.json"} at {sha}, log {results / "day-soak" / "soak.log"}'
    assert f'GEN2_DATA_DIR={night / ".release-local" / "gen2-data"}' in calls
    # The one uv call on the network syncs the moved clone, and every later call runs offline.
    assert calls[0] == f'--directory {night} sync -q --locked --extra dev'
    assert 'UV_OFFLINE=1' in calls
    assert code == 0


# What git and uv print with no network.
FETCH_OFFLINE = ("fatal: unable to access 'https://github.com/afk-sapien/PokeSim.git/': Failed to connect to "
                 'github.com port 443 after 134 ms: Could not connect to server')
SYNC_OFFLINE = '''error: Failed to generate package metadata for `pyboy-rs==0.2.0 @ direct+https://github.com/afk-sapien/pyboy-rs/releases/download/v0.2.0/pyboy_rs-0.2.0-cp311-abi3-macosx_10_12_x86_64.whl`
  Caused by: Request failed after 3 retries
  Caused by: tcp connect error
  Caused by: Network is unreachable (os error 101)'''
GIT = '''#!/bin/sh
case "$*" in
  *' fetch '*) if [ -n "${FAKE_FETCH_ERROR:-}" ]; then printf '%s\\n' "$FAKE_FETCH_ERROR" >&2; exit 128; fi ;;
esac
exec REAL_GIT "$@"
'''


def move(tmp_path, step, **extra):
    """Runs the run or soak step, which moves an existing clone, with a git whose fetch fails with
    FAKE_FETCH_ERROR when that is set. Returns main's short sha and what ``outcome`` does."""
    sha = source(tmp_path)
    night = tmp_path / 'night'
    subprocess.run(['git', 'clone', '-q', str(tmp_path / 'src'), str(night)], check=True)
    (tmp_path / 'bin').mkdir()
    (tmp_path / 'bin' / 'git').write_text(GIT.replace('REAL_GIT', shutil.which('git')), encoding='utf-8')
    (tmp_path / 'bin' / 'git').chmod(0o755)
    extra = dict(POKESIM_NIGHTLY_REPO=str(tmp_path / 'src'), POKESIM_NIGHTLY_CLONE=str(night), **extra)
    if step == 'soak':
        return sha, *soak(tmp_path, SUITE, step='soak', **extra)
    clone, env = scripts(tmp_path)
    done = subprocess.run(['bash', str(clone / 'tools' / 'nightly_tests.sh'), 'run'], env=dict(env, **extra),
                          check=False, timeout=60)
    return sha, *outcome(tmp_path, 'day', done)


@pytest.mark.parametrize('error, said', [
    (FETCH_OFFLINE, 'no network, tests not run (could not move the clone to origin/main)'),
    ("fatal: '/gone' does not appear to be a git repository",
     'NEW FAILURES (the run broke: could not move the clone to origin/main)'),
], ids=['no-network', 'other'])
def test_a_fetch_without_network_runs_no_tests_and_says_so(tmp_path, error, said):
    sha, verdict, calls, code = move(tmp_path, 'run', FAKE_FETCH_ERROR=error)
    assert verdict[0] == f'nightly day {sha}: {said}'
    assert calls == []
    assert code == 1


STALE_LOCK = 'error: The lockfile at `uv.lock` needs to be updated, but `--locked` was provided.'
SYNC = "could not sync the clone's environment"


@pytest.mark.parametrize('step, error, said', [
    ('run', SYNC_OFFLINE, f'nightly day {{sha}}: no network, tests not run ({SYNC})'),
    ('run', STALE_LOCK, f'nightly day {{sha}}: NEW FAILURES (the run broke: {SYNC})'),
    ('soak', SYNC_OFFLINE, f'{GREEN} | SOAK no network, not played ({SYNC})'),
    ('soak', STALE_LOCK, f'{GREEN} | SOAK BROKE {SYNC}'),
], ids=['run-no-network', 'run-other', 'soak-no-network', 'soak-other'])
def test_a_sync_without_network_runs_no_tests_and_says_so(tmp_path, step, error, said):
    # The sync is the night's one uv call on the network.
    sha, verdict, calls, code = move(tmp_path, step, FAKE_SYNC_ERROR=error)
    assert verdict[0] == said.format(sha=sha)
    assert calls == [f'--directory {tmp_path / "night"} sync -q --locked --extra dev']
    assert code == 1


def test_the_soak_waits_for_a_suite_that_still_runs_and_then_breaks(tmp_path):
    # The suite holds the nightly lock until its verdict is written, and the clone must not move under it.
    import fcntl
    (tmp_path / 'results').mkdir()
    with open(tmp_path / 'results' / '.lock', 'w', encoding='utf-8') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        verdict, calls, code = soak(tmp_path, SUITE, step='soak', POKESIM_NIGHTLY_REPO=str(tmp_path / 'src'),
                                    POKESIM_NIGHTLY_CLONE=str(tmp_path / 'night'), POKESIM_NIGHTLY_SOAK_WAIT='1')
    assert verdict[0] == f'{GREEN} | SOAK BROKE the suite still held the nightly lock after 1 seconds'
    assert not (tmp_path / 'night').exists() and calls == []
    assert code == 1


@pytest.mark.parametrize('state, age, said', [
    ('activating', 0, 'nightly day: stopped for a gate, it starts again after that'),
    # A note no stop follows, as from a notice that never went out.
    ('activating', 3600, f'{GREEN} | SOAK stalled red'),
    ('inactive', 0, f'{GREEN} | SOAK stalled red')])
def test_a_soak_stopped_for_real_work_is_no_red_night(tmp_path, state, age, said):
    clone, env = scripts(tmp_path)
    (tmp_path / 'bin' / 'systemctl').write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >>"$FAKE_SYSTEMCTL"\ncase "$*" in *show*soak*) echo {state} ;; *show*) echo inactive ;; esac\n',
        encoding='utf-8')
    (tmp_path / 'bin' / 'systemctl').chmod(0o755)
    results, told = tmp_path / 'results', tmp_path / 'told.txt'
    results.mkdir()
    (results / 'day.txt').write_text(f'{GREEN} | SOAK stalled red\n', encoding='utf-8')
    env.update(FAKE_SYSTEMCTL=str(tmp_path / 'systemctl.txt'), POKESIM_NIGHTLY_NOTIFY_COMMAND=f'cat >"{told}"')

    def call(*step):
        subprocess.run(['bash', str(clone / 'tools' / 'nightly_tests.sh'), *step], env=env, check=True, capture_output=True, timeout=60)
        return told.read_text(encoding='utf-8').strip() if told.exists() else None
    call('stop', 'a gate')
    stops = [line for line in (tmp_path / 'systemctl.txt').read_text(encoding='utf-8').splitlines() if ' stop ' in line]
    assert stops == (['--user stop pokesim-soak.service'] if state == 'activating' else [])
    if stops:
        note = results / '.stopped-for'
        os.utime(note, (time.time() - age,) * 2)
    assert call('notify') == said
    # The next failure is told as one.
    assert call('notify') == f'{GREEN} | SOAK stalled red'


def test_install_writes_the_soak_units_and_enables_nothing(tmp_path):
    clone, env = scripts(tmp_path)
    (tmp_path / 'bin' / 'systemctl').write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >>"$FAKE_SYSTEMCTL"\necho /units/pokesim-tests.slice\n', encoding='utf-8')
    (tmp_path / 'bin' / 'systemctl').chmod(0o755)
    (tmp_path / 'night' / '.git').mkdir(parents=True)
    env.update(FAKE_SYSTEMCTL=str(tmp_path / 'systemctl.txt'), XDG_CONFIG_HOME=str(tmp_path / 'config'),
               POKESIM_NIGHTLY_CLONE=str(tmp_path / 'night'))
    subprocess.run(['bash', str(clone / 'tools' / 'nightly_tests.sh'), 'install'], env=env, check=True,
                   capture_output=True, timeout=60)
    units = tmp_path / 'config' / 'systemd' / 'user'
    service = (units / 'pokesim-soak.service').read_text(encoding='utf-8').splitlines()
    assert f'ExecStart=/bin/bash "{tmp_path / "night"}/tools/nightly_tests.sh" soak' in service
    assert 'OnFailure=pokesim-nightly-failed.service' in service
    assert 'Slice=pokesim-tests.slice' in service
    # The slice holds the memory limit. A worker the kernel ends there must not end the run without a verdict.
    nightly = (units / 'pokesim-nightly.service').read_text(encoding='utf-8').splitlines()
    assert 'Slice=pokesim-tests.slice' in nightly
    assert 'OOMPolicy=continue' in nightly and 'OOMPolicy=continue' in service
    assert 'OnCalendar=*-*-* 04:00:00' in (units / 'pokesim-soak.timer').read_text(encoding='utf-8').splitlines()
    calls = (tmp_path / 'systemctl.txt').read_text(encoding='utf-8').splitlines()
    assert calls and all(call.startswith('--user show ') for call in calls)
