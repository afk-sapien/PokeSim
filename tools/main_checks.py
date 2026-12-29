"""Report what is red on main: a required check whose newest main run did not pass, and a job that passed
only when its run was tried again.

A failed main push run is rerun by itself, so a job that fails one try in a few leaves the gate green.
The repository is public, so this needs no token. GH_TOKEN, when set, only raises the rate limit.
Usage: python tools/main_checks.py [--repo owner/name] [--hours 24] [--wait]
With --wait a used up rate limit is waited out once, for up to an hour.
It exits 0 with nothing found, 1 with one line per finding, and 2 when GitHub cannot be read.
"""
import argparse
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parent))

from release import REQUIRED, api  # noqa: E402

# A cancelled job was stopped by a sibling's failure, so it did not fail itself.
FAILED = {'failure', 'timed_out'}


class Unreadable(Exception):
    """GitHub answered, but not with what this check needs."""


def required_checks(get, repo, token):
    rules = get(f'repos/{repo}/rules/branches/main', token)
    names = [check['context'] for rule in rules if rule['type'] == 'required_status_checks'
             for check in rule['parameters']['required_status_checks']]
    if not names:
        raise Unreadable(f'the rules of {repo} give main no required checks')
    return names


def workflow_of(name):
    for workflow, jobs in REQUIRED.items():
        if name in jobs:
            return workflow
    raise Unreadable(f'the required check {name!r} is a job of no workflow in tools/release.py REQUIRED')


def main_runs(get, repo, workflow, token, since):
    """The workflow's completed runs on main, newest first, back past the first one created before since.
    A pull request from a fork's main reports main as its branch too, so those are left out."""
    runs, page = [], 1
    while True:
        batch = get(f'repos/{repo}/actions/workflows/{workflow}/runs?branch=main&status=completed'
                    f'&per_page=100&page={page}', token)['workflow_runs']
        runs.extend(run for run in batch if not run['event'].startswith('pull_request'))
        if len(batch) < 100 or batch[-1]['created_at'] < since:
            return runs
        page += 1


def jobs(get, repo, run_id, token, attempt=None):
    """{job name: conclusion} for the run's latest attempt, or for the attempt given."""
    where = f'/attempts/{attempt}' if attempt else ''
    found, page = {}, 1
    while True:
        batch = get(f'repos/{repo}/actions/runs/{run_id}{where}/jobs?per_page=100&page={page}', token)['jobs']
        found.update((job['name'], job['conclusion']) for job in batch)
        if len(batch) < 100:
            return found
        page += 1


def findings(repo, token, since, api=api):
    """Each required check not green on its newest main run, then each job that passed only on a rerun.
    A gate fails with the jobs it waits on, so it is never named as a rerun pass itself."""
    gates = {}
    for name in required_checks(api, repo, token):
        gates.setdefault(workflow_of(name), []).append(name)
    red, reruns = [], []
    for workflow, names in gates.items():
        runs = main_runs(api, repo, workflow, token, since)
        if not runs:
            raise Unreadable(f'{workflow} has no completed run on main')
        newest = runs[0]
        latest = jobs(api, repo, newest['id'], token)
        for name in names:
            conclusion = latest.get(name) or 'missing'
            if conclusion != 'success':
                red.append(f'{name} is red on main at {newest["head_sha"][:7]}: {conclusion} in '
                           f'{newest["event"]} run {newest["id"]}.')
        for run in runs:
            if run['run_attempt'] < 2 or run['created_at'] < since:
                continue
            last = latest if run is newest else jobs(api, repo, run['id'], token)
            failed = set()
            for attempt in range(1, run['run_attempt']):
                failed.update(job for job, conclusion in jobs(api, repo, run['id'], token, attempt).items()
                              if conclusion in FAILED)
            reruns.extend(f'{job} passed only on a rerun, attempt {run["run_attempt"]} of {workflow} run '
                          f'{run["id"]} on main at {run["head_sha"][:7]}.'
                          for job in sorted(failed - set(names)) if last.get(job) == 'success')
    return red + reruns


def until_reset(error):
    """The seconds until GitHub's rate limit starts over, or None for an error that is not that limit."""
    if not isinstance(error, HTTPError) or error.headers.get('x-ratelimit-remaining') != '0':
        return None
    return min(3600, max(0, int(error.headers.get('x-ratelimit-reset', 0)) - time.time())) + 5


def read(repo, token, since, wait):
    try:
        return findings(repo, token, since, api=api)
    except HTTPError as error:
        seconds = until_reset(error) if wait else None
        if seconds is None:
            raise
    time.sleep(seconds)
    return findings(repo, token, since, api=api)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--repo', default=os.environ.get('GITHUB_REPOSITORY', 'afk-sapien/PokeSim'))
    parser.add_argument('--hours', type=float, default=24, help='how far back to look for rerun passes')
    parser.add_argument('--wait', action='store_true', help='wait out a used up rate limit once')
    arguments = parser.parse_args(argv)
    since = (datetime.now(timezone.utc) - timedelta(hours=arguments.hours)).strftime('%Y-%m-%dT%H:%M:%SZ')
    try:
        found = read(arguments.repo, os.environ.get('GH_TOKEN', ''), since, arguments.wait)
    except (OSError, ValueError, KeyError, TypeError, Unreadable) as error:
        print(f'main_checks: could not read the checks on main of {arguments.repo}: {error}', file=sys.stderr)
        return 2
    for line in found:
        print(line)
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
