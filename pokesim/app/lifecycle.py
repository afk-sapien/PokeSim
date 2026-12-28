"""The states an adventure moves through, and the moves allowed between them.

Registry.transition checks each move against MOVES. A move that is not listed is logged as an error
and still written.
"""
from __future__ import annotations

STATES = ('stopped', 'starting', 'running', 'recovering', 'stopping', 'failed', 'deleting')

MOVES = {
    'stopped': {'starting', 'failed', 'deleting'},
    'starting': {'running', 'recovering', 'stopping', 'stopped', 'failed'},
    # To 'starting': after a crash the next boot starts a worker still recorded as running or stopping,
    # and a Start on a running adventure reads as starting until the supervisor sees the worker.
    'running': {'starting', 'stopping', 'stopped', 'failed'},
    'recovering': {'running', 'stopping', 'stopped', 'failed'},
    'stopping': {'starting', 'stopped', 'failed'},
    'failed': {'starting', 'stopping', 'stopped', 'deleting'},
    'deleting': set(),
}

# States that say a worker runs, so the supervisor should hold a child for them.
LIVE = frozenset({'running', 'recovering'})


def allowed(before, after):
    return before == after or after in MOVES.get(before, ())
