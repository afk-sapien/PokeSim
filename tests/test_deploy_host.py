"""tools/deploy_host.sh refuses a commit that would drop the deployed one or downgrade the live data."""
import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'deploy_host.sh'
# The fake ssh, docker and python3 are shell scripts on PATH, which Windows does not run.
pytestmark = pytest.mark.linux_host


def git(repo, *args, env=None):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


def commit(repo, schema, message, date=None):
    """Commits on the current branch, at ``date`` (a git date) when given."""
    (repo / 'pokesim' / 'app').mkdir(parents=True, exist_ok=True)
    (repo / 'pyproject.toml').write_text('[project]\nversion = "0.7.0.dev0"\n', encoding='utf-8')
    (repo / 'pokesim' / 'app' / 'registry.py').write_text(f'SCHEMA = {schema}\n', encoding='utf-8')
    (repo / message).write_text(message, encoding='utf-8')
    git(repo, 'add', '-A')
    env = {**os.environ, 'GIT_COMMITTER_DATE': date, 'GIT_AUTHOR_DATE': date} if date else None
    git(repo, '-c', 'user.name=test', '-c', 'user.email=test@example.com', 'commit', '-qm', message, env=env)
    return git(repo, 'rev-parse', 'HEAD')


def release_commit(repo, version):
    """A main commit on top of the main one whose pyproject.toml holds ``version``."""
    git(repo, 'checkout', '-q', 'main')
    (repo / 'pyproject.toml').write_text(f'[project]\nversion = "{version}"\n', encoding='utf-8')
    git(repo, '-c', 'user.name=test', '-c', 'user.email=test@example.com', 'commit', '-qam', f'release {version}')
    return git(repo, 'rev-parse', 'HEAD')


@pytest.fixture
def repo(tmp_path):
    """A base commit with a main commit and a feature commit on top of it, each its own branch."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    git(repo, 'init', '-q', '-b', 'main')
    git(repo, 'remote', 'add', 'origin', str(repo))
    shas = {'base': commit(repo, 1, 'base')}
    shas['main'] = commit(repo, 1, 'main')
    git(repo, 'checkout', '-q', '-b', 'feature', shas['base'])
    shas['feature'] = commit(repo, 2, 'feature')
    return repo, shas


def copies_folder(tmp_path):
    """The folder of this machine's backup copies, with the empty record that says its drive is mounted."""
    folder = tmp_path / 'copies'
    folder.mkdir(exist_ok=True)
    (folder / 'collected.json').touch()
    return folder


def fake_live(bin_dir, revision, schema):
    """An ssh to a host that runs ``revision`` on data of ``schema`` and has no backups."""
    (bin_dir / 'ssh').write_text('#!/bin/sh\ncat >/dev/null\ncase "$*" in *"\'room\'"* | *" room "*) exit 0 ;; esac\n'
                                 f'printf "%s\\n%s\\n" {revision} {schema}\n', encoding='utf-8')
    (bin_dir / 'ssh').chmod(0o755)


def fake_gate(bin_dir, code):
    """A python3 on PATH that logs each tools/release.py check-gates call to bin_dir/gate and exits with
    ``code``, or LATE_GATE for the look after a deploy, and runs the real python3 for anything else."""
    real = shutil.which('python3')
    (bin_dir / 'python3').write_text(
        '#!/bin/sh\ncase "$1 $2" in\n'
        f'  *release.py\\ check-gates) shift; echo "$*" >> "{bin_dir}/gate"\n'
        f'    case "$*" in *--wait-all*) exit "${{LATE_GATE:-0}}" ;; esac; exit {code} ;;\nesac\n'
        f'exec "{real}" "$@"\n', encoding='utf-8')
    (bin_dir / 'python3').chmod(0o755)


def deploy(tmp_path, repo, revision, schema, *args, version=None):
    """Runs the script against a fake host that runs `revision` on data of `schema`, with a failing gate."""
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(exist_ok=True)
    fake_live(bin_dir, revision, schema)
    fake_gate(bin_dir, 1)
    env = {**os.environ, 'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}',
           'DEPLOY_HOST': 'host', 'DEPLOY_DIR': '/srv/app', 'BACKUP_COPIES': str(copies_folder(tmp_path)),
           **({'VERSION': version} if version else {})}
    return subprocess.run(['sh', str(SCRIPT), *args], cwd=repo, env=env, capture_output=True, text=True)


def test_a_main_commit_is_refused_while_the_host_runs_a_feature_commit(tmp_path, repo):
    repo, shas = repo
    git(repo, 'checkout', '-q', 'main')
    commit(repo, 2, 'schema')
    candidate = git(repo, 'rev-parse', 'HEAD')
    result = deploy(tmp_path, repo, shas['feature'], 2, candidate)
    assert result.returncode == 1
    assert f'does not contain the deployed commit {shas["feature"][:7]}' in result.stderr


def test_rollback_to_skips_the_ancestry_guard(tmp_path, repo):
    repo, shas = repo
    result = deploy(tmp_path, repo, shas['main'], 1, '--rollback-to', shas['base'])
    assert 'did not pass the release gate' in result.stderr


@pytest.mark.parametrize('version, release', [(None, ['--ordinary-deploy']), ('0.7.14', ['--release', 'v0.7.14'])])
def test_the_deploy_runs_the_release_gate_on_the_commits_main_runs_and_its_release(tmp_path, repo, version, release):
    # The same gate as merge, tag and publish. A dev version has no GitHub release to wait for.
    repo, shas = repo
    sha = release_commit(repo, version) if version else shas['main']
    deploy(tmp_path, repo, shas['base'], 1, sha)
    gate = (tmp_path / 'bin' / 'gate').read_text(encoding='utf-8').split()
    assert gate == ['check-gates', '--repo', 'afk-sapien/PokeSim', '--sha', sha, *release]


def test_before_release_drops_only_the_published_release_check_and_says_so(tmp_path, repo):
    # The owner looks at a release version on the host before its GitHub release is out. The push runs on
    # main still gate it: the fake gate fails here, and the deploy stops there.
    repo, shas = repo
    sha = release_commit(repo, '0.7.14')
    result = deploy(tmp_path, repo, shas['base'], 1, '--before-release', sha)
    gate = (tmp_path / 'bin' / 'gate').read_text(encoding='utf-8').split()
    assert gate == ['check-gates', '--repo', 'afk-sapien/PokeSim', '--sha', sha]
    assert (f'deploy: UNRELEASED: {sha[:7]} deploys 0.7.14 before its GitHub release v0.7.14 '
            '(--before-release); every other gate still holds') in result.stderr
    assert result.returncode == 1
    assert 'did not pass the release gate' in result.stderr


def test_before_release_is_refused_for_a_dev_version(tmp_path, repo):
    repo, shas = repo
    result = deploy(tmp_path, repo, shas['base'], 1, '--before-release', shas['main'])
    assert result.returncode == 2
    assert 'deploy: --before-release is for a release version, and 0.7.0.dev0 has no release to wait for' in result.stderr
    assert not (tmp_path / 'bin' / 'gate').exists()


def test_a_release_commit_waits_for_its_release_whatever_version_the_environment_names(tmp_path, repo):
    # The commit's own pyproject.toml says it is a release, so a dev VERSION in the environment must not drop
    # the published-release check or the UNRELEASED mark that only --before-release may drop it with.
    repo, shas = repo
    sha = release_commit(repo, '0.7.14')
    deploy(tmp_path, repo, shas['base'], 1, sha, version='0.7.14.dev0')
    gate = (tmp_path / 'bin' / 'gate').read_text(encoding='utf-8').split()
    assert gate == ['check-gates', '--repo', 'afk-sapien/PokeSim', '--sha', sha, '--release', 'v0.7.14']


def test_before_release_is_refused_for_a_dev_commit_whatever_version_the_environment_names(tmp_path, repo):
    # The main commit's pyproject.toml holds 0.7.0.dev0, so it has no release to deploy before.
    repo, shas = repo
    result = deploy(tmp_path, repo, shas['base'], 1, '--before-release', shas['main'], version='0.7.14')
    assert result.returncode == 2, result.stderr
    assert 'deploy: --before-release is for a release version' in result.stderr
    assert not (tmp_path / 'bin' / 'gate').exists()


def hosted(tmp_path, repo):
    """Gives the clone an origin of its own, so a tag can be on one of the two only."""
    origin = tmp_path / 'origin.git'
    git(repo, 'clone', '-q', '--bare', str(repo), str(origin))
    git(repo, 'remote', 'set-url', 'origin', str(origin))
    return origin


def tagged(repo, tag, sha, annotated):
    args = ['-a', '-m', tag] if annotated else []
    git(repo, '-c', 'user.name=test', '-c', 'user.email=test@example.com', 'tag', *args, tag, sha)


@pytest.mark.parametrize('annotated', [True, False])
def test_the_commit_its_versions_tag_names_is_a_public_release(tmp_path, repo, annotated):
    repo, shas = repo
    sha = release_commit(repo, '0.7.14')
    # The tag is only on the origin.
    tagged(hosted(tmp_path, repo), 'v0.7.14', sha, annotated)
    result = soaked(tmp_path, repo, shas['base'], sha, {'commit': sha, 'passed': True},
                    trial=passing_trial(sha, seconds=600))
    gate = (tmp_path / 'bin' / 'gate').read_text(encoding='utf-8').split()
    assert gate[-2:] == ['--release', 'v0.7.14']
    assert 'a public release needs 30' in result.stderr
    result = soaked(tmp_path, repo, shas['base'], sha, {'commit': sha, 'passed': True},
                    trial=passing_trial(sha, seconds=1800))
    assert 'docker reached' in result.stderr
    # The version is out, so there is no release to deploy before.
    result = soaked(tmp_path, repo, shas['base'], sha, None, '--before-release')
    assert result.returncode == 2
    assert 'deploy: --before-release is refused, v0.7.14 is already public' in result.stderr


@pytest.mark.parametrize('annotated', [True, False])
def test_a_commit_after_its_versions_release_is_an_ordinary_deploy(tmp_path, repo, annotated):
    repo, shas = repo
    released = release_commit(repo, '0.7.14')
    sha = git(repo, 'commit-tree', '-p', released, '-m', 'after', f'{released}^{{tree}}',
              env={**os.environ, **{f'GIT_{who}_{key}': value for who in ('AUTHOR', 'COMMITTER')
                                    for key, value in (('NAME', 'test'), ('EMAIL', 'test@example.com'))}})
    git(repo, 'branch', '-f', 'after', sha)
    tagged(hosted(tmp_path, repo), 'v0.7.14', released, annotated)
    # A stale local tag that names this commit does not make it the release.
    tagged(repo, 'v0.7.14', sha, annotated)
    result = soaked(tmp_path, repo, shas['base'], sha, {'commit': sha, 'passed': True},
                    trial=passing_trial(sha, seconds=600))
    gate = (tmp_path / 'bin' / 'gate').read_text(encoding='utf-8').split()
    assert gate == ['check-gates', '--repo', 'afk-sapien/PokeSim', '--sha', sha, '--ordinary-deploy']
    assert 'docker reached' in result.stderr
    assert 'UNRELEASED' not in result.stderr
    (tmp_path / 'bin' / 'gate').unlink()
    result = soaked(tmp_path, repo, shas['base'], sha, None, '--before-release')
    assert result.returncode == 2
    assert 'deploy: --before-release is refused, v0.7.14 is already public' in result.stderr
    assert not (tmp_path / 'bin' / 'gate').exists()


def test_a_release_version_without_a_tag_on_the_origin_waits_for_its_release(tmp_path, repo):
    repo, shas = repo
    sha = release_commit(repo, '0.7.14')
    hosted(tmp_path, repo)
    # A tag that is only in this clone is not a release, whatever commit it names.
    tagged(repo, 'v0.7.14', shas['base'], annotated=False)
    result = soaked(tmp_path, repo, shas['base'], sha, {'commit': sha, 'passed': True},
                    trial=passing_trial(sha, seconds=600))
    gate = (tmp_path / 'bin' / 'gate').read_text(encoding='utf-8').split()
    assert gate[-2:] == ['--release', 'v0.7.14']
    assert 'a public release needs 30' in result.stderr
    result = soaked(tmp_path, repo, shas['base'], sha, {'commit': sha, 'passed': True}, '--before-release',
                    trial=passing_trial(sha, seconds=600))
    assert f'deploy: UNRELEASED: {sha[:7]} deploys 0.7.14' in result.stderr
    assert 'docker reached' in result.stderr


def without_tag_lookup(tmp_path):
    """A git on PATH whose ls-remote fails, as without a network, and that runs the real git otherwise."""
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / 'git').write_text('#!/bin/sh\ncase " $* " in *" ls-remote "*) exit 128 ;; esac\n'
                                 f'exec "{shutil.which("git")}" "$@"\n', encoding='utf-8')
    (bin_dir / 'git').chmod(0o755)


def test_a_dev_version_is_an_ordinary_deploy_and_needs_no_tag_lookup(tmp_path, repo):
    repo, shas = repo
    without_tag_lookup(tmp_path)
    for revision, sha, args in ((shas['base'], shas['main'], []), (shas['main'], shas['base'], ['--rollback-to'])):
        (tmp_path / 'bin' / 'gate').unlink(missing_ok=True)
        result = soaked(tmp_path, repo, revision, sha, {'commit': sha, 'passed': True}, *args,
                        trial=passing_trial(sha, seconds=600))
        gate = (tmp_path / 'bin' / 'gate').read_text(encoding='utf-8').split()
        assert gate == ['check-gates', '--repo', 'afk-sapien/PokeSim', '--sha', sha, '--ordinary-deploy']
        assert 'docker reached' in result.stderr


@pytest.mark.parametrize('args', [[], ['--before-release'], ['--rollback-to']])
def test_a_failed_tag_lookup_refuses_the_deploy(tmp_path, repo, args):
    repo, shas = repo
    sha = release_commit(repo, '0.7.14')
    without_tag_lookup(tmp_path)
    result = soaked(tmp_path, repo, shas['base'], sha, {'commit': sha, 'passed': True}, *args,
                    trial=passing_trial(sha, seconds=1800))
    assert result.returncode == 1
    assert result.stderr == 'deploy: could not read the tag v0.7.14 from GitHub, refusing\n'
    assert not (tmp_path / 'bin' / 'gate').exists()


def test_an_older_schema_is_refused_even_as_a_rollback(tmp_path, repo):
    repo, shas = repo
    for args in ([shas['main']], ['--rollback-to', shas['main']]):
        result = deploy(tmp_path, repo, shas['feature'], 2, *args)
        assert result.returncode == 1
        assert "data schema 1, older than the live data's 2" in result.stderr


def test_the_wal_safe_commit_is_the_one_whose_copies_were_audited():
    assert 'WAL_SAFE_FROM=${WAL_SAFE_FROM:-b555ea75' in SCRIPT.read_text(encoding='utf-8')


def passing_trial(sha, **fields):
    return {'commit': sha, 'passed': True, 'finished': time.time(), 'image_id': 'sha256:built',
            'compose_sha256': 'c' * 64, **fields}


def soaked(tmp_path, repo, revision, sha, report, *args, trial=None):
    """Runs the script with green gates and a docker that knows one image and fails anything else, so a commit
    past every check stops at the image check or the build."""
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(exist_ok=True)
    fake_live(bin_dir, revision, 1)
    fake_gate(bin_dir, 0)
    (bin_dir / 'docker').write_text('#!/bin/sh\nif [ "$1 $2" = "image inspect" ]; then echo sha256:built; exit 0; fi\n'
                                    'echo "docker reached" >&2\nexit 1\n', encoding='utf-8')
    (bin_dir / 'docker').chmod(0o755)
    reports = tmp_path / 'reports'
    import json
    for kind, body in (('smoke', report), ('image-trial', trial)):
        (reports / kind).mkdir(parents=True, exist_ok=True)
        (reports / kind / f'{sha}.json').unlink(missing_ok=True)
        if body is not None:
            (reports / kind / f'{sha}.json').write_text(json.dumps(body), encoding='utf-8')
    env = {**os.environ, 'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}', 'DEPLOY_HOST': 'host',
           'DEPLOY_DIR': '/srv/app', 'LIVE_SOAK_REPORTS': str(reports), 'MIN_FREE_GB': '0',
           'BACKUP_COPIES': str(copies_folder(tmp_path))}
    return subprocess.run(['sh', str(SCRIPT), *args, sha], cwd=repo, env=env, capture_output=True, text=True)


def test_a_commit_without_a_passing_live_soak_is_refused(tmp_path, repo):
    repo, shas = repo
    sha = shas['main']
    for report in (None, {'commit': sha, 'passed': False, 'problems': ['Red: reloaded a.state 3 times']},
                   {'commit': shas['base'], 'passed': True}):
        result = soaked(tmp_path, repo, shas['base'], sha, report)
        assert result.returncode == 1
        assert f'{sha[:7]} has no passing live soak' in result.stderr
        assert 'docker reached' not in result.stderr
    # A rollback needs one too.
    result = soaked(tmp_path, repo, shas['main'], shas['base'], None, '--rollback-to')
    assert 'has no passing live soak' in result.stderr


def test_a_commit_without_a_passing_image_trial_is_refused(tmp_path, repo):
    repo, shas = repo
    sha = shas['main']
    for trial in (None, passing_trial(sha, passed=False), passing_trial(sha, finished=time.time() - 2 * 86400),
                  passing_trial(sha, image_id='sha256:rebuilt')):
        result = soaked(tmp_path, repo, shas['base'], sha, {'commit': sha, 'passed': True}, trial=trial)
        assert result.returncode == 1
        assert 'live soak' not in result.stderr
        assert f'{sha[:7]} has no passing image trial' in result.stderr
        assert 'docker reached' not in result.stderr


def test_a_commit_with_a_passing_image_trial_goes_on_to_the_image_check(tmp_path, repo):
    repo, shas = repo
    sha = shas['main']
    result = soaked(tmp_path, repo, shas['base'], sha, {'commit': sha, 'passed': True}, trial=passing_trial(sha))
    assert 'live soak' not in result.stderr
    assert 'image trial' not in result.stderr
    assert 'docker reached' in result.stderr


def test_a_rollback_builds_its_image_without_an_image_trial(tmp_path, repo):
    repo, shas = repo
    sha = shas['base']
    result = soaked(tmp_path, repo, shas['main'], sha, {'commit': sha, 'passed': True}, '--rollback-to')
    assert 'image trial' not in result.stderr
    assert 'docker reached' in result.stderr


def test_a_fresh_main_commit_is_listed_but_does_not_block(tmp_path, repo):
    repo, shas = repo
    result = deploy(tmp_path, repo, shas['base'], 1, shas['feature'])
    assert 'lacks 1 commits from main' in result.stderr
    assert f'{shas["main"][:7]} main' in result.stderr
    # It passes the ancestry and schema guards, so the failing gate is what stops it.
    assert result.returncode == 1
    assert f"deploy: {shas['feature'][:7]} did not pass the release gate, refusing" in result.stderr


def test_a_main_commit_over_a_day_old_blocks_unless_behind_main(tmp_path, repo):
    repo, shas = repo
    git(repo, 'checkout', '-q', 'main')
    stale = commit(repo, 1, 'stale', date=f'{int(time.time()) - 2 * 86400} +0000')
    git(repo, 'checkout', '-q', 'feature')
    result = deploy(tmp_path, repo, shas['base'], 1, shas['feature'])
    assert result.returncode == 1
    assert f'{stale[:7]} stale' in result.stderr
    assert 'over a day old' in result.stderr
    result = deploy(tmp_path, repo, shas['base'], 1, '--behind-main', shas['feature'])
    assert 'over a day old' not in result.stderr
    assert 'did not pass the release gate' in result.stderr


def test_an_unknown_deployed_commit_is_refused(tmp_path, repo):
    repo, shas = repo
    result = deploy(tmp_path, repo, 'f' * 40, 1, shas['main'])
    assert result.returncode == 1
    assert 'which this clone does not have' in result.stderr


def fake_host(tmp_path, shas, running=None):
    """Writes a host folder here and the fakes that a deploy of the main commit past every gate runs with,
    and returns the deploy's environment and the folder. Every commit here is WAL-safe, from the base
    commit on. The fake ssh, as the real one does, hands the host's shell its arguments joined by spaces, so
    an empty one vanishes. It answers the checks' read with the base commit on schema 1 and runs the host
    step in this shell. The fake docker logs each call, gives
    ``running``, by default the base commit, as the revision of the image the host runs, has no copy helper
    until a build of it, runs what the copy helper runs here, runs the rm that removes a work folder here,
    runs the script AT_STOP
    names at the first compose stop, waits in compose stop until the file HOLD names exists, lists one
    stale pokesim image, gives the folder IMAGE_PAGES names as the pages the app image holds, and
    fails what the environment names: FAIL_BACKUP for the archive, FAIL_UP for every start, FAIL_HEALTH
    for the new image's start, FAIL_SMOKE for the smoke check and FAIL_RMI for removing an image. rsync
    logs each call, runs RSYNC_BEFORE_<n> in the folder before the n-th call, then runs and exits with
    RSYNC_EXIT_<n> for the n-th call when that is set. The new
    image moves app/app.sqlite to schema 2, which the old one refuses to start on, and leaves a rollback
    journal, a -wal and a -shm, as a stop in the middle of a write does."""
    import json
    import shutil
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(exist_ok=True)
    calls = tmp_path / 'calls'
    real_rsync = shutil.which('rsync')
    if not real_rsync:
        pytest.skip('the host step copies with rsync, which this machine lacks')
    (bin_dir / 'rsync').write_text(
        '#!/bin/sh\necho "rsync $*" >> "$CALLS"\nn=$(grep -c "^rsync " "$CALLS")\n'
        'eval "before=\\${RSYNC_BEFORE_$n:-}"\n[ -z "$before" ] || sh -c "$before"\n'
        f'"{real_rsync}" "$@" || exit\n' 'eval "exit \\${RSYNC_EXIT_$n:-0}"\n', encoding='utf-8')
    (bin_dir / 'ssh').write_text(
        '#!/bin/sh\necho "ssh $*" >> "$CALLS"\nwhile [ "$1" = -o ]; do shift 2; done\nshift\n'
        'command=$*\n[ "$command" = "gunzip | docker load" ] && { cat >/dev/null; exit 0; }\n'
        f'eval "set -- $command"\n[ $# = 4 ] && {{ cat >/dev/null; printf "%s\\n%s\\n" {shas["base"]} 1; exit 0; }}\n'
        'exec sh -c "$command"\n', encoding='utf-8')
    fake_gate(bin_dir, 0)
    (bin_dir / 'docker').write_text(
        '#!/bin/sh\necho "docker $*" >> "$CALLS"\n'
        'case "$1 $2" in\n'
        '  "image inspect") echo "$*" | grep -q pokesim-deploy-rsync && [ ! -e "$CALLS.helper" ] && exit 1\n'
        '    if echo "$*" | grep -q revision; then echo "$RUNNING"; else echo sha256:built; fi\n'
        '    exit 0 ;;\n'
        '  "build -q") if echo "$*" | grep -q pokesim-deploy-rsync; then cat >/dev/null; touch "$CALLS.helper"; fi\n'
        '    exit 0 ;;\n'
        '  "compose stop") [ -z "${AT_STOP:-}" ] || [ -e "$AT_STOP.done" ] || { sh "$AT_STOP"; touch "$AT_STOP.done"; }\n'
        '    [ -z "${HOLD:-}" ] || while [ ! -e "$HOLD" ]; do sleep 0.1; done; exit 0 ;;\n'
        '  "images --format") echo pokesim:0.6.0-local-abcdef0; exit 0 ;;\n'
        '  "rmi "*) [ -z "${FAIL_RMI:-}" ]; exit ;;\n'
        '  "compose up") [ -z "${FAIL_UP:-}" ] || exit 1\n'
        '    if grep -qx POKESIM_IMAGE=pokesim:old .env; then [ "$(cat app/app.sqlite)" = 1 ]; exit; fi\n'
        '    echo 2 > app/app.sqlite; for end in journal wal shm; do echo 2 > app/app.sqlite-$end; done\n'
        '    [ -z "${FAIL_HEALTH:-}" ]; exit ;;\nesac\n'
        '[ "$1" = exec ] && [ -n "${FAIL_SMOKE:-}" ] && exit 1\n'
        'echo " $* " | grep -q " --entrypoint tar pokesim:" && { tar -C "${IMAGE_PAGES:?}" -cf - .; exit; }\n'
        'if [ "$1" = run ] && echo " $* " | grep -q " --entrypoint rm "; then\n'
        '  for last; do :; done\n  mount=$(echo " $* " | sed -n "s/.* -v \\([^ ]*\\):\\/p .*/\\1/p")\n'
        '  exec rm -rf "$mount/${last#/p/}"\nfi\n'
        'if [ "$1" = run ] && echo " $* " | grep -q " pokesim-deploy-rsync:1 "; then\n'
        '  [ -z "${FAIL_BACKUP:-}" ] || ! echo " $* " | grep -q " tar czf " || exit 1\n'
        '  while [ "$1" != pokesim-deploy-rsync:1 ]; do shift; done\n'
        '  shift; exec "$@"\nfi\nexit 0\n', encoding='utf-8')
    (bin_dir / 'scp').write_text('#!/bin/sh\necho "scp $*" >> "$CALLS"\n[ -z "${FAIL_SCP:-}" ] || exit 1\n'
                                 'while [ $# -gt 2 ]; do shift; done\nexec cp "${1#*:}" "$2"\n', encoding='utf-8')
    for tool in ('ssh', 'docker', 'rsync', 'scp'):
        (bin_dir / tool).chmod(0o755)
    host = tmp_path / 'host'
    (host / 'backups').mkdir(parents=True)
    (host / 'app').mkdir()
    (host / 'app' / 'app.sqlite').write_text('1\n', encoding='utf-8')
    (host / 'compose.yaml').write_text('services: {}\n', encoding='utf-8')
    (host / '.env').write_text('POKESIM_IMAGE=pokesim:old\n', encoding='utf-8')
    sha = shas['main']
    reports = tmp_path / 'reports'
    trial = passing_trial(sha, compose_sha256=hashlib.sha256(b'services: {}\n').hexdigest())
    for kind, body in (('smoke', {'commit': sha, 'passed': True}), ('image-trial', trial)):
        (reports / kind).mkdir(parents=True)
        (reports / kind / f'{sha}.json').write_text(json.dumps(body), encoding='utf-8')
    env = {**os.environ, 'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}', 'DEPLOY_HOST': 'host',
           'DEPLOY_DIR': str(host), 'LIVE_SOAK_REPORTS': str(reports), 'MIN_FREE_GB': '0', 'CALLS': str(calls),
           'BACKUP_COPIES': str(copies_folder(tmp_path)),
           'RUNNING': running or shas['base'], 'WAL_SAFE_FROM': shas['base']}
    return env, host


def deploy_to_host(tmp_path, repo, shas, running=None, **faults):
    """Deploys the main commit to a fake host, failing what ``faults`` names, see fake_host."""
    env, host = fake_host(tmp_path, shas, running)
    env.update({name: '1' for name, on in faults.items() if on})
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env=env, capture_output=True, text=True)
    return result, host, (tmp_path / 'calls').read_text(encoding='utf-8').splitlines()


@pytest.fixture
def paged(tmp_path, repo):
    """A fake host whose app serves pages pushed onto the base commit, and the pages the new image holds."""
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    pushed, image = host / 'pages' / shas['base'], tmp_path / 'image'
    for folder, text in ((pushed / 'static', 'pushed'), (image, 'image')):
        folder.mkdir(parents=True)
        (folder / 'library.html').write_text(text, encoding='utf-8')
    (pushed / 'commit').write_text(shas['feature'] + '\n', encoding='utf-8')
    return repo, shas, {**env, 'IMAGE_PAGES': str(image)}, host


@pytest.mark.parametrize('rollback', [False, True])
def test_a_deploy_and_a_rollback_serve_the_pages_of_their_own_image(paged, rollback):
    repo, shas, env, host = paged
    # Pages an earlier run of the same build had pushed onto it go too.
    (host / 'pages' / shas['main'] / 'static').mkdir(parents=True)
    (host / 'pages' / shas['main'] / 'static' / 'library.html').write_text('pushed', encoding='utf-8')
    result = subprocess.run(['sh', str(SCRIPT), *(['--rollback-to'] if rollback else []), shas['main']], cwd=repo,
                            env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert [folder.name for folder in (host / 'pages').iterdir()] == [shas['main']]
    pages = host / 'pages' / shas['main']
    assert sorted(path.name for path in pages.iterdir()) == ['commit', 'static']
    assert (pages / 'static' / 'library.html').read_text(encoding='utf-8') == 'image'
    assert (pages / 'commit').read_text(encoding='utf-8').strip() == shas['main']


def test_a_failed_deploy_leaves_the_old_image_its_pushed_pages(paged):
    repo, shas, env, host = paged
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env={**env, 'FAIL_HEALTH': '1'},
                            capture_output=True, text=True)
    assert result.returncode == 1
    pushed = host / 'pages' / shas['base']
    assert (pushed / 'static' / 'library.html').read_text(encoding='utf-8') == 'pushed'
    assert (pushed / 'commit').read_text(encoding='utf-8').strip() == shas['feature']


@pytest.mark.parametrize('fault', ['FAIL_HEALTH', 'FAIL_SMOKE'])
def test_a_failed_redeploy_of_the_same_commit_puts_its_pushed_pages_and_their_undo_copy_back(paged, fault):
    repo, shas, env, host = paged
    own = host / 'pages' / shas['main']
    for folder in ('static', 'previous/static'):
        (own / folder).mkdir(parents=True)
        (own / folder / 'library.html').write_text(folder, encoding='utf-8')
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env={**env, fault: '1'},
                            capture_output=True, text=True)
    assert result.returncode == 1
    for folder in ('static', 'previous/static'):
        assert (own / folder / 'library.html').read_text(encoding='utf-8') == folder
    assert sorted(path.name for path in own.parent.iterdir()) == sorted([shas['base'], shas['main']])


def test_an_image_whose_pages_cannot_be_read_is_refused_before_the_stop(tmp_path, paged):
    repo, shas, env, host = paged
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo,
                            env={**env, 'IMAGE_PAGES': str(tmp_path / 'none')}, capture_output=True, text=True)
    assert result.returncode == 1
    assert 'the app was not stopped' in (host / 'deploy.log').read_text(encoding='utf-8')
    assert 'docker compose stop' not in (tmp_path / 'calls').read_text(encoding='utf-8')


@pytest.mark.parametrize(('seconds', 'args', 'passes'), [(600, [], False), (1800, [], True),
                                                         (600, ['--before-release'], True)])
def test_only_a_public_release_needs_the_30_minute_trial(tmp_path, repo, seconds, args, passes):
    repo, shas = repo
    sha = release_commit(repo, '0.7.14')
    result = soaked(tmp_path, repo, shas['base'], sha, {'commit': sha, 'passed': True}, *args,
                    trial=passing_trial(sha, seconds=seconds))
    assert ('docker reached' in result.stderr) == passes
    assert ('a public release needs 30' in result.stderr) != passes


def test_a_deploy_before_release_ships_the_trial_image_of_the_exact_commit_and_marks_its_record(tmp_path, repo):
    repo, shas = repo
    shas = {**shas, 'main': release_commit(repo, '0.7.14')}
    env, host = fake_host(tmp_path, shas)
    result = subprocess.run(['sh', str(SCRIPT), '--before-release', shas['main']], cwd=repo, env=env,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    tag = f'pokesim:0.7.14-local-{shas["main"][:7]}'
    assert f'POKESIM_IMAGE={tag}' in (host / '.env').read_text(encoding='utf-8')
    calls = (tmp_path / 'calls').read_text(encoding='utf-8')
    # The image the trial ran ships as it is, so its revision label stays the exact commit.
    assert f'-e REVISION={shas["main"]} {tag} ' in calls
    assert '--build-arg' not in calls
    note = 'deployed UNRELEASED, before the v0.7.14 GitHub release (--before-release), backup backups/pre-local-'
    record = (host / 'deploy.log').read_text(encoding='utf-8').splitlines()[-1]
    assert record.split()[1:3] == [shas['main'], tag]
    assert note in record
    assert f'deploy: {note}' in result.stdout


def test_the_host_needs_no_internet_since_the_copy_helper_is_built_here_and_shipped_with_the_app_image(
        tmp_path, repo):
    """A host may have no internet. The deploy builds the copy helper here and ships it with the app image,
    and the host step builds and pulls nothing and runs no image the deploy did not ship."""
    repo, shas = repo
    result, host, calls = deploy_to_host(tmp_path, repo, shas)
    assert result.returncode == 0, result.stderr
    host_step = next(i for i, call in enumerate(calls) if call.startswith('ssh ') and shas['main'] in call)
    here, there = calls[:host_step], calls[host_step + 1:]
    assert any(call.startswith('docker build ') and 'pokesim-deploy-rsync:1' in call for call in here)
    shipped = {f'pokesim:0.7.0.dev0-local-{shas["main"][:7]}', 'pokesim-deploy-rsync:1'}
    assert any(call.startswith('docker save ') and shipped <= set(call.split()) for call in here)
    assert [call for call in there if call.split()[1] in ('build', 'pull')] == []
    assert [call for call in there if call.split()[1] == 'run' and ' alpine ' in f' {call} '] == []
    # Every ssh call fails rather than asks for a password.
    ssh = [call for call in calls if call.startswith(('ssh ', 'scp '))]
    assert all(call.split(' ', 1)[1].startswith('-o BatchMode=yes ') for call in ssh), ssh


def test_the_archive_takes_only_the_app_folder_compose_file_and_env(tmp_path, repo):
    """The archive held the failed deploys' folders beside the app, 4 GB that nothing restores, and the
    archive is most of the stop. It names what it takes, and everything else stays on disk, untouched."""
    import tarfile
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    (host / 'app' / 'backups').mkdir()
    (host / 'app' / 'backups' / 'user.zip').write_bytes(b'zip')
    left = [host / 'app.failed-20261201T000000Z' / 'app.sqlite', host / 'releases' / 'r' / 'x',
            host / 'hotfixes' / 'h.py', host / '.env.bak-1', host / 'compose.yaml.bak-1']
    for path in left:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('kept\n', encoding='utf-8')
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    archive, = (host / 'backups').glob('pre-local-*.tar.gz')
    with tarfile.open(archive) as tar:
        names = {name.removeprefix('./') for name in tar.getnames()}
    assert names == {'app', 'app/app.sqlite', 'compose.yaml', '.env'}
    assert all(path.read_text(encoding='utf-8') == 'kept\n' for path in left)
    assert (host / 'app' / 'backups' / 'user.zip').read_bytes() == b'zip'


@pytest.mark.parametrize('case', ['a backup with no json lists last', 'the last image cannot be removed'])
def test_a_good_deploy_exits_0_whatever_the_prune_finds(tmp_path, repo, case):
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    if case == 'a backup with no json lists last':
        (host / 'backups' / 'pre-local-fffffff-20260901T000000Z.tar.gz').write_bytes(b'')
    else:
        env['FAIL_RMI'] = '1'
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'deployed, backup backups/pre-local-' in (host / 'deploy.log').read_text(encoding='utf-8')


@pytest.mark.parametrize('case', ['healthy', 'FAIL_HEALTH', 'FAIL_SMOKE', 'a report names another folder',
                                  'another run has the folder now', 'a rollback'])
def test_a_healthy_deploy_removes_its_smoke_and_trial_work_folders_and_keeps_the_backup_and_inputs(
        tmp_path, repo, case):
    """Each deploy left its smoke and image trial copies behind, a copy of every adventure apiece, until the
    disk filled. A folder goes only when the commit file inside it names the report's commit, since a later run
    can reuse a work path, and a rollback removes none, since the older commit's reports can name such a path."""
    import json
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    sha = shas['main']
    chain = tmp_path / 'chain'
    smoke, trial, inputs, backup = chain / 'smoke', chain / 'trial', chain / 'inputs', chain / 'cold.tar.gz'
    (smoke / 'candidate').mkdir(parents=True)
    (trial / 'app').mkdir(parents=True)
    owner = shas['base'] if case == 'another run has the folder now' else sha
    for work in (smoke, trial):
        (work / 'commit').write_text(owner + '\n', encoding='utf-8')
    inputs.mkdir()
    (inputs / 'manifest.json').write_text('{}\n', encoding='utf-8')
    backup.write_bytes(b'archive')
    named = {'smoke': inputs, 'image-trial': chain} if case == 'a report names another folder' else \
        {'smoke': smoke, 'image-trial': trial}
    reports = Path(env['LIVE_SOAK_REPORTS'])
    for kind, work in named.items():
        path = reports / kind / f'{sha}.json'
        path.write_text(json.dumps({**json.loads(path.read_text(encoding='utf-8')), 'work': str(work)}),
                        encoding='utf-8')
    if case.startswith('FAIL_'):
        env[case] = '1'
    flags = ['--rollback-to'] if case == 'a rollback' else []
    result = subprocess.run(['sh', str(SCRIPT), *flags, sha], cwd=repo, env=env, capture_output=True, text=True)
    out = result.stdout + result.stderr
    assert result.returncode == (1 if case.startswith('FAIL_') else 0), out
    removed = case == 'healthy'
    assert smoke.exists() != removed and trial.exists() != removed
    if removed:
        assert f'removed the smoke work folder {smoke}' in out
        assert f'removed the image trial work folder {trial}' in out
    if case == 'a report names another folder':
        assert f'not a smoke work folder, kept: {inputs}' in out
        assert f'not an image trial work folder, kept: {chain}' in out
    if case == 'another run has the folder now':
        assert f'not a smoke work folder, kept: {smoke}' in out
        assert f'not an image trial work folder, kept: {trial}' in out
    if case == 'a rollback':
        assert 'deployed, backup backups/' in (host / 'deploy.log').read_text(encoding='utf-8')
        assert 'work folder' not in out
    assert (inputs / 'manifest.json').is_file() and backup.is_file()
    assert (reports / 'smoke' / f'{sha}.json').is_file() and (reports / 'image-trial' / f'{sha}.json').is_file()


def archives(host, *names):
    """Writes each archive in ``backups``, the first oldest, a day apart, with a json beside each pre-* one."""
    for age, name in enumerate(reversed(names), start=1):
        path = host / 'backups' / name
        path.write_bytes(b'archive')
        if name.startswith('pre-'):
            path.with_name(name.replace('.tar.gz', '.json')).write_text('{}\n', encoding='utf-8')
        os.utime(path, (time.time() - age * 86400,) * 2)


SIX = ('pre-local-1111111-20261101T000000Z.tar.gz', 'cold-20261102T000000Z.tar.gz',
       'rollback-from-2222222-20261103T000000Z.tar.gz', 'pre-local-3333333-20261104T000000Z.tar.gz',
       'cold-20261105T000000Z.tar.gz', 'pre-local-4444444-20261106T000000Z.tar.gz')
UNDO = 'rewind-undo-abcdef01-20261001T000000Z.tar.gz'


def archive_names(folder):
    return sorted(path.name for path in folder.glob('*.tar.gz'))


def test_a_deploy_leaves_2_archives_on_the_host_and_the_3_newest_older_ones_here(tmp_path, repo):
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    archives(host, UNDO, *SIX)
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    new, = (host / 'backups').glob(f'pre-local-{shas["main"][:7]}-*.tar.gz')
    assert archive_names(host / 'backups') == sorted([UNDO, SIX[-1], new.name])
    assert archive_names(tmp_path / 'copies') == sorted([*SIX[-4:], new.name])
    for folder in (host / 'backups', tmp_path / 'copies'):
        jsons = {path.name for path in folder.glob('pre-*.json')}
        assert jsons == {name.replace('.tar.gz', '.json') for name in archive_names(folder) if name.startswith('pre-')}


@pytest.mark.parametrize('case', ['the copy fails', 'the archive fails its test'])
def test_a_deploy_without_an_equal_copy_of_its_new_archive_removes_nothing_on_the_host(tmp_path, repo, case):
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    archives(host, *SIX)
    env['FAIL_SCP' if case == 'the copy fails' else 'FAIL_BACKUP'] = '1'
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env=env, capture_output=True, text=True)
    assert result.returncode == (0 if case == 'the copy fails' else 1), result.stdout + result.stderr
    assert set(SIX) <= set(archive_names(host / 'backups'))
    assert archive_names(tmp_path / 'copies') == []


@pytest.mark.parametrize('flags', [[], ['--rollback-to']], ids=['deploy', 'rollback'])
def test_without_the_copies_drive_a_deploy_is_refused_and_a_rollback_goes_on_and_removes_nothing(tmp_path, repo, flags):
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    archives(host, *SIX)
    (tmp_path / 'copies' / 'collected.json').unlink()
    result = subprocess.run(['sh', str(SCRIPT), *flags, shas['main']], cwd=repo, env=env, capture_output=True, text=True)
    assert result.returncode == (0 if flags else 1), result.stdout + result.stderr
    assert 'is its drive mounted?' in result.stderr
    assert ('docker compose stop -t 120' in (tmp_path / 'calls').read_text(encoding='utf-8')) == bool(flags)
    assert set(SIX) <= set(archive_names(host / 'backups'))
    assert list((tmp_path / 'copies').iterdir()) == []


@pytest.mark.parametrize('flags', [[], ['--check-space'], ['--rollback-to']], ids=['deploy', 'check', 'rollback'])
def test_only_a_rollback_goes_on_without_a_folder_for_the_copies(tmp_path, repo, flags):
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    archives(host, *SIX)
    del env['BACKUP_COPIES']
    result = subprocess.run(['sh', str(SCRIPT), *flags, shas['main']], cwd=repo, env=env, capture_output=True, text=True)
    rollback = flags == ['--rollback-to']
    assert (result.returncode == 0) == rollback, result.stdout + result.stderr
    assert 'set BACKUP_COPIES to the folder' in result.stderr
    if rollback:
        assert 'deployed, backup backups/' in (host / 'deploy.log').read_text(encoding='utf-8')
    assert set(SIX) <= set(archive_names(host / 'backups'))


def test_check_space_counts_the_backup_that_fetch_copies_here(tmp_path, repo):
    """The check runs before tools/live_soak.py fetch, the deploy after it."""
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    env['LIVE_SOAK_ROOT'] = str(tmp_path / 'soak')
    calls = tmp_path / 'room'
    python = tmp_path / 'bin' / 'python3'
    python.write_text(python.read_text(encoding='utf-8').replace(
        '#!/bin/sh\n', f'#!/bin/sh\ncase "$1" in *host_backups.py) echo "$2 $3" >> "{calls}" ;; esac\n', 1), encoding='utf-8')
    for args in (['--check-space'], [shas['main']]):
        subprocess.run(['sh', str(SCRIPT), *args], cwd=repo, env=env, capture_output=True, text=True, check=True)
    assert calls.read_text(encoding='utf-8').splitlines() == ['room --before-fetch', 'room host', 'keep host']


@pytest.mark.parametrize('ends', [True, False])
def test_a_deploy_waits_for_a_removal_of_older_backups_on_the_host(tmp_path, repo, ends):
    """host_backups.py keep holds the deploy's lock while it hashes, and a rollback was refused in that moment."""
    import fcntl
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    if not ends:
        # The wait runs out at once.
        real = shutil.which('flock')
        (tmp_path / 'bin' / 'flock').write_text(f'#!/bin/sh\n[ "$1" = -w ] && exit 1\nexec "{real}" "$@"\n', encoding='utf-8')
        (tmp_path / 'bin' / 'flock').chmod(0o755)
    held = os.open(host, os.O_RDONLY)
    fcntl.flock(held, fcntl.LOCK_EX)
    process = subprocess.Popen(['sh', str(SCRIPT), '--rollback-to', shas['main']], cwd=repo, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = []
    try:
        for line in process.stdout:
            lines.append(line)
            if 'waiting up to 10 minutes' in line:
                break
        if ends:
            assert not (host / 'deploy.lock').exists()
            fcntl.flock(held, fcntl.LOCK_UN)
        lines += process.stdout
        code = process.wait(timeout=60)
    finally:
        os.close(held)
        process.kill()
    out = ''.join(lines)
    assert 'waiting up to 10 minutes' in out
    assert code == (0 if ends else 1), out
    assert ends or 'still removing older backups after 10 minutes' in out


@pytest.mark.parametrize('free_gb, passes', [(7, False), (8, True)])
def test_check_space_uses_the_deploys_sum_and_a_gb_for_the_image_and_changes_nothing(tmp_path, repo, free_gb, passes):
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    # An app folder of 5 GB with a floor of 2 GB, and the image's 1 GB.
    env['MIN_FREE_GB'] = '2'
    free_kb = free_gb * 2**20
    (tmp_path / 'bin' / 'df').write_text('#!/bin/sh\necho "Filesystem 1024-blocks Used Available Capacity Mounted"\n'
                                         f'echo "fake 99999999 1 {free_kb} 50% /"\n', encoding='utf-8')
    (tmp_path / 'bin' / 'du').write_text('#!/bin/sh\n[ "$*" = "-sk app" ] && echo "5242880 app"\nexit 0\n', encoding='utf-8')
    for tool in ('df', 'du'):
        (tmp_path / 'bin' / tool).chmod(0o755)
    before = sorted(str(path) for path in host.rglob('*'))
    result = subprocess.run(['sh', str(SCRIPT), '--check-space'], cwd=repo, env=env, capture_output=True, text=True)
    assert result.returncode == (0 if passes else 1), result.stdout + result.stderr
    assert ('the host has room' if passes else 'refused: 7 GB free, 8 GB needed') in result.stdout
    assert sorted(str(path) for path in host.rglob('*')) == before
    assert 'compose' not in (tmp_path / 'calls').read_text(encoding='utf-8')


def test_check_space_refuses_when_the_copies_drive_is_not_there(tmp_path, repo):
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    env['BACKUP_COPIES'] = str(tmp_path / 'gone')
    result = subprocess.run(['sh', str(SCRIPT), '--check-space'], cwd=repo, env=env, capture_output=True, text=True)
    assert result.returncode == 1
    assert 'is its drive mounted?' in result.stderr
    assert not (tmp_path / 'gone').exists()


def test_the_space_check_sizes_the_backup_from_the_newest_archive_of_any_kind(tmp_path, repo):
    """With a cold backup newest and no pre-* archive, the check counted nothing and a full disk passed."""
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    archives(host, 'rewind-undo-abcdef01-20261001T000000Z.tar.gz')
    (host / 'backups' / 'cold-20261105T000000Z.tar.gz').write_bytes(os.urandom(2 * 2**20))
    # 100 KB free, under twice the 2 MB the cold backup holds.
    (tmp_path / 'bin' / 'df').write_text('#!/bin/sh\necho "Filesystem 1024-blocks Used Available Capacity Mounted"\n'
                                         'echo "fake 1000 900 100 90% /"\n', encoding='utf-8')
    (tmp_path / 'bin' / 'df').chmod(0o755)
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env=env, capture_output=True, text=True)
    assert result.returncode == 1
    assert 'refused: 0 GB free' in result.stdout + result.stderr
    assert 'docker compose stop -t 120' not in (tmp_path / 'calls').read_text(encoding='utf-8')


@pytest.mark.parametrize('du, refusal', [('echo "8388608 app"', 'refused: 5 GB free, 8 GB needed'),
                                         ('exit 1', 'refused: the size of app/ could not be read')],
                         ids=['counted', 'unread'])
def test_the_space_check_counts_the_copy_of_the_app_folder(tmp_path, repo, du, refusal):
    """The copy sits beside the app until its archive passes, so it needs the app folder's size, and a size
    that cannot be read refuses."""
    import shutil
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    # 5 GB free on both machines, and an app folder of 8 GB.
    (tmp_path / 'bin' / 'df').write_text('#!/bin/sh\necho "Filesystem 1024-blocks Used Available Capacity Mounted"\n'
                                         'echo "fake 10485760 5242880 5242880 50% /"\n', encoding='utf-8')
    (tmp_path / 'bin' / 'du').write_text(f'#!/bin/sh\n[ "$*" = "-sk app" ] && {{ {du}; exit 0; }}\n'
                                         f'exec "{shutil.which("du")}" "$@"\n', encoding='utf-8')
    for tool in ('df', 'du'):
        (tmp_path / 'bin' / tool).chmod(0o755)
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env=env, capture_output=True, text=True)
    assert result.returncode == 1, result.stdout + result.stderr
    assert refusal in result.stdout + result.stderr
    assert 'docker compose stop -t 120' not in (tmp_path / 'calls').read_text(encoding='utf-8')


def test_the_folder_is_copied_while_the_app_runs_and_archived_once_the_new_image_plays(tmp_path, repo):
    """The archive and its test kept the app down about 11 of the deploy's minutes. The copy is made while
    the games play and the archive after they play again, so the stop holds only what changed. Both run at
    a low CPU weight and idle disk priority: nice inside a container ranks it only against its own
    processes, not the app's. The copy goes once its archive passes."""
    repo, shas = repo
    result, host, calls = deploy_to_host(tmp_path, repo, shas)
    assert result.returncode == 0, result.stdout + result.stderr

    def first(text):
        return next(i for i, line in enumerate(calls) if text in line)
    copy = first(' pokesim-deploy-rsync:1 ionice -c 3 rsync ')
    assert calls[copy].startswith('docker run --rm --cpu-shares 128 -v ')
    stop, up, smoke = first('docker compose stop'), first('docker compose up'), first('docker exec ')
    archive = first(' pokesim-deploy-rsync:1 ionice -c 3 sh -c tar czf ')
    assert calls[archive].startswith('docker run --rm --cpu-shares 128 -v ')
    assert not [line for line in calls if ' nice ' in f' {line} ' and 'docker run' in line]
    assert copy < stop < up < smoke < archive
    assert not list((host / 'backups').glob('*.copy'))
    assert f'POKESIM_IMAGE=pokesim:0.7.0.dev0-local-{shas["main"][:7]}' in (host / '.env').read_text(encoding='utf-8')
    assert 'deployed, backup backups/pre-local-' in (host / 'deploy.log').read_text(encoding='utf-8')
    assert not (host / 'deploy.lock').exists()


def test_a_database_written_at_the_stop_reaches_the_archive_with_its_size_and_mtime_unchanged(tmp_path, repo):
    """The stop's last write can keep a database's size and land in its mtime's tick, so the pass before
    the stop leaves the databases out and the stopped pass copies each one whole."""
    import tarfile
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    at_stop = tmp_path / 'at-stop'
    at_stop.write_text('touch -r app/app.sqlite "$0.ref" && echo 3 > app/app.sqlite && touch -r "$0.ref" app/app.sqlite\n',
                       encoding='utf-8')
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env={**env, 'AT_STOP': str(at_stop)},
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    archive, = (host / 'backups').glob('pre-local-*.tar.gz')
    with tarfile.open(archive) as tar:
        assert tar.extractfile('./app/app.sqlite').read() == b'3\n'


@pytest.mark.parametrize('code, deployed', [(24, True), (23, False)], ids=['a-file-went', 'error'])
def test_a_copy_error_while_the_app_runs_refuses_and_a_file_that_went_does_not(tmp_path, repo, code, deployed):
    """rsync exits 24 when a file goes while it is read, as the app's own files do. The stopped pass copies
    what is there at the stop. A refusal removes the copy, which is worth nothing then, and a full disk is
    its likeliest cause."""
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env={**env, 'RSYNC_EXIT_1': str(code)},
                            capture_output=True, text=True)
    assert (result.returncode == 0) is deployed, result.stdout + result.stderr
    calls = (tmp_path / 'calls').read_text(encoding='utf-8')
    assert ('docker compose stop -t 120' in calls) is deployed
    assert not list((host / 'backups').glob('*.copy'))
    if not deployed:
        assert 'refused: the copy before the stop failed (rsync exit 23)' in result.stdout


@pytest.mark.parametrize('failing, code', [(2, 24), (2, 23)], ids=['a-file-went', 'error'])
def test_any_copy_error_at_the_stop_starts_the_old_image_on_its_own_folder(tmp_path, repo, failing, code):
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo,
                            env={**env, f'RSYNC_EXIT_{failing}': str(code)}, capture_output=True, text=True)
    assert result.returncode == 1
    assert 'failed: the copy at the stop failed, pokesim:old runs again' in (host / 'deploy.log').read_text(
        encoding='utf-8')
    calls = (tmp_path / 'calls').read_text(encoding='utf-8')
    assert calls.count('docker compose up') == 1 and 'docker exec ' not in calls
    # The copy goes before the old image starts, so a full disk leaves the games room to save.
    assert -1 < calls.find(' pokesim-deploy-rsync:1 rm -rf backups/pre-local-') < calls.find('docker compose up')
    assert not list((host / 'backups').glob('*.copy'))
    assert (host / '.env').read_text(encoding='utf-8') == 'POKESIM_IMAGE=pokesim:old\n'
    assert (host / 'app' / 'app.sqlite').read_text(encoding='utf-8') == '1\n'


def test_a_failed_archive_keeps_the_copy_and_the_next_deploy_refuses_until_it_goes(tmp_path, repo):
    """Until its archive passes gzip -t, the copy is the only backup of the folder from before the deploy."""
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    command = ['sh', str(SCRIPT), shas['main']]
    failed = subprocess.run(command, cwd=repo, env={**env, 'FAIL_BACKUP': '1'}, capture_output=True, text=True)
    assert failed.returncode == 1
    copy, = (host / 'backups').glob('pre-local-*.copy')
    assert (copy / 'app' / 'app.sqlite').read_text(encoding='utf-8') == '1\n'
    assert (copy / '.env').read_text(encoding='utf-8') == 'POKESIM_IMAGE=pokesim:old\n'
    assert f'so backups/{copy.name} stays' in (host / 'deploy.log').read_text(encoding='utf-8')
    assert 'POKESIM_IMAGE=pokesim:0.7.0.dev0-local-' in (host / '.env').read_text(encoding='utf-8')
    stops = (tmp_path / 'calls').read_text(encoding='utf-8').count('docker compose stop')
    again = subprocess.run(command, cwd=repo, env=env, capture_output=True, text=True)
    assert again.returncode == 1
    assert f'refused: backups/{copy.name} is left by a deploy that did not finish' in again.stdout
    assert f'rm -rf /w/backups/{copy.name}' in again.stdout
    assert (tmp_path / 'calls').read_text(encoding='utf-8').count('docker compose stop') == stops
    assert copy.is_dir()


def test_a_failed_restart_says_the_app_is_down(tmp_path, repo):
    repo, shas = repo
    result, host, calls = deploy_to_host(tmp_path, repo, shas, FAIL_UP=True)
    assert result.returncode == 1
    log = (host / 'deploy.log').read_text(encoding='utf-8')
    assert 'pokesim:old did not come back up, the app is down' in log
    assert 'runs again' not in log and 'rolled back' not in log
    assert (host / '.env').read_text(encoding='utf-8') == 'POKESIM_IMAGE=pokesim:old\n'


@pytest.mark.parametrize('fault', ['FAIL_HEALTH', 'FAIL_SMOKE'])
@pytest.mark.parametrize('old_wal', [False, True], ids=['clean-stop', 'backup-has-wal'])
def test_a_failure_after_the_new_image_started_brings_back_data_the_old_image_opens(tmp_path, repo, fault, old_wal):
    """SQLite would play the new image's journal or -wal back into the restored database, so neither
    stays, and a -wal the backup holds comes back with its database. app/backups holds users' own
    backups, which the copy leaves out, so the restore never deletes them."""
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    if old_wal:
        (host / 'app' / 'app.sqlite-wal').write_text('1\n', encoding='utf-8')
    (host / 'app' / 'backups').mkdir()
    (host / 'app' / 'backups' / 'user.zip').write_bytes(b'zip')
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env={**env, fault: '1'},
                            capture_output=True, text=True)
    assert result.returncode == 1
    assert 'pokesim:old runs again' in (host / 'deploy.log').read_text(encoding='utf-8')
    assert (host / 'app' / 'app.sqlite').read_text(encoding='utf-8') == '1\n'
    assert not (host / 'app' / 'app.sqlite-journal').exists()
    assert not (host / 'app' / 'app.sqlite-shm').exists()
    wal = host / 'app' / 'app.sqlite-wal'
    assert (wal.read_text(encoding='utf-8') if wal.exists() else None) == ('1\n' if old_wal else None)
    assert (host / '.env').read_text(encoding='utf-8') == 'POKESIM_IMAGE=pokesim:old\n'
    assert (host / 'app' / 'backups' / 'user.zip').read_bytes() == b'zip', "the restore deleted a user's backup"


def test_a_second_deploy_is_refused_while_the_first_runs_however_long_it_takes(tmp_path, repo):
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    calls, release = tmp_path / 'calls', tmp_path / 'release'
    command = ['sh', str(SCRIPT), shas['main']]
    first = subprocess.Popen(command, cwd=repo, env={**env, 'HOLD': str(release)}, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 60
        while not calls.exists() or 'docker compose stop -t 120' not in calls.read_text(encoding='utf-8'):
            assert first.poll() is None and time.monotonic() < deadline, 'the first deploy never stopped the app'
            time.sleep(0.05)
        # The first deploy has held the host for 20 minutes by now.
        then = time.time() - 20 * 60
        os.utime(host / 'deploy.lock', (then, then))
        second = subprocess.run(command, cwd=repo, env=env, capture_output=True, text=True)
    finally:
        release.touch()
        out, err = first.communicate(timeout=60)
    assert second.returncode == 1, second.stdout
    assert 'another deploy is running' in second.stderr
    assert first.returncode == 0, err
    assert calls.read_text(encoding='utf-8').count('docker compose stop') == 1


def test_a_deploy_is_refused_when_the_host_changed_after_its_checks(tmp_path, repo):
    """The checks read the base commit, then another deploy shipped the feature commit first."""
    repo, shas = repo
    result, host, calls = deploy_to_host(tmp_path, repo, shas, running=shas['feature'])
    assert result.returncode == 1
    assert f'refused: the host runs {shas["feature"]} now, not the {shas["base"]}' in (host / 'deploy.log').read_text(
        encoding='utf-8')
    assert 'docker compose stop -t 120' not in calls
    assert (host / '.env').read_text(encoding='utf-8') == 'POKESIM_IMAGE=pokesim:old\n'


def wal_store(path):
    """A file whose header says WAL, in bytes 18 and 19, which SQLite writes when a database switches."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'SQLite format 3\x00\x10\x00\x02\x02' + bytes(80))


@pytest.mark.parametrize('rollback', [False, True], ids=['deploy', 'rollback'])
@pytest.mark.parametrize('store', ['app.sqlite', 'adventures/abc/pokesim.sqlite', None],
                         ids=['registry', 'adventure', 'none'])
def test_a_commit_older_than_the_wal_safe_one_is_refused_under_the_lock_while_any_store_is_in_wal(
        tmp_path, repo, rollback, store):
    """An image older than WAL_SAFE_FROM may copy a WAL store without its -wal, so it never runs on one. The
    check read only the registry, before the lock, while each adventure store switches at its own open."""
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    env['WAL_SAFE_FROM'] = shas['feature']
    if store:
        wal_store(host / 'app' / store)
    args = ['--rollback-to'] * rollback + [shas['main']]
    result = subprocess.run(['sh', str(SCRIPT), *args], cwd=repo, env=env, capture_output=True, text=True)
    if not store:
        assert result.returncode == 0, result.stderr
        return
    assert result.returncode == 1
    assert (f'refused: {shas["main"][:7]} does not contain {shas["feature"][:7]}, the oldest commit whose copies '
            'keep the -wal, and stores in WAL mode on the host: 1') in (host / 'deploy.log').read_text(encoding='utf-8')
    assert 'docker compose stop -t 120' not in (tmp_path / 'calls').read_text(encoding='utf-8')
    assert (host / '.env').read_text(encoding='utf-8') == 'POKESIM_IMAGE=pokesim:old\n'


def test_a_store_whose_header_cannot_be_read_is_refused_under_the_lock(tmp_path, repo):
    """A header that could not be read said nothing about WAL, so it must not count as a store that is not.
    The store is unreadable by its mode, so the test runs as a user other than root, as CI does."""
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    env['WAL_SAFE_FROM'] = shas['feature']
    store = host / 'app' / 'adventures' / 'abc' / 'pokesim.sqlite'
    wal_store(store)
    store.chmod(0)
    try:
        result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env=env, capture_output=True, text=True)
    finally:
        store.chmod(0o600)
    assert result.returncode == 1
    assert "refused: could not read the stores' journal modes" in (host / 'deploy.log').read_text(encoding='utf-8')
    assert 'docker compose stop -t 120' not in (tmp_path / 'calls').read_text(encoding='utf-8')
    assert (host / '.env').read_text(encoding='utf-8') == 'POKESIM_IMAGE=pokesim:old\n'


@pytest.mark.parametrize('late', ['', '1'], ids=['passed', 'failed'])
def test_an_ordinary_deploy_looks_once_more_at_the_jobs_it_did_not_wait_for(tmp_path, repo, late):
    """The app already runs then, so a late failure is told and does not fail the deploy."""
    repo, shas = repo
    result, host, _ = deploy_to_host(tmp_path, repo, shas, LATE_GATE=late)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'deployed, backup backups/' in (host / 'deploy.log').read_text(encoding='utf-8')
    ask = f'check-gates --repo afk-sapien/PokeSim --sha {shas["main"]} --ordinary-deploy'
    assert (tmp_path / 'bin' / 'gate').read_text(encoding='utf-8').splitlines() == [
        ask, ask + ' --wait-all --timeout 3600']
    assert ('failed or did not finish after the deploy' in result.stderr) == bool(late)


def test_a_failed_ordinary_deploy_does_not_wait_for_the_jobs_left(tmp_path, repo):
    repo, shas = repo
    result, _, _ = deploy_to_host(tmp_path, repo, shas, FAIL_HEALTH=True)
    assert result.returncode == 1
    assert '--wait-all' not in (tmp_path / 'bin' / 'gate').read_text(encoding='utf-8')


@pytest.mark.parametrize('wal_safe', ['feature', 'base'], ids=['lacks-wal-safe', 'both-empty'])
def test_a_rollback_hands_the_host_step_each_value_in_its_place_when_some_are_empty(tmp_path, repo, wal_safe):
    """ssh joins its arguments by spaces for the host's shell, so an empty one vanished and the ones after it
    moved. A rollback has no compose.yaml to check, and a commit with WAL_SAFE_FROM no missing commit to name."""
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    env['WAL_SAFE_FROM'] = shas[wal_safe]
    result = subprocess.run(['sh', str(SCRIPT), '--rollback-to', shas['main']], cwd=repo, env=env,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert 'deployed, backup backups/pre-local-' in (host / 'deploy.log').read_text(encoding='utf-8')
    calls = (tmp_path / 'calls').read_text(encoding='utf-8')
    # The stores' journal modes are read only for a commit without WAL_SAFE_FROM.
    assert calls.count('for f in app/app.sqlite app/adventures/') == (wal_safe == 'feature')


def test_the_wal_safe_commit_deploys_on_wal_stores(tmp_path, repo):
    repo, shas = repo
    env, host = fake_host(tmp_path, shas)
    env['WAL_SAFE_FROM'] = shas['main']
    wal_store(host / 'app' / 'adventures' / 'abc' / 'pokesim.sqlite')
    result = subprocess.run(['sh', str(SCRIPT), shas['main']], cwd=repo, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
