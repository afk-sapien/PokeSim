"""What a game that made no trade for a game day gives a linked adventure when its PC lets nothing go.

Its oldest plain arrival travels on first. Without one it catches a common Pokémon and holds the copy it leaves over.
The coordinator never sends a Pokémon to an adventure it was in before (Registry.completed_trade_visits), so none
goes back and forth.
"""
from .. import pcvalue
from .preferences import FRIEND

# A game day in the frames of the game's own clock.
DAY = 24 * 216000
# How long a caught present waits for a game that can take it, so it does not block the last place for good.
HELD = 2 * DAY


def watched(saved, preferences, clock):
    """The record of the last trade as {'newest', 'since', 'tried', 'copy'}: the newest arrival, when it was first
    seen, when a present was last hunted and the one held, as its game names it. An arrival ends what was held."""
    newest = max(((row['place'], key) for key, row in preferences.items() if (row or {}).get('state') == FRIEND
                  and 'place' in row), default=(0, None))[1]
    if saved and saved['newest'] == newest:
        return saved
    return {'newest': newest, 'since': clock, 'tried': (saved or {}).get('tried'), 'copy': None}


def due(saved, clock, days=1):
    return bool(saved) and clock - saved['since'] >= days * DAY


def travels(row):
    """Whether an arrival stays only as one. The PC would keep any other for its own worth."""
    entry = row.entry
    return (row.reason == pcvalue.FROM_FRIEND and entry.slot is not None and entry.origin != 'legendary'
            and not (entry.egg or entry.locked or entry.role or entry.requested or entry.stock or pcvalue.prize(entry)))


def offered(rated, saved, clock, holds, gives=pcvalue.gives):
    """{(box, position) counted from 1: its place, the first to give first} of the presents. Empty while a trade may
    have anything else, which ``gives`` says of a row. ``holds`` says whether a record is the held copy ``saved`` names."""
    if not due(saved, clock) or any(row.entry.slot is not None and gives(row) for row in rated):
        return {}
    rows = sorted(filter(travels, rated), key=lambda row: row.entry.friend)
    held = [row for row in rated if saved['copy'] and row.entry.slot is not None and not pcvalue.prize(row.entry)
            and not row.entry.locked and not row.entry.requested and holds(row.entry.record)]
    return {(row.entry.slot[0] + 1, row.entry.slot[1] + 1): place for place, row in enumerate([*rows, *held[:1]], 1)}


def left_over(rated, dex, active_box=None):
    """The copy of ``dex`` a catch leaves to give (pcvalue.trade_hold), or None. The best and the rarest one stay."""
    record = pcvalue.trade_hold(rated, dex, active_box)
    kept = any(row.entry.record is record and row.reason in pcvalue.BETTER for row in rated)
    return None if kept else record


def wanted(rated, saved, clock, gives=pcvalue.gives):
    """Whether to catch a present now: none is held, no arrival can travel or none did for a second day, and the last
    hunt was a game day ago."""
    return (due(saved, clock) and not saved['copy'] and (saved['tried'] is None or clock - saved['tried'] >= DAY)
            and not any(row.entry.slot is not None and gives(row) for row in rated)
            and (due(saved, clock, 2) or not any(map(travels, rated))))
