"""ESLint's recommended checks for the web scripts, run when the development packages are installed (`npm ci`)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ESLINT = ROOT / 'node_modules' / '.bin' / 'eslint'
pytestmark = pytest.mark.skipif(not ESLINT.exists() or not shutil.which('node'), reason='run npm ci to install ESLint')


def lint(*arguments, source=None):
    run = subprocess.run([str(ESLINT), '--format', 'json', *arguments], cwd=ROOT, input=source, capture_output=True,
                         text=True, encoding='utf-8', timeout=120)
    assert run.stdout, run.stderr
    return [(Path(entry['filePath']).name, problem['line'], problem['ruleId'])
            for entry in json.loads(run.stdout) for problem in entry['messages']]


def test_web_scripts_pass_eslint():
    problems = lint('pokesim/web/static/*.js')
    assert not problems, '\n'.join(f'{name}:{line} {rule}' for name, line, rule in problems)


def test_a_misspelled_name_and_an_unused_one_are_found():
    script = 'const spare = 1\ntry { docment.title = Panel.name } catch (_) {}\n'
    assert lint('--stdin', '--stdin-filename', 'pokesim/web/static/typo.js', source=script) == [
        ('typo.js', 1, 'no-unused-vars'), ('typo.js', 2, 'no-undef')]
