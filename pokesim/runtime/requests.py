"""The request queue of a live game: which request runs, what it spent, and what the store keeps."""
from __future__ import annotations

from ..planning import queue as record

READY, RUNNING, WAITING = 'ready', 'running', 'waiting'
# The most frames between two decisions of one run.
GAP = 3600


def queue_of(policy):
    """The live queue of a policy, or None when it takes no requests."""
    requests = getattr(policy, 'requests', None)
    return requests if isinstance(requests, Requests) else None


def queued(policy, mon):
    """Whether a request of the policy's queue asks for the held Pokémon ``mon``."""
    requests = queue_of(policy)
    return bool(requests is not None and mon and requests.protects(mon))


def releases(policy):
    """The owner's release requests, less those for a Pokémon in the request queue. Each is a trade key with
    what the owner confirmed."""
    asked = policy.release_requests() if hasattr(policy, 'release_requests') else {}
    requests = queue_of(policy)
    if not asked or requests is None or not requests.keys:
        return asked
    from ..trade.preferences import base
    kept = set(map(base, requests.keys))
    return {key: value for key, value in asked.items() if base(key) not in kept}


class Requests:
    """A policy calls ``run`` when it takes up a request or leaves one, ``wait`` for each it cannot run,
    ``saw`` for each wild Pokémon a hunt asked for and ``finish`` once a request's goal is reached. The host
    calls ``tick`` after every decision and ``loaded`` after a load. ``store`` is None in a run that keeps
    nothing."""

    def __init__(self, store=None):
        self.store = store
        self.queue = record.Queue.from_dict(store.get(record.KEY) if store else None)
        self.running = None
        self.waits = {}
        self.events = []
        self._clock = None
        self._unsaved = False
        # The bot's own (job, pick) that a resting hunt waits for.
        self._own = None

    def __iter__(self):
        return iter(self.queue.requests)

    def __len__(self):
        return len(self.queue.requests)

    @property
    def active(self):
        """The request that runs now, or None."""
        return next((row for row in self if row.id == self.running), None)

    @property
    def last_level(self):
        """Whether the training that runs has one level to go, which no visit cuts into."""
        row = self.active
        return row is not None and row.kind == record.TRAIN and row.level == row.target['level'] - 1

    @property
    def keys(self):
        return self.queue.keys

    def protects(self, mon):
        """Whether a request asks for the held Pokémon ``mon``."""
        if not self.keys:
            return False
        from ..trade.preferences import answers
        return any(answers(mon, key) for key in self.keys)

    def edit(self, change, clock=0):
        """Apply a person's edit, as the trace logs it: ``op`` with ``request`` to add, ``id`` and ``place`` to
        move or ``id`` to cancel or skip. ``version`` is the queue the person saw. A ValueError says why not."""
        op, version = change['op'], change.get('version')
        if op == 'add':
            queue = record.add(self.queue, record.Request.from_dict(change['request']), version)
        elif op == 'move':
            queue = record.move(self.queue, change['id'], change['place'], version)
        elif op == 'cancel':
            queue = record.cancel(self.queue, change['id'], clock, version)
        elif op == 'skip':
            queue = record.skip(self.queue, change['id'], clock, version)
            self._own = None
            if self.running == change['id']:
                self.running = None
        else:
            raise ValueError('Choose what to do with the queue')
        self._take(queue)

    def run(self, wanted):
        """``wanted`` is the id of the request the policy works on, or None. Those behind it were not asked this
        time, so their old reasons go and they wait their turn."""
        self.running = wanted
        if wanted is not None and self.resting:
            # Another request took the turn a resting hunt leaves.
            self._take(record.rested(self.queue))
        ids = [row.id for row in self]
        if wanted in ids:
            for ident in ids[ids.index(wanted):]:
                self.waits.pop(ident, None)

    def wait(self, wanted, why):
        self.waits[wanted] = why
        if self.running == wanted:
            self.running = None

    def saw(self):
        """A wild Pokémon of the species the running hunt asks for appeared."""
        if self.active is not None:
            self.queue = record.charge(self.queue, self.running, seen=1)
            self._unsaved = True

    def reached(self, wanted, level):
        """The Pokémon of a training or an evolution is at ``level``."""
        if self.queue.find(wanted)[1].level != level:
            self.queue = record.reached(self.queue, wanted, level)
            self._unsaved = True

    def finish(self, wanted, key=None):
        """The request reached its goal. ``key`` is the trade key of the Pokémon a hunt caught, which is set to
        Never trade so that nothing releases or trades it."""
        if key and self.store:
            from ..trade.preferences import KEEP
            self.store.set_trade_preference(key, {'state': KEEP})
        self._end(wanted, record.DONE)

    def tick(self, clock, busy=False):
        """Charge the running request the frames since the last decision. A limit reached in a battle ends the
        request once the battle is over and its catch is judged (``busy``), so the last encounter counts."""
        before, self._clock = self._clock, clock
        row = self.active
        if row is None:
            return
        # A longer gap was a person's or a trade's, not the request's.
        if before is not None and before < clock <= before + GAP:
            self.queue = record.charge(self.queue, row.id, frames=clock - before)
            self._unsaved = True
        if busy or not self.active.out:
            return
        if row.turns:
            self._own = None
            self._take(record.turned(self.queue, row.id, clock))
            self.running = None
        else:
            self._end(row.id, record.SPENT)

    @property
    def resting(self):
        return any(row.rests is not None for row in self)

    def own(self, job, pick, clock):
        """While a hunt rests, what the bot does by itself after each decision: its ``job`` or None, and what the
        policy's ``bot_pick`` gives. The rest is over once a second job begins, and after REST in any case."""
        first, new = self._own, job is not None and (job, pick)
        ended = first and new and (job != first[0] or pick is not first[1])
        if ended or not all(row.rests is None or 0 <= row.rests - clock <= record.REST for row in self):
            self._take(record.rested(self.queue))
        self._own = None if ended else first or new or None

    def loaded(self, saved):
        """After a load of a save made at play clock ``saved``, or None when it names none. The first load of a
        worker counts too, since the one before may have died after its last save."""
        self.running, self._clock = None, saved
        self.waits.clear()
        queue = self.queue if saved is None else record.rewound(self.queue, saved)
        if queue is not self.queue:
            self._take(queue)

    def new_game(self):
        """The adventure starts again from power-on and goes on with the same queue."""
        self.loaded(None)
        self._take(record.settled(self.queue))

    def flush(self):
        if self._unsaved and self.store:
            self.store.set(record.KEY, self.queue.to_dict())
        self._unsaved = False

    def restore(self, data):
        """Take the queue a trace segment began with. What had ended by then stays ended in the replay."""
        self._take(record.settled(record.Queue.from_dict(data)))

    def outcome(self):
        """What play changes in the queue, for the trace."""
        ended = self.queue.ended
        return {'running': self.running, 'queue': [row.id for row in self],
                'ended': [ended[0].request.id, ended[0].how] if ended else None}

    def view(self):
        """The queue as the pages show it."""
        def state(row):
            return RUNNING if row.id == self.running else WAITING if row.id in self.waits else READY
        return {'version': self.queue.version,
                'requests': [{**row.to_dict(), 'state': state(row), 'why': self.waits.get(row.id)} for row in self],
                'ended': [row.to_dict() for row in self.queue.ended]}

    def take_events(self):
        events, self.events = self.events, []
        return events

    def _end(self, wanted, how):
        row = self.queue.find(wanted)[1]
        self._take(record.end(self.queue, wanted, how, self._clock or 0))
        if how == record.DONE and row.kind != record.HUNT:
            # The level, the evolution or the race has its own entry (state/journal.py ON_PAGE hides the old ones).
            return
        title = f'{row.label}: done' if how == record.DONE else f'{row.label}: stopped at its limit'
        self.events.append({'type': 'plan', 'title': title, 'body': 'From the request queue.', 'priority': 2,
                            'tags': 'pushpin'})

    def _take(self, queue):
        self.queue = queue
        ids = {row.id for row in queue.requests}
        self.waits = {key: why for key, why in self.waits.items() if key in ids}
        if self.running not in ids:
            self.running = None
        self._unsaved = True
        self.flush()
