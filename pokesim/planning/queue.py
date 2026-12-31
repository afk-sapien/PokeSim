"""The request queue: what a person asked the bot to do next, in order.

It lives in the adventure store and not in a save, so a restart, a reload and a new game keep it. The
functions here are pure. ``runtime/requests.py`` runs them for a live game.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field, replace

KEY = 'request-queue-v1'
LIMIT = 20
DONE_KEPT = 10
HOUR = 60 * 3600
# What a person may set for a hunt, and what a training or an evolution gets.
HOURS = 1, 999
DEFAULT_HOURS, HELD_HOURS = 2, 72
# The most play clock frames a request back from its turn waits for the bot to do one job of its own.
REST = 2 * HOUR

HUNT, TRAIN, EVOLVE, MARATHON = 'hunt', 'train', 'evolve', 'marathon'
ANY, SHINY, DVS = 'any', 'shiny', 'dvs'
WILD = 'wild'

DONE, SPENT, CANCELLED = 'done', 'limit', 'cancel'
AFTER_CHAMPION = 'After the Champion'
STUCK = 'It got stuck and is tried again later'
RESTS = 'The bot does a job of its own first'

FULL = f'The queue holds {LIMIT} requests. Remove one first.'
TWICE = 'Already in the queue'
STALE = 'The queue changed. Here is the new one.'
GONE = 'That request is no longer in the queue'
QUEUED = 'In the request queue. Cancel the request first.'


class Stale(ValueError):
    """An edit made against an older queue."""


@dataclass(frozen=True)
class Request:
    """``target`` for a hunt: species (dex), success, rating, place and method. For a training: key, level and
    evolve. For an evolution: key, into (dex) and item. A marathon has none. ``key`` is a trade key without its
    stamp, which changes as the Pokémon is played."""
    id: str
    kind: str
    target: dict
    # What the pages and the journal call it, such as "Hunt a shiny Pikachu".
    label: str = ''
    # Game hours and wild Pokémon of the species that end it, or None for no limit.
    hours: int | None = DEFAULT_HOURS
    encounters: int | None = None
    # Play clock frames it ran and wild Pokémon of the species it met.
    spent: int = 0
    seen: int = 0
    # The level the Pokémon of a training or an evolution had when the bot last looked.
    level: int | None = None
    # What a shiny hunt had spent and seen when its turn began, and the play clock at which its rest is over at
    # the latest, or None while it does not rest.
    began: tuple = (0, 0)
    rests: int | None = None

    @property
    def turns(self):
        """Whether a limit only ends its turn."""
        return self.kind == HUNT and self.target['success'] == SHINY

    @property
    def key(self):
        """The trade key of the Pokémon it asks for, or None for a hunt and a marathon."""
        return self.target.get('key')

    @property
    def subject(self):
        """What one request at a time may ask for."""
        return self.kind, self.target['species'] if self.kind == HUNT else self.key

    @property
    def out(self):
        """Whether a limit is reached."""
        spent, seen = self.began
        return (self.hours is not None and self.spent - spent >= self.hours * HOUR
                or self.encounters is not None and self.seen - seen >= self.encounters)

    def to_dict(self):
        return {**asdict(self), 'target': dict(self.target), 'began': list(self.began)}

    @classmethod
    def from_dict(cls, data):
        return cls(data['id'], data['kind'], dict(data['target']), data.get('label', ''), data['hours'],
                   data.get('encounters'), data.get('spent', 0), data.get('seen', 0), data.get('level'),
                   tuple(data.get('began', (0, 0))), data.get('rests'))


@dataclass(frozen=True)
class Ended:
    request: Request
    how: str
    # The play clock when it ended, and the place it had, for a reload to before that.
    at: int
    place: int = 0

    def to_dict(self):
        return {'request': self.request.to_dict(), 'how': self.how, 'at': self.at, 'place': self.place}

    @classmethod
    def from_dict(cls, data):
        return cls(Request.from_dict(data['request']), data['how'], data['at'], data.get('place', 0))


@dataclass(frozen=True)
class Queue:
    # One more on every edit by a person. Play leaves it, so a running request never makes an edit stale.
    version: int = 0
    requests: tuple = ()
    ended: tuple = field(default=())

    def to_dict(self):
        return {'version': self.version, 'requests': [row.to_dict() for row in self.requests],
                'ended': [row.to_dict() for row in self.ended]}

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        return cls(data.get('version', 0), tuple(map(Request.from_dict, data.get('requests', ()))),
                   tuple(map(Ended.from_dict, data.get('ended', ()))))

    def find(self, wanted):
        """(place, request) of the request with id ``wanted``."""
        for place, row in enumerate(self.requests):
            if row.id == wanted:
                return place, row
        raise ValueError(GONE)

    @property
    def keys(self):
        """The trade keys of the Pokémon the queue asks for."""
        return tuple(row.key for row in self.requests if row.key)


def stones(requests):
    """The evolution items ``requests`` need, as {item id: count}."""
    return Counter(row.target['item'] for row in requests or () if row.kind == EVOLVE)


def _edit(queue, version, requests, **changes):
    if version is not None and version != queue.version:
        raise Stale(STALE)
    return replace(queue, version=queue.version + 1, requests=tuple(requests), **changes)


def add(queue, request, version=None):
    if any(row.subject == request.subject for row in queue.requests):
        raise ValueError(TWICE)
    if len(queue.requests) >= LIMIT:
        raise ValueError(FULL)
    return _edit(queue, version, (*queue.requests, request))


def move(queue, wanted, place, version=None):
    old, row = queue.find(wanted)
    rest = [other for other in queue.requests if other is not row]
    # A person who moves a hunt that rests wants it at its new place.
    rest.insert(max(0, min(place, len(rest))), replace(row, rests=None))
    return _edit(queue, version, rest)


def cancel(queue, wanted, at, version=None):
    place, row = queue.find(wanted)
    return replace(_edit(queue, version, [other for other in queue.requests if other is not row]),
                   ended=_ended(queue, row, CANCELLED, at, place))


def _ended(queue, request, how, at, place):
    return (Ended(request, how, at, place), *queue.ended)[:DONE_KEPT]


def end(queue, wanted, how, at):
    """Play ends a request: its goal is reached or a limit is."""
    place, row = queue.find(wanted)
    return replace(queue, requests=tuple(other for other in queue.requests if other is not row),
                   ended=_ended(queue, row, how, at, place))


def turned(queue, wanted, at):
    """A shiny hunt at its limit goes behind the other requests with all it counted, and rests."""
    row = queue.find(wanted)[1]
    began = (row.spent, row.seen) if row.turns else row.began
    behind = replace(row, began=began, rests=at + REST)
    return replace(queue, requests=(*(other for other in queue.requests if other is not row), behind))


def skip(queue, wanted, at, version=None):
    """A person sends a request behind the others. It keeps its count, and only a shiny hunt's limit counts anew."""
    return _edit(queue, version, turned(queue, wanted, at).requests)


def rested(queue):
    """Every request may run again."""
    return replace(queue, requests=tuple(replace(row, rests=None) for row in queue.requests))


def charge(queue, wanted, frames=0, seen=0):
    place, row = queue.find(wanted)
    row = replace(row, spent=row.spent + frames, seen=row.seen + seen)
    return replace(queue, requests=(*queue.requests[:place], row, *queue.requests[place + 1:]))


def reached(queue, wanted, level):
    place, row = queue.find(wanted)
    return replace(queue, requests=(*queue.requests[:place], replace(row, level=level), *queue.requests[place + 1:]))


def settled(queue):
    """The queue at the start of a new game or a replay, whose clock is another. No load brings back what ended
    before it."""
    return replace(rested(queue), ended=tuple(replace(row, at=0) for row in queue.ended))


def rewound(queue, saved):
    """The queue after a load of a save made at play clock ``saved``. A request done since then is not done in
    the loaded game, so it goes back to its place. A limit reached or a cancel stands, and so does what each
    request spent."""
    undone = [row for row in queue.ended if row.how == DONE and saved < row.at]
    requests = list(queue.requests)
    back = []
    for row in undone:
        if len(requests) < LIMIT and all(other.subject != row.request.subject for other in requests):
            requests.insert(min(row.place, len(requests)), row.request)
            back.append(row)
    if not back:
        return queue
    return replace(queue, requests=tuple(requests), ended=tuple(row for row in queue.ended if row not in back))
