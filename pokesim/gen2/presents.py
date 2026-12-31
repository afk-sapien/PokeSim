"""The presents of Gold, Silver and Crystal (trade/presents.py): which are offered, and the hunt for one.

The record is ``KEY`` in the collection. While the hunt runs it also names its 'species' and how many were held
'before', and the Pokédex hunt catches one as for a returned in-game trade (npc_trades.hunt_partners).
"""
from pokecore.timecapsule import compatible

from ..trade import presents
from .facts import facts
from .release import PRESENT as KEY, full, holds, partner, shiny_full

# The least chance of an encounter that makes a species a common one, in percent.
COMMON = 30
# The play frames a hunt may take, a game hour.
HUNT = 216000


def offered(policy, rated):
    """trade/presents.offered for the rated PC."""
    saved = policy.collection.get(KEY)
    copy = saved and saved['copy'] and partner(*saved['copy'])
    return presents.offered(rated, saved, policy.clock, lambda mon: holds({copy}, mon)) if saved else {}


def hunted(policy):
    """The species a present is hunted of now, or None."""
    return (policy.collection.get(KEY) or {}).get('species')


def hunt(policy, snapshot):
    """Keep the record and return the species to catch a present of, as a set. Without a linked adventure there is none."""
    if not getattr(policy, 'peers', 0) or not hasattr(policy, 'pc_rated'):
        return frozenset()
    if snapshot.in_battle:
        return frozenset(filter(None, [hunted(policy)]))
    from .collection import held_counts
    state, clock = policy.collection, policy.clock
    arrivals = facts(policy).answer('newest arrival', (snapshot.party, snapshot.stored), policy.trade_preferences)
    saved = presents.watched(state.get(KEY), arrivals, clock)
    species, tried = saved.get('species'), saved['tried']
    if species is not None and held_counts(policy, snapshot)[species] > saved['before']:
        spare = presents.left_over(policy.pc_rated(snapshot), species, snapshot.active_box)
        saved = {**saved, 'species': None,
                 'copy': None if spare is None else [[spare.trainer_id, list(spare.dvs)], spare.species]}
        policy.present_caught = species if spare else None
    elif species is not None and clock - tried >= HUNT:
        saved = {**saved, 'species': None}
    elif saved['copy'] and clock - tried >= presents.HELD:
        saved = {**saved, 'copy': None}
    elif species is None and presents.due(saved, clock) and _room(policy, snapshot):
        if presents.wanted(policy.pc_rated(snapshot), saved, clock):
            species = common(policy, snapshot)
            saved = {**saved, 'tried': clock, 'species': species,
                     'before': held_counts(policy, snapshot)[species] if species else 0}
    if saved != state.get(KEY):
        state[KEY] = saved
    return frozenset(filter(None, [saved.get('species')]))


def _room(policy, snapshot):
    """Whether a catch leaves the PC its place for a swap, or wins it back."""
    return bool(snapshot.can_catch) and not shiny_full(policy, snapshot)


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
    if any(species not in snapshot.owned for species in found):
        return None
    chances = {}
    for species, rows in found.items():
        for row in rows:
            if row['method'] == 'grass' and row['time'] != 'rare trees' and held[species]:
                spot = chances.setdefault((row['map'], species, crosses(policy.data, row)), {})
                spot[row['time']] = spot.get(row['time'], 0) + row['chance']
    choices = []
    for (mid, species, fits), times in chances.items():
        always = len(times) == 3 and min(times.values()) >= COMMON
        asked = species in policy.returned or species in policy.partners or policy.demand.get(species)
        route = policy.nav.walk(snapshot, mid) if always and not asked else None
        if route is not None:
            choices.append((not fits, len(route), -min(times.values()), species, mid))
    for *_, species, mid in sorted(choices)[:6]:
        if reachable(policy, snapshot, [row for row in found[species] if row['map'] == mid and row['method'] == 'grass']):
            return species
    return None


def crosses(data, row):
    """Whether the wild Pokémon of an encounter ``row`` can go through the Time Capsule. It knows the newest four moves
    of its level."""
    known = [move for level, move in data.species[row['species']]['learnset'] if level <= row['level']]
    return compatible(row['species'], known[-4:])
