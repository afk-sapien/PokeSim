from urllib.error import HTTPError, URLError

from tools import main_checks

REPO = 'owner/name'
SINCE = '2026-11-28T10:00:00Z'
REQUIRED = ['ci gate', 'install gate']


def run(run_id, sha, attempt=1, conclusion='success', event='push', created='2026-11-29T09:00:00Z'):
    return {'id': run_id, 'head_sha': sha * 40, 'run_attempt': attempt, 'conclusion': conclusion, 'event': event,
            'created_at': created}


class GitHub:
    """Answers the paths main_checks reads. `runs` maps a workflow file to its main runs, newest first, and
    `jobs` maps (run id, attempt) to {job name: conclusion}, with attempt None for the latest one."""

    def __init__(self, runs, jobs, required=REQUIRED):
        self.runs, self.jobs, self.required = runs, jobs, required
        self.paths, self.tokens = [], set()

    def __call__(self, path, token):
        self.paths.append(path)
        self.tokens.add(token)
        if path == f'repos/{REPO}/rules/branches/main':
            return [{'type': 'deletion'}, {'type': 'required_status_checks', 'parameters': {
                'required_status_checks': [{'context': name} for name in self.required]}}]
        if '/actions/workflows/' in path:
            return {'workflow_runs': self.runs[path.split('/actions/workflows/')[1].split('/')[0]]}
        run_id = int(path.split('/actions/runs/')[1].split('/')[0])
        attempt = int(path.split('/attempts/')[1].split('/')[0]) if '/attempts/' in path else None
        return {'jobs': [{'name': name, 'conclusion': conclusion}
                         for name, conclusion in self.jobs[run_id, attempt].items()]}


def green(**runs):
    """Both gated workflows with one green push run, plus any runs given for ci.yml before it."""
    ci = [*runs.get('ci', []), run(1, 'a')]
    jobs = {(1, None): {'tests (3.12)': 'success', 'ci gate': 'success'}, (2, None): {'install gate': 'success'},
            **runs.get('jobs', {})}
    return GitHub({'ci.yml': ci, 'python-install.yml': [run(2, 'a')]}, jobs)


def test_green_gates_and_no_reruns_find_nothing():
    assert main_checks.findings(REPO, '', SINCE, api=green()) == []


def test_a_red_gate_on_the_newest_main_run_is_a_finding():
    github = green(ci=[run(3, 'b', conclusion='failure', event='schedule')],
                   jobs={(3, None): {'tests (3.12)': 'failure', 'ci gate': 'failure'}})
    assert main_checks.findings(REPO, '', SINCE, api=github) == [
        'ci gate is red on main at bbbbbbb: failure in schedule run 3.']


def test_a_gate_missing_from_the_newest_main_run_is_a_finding():
    github = green(ci=[run(3, 'b', conclusion='failure')], jobs={(3, None): {'lint': 'failure'}})
    assert main_checks.findings(REPO, '', SINCE, api=github) == [
        'ci gate is red on main at bbbbbbb: missing in push run 3.']


def test_a_job_that_passed_only_on_the_rerun_is_a_finding():
    # The rerun workflow keeps the gate green and so hides a job that failed its first try. A sibling the
    # failure cancelled and the gate that waited on it are not flaky themselves.
    github = green(ci=[run(4, 'c', attempt=2)], jobs={
        (4, None): {'tests (3.12)': 'success', 'tests (3.11)': 'success', 'ci gate': 'success'},
        (4, 1): {'tests (3.12)': 'failure', 'tests (3.11)': 'cancelled', 'ci gate': 'failure'}})
    assert main_checks.findings(REPO, '', SINCE, api=github) == [
        'tests (3.12) passed only on a rerun, attempt 2 of ci.yml run 4 on main at ccccccc.']


def test_a_rerun_pass_behind_the_newest_run_is_still_a_finding():
    github = green(ci=[run(8, 'g'), run(4, 'c', attempt=3, created='2026-11-29T08:00:00Z')], jobs={
        (8, None): {'ci gate': 'success'},
        (4, None): {'tests (3.12)': 'success', 'ci gate': 'success'},
        (4, 1): {'tests (3.12)': 'timed_out', 'ci gate': 'failure'},
        (4, 2): {'tests (3.12)': 'failure', 'ci gate': 'failure'}})
    assert main_checks.findings(REPO, '', SINCE, api=github) == [
        'tests (3.12) passed only on a rerun, attempt 3 of ci.yml run 4 on main at ccccccc.']


def test_a_job_that_failed_its_rerun_too_is_still_named_by_the_red_gate_alone():
    github = green(ci=[run(5, 'd', attempt=2, conclusion='failure')], jobs={
        (5, None): {'tests (3.12)': 'failure', 'ci gate': 'failure'},
        (5, 1): {'tests (3.12)': 'failure', 'ci gate': 'failure'}})
    assert main_checks.findings(REPO, '', SINCE, api=github) == [
        'ci gate is red on main at ddddddd: failure in push run 5.']


def test_a_rerun_before_the_window_was_reported_the_night_it_happened():
    github = green(ci=[run(6, 'e', attempt=2, created='2026-11-27T09:00:00Z')], jobs={
        (6, None): {'tests (3.12)': 'success', 'ci gate': 'success'}})
    assert main_checks.findings(REPO, '', SINCE, api=github) == []
    assert not any('/attempts/' in path for path in github.paths)


def test_a_pull_request_run_from_a_branch_named_main_is_not_main():
    github = green(ci=[run(7, 'f', conclusion='failure', event='pull_request')])
    assert main_checks.findings(REPO, '', SINCE, api=github) == []
    assert not any('/runs/7/' in path for path in github.paths)


def test_main_exits_one_with_findings_and_reads_without_a_token(monkeypatch, capsys):
    github = green(ci=[run(3, 'b', conclusion='failure', event='schedule')],
                   jobs={(3, None): {'ci gate': 'failure'}})
    monkeypatch.setattr(main_checks, 'api', github)
    monkeypatch.delenv('GH_TOKEN', raising=False)
    assert main_checks.main(['--repo', REPO]) == 1
    assert capsys.readouterr().out == 'ci gate is red on main at bbbbbbb: failure in schedule run 3.\n'
    assert github.tokens == {''}
    monkeypatch.setattr(main_checks, 'api', green())
    assert main_checks.main(['--repo', REPO]) == 0
    assert capsys.readouterr().out == ''


def refusing(times, headers):
    """GitHub that answers its first ``times`` requests with 403 and ``headers``."""
    github, asked = green(), []

    def api(path, token):
        asked.append(path)
        if len(asked) <= times:
            raise HTTPError(path, 403, 'rate limit exceeded', headers, None)
        return github(path, token)
    return api


def test_a_used_up_rate_limit_is_waited_out_once_when_asked(monkeypatch):
    slept = []
    monkeypatch.setattr(main_checks.time, 'time', lambda: 1000)
    monkeypatch.setattr(main_checks.time, 'sleep', slept.append)
    used_up = {'x-ratelimit-remaining': '0', 'x-ratelimit-reset': '1600'}

    def code(times, headers, *arguments):
        monkeypatch.setattr(main_checks, 'api', refusing(times, headers))
        return main_checks.main(['--repo', REPO, *arguments])

    assert (code(1, used_up), slept) == (2, [])
    assert (code(1, used_up, '--wait'), slept) == (0, [605])
    assert (code(2, used_up, '--wait'), slept) == (2, [605, 605])
    # Another refusal is no matter of waiting.
    assert (code(1, {}, '--wait'), slept) == (2, [605, 605])


def test_main_exits_two_when_github_cannot_be_read_or_a_check_is_unknown(monkeypatch, capsys):
    def offline(path, token):
        raise URLError('no network')
    monkeypatch.setattr(main_checks, 'api', offline)
    assert main_checks.main(['--repo', REPO]) == 2
    assert 'no network' in capsys.readouterr().err
    unknown = green()
    unknown.required = ['ci gate', 'other gate']
    monkeypatch.setattr(main_checks, 'api', unknown)
    assert main_checks.main(['--repo', REPO]) == 2
    assert "'other gate'" in capsys.readouterr().err
    unknown.required = []
    assert main_checks.main(['--repo', REPO]) == 2
    assert 'no required checks' in capsys.readouterr().err
