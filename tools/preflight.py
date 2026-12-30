"""Run the local checks a pull request needs before it merges, post the result on its commit, and merge it.

CI has no cartridges or private saves. Push the branch first, then from its clean checkout run
  uv run --locked --extra dev python tools/preflight.py <cartridge folder> [--slow-only] [--no-post]
It plays `tools/stage_ladder.py gate`, every private replay and the tests marked slow, and posts the
`preflight` commit status on HEAD. A failed replay that known_replays() names is the known baseline. Any
other failed, raised or skipped replay fails the preflight. `--slow-only` plays only the slow set, for a
storage, UI, tooling or docs change. `--same-play` is for a refactor of play code. It also plays the
SAME_PLAY rungs at the commit the branch starts from and at HEAD, and any difference in what the bot saw,
decided or pressed, or in a number of the ladder gate, fails it. The result also goes to the data folder's
preflight/<commit>.json. Without GEN2_DATA_DIR the script prepares that data in .release-local/gen2-data.

  uv run --locked --extra dev python tools/preflight.py merge <pull request> [--body TEXT]
squash-merges the pull request's head only when that head's report passed with a passing slow set and its
CI runs pass `tools/release.py check-gates --event pull_request --rerun`. A change of only pages, by the rule
in tools/web_only.py that CI uses, needs no report. The subject is the pull request's
title and number, and the body is its description unless --body replaces it.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = 'afk-sapien/PokeSim'
INDEX = ROOT / 'scenarios' / 'index.toml'
CONTEXT = 'preflight'
REPLAY = 'test_the_player_gets_going_again'
GATE_TIMEOUT = '30m'
REFACTOR_GATE_TIMEOUT = '60m'
REPLAY_MINUTES = 40
SLOW_TIMEOUT = '20m'
# Free memory in MB each part waits for in the load gate, above its measured peak.
GATE_MEMORY = '2000'
REPLAY_MEMORY = '4000'
# The story and the postgame of both generations, on all six games. blue/badges_4 and yellow/badges_4 are the
# Gen I rungs that show a small change of the heal lines.
SAME_PLAY = ('red/badges_2', 'blue/badges_4', 'yellow/badges_4', 'gold/badges_4', 'silver/badges_6', 'red-deep/post_game',
             'yellow-deep/post_game', 'gold-deep/post_game', 'crystal-deep/post_game')
SAME_PLAY_MEMORY = '3000'
SAME_PLAY_TIMEOUT = '10m'
CARTRIDGES = {'ROM_PATH': 'red.gb', 'BLUE_ROM_PATH': 'blue.gb', 'YELLOW_ROM_PATH': 'yellow.gb'}


def data_dir():
    return Path(os.environ.get('DATA_DIR') or ROOT / 'data')


def scenarios_dir():
    return Path(os.environ.get('POKESIM_SCENARIOS') or data_dir() / 'scenarios')


def head(root=ROOT):
    """The commit to test, refused while tracked files differ from it."""
    changed = subprocess.run(['git', '-C', str(root), 'status', '--porcelain', '--untracked-files=no'], check=True,
                             capture_output=True, text=True).stdout.strip()
    if changed:
        raise SystemExit('tracked files differ from HEAD, so commit or drop them first. The preflight tests HEAD.')
    return subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'], check=True, capture_output=True,
                          text=True).stdout.strip()


def known_failures(path):
    if not path.exists():
        return set()
    return {line.split('#', 1)[0].strip() for line in path.read_text(encoding='utf-8').splitlines()} - {''}


def expected_stuck(index=INDEX):
    """The scenarios the tracked index expects to stay stuck. Their stall is still open."""
    if not index.exists():
        return set()
    rows = tomllib.loads(index.read_text(encoding='utf-8')).get('scenario', [])
    return {row['name'] for row in rows if row.get('expect') == 'stuck'}


def known_replays():
    """The replays whose failure is the known baseline. tools/nightly_tests.sh reads the same set."""
    return known_failures(scenarios_dir() / 'known-failures.txt') | expected_stuck()


def junit_cases(junit):
    """(case, 'passed', 'failed' or 'skipped') for each test case in a pytest JUnit report."""
    if not Path(junit).exists():
        return
    for case in ET.parse(junit).getroot().iter('testcase'):
        if case.find('failure') is not None or case.find('error') is not None:
            outcome = 'failed'
        elif case.find('skipped') is not None:
            outcome = 'skipped'
        else:
            outcome = 'passed'
        yield case, outcome


def replay_outcomes(junit):
    """{scenario: outcome}"""
    return {case.get('name')[len(REPLAY) + 1:-1]: outcome for case, outcome in junit_cases(junit)
            if case.get('name', '').startswith(f'{REPLAY}[') and case.get('name').endswith(']')}


def slow_outcomes(junit):
    """{module::name: outcome}"""
    return {f'{case.get("classname")}::{case.get("name")}': outcome for case, outcome in junit_cases(junit)}


def slow_problems(slow):
    """What keeps a slow set result from passing. ``slow`` holds the run's exit and each test's outcome,
    or is None when it did not run."""
    if slow is None:
        return ['the slow set did not run']
    failed = sorted(name for name, seen in slow['tests'].items() if seen == 'failed')
    if failed:
        return [f'{len(failed)} slow tests failed: {", ".join(failed)}']
    if 'passed' not in slow['tests'].values():
        return [f'no slow tests passed, pytest exit {slow["exit"]}']
    if slow['exit'] != 0:
        return [f'the slow set stopped with exit {slow["exit"]}']
    return []


def with_until(folder, names):
    """How many of the replayed scenarios name an until, the event they were captured for. The rest pass
    on any achievement within their quiet window, which can be routine play."""
    untils = {}
    for path in Path(folder).glob('**/scenario.json'):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        untils[data.get('name', path.parent.name)] = bool(data.get('until'))
    return sum(untils.get(name, False) for name in names)


def baseline_due():
    """A line that asks for a fresh gate baseline two commits before the gate stops on its age, or None."""
    sys.path.insert(0, str(ROOT))   # run as a script, so the tools package below resolves
    from tools import stage_ladder
    age, limit = stage_ladder.baseline_age(stage_ladder.GATE_BASELINE), stage_ladder.GATE_BASELINE_AGE
    if age is None or age < limit - 2:
        return None
    return (f'the gate baseline is {age} play code commits behind main and the gate stops past {limit}, so take a '
            'fresh one with --write-baseline as the last commit of the next bundle')


def same_play_problems(same):
    """``same`` is each rung's exit from `diverge --require-same`: 0 the same play, 1 not."""
    parted = [rung for rung, code in same.items() if code == 1]
    broken = [f'{rung} (exit {code})' for rung, code in same.items() if code not in (0, 1)]
    return ([f'the play changed on {", ".join(parted)}'] if parted else []) + (
        [f'the comparison did not finish on {", ".join(broken)}'] if broken else [])


def judge(gate_code, pytest_code, outcomes, known, slow, untils=None, same=None):
    """(problems that fail the preflight, known failures that now pass, summary for the status).
    A ``gate_code`` of None is a slow only run, which plays neither the gate nor the replays. ``slow`` is
    as in `slow_problems`, ``untils`` from `with_until` and ``same`` from `run_same_play`."""
    problems = same_play_problems(same or {})
    by = {outcome: sorted(name for name, seen in outcomes.items() if seen == outcome)
          for outcome in ('passed', 'failed', 'skipped')}
    if gate_code is not None:
        if gate_code != 0:
            problems.append(f'the ladder gate failed with exit {gate_code}')
        new = [name for name in by['failed'] if name not in known]
        if new:
            problems.append(f'{len(new)} new replay failures: {", ".join(new)}')
        if by['skipped']:
            problems.append(f'{len(by["skipped"])} replays skipped: {", ".join(by["skipped"])}')
        if not outcomes:
            problems.append(f'no replays ran, pytest exit {pytest_code}')
        elif pytest_code not in (0, 1):
            problems.append(f'pytest stopped with exit {pytest_code}')
    problems += slow_problems(slow)
    fixed = [name for name in by['passed'] if name in known]
    if problems:
        summary = problems[0]
    else:
        passed = f'{list(slow["tests"].values()).count("passed")} slow tests passed'
        if gate_code is None:
            summary = f'slow set only, {passed}'
        else:
            summary = (f'{"same play, " * bool(same)}gate passed, {len(by["passed"])} replays passed, '
                       f'{len(by["failed"])} known failures, {passed}')
        if untils is not None:
            summary += f', {untils} of {len(outcomes)} have an until'
    return problems, fixed, summary[:140]


def post(sha, state, description):
    subprocess.run(['gh', 'api', '-X', 'POST', f'repos/{{owner}}/{{repo}}/statuses/{sha}', '-f', f'state={state}',
                    '-f', f'context={CONTEXT}', '-f', f'description={description[:140]}'],
                   cwd=ROOT, check=True, stdout=subprocess.DEVNULL)


def pushed(sha):
    return subprocess.run(['gh', 'api', f'repos/{{owner}}/{{repo}}/commits/{sha}', '--silent'], cwd=ROOT,
                          check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def holds_main(sha, root=ROOT):
    """Whether ``sha`` has the newest main merged in. Without it a merge may conflict after the whole run."""
    subprocess.run(['git', '-C', str(root), 'fetch', '--quiet', 'origin', 'main'], check=True)
    return subprocess.run(['git', '-C', str(root), 'merge-base', '--is-ancestor', 'origin/main', sha],
                          check=False).returncode == 0


def refuse_unready(sha):
    if not pushed(sha):
        raise SystemExit(f'{sha[:7]} is not on GitHub, so push it first or pass --no-post')
    if not holds_main(sha):
        raise SystemExit(f'{sha[:7]} does not hold the newest main, so merge main first or pass --no-post')


def environment(roms):
    """The environment of the checks. The Gen II helper also replaces stale or broken data a run before left."""
    env = dict(os.environ, DATA_DIR=str(data_dir()), GEN2_CARTRIDGE_DIR=str(roms))
    if not env.get('GEN2_DATA_DIR'):
        prepared = ROOT / '.release-local' / 'gen2-data'
        subprocess.run([sys.executable, str(ROOT / 'tools' / 'prepare_gen2_test_data.py'), str(prepared)],
                       cwd=ROOT, check=True)
        env['GEN2_DATA_DIR'] = str(prepared)
    return env


def run_gate(roms, env, parent=None):
    """The ladder gate takes the heavy load gate itself. With a ``parent`` every number must equal that
    commit's, whose gate plays first when it left no report."""
    env = {'POKESIM_LOAD_GATE_MEMORY': GATE_MEMORY, **env}
    command = ['timeout', REFACTOR_GATE_TIMEOUT if parent else GATE_TIMEOUT, sys.executable,
               str(ROOT / 'tools' / 'stage_ladder.py'), 'gate', str(roms), str(data_dir() / 'ladder'),
               *(['--same-as', parent] if parent else [])]
    return subprocess.run(command, cwd=ROOT, env=env, check=False).returncode


def start_of_branch(sha):
    """The commit of main that ``sha`` starts from, refused when there is no change to compare."""
    base = subprocess.run(['git', 'merge-base', 'origin/main', sha], cwd=ROOT, check=True, capture_output=True,
                          text=True).stdout.strip()
    if base == sha:
        raise SystemExit(f'{sha[:7]} is on main already, so there is nothing to compare')
    return base


def run_same_play(roms, env, base, sha):
    """Plays each SAME_PLAY rung at both commits. Returns {rung: exit code}."""
    env = {'POKESIM_LOAD_GATE_MEMORY': SAME_PLAY_MEMORY, **env}
    found = {}
    for rung in SAME_PLAY:
        command = ['timeout', SAME_PLAY_TIMEOUT, 'sh', str(ROOT / 'tools' / 'load_gate.sh'), 'heavy', sys.executable, '-m',
                   'pokesim.replay', 'diverge', base, sha, '--rung', rung, '--roms', str(roms), '--require-same']
        found[rung] = subprocess.run(command, cwd=ROOT, env=env, check=False).returncode
    return found


def run_replays(env, junit):
    env = {'POKESIM_LOAD_GATE_MEMORY': REPLAY_MEMORY, **env, 'POKESIM_SCENARIO_TESTS': '1',
           'POKESIM_SCENARIOS': str(scenarios_dir())}
    # The replay pool ends a hung replay after 20 minutes and names it, so the stall limit sits above that. It
    # sits 5 minutes under the timeout, so a hang of the pool itself still prints its stacks.
    command = ['timeout', f'{REPLAY_MINUTES}m', 'sh', str(ROOT / 'tools' / 'load_gate.sh'), 'heavy', sys.executable,
               '-m', 'pytest', '-q', '-rfs', '-n', '0', '-p', 'no:cacheprovider', '--stall-minutes',
               str(REPLAY_MINUTES - 5), f'--junitxml={junit}', f'tests/test_scenarios.py::{REPLAY}']
    return subprocess.run(command, cwd=ROOT, env=env, check=False).returncode


def run_slow(roms, env, junit):
    """Runs the tests marked slow, which CI never runs. The replays' environment has no Gen I cartridges, so
    this run adds them."""
    env = dict(env, POKESIM_SLOW_TESTS='1', **{name: str(Path(roms) / file) for name, file in CARTRIDGES.items()})
    env.pop('POKESIM_SCENARIO_TESTS', None)
    command = ['timeout', SLOW_TIMEOUT, 'sh', str(ROOT / 'tools' / 'load_gate.sh'), 'heavy', sys.executable,
               '-m', 'pytest', '-q', '-rfs', '-n', '6', '-p', 'no:cacheprovider', '-m', 'slow',
               '--ignore=tests/browser', f'--junitxml={junit}']
    return subprocess.run(command, cwd=ROOT, env=env, check=False).returncode


def pull_request(number):
    shown = subprocess.run(['gh', 'pr', 'view', str(number), '--json', 'headRefOid,title,body'], cwd=ROOT,
                           check=True, capture_output=True, text=True).stdout
    return json.loads(shown)


def web_only(number, sha):
    """Whether a pull request changes only what CI's web checks cover. The rule is read from the commit it
    starts from, so a change cannot loosen it for itself."""
    def git(*args):
        return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)

    git('fetch', '-q', 'origin', 'main', f'refs/pull/{number}/head').check_returncode()
    base = git('merge-base', 'origin/main', sha).stdout.strip()
    rule = git('show', f'{base}:tools/web_only.py')
    return rule.returncode == 0 and subprocess.run([sys.executable, '-', 'ci', base, sha], cwd=ROOT, input=rule.stdout,
                                                   capture_output=True, text=True).returncode == 0


def check_report(sha):
    path = data_dir() / 'preflight' / f'{sha}.json'
    if not path.exists():
        raise SystemExit(f'no preflight report for {sha[:7]}, so run tools/preflight.py on that head first')
    report = json.loads(path.read_text(encoding='utf-8'))
    if not report.get('passed'):
        raise SystemExit(f'the preflight on {sha[:7]} failed: {report["problems"][0]}')
    problems = slow_problems(report.get('slow'))
    if problems:
        raise SystemExit(f'{sha[:7]} has no passing slow set: {problems[0]}')


def merge(argv):
    """Squash-merges a pull request whose head has a passing report, or that changes only pages, once its CI
    passes. The head is pinned, so a push after the check makes gh refuse the merge."""
    parser = argparse.ArgumentParser(prog='preflight.py merge', description=merge.__doc__.split('.')[0])
    parser.add_argument('number', type=int, help='the pull request')
    parser.add_argument('--body', help='the squash commit body, in place of the pull request description')
    args = parser.parse_args(argv)
    pull = pull_request(args.number)
    sha = pull['headRefOid']
    if not web_only(args.number, sha):
        check_report(sha)
    # A job that got no runner is rerun once. A job that ran and failed stops the gate at once.
    gate = [sys.executable, str(ROOT / 'tools' / 'release.py'), 'check-gates', '--repo', REPO,
            '--event', 'pull_request', '--sha', sha, '--rerun']
    if subprocess.run(gate, cwd=ROOT, check=False).returncode:
        raise SystemExit(f'the CI gate on {sha[:7]} did not pass, so it is not merged')
    body = pull['body'] if args.body is None else args.body
    # Without an explicit body gh writes the commit list with a Co-authored-by line.
    subprocess.run(['gh', 'pr', 'merge', str(args.number), '--squash', '--match-head-commit', sha,
                    '--subject', f'{pull["title"]} (#{args.number})', '--body', body], cwd=ROOT, check=True)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ['merge']:
        return merge(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('roms', type=Path, help='a folder holding the clean cartridges')
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument('--slow-only', action='store_true',
                      help='play only the slow set, for a storage, UI, tooling or docs change')
    kind.add_argument('--same-play', action='store_true',
                      help='for a refactor: play everything, and fail on any difference from the commit it starts from')
    parser.add_argument('--no-post', action='store_true', help='print the result without posting a commit status')
    args = parser.parse_args(argv)
    sha = head()
    if not args.no_post:
        refuse_unready(sha)
    base = start_of_branch(sha) if args.same_play else None
    full = not args.slow_only
    stuck = expected_stuck()
    known = known_replays()
    began = time.monotonic()
    if not args.no_post:
        post(sha, 'pending', 'playing the slow set' if args.slow_only
             else f'comparing the play with {base[:7]}' if args.same_play
             else 'playing the ladder gate, the private replays and the slow set')
    gate_code = pytest_code = untils = same = None
    outcomes = {}
    try:
        roms = args.roms.resolve()
        env = environment(roms)
        with tempfile.TemporaryDirectory() as folder:
            if args.same_play:
                same = run_same_play(roms, env, base, sha)
                full = not any(same.values())
            if full:
                gate_code = run_gate(roms, env, base)
                junit = Path(folder) / 'replays.xml'
                pytest_code = run_replays(env, junit)
                outcomes = replay_outcomes(junit)
            junit = Path(folder) / 'slow.xml'
            slow = {'exit': run_slow(roms, env, junit), 'tests': slow_outcomes(junit)}
    except BaseException:
        if not args.no_post:
            post(sha, 'error', 'the preflight stopped before it finished')
        raise
    if full:
        untils = with_until(scenarios_dir(), outcomes)
    problems, fixed, summary = judge(gate_code, pytest_code, outcomes, known, slow, untils, same)
    report = {'commit': sha, 'base': base, 'same_play': same, 'passed': not problems, 'problems': problems,
              'gate_exit': gate_code, 'pytest_exit': pytest_code, 'known_failures': sorted(known), 'now_passing': fixed,
              'replays': outcomes, 'with_until': untils, 'slow': slow,
              'wall_seconds': round(time.monotonic() - began, 1)}
    out = data_dir() / 'preflight' / f'{sha}.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    for problem in problems:
        print(problem)
    for name in fixed:
        print(f'{name} now passes, so set its row in scenarios/index.toml to expect passes' if name in stuck
              else f'{name} now passes, so take it off known-failures.txt once it passes on main')
    if untils is not None:
        print(f'{untils} of {len(outcomes)} replays have an until, the event they were captured for. The rest '
              'pass on any achievement within their quiet window.')
    due = baseline_due()
    if due:
        print(due)
    print(f'preflight {"passed" if not problems else "failed"} in {report["wall_seconds"]}s: {summary}. '
          f'Report in {out}')
    if not args.no_post:
        post(sha, 'success' if not problems else 'failure', summary)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
