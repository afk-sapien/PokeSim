"""tools/nightly_tests.sh's suite step, run on a copy of its scripts with a fake uv that plays no test."""
import os
import shutil
import subprocess
import sys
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
  *main_checks.py*) printf '%s' "${FAKE_MAIN_CHECKS:-}"; exit "${FAKE_MAIN_CHECKS_EXIT:-0}" ;;
  *pytest*) printf '%s' "$FAKE_PYTEST"; exit 1 ;;
  'run -q --locked python -c '*) shift 4; exec "$FAKE_PYTHON" "$@" ;;
esac
'''


def suite(tmp_path, **extra):
    """Runs the suite step from tmp_path/clone with the extra environment and returns the lines of its
    verdict file, uv's calls and the step's exit code."""
    clone = tmp_path / 'clone'
    (clone / 'tools').mkdir(parents=True, exist_ok=True)
    for name in ('nightly_tests.sh', 'load_gate.sh', 'preflight.py'):
        shutil.copy(ROOT / 'tools' / name, clone / 'tools' / name)
    (tmp_path / 'bin').mkdir()
    (tmp_path / 'bin' / 'uv').write_text(UV, encoding='utf-8')
    (tmp_path / 'bin' / 'uv').chmod(0o755)
    (tmp_path / 'roms').mkdir()
    (tmp_path / 'roms' / 'red.gb').write_bytes(b'')
    (tmp_path / 'data' / 'scenarios').mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PATH=f'{tmp_path / "bin"}{os.pathsep}{os.environ["PATH"]}',
               FAKE_UV_CALLS=str(tmp_path / 'uv.txt'), FAKE_PYTEST=PYTEST, FAKE_PYTHON=sys.executable,
               POKESIM_NIGHTLY_ENV=str(tmp_path / 'none.env'), POKESIM_NIGHTLY_RESULTS=str(tmp_path / 'results'),
               POKESIM_NIGHTLY_DAY='day', POKESIM_NIGHTLY_ROMS=str(tmp_path / 'roms'),
               POKESIM_NIGHTLY_DATA=str(tmp_path / 'data'), POKESIM_NIGHTLY_SCENARIOS=str(tmp_path / 'data' / 'scenarios'),
               POKESIM_LOAD_GATE=str(tmp_path / 'gate'), POKESIM_LOAD_GATE_HEAVY='1')
    env.update(extra)
    done =subprocess.run(['bash', str(clone / 'tools' / 'nightly_tests.sh'), 'suite'], env=env, check=False,
                          timeout=60)
    return ((tmp_path / 'results' / 'day.txt').read_text(encoding='utf-8').splitlines(),
            (tmp_path / 'uv.txt').read_text(encoding='utf-8').splitlines(), done.returncode)


def known_gold_b(tmp_path):
    (tmp_path / 'data' / 'scenarios').mkdir(parents=True)
    (tmp_path / 'data' / 'scenarios' / 'known-failures.txt').write_text('gold-b  # since today\n', encoding='utf-8')


def test_the_suite_lets_the_helper_check_gen2_data_it_already_has(tmp_path):
    # A folder left by an older or broken preparation must still go through the helper, which checks each
    # game's manifest and prepares the data again when it fails.
    (tmp_path / 'clone' / '.release-local' / 'gen2-data' / 'gen2').mkdir(parents=True)
    _, calls, _ = suite(tmp_path)
    assert 'run -q --locked python tools/prepare_gen2_test_data.py .release-local/gen2-data' in calls


@pytest.mark.parametrize('listed', ['clone/scenarios/index.toml', 'data/scenarios/known-failures.txt'])
def test_a_replay_in_the_preflight_baseline_is_a_known_failure(tmp_path, listed):
    # The nightly reads the set tools/preflight.py reads: known-failures.txt and the index rows that expect stuck.
    (tmp_path / listed).parent.mkdir(parents=True)
    (tmp_path / listed).write_text('[[scenario]]\nname = "gold-b"\nexpect = "stuck"\n' if listed.endswith('.toml')
                                   else 'gold-b  # since today\n', encoding='utf-8')
    verdict, calls, code = suite(tmp_path)
    assert verdict[0].endswith(': 9 passed, only the known 1 failed')
    assert 'run -q --locked python tools/main_checks.py' in calls
    assert code == 0


@pytest.mark.parametrize('found, exit_code, red', [
    ('tests (3.12) passed only on a rerun, attempt 2 of ci.yml run 4 on main at ccccccc.\n'
     'ci gate is red on main at bbbbbbb: failure in schedule run 3.\n', 1,
     'tests (3.12) passed only on a rerun, attempt 2 of ci.yml run 4 on main at ccccccc. '
     'ci gate is red on main at bbbbbbb: failure in schedule run 3.'),
    ('', 2, 'could not read the required checks on main, see the log.'),
])
def test_a_red_main_joins_the_verdict_line_and_fails_the_night(tmp_path, found, exit_code, red):
    # A job that passes only on the rerun keeps the gate green, so the night is the one place it shows.
    # The verdict's first line is what the notify command sends.
    known_gold_b(tmp_path)
    verdict, _, code = suite(tmp_path, FAKE_MAIN_CHECKS=found, FAKE_MAIN_CHECKS_EXIT=str(exit_code))
    assert verdict[0].endswith(f': 9 passed, only the known 1 failed | RED MAIN {red}')
    assert code == 1


def test_a_red_main_rides_along_when_the_run_breaks(tmp_path):
    verdict, _, code = suite(tmp_path, FAKE_MAIN_CHECKS='ci gate is red on main at bbbbbbb: failure in push run 3.\n',
                             FAKE_MAIN_CHECKS_EXIT='1', POKESIM_NIGHTLY_ROMS=str(tmp_path / 'no-roms'))
    assert 'NEW FAILURES (the run broke: no ROM folder' in verdict[0]
    assert verdict[0].endswith('| RED MAIN ci gate is red on main at bbbbbbb: failure in push run 3.')
    assert code == 1
