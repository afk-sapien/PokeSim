"""Every move effect name the code compares exactly is one the move data has.

A name the data never uses makes its check dead with no error. Gen I names end in _EFFECT and Gen II
names start with EFFECT_. A name passed to endswith or startswith is a suffix or prefix test, so it is
not an exact name and is left out.
"""
import ast
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (ROOT / 'pokesim', ROOT / 'packages' / 'pokecore' / 'src' / 'pokecore')
# The type tables of both generations name a no-damage matchup NO_EFFECT. It is not a move effect.
GEN1 = re.compile(r'(?!NO_EFFECT$)[A-Z0-9_]+_EFFECT')
GEN2 = re.compile(r'EFFECT_[A-Z0-9_]+')


def exact_names(pattern):
    """Each effect name literal in the code that matches pattern whole, as 'path:line NAME'."""
    found = []
    for root in SOURCES:
        for path in sorted(root.rglob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            affixes = {id(part) for node in ast.walk(tree)
                       if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                       and node.func.attr in ('endswith', 'startswith')
                       for arg in node.args for part in ast.walk(arg)}
            found += [(f'{path.relative_to(ROOT)}:{node.lineno} {node.value}', node.value)
                      for node in ast.walk(tree)
                      if isinstance(node, ast.Constant) and isinstance(node.value, str)
                      and pattern.fullmatch(node.value) and id(node) not in affixes]
    return found


def test_every_gen1_effect_name_in_the_code_is_in_the_move_data():
    from pokesim.strategy_data import MOVES
    known = {move['effect'] for move in MOVES.values()}
    names = exact_names(GEN1)
    assert len(names) > 20
    assert [where for where, name in names if name not in known] == []


def test_every_gen2_effect_name_in_the_code_is_in_the_move_data():
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    from pokesim.gen2.data import GameData
    known = {move.get('effect') for game in ('gold', 'silver', 'crystal')
             for move in GameData.load(directory, game).moves.values()}
    names = exact_names(GEN2)
    assert len(names) > 20
    assert [where for where, name in names if name not in known] == []
