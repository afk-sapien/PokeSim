"""The next activity a manager sets, one key from the goal catalogue for one run of that goal.

It lives in memory only, so it clears when a save loads or the game restarts.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .catalogue import tier_name, why

# Why a key cannot be pinned when the planner knows no better reason.
UNAVAILABLE = 'not available now'
STUCK = 'stuck'
# For a key that is not in the catalogue.
CHOOSE = 'Choose a goal from the list'
# The most goals the picker shows. The rest are found by name.
LIMIT = 30


@dataclass
class Pin:
    key: str
    label: str
    # True once the planner picked the pinned goal. Its end then clears the pin.
    started: bool = False
    # Why the pinned goal cannot run now, a planning.decide.Failure or None.
    parked: object = None

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        from .decide import Failure
        parked = data.get('parked')
        return cls(data['key'], data['label'], bool(data.get('started')),
                   None if parked is None else Failure(parked['kind'], parked['detail']))


def entry(key, label, tier, failure=None):
    """One row of the goal list. A goal its source left out before pricing it has no tier."""
    return {'key': key, 'label': label, 'tier': tier_name(tier), 'feasible': failure is None, 'why_not': why(failure)}


def grouped(rows, query=None, limit=LIMIT):
    """The picker's rows, one per group and label.

    ``rows`` holds ``(key, group, label, tier)`` for each option, best first, and then ``(key, group,
    label, tier, failure)`` for each goal that waits. Options that serve one thing, such as every place a
    species can be caught, share a group, listed under its best option's key.
    """
    seen, labels, goals = set(), set(), []
    needle = (query or '').strip().casefold()
    for key, group, label, tier, *failure in rows:
        if group in seen or label in labels:
            continue
        seen.add(group)
        labels.add(label)
        if needle and needle not in label.casefold():
            continue
        goals.append(entry(key, label, tier, *failure))
    return goals if limit is None else goals[:limit]


def listing(goals, pin, reason=None):
    """The ``api/goals`` payload."""
    body = {'goals': goals, 'pin': pin.to_dict() if pin else None}
    if reason and not goals:
        body['reason'] = reason
    return body


def gave_up(label, reason):
    return {'type': 'plan', 'title': f'Gave up on {label}: {reason}',
            'body': 'The planner goes back to its own order.', 'priority': 2, 'tags': 'pushpin'}
