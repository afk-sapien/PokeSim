"""Which party member stays out of the PC for the field moves it covers.

Every errand that sends a party member away must rank the party with this one rule. Putting away the only one
for an owned HM makes the policy fetch a partner straight back (story.partner_goal), and the two take turns
forever.
"""
from ..planning.ledger import FIELD_MOVES

# The HM moves the policy fetches a party member for: Surf, Whirlpool and Waterfall.
FETCHED = {57: 'EVENT_GOT_HM03_SURF', 250: 'EVENT_GOT_HM06_WHIRLPOOL', 127: 'EVENT_GOT_HM07_WATERFALL'}


def fetched(snapshot):
    """The FETCHED moves whose HM the player owns."""
    return frozenset(move for move, event in FETCHED.items() if snapshot.event(event))


def field_keep(data, party, mon, owned):
    """How strongly ``mon`` stays in ``party`` for its field moves, lowest first, as (fetched, sole).

    ``fetched`` is whether only ``mon`` knows or can learn a move in ``owned``. ``sole`` counts the field moves
    only it knows.
    """
    if mon.egg:
        return False, 0
    others = [row for row in party if row is not mon and not row.egg]

    def covers(row, move):
        return move in row.moves or move in data.species[row.species]['machines']

    known = {move for row in others for move in row.moves}
    return (any(covers(mon, move) and not any(covers(row, move) for row in others) for move in owned),
            len(FIELD_MOVES.intersection(mon.moves) - known))
