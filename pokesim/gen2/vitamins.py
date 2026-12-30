"""Who gets the vitamins in the bag: the Pokémon that trains toward level 100, once a turn."""
from dataclasses import replace

from ..pcvalue import leader, trained_floors

# The stat experience each one raises, in the order of ``Mon.stat_exp``.
STATS = {'HP_UP': 0, 'PROTEIN': 1, 'IRON': 2, 'CARBOS': 3, 'CALCIUM': 4}
# The cartridge refuses one from here on (pret VitaminEffect). Each adds 2,560, so the last can end past it.
LIMIT = 25600


def following(snapshot, mon):
    """The name of the next vitamin in the bag that ``mon`` can still take, or None."""
    bag, items = dict(snapshot.items), snapshot.data.items
    return next((name for name, stat in STATS.items() if bag.get(items[name]) and mon.stat_exp[stat] < LIMIT), None)


def offer(policy, snapshot):
    """The visit to the bag that gives the trainee its vitamins, or None. A full set makes a copy a trained one
    (pcvalue.trained), so only the best of its species gets any, and none if another would lose its place by it."""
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
    own = next(row for row in rated if row.entry.slot is None and row.entry.dex == mon.species
               and identity(row.entry.record) == identity(mon))
    rows = [row for row in rated if row.entry.group == own.entry.group and not row.entry.egg]
    if rated.unrated or leader(rows) is not own:
        return None
    entry, copies = own.entry, [row.entry for row in rows]
    fed = replace(entry, stat_exp=(65535,) * 5)
    after = trained_floors([fed if copy is entry else copy for copy in copies])
    return Vitamins(slot) if trained_floors(copies) - {entry} == after - {fed} else None
