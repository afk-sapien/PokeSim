import json
from pathlib import Path
import shutil
import subprocess

import pytest

from tools import code_checks

LINES = [f'# line {number}' for number in range(6)]
LONG = '\n'.join(LINES)
DOC = '"""What it does.\n' + 'more\n' * 10 + '"""'


@pytest.mark.parametrize('source, found', [
    (LONG, [('# line 0', 1, 6)]),
    ('x = 1\ndef f():\n    # line 0\n    ' +'\n    '.join(LINES[1:]) + '\n    return 1\n', [('# line 0', 3, 6)]),
    ('\n'.join(LINES[:5]), []),
    ('\n'.join(LINES[:3]) + '\n\n' + '\n'.join(LINES[3:]), []),
    ('# Copyright 2026\n' + LONG, []),
    ('x = 1\n' * 5 + '# Copyright 2026\n' + LONG, [('# Copyright 2026', 6, 7)]),
    ('# noqa: E501\n' * 6 + '# type: ignore\n', []),
    ('\n'.join(f'x{number} = {number}  # why' for number in range(8)), []),
    (f'x = """\n{LONG}\n"""\n', []),
])
def test_a_long_run_of_comment_lines_is_found_once(source, found):
    assert code_checks.comment_blocks(source + '\n') == found


@pytest.mark.parametrize('source, found', [
    (DOC, [('What it does.', 1, 12)]),
    (DOC + '\nprint(__doc__)', []),
    (f'def f():\n    {DOC}', [('What it does.', 2, 12)]),
    (f'def f():\n    {DOC}\nhelp = f.__doc__', []),
    (f'class A:\n    def f(self):\n        {DOC}\nhelp = main.__doc__', [('What it does.', 3, 12)]),
    ('def f():\n    """Short."""', []),
    (f'x = {DOC}', []),
])
def test_a_long_docstring_is_found_unless_it_is_a_commands_help(source, found):
    assert code_checks.docstrings(source + '\n') == found


def found(**kinds):
    return {kind: [(name, size, f'{kind}.py:1') for name, size in rows] for kind, rows in kinds.items()}


def listed(**kinds):
    return {kind: code_checks.sizes(rows) for kind, rows in found(**kinds).items()}


@pytest.mark.parametrize('kind', list(code_checks.WHAT))
def test_a_new_or_larger_entry_fails_and_the_same_or_a_smaller_one_passes(kind):
    before = listed(**{kind: [('a', 20), ('a', 30)]})
    for now, bad in (([('a', 30), ('a', 20)], 0), ([('a', 25)], 0), ([], 0), ([('a', 31), ('a', 20)], 1),
                     ([('a', 30), ('a', 21)], 1), ([('a', 30), ('a', 20), ('a', 16)], 1),
                     ([('a', 30), ('a', 20), ('b', 19)], 1)):
        lines = code_checks.problems(found(**{kind: now}), before)
        assert len(lines) == bad, (now, lines)
    line, = code_checks.problems(found(**{kind: [('a', 30), ('a', 20), ('b', 19)]}), before)
    assert f'{kind}.py:1' in line and 'b' in line and '19' in line


@pytest.mark.parametrize('now, bad', [
    # One of 396 split into one of 200 and three of 40 to 70, which take 170 of the 196 it gave up.
    ([('big', 200), ('part', 70), ('part2', 60), ('part3', 40)], []),
    ([('big', 200), ('part', 70), ('part2', 60), ('part3', 40), ('tangled', 27)], ['tangled']),
    ([('part', 200), ('part2', 196)], []),
    ([('part', 200), ('part2', 197)], ['part2']),
    # A part may share its name with a function elsewhere, which keeps its own size.
    ([('big', 200), ('same', 50), ('same', 60)], []),
    ([('big', 200), ('same', 51)], ['same']),
    # No part is as large as what it came from, and nothing outgrows its own entry.
    ([('part', 397)], ['part']),
    ([('small', 16), ('part', 395)], []),
    ([('big', 300), ('small', 21)], ['small']),
])
def test_a_split_may_add_functions_that_take_no_more_than_was_given_up(now, bad):
    before = listed(complexity=[('big', 396), ('small', 20), ('same', 50)])
    held = [name for name, _ in now]
    now = now + [(name, size) for name, size in (('small', 20), ('same', 50)) if name not in held]
    lines = code_checks.problems(found(complexity=now), before)
    assert [line.split(': ')[1].split('.')[0] for line in lines] == bad, lines


def test_a_new_function_is_smaller_than_the_largest_that_gave_something_up():
    before = listed(complexity=[('a', 40), ('b', 40)])
    assert not code_checks.problems(found(complexity=[('c', 39), ('d', 39)]), before)
    assert len(code_checks.problems(found(complexity=[('c', 60)]), before)) == 1


def test_a_renamed_function_keeps_its_size_and_a_renamed_comment_is_a_new_comment():
    for kind, bad in (('complexity', 0), ('comments', 1)):
        before = listed(**{kind: [('old', 20)]})
        assert len(code_checks.problems(found(**{kind: [('new', 20)]}), before)) == bad
        assert len(code_checks.problems(found(**{kind: [('new', 21)]}), before)) == 1
        assert len(code_checks.problems(found(**{kind: [('old', 20), ('new', 20)]}), before)) == 1


def test_a_copy_whose_first_line_changed_fits_the_entry_that_is_gone():
    before = listed(copies=[('old', 90), ('other', 60)])
    for now, bad in (([('new', 90), ('other', 60)], 0), ([('new', 80)], 0), ([('new', 91)], 1),
                     ([('new', 90), ('new', 60)], 0), ([('new', 90), ('new', 61)], 1),
                     ([('old', 90), ('other', 60), ('new', 50)], 1)):
        assert len(code_checks.problems(found(copies=now), before)) == bad, now


def write(path, text):
    path.write_text(text, encoding='utf-8')


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A small repository with one long comment, whose first commit lists it."""
    def git(*words):
        subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.name=t', '-c', 'user.email=t@example.test', *words],
                       check=True, capture_output=True)
    (tmp_path / 'pokesim').mkdir()
    (tmp_path / 'tools').mkdir()
    write(tmp_path / 'pokesim/a.py', LONG + '\n')
    write(tmp_path / 'pyproject.toml', '[[tool.importlinter.contracts]]\nignored_imports = ["a -> b"]\n')
    monkeypatch.setattr(code_checks, 'ROOT', tmp_path)
    monkeypatch.setattr(code_checks, 'complicated', lambda root: [])
    monkeypatch.setattr(code_checks, 'complicated_scripts', lambda root: [])
    monkeypatch.setattr(code_checks, 'copies', lambda root: [])
    monkeypatch.setattr(code_checks, 'scan', lambda scan=code_checks.scan: scan(tmp_path))
    git('init', '-q')
    git('add', '.')
    git('commit', '-qm', 'before there was a list')
    assert code_checks.main(['--write', '--base', 'HEAD']) == 0
    git('add', '.')
    git('commit', '-qm', 'the list')
    return tmp_path


def test_a_block_may_move_and_a_shorter_list_must_be_written_back(checkout, capsys):
    assert code_checks.main(['--base', 'HEAD']) == 0
    (checkout / 'pokesim/a.py').rename(checkout / 'pokesim/b.py')
    assert code_checks.main(['--base', 'HEAD']) == 0
    write(checkout / 'pokesim/b.py', 'x = 1\n')
    assert code_checks.main(['--base', 'HEAD']) == 1 and '--write' in capsys.readouterr().out
    assert code_checks.main(['--write', '--base', 'HEAD']) == 0
    assert code_checks.main(['--base', 'HEAD']) == 0
    assert json.loads((checkout / code_checks.LIMITS).read_text(encoding='utf-8'))['comments'] == {}


def test_writing_the_list_does_not_let_new_mess_in(checkout, capsys):
    write(checkout / 'pokesim/new.py', LONG.replace('line', 'other') + '\n')
    assert code_checks.main(['--write', '--base', 'HEAD']) == 1
    assert code_checks.main(['--base', 'HEAD']) == 1
    assert 'New comment over 5 lines (6) at pokesim/new.py:1: # other 0' in capsys.readouterr().out


def test_a_new_upward_import_cannot_be_listed(checkout, capsys):
    write(checkout / 'pyproject.toml', '[[tool.importlinter.contracts]]\nignored_imports = ["a -> b", "a -> c"]\n')
    assert code_checks.main(['--base', 'HEAD']) == 1 and 'New upward import a -> c' in capsys.readouterr().out
    write(checkout / 'pyproject.toml', '')
    assert code_checks.main(['--base', 'HEAD']) == 0


def test_a_base_that_is_not_here_stops_the_check(checkout):
    with pytest.raises(SystemExit, match='is not here'):
        code_checks.main(['--base', 'f' * 40])


def test_the_tools_find_a_copied_and_a_complicated_function(tmp_path):
    """Runs the real tools, which CI has in its lint job only."""
    root = Path(code_checks.__file__).resolve().parent.parent
    if not (root / 'node_modules/.bin/jscpd').exists() or not shutil.which('uvx'):
        pytest.skip('needs npm ci and uvx')
    for folder in code_checks.CODE:
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / 'node_modules').symlink_to(root / 'node_modules')
    body = 'def tangled(a, b):\n' + ''.join(f'    if a == {n} and b:\n        for x in b:\n            print(x, {n})\n' for n in range(6))
    write(tmp_path / 'pokesim/a.py', body)
    write(tmp_path / 'tools/b.py', body)
    copied, = code_checks.copies(tmp_path)
    assert copied[0] == 'def tangled(a, b):' and copied[1] > 50 and 'pokesim/a.py:1' in copied[2] and 'tools/b.py:1' in copied[2]
    assert {row[0] for row in code_checks.complicated(tmp_path)} == {'tangled'} and len(code_checks.complicated(tmp_path)) == 2
    (tmp_path / 'pokesim/web/static').mkdir(parents=True)
    shutil.copy(root / 'eslint.config.mjs', tmp_path)
    write(tmp_path / 'pokesim/web/static/a.js', 'function branchy(a) {\n' + '  if (a) a += 1\n' * 15 + '  return a\n}\nbranchy(1)\n')
    assert code_checks.complicated_scripts(tmp_path) == [('branchy', 16, 'a.js:1')]


def test_a_new_kind_of_check_starts_its_own_list():
    assert code_checks.problems(found(scripts=[('a', 20)]), {}) == []
    assert len(code_checks.problems(found(scripts=[('a', 20)]), {'scripts': {}})) == 1
