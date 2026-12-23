"""Say whether the difference between two commits is only pages and their assets.

  python3 tools/web_only.py app <running commit> <commit>
  python3 tools/web_only.py ci <base commit> <commit>

`app` asks whether a running container needs nothing but new pages: nothing the image is built from changed
outside pokesim/web/static, and no font did. Tests, docs and tools are not in the app, so they do not count.
`ci` asks whether a change needs only the web checks: it touches pokesim/web/static, and otherwise only
Markdown and pictures in docs, the browser tests and the Node tests.
Both exit 0 for yes, and 1 for no with the paths that say so.
"""
from __future__ import annotations

import re
import subprocess
import sys

STATIC = 'pokesim/web/static/'
IMAGE = ('pokesim/', 'packages/', 'licenses/')
IMAGE_FILES = {'Dockerfile', '.dockerignore', 'uv.lock', 'pyproject.toml', 'setup.py', 'LICENSE',
               'THIRD_PARTY_NOTICES.md', 'tools/bundle_dependency_sources.py'}
COMPOSE = re.compile(r'(docker-)?compose[^/]*\.ya?ml')
WEB_CHECKED = re.compile(r'docs/.*\.(md|png|jpg|gif)|[^/]+\.md|tests/browser/.*|tests/[^/]+\.test\.cjs')


def is_page(path):
    return path.startswith(STATIC) and not path.endswith('.py')


def app_changes(paths):
    """The changed paths that need a new image. A font does: browsers keep it for a year at an address that
    does not change with its bytes."""
    return [path for path in paths if path.endswith('.woff2') or not is_page(path)
            and (path.startswith(IMAGE) or path in IMAGE_FILES or COMPOSE.fullmatch(path))]


def ci_changes(paths):
    """The changed paths that need more than the web checks. With no page among them, all of them do."""
    if not any(map(is_page, paths)):
        return list(paths) or ['no page changed']
    return [path for path in paths if not is_page(path) and not WEB_CHECKED.fullmatch(path)]


def changed(old, new):
    """Every path the two commits differ in. A moved file counts at both ends."""
    for commit in (old, new):
        if not re.fullmatch(r'[0-9a-f]{40}', commit):
            raise SystemExit(f'web only: {commit!r} is not a full commit sha')
    result = subprocess.run(['git', 'diff', '--name-only', '--no-renames', '-z', old, new, '--'],
                            capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f'web only: git cannot compare {old[:7]} and {new[:7]}, fetch them first')
    return [path for path in result.stdout.split('\0') if path]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3 or argv[0] not in ('app', 'ci'):
        raise SystemExit(__doc__)
    other = (app_changes if argv[0] == 'app' else ci_changes)(changed(*argv[1:]))
    for path in other[:20]:
        print(f'web only: no, {path}', file=sys.stderr)
    return 1 if other else 0


if __name__ == '__main__':
    sys.exit(main())
