"""Gen II Day Care rules. ``data`` must be hashable, because the cached helpers key on it."""
from collections import Counter
from functools import lru_cache

from ..formulas import day_care_fee
from .ram import calculated_stats

DITTO = 132
TYROGUE = 236


def offspring(data, first, second):
    """Species the pair can produce as an egg, or an empty set when they cannot breed.

    Parents whose Defense and Special DVs look related produce nothing. A Nidoran♀ line
    can produce either Nidoran.
    """
    if first.egg or second.egg or first.species == second.species == DITTO:
        return set()
    groups = [set(data.species[mon.species]['egg_groups']) for mon in (first, second)]
    if any('NONE' in group for group in groups):
        return set()
    if first.dvs[2] == second.dvs[2] and first.dvs[4] % 8 == second.dvs[4] % 8:
        return set()
    if first.species == DITTO or second.species == DITTO:
        mother = second if first.species == DITTO else first
    elif groups[0] & groups[1] and {first.gender, second.gender} == {'Male', 'Female'}:
        mother = first if first.gender == 'Female' else second
    else:
        return set()
    previous = _pre_evolutions(data)
    species = mother.species
    for _ in range(2):
        species = previous.get(species, species)
    return {29, 32} if species == 29 else {species}


def retrieval_cost(data, snapshot):
    total = 0
    for mon in getattr(snapshot, 'daycare', ()):
        if mon:
            total += day_care_fee(mon.level, mon.experience, data.species[mon.species]['growth'])
    return total


def branch_parents(data, snapshot, baby, branches):
    """Whether the player holds enough of ``baby`` to evolve into every species in ``branches``.

    Tyrogue's branch depends on Attack against Defense at the level it would evolve.
    """
    available = [mon for mon in snapshot.party + snapshot.stored if mon.species == baby]
    if baby != TYROGUE:
        return len(available) >= len(branches)
    possible = set()
    for mon in available:
        stats = calculated_stats(data.species[baby]['stats'], max(20, mon.level + 1), mon.dvs, mon.stat_exp)
        possible.add(107 if stats[1] < stats[2] else 106 if stats[1] > stats[2] else 237)
    return branches <= possible


def ancestors(data, species):
    """``species`` and every species that evolves into it, directly or not."""
    family = {species}
    while True:
        parents = {sid for sid, row in data.species.items()
                   if any(evo['species'] in family for evo in row['evolutions'])}
        if parents <= family:
            return frozenset(family)
        family.update(parents)


def level_credit(data, species):
    """The species a level-up of ``species`` counts toward: itself, or its whole line when it is final."""
    return {species} if data.species[species]['evolutions'] else ancestors(data, species)


def _pre_evolutions(data):
    """Each species' pre-evolution, the first in species order. Cached per species table."""
    cached = getattr(data, '_pre_evolutions', None)
    if cached is not None and cached[0] is data.species:
        return cached[1]
    previous = {}
    for sid, row in data.species.items():
        for evo in row['evolutions']:
            previous.setdefault(evo['species'], sid)
    try:
        data._pre_evolutions = (data.species, previous)
    except AttributeError:
        pass
    return previous


@lru_cache(maxsize=8)
def families(data):
    """Every species mapped to its whole evolution family, babies included."""
    parents = {evo['species']: sid for sid, row in data.species.items() for evo in row['evolutions']}
    result = {}
    for species in data.species:
        root = species
        while root in parents:
            root = parents[root]
        result.setdefault(root, set()).add(species)
    return {species: frozenset(members) for members in result.values() for species in members}


@lru_cache(maxsize=8)
def single_source(data):
    """Families that can breed but are never wild on this cartridge, keyed by member.

    Gifts such as Bill's Eevee appear once per save, so the Day Care is the only source of
    another copy. ``data.encounters`` rows name each wild ``species``.
    """
    wild = {row['species'] for row in data.encounters}
    return {species: family for species, family in families(data).items()
            if not family & wild and any('NONE' not in data.species[sid]['egg_groups'] for sid in family)}


def lines(data, baby):
    """``(species, path, methods)`` of each later stage of ``baby``. ``path`` includes both ends."""
    result, stack = [], [(baby, frozenset({baby}), frozenset())]
    while stack:
        species, path, methods = stack.pop()
        for evo in data.species[species]['evolutions']:
            row = (evo['species'], path | {evo['species']}, methods | {evo['method']})
            result.append(row)
            stack.append(row)
    return result


def breeding_stock(data, species):
    """Species whose only held copy should stay home as a Day Care parent.

    ``species`` lists every held Pokémon that is not an egg.
    """
    held, single = Counter(species), single_source(data)
    keep = {DITTO} if held[DITTO] == 1 else set()
    for sid, count in held.items():
        if count == 1 and sid in single and sum(held[member] for member in single[sid]) == 1:
            keep.add(sid)
    return keep


def egg_lines(data, snapshot):
    """Every species in the family of an egg held in the party or the PC.

    An egg hatches only in the party, so a boxed one still counts as unhatched.
    """
    family = families(data)
    return frozenset(species for mon in snapshot.party + snapshot.stored if mon.egg
                     for species in family.get(mon.species, {mon.species}))


def free_slots(snapshot):
    """Empty PC box slots across ``snapshot.box_counts``, or 99 when the counts are unknown."""
    counts = getattr(snapshot, 'box_counts', None)
    return 99 if counts is None else sum(max(0, 20 - count) for count in counts)


def descendants_wanted(data, snapshot, demand, baby):
    """Whether demand for a later stage of a single source family needs another ``baby`` hatched.

    ``demand`` maps species to the copies wanted. Stone evolutions are left out because a
    cartridge has few of each stone.
    """
    if baby not in single_source(data):
        return False
    held = snapshot.party + snapshot.stored
    return any(demand.get(target) and 'item' not in methods
               and sum(mon.species in path for mon in held) <= demand[target]
               for target, path, methods in lines(data, baby))
