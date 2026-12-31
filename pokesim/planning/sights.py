"""Short visits to places and people a finished game has nothing to gain from, at most one a game day
(docs/design/goal-queue.md section 7).

Each generation keeps a table of ``Sight`` rows, says which of them can be visited now and presses the buttons. Which
one comes next, how a visit goes on once something opened and when it counts is the same for both.
"""
from __future__ import annotations

from dataclasses import dataclass

from .goals import Abandon

HOUR = 216000
DAY = 24 * HOUR
# Frames a visit may take with its walk, heals and battles.
LIMIT = HOUR // 3
# Frames the best moment stays on the screen, and into it when its picture is taken.
LOOK, PICTURE = 240, 120
# Frames without a text after which the person has nothing more to say.
SETTLE = 90
# A visit to the slot machines ends after this many spins or frames there. At three coins each it costs 60 at most.
SPINS, BET, PLAY = 20, 3, HOUR // 12
# The coins it takes to play. A game with fewer buys 50 at this price when it holds at least this much money.
COINS, COINS_PRICE, RICH = 9, 1000, 20000
# What the machine says between two spins, for all six games.
OVER = ('TIME!', 'DARN!', 'GO?', 'AGAIN?', 'BET HOW')
# The visits with a turn of their own each day, beside the one place a day.
OWN = frozenset({'buena', 'buena_prize'})


@dataclass(frozen=True)
class Stop:
    """Where to go and what to do there. ``who`` is the name of a person or sign on ``map``, or a tile with the way to
    face, as (x, y, facing). A tile with no way to face starts the scene by itself."""
    map: str
    who: object = None
    # The row to choose in the menu or question that opens.
    answer: int = 0
    # Whether it asks for a team member.
    member: bool = False
    # The item it sells for the next stop, passed by while the bag holds one.
    buys: str = ''
    # The gift of the stop before it, put into the item storage of the PC here. A full bag would sell it.
    stores: int = 0


@dataclass(frozen=True)
class Sight:
    key: str
    # What the live page says while the visit runs, and the journal after it.
    title: str
    told: str
    stops: tuple[Stop, ...]
    # The words on the screen at the best moment. A visit that never shows them does not count. Without any, the first
    # text of the last stop is it.
    shows: str = ''
    # How many pages of that moment to turn before leaving with B, or None to read to the end.
    pages: int | None = None
    # Game days before the next visit.
    rest: float = 3
    # What it needs: species owned, money, and an entry free in the bag.
    owned: int = 0
    money: int = 0
    room: bool = False
    # The weekdays, 0 for Sunday, and the hours it is open. Empty for always.
    weekdays: frozenset[int] = frozenset()
    hours: frozenset[int] = frozenset()
    # The flag the visit sets, which tells whether it counted. Nothing is left to see while it is set.
    flag: str | None = None
    # Shown once for ever, and a milestone in the journal.
    milestone: bool = False
    # Comes before the others and outside the one a day, until it was seen.
    first: bool = False
    # Only for slot machines: what the journal says when no spin won. Their first stop is the counter that sells coins,
    # and each later one a machine, tried when the one before it is out of order.
    lost: str = ''


# The fields a visit writes once it is under way.
RUN = frozenset({'stop', 'opened', 'quiet', 'seen', 'told', 'turned', 'began', 'bet', 'spins', 'stored', 'radio'})


def _seen(kept, row):
    return kept.get(row.key, (0, 0))[1]


def due(rows, kept, clock):
    """The rows whose rest is over, the one to visit next first. ``kept`` holds (the clock of the last visit, how many
    counted) by key, and a visit that failed rests as long as one that did not."""
    today = clock - latest(kept, -DAY) < DAY
    found = [(not row.first or _seen(kept, row) > 0, kept.get(row.key, (-1, 0))[0], place, row)
             for place, row in enumerate(rows)
             if (row.key not in kept or clock - kept[row.key][0] >= row.rest * DAY)
             and not (row.milestone and _seen(kept, row))]
    return [row for later, _, _, row in sorted(found, key=lambda entry: entry[:3])
            if not (later and today) or row.key in OWN]


def latest(kept, default=0):
    """The clock of the last visit to any place but the ones with their own turn, ``default`` before the first."""
    return max((last for key, (last, _) in kept.items() if key not in OWN), default=default)


def note(kept, row, clock, counted=False):
    """``kept`` with a visit to ``row`` that started at ``clock``, or that ``counted`` then."""
    return {**kept, row.key: [clock, _seen(kept, row) + counted]}


def offer(row, clock):
    """The goal of a visit to ``row`` that starts at ``clock``."""
    return {'method': 'sight', 'sight': row.key, 'key': f'sight:{row.key}', 'stop': 0, 'since': clock}


def finished(row, run, clock, flagged):
    """Whether the visit ``run`` is over, or an Abandon when it showed nothing. ``flagged`` says whether the flag of
    ``row`` is set."""
    if clock - run['since'] >= LIMIT:
        return Abandon('The visit took too long')
    if run['stop'] < len(row.stops):
        return False
    return bool(flagged if row.flag else run.get('told')) or Abandon('There was nothing to see')


def stop_of(row, run, coins):
    """The stop ``run`` is at. With enough ``coins`` in the Coin Case the counter is passed by."""
    if row.lost and not run['stop'] and coins >= COINS:
        run['stop'] = 1
    return row.stops[min(run['stop'], len(row.stops) - 1)]


def lever(text, leaving):
    """The press a slot machine that shows ``text`` waits for: 'a', 'b', 'yes' or 'no'. B does nothing while the reels
    turn."""
    if 'YES' in text and 'NO' in text:
        return 'no' if leaving else 'yes'
    return 'b' if leaving and 'START!' not in text else 'a'


def _spin(run, clock, text, coins):
    """``follow`` at a slot machine: 'picture' at the first win, 'lost' at the end of the last spin when none won."""
    if 'BET HOW' in text:
        run['bet'] = True
    elif 'START!' in text and run.pop('bet', False):
        run['spins'] = run.get('spins', 0) + 1
    spins = run.get('spins', 0)
    leaving = spins >= SPINS or coins < BET or clock - run.setdefault('began', clock) >= PLAY
    won = 'LINED UP' in text and 'COINS!' in text
    if spins and not run.get('told') and (won or leaving and any(words in text for words in OVER)):
        run['told'] = True
        return 'picture' if won else 'lost'
    return lever(text, leaving)


def _next(row, run):
    """Leave the stop for the next one, or for the end once a slot machine was played."""
    run['stop'] = len(row.stops) if run.get('spins') else run['stop'] + 1
    run.pop('opened')
    run.pop('quiet')


def follow(row, run, clock, text, coins=0):
    """What to do at the stop of ``run`` once something opened: 'wait', 'answer', 'a', 'b' or 'picture', which waits
    too, and at a slot machine what ``_spin`` adds. ``text`` is the upper case text on the screen, or None in the
    overworld."""
    if text is None:
        if clock - run.setdefault('quiet', clock) >= SETTLE:
            _next(row, run)
        return 'wait'
    run.pop('quiet', None)
    if row.lost:
        return _spin(run, clock, text, coins)
    best = row.shows in text if row.shows else run['stop'] == len(row.stops) - 1
    if best and clock - run.setdefault('seen', clock) < LOOK:
        if not run.get('told') and clock - run['seen'] >= PICTURE:
            run['told'] = True
            return 'picture'
        return 'wait'
    if row.pages is None or 'seen' not in run:
        return 'answer'
    if best and run.setdefault('turned', 0) < row.pages:
        run['turned'] += 1
        # The next page stays as long.
        run['seen'] = clock
        return 'a'
    return 'b'


def entry(row, kept, lost=False):
    """The journal entry of a visit: a milestone, a small one, or for a place seen before one that only the full
    journal shows."""
    return {'type': 'visit', 'title': row.lost if lost else row.told, 'priority': 1 if _seen(kept, row) else 4 if row.milestone else 2,
            'tags': 'mortar_board' if row.milestone else 'camera'}
