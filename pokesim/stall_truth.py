"""Ground truth for the progress replay, for both generations (docs/design/goal-system.md, section 12).

Rows outlive the pruned bundle folders and a new game. Nothing reads them for a decision.

``source`` says who caused a ``restart``: ``owner`` on a page, ``supervisor`` for a worker that exited,
``boot`` when the app starts. A ``ledger`` row is a rung the progress ledger would climb in shadow
(runtime/ledger.py). A ``reload`` row is what the worker held when a stuck guard went back to an older
save (runtime/capture.py, ``reload_row``).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from contextlib import closing
from pathlib import Path

from . import progress_events
from .state import connect, journal, kv

log = logging.getLogger(__name__)

KINDS = frozenset({'bundle', 'help', 'restart', 'ledger', 'reload'})
# About 2 KB each. The other kinds keep every row.
KEEP_RELOADS = 200
# Must match the words both generations' help requests start with.
LOOP = 'The run is caught in a loop'


def record(db, kind, *, frame=None, source='', **detail):
    """Must run inside the caller's transaction."""
    if kind not in KINDS:
        raise ValueError(f'Unknown stall truth kind {kind!r}')
    journal.add_stall_truth(db, frame, time.time(), kind, source or '', json.dumps(detail, sort_keys=True, default=str))
    if kind == 'reload':
        journal.trim_stall_truth(db, kind, KEEP_RELOADS)


def write(store, kind, *, source='', **detail):
    try:
        with store.transaction() as db:
            record(db, kind, frame=progress_events.frame(store), source=source, **detail)
    except Exception:
        # A failed label must never cost the adventure its stall bundle or its status.
        log.exception('Cannot record the %s row for the progress replay', kind)


def bundle(store, folder, report):
    objective = report.get('objective') or {}
    goal = (objective.get('key') or objective.get('id') or '') if isinstance(objective, dict) else ''
    # A report without a kind comes from StallWatch's quiet check.
    write(store, 'bundle', folder=Path(folder).name, reason=report.get('reason') or '',
          stall=report.get('kind') or report.get('rung') or 'quiet', goal=goal,
          quiet_game_minutes=report.get('quiet_game_minutes'), map=report.get('map') or '')


def help_kind(request):
    """A name that stays the same while the request lasts."""
    if not isinstance(request, dict):
        return None
    reason = str(request.get('reason') or '')
    from .pcvalue import BOXES_FULL
    return request.get('kind') or ('loop' if reason.startswith(LOOP) else 'boxes_full' if reason == BOXES_FULL
                                   else 'stall')


class HelpWatch:
    """Writes a ``help`` row when a request starts or turns into another kind. A tripped counter's
    request names its frame, so each trip is a new request."""

    def __init__(self):
        self.seen = None
        self.lock = threading.Lock()

    def observe(self, store, request):
        kind = help_kind(request)
        seen = (kind, request.get('trip')) if kind else None
        with self.lock:
            if seen == self.seen:
                return
            self.seen = seen
        if kind:
            write(store, 'help', request=kind, reason=request.get('reason') or '', action=request.get('action') or '')


def observe_help(emulator, request):
    """Returns ``request`` unchanged."""
    watch = emulator.__dict__.setdefault('help_watch', HelpWatch())
    store = getattr(emulator, 'store', None)
    if store is not None:
        watch.observe(store, request)
    return request


def lifecycle(folder, action, source, **detail):
    """A ``restart`` row the app writes. The adventure's worker must not be running.

    Never creates a database: an adventure that has not run has nothing to label.
    """
    path = Path(folder) / 'pokesim.sqlite'
    if not path.is_file():
        return
    try:
        with closing(connect(path)) as db, db:
            clock = kv.get(db, 'play_clock')
            frame = clock.get('frames') if isinstance(clock, dict) else None
            record(db, 'restart', frame=frame, source=source, action=action, **detail)
    except Exception:
        log.exception('Cannot record the %s of %s for the progress replay', action, Path(folder).name)


def rows(db, kind=None):
    return [{'id': r[0], 'frame': r[1], 'ts': r[2], 'kind': r[3], 'source': r[4], **json.loads(r[5])}
            for r in journal.stall_truth(db, kind)]
