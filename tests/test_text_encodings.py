"""Every text file that PokeSim, its tools and its tests open names its encoding.

Without one, Python reads and writes with the locale's code page, cp1252 on most Windows machines.
A file with a character outside that code page then fails there, while it passes on Linux and macOS.
This guard reads every module under pokesim/, tools/ and tests/, and conftest.py, and fails on:

1. open(), io.open() and os.fdopen() in a text mode with no encoding.
2. read_text() and write_text() with no encoding.
3. A .open() given a text mode, such as path.open('a'), or a bare .open() on a path built with / or
   Path(), with no encoding.
4. gzip.open(), bz2.open() and lzma.open() in a 't' mode, and the tempfile files in a text mode,
   with no encoding.

It reads the code and not the types, so a bare .open() on a path held in a name goes unseen. Name the
encoding there too. A mode that is not a literal string is not judged.
"""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TREES = ('pokesim', 'tools', 'tests', 'conftest.py')
MODE_LETTERS = set('rwaxt+')
COMPRESSED = {'gzip', 'bz2', 'lzma'}
TEMPORARY = {'NamedTemporaryFile', 'TemporaryFile', 'SpooledTemporaryFile'}
# Module functions named open that open no text file, or that the rules above already cover.
NOT_PATHS = {'os', 'io', 'tarfile', 'zipfile', 'webbrowser', *COMPRESSED}


def argument(call, index, name):
    if len(call.args) > index:
        return call.args[index]
    return next((item.value for item in call.keywords if item.arg == name), None)


def literal(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def module_call(func, modules, names):
    return (isinstance(func, ast.Attribute) and func.attr in names
            and isinstance(func.value, ast.Name) and func.value.id in modules)


def needs_encoding(call):
    """True for a call that opens a text file and names no encoding."""
    func = call.func
    if any(item.arg is None for item in call.keywords) or any(isinstance(item, ast.Starred) for item in call.args):
        return False
    if isinstance(func, ast.Name) and func.id == 'open' or module_call(func, {'io', 'os'}, {'open', 'fdopen'}):
        if isinstance(func, ast.Attribute) and func.value.id == 'os' and func.attr == 'open':
            return False
        mode = argument(call, 1, 'mode')
        text = mode is None or (literal(mode) is not None and 'b' not in literal(mode))
        return text and argument(call, 3, 'encoding') is None
    if module_call(func, COMPRESSED, {'open'}):
        mode = literal(argument(call, 1, 'mode')) or ''
        return 't' in mode and argument(call, 3, 'encoding') is None
    if module_call(func, {'tempfile'}, TEMPORARY) or isinstance(func, ast.Name) and func.id in TEMPORARY:
        mode = literal(argument(call, 0, 'mode'))
        return mode is not None and 'b' not in mode and argument(call, 2, 'encoding') is None
    if not isinstance(func, ast.Attribute):
        return False
    if func.attr == 'read_text':
        return argument(call, 0, 'encoding') is None
    if func.attr == 'write_text':
        return argument(call, 1, 'encoding') is None
    if func.attr != 'open' or isinstance(func.value, ast.Name) and func.value.id in NOT_PATHS:
        return False
    mode = argument(call, 0, 'mode')
    if mode is None:
        built = func.value
        return argument(call, 2, 'encoding') is None and (
            isinstance(built, ast.BinOp) and isinstance(built.op, ast.Div)
            or isinstance(built, ast.Call) and isinstance(built.func, ast.Name) and built.func.id == 'Path')
    value = literal(mode)
    return bool(value) and set(value) <= MODE_LETTERS and argument(call, 2, 'encoding') is None


def sources():
    for tree in TREES:
        path = ROOT / tree
        yield from [path] if path.is_file() else sorted(path.rglob('*.py'))


def unencoded(path):
    module = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    return sorted(node.lineno for node in ast.walk(module) if isinstance(node, ast.Call) and needs_encoding(node))


def test_every_text_file_names_its_encoding():
    found = [f'{path.relative_to(ROOT).as_posix()}:{line}' for path in sources() for line in unencoded(path)]
    assert not found, f"{len(found)} text opens name no encoding, add encoding='utf-8' at: " + ', '.join(found)


@pytest.mark.parametrize(('source', 'flagged'), [
    ('open(path)', True),
    ("open(path, 'a')", True),
    ("open(path, 'rb')", False),
    ("open(path, 'w', encoding='utf-8')", False),
    ("open(path, 'r', -1, 'utf-8')", False),
    ('open(path, mode)', False),
    ('open(path, **options)', False),
    ("io.open(path, 'w')", True),
    ("os.fdopen(fd, 'w')", True),
    ("os.fdopen(fd, 'wb')", False),
    ('os.open(path, os.O_RDONLY)', False),
    ('path.read_text()', True),
    ("path.read_text(encoding='utf-8')", False),
    ("path.read_text('utf-8')", False),
    ('path.write_text(body)', True),
    ("path.write_text(body, encoding='utf-8')", False),
    ("path.open('a')", True),
    ("path.open('rb')", False),
    ("path.open('w', encoding='utf-8')", False),
    ("(root / 'log.txt').open()", True),
    ('Path(name).open()', True),
    ('session.open()', False),
    ("library.open('#make')", False),
    ("archive.open('member.json')", False),
    ('opener.open(url, timeout=2)', False),
    ("tarfile.open(path, 'r:gz')", False),
    ("gzip.open(path, 'rt')", True),
    ("gzip.open(path, 'rb')", False),
    ("gzip.open(path, 'wt', encoding='utf-8')", False),
    ("tempfile.NamedTemporaryFile('w')", True),
    ("tempfile.NamedTemporaryFile('w', encoding='utf-8')", False),
    ('tempfile.TemporaryFile()', False),
])
def test_the_guard_judges_each_kind_of_open(source, flagged):
    assert needs_encoding(ast.parse(source, mode='eval').body) is flagged
