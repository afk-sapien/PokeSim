"""Whose turn it is among the bot's own work after the story (docs/design/goal-queue.md section 7).

The kinds of work take turns, and inside a kind the species and the places do. Each kind has one turn in a round, in
another order each round, and the species and place that waited longest go first. A turn lasts about half a game hour,
with another species when it is done with one. Both generations use it.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import cache
from random import Random

from .jobs import BETTER, BREED, CATCH, EVOLVE, EXPLORE, LEAD, MARATHON, SAFARI, SHINY, TRAIN

# In the order they start in.
KINDS = (CATCH, SHINY, TRAIN, BETTER, EVOLVE, BREED, MARATHON, EXPLORE, SAFARI)
# Their turn is one race or one paid entry, however long that takes.
WHOLE = frozenset((MARATHON, SAFARI))
# Game frames of any other turn. A hunt's turn is shorter, so that with one other kind on offer
# the hunts together stay under 60% of the time and that kind under 40%.
TURN, HUNT_TURN = 36 * 3600, 27 * 3600
HUNTS = frozenset((CATCH, SHINY, BETTER))
# A better copy rarer than this is hunted only after so many turns for likelier ones.
RARE, RARE_AFTER = 1 / 1000, 4
# This many training turns go by finish_rank, and the next one to the species that waited longest. A PC can be short of
# room for weeks, and a shiny that frees no place would never train.
RANKED_TRAINING = 2
# One training turn of this many may go first to the only copy of a stage, which evolves away (Rotation.keeps_stages).
# A multiple of RANKED_TRAINING + 1, so it falls on a turn without a rank.
STAGE_TRAINING = 12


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
    # What finish_rank says, the lowest first.
    rank: int = 0
    # How likely a turn finds a better copy, next to the other species of the kind, and whether one is rarer than RARE.
    odds: float = 1.0
    rare: bool = False
    # A legendary, which takes every other catch turn, so it never waits behind each missing entry.
    legend: bool = False

    @property
    def name(self):
        return f'{self.kind}:{self.subject}'


def finish_rank(kind, level, frees):
    """Where a species whose best copy trains toward level 100 beside one that is there (pcvalue.unfinished) comes in
    a turn of ``kind``. ``level`` is that copy's, or None for any other species. A hunt takes the others first, since
    one more find would lead at a low level again. ``frees`` is for a PC short of room, and says whether the older copy
    can go after the training (Rating.finishers). Of those the one nearest to 100 trains first."""
    if level is None:
        return 0
    if kind in (SHINY, BETTER):
        return 1
    return -level if kind == TRAIN and frees else 0


def for_last_place(works, full):
    """``works``, and while the PC is ``full`` but for its last place no shiny hunt beside a missing entry, which goes
    before it."""
    missing = full and any(work.kind == CATCH and work.first for work in works)
    return [work for work in works if not (missing and work.kind == SHINY)]


@cache
def shuffled(number):
    """The order of the kinds in the round ``number``, the same in every replay. The first round keeps theirs."""
    return KINDS if number == 0 else tuple(Random(number).sample(KINDS, len(KINDS)))


class Rotation:
    def __init__(self, data=None):
        data = data or {}
        # The number of the latest turn, and the turn each kind, species and place had last.
        self.turns, self.last = data.get('turns', 0), dict(data.get('last', {}))
        # The number of the round, in which each kind has one turn, and the last turn before it.
        self.round, self.before = data.get('round', 0), data.get('before', 0)
        # The kind of the turn under way, or None, and the frames it used.
        self.kind, self.spent = data.get('kind'), data.get('spent', 0)
        # Whether a person ended the turn.
        self.stopped = data.get('stopped', False)
        # The names of the works a person moved up, the next one first.
        self.wanted = list(data.get('wanted', ()))
        # The turns for a better copy since the last one for a rare one.
        self.likely = data.get('likely', 0)
        # The training turns since the last one that kept no stage back.
        self.ranked = data.get('ranked', 0)
        # Whether the last catch turn was a legendary's.
        self.legend = data.get('legend', False)

    def to_dict(self):
        return {'turns': self.turns, 'last': dict(self.last), 'round': self.round, 'before': self.before,
                'kind': self.kind, 'spent': self.spent, 'likely': self.likely, 'ranked': self.ranked, 'legend': self.legend,
                'stopped': self.stopped, 'wanted': list(self.wanted)}

    def _had(self, name):
        return self.last.get(name, 0)

    def _wish(self, name):
        return self.wanted.index(name) if name in self.wanted else len(self.wanted)

    def kinds(self, found):
        """The kinds in ``found``, those with no turn this round first and the kind of the last turn at the end. A turn
        with time left goes on before them, and then come the kinds a person moved up."""
        def order(kind):
            wish = min((self._wish(name) for name in self.wanted if name.startswith(f'{kind}:')), default=len(self.wanted))
            had = self._had(kind) > self.before
            return not self._goes_on(kind), wish, kind == self.kind, had, shuffled(self.round + had).index(kind)
        return sorted(found, key=order)

    def _goes_on(self, kind):
        return kind == self.kind and kind not in WHOLE and not self.over

    @property
    def keeps_stages(self):
        """Whether the next training turn leaves the only copy of a stage behind the others."""
        return self.ranked != STAGE_TRAINING - 1

    def wait(self, kind, subject, first=False, rank=0, odds=1.0, rare=False, legend=False):
        """Orders the species of one kind, the next one lowest. One a person moved up goes before any ``rank``. The
        turns a species waited count by its ``odds``, so a likelier one comes more often."""
        name = f'{kind}:{subject}'
        had = self._had(name)
        # The species of the last turn waits, also when it is still missing.
        last = self._had(kind) if kind == BETTER else self.turns
        if kind == TRAIN and self.ranked % (RANKED_TRAINING + 1) == RANKED_TRAINING:
            rank = 0
        return (self._wish(name), rank, had == last > 0, legend == self.legend, not first,
                rare == (self.likely < RARE_AFTER), odds * (had - self.turns - 1))

    def latest(self, kind, subject):
        """Whether ``subject`` had the last turn of ``kind``."""
        return self._had(f'{kind}:{subject}') == self._had(kind) > 0

    def came_after(self, kind, turn):
        """Whether ``kind`` had a turn after the one numbered ``turn``."""
        return self._had(kind) > turn

    def place(self, name):
        """Orders the places, the one that waited longest lowest."""
        return self._had(f'place:{name}')

    def _within(self, work):
        return (self.wait(work.kind, work.subject, work.first, work.rank, work.odds, work.rare, work.legend),
                self.place(work.place), work.cost, str(work.subject), str(work.place))

    def order(self, works):
        """The coming turns, with one for each species of a kind. The first is the next turn."""
        rows, odds = {}, {}
        for work in works:
            odds[work.name] = max(work.odds, odds.get(work.name, 0))
        # A species waits by the odds of its best place, so its places still take turns.
        for work in sorted(works, key=lambda work: self._within(replace(work, odds=odds[work.name]))):
            rows.setdefault(work.kind, {}).setdefault(work.subject, work)
        queues = {kind: list(found.values()) for kind, found in rows.items()}
        # Each turn changes which comes after it, so they are played ahead.
        ahead, coming = Rotation(self.to_dict()), []
        while queues:
            kind = ahead.kinds(queues)[0]
            coming.append(queues[kind].pop(0))
            ahead.begin(coming[-1])
            ahead.stopped = True
            if not queues[kind]:
                del queues[kind]
        return coming

    def begin(self, work):
        """Start a turn with ``work``, or go on with the one under way when it caught or trained what it came for."""
        if not self._goes_on(work.kind):
            if self._had(work.kind) > self.before:
                self.round, self.before = self.round + 1, self.turns
            self.turns += 1
            self.kind, self.spent, self.stopped = work.kind, 0, False
            if work.kind == BETTER:
                self.likely = 0 if work.rare else self.likely + 1
            if work.kind == TRAIN:
                self.ranked = (self.ranked + 1) % STAGE_TRAINING
        if work.kind == CATCH:
            self.legend = work.legend
        self.wanted = [name for name in self.wanted if name != work.name]
        self.last.update({name: self.turns for name in (work.kind, work.name, f'place:{work.place}')})

    def steer(self, change):
        """A person's edit: ``skip`` names a work that counts as having had its turn, ``running`` when it is the one
        under way, and ``lead`` names the ones to do next, in order."""
        if change['op'] == LEAD:
            self.wanted = list(change['turns'])
            return
        name = change['turn']
        self.turns += 1
        self.last.update({name: self.turns, name.partition(':')[0]: self.turns})
        self.wanted = [other for other in self.wanted if other != name]
        self.stopped = self.stopped or change.get('running', False)

    def charge(self, frames):
        self.spent += frames

    @property
    def over(self):
        length = HUNT_TURN if self.kind in HUNTS else TURN
        return self.kind is not None and (self.stopped or self.kind not in WHOLE and self.spent >= length)
