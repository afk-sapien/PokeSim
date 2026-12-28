"""The goal catalogue as plain data (docs/design/typed-goals.md section 4).

Drawing it uses a copy of the RNG and writes no state. A goal its source left out before pricing it has
None for cost and worth.
"""
from __future__ import annotations

import math

# The most goals one answer holds. The rest are found by name.
LIMIT = 200


def tier_name(tier):
    if tier is None:
        return None
    return getattr(tier, 'name', str(tier)).lower()


def why(failure):
    return None if failure is None else {'kind': failure.kind, 'detail': failure.detail}


def _number(value):
    if value is None or not math.isfinite(value):
        return None
    return round(value, 3)


def kind(name, about, params=()):
    """One kind of goal. Each param is ``(name, type, about)``."""
    return {'kind': name, 'about': about,
            'params': [{'name': param, 'type': type_, 'about': words} for param, type_, words in params]}


def goal(key, kind_name, params, title, tier=None, failure=None, cost=None, worth=None):
    """One goal, with its cost in frames."""
    return {'key': key, 'kind': kind_name, 'params': dict(params), 'title': title, 'tier': tier_name(tier),
            'feasible': failure is None, 'why_not': why(failure), 'cost': _number(cost), 'worth': _number(worth)}


def body(generation, kinds, goals, pin, reason=None, query=None, limit=LIMIT):
    """The ``api/catalogue`` payload. ``reason`` says why the list is empty and is None when it is not."""
    needle = (query or '').strip().casefold()
    found = [row for row in goals if needle in row['title'].casefold()] if needle else list(goals)
    if limit is not None:
        found = found[:limit]
    if found:
        reason = None
    elif needle and goals:
        reason = 'No goal matches that name'
    return {'generation': generation, 'kinds': kinds, 'goals': found,
            'pin': pin.to_dict() if pin else None, 'reason': reason}
