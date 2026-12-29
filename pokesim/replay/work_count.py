"""Counts the large pieces of work a run does, and how many of them had nothing new to work on.

Writes the game spaces by seconds are spaced by the run's frames here, so a busy machine changes nothing. A
piece counts where the work happens, below any cache. It is the same when it repeats the last one of its
kind, judged by its input, or by its answer where the input is too large to compare (a memory decode, a
goal draft, a partner rating).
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
# The percent a count may be over its stored limit, since a play change takes the one game counted another way.
OVER_PERCENT = 3
_CLOCKS = ('frame', 'playtime')
_ADDRESS = re.compile(r' at 0x[0-9a-fA-F]+')


def content(value):
    """What ``value`` holds, as a digest that is equal for equal content in one run."""
    if dataclasses.is_dataclass(value) and hasattr(value, 'frame'):
        value = {field.name: getattr(value, field.name) for field in dataclasses.fields(value)
                 if field.repr and field.name not in _CLOCKS}
    return hashlib.sha256(_ADDRESS.sub('', repr(value)).encode()).digest()


class WorkCount:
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
        """Count each commit that wrote something. ``sql`` includes the values."""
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
        """Call it once the settings are installed and before the run starts."""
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


def _judge(found, limit, done):
    """(whether ``found`` fails, what to say of it), or None at the limit. Repeats, not ``done``, may fall to nothing."""
    if found * 100 > limit * (100 + OVER_PERCENT):
        return True, f'more than {OVER_PERCENT}% over its limit of {limit}'
    if found > limit:
        return False, f'within {OVER_PERCENT}% of its limit of {limit}'
    if done and found < limit / 2:
        return True, (f'below half its limit of {limit}. Either the counter lost the work or this pull request must '
                      'lower the limit')
    return (False, f'so lower its limit of {limit}') if found < limit else None


def compare(limits, counts, game):
    """(lines that fail ``game``, lines that report a small rise or a limit the counts are now below).

    Work done below half its limit fails too, since a counter whose function moved finds none."""
    failed = [f'{game} work: {piece} has no {"count" if piece in limits else "limit"}'
              for piece in sorted(limits.keys() ^ counts.keys())]
    notes = []
    for piece in sorted(limits.keys() & counts.keys()):
        for name, what in (('count', 'done'), ('same', 'repeated with nothing new')):
            found = counts[piece][name]
            if verdict := _judge(found, limits[piece][name], name == 'count'):
                (failed if verdict[0] else notes).append(f'{game} work: {piece} {what} {found} times, {verdict[1]}')
    return failed, notes
