"""tools/push_static.sh puts a pushed commit's pages on a running app, and tools/web_only.py says when it may."""
import os
import subprocess
from pathlib import Path

import pytest

from tools.web_only import app_changes, ci_changes, main

SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'push_static.sh'
# The fake ssh, docker and curl are shell scripts on PATH, which Windows does not run.
pytestmark = pytest.mark.linux_host
PAGE = 'pokesim/web/static/library.js'


@pytest.mark.parametrize('path', [PAGE, 'tests/test_x.py', 'docs/operations.md', 'AGENTS.md', 'tools/push_static.sh',
                                  '.github/workflows/ci.yml'])
def test_pages_tests_docs_and_tools_need_no_new_image(path):
    assert app_changes([PAGE, path]) == []


@pytest.mark.parametrize('path', [
    'pokesim/web/pages.py', 'pokesim/web/static.py', 'pokesim/web/static/tool.py', 'pokesim/app/static/x.js',
    'packages/pokecore/src/x.py', 'uv.lock', 'pyproject.toml', 'setup.py', 'Dockerfile', '.dockerignore',
    'compose.yaml', 'compose.quickstart.yaml', 'licenses/x.txt',
    # Browsers keep a font for a year under the fixed address its preload and stylesheet share.
    'pokesim/web/static/fonts/a.woff2'])
def test_anything_else_the_image_holds_needs_one(path):
    assert app_changes([PAGE, path]) == [path]


@pytest.mark.parametrize(('paths', 'other'), [
    ([PAGE, 'docs/web.md', 'README.md', 'tests/browser/test_a.py', 'tests/library.test.cjs'], []),
    ([PAGE, 'docs/images/library.jpg', 'docs/design/goal-queue/phone.png', 'docs/images/gen1-live.gif'], []),
    # Python tests read the data in docs/validation.
    ([PAGE, 'docs/validation/gen1-symbols.json'], ['docs/validation/gen1-symbols.json']),
    ([PAGE, 'tests/test_delivery.py'],['tests/test_delivery.py']),
    ([PAGE, 'tests/conftest.py'], ['tests/conftest.py']),
    ([PAGE, 'tools/web_only.py'], ['tools/web_only.py']),
    ([PAGE, '.github/workflows/ci.yml'], ['.github/workflows/ci.yml']),
    ([PAGE, 'pokesim/web/pages.py'], ['pokesim/web/pages.py']),
    (['docs/web.md'], ['docs/web.md']),
    ([], ['no page changed']),
])
def test_ci_keeps_the_full_run_for_all_but_pages_docs_and_web_tests(paths, other):
    assert ci_changes(paths) == other


@pytest.mark.parametrize('running', ['', '<no value>', 'HEAD', '--stat', 'a' * 40])
def test_an_unknown_running_commit_is_refused(running):
    with pytest.raises(SystemExit, match='web only: '):
        main(['app', running, 'b' * 40])


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), '-c', 'user.name=test', '-c', 'user.email=test@example.com', *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, **files):
    """Commits files under static, named with _ for the dot, or any path that has its dot."""
    for name, text in files.items():
        path = repo / (name if '.' in name else f'pokesim/web/static/{name.replace("_", ".")}')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', 'change')
    git(repo, 'push', '-q', 'origin', 'main')
    return git(repo, 'rev-parse', 'HEAD')


class Server:
    """A host folder whose container runs the repository's first commit, and the commands that reach it."""

    def __init__(self, tmp_path):
        self.repo, self.host, self.tools = tmp_path / 'repo', tmp_path / 'host', tmp_path / 'bin'
        git(tmp_path, 'init', '-q', '--bare', '-b', 'main', 'origin.git')
        git(tmp_path, 'init', '-q', '-b', 'main', 'repo')
        git(self.repo, 'remote', 'add', 'origin', str(tmp_path / 'origin.git'))
        self.app = commit(self.repo, library_html='<script src="/static/library.js">', library_js='let a = 1',
                          auth_html='<script src="/static/library.js">', panel_css='a {}', old_js='let old', **{'stylelint.config.mjs': '', 'tools/stylelint/plugins.mjs': '',
                                               'pokesim/app.py': '1\n', '.gitignore': 'node_modules\n'})
        self.pages = self.host / 'pages' / self.app
        self.static = self.pages / 'static'
        self.static.mkdir(parents=True)
        for file in (self.repo / 'pokesim/web/static').iterdir():
            (self.static / file.name).write_bytes(file.read_bytes())
        (self.pages / 'commit').write_text(self.app + '\n', encoding='utf-8')
        (self.host / '.env').write_text('PUBLIC_URL=https://app.example\n', encoding='utf-8')
        self.tools.mkdir()
        self.fake('ssh', 'while [ "$1" = -o ]; do shift 2; done; shift; exec sh -c "$*"')
        self.fake('docker', f'case "$1 $2" in "compose ps") echo f00d ;; "compose port") echo 0.0.0.0:8950 ;; '
                            f'"inspect "*) echo ${{RUNNING:-{self.app}}} ;; esac')
        # Serves the folder as the app does, or an old library.js when STALE is set. With ACCOUNTS the Library
        # redirects to the sign-in page, which curl answers with no body and no error, and without them the
        # sign-in page redirects to the Library. The app stamps every asset with its bytes but the font.
        self.fake('curl', f'for url; do :; done; path=${{url#http://127.0.0.1:8950}}; cd "{self.static}" || exit\n'
                          'case $path in\n/) [ -z "${ACCOUNTS:-}" ] || exit 0; page=library.html ;;\n'
                          '/login) [ -n "${ACCOUNTS:-}" ] || exit 0; page=auth.html ;;\n'
                          '/static/library.js) if [ -n "${STALE:-}" ]; then echo old; else cat library.js; fi; exit ;;\n'
                          '*) [ -f "${path#/static/}" ] || exit 22; cat "${path#/static/}"; exit ;;\nesac\n'
                          'cat "$page" && printf \'"/static/fonts/panel.woff2?v=2" "/static/library.js?v=%s"\' '
                          '"${MARK:-$(sha256sum library.js | cut -c1-12)}"')
        self.fake('node', 'grep -q "syntax error" "$2" && exit 1; exit 0')
        lint = self.repo / 'node_modules' / '.bin' / 'stylelint'
        lint.parent.mkdir(parents=True)
        lint.write_text('#!/bin/sh\n! grep -q "bad rule" "$1"\n', encoding='utf-8')
        lint.chmod(0o755)

    def fake(self, name, body):
        (self.tools / name).write_text(f'#!/bin/sh\n{body}\n', encoding='utf-8')
        (self.tools / name).chmod(0o755)

    def push(self, what, **env):
        return subprocess.run(['sh', str(SCRIPT), what], cwd=self.repo, capture_output=True, text=True, timeout=60,
                              env={**os.environ, 'PATH': f'{self.tools}{os.pathsep}{os.environ["PATH"]}',
                                   'DEPLOY_HOST': 'host', 'DEPLOY_DIR': str(self.host), **env})

    def serves(self):
        return tuple((folder / name).read_text(encoding='utf-8').strip()
                     for folder, name in ((self.static, 'library.js'), (self.pages, 'commit')))

    def files(self):
        return sorted(path.name for path in self.static.iterdir())


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path)


@pytest.mark.parametrize('accounts', ['', '1'])
def test_a_push_serves_the_new_pages_names_both_commits_and_undo_puts_the_old_ones_back(server, accounts):
    before = server.files()
    git(server.repo, 'rm', '-q', 'pokesim/web/static/old.js')
    sha = commit(server.repo, library_js='let a = 2', new_js='let b')
    result = server.push(sha, ACCOUNTS=accounts)
    assert result.returncode == 0, result.stderr
    assert server.serves() == ('let a = 2', sha)
    after = server.files()
    assert after == sorted({*before, 'new.js'} - {'old.js'})
    assert f'pages come from {sha}' in result.stdout and f'the container runs {server.app}' in result.stdout
    assert '3 files changed' in result.stdout and 'panel.css' not in result.stdout

    result = server.push('--undo', ACCOUNTS=accounts)
    assert result.returncode == 0, result.stderr
    assert server.serves() == ('let a = 1', server.app) and server.files() == before
    assert server.push('--undo', ACCOUNTS=accounts).returncode == 0
    assert server.serves() == ('let a = 2', sha) and server.files() == after


def test_pushing_the_same_bytes_records_the_commit_and_keeps_the_copy_undo_needs(server):
    commit(server.repo, library_js='let a = 2')
    assert server.push(git(server.repo, 'rev-parse', 'HEAD')).returncode == 0
    merged = commit(server.repo, **{'docs/web.md': 'text'})
    assert server.push(merged).returncode == 0
    assert server.serves() == ('let a = 2', merged)
    assert server.push('--undo').returncode == 0
    assert server.serves() == ('let a = 1', server.app)


def test_old_bytes_from_the_app_put_the_old_pages_back(server):
    before = server.files()
    git(server.repo, 'rm', '-q', 'pokesim/web/static/old.js')
    sha = commit(server.repo, library_js='let a = 2', new_js='let b')
    result = server.push(sha, STALE='1')
    assert result.returncode == 1
    assert 'does not serve the new bytes' in result.stderr
    assert server.serves() == ('let a = 1', server.app) and server.files() == before
    assert 'no earlier copy' in server.push('--undo').stderr


@pytest.mark.parametrize('accounts', ['', '1'])
def test_a_first_page_that_names_old_bytes_puts_the_old_pages_back(server, accounts):
    result = server.push(commit(server.repo, library_js='let a = 2'), ACCOUNTS=accounts, MARK='0123456789ab')
    assert result.returncode == 1
    assert 'the first page names old bytes of /static/library.js' in result.stderr
    assert server.serves() == ('let a = 1', server.app)


def test_a_tar_cut_at_a_file_boundary_changes_nothing(server):
    """A cut tar that ends between two files unpacks with no error, so only its checksum tells."""
    sha = commit(server.repo, library_js='let a = 2', new_js='let b')
    cut = ('import sys, tarfile\nlast = tarfile.open(sys.argv[1]).getmembers()[-1]\n'
           'sys.stdout.buffer.write(open(sys.argv[1], "rb").read()[:last.offset])\n')
    server.fake('ssh', 'while [ "$1" = -o ]; do shift 2; done; shift\n'
                       f'case $* in *incoming*) cat > "$0.tar"; python3 -I -c \'{cut}\' "$0.tar" | sh -c "$*"; exit ;; esac\n'
                       'exec sh -c "$*"')
    result = server.push(sha)
    assert result.returncode == 1
    assert 'the pages did not arrive whole' in result.stderr
    assert server.serves() == ('let a = 1', server.app) and 'new.js' not in server.files()


@pytest.mark.parametrize(('files', 'message'), [
    ({'library_js': 'syntax error'}, 'do not pass the lint'),
    ({'panel_css': 'bad rule'}, 'do not pass the lint'),
    ({'library_js': 'let a = 2', 'pokesim/app.py': '2\n'}, 'needs more than new pages'),
    ({'library_js': 'let a = 2', 'panel_woff2': 'font'}, 'needs more than new pages'),
])
def test_a_change_that_fails_the_lint_or_is_not_only_pages_is_refused(server, files, message):
    result = server.push(commit(server.repo, **files))
    assert result.returncode == 1
    assert message in result.stderr
    assert server.serves() == ('let a = 1', server.app)


def test_a_commit_that_is_not_pushed_or_not_named_in_full_is_refused(server):
    (server.repo / 'pokesim/web/static/library.js').write_text('let a = 2', encoding='utf-8')
    git(server.repo, 'commit', '-qam', 'local')
    sha = git(server.repo, 'rev-parse', 'HEAD')
    assert 'on no remote branch' in server.push(sha).stderr
    assert 'not a full commit sha' in server.push(sha[:7]).stderr
    assert 'not a full commit sha' in server.push('main').stderr
    assert server.serves() == ('let a = 1', server.app)


def test_a_host_without_a_pages_folder_or_with_a_deploy_running_is_refused(server):
    sha = commit(server.repo, library_js='let a = 2')
    with subprocess.Popen(['flock', str(server.host), 'sh', '-c', 'echo held; read done'], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as holder:
        assert holder.stdout.readline() == 'held\n'
        assert 'another push is running' in server.push(sha).stderr
        holder.stdin.write('\n')
    server.pages.rename(server.host / 'gone')
    assert 'no pages folder' in server.push(sha).stderr
