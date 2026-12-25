"""Counts the large pieces of work a run does, and how many of them had nothing new to work on.

``profile-simulation run --profiler work`` installs the count and ``tools/stage_ladder.py gate`` compares it
with ``tools/ladder/work-limits.json``. It counts work done and not seconds, and the writes the game spaces by
seconds are spaced by the run's frames here, so a busy machine changes nothing.

A piece counts where the work happens, below any cache, so an answer that was kept is not counted. A piece is
the same when it repeats the last one of its kind. Where the input is small enough to compare, that is the
input. A decode reads all of the game's memory and a draft all of the policy, so for those, and for a rating
of the project's partner, the same answer stands for the same input. Frame and play clock do not count as new.
"""
from __future__ import annotations

from collections import defaultdict
import dataclasses
import functools
import hashlib
import inspect
import re
import sys
import threading
import time
from types import SimpleNamespace

# ``pc_ratings`` counts each species group rated and ``pc_rating_calls`` the times the rating was asked.
PIECES = ('memory_decodes', 'snapshot_parts', 'observations_stored', 'goal_drafts', 'pc_ratings', 'pc_rating_calls',
          'partner_ratings', 'stand_down_tables', 'walk_lists', 'save_descriptions', 'store_parses',
          'database_commits')
_CLOCKS = ('frame', 'playtime')
_ADDRESS = re.compile(r' at 0x[0-9a-fA-F]+')


def content(value):
    """What ``value`` holds, as a digest that is equal for equal content in one run."""
    if dataclasses.is_dataclass(value) and hasattr(value, 'frame'):
        value = {field.name: getattr(value, field.name) for field in dataclasses.fields(value)
                 if field.repr and field.name not in _CLOCKS}
    return hashlib.sha256(_ADDRESS.sub('', repr(value)).encode()).digest()


class WorkCount:
    """The counts of one run, taken on the ``threads`` named."""

    def __init__(self, threads):
        self.threads = threads
        # The run sets this to its emulator's own count of frames.
        self.frames = lambda: 0
        # A whole second, so the time between two frames rounds the same in every run.
        self._began = int(time.time())
        self.counts = {piece: {'count': 0, 'same': 0} for piece in PIECES}
        self._last = defaultdict(dict)
        self._statements = []

    def add(self, piece, value, kind=None):
        """Count one ``piece``. It is the same when ``value`` equals the last one of its ``kind``."""
        if threading.current_thread().name not in self.threads:
            return
        found, last = content(value), self._last[piece]
        self.counts[piece]['count'] += 1
        self.counts[piece]['same'] += last.get(kind) == found
        last[kind] = found

    def statement(self, sql):
        """Follow a connection's statements, values included, and count each commit that wrote something."""
        word = sql.lstrip()[:8].upper()
        if word.startswith(('BEGIN', 'ROLLBACK')):
            self._statements = []
        elif word.startswith('COMMIT'):
            if self._statements:
                self.add('database_commits', self._statements)
            self._statements = []
        elif not word.startswith(('SELECT', 'PRAGMA', 'WITH')):
            self._statements.append(sql)

    def watch(self, db):
        db.set_trace_callback(self.statement)

    def seconds(self):
        """The time by the frames played, at the 60 a second of normal speed."""
        return self._began + self.frames() / 60

    def _time_writes(self, tracker, *modules):
        """Space the step writes of ``tracker`` and the timed writes of ``modules`` by the frames played."""
        tracker.__init__.__defaults__ = (self.seconds,)
        for module in modules:
            module.time = SimpleNamespace(time=self.seconds)

    def _method(self, owner, name, seen):
        """Call ``seen(answer, *args, **kwargs)`` after each call of the method ``name``."""
        plain = getattr(owner, name)

        @functools.wraps(plain)
        def counted(*args, **kwargs):
            answer = plain(*args, **kwargs)
            seen(answer, *args, **kwargs)
            return answer
        static = isinstance(inspect.getattr_static(owner, name), staticmethod)
        setattr(owner, name, staticmethod(counted) if static else counted)

    def _function(self, module, name, seen):
        """As ``_method`` for a module's function, in every loaded module that imported it by name."""
        plain = getattr(module, name)
        self._method(module, name, seen)
        for other in list(sys.modules.values()):
            if (getattr(other, '__name__', None) or '').startswith(('pokesim', 'pokecore')) \
                    and vars(other).get(name) is plain:
                setattr(other, name, getattr(module, name))

    def install(self, generation):
        """Wrap the work of ``generation``. Call it once the settings are installed and before the run starts."""
        from pokecore.trace import Recorder
        from pokesim.checkpoints import CheckpointStore
        from pokesim.goal_time import GoalTime
        from pokesim.planning.monitor import STAND_DOWNS, STOOD_DOWN

        if generation == 2:
            self._second()
        else:
            self._first()
        self._stored_values()
        self._snapshot_parts()
        self._ratings()
        self._method(CheckpointStore, 'write_checkpoint', lambda answer, store, state, metadata, *args, **kwargs:
                     self.add('save_descriptions', metadata))
        self._method(Recorder, 'begin', lambda answer, recorder, sink, state=None, **fields:
                     'manifest' in fields and self.add('save_descriptions', fields['manifest']))
        stand_downs = GoalTime._stand_downs

        @functools.wraps(stand_downs)
        def built(tracker, record, now):
            before = tracker.seen
            stand_downs(tracker, record, now)
            if tracker.seen is not before:
                self.add('stand_down_tables', [record.get(STOOD_DOWN), record.get(STAND_DOWNS)])
        GoalTime._stand_downs = built

    def _ratings(self):
        import pokesim.pcvalue

        def rated(answer, entries, inputs, needed):
            groups = defaultdict(list)
            for entry in entries:
                if not entry.egg:
                    groups[entry.group].append(entry)
            self.add('pc_rating_calls', (entries, inputs), frozenset(groups))
            wanted = content(inputs)
            for group, copies in groups.items():
                self.add('pc_ratings', (copies, wanted, needed(group[0])), group)
        # Both the whole PC's rating and the one that adds a few rows to it end here.
        self._function(pokesim.pcvalue, '_rate', rated)

    def _stored_values(self):
        import pokesim.store
        self._method(pokesim.store, '_parse', lambda answer, k, text: self.add('store_parses', text, k))

    def _snapshot_parts(self):
        import pokecore.regions
        self._method(pokecore.regions, '_build', lambda answer, name, build: self.add('snapshot_parts', answer, name))

    def _first(self):
        import pokesim.emulator  # noqa: F401
        import pokesim.goal_time
        import pokesim.legendary_returns
        import pokesim.ram
        import pokesim.statistics
        import pokesim.store_observe
        self._time_writes(pokesim.legendary_returns.StepTracker, pokesim.goal_time, pokesim.statistics)
        from pokesim.policies.collection import Collection
        from pokesim.policies.navigation import Navigator
        self._function(pokesim.ram, '_decode_snapshot', lambda answer, *args: self.add('memory_decodes', answer))
        self._function(pokesim.store_observe, '_move_returns', lambda answer, host, snapshot:
                       self.add('observations_stored', snapshot))
        self._method(Collection, 'pick', lambda answer, *args: self.add('goal_drafts', answer))
        self._method(Collection, '_sort_partners', lambda answer, snapshot: self.add('partner_ratings', answer))
        listed = [None]

        def edges(answer, navigator):
            if answer['edge_cells'] is not listed[0]:
                listed[0] = answer['edge_cells']
                self.add('walk_lists', listed[0])
        self._method(Navigator, 'state_dict', edges)

    def _second(self):
        import pokecore.gen2.ram
        import pokesim.gen2.collection
        import pokesim.gen2.emulator  # noqa: F401
        import pokesim.gen2.statistics
        import pokesim.gen2.steps
        import pokesim.gen2.store_observe
        import pokesim.goal_time
        self._time_writes(pokesim.gen2.steps.StepTracker, pokesim.goal_time, pokesim.gen2.statistics)
        self._function(pokecore.gen2.ram, '_decode_snapshot', lambda answer, *args: self.add('memory_decodes', answer))
        self._function(pokesim.gen2.store_observe, '_move_returns', lambda answer, host, snapshot:
                       self.add('observations_stored', snapshot))
        # A draft does not know which rung asked for it, so the offer around it says.
        rungs, offer = [None], pokesim.gen2.collection.Rungs.offer

        @functools.wraps(offer)
        def offered(ballot, name, *args, **kwargs):
            rungs.append(name)
            try:
                return offer(ballot, name, *args, **kwargs)
            finally:
                rungs.pop()
        pokesim.gen2.collection.Rungs.offer = offered
        self._function(pokesim.gen2.collection, 'draft', lambda answer, *args: self.add('goal_drafts', answer, rungs[-1]))


def compare(limits, counts, game):
    """The lines that fail ``game`` and the lines that name a limit the counts are now below.

    A count above its limit fails, and so does a piece without a limit or a count. Work done below half its
    limit fails too, since a counter whose function moved finds none. Repeats may fall to nothing."""
    failed, under = [], []
    for piece in sorted(limits.keys() | counts.keys()):
        if piece not in limits or piece not in counts:
            failed.append(f'{game} work: {piece} has no {"count" if piece in limits else "limit"}')
            continue
        for name, what in (('count', 'done'), ('same', 'repeated with nothing new')):
            found, limit = counts[piece][name], limits[piece][name]
            if found > limit:
                failed.append(f'{game} work: {piece} {what} {found} times, limit {limit}')
            elif name == 'count' and found < limit / 2:
                failed.append(f'{game} work: {piece} {what} {found} times, below half its limit of {limit}. Either '
                              'the counter lost the work or this pull request must lower the limit')
            elif found < limit:
                under.append(f'{game} work: {piece} {what} {found} times, so lower its limit of {limit}')
    return failed, under
