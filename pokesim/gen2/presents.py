"""The presents of Gold, Silver and Crystal (trade/presents.py): which are offered, and the hunt for one.

The record is ``KEY`` in the collection. While the hunt runs it also names its 'species' and how many were held
'before', and the Pokédex hunt catches one as for a returned in-game trade (npc_trades.hunt_partners).
"""
from collections import Counter

from pokecore.timecapsule import compatible

from .. import pcvalue
from ..trade import presents
from .facts import facts
from .release import PRESENT as KEY, full, holds, partner, shiny_full

# The stat experience from which automatic trades keep a Pokémon.
TRAINED = 20000
# The least chance of an encounter that makes a species a common one, in percent.
COMMON = 30
# The play frames a hunt may take, a game hour.
HUNT = 216000
TIMES = 'morning', 'day', 'night'


def gives(row):
    """Whether a trade may have the PC's ``row``. It never takes a trained spare (trading._kept)."""
    return pcvalue.gives(row) and sum(row.entry.stat_exp) < TRAINED


def offered(policy, rated):
    """trade/presents.offered for the rated PC."""
    saved = policy.collection.get(KEY)
    copy = saved and saved['copy'] and partner(*saved['copy'])
    return presents.offered(rated, saved, policy.clock, lambda mon: holds({copy}, mon), gives) if saved else {}


def hunted(policy):
    """The species a present is hunted of now, or None."""
    return (policy.collection.get(KEY) or {}).get('species')


def hunt(policy, snapshot):
    """Keep the record and return the species to catch a present of, as a set. There is none before the Champion or
    without a linked adventure."""
    if not getattr(policy, 'peers', 0) or not getattr(snapshot, 'hall_of_fame_count', 0) or not hasattr(policy, 'pc_rated'):
        return frozenset()
    if not snapshot.in_battle:
        arrivals = facts(policy).answer('newest arrival', (snapshot.party, snapshot.stored), policy.trade_preferences)
        saved = presents.watched(policy.collection.get(KEY), arrivals, policy.clock)
        policy.collection[KEY] = (_search if saved.get('species') else _wait)(policy, snapshot, saved)
    species = hunted(policy)
    return frozenset({species} if species else ())


def _search(policy, snapshot, saved):
    """The record ``saved`` of a running hunt, which ends with its catch or its time."""
    from .collection import held_counts
    species = saved['species']
    if held_counts(policy, snapshot)[species] > saved['before']:
        spare = presents.left_over(policy.pc_rated(snapshot), species, snapshot.active_box)
        policy.present_caught = species if spare else None
        return {**saved, 'species': None, 'copy': spare and [[spare.trainer_id, list(spare.dvs)], spare.species]}
    return {**saved, 'species': None} if policy.clock - saved['tried'] >= HUNT else saved


def _wait(policy, snapshot, saved):
    """The record ``saved`` while no hunt runs. A hunt starts when a catch leaves the PC its place for a swap."""
    from .collection import held_counts
    if saved['copy']:
        return {**saved, 'copy': None} if policy.clock - saved['tried'] >= presents.HELD else saved
    if (not presents.due(saved, policy.clock) or not snapshot.can_catch or shiny_full(policy, snapshot)
            or not presents.wanted(policy.pc_rated(snapshot), saved, policy.clock, gives)):
        return saved
    species = common(policy, snapshot)
    return {**saved, 'tried': policy.clock, 'species': species, 'before': held_counts(policy, snapshot)[species]}


def closed(policy, snapshot, species):
    """Whether the PC has no place for a hunt of ``species`` (release.full)."""
    if species == hunted(policy):
        return shiny_full(policy, snapshot)
    return full(policy, snapshot, species not in snapshot.owned)


def common(policy, snapshot):
    """The held species met most often in the grass of the nearest map that has a common one, or None. One that every
    linked game can get goes first. None while the wild has a missing entry, which goes before it."""
    from .collection import held_counts
    from .postgame import huntable, reachable
    found, held = huntable(policy, snapshot), held_counts(policy, snapshot)
    if found.keys() - set(snapshot.owned):
        return None
    asked = {*policy.returned, *policy.partners, *(species for species, count in policy.demand.items() if count)}
    choices = []
    for species in {species for species in found if held[species]} - asked:
        rows = [row for row in found[species] if row['method'] == 'grass' and row['time'] in TIMES]
        for (mid, least), fits in common_places(policy.data, rows).items():
            route = policy.nav.walk(snapshot, mid)
            if route is not None:
                choices.append((not fits, len(route), -least, species, mid, [row for row in rows if row['map'] == mid]))
    return next((species for *_, species, _, rows in sorted(choices, key=lambda row: row[:5])[:6]
                 if reachable(policy, snapshot, rows)), None)


def common_places(data, rows):
    """{(map, its least chance at any time of day): whether all of them can go through the Time Capsule} of the maps
    where the species of ``rows`` is always a common one."""
    chances = Counter()
    for row in rows:
        chances[row['map'], row['time']] += row['chance']
    least = {mid: min(chances[mid, time] for time in TIMES) for mid in {row['map'] for row in rows}}
    return {(mid, chance): all(crosses(data, row) for row in rows if row['map'] == mid)
            for mid, chance in least.items() if chance >= COMMON}


def crosses(data, row):
    """Whether the wild Pokémon of an encounter ``row`` can go through the Time Capsule. It knows the newest four moves
    of its level."""
    known = [move for level, move in data.species[row['species']]['learnset'] if level <= row['level']]
    return compatible(row['species'], known[-4:])
