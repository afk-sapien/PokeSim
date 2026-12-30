"""A turn off the beaten track in Gold, Silver and Crystal: trainers never beaten and berry trees that are ripe."""
from pokecore.gen2.scripts import command

from ..planning.monitor import Backoff
from ..planning.rotation import TURN
from .facts import facts
from .item_sources import limited
from .ledger import STACK
from .standdown import STAND_DOWN, explore_key as key, stand_down, standing_down
from .tower import picked_trees

# One given up waits about a game day, while the other trainers and trees have their turns.
WAIT = Backoff(5 * STAND_DOWN)
# Kinds of item the Items pocket holds, and how many a berry leaves free for the bot's other work.
POCKET, SPARE = 20, 4
# The nearest maps whose people are asked for a way.
MAPS = 6
# The ferry sails only on some days.
FERRY = 'FAST_SHIP'


def _people(data, memory):
    """(map name, script, hidden event, beaten event or None, tree number or None, its berry or None) of each trainer
    and berry tree."""
    names = {number: name for name, number in data.events.items()}
    gives, berries = data.symbols['FruitTreeItems']
    found = []
    for entry in data.maps.values():
        for person in entry['objects']:
            trainer, tree = person['kind'] == 'OBJECTTYPE_TRAINER', 'FruitTree' in person['script']
            if entry['constant'].startswith(FERRY) or not (trainer or tree) or person['script'] not in data.symbols:
                continue
            bank, address = data.symbols[person['script']]
            first, second = memory[bank, address:address + 2]
            if trainer and (beaten := names.get(first | second << 8)):
                found.append((entry['constant'], person['script'], person['event'], beaten, None, None))
            elif tree and first == command(data.game, 'fruittree'):    # The number of the tree follows it.
                berry, = memory[gives, berries + second - 1:berries + second]
                found.append((entry['constant'], person['script'], person['event'], None, second - 1, berry))
    return tuple(found)


def roomy(snapshot):
    """Whether the Items pocket has places to spare for a berry or a gift."""
    return len(snapshot.pockets['items']) <= POCKET - SPARE


def open_people(policy, snapshot, mem):
    """{map name: [(script, label)]} of the trainers left to beat and the trees with a berry today."""
    data = policy.data
    people = facts(policy).answer('people to meet', (), lambda: _people(data, mem.memory))
    # One more of a kind in the bag takes no new place.
    room, more = roomy(snapshot), {item for item, count in snapshot.pockets['items'] if count < STACK}
    picked = picked_trees(mem)
    found = {}
    for place, script, hidden, beaten, tree, berry in people:
        if (hidden in data.events and snapshot.event(hidden) or standing_down(policy, key(script), WAIT)
                or (snapshot.event(beaten) if beaten else not (room or berry in more) or picked >> tree & 1)):
            continue
        found.setdefault(place, []).append((script, 'Battle a trainer never beaten' if beaten else 'Pick a berry'))
    return found


def journey(policy, snapshot, mem, Goal):
    """The walk to one trainer or tree, the same until it is done, or None."""
    found, state = open_people(policy, snapshot, mem), policy.collection
    running = state.get('explore')
    if running:
        label = dict(found.get(running[0], ())).get(running[1])
        if label is None:
            state['explore'] = running = None
        elif limited(policy, key(running[1]), TURN):
            stand_down(policy, key(running[1]))
            state['explore'] = running = None
        else:
            return _goal(policy, snapshot, *running, label)
    ids = policy.data.map_ids
    near = sorted((len(path), name) for name in found if (path := policy.nav.walk(snapshot, ids[name])) is not None)
    for _, name in near[:MAPS]:
        for script, label in found[name]:
            goal = _goal(policy, snapshot, name, script, label)
            if policy.reachable_path(snapshot, ids[name], (goal.x, goal.y)) is not None:
                state['explore'] = [name, script]
                return goal
    return None


def _goal(policy, snapshot, name, script, label):
    return policy.person(snapshot, 'collection_explore', label, name, script)
