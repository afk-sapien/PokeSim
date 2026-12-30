import ast
import inspect
from pathlib import Path

import pytest

from pokesim.emulator import Emulator
from pokesim.gen2.emulator import Emulator as Gen2Emulator
from pokesim.runtime.emulator import EmulatorBase


@pytest.mark.parametrize('emulator', (Emulator, Gen2Emulator))
def test_an_override_takes_the_required_arguments_of_the_base(emulator):
    """The base calls its own methods, so a new method that reuses a name by accident breaks that call."""
    def required(cls, name):
        bound = getattr(cls.__new__(cls), name)
        return sum(argument.default is argument.empty and argument.kind is not argument.VAR_POSITIONAL
                   and argument.kind is not argument.VAR_KEYWORD for argument in inspect.signature(bound).parameters.values())
    shared = [name for name, value in inspect.getmembers_static(EmulatorBase)
              if inspect.isfunction(value) or isinstance(value, (staticmethod, classmethod))]
    differ = [name for name in shared if required(emulator, name) != required(EmulatorBase, name)]
    assert not differ, differ


def test_no_backend_imports_or_private_adapter_access():
    root = Path(__file__).resolve().parents[1] / "pokesim"
    failures = []
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                names = []
            if any(name.split(".")[0] in {"pyboy", "pyboy_rs"} for name in names):
                failures.append((path.name, node.lineno, "backend import"))
            if isinstance(node, ast.Attribute) and node.attr in {"_backend", "_machine", "_pb"}:
                failures.append((path.name, node.lineno, "private adapter access"))
            if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
                if node.args[0].value in ("pyboy", "pyboy-rs", "pyboy_rs"):
                    name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
                    if name in {"version", "distribution", "import_module", "__import__"}:
                        failures.append((path.name, node.lineno, "backend lookup"))
    assert not failures, failures
