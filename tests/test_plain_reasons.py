"""The line under Plan on the Live page is read by people, so it names no part of the program."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).parents[1] / 'pokesim'
INTERNAL = re.compile(r'\b(interactions?|next decision|known (state|menu)|expeditions?|encounters?|objective|dialogue|map transition|'
                      r'reachable|legal|coverage|expected outcome|catch rule|activities|productive|duplicate)\b', re.I)


def sentences(path):
    """Every string that ``path`` gives as the reason of a goal, a battle decision or the step that runs."""
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        found = []
        if isinstance(node, ast.Call):
            name = getattr(node.func, 'id', getattr(node.func, 'attr', ''))
            found += [word.value for word in node.keywords if word.arg == 'reason']
            found += node.args[2:3] if name == 'Goal' else node.args[3:4] if name == 'Decision' else []
        elif isinstance(node, ast.Assign) and any(getattr(target, 'attr', '') == 'reason' for target in node.targets):
            found.append(node.value)
        for value in found:
            yield from (part.value for part in ast.walk(value) if isinstance(part, ast.Constant) and isinstance(part.value, str))


def test_no_reason_speaks_of_the_program():
    told = {text for path in (ROOT / 'policies').rglob('*.py') for text in sentences(path)}
    assert len(told) > 80 and not sorted(text for text in told if INTERNAL.search(text))
