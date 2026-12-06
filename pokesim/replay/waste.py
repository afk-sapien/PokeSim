"""The span trace of one gate run and the bounded join that scores it (docs/design/waste-measure.md).

Reporting only: the gate judges neither. ``run_one`` opens a span record where it opens a span, steps it
where it adds a step's frames, and marks how it closed where it closes it. A record keeps the span's row
and goal key, its start and end as frames into the run, its frames, its goal events as [frame, kind], its
progressed bit, the story objective it served and the frame it showed that objective done.

The objective is the first row of the goal's story key whose done_when does not hold when the span opens.
A goal outside the story tables and a done_when the snapshot cannot read have none, and the bounded join
credits nothing there. A step the game marks with no flag, item or badge is done by where the player
stands ("at" and "off"), as the policy reads it to move past the step.
"""
from __future__ import annotations

from .. import story

# rung.py's RESTOCK_GOALS and heal: a stop that neither credits a dry span nor ends its join.
SUPPLY = frozenset({'restock', 'buy_balls', 'sell_supplies', 'heal'})
# How a span ended. A switch closes it outside battle, and in battle when the pause slot is taken. A
# paused span's row coming back closes the span that ran during the battle, and a switch outside battle
# to any other row drops the paused span. The span open at the end and the one in the slot stay unjudged.
UNJUDGED = frozenset({'open', 'paused'})


def story_game(generation, game):
    """The story table's name for a run's game: Blue plays Red's rows."""
    if generation == 1:
        return 'yellow' if game == 'yellow' else 'red'
    return game


def places(need, on, x, y):
    """The checks of a done_when that names places: "at" holds on any one of its maps, inside the bounds
    it gives, and "off" holds on none of its maps. ``on(name)`` says whether the read is on map ``name``."""
    checks = []
    if 'at' in need:
        checks.append(any(on(spot['map']) and spot.get('x_min', 0) <= x <= spot.get('x_max', 255)
                          and spot.get('y_min', 0) <= y <= spot.get('y_max', 255) for spot in need['at']))
    checks += [not on(name) for name in need.get('off', ())]
    return checks


def _gen1(need, snapshot):
    from ..strategy_data import EVENTS, ITEMS, MAPS, event_set, object_hidden
    held = {item for item, _ in snapshot.items}
    checks = []
    for flag in need.get('flags', ()):
        if '{' in flag or flag not in EVENTS:  # A choice the trace does not hold, or a flag the tables lack.
            return None
        checks.append(event_set(snapshot.event_flags, flag))
    checks += [ITEMS[name] in held for name in need.get('items', ())]
    checks += [ITEMS[name] not in held for name in need.get('drop', ())]
    checks += [object_hidden(snapshot, MAPS[name], index) for name, index in need.get('hidden', ())]
    if 'saffron' in need:
        checks.append(bool(snapshot.saffron_open) == need['saffron'])
    if 'at' in need or 'off' in need:
        checks += places(need, lambda name: snapshot.map == MAPS[name], snapshot.x, snapshot.y)
    return checks


def _gen2(need, snapshot, cards):
    checks = [snapshot.event(flag) for flag in need.get('flags', ())]
    checks += [not snapshot.event(flag) for flag in need.get('clear', ())]
    if 'hall_of_fame' in need:
        checks.append(snapshot.hall_of_fame_count >= need['hall_of_fame'])
    if 'pokegear' in need:
        if cards is None:
            return None
        checks.append(cards & need['pokegear'] == need['pokegear'])
    if 'at' in need or 'off' in need:
        checks += places(need, lambda name: snapshot.map == snapshot.data.map_ids[name], snapshot.x, snapshot.y)
    return checks


def met(generation, need, snapshot, cards=None):
    """Whether ``snapshot`` meets one story row's done_when, or None when the row has none or the read
    cannot say."""
    if not need or snapshot is None or not getattr(snapshot, 'valid', True):
        return None
    try:
        checks = _gen1(need, snapshot) if generation == 1 else _gen2(need, snapshot, cards)
        if checks is None:
            return None
        if 'badges' in need:
            checks.append(snapshot.badges & need['badges'] == need['badges'])
        if 'party' in need:
            checks.append(bool(snapshot.party) == need['party'])
        checks += [any(move in getattr(mon, 'moves', ()) for mon in snapshot.party) for move in need.get('moves', ())]
    # A RuntimeError is Gen I game data that is not prepared, as in a test with no data folder.
    except (KeyError, AttributeError, IndexError, ValueError, TypeError, RuntimeError):
        return None
    return all(checks)


def objective(generation, game, key, snapshot, cards=None):
    """The index of the first row of story key ``key`` whose done_when ``snapshot`` does not meet, or None
    when ``key`` is no story key, every row is met, or a row before the open one cannot be read."""
    try:
        rows = story.rows(generation, story_game(generation, game), key)
    except KeyError:
        return None
    for index, entry in enumerate(rows):
        done = met(generation, entry.get('done_when'), snapshot, cards)
        if done is None:
            return None
        if not done:
            return index
    return None


class SpanTrace:
    """The ordered span records of one run, in the order the spans opened."""

    def __init__(self, generation, game, start):
        self.generation, self.game, self.start = generation, game, start
        self.spans = []
        self._needs = {}  # Each open record's objective row's done_when, by the record's id.

    def open(self, line, key, frame, snapshot, cards=None):
        """A record for a span of row ``line`` under goal ``key`` that opens at ``frame``, read against the
        snapshot before its first step."""
        goal = objective(self.generation, self.game, key, snapshot, cards)
        record = {'row': line, 'key': key, 'start': frame - self.start, 'end': frame - self.start, 'frames': 0,
                  'events': [], 'progressed': False, 'closed': None, 'objective': goal, 'done': None}
        if goal is not None:
            self._needs[id(record)] = \
                story.rows(self.generation, story_game(self.generation, self.game), key)[goal].get('done_when')
        self.spans.append(record)
        return record

    def step(self, record, frame, spent, found, current, cards=None):
        """Add one step to ``record``: its frames, its goal events, and whether the read after it shows the
        record's objective done."""
        at = frame - self.start
        record['end'] = at
        record['frames'] += spent
        record['events'] += [[at, str(getattr(event, 'kind', event))] for event in found]
        record['progressed'] = record['progressed'] or bool(found)
        need = self._needs.get(id(record))
        if need is not None and met(self.generation, need, current, cards):
            record['done'] = at
            del self._needs[id(record)]

    def close(self, record, how):
        record['closed'] = how
        self._needs.pop(id(record), None)


def found(span):
    """Whether a span is found on its own: it has a goal event, or it showed its own objective done."""
    return span['progressed'] or span['done'] is not None


def bounded(spans):
    """Wasted frames under the bounded join, the indexes of the dry spans it credits, and how many spans
    with no goal event showed their own objective done, which the gate counts as found.

    A closed span that is not found is credited only when it is the single closed dry span of its objective
    since that objective was last shown done, the next span of its row shows the same objective done, and
    no span of another row outside the supply stops has a goal event after the dry span ends and before the
    objective shows done. A battle that pauses the return and earns experience is such an event."""
    credited = []
    for index, dry in enumerate(spans):
        if dry['closed'] in UNJUDGED or found(dry) or dry['objective'] is None:
            continue
        back = next((later for later in spans[index + 1:] if later['row'] == dry['row']), None)
        if back is None or back['objective'] != dry['objective'] or back['done'] is None:
            continue
        same = [span for span in spans if span['row'] == dry['row'] and span['objective'] == dry['objective']
                and span['start'] < back['start']]
        since = max((span['done'] for span in same if span['done'] is not None), default=-1)
        tries = [span for span in same if span['start'] > since and span['closed'] not in UNJUDGED
                 and not found(span)]
        if len(tries) != 1:
            continue
        if any(dry['end'] < frame <= back['done'] for span in spans
               if span['row'] != dry['row'] and span['key'] not in SUPPLY for frame, _ in span['events']):
            continue
        credited.append(index)
    wasted = sum(span['frames'] for index, span in enumerate(spans)
                 if span['closed'] not in UNJUDGED and not found(span) and index not in credited)
    shown = sum(1 for span in spans if span['closed'] not in UNJUDGED and not span['progressed']
                and span['done'] is not None)
    return wasted, credited, shown


def unresolved(spans):
    """The frames of the span open at the end and the span in the pause slot, which neither rule judges."""
    return sum(span['frames'] for span in spans if span['closed'] in UNJUDGED)
