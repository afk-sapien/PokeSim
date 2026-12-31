"""Kurt in Azalea Town, who makes a Level Ball out of a Red Apricorn in a day. One visit brings him the fruit from
Route 37, and a later one takes the ball and orders the next."""
from pokecore.gen2.state import read_items

from ..planning.sights import Stop
from .explore import POCKET
from .ledger import POCKET_SLOTS
from .menus import choose
from .tower import picked_trees

FRUIT, BALL = 'RED_APRICORN', 'LEVEL_BALL'
ORDERED = 'EVENT_GAVE_KURT_RED_APRICORN'
TREE, KURT = Stop('ROUTE_37', 'Route37FruitTree1'), Stop('KURTS_HOUSE', 'Kurt1')
# Gold and Silver take no fruit right after a ball until the house was left, which clears this event.
YARD, SOLD = Stop('AZALEA_TOWN', (9, 6)), 'EVENT_TEMPORARY_UNTIL_MAP_RELOAD_2'
STOPS = (TREE, KURT, YARD, KURT)
# The bit of the tree on Route 37 in tower.picked_trees.
NUMBER = 16
# With this many balls in the bag and the PC no more are ordered.
ENOUGH = 5


def finished(snapshot, mem):
    """Whether the ball ordered is done. He works on it until the game's date changes."""
    return snapshot.event(ORDERED) and not mem.byte('wDailyFlags1') & 1


def _wants_order(data, snapshot, mem, held):
    """Whether he may start on a ball once ``held`` are there. The GS Ball of Crystal goes first, since he works on
    one thing at a time."""
    if (mem.byte('wDailyFlags1') & 1 or held >= ENOUGH or not snapshot.event('EVENT_KURT_GAVE_YOU_LURE_BALL')
            or data.game == 'crystal' and (snapshot.event('EVENT_CAN_GIVE_GS_BALL_TO_KURT')
                                           or data.items['GS_BALL'] in dict(snapshot.items))):
        return False
    bag = snapshot.pockets['items']
    # One place stays free with the fruit in the bag.
    return data.items[FRUIT] in dict(bag) or len(bag) <= POCKET - 2 and not picked_trees(mem) >> NUMBER & 1


def stop(data, snapshot, mem):
    """Where a visit goes next, or None when there is nothing to do."""
    if data.game == 'crystal' and snapshot.event('EVENT_FOREST_IS_RESTLESS'):
        return None
    balls, done = dict(snapshot.pockets['balls']), finished(snapshot, mem)
    if done and data.items[BALL] not in balls and len(balls) >= POCKET_SLOTS['balls']:
        return None
    held = balls.get(data.items[BALL], 0) + dict(read_items(mem.memory, data.game)['pc']).get(data.items[BALL], 0) + done
    order = _wants_order(data, snapshot, mem, held)
    if order and data.items[FRUIT] not in dict(snapshot.pockets['items']):
        return TREE
    if done:
        return KURT
    return (YARD if snapshot.event(SOLD) else KURT) if order else None


def pick(tiles):
    """The press in the list of Apricorns, or None without one."""
    return choose(tiles, 'RED APRICORN')
