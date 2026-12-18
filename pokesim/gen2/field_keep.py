"""Which party member stays out of the PC for the field moves it covers.

Every errand that sends a party member to the PC, or away in an in-game trade, ranks the party with this one
rule. A member it puts away for an owned Surf, Whirlpool or Waterfall that no one else knows or can learn
makes the policy's HM loop fetch a partner for that move straight back (policy/__init__.py, story.partner_goal),
and the errand that put it away then puts the partner away again.
"""
from ..planning.ledger import FIELD_MOVES

# The HMs the policy fetches a party member for when no member knows or can learn them, with their events.
FETCHED = {57: 'EVENT_GOT_HM03_SURF', 250: 'EVENT_GOT_HM06_WHIRLPOOL', 127: 'EVENT_GOT_HM07_WATERFALL'}


def fetched(snapshot):
    """The fetched HMs the player owns, which the policy keeps a party member for."""
    return frozenset(move for move, event in FETCHED.items() if snapshot.event(event))


def field_keep(data, party, mon, owned):
    """How strongly ``mon`` stays in ``party`` for its field moves, lowest first, as (fetched, sole).

    ``fetched`` is whether ``mon`` alone among the hatched members knows or can learn a move in ``owned``
    (from fetched), so putting it away sends the policy for a partner. ``sole`` counts the field moves only it
    knows. An egg uses no field move and covers none, so it is (False, 0).
    """
    if mon.egg:
        return False, 0
    others = [row for row in party if row is not mon and not row.egg]

    def covers(row, move):
        return move in row.moves or move in data.species[row.species]['machines']

    known = {move for row in others for move in row.moves}
    return (any(covers(mon, move) and not any(covers(row, move) for row in others) for move in owned),
            len(FIELD_MOVES.intersection(mon.moves) - known))
