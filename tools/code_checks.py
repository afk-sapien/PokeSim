"""Fail on new copied code, new or worse complicated functions, and new or longer comment blocks.

`tools/code-limits.json` lists what the code holds today. The list only shrinks: an entry that is gone or smaller
must be written back with --write, and with --base an entry the base commit does not list fails.
"""
import argparse
import ast
from collections import Counter
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tokenize
import tomllib

ROOT = Path(__file__).resolve().parent.parent
LIMITS = 'tools/code-limits.json'
CODE = ('pokesim', 'packages/pokecore/src', 'tools')
COMMENTED = (*CODE, 'packages/pokecore/tests', 'tests', 'conftest.py')
MAX_COMPLEXITY, MAX_COMMENT, MAX_DOCSTRING = 15, 5, 10
COMPLEXIPY = ('uvx', 'complexipy==9.0.0')
JSCPD = ('npx', '--no-install', 'jscpd')
ESLINT = ('npx', '--no-install', 'eslint')
SCRIPTS = 'pokesim/web/static/*.js'
DIRECTIVE = re.compile(r'#\s*(noqa|type: ignore|ruff:|fmt:|pragma:)')
LICENCE = re.compile(r'copyright|licen[cs]e|SPDX', re.IGNORECASE)
WHAT = {
    'complexity': 'complicated function',
    'scripts': 'complicated script function',
    'comments': f'comment over {MAX_COMMENT} lines',
    'docstrings': f'docstring over {MAX_DOCSTRING} lines',
    'copies': 'copied code',
}
SPLIT = 'split it, or keep it as simple as it was. New ones may only take what listed ones gave up'
FIX = {
    'complexity': SPLIT,
    'scripts': SPLIT,
    'comments': 'shorten it, or make the rule a test',
    'docstrings': 'shorten it',
    'copies': 'share one copy',
}


def comment_blocks(source):
    """[(first line, line number, length)] of each run of comment lines too long to keep."""
    runs, end = [], None
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.COMMENT or token.line[:token.start[1]].strip() or DIRECTIVE.match(token.string):
            continue
        if token.start[0] == end:
            runs[-1].append(token)
        else:
            runs.append([token])
        end = token.start[0] + 1
    return [(run[0].string, run[0].start[0], len(run)) for run in runs if len(run) > MAX_COMMENT
            and not (run[0].start[0] <= 3 and LICENCE.search(' '.join(token.string for token in run)))]


def docstrings(source):
    """The same for docstrings, without those the file prints as a command's help."""
    tree, found = ast.parse(source), []
    prints_own = '__doc__' in re.sub(r'\.__doc__', '', source)
    prints_functions = '.__doc__' in source
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if ast.get_docstring(node, clean=False) is None:
            continue
        if prints_own if isinstance(node, ast.Module) else prints_functions and node in tree.body:
            continue
        text = node.body[0]
        length = text.end_lineno - text.lineno + 1
        if length > MAX_DOCSTRING:
            first = next(line.strip() for line in text.value.value.splitlines() if line.strip())
            found.append((first, text.lineno, length))
    return found


def python_files(root):
    listed = subprocess.run(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', *COMMENTED],
                            cwd=root, capture_output=True, text=True, check=True).stdout
    return sorted({name for name in listed.split('\0') if name.endswith('.py') and (root / name).is_file()})


def text_blocks(root, find):
    return [(first, size, f'{name}:{line}') for name in python_files(root)
            for first, line, size in find((root / name).read_text(encoding='utf-8'))]


def complicated(root):
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / 'complexity.json'
        done = subprocess.run([*COMPLEXIPY, *CODE, '--max-complexity-allowed', str(MAX_COMPLEXITY), '--quiet',
                               '--output-format', 'json', '--output', str(report)],
                              cwd=root, capture_output=True, text=True)
        if not report.is_file():
            raise SystemExit(f'complexipy wrote no report: {(done.stderr or done.stdout).strip()}')
        rows = json.loads(report.read_text(encoding='utf-8'))
    return [(row['function_name'].rsplit('::', 1)[-1], row['complexity'], row['path'])
            for row in rows if row['complexity'] > MAX_COMPLEXITY]


def complicated_scripts(root):
    """The same for the web scripts. ESLint also counts each ``?.`` and ``??``."""
    done = subprocess.run([*ESLINT, SCRIPTS, '--rule', f'complexity: [error, {MAX_COMPLEXITY}]', '--format', 'json'],
                          cwd=root, capture_output=True, text=True, encoding='utf-8')
    if not done.stdout:
        raise SystemExit(f'eslint wrote no report, run npm ci first: {done.stderr.strip()}')
    found = []
    for file in json.loads(done.stdout):
        name = Path(file['filePath']).name
        for problem in file['messages']:
            if problem['ruleId'] == 'complexity':
                who, size = re.match(r'(.+) has a complexity of (\d+)', problem['message']).groups()
                named = re.search(r"'(.+)'", who)
                found.append((named[1] if named else who, int(size), f"{name}:{problem['line']}"))
    return found


def copies(root):
    with tempfile.TemporaryDirectory() as folder:
        done = subprocess.run([*JSCPD, *CODE, '--format', 'python,javascript,css', '--ignore', '**/*.min.js',
                               '--reporters', 'json', '--output', folder, '--silent'],
                              cwd=root, capture_output=True, text=True)
        report = Path(folder) / 'jscpd-report.json'
        if not report.is_file():
            raise SystemExit(f'jscpd wrote no report, run npm ci first: {(done.stderr or done.stdout).strip()}')
        rows = json.loads(report.read_text(encoding='utf-8'))['duplicates']
    return [(row['fragment'].strip().splitlines()[0].strip(), row['tokens'],
             ' and '.join(f"{row[side]['name']}:{row[side]['start']}" for side in ('firstFile', 'secondFile')))
            for row in rows]


def scan(root=ROOT):
    """{kind: [(name, size, place)]}. A name leaves out the file, so code can move unchanged."""
    return {'complexity': complicated(root), 'scripts': complicated_scripts(root), 'comments': text_blocks(root, comment_blocks),
            'docstrings': text_blocks(root, docstrings), 'copies': copies(root)}


def sizes(rows):
    """{name: [sizes, largest first]}"""
    found = {}
    for name, size, _ in rows:
        found.setdefault(name, []).append(size)
    return {name: sorted(found[name], reverse=True) for name in sorted(found)}


def grown(now, before):
    """[(name, size)] of what ``before`` has no room for. Each old entry makes room for one no larger."""
    extra = []
    for name, held in now.items():
        room = before.get(name, [])
        extra += [(name, size) for place, size in enumerate(held) if place >= len(room) or size > room[place]]
    return extra


def grown_copies(now, before):
    """The same for copies. A copy is named by its first line, which an edit beside it can change, so one also
    fits an entry that is gone and was no smaller."""
    gone = sorted(size for name, room in before.items() for size in room[len(now.get(name, [])):])
    extra = []
    for name, size in sorted(grown(now, before), key=lambda row: -row[1]):
        fit = next((old for old in gone if old >= size), None)
        if fit is None:
            extra.append((name, size))
        else:
            gone.remove(fit)
    return extra


def pairs(now, before):
    """(shrunk, gone, added) of one name: [(old size, new size)], and the sizes left without a partner."""
    added = sorted((Counter(now) - Counter(before)).elements(), reverse=True)
    gone, shrunk = [], []
    for old in sorted((Counter(before) - Counter(now)).elements(), reverse=True):
        smaller = next((size for size in added if size < old), None)
        if smaller is None:
            gone.append(old)
        else:
            added.remove(smaller)
            shrunk.append((old, smaller))
    return shrunk, gone, added


def tangled(now, before):
    """[(name, size)] of the functions that grew, or that take more than others gave up in the same change.

    A function can be split into parts, each smaller than the largest that gave something up.
    """
    bad, new, gone, gave = [], [], [], []
    for name in sorted({*now, *before}):
        shrunk, left, added = pairs(now.get(name, ()), before.get(name, ()))
        gave += [(old, old - size) for old, size in shrunk]
        if left and added:
            bad += [(name, size) for size in added]
        else:
            gone += left
            new += [(name, size) for size in added]
    for name, size in list(new):
        if size in gone:  # It only changed its name.
            gone.remove(size)
            new.remove((name, size))
    gave += [(size, size) for size in gone]
    largest, room = max((old for old, _ in gave), default=0), sum(part for _, part in gave)
    for name, size in sorted(new, key=lambda row: -row[1]):
        if size < largest and size <= room:
            room -= size
        else:
            bad.append((name, size))
    return bad


def problems(found, before):
    lines = []
    for kind, rows in found.items():
        if kind not in before:  # The change that adds a kind of check starts its list.
            continue
        now, held = sizes(rows), before[kind]
        extra = {'complexity': tangled, 'scripts': tangled, 'copies': grown_copies}.get(kind, grown)(now, held)
        for name, size in extra:
            places = ', '.join(place for row, length, place in rows if (row, length) == (name, size))
            was = f', at most {max(held[name])} before' if name in held else ''
            lines.append(f'New {WHAT[kind]} ({size}{was}) at {places}: {name[:80]}. Please {FIX[kind]}.')
    return lines


def upward_imports(text):
    contracts = tomllib.loads(text).get('tool', {}).get('importlinter', {}).get('contracts', [])
    return {line for contract in contracts for line in contract.get('ignored_imports', [])}


def at(commit, path):
    done = subprocess.run(['git', 'show', f'{commit}:{path}'], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if done.returncode and subprocess.run(['git', 'cat-file', '-e', commit], cwd=ROOT, capture_output=True).returncode:
        raise SystemExit(f'Commit {commit} is not here, so there is nothing to compare with')
    return None if done.returncode else done.stdout


def as_text(limits):
    """One name on each line, so two branches that shrink the list rarely conflict."""
    kinds = (f' {json.dumps(kind)}: {{\n' + ',\n'.join(
        f'  {json.dumps(name, ensure_ascii=False)}: {json.dumps(held)}' for name, held in rows.items()) + '\n }'
        for kind, rows in limits.items())
    return '{\n' + ',\n'.join(kinds) + '\n}\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--write', action='store_true', help='write the list again, after the code got better')
    parser.add_argument('--base', default='origin/main', help='the commit whose list this one may not add to')
    options = parser.parse_args(argv)
    found = scan()
    now = {kind: sizes(rows) for kind, rows in found.items()}
    listed = at(options.base, LIMITS)
    failed = problems(found, json.loads(listed)) if listed else []
    if listed:
        added = upward_imports((ROOT / 'pyproject.toml').read_text(encoding='utf-8')) - upward_imports(
            at(options.base, 'pyproject.toml'))
        failed += [f'New upward import {line}. Move the shared part down instead of listing it.' for line in sorted(added)]
    path = ROOT / LIMITS
    if options.write:
        path.write_text(as_text(now), encoding='utf-8')
    elif not failed and json.loads(path.read_text(encoding='utf-8')) != now:
        failed.append(f'{LIMITS} is not what the code holds now. Run python tools/code_checks.py --write and commit it.')
    for line in failed:
        print(line)
    print(', '.join(f'{sum(map(len, rows.values()))} {WHAT[kind]} entries' for kind, rows in now.items()))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
