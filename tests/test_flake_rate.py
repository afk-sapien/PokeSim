from pathlib import Path

import yaml

from tools import flake_rate

ROOT = Path(__file__).resolve().parents[1]


def run(attempt, conclusion):
    return {'run_attempt': attempt, 'conclusion': conclusion}


def test_a_run_that_passed_only_on_the_rerun_is_a_flake():
    runs = [run(1, 'success'), run(2, 'success'), run(2, 'failure'), run(1, 'cancelled')]
    assert flake_rate.tally(runs) == (4, 1, 1)


def test_each_workflow_reports_its_own_runs(monkeypatch, capsys):
    runs = {'ci.yml': [run(2, 'success'), run(1, 'failure'), run(1, 'success')],
            'python-install.yml': [run(2, 'success'), run(2, 'success'), run(2, 'failure'), run(1, 'failure'),
                                   run(1, 'success')]}

    def api(path, token):
        assert token == 'token'
        workflow = path.split('/workflows/')[1].split('/')[0]
        return {'workflow_runs': runs[workflow]}

    monkeypatch.setattr(flake_rate, 'api', api)
    monkeypatch.setenv('GH_TOKEN', 'token')
    monkeypatch.setattr('sys.argv', ['flake_rate.py', '--repo', 'owner/name'])
    flake_rate.main()
    lines = dict(line.split(': ', 1) for line in capsys.readouterr().out.splitlines())
    assert set(lines) == set(runs)
    assert lines['ci.yml'].startswith('3 main push runs') and '1 passed on the rerun (33.3%), 1 still failed' in lines['ci.yml']
    assert (lines['python-install.yml'].startswith('5 main push runs')
            and '2 passed on the rerun (40.0%), 2 still failed' in lines['python-install.yml'])


def test_only_a_failed_main_run_of_either_gated_workflow_starts_the_rerun_workflow():
    workflow = yaml.safe_load((ROOT / '.github/workflows/rerun-failed-main.yml').read_text(encoding='utf-8'))
    # PyYAML reads the bare `on` key as True. Nothing else starts it, so a green run starts no run of it.
    assert set(workflow[True]) == {'workflow_dispatch'}
    assert set(workflow[True]['workflow_dispatch']['inputs']) == {'run', 'attempt', 'name', 'sha', 'event'}
    main = "failure() && !cancelled() && github.ref == 'refs/heads/main'"
    # The Python install gate needs macOS runners every night and GitHub sometimes has none, so its failed
    # nightly run asks too. The CI gate asks for push runs only, so no other nightly run gets new minutes.
    asks = {'ci.yml': "failure() && !cancelled() && github.event_name == 'push' && github.ref == 'refs/heads/main'",
            'python-install.yml': f"{main} && (github.event_name == 'push' || github.event_name == 'schedule')"}
    assert set(asks) == set(flake_rate.REQUIRED)
    for name in flake_rate.REQUIRED:
        gate = next(job for job in yaml.safe_load((ROOT / '.github/workflows' / name).read_text(
            encoding='utf-8'))['jobs'].values() if job.get('name', '').endswith(' gate'))
        ask = next(step for step in gate['steps'] if 'rerun-failed-main.yml' in step.get('run', ''))
        assert gate['permissions'] == {'actions': 'write'}, name
        # The gate's own check is the step before, so the ask runs only when it failed. A green run skips
        # it. How many times a run is tried again is the rerun step's rule (tests/test_workflow_shell.py).
        assert gate['steps'].index(ask) == len(gate['steps']) - 1, name
        assert ask['if'] == asks[name], name
        assert ask['run'].startswith('gh workflow run rerun-failed-main.yml'), name
        # A run that leaves the event out gets the push rule, which is the input's default.
        assert ('-f event="$EVENT"' in ask['run']) == ('schedule' in asks[name]), name
