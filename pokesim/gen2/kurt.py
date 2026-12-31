"""Kurt in Azalea Town, who makes a Level Ball out of a Red Apricorn in a day. A visit takes the ball he finished, picks
the next fruit on Route 37 and brings it to him."""
from pokecore.gen2.state import kurt_works, read_items

from ..planning.sights import Stop
from .explore import POCKET
from .ledger import POCKET_SLOTS
from .tower import picked_trees

ORDERED = 'EVENT_GAVE_KURT_RED_APRICORN'
TREE, KURT = Stop('ROUTE_37', 'Route37FruitTree1'), Stop('KURTS_HOUSE', 'Kurt1')
# As many talks as one visit has at most. ``stop`` says where the next one is.
STOPS = (KURT, TREE, KURT)
# The bit of the tree on Route 37 in tower.picked_trees.
NUMBER = 16
# With this many balls in the bag and the PC no more are ordered.
ENOUGH = 5


def stop(data, snapshot, mem):
    """Where a visit goes next, or None when there is nothing to do. He works on one thing at a time until the game's
    date changes, and the GS Ball of Crystal goes before a new order."""
    bag, balls, ball = snapshot.pockets['items'], dict(snapshot.pockets['balls']), data.items['LEVEL_BALL']
    crystal = data.game == 'crystal'
    if kurt_works(mem.memory, data.game) or crystal and snapshot.event('EVENT_FOREST_IS_RESTLESS'):
        return None
    if snapshot.event(ORDERED):
        return KURT if ball in balls or len(balls) < POCKET_SLOTS['balls'] else None
    if (balls.get(ball, 0) + dict(read_items(mem.memory, data.game)['pc']).get(ball, 0) >= ENOUGH
            or not snapshot.event('EVENT_KURT_GAVE_YOU_LURE_BALL')
            or crystal and (snapshot.event('EVENT_CAN_GIVE_GS_BALL_TO_KURT') or data.items['GS_BALL'] in dict(snapshot.items))):
        return None
    if data.items['RED_APRICORN'] in dict(bag):
        return KURT
    # One place stays free with the fruit in the bag.
    return TREE if len(bag) <= POCKET - 2 and not picked_trees(mem) >> NUMBER & 1 else None
