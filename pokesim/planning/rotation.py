"""Whose turn it is among the bot's own work after the story (docs/design/goal-queue.md section 7).

The kinds of work take turns, and inside a kind the species and the places do. The one that waited longest goes
first. A turn lasts about half a game hour, with another species when it is done with one. Both generations use it.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .jobs import BETTER, BREED, CATCH, EVOLVE, MARATHON, SHINY, TRAIN

# Walking to a place never seen or to a trainer never beaten. The queue does not list it.
EXPLORE = 'explore'
# In the order they start in.
KINDS = (CATCH, SHINY, TRAIN, BETTER, EVOLVE, BREED, MARATHON, EXPLORE)
# Game frames of a turn. A marathon has its own end. A hunt's turn is shorter, so that with one other kind on offer
# the hunts together stay under 60% of the time and that kind under 40%.
TURN, HUNT_TURN = 36 * 3600, 27 * 3600
HUNTS = frozenset((CATCH, SHINY, BETTER))


@dataclass(frozen=True)
class Work:
    """Something the bot could do in its next turn."""
    kind: str
    # The species it is about, a name both a catch and its evolution keep, or None.
    subject: object = None
    place: object = None
    # A missing Pokédex entry, a missing level 100 credit or a linked game's wish goes before the rest of its kind.
    first: bool = False
    # Frames until it pays, which decides between places for one species that waited equally long.
    cost: float = 0.0
    item: object = field(default=None, compare=False)


class Rotation:
    def __init__(self, data=None):
        data = data or {}
        # The number of the latest turn, and the turn each kind, species and place had last.
        self.turns, self.last = data.get('turns', 0), dict(data.get('last', {}))
        # The kind of the turn under way, or None, and the frames it used.
        self.kind, self.spent = data.get('kind'), data.get('spent', 0)

    def to_dict(self):
        return {'turns': self.turns, 'last': dict(self.last), 'kind': self.kind, 'spent': self.spent}

    def _had(self, name):
        return self.last.get(name, 0)

    def kinds(self, found):
        """The kinds in ``found``, the one that waited longest first. A turn with time left goes on before them."""
        return sorted(found, key=lambda kind: (not self._goes_on(kind), self._had(kind), KINDS.index(kind)))

    def _goes_on(self, kind):
        return kind == self.kind and kind != MARATHON and not self.over

    def wait(self, kind, subject, first=False):
        """Orders the species of one kind, the next one lowest."""
        had = self._had(f'{kind}:{subject}')
        # The species of the last turn waits, also when it is still missing.
        return had == self.turns > 0, not first, had

    def place(self, name):
        """Orders the places, the one that waited longest lowest."""
        return self._had(f'place:{name}')

    def _within(self, work):
        return (self.wait(work.kind, work.subject, work.first), self.place(work.place), work.cost, str(work.subject),
                str(work.place))

    def order(self, works):
        """The coming turns, with one for each species of a kind. The first is the next turn."""
        rows = {}
        for work in sorted(works, key=self._within):
            rows.setdefault(work.kind, {}).setdefault(work.subject, work)
        queues = [list(rows[kind].values()) for kind in self.kinds(rows)]
        return [queue[turn] for turn in range(max(map(len, queues), default=0)) for queue in queues if turn < len(queue)]

    def begin(self, work):
        """Start a turn with ``work``, or go on with the one under way when it caught or trained what it came for."""
        if not self._goes_on(work.kind):
            self.turns += 1
            self.kind, self.spent = work.kind, 0
        self.last.update({name: self.turns for name in (work.kind, f'{work.kind}:{work.subject}', f'place:{work.place}')})

    def charge(self, frames):
        self.spent += frames

    @property
    def over(self):
        length = HUNT_TURN if self.kind in HUNTS else TURN
        return self.kind is not None and self.kind != MARATHON and self.spent >= length
