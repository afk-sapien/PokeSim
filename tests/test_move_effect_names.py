"""Every Gen I move effect name the code compares exactly is one the move data has.

A name the data never uses makes its check dead with no error. Gen I names end in _EFFECT. A name passed
to endswith or startswith is a suffix or prefix test, so it is not an exact name and is left out.
test_gen2_effect_names.py does the same for Gen II.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (ROOT / 'pokesim', ROOT / 'packages' / 'pokecore' / 'src' / 'pokecore')
# The type tables of both generations name a no-damage matchup NO_EFFECT. It is not a move effect.
GEN1 = re.compile(r'(?!NO_EFFECT$)[A-Z0-9_]+_EFFECT')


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
