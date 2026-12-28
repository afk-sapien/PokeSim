"""Every ``tools/`` path that CI, the container, the deploy units, the docs or the code names exists.

The changelog, ``docs/history`` and ``docs/validation`` are history and are not read. A few notes name a
tool that is gone on purpose, and RECORDS lists each one with where it went.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# The pokecore jobs run their steps in packages/pokecore, so a tools/ path there is that package's.
BASES = (ROOT, ROOT / 'packages' / 'pokecore')
PATH = re.compile(r'(?<![\w./-])tools/[\w./-]*\w')
SOURCES = ('Dockerfile', 'compose*.yaml', 'pyproject.toml', 'MANIFEST.in', 'install.sh', 'install.ps1', '*.md',
           '.github/**/*', 'deploy/**/*', 'docs/**/*.md', 'tools/*', 'pokesim/**/*.py')
HISTORY = ('CHANGELOG.md', 'docs/history/', 'docs/validation/')
RECORDS = {
    'tools/link_spike.py': 'Removed after commit 7053c654. docs/link-spike.md keeps what it measured',
    'tools/temp-wheels': 'Exists only in the TEMP pin commit that docs/publishing.md describes',
    # The release workflows still run these for a tag cut before tools/release.py existed.
    'tools/assemble_release.py': 'Now tools/release.py assemble, named only in the release fallback',
    'tools/check_release_pins.py': 'Now tools/release.py check-pins, named only in the release fallback',
    'tools/floating_tags.py': 'Now tools/release.py floating-tags, named only in the release fallback',
    'tools/pokecore_release.py': 'Now tools/release.py check-pokecore, named only in the release fallback',
}


def sources():
    paths = {path for pattern in SOURCES for path in ROOT.glob(pattern) if path.is_file()}
    for path in sorted(paths):
        name = path.relative_to(ROOT).as_posix()
        if not name.startswith(HISTORY) and '__pycache__' not in path.parts:
            yield name, path.read_text(encoding='utf-8', errors='ignore')


def named(text):
    """The tools/ paths a text names. A path inside another folder's tools/ is not one."""
    return {match.group(0) for match in PATH.finditer(text)}


def exists(path):
    return any((base / path).exists() for base in BASES)


def test_every_tool_a_file_names_exists():
    missing = sorted(f'{name} names {path}' for name, text in sources() for path in named(text)
                     if path not in RECORDS and not exists(path))
    assert missing == [], 'Update each file that names a tool you moved or deleted.'


@pytest.mark.parametrize('path', RECORDS)
def test_each_record_still_names_a_tool_that_is_gone(path):
    assert any(path in named(text) for _, text in sources())
    assert not exists(path)


def test_the_scan_reads_paths_from_commands_and_prose():
    text = 'Run `python tools/a.py --x`, then sh tools/b.sh. See packages/pokecore/tools/c.py and the tools/ folder.'
    assert named(text) == {'tools/a.py', 'tools/b.sh'}
