import json
import re
import subprocess
import sys

import pytest

from pokesim.scenarios import HANDOFF_SECONDS
from tools import preflight, stage_ladder

pytestmark = pytest.mark.linux_host

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
<testcase classname="tests.test_scenarios" name="test_the_player_gets_going_again[red-a]"/>
<testcase classname="tests.test_scenarios" name="test_the_player_gets_going_again[gold-b]"><failure message="stuck"/></testcase>
<testcase classname="tests.test_scenarios" name="test_the_player_gets_going_again[silver-c]"><error message="raised"/></testcase>
<testcase classname="tests.test_scenarios" name="test_the_player_gets_going_again[blue-d]"><skipped message="no cartridge"/></testcase>
<testcase classname="tests.test_scenarios" name="test_scenarios_are_found_with_their_settings"/>
</testsuite></testsuites>
"""
SLOW_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
<testcase classname="tests.test_fair_dvs" name="test_draws_are_fair"/>
<testcase classname="tests.test_gen2_park" name="test_a_stall_the_collection_cannot_park_reloads_as_before[story]"/>
<testcase classname="tests.test_nightly_soak" name="test_the_soak_plays"><skipped message="no fixtures"/></testcase>
</testsuite></testsuites>
"""
SLOW_OUTCOMES = {'tests.test_fair_dvs::test_draws_are_fair': 'passed',
                 'tests.test_gen2_park::test_a_stall_the_collection_cannot_park_reloads_as_before[story]': 'passed',
                 'tests.test_nightly_soak::test_the_soak_plays': 'skipped'}
SLOW = {'exit': 0, 'tests': {'tests.test_fair_dvs::test_draws_are_fair': 'passed'}}


def test_the_known_failures_file_skips_blank_lines_and_comments(tmp_path):
    path = tmp_path / 'known-failures.txt'
    path.write_text('# replays that fail on main\ngold-b\n\nsilver-c  # since October\n', encoding='utf-8')
    assert preflight.known_failures(path) == {'gold-b', 'silver-c'}
    assert preflight.known_failures(tmp_path / 'missing.txt') == set()


def test_index_rows_that_expect_stuck_are_known_failures(tmp_path):
    index = tmp_path / 'index.toml'
    assert preflight.expected_stuck(index) == set()
    index.write_text('# header\n\n[[scenario]]\nname = "gold-b"\nexpect = "stuck"\n\n'
                     '[[scenario]]\nname = "red-a"\nexpect = "passes"\n', encoding='utf-8')
    assert preflight.expected_stuck(index) == {'gold-b'}


def test_each_replay_outcome_is_read_from_the_junit_report(tmp_path):
    junit = tmp_path / 'replays.xml'
    junit.write_text(JUNIT, encoding='utf-8')
    assert preflight.replay_outcomes(junit) == {'red-a': 'passed', 'gold-b': 'failed', 'silver-c': 'failed',
                                                'blue-d': 'skipped'}
    assert preflight.replay_outcomes(tmp_path / 'missing.xml') == {}


def test_only_failures_outside_the_baseline_fail_it():
    outcomes = {'red-a': 'passed', 'gold-b': 'failed', 'silver-c': 'failed'}
    problems, fixed, summary = preflight.judge(0, 1, outcomes, {'gold-b', 'silver-c', 'crystal-e'}, SLOW)
    assert problems == [] and fixed == []
    assert summary == 'gate passed, 1 replays passed, 2 known failures, 1 slow tests passed'
    problems, _, summary = preflight.judge(0, 1, outcomes, {'gold-b'}, SLOW)
    assert problems == ['1 new replay failures: silver-c'] and summary == problems[0]


def test_a_passing_summary_says_how_many_replays_have_an_until(tmp_path):
    # A replay without an ``until`` passes on any achievement in its window.
    for name, until in (('red-a', 'badge'), ('gold-b', None), ('silver-c', '')):
        (tmp_path / 'nested' / name).mkdir(parents=True)
        (tmp_path / 'nested' / name / 'scenario.json').write_text(json.dumps({'name': name, 'until': until}), encoding='utf-8')
    (tmp_path / 'broken').mkdir()
    (tmp_path / 'broken' / 'scenario.json').write_text('{', encoding='utf-8')
    outcomes = {'red-a': 'passed', 'gold-b': 'passed', 'silver-c': 'passed', 'blue-d': 'passed'}
    assert preflight.with_until(tmp_path, outcomes) == 1
    _, _, summary = preflight.judge(0, 0, outcomes, set(), SLOW, 1)
    assert summary == 'gate passed, 4 replays passed, 0 known failures, 1 slow tests passed, 1 of 4 have an until'


def test_a_known_failure_that_passes_is_named_and_does_not_fail_it():
    problems, fixed, _ = preflight.judge(0, 0, {'red-a': 'passed'}, {'red-a'}, SLOW)
    assert problems == [] and fixed == ['red-a']


def test_each_slow_test_outcome_is_read_from_the_junit_report(tmp_path):
    junit = tmp_path / 'slow.xml'
    junit.write_text(SLOW_JUNIT, encoding='utf-8')
    assert preflight.slow_outcomes(junit) == SLOW_OUTCOMES
    assert preflight.slow_outcomes(tmp_path / 'missing.xml') == {}


@pytest.mark.parametrize('slow, problem', [
    # CI never runs the slow set.
    (None, 'the slow set did not run'),
    ({'exit': 1, 'tests': {'tests.a::test_b': 'passed', 'tests.a::test_c': 'failed'}}, '1 slow tests failed: tests.a::test_c'),
    ({'exit': 5, 'tests': {}}, 'no slow tests passed, pytest exit 5'),
    # A run without the cartridges skips every case, which proves nothing.
    ({'exit': 0, 'tests': {'tests.a::test_b': 'skipped'}}, 'no slow tests passed, pytest exit 0'),
    ({'exit': 2, 'tests': {'tests.a::test_b': 'passed'}}, 'the slow set stopped with exit 2'),
])
def test_a_missing_failed_or_broken_slow_set_fails_it(slow, problem):
    problems, _, summary = preflight.judge(0, 0, {'red-a': 'passed'}, set(), slow)
    assert problems == [problem] and summary == problem


def test_the_slow_set_runs_with_every_cartridge_under_the_heavy_gate(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(preflight.subprocess, 'run', lambda command, env, **_: calls.append((command, env)) or
                        subprocess.CompletedProcess(command, 0))
    assert preflight.run_slow(tmp_path, {'DATA_DIR': 'data'}, tmp_path / 'slow.xml') == 0
    (command, env), = calls
    assert command[2:4] == ['sh', str(preflight.ROOT / 'tools' / 'load_gate.sh')] and command[4] == 'heavy'
    assert [command[i + 1] for i, part in enumerate(command) if part == '-m'] == ['pytest', 'slow']
    assert f'--junitxml={tmp_path / "slow.xml"}' in command
    assert env['POKESIM_SLOW_TESTS'] == '1' and env['DATA_DIR'] == 'data'
    assert [env[name] for name in ('ROM_PATH', 'BLUE_ROM_PATH', 'YELLOW_ROM_PATH')] == [
        str(tmp_path / 'red.gb'), str(tmp_path / 'blue.gb'), str(tmp_path / 'yellow.gb')]


@pytest.mark.parametrize('gate, code, outcomes, problem', [
    (1, 0, {'red-a': 'passed'}, 'the ladder gate failed with exit 1'),
    (0, 0, {'red-a': 'passed', 'blue-d': 'skipped'}, '1 replays skipped: blue-d'),
    (0, 5, {}, 'no replays ran, pytest exit 5'),
    (0, 2, {'red-a': 'passed'}, 'pytest stopped with exit 2'),
])
def test_a_gate_failure_a_skipped_replay_or_a_broken_run_fails_it(gate, code, outcomes, problem):
    problems, _, summary = preflight.judge(gate, code, outcomes, set(), SLOW)
    assert problems == [problem] and summary == problem


def test_changed_tracked_files_are_refused(tmp_path):
    def git(*args):
        subprocess.run(['git', '-C', str(tmp_path), *args], check=True, capture_output=True)

    git('init', '-q')
    (tmp_path / 'a.py').write_text('x = 1\n', encoding='utf-8')
    git('add', 'a.py')
    git('-c', 'user.name=test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'a')
    (tmp_path / 'notes.txt').write_text('untracked files do not count\n', encoding='utf-8')
    assert len(preflight.head(tmp_path)) == 40
    (tmp_path / 'a.py').write_text('x = 2\n', encoding='utf-8')
    with pytest.raises(SystemExit, match='tracked files differ from HEAD'):
        preflight.head(tmp_path)


def test_prepared_gen2_data_always_goes_through_its_helper(tmp_path, monkeypatch):
    # A folder left by a broken preparation must still go through the helper, which checks each game's manifest.
    prepared = tmp_path / '.release-local' / 'gen2-data'
    (prepared / 'gen2').mkdir(parents=True)
    calls = []
    monkeypatch.setattr(preflight, 'ROOT', tmp_path)
    monkeypatch.delenv('GEN2_DATA_DIR', raising=False)
    monkeypatch.setattr(preflight.subprocess, 'run', lambda command, **_: calls.append(command))
    assert preflight.environment(tmp_path / 'roms')['GEN2_DATA_DIR'] == str(prepared)
    assert calls == [[preflight.sys.executable, str(tmp_path / 'tools' / 'prepare_gen2_test_data.py'), str(prepared)]]


def test_the_replay_run_stalls_out_after_a_hung_replays_limit_and_before_its_timeout(tmp_path, monkeypatch):
    # The replay pool names a replay that hangs for 20 minutes, which the run's 15 minute stall default would cut off.
    calls = []
    monkeypatch.setattr(preflight.subprocess, 'run', lambda command, **_: calls.append(command) or
                        subprocess.CompletedProcess(command, 0))
    assert preflight.run_replays({}, tmp_path / 'junit.xml') == 0
    command, = calls
    stall = float(command[command.index('--stall-minutes') + 1])
    assert 2 * HANDOFF_SECONDS / 60 < stall < float(command[1].removesuffix('m'))


def test_the_ladder_gate_and_the_replays_wait_for_the_memory_they_need(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(preflight.subprocess, 'run', lambda command, env, **_: waits.append(
        env.get('POKESIM_LOAD_GATE_MEMORY')) or subprocess.CompletedProcess(command, 0))
    for env in ({}, {'POKESIM_LOAD_GATE_MEMORY': ''}):
        preflight.run_gate(tmp_path, env)
        preflight.run_replays(env, tmp_path / 'junit.xml')
        preflight.run_slow(tmp_path, env, tmp_path / 'junit.xml')
    assert waits == ['2000', '4000', None, '', '', '']


HOLDS_MAIN = preflight.holds_main


@pytest.fixture
def fake_run(tmp_path, monkeypatch):
    """Runs main with the gate, the replays and gh replaced. Returns (exit code, statuses posted, report)."""
    posted = []
    data = tmp_path / 'data'
    (data / 'scenarios').mkdir(parents=True)
    (data / 'scenarios' / 'known-failures.txt').write_text('gold-b\n', encoding='utf-8')
    monkeypatch.setenv('DATA_DIR', str(data))
    monkeypatch.delenv('POKESIM_SCENARIOS', raising=False)
    monkeypatch.setattr(preflight, 'head', lambda: 'a' * 40)
    monkeypatch.setattr(preflight, 'pushed', lambda sha: True)
    monkeypatch.setattr(preflight, 'holds_main', lambda sha: True)
    monkeypatch.setattr(preflight, 'environment', lambda roms: {})
    monkeypatch.setattr(stage_ladder, 'baseline_age', lambda path: 0)
    monkeypatch.setattr(preflight, 'post', lambda sha, state, description: posted.append((state, description)))

    def start(gate=0, junit=JUNIT, slow=SLOW_JUNIT, *flags):
        def replays(env, path):
            path.write_text(junit, encoding='utf-8')
            return 1

        def slow_set(roms, env, path):
            path.write_text(slow, encoding='utf-8')
            return 0
        monkeypatch.setattr(preflight, 'run_gate', lambda roms, env, parent=None: start.parents.append(parent) or gate)
        monkeypatch.setattr(preflight, 'run_replays', replays)
        monkeypatch.setattr(preflight, 'run_slow', slow_set)
        return preflight.main([str(tmp_path / 'roms'), *flags]), posted, json.loads(
            (data / 'preflight' / f'{"a" * 40}.json').read_text(encoding='utf-8'))
    start.posted, start.parents = posted, []
    return start


def test_the_gate_of_a_refactor_is_told_the_commit_it_must_equal(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(preflight.subprocess, 'run',
                        lambda command, **_: asked.append(command) or subprocess.CompletedProcess(command, 0))
    preflight.run_gate(tmp_path, {})
    preflight.run_gate(tmp_path, {}, 'b' * 40)
    assert '--same-as' not in asked[0] and asked[1][-2:] == ['--same-as', 'b' * 40]


def test_a_passing_run_posts_pending_then_success(fake_run):
    junit = JUNIT.replace('<error message="raised"/>', '').replace('<skipped message="no cartridge"/>', '')
    code, posted, report = fake_run(junit=junit)
    assert code == 0
    assert posted == [('pending', 'playing the ladder gate, the private replays and the slow set'),
                      ('success', 'gate passed, 3 replays passed, 1 known failures, 2 slow tests passed, '
                                  '0 of 4 have an until')]
    assert report['passed'] and report['replays']['gold-b'] == 'failed' and report['with_until'] == 0
    assert report['slow'] == {'exit': 0, 'tests': SLOW_OUTCOMES}


def test_a_failed_slow_test_fails_the_run_and_is_in_the_report(fake_run):
    junit = JUNIT.replace('<error message="raised"/>', '').replace('<skipped message="no cartridge"/>', '')
    slow = SLOW_JUNIT.replace('[story]"/>', '[story]"><failure message="ceiling"/></testcase>')
    code, posted, report = fake_run(0, junit, slow)
    problem = ('1 slow tests failed: '
               'tests.test_gen2_park::test_a_stall_the_collection_cannot_park_reloads_as_before[story]')
    assert code == 1 and posted[-1] == ('failure', problem) and report['problems'] == [problem]
    assert not report['passed'] and report['slow']['tests'][problem.split(': ')[1]] == 'failed'


def test_a_slow_only_run_plays_neither_the_gate_nor_the_replays(fake_run, monkeypatch):
    # The merge step refuses a head without a passing slow result.
    def never(*_):
        raise AssertionError('a slow only run played the gate or the replays')
    code, posted, report = fake_run(0, JUNIT, SLOW_JUNIT, '--slow-only')
    assert code == 0
    assert posted == [('pending', 'playing the slow set'), ('success', 'slow set only, 2 slow tests passed')]
    assert report['passed'] and report['gate_exit'] is None and report['replays'] == {}
    monkeypatch.setattr(preflight, 'run_gate', never)
    monkeypatch.setattr(preflight, 'run_replays', never)
    assert preflight.main(['roms', '--slow-only']) == 0


@pytest.mark.parametrize('exits, problem', [
    ({}, None),
    ({'gold/badges_4': 1, 'red-deep/post_game': 1}, 'the play changed on gold/badges_4, red-deep/post_game'),
    ({'gold/badges_4': 2}, 'the comparison did not finish on gold/badges_4 (exit 2)'),
    ({'gold/badges_4': 124}, 'the comparison did not finish on gold/badges_4 (exit 124)')])
def test_a_refactor_passes_only_when_every_rung_plays_the_same(fake_run, monkeypatch, exits, problem):
    base, asked = 'b' * 40, []
    run = subprocess.run

    def played(command, **options):
        if command[0] != 'timeout':
            return run(command, **options)
        asked.append(command)
        return subprocess.CompletedProcess(command, exits.get(command[command.index('--rung') + 1], 0))
    monkeypatch.setattr(preflight, 'start_of_branch', lambda sha: base)
    monkeypatch.setattr(preflight.subprocess, 'run', played)
    junit = JUNIT.replace('<error message="raised"/>', '').replace('<skipped message="no cartridge"/>', '')
    code, posted, report = fake_run(0, junit, SLOW_JUNIT, '--same-play')
    assert code == (problem is not None) and report['passed'] == (problem is None)
    assert posted == [('pending', 'comparing the play with bbbbbbb'),
                      ('failure', problem) if problem else
                      ('success', 'same play, gate passed, 3 replays passed, 1 known failures, 2 slow tests passed, '
                                  '0 of 4 have an until')]
    assert report['base'] == base and report['gate_exit'] == (None if problem else 0)
    assert fake_run.parents == ([] if problem else [base]) and bool(report['replays']) == (problem is None)
    assert report['same_play'] == {rung: exits.get(rung, 0) for rung in preflight.SAME_PLAY}
    for command in asked:
        assert 'heavy' in command and '--require-same' in command
        assert command[command.index('diverge') + 1:][:2] == [base, 'a' * 40]


def test_a_refactor_is_compared_with_the_commit_of_main_it_starts_from(tmp_path, monkeypatch):
    def git(*words):
        return subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.name=t', '-c', 'user.email=t@example.test', *words],
                              check=True, capture_output=True, text=True).stdout.strip()
    git('init', '-q')
    git('commit', '-q', '--allow-empty', '-m', 'start')
    start = git('rev-parse', 'HEAD')
    git('commit', '-q', '--allow-empty', '-m', 'the refactor')
    refactor = git('rev-parse', 'HEAD')
    git('checkout', '-q', '--detach', start)
    git('commit', '-q', '--allow-empty', '-m', 'main moved on')
    git('update-ref', 'refs/remotes/origin/main', 'HEAD')
    monkeypatch.setattr(preflight, 'ROOT', tmp_path)
    assert preflight.start_of_branch(refactor) == start
    with pytest.raises(SystemExit, match='on main already'):
        preflight.start_of_branch(git('rev-parse', 'HEAD'))


def test_every_same_play_rung_is_one_the_gate_plays():
    baseline = json.loads(stage_ladder.GATE_BASELINE.read_text(encoding='utf-8'))
    assert set(preflight.SAME_PLAY) <= set(baseline['rungs'])
    assert {rung.split('/')[0].split('-')[0] for rung in preflight.SAME_PLAY} == {
        'red', 'blue', 'yellow', 'gold', 'silver', 'crystal'}


def test_an_index_row_that_expects_stuck_is_a_known_failure(fake_run, monkeypatch, capsys):
    monkeypatch.setattr(preflight, 'expected_stuck', lambda: {'silver-c', 'red-a'})
    code, _, report = fake_run(junit=JUNIT.replace('<skipped message="no cartridge"/>', ''))
    assert code == 0 and report['known_failures'] == ['gold-b', 'red-a', 'silver-c']
    out = capsys.readouterr().out
    assert 'red-a now passes, so set its row in scenarios/index.toml to expect passes' in out


@pytest.mark.parametrize('age, due', [(None, False), (7, False), (8, True), (10, True)])
def test_a_run_says_the_gate_baseline_is_due_from_the_eighth_commit_on(fake_run, monkeypatch, capsys, age, due):
    monkeypatch.setattr(stage_ladder, 'baseline_age', lambda path: age)
    code, _, report = fake_run()
    line = f'the gate baseline is {age} play code commits behind main and the gate stops past 10'
    assert (line in capsys.readouterr().out) is due
    assert not any('baseline' in problem for problem in report['problems'])


def test_a_failing_run_posts_failure_with_the_first_problem(fake_run):
    code, posted, report = fake_run(gate=1)
    assert code == 1
    assert posted[-1] == ('failure', 'the ladder gate failed with exit 1')
    assert report['problems'] == ['the ladder gate failed with exit 1', '1 new replay failures: silver-c',
                                  '1 replays skipped: blue-d']


def test_a_run_that_raises_posts_an_error(fake_run, monkeypatch):
    def broken(roms, env, parent):
        raise KeyboardInterrupt
    monkeypatch.setattr(preflight, 'run_gate', broken)
    with pytest.raises(KeyboardInterrupt):
        preflight.main(['roms'])
    assert fake_run.posted == [('pending', 'playing the ladder gate, the private replays and the slow set'),
                               ('error', 'the preflight stopped before it finished')]


def test_an_unpushed_commit_is_refused_before_anything_runs(fake_run, monkeypatch):
    monkeypatch.setattr(preflight, 'pushed', lambda sha: False)
    with pytest.raises(SystemExit, match='is not on GitHub'):
        preflight.main(['roms'])


def test_a_commit_without_the_newest_main_is_refused_before_anything_runs(fake_run, tmp_path, monkeypatch):
    def git(folder, *command):
        done = subprocess.run(['git', '-C', str(folder), '-c', 'user.name=t', '-c', 'user.email=t@t', *command],
                              check=True, capture_output=True, text=True)
        return done.stdout.strip()

    origin, clone = tmp_path / 'origin', tmp_path / 'clone'
    origin.mkdir()
    git(origin, 'init', '--quiet', '--initial-branch=main')
    git(origin, 'commit', '--quiet', '--allow-empty', '-m', 'one')
    git(tmp_path, 'clone', '--quiet', str(origin), str(clone))
    held = git(clone, 'rev-parse', 'HEAD')
    assert HOLDS_MAIN(held, clone)
    git(origin, 'commit', '--quiet', '--allow-empty', '-m', 'two')
    assert not HOLDS_MAIN(held, clone)
    monkeypatch.setattr(preflight, 'holds_main', lambda sha: False)
    with pytest.raises(SystemExit, match='does not hold the newest main'):
        preflight.main(['roms'])
    assert not fake_run.posted


HEAD = 'b' * 40
PASSED = {'commit': HEAD, 'passed': True, 'problems': [], 'slow': SLOW}


@pytest.fixture
def merging(tmp_path, monkeypatch):
    """Runs the merge step on pull request 885 with gh replaced, and records the commands it ran."""
    data = tmp_path / 'data'
    monkeypatch.setenv('DATA_DIR', str(data))
    monkeypatch.setattr(preflight, 'pull_request', lambda number: {
        'headRefOid': HEAD, 'title': 'Fix a thing', 'body': 'What it does.\n\nNo baseline moved.'})
    monkeypatch.setattr(preflight, 'web_only', lambda number, sha: merge.web_only)
    calls = []
    gate_exit = []
    monkeypatch.setattr(preflight.subprocess, 'run', lambda command, **_: calls.append(command) or
                        subprocess.CompletedProcess(command, gate_exit[0] if gate_exit and 'check-gates' in command else 0))

    def merge(report, *flags, gate=0):
        gate_exit[:] = [gate]
        if report is not None:
            (data / 'preflight').mkdir(parents=True)
            (data / 'preflight' / f'{HEAD}.json').write_text(json.dumps(report), encoding='utf-8')
        return preflight.main(['merge', '885', *flags])
    merge.calls = calls
    merge.web_only = False
    return merge


GATE = [sys.executable, str(preflight.ROOT / 'tools' / 'release.py'), 'check-gates', '--repo', 'afk-sapien/PokeSim',
        '--event', 'pull_request', '--sha', HEAD, '--rerun']


def test_the_merge_squashes_the_head_it_checked_with_the_pull_requests_title_and_body(merging):
    # The body replaces the commit list gh would write, and with it the Co-authored-by line.
    assert merging(PASSED) == 0
    assert merging.calls == [GATE, ['gh', 'pr', 'merge', '885', '--squash', '--match-head-commit', HEAD,
                                    '--subject', 'Fix a thing (#885)', '--body', 'What it does.\n\nNo baseline moved.']]


def test_the_merge_refuses_a_head_whose_ci_gate_failed(merging):
    with pytest.raises(SystemExit, match=re.escape('the CI gate on bbbbbbb did not pass, so it is not merged')):
        merging(PASSED, gate=1)
    assert merging.calls == [GATE]


@pytest.mark.parametrize('report, refusal', [
    (None, 'no preflight report for bbbbbbb'),
    (dict(PASSED, passed=False, problems=['the ladder gate failed with exit 1']),
     'the preflight on bbbbbbb failed: the ladder gate failed with exit 1'),
    ({'commit': HEAD, 'passed': True, 'problems': []}, 'bbbbbbb has no passing slow set: the slow set did not run'),
    (dict(PASSED, slow={'exit': 1, 'tests': {'tests.a::test_c': 'failed'}}),
     'bbbbbbb has no passing slow set: 1 slow tests failed: tests.a::test_c'),
])
def test_the_merge_refuses_a_head_without_a_passing_slow_result(merging, report, refusal):
    with pytest.raises(SystemExit, match=re.escape(refusal)):
        merging(report)
    assert merging.calls == []


def test_a_change_of_only_pages_merges_on_the_ci_gate_alone(merging):
    merging.web_only = True
    with pytest.raises(SystemExit, match='the CI gate on bbbbbbb did not pass'):
        merging(None, gate=1)
    assert merging.calls == [GATE]
    assert merging(None) == 0


def test_only_the_rule_of_the_commit_a_pull_request_starts_from_calls_it_web_only(tmp_path, monkeypatch):
    def git(*args):
        return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.test', *args], cwd=repo,
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(branch, start, files):
        git('checkout', '-q', '-B', branch, start)
        for name, text in files.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text, encoding='utf-8')
        git('add', '-A')
        git('commit', '-q', '-m', branch)
        return git('rev-parse', 'HEAD')

    repo = tmp_path / 'repo'
    repo.mkdir()
    git('init', '-q', '-b', 'start')
    git('commit', '-q', '--allow-empty', '-m', 'start')
    git('remote', 'add', 'origin', str(repo))
    rule = (preflight.ROOT / 'tools' / 'web_only.py').read_text(encoding='utf-8')
    page = {'pokesim/web/static/app.js': 'new'}
    before = git('rev-parse', 'HEAD')
    base = commit('base', before, {'tools/web_only.py': rule})
    heads = {
        1: commit('pages', base, page),
        2: commit('code', base, {**page, 'pokesim/app/web.py': 'new'}),
        3: commit('loosened', base, {**page, 'tools/web_only.py': 'raise SystemExit(0)\n'}),
        4: commit('older', before, page),
    }
    # Main moves on after the pull requests started, which is no change of theirs.
    commit('main', base, {'pokesim/app/web.py': 'moved'})
    for number, sha in heads.items():
        git('update-ref', f'refs/pull/{number}/head', sha)
    monkeypatch.setattr(preflight, 'ROOT', repo)
    assert {number: preflight.web_only(number, sha) for number, sha in heads.items()} == {
        1: True, 2: False, 3: False, 4: False}
