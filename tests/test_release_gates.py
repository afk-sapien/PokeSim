"""The publish gate must accept only complete, successful runs and stay in step with the workflows."""
import base64
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError

import pytest

from tools import release

ROOT = Path(__file__).resolve().parents[1]


def job(name, conclusion='success', status='completed', steps=()):
    return {'name': name, 'conclusion': conclusion, 'status': status, 'runner_name': 'GitHub Actions 1',
            'steps': [{'name': step, 'conclusion': 'success'} for step in steps]}


def complete(workflow):
    names = list(release.REQUIRED[workflow])
    steps = list(release.REQUIRED_STEPS[workflow])
    return [job(names[0], steps=steps)] + [job(name) for name in names[1:]]


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_complete_successful_run_passes(workflow):
    assert release.judge(workflow, complete(workflow))[0] == 'ok'


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_failed_skipped_cancelled_or_missing_jobs_do_not_pass(workflow):
    jobs = complete(workflow)
    for conclusion in ('failure', 'skipped', 'cancelled'):
        assert release.judge(workflow, [{**jobs[0], 'conclusion': conclusion}, *jobs[1:]])[0] == 'fail'
    assert release.judge(workflow, jobs[:-1])[0] == 'fail'
    assert release.judge(workflow, [{**jobs[0], 'steps': []}, *jobs[1:]])[0] == 'fail'


def test_unfinished_runs_are_waited_for_not_passed():
    jobs = complete('ci.yml')
    assert release.judge('ci.yml', [{**jobs[0], 'status': 'in_progress', 'conclusion': None}, *jobs[1:]])[0] == 'wait'
    assert release.judge('ci.yml', [])[0] == 'wait'


# A matrix axis is a chain of lists. GitHub takes the first one whose condition holds, and the last has none.
SWITCH = re.compile(r"^\$\{\{ fromJSON\((?P<arms>.+)\) \}\}$")
ARM = re.compile(r"(?:\((?P<when>.+?)\) && )?'(?P<list>\[[^']*\])'(?: \|\| |$)")
CLAUSE = re.compile(r"^github\.(?P<key>\w+) == '(?P<value>[^']*)'$")
# What starts each kind of run: the event, its ref and whether a pull request is a draft.
RUNS = {
    'nightly': ('schedule', 'refs/heads/main', False),
    'manual': ('workflow_dispatch', 'refs/heads/test/some-branch', False),
    'main': ('push', 'refs/heads/main', False),
    'ready': ('pull_request', 'refs/pull/795/merge', False),
    'draft': ('pull_request', 'refs/pull/795/merge', True),
    'feature': ('push', 'refs/heads/feature/multi-user', False),
}


def holds(when, run):
    """Evaluate one condition, || over && over clauses, for a kind of run."""
    event_name, ref, draft = RUNS[run]

    def clause(text):
        if text == '!github.event.pull_request.draft':
            return not draft
        match = CLAUSE.match(text)
        assert match, text
        return {'event_name': event_name, 'ref': ref}[match['key']] == match['value']
    return any(all(clause(text) for text in part.split(' && ')) for part in when.split(' || '))


def load_workflow(workflow):
    import yaml
    return yaml.safe_load((ROOT / '.github/workflows' / workflow).read_text(encoding='utf-8'))


def axis(value, run):
    if not isinstance(value, str):
        return value
    arms = list(ARM.finditer(SWITCH.match(value)['arms']))
    assert ''.join(arm[0] for arm in arms) == SWITCH.match(value)['arms'], value
    assert [arm['when'] is None for arm in arms] == [False] * (len(arms) - 1) + [True], value
    return json.loads(next(arm['list'] for arm in arms if arm['when'] is None or holds(arm['when'], run)))


def workflow_job_names(workflow, run='nightly'):
    """The job names GitHub reports for one kind of run of a workflow file, with every matrix combination expanded."""
    import itertools
    names = []
    for key, job in load_workflow(workflow)['jobs'].items():
        matrix = {name: axis(value, run) for name, value in ((job.get('strategy') or {}).get('matrix') or {}).items()}
        axes = {name: values for name, values in matrix.items() if name not in ('include', 'exclude')}
        combos = [dict(zip(axes, values)) for values in itertools.product(*axes.values())] if axes else []
        combos = [combo for combo in combos if not any(all(combo.get(k) == v for k, v in out.items())
                                                       for out in matrix.get('exclude', []))]
        combos += [dict(item) for item in matrix.get('include', [])]
        if not combos:
            names.append(job.get('name', key))
            continue
        for combo in combos:
            if 'name' in job:
                names.append(re.sub(r'\$\{\{ matrix\.(\w+) \}\}', lambda m: str(combo[m.group(1)]), job['name']))
            else:
                names.append(f"{key} ({', '.join(str(value) for value in combo.values())})")
    return names


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_required_jobs_are_exactly_the_jobs_of_the_workflow(workflow):
    """Every job, every matrix shard (Windows included), is required, and nothing is required that does not exist."""
    assert sorted(release.REQUIRED[workflow]) == sorted(workflow_job_names(workflow))


FAST = {
    'ci.yml': ['changes', 'dependency-audit', 'lint', 'web', 'tests (3.12, 1/2)', 'tests (3.12, 2/2)', 'pokecore (3.12)',
               'browser (1/4)', 'browser (2/4)', 'browser (3/4)', 'browser (4/4)', 'container (amd64)', 'ci gate'],
    'python-install.yml': ['changes', 'native tests (ubuntu-22.04, 1/1)', 'install (ubuntu-22.04)', 'acceleration', 'install gate'],
}
# Out of draft, a pull request also runs the native tests on Intel macOS, the runner that failed on every
# macOS or Windows break main found in December 2026.
READY = {**FAST, 'python-install.yml': FAST['python-install.yml'] + ['native tests (macos-15-intel, 1/2)',
                                                                     'native tests (macos-15-intel, 2/2)']}


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_drafts_and_feature_pushes_run_one_platform_and_keep_the_required_gate(workflow):
    """A draft pull request or a feature branch push runs Linux x86 and Python 3.12 only, and still reports the
    gate the ruleset requires."""
    for run in ('draft', 'feature'):
        assert sorted(workflow_job_names(workflow, run)) == sorted(FAST[workflow])
    assert set(FAST[workflow]) <= set(release.REQUIRED[workflow])


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_a_pull_request_out_of_draft_adds_only_the_intel_macos_native_tests(workflow):
    ready = workflow_job_names(workflow, run='ready')
    assert sorted(ready) == sorted(READY[workflow])
    assert set(ready) <= set(release.REQUIRED[workflow])


def test_a_draft_leaving_draft_starts_the_intel_macos_job():
    """The default pull_request types skip ready_for_review, so without it a draft that leaves draft keeps its
    Linux only run until the next push."""
    on = load_workflow('python-install.yml').get('on', load_workflow('python-install.yml').get(True))
    assert set(on['pull_request']['types']) == {'opened', 'synchronize', 'reopened', 'ready_for_review'}


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_the_full_matrix_runs_nightly_and_by_hand_and_never_on_a_tag(workflow):
    """A tag names a main commit whose runs already passed the gate, so a tag run only repeated them, at
    about 328 runner minutes a week."""
    assert workflow_job_names(workflow, 'manual') == workflow_job_names(workflow, 'nightly')
    on = load_workflow(workflow).get('on', load_workflow(workflow).get(True))
    assert 'main' in on['push']['branches'] and 'tags' not in on['push']
    assert on['schedule'] and 'workflow_dispatch' in on


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_a_push_to_main_runs_every_job_but_apple_silicon(workflow):
    """A platform failure shows on the main commit that caused it. GitHub often has no Apple Silicon runner
    free, so those jobs run at night and by hand, and the gate asks a public release for them."""
    skipped = {'python-install.yml': ['native tests (macos-15, 1/1)', 'install (macos-15)']}
    assert release.NOT_ON_PUSH == skipped
    assert sorted(workflow_job_names(workflow, 'main') + skipped.get(workflow, [])) == sorted(release.REQUIRED[workflow])


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_only_a_pull_request_run_is_ever_cancelled(workflow):
    """Push, tag and nightly runs are evidence for one exact commit, so each has its own group and finishes."""
    concurrency = load_workflow(workflow)['concurrency']
    assert concurrency['cancel-in-progress'] == "${{ github.event_name == 'pull_request' }}"
    assert "github.event_name == 'pull_request' && github.ref || github.sha" in concurrency['group']


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_required_steps_exist_in_the_workflow_files(workflow):
    text = (ROOT / '.github/workflows' / workflow).read_text(encoding='utf-8')
    for step in release.REQUIRED_STEPS[workflow]:
        assert f'name: {step}' in text, step


def test_a_job_whose_name_only_shares_a_prefix_does_not_satisfy_the_gate():
    jobs = complete('python-install.yml')
    renamed = [job_ for job_ in jobs if job_['name'] != 'install (macos-15)']
    assert release.judge('python-install.yml', renamed)[0] == 'fail'
    ci = complete('ci.yml')
    assert release.judge('ci.yml', [job_ for job_ in ci if job_['name'] != 'container (arm64)']
                       + [job('container (arm64)-extra')])[0] == 'fail'


def test_every_native_test_shard_is_required():
    required = release.REQUIRED['python-install.yml']
    for shard in range(1, 5):
        assert f'native tests (windows-latest, {shard}/4)' in required
    jobs = complete('python-install.yml')
    for index, item in enumerate(jobs):
        if item['name'].startswith('native tests'):
            assert release.judge('python-install.yml', jobs[:index] + jobs[index + 1:])[0] == 'fail', item['name']


def test_publish_job_is_the_only_writer_and_never_runs_in_a_dry_run():
    text = (ROOT / '.github/workflows/release.yml').read_text(encoding='utf-8')
    jobs = re.split(r'^  (?=[a-z-]+:\n)', text.split('\njobs:\n')[1], flags=re.M)
    writers = [part.split(':')[0] for part in jobs if 'packages: write' in part or 'docker push' in part
               or 'gh release' in part or 'docker login' in part]
    assert writers == ['publish']
    publish = next(part for part in jobs if part.startswith('publish:'))
    assert 'if: ${{ inputs.dry_run != true && ' in publish
    assert 'gate' in publish.split('needs:')[1].split('\n')[0]


def test_a_publish_of_an_earlier_run_builds_nothing_and_rehearses_the_images_it_pushes():
    jobs = load_workflow('release.yml')['jobs']
    # The earlier run's images are the ones published, so this run's builds would go unused.
    assert jobs['build']['if'] == '${{ !inputs.images_from_run }}'
    for name in ('rehearse', 'publish'):
        job = jobs[name]
        # A skipped build must not skip the jobs after it, and any failure still stops them.
        assert '!failure() && !cancelled()' in job['if'], name
        download, = [step for step in job['steps'] if step.get('uses', '').startswith('actions/download-artifact@')]
        assert download['with']['run-id'] == '${{ inputs.images_from_run || github.run_id }}', name
        assert download['with']['github-token'] == '${{ secrets.GITHUB_TOKEN }}', name
        assert job['permissions'] == {**job['permissions'], 'actions': 'read'}, name


def test_publish_checks_come_from_the_dispatching_commit_and_guard_every_push():
    text = (ROOT / '.github/workflows/release.yml').read_text(encoding='utf-8')
    publish = text.split('\n  publish:')[1]
    assert 'path: dispatch' in publish and 'run-id: ${{ inputs.images_from_run || github.run_id }}' in publish
    assert ' tools/release.py check-image' not in publish
    before_push = publish.split('docker push')[0]
    assert '--unchanged' in before_push and '"$REVISION"' in before_push


class Item:
    def __init__(self, nodeid, markers=()):
        self.nodeid = nodeid
        self.markers = list(markers)

    def get_closest_marker(self, name):
        return next((marker for marker in self.markers if getattr(marker, 'name', marker) == name), None)

    def add_marker(self, marker):
        self.markers.append(marker)


class Config:
    class hook:
        @staticmethod
        def pytest_deselected(items):
            pass


def root_conftest():
    import importlib.util
    spec = importlib.util.spec_from_file_location('pokesim_root_conftest', ROOT / 'conftest.py')
    conftest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(conftest)
    return conftest


def shard(conftest, monkeypatch, spec, names):
    monkeypatch.setenv('POKESIM_TEST_SHARD', spec)
    items = [Item(name) for name in names]
    conftest.pytest_collection_modifyitems(Config(), items)
    return [item.nodeid for item in items]


def test_shards_cover_the_suite_exactly_once(monkeypatch):
    conftest = root_conftest()
    names = [f'tests/test_{module}.py::t{i}' for module in 'abcdefg' for i in range((ord(module) % 5) + 1)]
    chosen = []
    for index in range(1, 4):
        picked = shard(conftest, monkeypatch, f'{index}/3', names)
        assert picked
        chosen.extend(picked)
    assert sorted(chosen) == sorted(names)


def test_shards_balance_by_recorded_time_and_guess_new_modules(tmp_path, monkeypatch):
    """One slow module gets a shard to itself, and a module with no record counts the median time per test."""
    conftest = root_conftest()
    durations = tmp_path / 'durations.json'
    durations.write_text(json.dumps({'modules': {
        'tests/test_a.py': {'seconds': 90, 'tests': 1}, 'tests/test_b.py': {'seconds': 30, 'tests': 1},
        'tests/test_c.py': {'seconds': 30, 'tests': 1}, 'tests/test_d.py': {'seconds': 30, 'tests': 1}}}), encoding='utf-8')
    monkeypatch.setattr(conftest, 'DURATIONS', durations)
    assert conftest.recorded()[1] == 30
    names = [f'tests/test_{module}.py::t' for module in 'abcde']
    assert shard(conftest, monkeypatch, '1/2', names) == ['tests/test_a.py::t', 'tests/test_e.py::t']
    assert shard(conftest, monkeypatch, '2/2', names) == ['tests/test_b.py::t', 'tests/test_c.py::t', 'tests/test_d.py::t']
    monkeypatch.setattr(conftest, 'DURATIONS', tmp_path / 'missing.json')
    assert conftest.recorded() == ({}, 1.0)


def test_slow_tests_skip_unless_asked(monkeypatch):
    conftest = root_conftest()
    monkeypatch.delenv('POKESIM_TEST_SHARD', raising=False)
    monkeypatch.delenv('POKESIM_SLOW_TESTS', raising=False)
    slow, quick = Item('tests/test_a.py::slow', ['slow']), Item('tests/test_a.py::quick')
    conftest.pytest_collection_modifyitems(Config(), [slow, quick])
    assert 'POKESIM_SLOW_TESTS=1' in slow.get_closest_marker('skip').kwargs['reason']
    assert quick.get_closest_marker('skip') is None
    monkeypatch.setenv('POKESIM_SLOW_TESTS', '1')
    asked = Item('tests/test_a.py::slow', ['slow'])
    conftest.pytest_collection_modifyitems(Config(), [asked])
    assert asked.get_closest_marker('skip') is None


def test_linux_host_tool_tests_skip_off_linux_and_always_run_on_linux(monkeypatch):
    conftest = root_conftest()
    monkeypatch.delenv('POKESIM_TEST_SHARD', raising=False)
    monkeypatch.setattr(conftest, 'LINUX', False)
    host, other = Item('tests/test_a.py::host', ['linux_host']), Item('tests/test_a.py::other')
    conftest.pytest_collection_modifyitems(Config(), [host, other])
    assert 'only on Linux' in host.get_closest_marker('skip').kwargs['reason']
    assert other.get_closest_marker('skip') is None
    monkeypatch.setattr(conftest, 'LINUX', True)
    ran = Item('tests/test_a.py::host', ['linux_host'])
    conftest.pytest_collection_modifyitems(Config(), [ran])
    assert ran.get_closest_marker('skip') is None
    # A skip of its own, such as one for a missing flock, would hide the test on Linux too.
    hidden = Item('tests/test_a.py::hidden', ['linux_host', 'skipif'])
    with pytest.raises(pytest.UsageError, match='tests/test_a.py::hidden'):
        conftest.pytest_collection_modifyitems(Config(), [hidden])


def test_validate_and_gate_both_refuse_unfinished_pins():
    text = (ROOT / '.github/workflows/release.yml').read_text(encoding='utf-8')
    validate = text.split('\n  gate:')[0]
    assert 'python tools/release.py check-pins --remote' in validate
    gate = text.split('\n  gate:')[1].split('\n  build:')[0]
    assert '--tree release-source' in gate
    assert 'ref: ${{ needs.validate.outputs.revision }}' in gate


def test_gate_main_stops_on_temporary_pins(tmp_path, monkeypatch, capsys):
    (tmp_path / 'pyproject.toml').write_text('dependencies = ["x @ https://example.test/refs/heads/a/temp-wheels/x.whl"]\n',
                                                  encoding='utf-8')
    (tmp_path / 'uv.lock').write_text('', encoding='utf-8')
    (tmp_path / 'Dockerfile').write_text('', encoding='utf-8')
    monkeypatch.setenv('GH_TOKEN', 'unused')
    with pytest.raises(SystemExit) as stopped:
        release.main(['check-gates', '--repo', 'o/r', '--sha', 'abc', '--tree', str(tmp_path)])
    assert 'Release pins are not final' in str(stopped.value)


SHA = 'a' * 40
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
STAMP = '2026-12-18T11:50:00.1234567Z '


def run_of(run_id, workflow='ci.yml', event='push', branch='main', status='completed', attempt=1, ended=600):
    return {'id': run_id, 'head_sha': SHA, 'event': event, 'head_branch': branch, 'status': status,
            'run_attempt': attempt, 'path': f'.github/workflows/{workflow}', 'head_repository': {'full_name': 'o/r'},
            'html_url': f'https://example.test/runs/{run_id}',
            'updated_at': (NOW - timedelta(seconds=ended)).isoformat().replace('+00:00', 'Z')}


def no_runner(name):
    """A job GitHub found no runner for: cancelled, with no runner name and no steps."""
    return {**job(name, 'cancelled'), 'runner_name': ''}


def ran_and_failed(name, job_id):
    return {**job(name, 'failure'), 'id': job_id, 'html_url': f'https://example.test/jobs/{job_id}',
            'steps': [{'name': 'Set up job', 'conclusion': 'success'}, {'name': 'Run tests', 'conclusion': 'failure'},
                      {'name': 'Post', 'conclusion': 'skipped'}]}


CURRENT = (ROOT / 'tools/release.py').read_text(encoding='utf-8')


class GitHub:
    """A fake GitHub: every workflow run of the commit whatever the query asks, their jobs, the compare status,
    one release, job logs and each commit's tools/release.py, by default this one. It records the reruns
    asked for."""

    def __init__(self, monkeypatch, runs, jobs, compare='identical', logs=None):
        self.runs, self.jobs, self.compare, self.logs = runs, jobs, compare, logs or {}
        self.published, self.reruns, self.paths, self.tools, self.earlier = None, [], [], {}, {}
        monkeypatch.setattr(release, 'request', self.request)
        monkeypatch.setattr(release, 'utcnow', lambda: NOW)

    def request(self, path, token, method='GET'):
        self.paths.append(path)
        if method == 'POST':
            self.reruns.append(int(re.fullmatch(r'repos/o/r/actions/runs/(\d+)/rerun-failed-jobs', path)[1]))
            return io.BytesIO(b'')
        if found := re.fullmatch(r'repos/o/r/actions/jobs/(\d+)/logs', path):
            return io.BytesIO(''.join(STAMP + line + '\n' for line in self.logs[int(found[1])]).encode())
        if found := re.match(r'repos/o/r/actions/workflows/([\w.-]+)/runs\?', path):
            body = {'workflow_runs': [run for run in self.runs if run['path'].endswith('/' + found[1])]}
        elif found := re.match(r'repos/o/r/actions/runs/(\d+)/jobs\?', path):
            # filter=all adds the jobs of the attempts before the newest one.
            body = {'jobs': self.jobs[int(found[1])] + ('filter=all' in path) * self.earlier.get(int(found[1]), [])}
        elif found := re.fullmatch(r'repos/o/r/commits/(\w{40})', path):
            body = {'parents': [{'sha': self.parents[found[1]]}]}
        elif found := re.fullmatch(r'repos/o/r/contents/tools/release\.py\?ref=(\w{40})', path):
            if (text := self.tools.get(found[1], CURRENT)) is None:
                raise HTTPError(path, 404, 'Not Found', {}, None)
            body = {'content': base64.encodebytes(text.encode()).decode()}
        elif path.startswith('repos/o/r/compare/main...'):
            body = {'status': self.compare}
        elif path.startswith('repos/o/r/releases/tags/'):
            if self.published is None:
                raise HTTPError(path, 404, 'Not Found', {}, None)
            body = self.published
        else:
            raise AssertionError(path)
        return io.BytesIO(json.dumps(body).encode())


def gate(pull_request=False, rerun=False):
    return release.Gate('o/r', SHA, 'unused', pull_request=pull_request, rerun=rerun)


def test_push_mode_counts_only_the_commits_push_runs_on_main(monkeypatch):
    # A tag push, a manual run and a pull request run of the same commit are no evidence for main.
    others = [run_of(1, branch='v0.7.14'), run_of(2, event='workflow_dispatch'), run_of(3, event='pull_request',
                                                                                         branch='release/0.7.14')]
    github = GitHub(monkeypatch, others, {run_id: complete('ci.yml') for run_id in (1, 2, 3, 4)})
    assert gate().workflow('ci.yml')[0] == 'wait'
    github.runs.append(run_of(4))
    assert gate().workflow('ci.yml')[:2] == ('ok', f'run 4 attempt 1: {len(complete("ci.yml"))} jobs succeeded')


def test_an_older_commit_is_judged_by_the_jobs_its_own_workflow_files_had(monkeypatch):
    """A rollback goes to a commit from before a job was added, so its run can never hold that job. The
    commit's own list says which jobs it had, and its tests kept that list in step with its workflow files."""
    older = [item for item in complete('ci.yml') if item['name'] not in ('changes', 'web')]
    older[0]['steps'] = complete('ci.yml')[0]['steps']
    github = GitHub(monkeypatch, [run_of(4)], {4: older})
    assert gate().workflow('ci.yml')[0] == 'stop'
    lists = {**release.REQUIRED, 'ci.yml': [item['name'] for item in older]}
    github.tools[SHA] = f"import x\nREQUIRED = {lists}\nREQUIRED_STEPS = {release.REQUIRED_STEPS}\n"
    assert gate().workflow('ci.yml')[0] == 'ok'
    # A job it had still counts, and it had no web-only runs, so a skipped job is a failure.
    own = release.own_lists('o/r', SHA, 'unused')
    assert own.full == {}
    assert release.judge('ci.yml', older[:-1], lists=own.push)[0] == 'fail'
    skipped = [{**item, 'conclusion': 'skipped'} if item['name'].startswith(('dep', 'pokecore', 'tests')) else item
               for item in older]
    assert release.judge('ci.yml', skipped, lists=own.push)[0] == 'fail'


@pytest.mark.parametrize('text', [None, '', 'REQUIRED = {}\nREQUIRED_STEPS = {}\n', 'REQUIRED = jobs()\n'])
def test_a_commit_whose_own_job_list_cannot_be_read_does_not_pass(monkeypatch, text):
    github = GitHub(monkeypatch, [run_of(4)], {4: complete('ci.yml')})
    github.tools[SHA] = text
    state, reason, _ = gate().workflow('ci.yml')
    assert state == 'stop' and 'which jobs' in reason


def test_pull_request_mode_counts_its_own_runs_and_needs_only_the_gate_job(monkeypatch):
    fast = [job(name) for name in FAST['ci.yml']] + [job('tests (3.14, 1/2)', 'skipped')]
    github = GitHub(monkeypatch, [run_of(5, event='pull_request', branch='batch-six/pipeline')], {5: fast, 6: fast[:-1]})
    assert gate(pull_request=True).workflow('ci.yml')[0] == 'ok'
    assert gate().workflow('ci.yml')[0] == 'wait'
    # A main push run with only the short matrix lacks required jobs.
    github.runs = [run_of(6)]
    assert gate().workflow('ci.yml')[0] == 'stop'
    assert gate(pull_request=True).workflow('ci.yml')[0] == 'wait'


def test_a_draft_run_never_counts_once_the_pull_request_has_a_later_run(monkeypatch):
    """#988 ran Python install twice on one head: as a draft, without the Intel macOS tests, and again in full
    once it left draft. The merge gate took the draft run while the full one was still going."""
    draft, full = 51311933166, 51314650932
    short = [job(name) for name in ('changes', 'install (ubuntu-22.04)', 'native tests (ubuntu-22.04, 1/1)',
                                    'acceleration', 'install gate')]
    intel = [job(f'native tests (macos-15-intel, {shard}/2)') for shard in (1, 2)]

    def install(run_id, status='completed'):
        return run_of(run_id, 'python-install.yml', 'pull_request', 'fix', status=status)

    github = GitHub(monkeypatch, [install(draft)], {draft: short, full: short + intel})
    ask = gate(pull_request=True)
    assert ask.workflow('python-install.yml')[0] == 'ok'
    github.runs = [install(draft), install(full, 'in_progress')]
    assert ask.workflow('python-install.yml')[:2] == ('wait', f'run {full} attempt 1 in_progress')
    github.runs = [install(draft), install(full)]
    assert ask.workflow('python-install.yml')[:2] == ('ok', f'run {full} attempt 1: 7 jobs succeeded')
    # A later run that failed is not passed over for the draft run either.
    github.jobs[full] = short[:-1] + [ran_and_failed('native tests (macos-15-intel, 1/2)', 8), ran_and_failed('install gate', 9)]
    github.logs = {8: ['FAILED tests/test_x.py::test_y']}
    assert ask.workflow('python-install.yml')[0] == 'stop'


def test_a_full_run_that_starts_after_the_draft_run_passed_is_awaited(monkeypatch, capsys):
    """The draft's Python install run is green while CI is still going. The pull request leaves draft, a full
    install run starts, and then CI ends. The gate must ask Python install again before it passes."""
    monkeypatch.setenv('GH_TOKEN', 'unused')

    def ci(status):
        return run_of(21, event='pull_request', branch='fix', status=status)

    def install(run_id, status='completed'):
        return run_of(run_id, 'python-install.yml', 'pull_request', 'fix', status=status)

    github = GitHub(monkeypatch, [ci('in_progress'), install(22)],
                    {21: [job('ci gate')], 22: [job('install gate')], 23: [job('install gate')]})
    steps = iter([[ci('completed'), install(22), install(23, 'in_progress')],
                  [ci('completed'), install(22), install(23)]])
    monkeypatch.setattr(release.time, 'sleep', lambda seconds: setattr(github, 'runs', next(steps)))
    release.main(['check-gates', '--repo', 'o/r', '--sha', SHA, '--event', 'pull_request'])
    assert next(steps, None) is None, 'the gate passed while the full install run was still going'
    out = capsys.readouterr().out.splitlines()
    assert [line.split(' https')[0] for line in out if line.startswith('python-install.yml')] == [
        'python-install.yml: ok: run 22 attempt 1: 1 jobs succeeded',
        'python-install.yml: wait: run 23 attempt 1 in_progress',
        'python-install.yml: ok: run 23 attempt 1: 1 jobs succeeded']
    assert out[-1] == f'All required checks passed for {SHA}'


SKIP_WHEN = "needs.changes.outputs.web_only != 'true'"
PARENT = 'b' * 40


def web_only_run(workflow, skipped='skipped'):
    """The jobs of a main push that changed only pages. GitHub lists a skipped matrix job once."""
    found = []
    for key, item in load_workflow(workflow)['jobs'].items():
        if item.get('if') == SKIP_WHEN:
            found.append({**job(item.get('name', key), skipped), 'steps': []})
    names = {item['name'].split(' (')[0] for item in found}
    return [item for item in complete(workflow) if item['name'].split(' (')[0] not in names] + found


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_a_web_only_change_skips_exactly_the_jobs_the_gate_lets_it_skip(workflow):
    jobs = load_workflow(workflow)['jobs']
    skipped = {item.get('name', key).split(' (')[0] for key, item in jobs.items() if item.get('if') == SKIP_WHEN}
    assert skipped == set(release.WEB_SKIPS[workflow])
    assert all('changes' in item['needs'] for item in jobs.values() if item.get('if') == SKIP_WHEN)
    # Nothing else has a condition, so a skipped job always means a change of only pages.
    assert {key for key, item in jobs.items() if item.get('if', SKIP_WHEN) != SKIP_WHEN} == {'gate'}
    assert set(jobs['gate']['needs']) == set(jobs) - {'gate'}


def test_the_web_checks_still_run_for_a_web_only_change():
    assert set(release.WEB_SKIPS['ci.yml']) == {'dependency-audit', 'pokecore', 'tests'}
    text = json.dumps(load_workflow('ci.yml')['jobs']['web'])
    assert all(check in text for check in ('npm run lint:css', 'tools/check_web.py', 'tools/check_docs.py'))


@pytest.mark.parametrize(('results', 'web_only', 'passes'), [
    ('success success', '', True), ('success skipped', 'true', True), ('success skipped', 'false', False),
    ('success skipped', '', False), ('failure skipped', 'true', False), ('cancelled success', 'true', False)])
@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
@pytest.mark.linux_host
def test_the_gate_job_takes_a_skipped_job_only_for_a_web_only_change(workflow, results, web_only, passes):
    step = load_workflow(workflow)['jobs']['gate']['steps'][0]
    assert step['env'] == {'RESULTS': "${{ join(needs.*.result, ' ') }}",
                           'WEB_ONLY': '${{ needs.changes.outputs.web_only }}'}
    run = subprocess.run(['bash', '-e', '-c', step['run']], capture_output=True,
                         env={'RESULTS': results, 'WEB_ONLY': web_only, 'PATH': '/usr/bin:/bin'})
    assert (run.returncode == 0) is passes


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_a_web_only_main_commit_passes_only_with_the_commit_before_it(monkeypatch, workflow):
    """Its run skipped the Python suite and the platforms, so a full run of the code it kept must have passed."""
    before = {**run_of(10, workflow), 'head_sha': PARENT}
    github = GitHub(monkeypatch, [run_of(11, workflow)], {10: complete(workflow), 11: web_only_run(workflow)})
    github.parents = {SHA: PARENT}
    assert gate().workflow(workflow)[0] == 'wait'
    github.runs.append(before)
    state, reason, _ = gate().workflow(workflow)
    assert state == 'ok' and 'run 11' in reason and 'run 10' in reason
    github.jobs[10] = swap(workflow, ran_and_failed(release.REQUIRED[workflow][0], 9))
    github.logs[9] = ['FAILED tests/test_x.py::test_y']
    assert gate().workflow(workflow)[0] == 'stop'


@pytest.mark.parametrize('workflow', sorted(release.REQUIRED))
def test_a_web_only_run_with_a_failed_missing_or_other_skipped_job_does_not_pass(workflow):
    jobs = web_only_run(workflow)
    assert release.judge(workflow, jobs)[0] == 'web'
    ran = [index for index, item in enumerate(jobs) if item['conclusion'] == 'success']
    for index in ran:
        rest = jobs[:index] + jobs[index + 1:]
        assert release.judge(workflow, rest)[0] == 'fail', jobs[index]['name']
        for conclusion in ('skipped', 'failure'):
            assert release.judge(workflow, [*rest, {**jobs[index], 'conclusion': conclusion}])[0] == 'fail'
    # Some skipped and some not is no web-only run.
    assert release.judge(workflow, [{**item, 'conclusion': 'success'} if item is jobs[-1] else item
                                    for item in jobs])[0] == 'fail'


def test_a_runner_fault_is_rerun_once_and_stops_the_gate_if_it_stays(monkeypatch):
    jobs = [job(name) for name in FAST['python-install.yml'][:-1]] + [
        no_runner('native tests (macos-15-intel, 1/2)'), ran_and_failed('install gate', 9)]
    github = GitHub(monkeypatch, [run_of(7, 'python-install.yml', 'pull_request', 'fix')], {7: jobs})
    assert gate(pull_request=True).workflow('python-install.yml')[:2] == (
        'stop', 'run 7 attempt 1: no runner for: native tests (macos-15-intel, 1/2)=cancelled; pass --rerun to rerun it once')
    assert github.reruns == []
    once = gate(pull_request=True, rerun=True)
    assert once.workflow('python-install.yml')[0] == 'wait'
    # Until the rerun shows as a new attempt, the gate waits and asks for nothing more.
    assert once.workflow('python-install.yml')[0] == 'wait'
    assert github.reruns == [7]
    github.runs = [run_of(7, 'python-install.yml', 'pull_request', 'fix', attempt=2)]
    state, reason, _ = once.workflow('python-install.yml')
    assert (state, github.reruns) == ('stop', [7])
    assert reason.endswith('still there after a rerun')


def swap(workflow, replacement):
    """A complete run of the workflow with one job replaced by another of the same name."""
    return [replacement if item['name'] == replacement['name'] else item for item in complete(workflow)]


MAC, INTEL = 'native tests (macos-15, 1/1)', 'install (macos-15-intel)'


def off_linux(item, label='macos-15'):
    return {**item, 'labels': [label]}


def installs(*replaced):
    """A Python install run with these jobs in place of its own, and the gate job failed as it then does."""
    named = {item['name']: item for item in (*replaced, ran_and_failed('install gate', 9))}
    return [named.get(item['name'], item) for item in complete('python-install.yml')]


def ordinary(jobs, failed=frozenset()):
    return release.judge('python-install.yml', jobs, failed=failed)


def deploy_gate():
    return release.Gate('o/r', SHA, 'unused', ordinary=True).workflow('python-install.yml')


@pytest.mark.parametrize('label', ['macos-15', 'macos-15-intel', 'windows-latest'])
def test_an_ordinary_deploy_passes_without_a_macos_or_windows_job_that_got_no_runner(monkeypatch, label):
    jobs = installs(off_linux(no_runner(MAC), label))
    state, reason, _ = ordinary(jobs)
    assert state == 'ok' and reason.endswith(f'no runner for: {MAC}=cancelled')
    GitHub(monkeypatch, [run_of(7, 'python-install.yml', attempt=3)], {7: jobs})
    deploy = deploy_gate()
    assert deploy[0] == 'ok' and MAC in deploy[1]
    # Every other use of the gate, a public release among them, still needs the job.
    assert gate().workflow('python-install.yml')[0] == 'stop'
    assert release.judge('python-install.yml', jobs)[0] == 'fault'


def test_an_ordinary_deploy_still_needs_every_linux_job():
    fault = no_runner('native tests (ubuntu-22.04, 1/1)')
    assert ordinary(installs(off_linux(fault, 'ubuntu-22.04')))[0] == 'fault'
    assert ordinary(installs(fault))[0] == 'fault', 'a job with no label is not known to be off Linux'
    assert ordinary(installs(off_linux(no_runner(MAC)), off_linux(fault, 'ubuntu-22.04')))[0] == 'fault'
    # A Linux job skipped because the macOS job it waits for never ran has not passed.
    assert ordinary(installs(off_linux(no_runner(MAC)), job('acceleration', 'skipped')))[0] == 'fail'


@pytest.mark.parametrize('name, label', [(MAC, 'macos-15'), ('install (windows-latest)', 'windows-latest'),
                                         ('install (ubuntu-22.04)', 'ubuntu-22.04')])
def test_an_ordinary_deploy_still_refuses_a_job_that_ran_and_failed(name, label):
    failed = off_linux(ran_and_failed(name, 11), label)
    assert ordinary(installs(failed))[0] == 'fail'
    state, _, ran = ordinary(installs(off_linux(no_runner(INTEL)), failed))
    assert (state, ran) == ('fail', [failed])
    # Cancelled after its runner started.
    assert ordinary(installs(off_linux(job(name, 'cancelled'), label)))[0] == 'fail'


def test_an_ordinary_deploy_still_refuses_a_missing_job_and_a_gate_job_that_failed_alone():
    jobs = installs(off_linux(no_runner(MAC)))
    assert ordinary([item for item in jobs if item['name'] != INTEL])[0] == 'fail'
    assert ordinary(installs())[0] == 'fail'


@pytest.mark.parametrize('conclusion', ['failure', 'cancelled', 'timed_out'])
def test_an_ordinary_deploy_refuses_a_job_with_no_runner_that_failed_in_an_earlier_attempt(monkeypatch, conclusion):
    github = GitHub(monkeypatch, [run_of(7, 'python-install.yml', attempt=2)], {7: installs(off_linux(no_runner(MAC)))})
    github.earlier[7] = installs(off_linux({**ran_and_failed(MAC, 11), 'conclusion': conclusion}))
    state, reason, _ = deploy_gate()
    assert state == 'stop' and MAC in reason
    # An earlier attempt that got no runner either, or a failure of another job that then passed, is no failure of it.
    github.earlier[7] = installs(off_linux(no_runner(MAC)), off_linux(ran_and_failed(INTEL, 12), 'macos-15-intel'))
    assert deploy_gate()[0] == 'ok'


@pytest.mark.parametrize('failed_run', [8, 9])
def test_an_ordinary_deploy_refuses_a_job_with_no_runner_that_failed_in_another_run(monkeypatch, failed_run):
    jobs = {run: installs(off_linux(ran_and_failed(MAC, 11) if run == failed_run else no_runner(MAC))) for run in (8, 9)}
    GitHub(monkeypatch, [run_of(run, 'python-install.yml', attempt=2) for run in jobs], jobs, logs={11: ['FAILED it']})
    assert deploy_gate()[0] == 'stop'


@pytest.mark.parametrize('event', ['schedule', 'workflow_dispatch'])
def test_an_ordinary_deploy_refuses_a_job_with_no_runner_that_failed_in_a_nightly_or_manual_run(monkeypatch, event):
    jobs = {8: installs(off_linux(no_runner(MAC))), 9: installs(off_linux(ran_and_failed(MAC, 11)))}
    GitHub(monkeypatch, [run_of(8, 'python-install.yml', attempt=2), run_of(9, 'python-install.yml', event)], jobs,
           logs={11: ['FAILED it']})
    assert deploy_gate()[0] == 'stop'
    # Such a run is still no evidence that the job passed.
    jobs[9] = complete('python-install.yml')
    jobs[8] = installs(off_linux(ran_and_failed(MAC, 11)))
    assert deploy_gate()[0] == 'stop'


def test_an_ordinary_deploy_waits_for_the_first_rerun_and_for_a_run_still_going(monkeypatch):
    github = GitHub(monkeypatch, [], {8: installs(off_linux(no_runner(MAC))), 9: []})
    # Rerun failed main reruns a job with no runner after each of the first three attempts.
    for attempt in (1, 2, 3):
        github.runs = [run_of(8, 'python-install.yml', attempt=attempt, ended=30)]
        assert deploy_gate()[0] == 'wait'
        github.runs = [run_of(8, 'python-install.yml', attempt=attempt, ended=130)]
        assert deploy_gate()[0] == 'ok'
    github.runs = [run_of(8, 'python-install.yml', attempt=4, ended=30)]
    assert deploy_gate()[0] == 'ok'
    # A run of the commit that is still going may not list the job yet, whatever started it.
    for event in ('push', 'schedule', 'workflow_dispatch'):
        github.runs = [run_of(8, 'python-install.yml', attempt=2),
                       run_of(9, 'python-install.yml', event, status='in_progress')]
        state, reason, _ = deploy_gate()
        assert state == 'wait' and 'run 9' in reason


def test_an_ordinary_deploy_of_a_page_change_judges_the_commit_before_it_the_same_way(monkeypatch):
    before = 'b' * 40
    skips = release.WEB_SKIPS['python-install.yml']
    pages = [{**item, 'conclusion': 'skipped'} if item['name'].split(' (')[0] in skips else item
             for item in complete('python-install.yml')]
    github = GitHub(monkeypatch, [run_of(9, 'python-install.yml'), {**run_of(7, 'python-install.yml', attempt=2),
                                                                    'head_sha': before}],
                    {9: pages, 7: installs(off_linux(no_runner(MAC)))})
    github.parents = {SHA: before}
    state, reason, _ = deploy_gate()
    assert state == 'ok' and f'no runner for: {MAC}' in reason
    github.earlier[7] = installs(off_linux(ran_and_failed(MAC, 11)))
    assert deploy_gate()[0] == 'stop'


def unfinished(name, label, status='queued'):
    """A job of a run still going: waiting for a runner, or running on one."""
    return {**job(name, None, status), 'labels': [label], 'runner_name': '' if status == 'queued' else 'GitHub Actions 2'}


def installing(*replaced):
    """A Python install run still going, with these jobs in place of its own. GitHub lists its gate job only
    once every job it waits for ended."""
    named = {item['name']: item for item in replaced}
    return [named.get(item['name'], item) for item in complete('python-install.yml') if item['name'] != 'install gate']


def going_run(monkeypatch, *replaced, attempt=1):
    return GitHub(monkeypatch, [run_of(7, 'python-install.yml', status='in_progress', attempt=attempt)],
                  {7: installing(*replaced)})


@pytest.mark.parametrize('status', ['queued', 'in_progress'])
@pytest.mark.parametrize('name, label', [(MAC, 'macos-15'), (INTEL, 'macos-15-intel'),
                                         ('install (windows-latest)', 'windows-latest')])
def test_an_ordinary_deploy_does_not_wait_for_macos_or_windows_jobs(monkeypatch, name, label, status):
    github = going_run(monkeypatch, unfinished(name, label, status))
    state, reason, _ = deploy_gate()
    assert state == 'ok' and reason.endswith(f'still going: {name}')
    # The gate job that sums up the others does not bring the wait back when GitHub lists it early.
    github.jobs[7].append(unfinished('install gate', 'ubuntu-latest'))
    assert deploy_gate()[0] == 'ok'
    # Every other use of the gate, a public release among them, waits.
    assert gate().workflow('python-install.yml')[0] == 'wait'


def test_an_ordinary_deploy_waits_for_every_linux_job(monkeypatch):
    mac, linux = unfinished(MAC, 'macos-15'), 'install (ubuntu-22.04)'
    github = going_run(monkeypatch, mac, unfinished(linux, 'ubuntu-22.04', 'in_progress'))
    assert deploy_gate()[0] == 'wait'
    github.jobs[7] = installing(mac, {**unfinished(linux, ''), 'labels': []})
    assert deploy_gate()[0] == 'wait', 'a job with no label is not known to be off Linux'
    github.jobs[7] = [item for item in installing(mac) if item['name'] != linux]
    assert deploy_gate()[0] == 'wait', 'a job GitHub does not list yet has not passed'
    github.jobs[7] = installing(mac, ran_and_failed(linux, 9))
    assert deploy_gate()[0] == 'wait'
    github.jobs[7] = installing()
    assert deploy_gate()[0] == 'wait', 'only the gate job is left, so its answer is seconds away'


def test_an_ordinary_deploy_does_not_pass_a_macos_job_that_already_failed(monkeypatch):
    other = unfinished(INTEL, 'macos-15-intel')
    github = going_run(monkeypatch, other, off_linux(ran_and_failed(MAC, 11)))
    assert deploy_gate()[0] == 'wait'
    # Its rerun is still going, so the failure stands until the job passes.
    github.runs = [run_of(7, 'python-install.yml', status='in_progress', attempt=2)]
    github.jobs[7], github.earlier[7] = installing(unfinished(MAC, 'macos-15')), [off_linux(ran_and_failed(MAC, 11))]
    assert deploy_gate()[0] == 'wait'
    github.jobs[7] = installing(other)
    assert deploy_gate()[0] == 'ok'
    # The same holds for a failure in another run of the commit.
    github.runs.append(run_of(8, 'python-install.yml', 'schedule'))
    github.jobs[8] = installs(off_linux(ran_and_failed(INTEL, 12), 'macos-15-intel'))
    assert deploy_gate()[0] == 'wait'


def test_a_macos_job_that_got_no_runner_does_not_bring_the_wait_back_while_others_go_on(monkeypatch):
    going_run(monkeypatch, off_linux(no_runner(MAC)), unfinished(INTEL, 'macos-15-intel'))
    state, reason, _ = deploy_gate()
    assert state == 'ok' and MAC in reason and INTEL in reason


def test_an_ordinary_deploy_never_passes_a_ci_run_still_going(monkeypatch):
    jobs = [unfinished(item['name'], 'ubuntu-latest') if item['name'] == 'web' else item for item in complete('ci.yml')]
    GitHub(monkeypatch, [run_of(6, status='in_progress')], {6: jobs})
    assert release.Gate('o/r', SHA, 'unused', ordinary=True).workflow('ci.yml')[0] == 'wait'


def test_an_ordinary_deploy_asks_again_about_a_macos_job_while_it_waits_for_ci(monkeypatch, capsys):
    """Python install passes with a macOS job left while CI goes on. The job fails before CI ends."""
    github = going_run(monkeypatch, unfinished(MAC, 'macos-15'))
    github.runs.append(run_of(6, status='in_progress'))
    github.jobs[6] = [unfinished('web', 'ubuntu-latest') if item['name'] == 'web' else item for item in complete('ci.yml')]
    github.logs[11] = ['FAILED tests/test_x.py::test_y']
    monkeypatch.setenv('GH_TOKEN', 'unused')

    def finish(_seconds):
        github.runs[:] = [run_of(7, 'python-install.yml'), run_of(6)]
        github.jobs.update({7: installs(off_linux(ran_and_failed(MAC, 11))), 6: complete('ci.yml')})

    monkeypatch.setattr(release.time, 'sleep', finish)
    with pytest.raises(SystemExit) as stopped:
        release.main(['check-gates', '--repo', 'o/r', '--sha', SHA, '--ordinary-deploy'])
    assert str(stopped.value) == f'Gate failed for python-install.yml at {SHA}.'
    out = capsys.readouterr().out
    assert 'python-install.yml: ok: run 7' in out and 'FAILED tests/test_x.py::test_y' in out


@pytest.mark.parametrize('event', ['push', 'schedule', 'workflow_dispatch'])
def test_an_ordinary_deploy_waits_for_another_run_only_until_it_lists_its_jobs(monkeypatch, event):
    github = going_run(monkeypatch, unfinished(MAC, 'macos-15'))
    github.runs.append(run_of(9, 'python-install.yml', event, status='queued'))
    github.jobs[9] = []
    assert deploy_gate()[0] == 'wait'
    # Two runs that both have only macOS jobs left do not bring the wait back.
    github.jobs[9] = installing(unfinished(MAC, 'macos-15'), unfinished(INTEL, 'macos-15-intel'))
    assert deploy_gate()[0] == 'ok'


def test_waiting_for_all_jobs_follows_the_newest_run_past_an_older_complete_one(monkeypatch):
    github = GitHub(monkeypatch, [run_of(7, 'python-install.yml'), run_of(9, 'python-install.yml', status='in_progress')],
                    {7: complete('python-install.yml'), 9: installing(unfinished(MAC, 'macos-15'))},
                    logs={11: ['FAILED tests/test_x.py::test_y']})
    ask = release.Gate('o/r', SHA, 'unused', ordinary=True, wait_all=True)
    state, reason, _ = ask.workflow('python-install.yml')
    assert state == 'wait' and 'run 9' in reason and MAC in reason
    github.runs[1], github.jobs[9] = run_of(9, 'python-install.yml'), installs(off_linux(ran_and_failed(MAC, 11)))
    state, reason, _ = ask.workflow('python-install.yml')
    assert state == 'stop' and MAC in reason and 'FAILED tests/test_x.py::test_y' in reason
    github.jobs[9] = complete('python-install.yml')
    assert ask.workflow('python-install.yml')[0] == 'ok'


def test_after_an_ordinary_deploy_the_gate_waits_for_the_jobs_it_left_and_reports_a_late_failure(monkeypatch, capsys):
    github = going_run(monkeypatch, unfinished(MAC, 'macos-15'))
    github.runs.append(run_of(6))
    github.jobs[6] = complete('ci.yml')
    github.logs[11] = ['FAILED tests/test_x.py::test_y']
    monkeypatch.setenv('GH_TOKEN', 'unused')
    ends = [installs(off_linux(ran_and_failed(MAC, 11)))]

    def finish(_seconds):
        github.runs[0] = run_of(7, 'python-install.yml', attempt=2)
        github.jobs[7] = ends[0]

    monkeypatch.setattr(release.time, 'sleep', finish)
    command = ['check-gates', '--repo', 'o/r', '--sha', SHA, '--ordinary-deploy', '--wait-all']
    with pytest.raises(SystemExit):
        release.main(command)
    out = capsys.readouterr().out
    assert 'wait: run 7 attempt 1: ' in out and f'still going: {MAC}' in out
    assert 'FAILED tests/test_x.py::test_y' in out
    github.runs[0], github.jobs[7] = run_of(7, 'python-install.yml', status='in_progress'), installing(unfinished(MAC, 'macos-15'))
    ends[0] = complete('python-install.yml')
    release.main(command)
    assert f'All required checks passed for {SHA}' in capsys.readouterr().out


def test_waiting_for_all_jobs_is_only_for_the_look_after_an_ordinary_deploy(monkeypatch):
    monkeypatch.setattr(release, 'request', lambda *_: pytest.fail('the gate asked GitHub'))
    with pytest.raises(SystemExit) as stopped:
        release.main(['check-gates', '--repo', 'o/r', '--sha', SHA, '--wait-all'])
    assert '--wait-all' in str(stopped.value.code)


def test_the_ordinary_deploy_flag_reaches_the_gate_and_the_log_names_the_job(monkeypatch, capsys):
    GitHub(monkeypatch, [run_of(6), run_of(7, 'python-install.yml', attempt=3), run_of(8, 'python-install.yml', 'schedule')],
           {6: complete('ci.yml'), 7: installs(off_linux(no_runner(MAC))), 8: complete('python-install.yml')})
    monkeypatch.setenv('GH_TOKEN', 'unused')
    command = ['check-gates', '--repo', 'o/r', '--sha', SHA]
    with pytest.raises(SystemExit):
        release.main(command)
    capsys.readouterr()
    release.main([*command, '--ordinary-deploy'])
    out = capsys.readouterr().out
    assert f'no runner for: {MAC}=cancelled' in out and f'All required checks passed for {SHA}' in out


@pytest.mark.parametrize('extra', [['--event', 'pull_request'], ['--tree', '.'], ['--release', 'v0.7.14']])
def test_only_a_deploy_of_main_may_miss_a_job_with_no_runner(monkeypatch, extra):
    monkeypatch.setattr(release, 'request', lambda *_: pytest.fail('the gate asked GitHub'))
    monkeypatch.setenv('GH_TOKEN', 'unused')
    with pytest.raises(SystemExit) as stopped:
        release.main(['check-gates', '--repo', 'o/r', '--sha', SHA, '--ordinary-deploy', *extra])
    assert stopped.value.code not in (0, None)


def test_on_main_the_gate_leaves_rerun_failed_main_two_minutes_first(monkeypatch):
    github = GitHub(monkeypatch, [run_of(8, ended=30)], {8: swap('ci.yml', no_runner('container (arm64)'))})
    assert gate(rerun=True).workflow('ci.yml')[0] == 'wait'
    assert github.reruns == []
    github.runs = [run_of(8, ended=130)]
    assert gate(rerun=True).workflow('ci.yml')[0] == 'wait'
    assert github.reruns == [8]
    # Rerun failed main reruns a job that ran and failed once, so the gate gives it the same time.
    github.jobs[8] = swap('ci.yml', ran_and_failed('container (arm64)', 10))
    github.logs[10] = ['FAILED nothing']
    github.runs = [run_of(8, ended=30)]
    assert gate().workflow('ci.yml')[0] == 'wait'
    github.runs = [run_of(8, ended=130)]
    assert gate().workflow('ci.yml')[0] == 'stop'


def test_a_job_that_ran_and_failed_stops_the_gate_at_once_with_its_step_url_and_failed_line(monkeypatch, capsys):
    jobs = [job(name) for name in FAST['ci.yml'][:-2]] + [ran_and_failed('container (amd64)', 11),
                                                          ran_and_failed('ci gate', 12)]
    GitHub(monkeypatch, [run_of(13, event='pull_request', branch='fix')], {13: jobs},
           logs={11: ['collected 10 items', 'FAILED tests/test_x.py::test_y - AssertionError: no', 'FAILED later'],
                 12: ['FAILED gate']})
    monkeypatch.setattr(release.time, 'sleep', lambda seconds: pytest.fail('the gate waited on a failed job'))
    monkeypatch.setenv('GH_TOKEN', 'unused')
    with pytest.raises(SystemExit) as stopped:
        release.main(['check-gates', '--repo', 'o/r', '--sha', SHA, '--event', 'pull_request', '--rerun'])
    assert str(stopped.value) == f'Gate failed for ci.yml at {SHA}.'
    out = capsys.readouterr().out
    assert ("ci.yml: stop: run 13 attempt 1: not successful: container (amd64)=failure https://example.test/runs/13\n"
            "  container (amd64): failure at step 'Run tests' https://example.test/jobs/11\n"
            "    FAILED tests/test_x.py::test_y - AssertionError: no\n") in out
    assert 'FAILED gate' not in out


def test_a_commit_not_on_main_stops_the_push_gate_at_once(monkeypatch):
    github = GitHub(monkeypatch, [], {}, compare='ahead')
    monkeypatch.setenv('GH_TOKEN', 'unused')
    with pytest.raises(SystemExit) as stopped:
        release.main(['check-gates', '--repo', 'o/r', '--sha', SHA])
    assert str(stopped.value) == f'Gate failed: {SHA} is not on main (ahead), so no main push run will come.'
    assert not any('/runs' in path for path in github.paths)


def test_with_a_release_the_gate_also_waits_until_it_is_published(monkeypatch, capsys):
    github = GitHub(monkeypatch, [run_of(14), run_of(15, 'python-install.yml'), run_of(16, 'python-install.yml', 'schedule')],
                    {14: complete('ci.yml'), 15: pushed(), 16: complete('python-install.yml')})
    steps = iter([{'draft': True, 'html_url': 'https://example.test/release'},
                  {'draft': False, 'html_url': 'https://example.test/release'}])
    monkeypatch.setattr(release.time, 'sleep', lambda seconds: setattr(github, 'published', next(steps)))
    monkeypatch.setenv('GH_TOKEN', 'unused')
    release.main(['check-gates', '--repo', 'o/r', '--sha', SHA, '--release', 'v0.7.14'])
    out = capsys.readouterr().out.splitlines()
    assert [line for line in out if line.startswith('release v0.7.14')] == [
        'release v0.7.14: wait: v0.7.14 is not published yet',
        'release v0.7.14: wait: v0.7.14 is still a draft https://example.test/release',
        'release v0.7.14: ok: v0.7.14 is published https://example.test/release']
    assert out[-1] == f'All required checks passed for {SHA}'


SILICON = ('native tests (macos-15, 1/1)', 'install (macos-15)')
FULL = 'full python-install.yml'


def pushed():
    """The jobs of a Python install run that a push to main started."""
    return [item for item in complete('python-install.yml') if item['name'] not in SILICON]


def ask_gate(monkeypatch, capsys, *extra, rounds=()):
    """Run check-gates on the commit, with one step of ``rounds`` at each wait. Return its exit and its output."""
    steps = iter(rounds)
    monkeypatch.setenv('GH_TOKEN', 'unused')
    monkeypatch.setattr(release.time, 'sleep', lambda seconds: next(steps)())
    try:
        release.main(['check-gates', '--repo', 'o/r', '--sha', SHA, *extra])
        code = None
    except SystemExit as stopped:
        code = stopped.code
    assert next(steps, None) is None, 'the gate ended too soon'
    return code, capsys.readouterr().out


def on_main(monkeypatch, *others, **jobs):
    """A main commit whose push runs passed, with these other runs."""
    return GitHub(monkeypatch, [run_of(6), run_of(7, 'python-install.yml'), *others],
                  {6: complete('ci.yml'), 7: pushed(), 9: jobs.get('nine', complete('python-install.yml'))})


def test_a_public_release_without_an_apple_silicon_run_stops_and_names_the_command(monkeypatch, capsys):
    on_main(monkeypatch)
    # One more round first, since GitHub takes a moment to list a run that was just started.
    code, out = ask_gate(monkeypatch, capsys, rounds=[lambda: None])
    assert code == f'Gate failed for {FULL} at {SHA}.'
    assert f'git push origin {SHA}:refs/heads/full-run-{SHA[:12]}\n' in out
    assert f'gh workflow run python-install.yml --repo o/r --ref full-run-{SHA[:12]}\n' in out
    assert ask_gate(monkeypatch, capsys, '--ordinary-deploy') == (None, out.split(FULL)[0]
                                                                 + f'All required checks passed for {SHA}\n')


@pytest.mark.parametrize('extra', [[], ['--release', 'v0.7.14']])
@pytest.mark.parametrize('event, branch', [('schedule', 'main'), ('workflow_dispatch', 'main'), ('workflow_dispatch', 'v0.7.14'),
                                           ('workflow_dispatch', 'full-run-of-the-release')])
def test_a_nightly_or_manual_run_of_the_exact_commit_passes_a_public_release(monkeypatch, capsys, event, branch, extra):
    github = on_main(monkeypatch, run_of(9, 'python-install.yml', event, branch))
    github.published = {'draft': False}
    code, out = ask_gate(monkeypatch, capsys, *extra)
    assert code is None and f'{FULL}: ok: run 9 attempt 1: ' in out


@pytest.mark.parametrize('change', [
    {'head_sha': 'c' * 40}, {'event': 'push', 'head_branch': 'v0.7.14'}, {'event': 'pull_request'},
    {'path': '.github/workflows/other/python-install.yml'}, {'head_repository': {'full_name': 'fork/r'}}])
def test_no_other_run_stands_in_for_the_apple_silicon_run(monkeypatch, capsys, change):
    on_main(monkeypatch, {**run_of(9, 'python-install.yml', 'workflow_dispatch'), **change})
    assert ask_gate(monkeypatch, capsys, rounds=[lambda: None])[0] == f'Gate failed for {FULL} at {SHA}.'


def test_a_full_run_that_lacks_or_failed_an_apple_silicon_job_does_not_pass(monkeypatch, capsys):
    manual = run_of(9, 'python-install.yml', 'workflow_dispatch', ended=0)
    for name in SILICON:
        on_main(monkeypatch, manual, nine=[item for item in complete('python-install.yml') if item['name'] != name])
        code, out = ask_gate(monkeypatch, capsys)
        assert code == f'Gate failed for {FULL} at {SHA}.' and f'required job missing: {name}' in out
        github = on_main(monkeypatch, manual, nine=installs(off_linux(ran_and_failed(name, 11))))
        github.logs = {11: ['FAILED tests/test_x.py::test_y']}
        code, out = ask_gate(monkeypatch, capsys)
        assert code == f'Gate failed for {FULL} at {SHA}.' and 'FAILED tests/test_x.py::test_y' in out


def test_the_newest_passed_full_run_counts_and_a_newer_failure_is_named(monkeypatch, capsys):
    older, newer = (run_of(number, 'python-install.yml', 'workflow_dispatch', ended=0) for number in (8, 9))
    github = on_main(monkeypatch, older, newer)
    github.jobs[8] = complete('python-install.yml')
    code, out = ask_gate(monkeypatch, capsys)
    assert code is None and f'{FULL}: ok: run 9 attempt 1: ' in out and 'a newer run failed' not in out
    github.jobs[9] = installs(off_linux(ran_and_failed(MAC, 11)))
    code, out = ask_gate(monkeypatch, capsys)
    assert code is None and f'{FULL}: ok: run 8 attempt 1: ' in out
    assert 'a newer run failed: run 9 attempt 1: ' in out and MAC in out and 'https://example.test/runs/9' in out


def test_with_no_passed_full_run_the_newest_failure_decides(monkeypatch, capsys):
    github = on_main(monkeypatch, *(run_of(number, 'python-install.yml', 'workflow_dispatch', ended=0) for number in (8, 9)))
    github.jobs.update({8: installs(off_linux(ran_and_failed(SILICON[0], 11))), 9: installs(off_linux(ran_and_failed(MAC, 12)))})
    github.logs = {11: ['FAILED tests/test_old.py::test_x'], 12: ['FAILED tests/test_new.py::test_y']}
    code, out = ask_gate(monkeypatch, capsys)
    assert code == f'Gate failed for {FULL} at {SHA}.'
    assert 'run 9 attempt 1' in out and 'FAILED tests/test_new.py::test_y' in out and 'run 8' not in out


def test_a_full_run_still_going_is_awaited_and_one_with_no_runner_is_rerun_once(monkeypatch, capsys):
    def manual(**state):
        return run_of(9, 'python-install.yml', 'workflow_dispatch', **state)

    github = on_main(monkeypatch, manual(status='in_progress'), nine=installing(unfinished(MAC, 'macos-15')))

    def ends_without_a_runner():
        github.runs[-1], github.jobs[9] = manual(ended=0), installs(off_linux(no_runner(MAC)))

    def reruns():
        assert github.reruns == [9]
        github.runs[-1], github.jobs[9] = manual(attempt=2), complete('python-install.yml')

    code, out = ask_gate(monkeypatch, capsys, '--rerun', rounds=[ends_without_a_runner, reruns])
    assert code is None and f'{FULL}: ok: run 9 attempt 2: ' in out
    # The publish workflow only reads, so there the same run stops the gate.
    ends_without_a_runner()
    code, out = ask_gate(monkeypatch, capsys)
    assert code == f'Gate failed for {FULL} at {SHA}.' and 'pass --rerun' in out


def test_a_push_run_still_needs_every_job_a_push_starts(monkeypatch):
    github = on_main(monkeypatch)
    assert gate().workflow('python-install.yml')[0] == 'ok'
    for item in pushed():
        github.jobs[7] = [other for other in pushed() if other['name'] != item['name']]
        assert gate().workflow('python-install.yml')[0] == 'stop', item['name']


def test_a_commit_from_before_the_move_is_judged_by_its_push_run_alone(monkeypatch, capsys):
    """A rollback goes to a commit whose push run held the Apple Silicon jobs, so it needs them there."""
    github = on_main(monkeypatch)
    github.tools[SHA] = f'REQUIRED = {release.REQUIRED}\nREQUIRED_STEPS = {release.REQUIRED_STEPS}\n'
    assert gate().workflow('python-install.yml')[:2] == (
        'stop', f'run 7 attempt 1: required job missing: {SILICON[0]}')
    github.jobs[7] = complete('python-install.yml')
    assert ask_gate(monkeypatch, capsys)[0] is None


def test_without_gh_token_the_gate_uses_the_gh_login(monkeypatch):
    # The merge and deploy tools call the gate from a shell that is logged in to gh but sets no GH_TOKEN.
    asked = []
    monkeypatch.delenv('GH_TOKEN', raising=False)
    monkeypatch.setattr(release.subprocess, 'run', lambda command, **_: asked.append(command) or
                        subprocess.CompletedProcess(command, 0, stdout='from-gh\n'))
    assert release.github_token() == 'from-gh'
    assert asked == [['gh', 'auth', 'token']]
    monkeypatch.setenv('GH_TOKEN', 'from-env')
    assert release.github_token() == 'from-env'


def test_python_install_workflow_has_no_unused_reusable_entry():
    """Nothing calls it as a reusable workflow, so it always checks out the ref that triggered it."""
    text = (ROOT / '.github/workflows/python-install.yml').read_text(encoding='utf-8')
    assert 'workflow_call' not in text and 'inputs.ref' not in text
