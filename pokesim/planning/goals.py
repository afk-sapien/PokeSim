"""One record per goal: what the goal is, and what it has done since it started (docs/design/typed-goals.md).

A field set before the start is a param, and a field set after it is run state. ``GoalRun`` is a dict,
so the save shape stays plain and an older build loads a newer save.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True)
class GoalSpec:
    """What a goal is. Its stand-downs and spent frames are kept under ``key``."""
    kind: str
    params: Mapping
    key: str

    @classmethod
    def make(cls, kind, params, key):
        return cls(kind, MappingProxyType(dict(params)), key)

    def __reduce__(self):
        return GoalSpec.make, (self.kind, dict(self.params), self.key)

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


@dataclass(frozen=True)
class Abandon:
    """A goal that cannot go on, with the reason the journal gives."""
    reason: str


class ParamWrite(TypeError):
    """A write to a goal's param after the goal started."""


class Rules:
    """A goal kind's rules, subclassed in policies/kinds.py and gen2/kinds.py."""
    kind = ''
    # Fields written after the goal starts. Every other field is a param.
    run = frozenset()
    # Fields the spec keeps as its kind and key rather than as params.
    spec_fields = frozenset({'key', 'method'})

    def spec_kind(self, record):
        return self.kind or record['method']

    def spec_key(self, record):
        return record.get('key', self.spec_kind(record))

    # One rules object serves every goal of its kind, so a copied goal keeps it.
    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


def _restore(spec, rules, record):
    run = GoalRun(record)
    run.spec, run.rules = spec, rules
    return run


class GoalRun(dict):
    """A goal under way: its spec's params, its key and method, and its run fields, as one flat dict."""
    __slots__ = ('spec', 'rules')

    @classmethod
    def start(cls, offer, rules):
        return cls.from_dict(offer, rules)

    @classmethod
    def from_dict(cls, record, rules):
        params = {name: value for name, value in record.items()
                  if name not in rules.run and name not in rules.spec_fields}
        spec = GoalSpec.make(rules.spec_kind(record), params, rules.spec_key(record))
        return _restore(spec, rules, dict(record))

    def __reduce__(self):
        return _restore, (self.spec, self.rules, dict(self))

    def replace(self, **fields):
        for name in fields:
            self._writes(name)
        return _restore(self.spec, self.rules, {**self, **fields})

    def _writes(self, name):
        if name not in self.rules.run:
            raise ParamWrite(f'{name} is a param of the goal {self.spec.key}, so it was set before it started')

    def __setitem__(self, name, value):
        self._writes(name)
        super().__setitem__(name, value)

    def __delitem__(self, name):
        self._writes(name)
        super().__delitem__(name)

    def setdefault(self, name, default=None):
        if name not in self:
            self._writes(name)
        return super().setdefault(name, default)

    _missing = object()

    def pop(self, name, default=_missing):
        if name not in self:
            if default is GoalRun._missing:
                raise KeyError(name)
            return default
        self._writes(name)
        return super().pop(name)

    def update(self, *args, **fields):
        changes = dict(*args, **fields)
        for name in changes:
            self._writes(name)
        super().update(changes)

    def __ior__(self, other):
        self.update(other)
        return self

    def popitem(self):
        raise ParamWrite('a goal keeps its params while it runs')

    def clear(self):
        raise ParamWrite('a goal keeps its params while it runs')
