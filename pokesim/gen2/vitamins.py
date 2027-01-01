"""Who gets the vitamins in the bag: the Pokémon that trains toward level 100, once a turn."""
from ..pcvalue import keeper

# The stat experience each one raises, in the order of ``Mon.stat_exp``.
STATS = {'HP_UP': 0, 'PROTEIN': 1, 'IRON': 2, 'CARBOS': 3, 'CALCIUM': 4}
# The cartridge refuses one from here on (pret VitaminEffect). Each adds 2,560, so the last can end past it.
LIMIT = 25600


def following(snapshot, mon):
    """The name of the next vitamin in the bag that ``mon`` can still take, or None."""
    bag, items = dict(snapshot.items), snapshot.data.items
    return next((name for name, stat in STATS.items() if bag.get(items[name]) and mon.stat_exp[stat] < LIMIT), None)


def offer(policy, snapshot):
    """The visit to the bag that gives the trainee its vitamins, or None. Only the one of its species that stays
    (pcvalue.keeper) gets any."""
    from .menus import Vitamins
    from .training import identity, trainee_index
    project = policy.collection.get('training')
    # The project stays open while other work goes first.
    if (not project or not project.get('postgame') or project.get('fed')
            or policy.goal is None or policy.goal.key != 'collection_train'):
        return None
    slot = trainee_index(policy, snapshot)
    if slot is None:
        return None
    project['fed'], mon = True, snapshot.party[slot]
    if mon.level >= 100 or following(snapshot, mon) is None:
        return None
    rated = policy.pc_rated(snapshot)
    best = keeper([row for row in rated if row.entry.dex == mon.species]).entry
    return Vitamins(slot) if not rated.unrated and best.slot is None and identity(best.record) == identity(mon) else None
