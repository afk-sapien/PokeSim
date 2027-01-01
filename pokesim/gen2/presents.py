"""The presents of Gold, Silver and Crystal (trade/presents.py): which are offered, and the hunt for one.

The record is ``KEY`` in the collection. While the hunt runs it also names its 'species' and how many were held
'before', and the Pokédex hunt catches one as for a returned in-game trade (npc_trades.hunt_partners). 'own' is
the time of its finished turns, 'began' the clock at which the one under way started, and 'missed' the species of the
last hunt that brought none.
"""
from collections import Counter
from itertools import islice

from pokecore.timecapsule import compatible

from ..trade import presents
from .facts import facts
from .release import PRESENT as KEY, full, holds, partner, room, shiny_full

# The stat experience from which automatic trades keep a Pokémon.
TRAINED = 20000
# The least chance of an encounter that makes a species a common one, in percent.
COMMON = 30
# The play frames a hunt may take in turns of its own, a game hour. Without a turn it ends after a game day.
HUNT = 216000
TIMES = 'morning', 'day', 'night'


def takes(row):
    """Whether a trade may have ``row`` when the PC gives it. It never takes a trained one (trading._kept)."""
    return sum(row.entry.stat_exp) < TRAINED


def offered(policy, rated):
    """trade/presents.offered for the rated PC."""
    saved = policy.collection.get(KEY)
    copy = saved and saved['copy'] and partner(*saved['copy'])
    return presents.offered(rated, saved, policy.clock, lambda mon: holds({copy}, mon), takes) if saved else {}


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


def _name(mon):
    return [[mon.trainer_id, list(mon.dvs)], mon.species]


def _search(policy, snapshot, saved):
    """The record ``saved`` of a running hunt, which ends with its catch, its time or a battle that left the foe."""
    from .collection import deferred, held_counts
    species = saved['species']
    if held_counts(policy, snapshot)[species] > saved['before']:
        spare = presents.left_over(policy.pc_rated(snapshot), species, snapshot.active_box)
        policy.present_caught = species if spare else None
        return {**saved, 'species': None, 'copy': spare and _name(spare)}
    turn = (policy.collection.get('target') or {}).get('species') == species
    own, began = saved.get('own', 0), saved.get('began')
    if began is not None:
        own += policy.clock - began
    if own >= HUNT or policy.clock - saved['tried'] >= presents.DAY or deferred(policy, snapshot, species):
        return {**saved, 'species': None, 'missed': species}
    return saved if turn == (began is not None) else {**saved, 'own': own, 'began': policy.clock if turn else None}


def _wait(policy, snapshot, saved):
    """The record ``saved`` while no hunt runs. A hunt starts when a catch leaves the PC its place for a swap."""
    from .collection import held_counts
    if saved['copy']:
        return presents.holding(saved, policy.clock, snapshot, lambda: policy.pc_rated(snapshot), room(policy, snapshot))
    if presents.due(saved, policy.clock):
        saved = presents.kept_back(policy.pc_rated(snapshot), saved, policy.clock, room(policy, snapshot), _name, takes,
                                   {species for species, count in policy.demand.items() if count})
    if (saved['copy'] or not presents.due(saved, policy.clock) or not snapshot.can_catch or shiny_full(policy, snapshot)
            or not presents.wanted(policy.pc_rated(snapshot), saved, policy.clock, takes)):
        return saved
    species = common(policy, snapshot)
    return {**saved, 'tried': policy.clock, 'species': species, 'own': 0, 'began': None,
            'before': held_counts(policy, snapshot)[species]}


def closed(policy, snapshot, species):
    """Whether the PC has no place for a hunt of ``species`` (release.full)."""
    if species == hunted(policy):
        return shiny_full(policy, snapshot)
    return full(policy, snapshot, species not in snapshot.owned)


def common(policy, snapshot):
    """The held species met most often in the grass of the nearest map that has a common one, or None. One that every
    linked game can get goes first, and the one the last hunt missed goes last. A species the battle would leave is
    none. None while the wild has a missing entry, which goes before it."""
    from .collection import deferred, held_counts
    from .postgame import huntable, reachable
    found, held = huntable(policy, snapshot), held_counts(policy, snapshot)
    if found.keys() - set(snapshot.owned):
        return None
    asked = {*policy.returned, *policy.partners, *(species for species, count in policy.demand.items() if count)}
    choices, missed = [], (policy.collection.get(KEY) or {}).get('missed')

    def caught(species, rows):
        return not deferred(policy, snapshot, species) and not any(
            policy.leaves_wild(snapshot, species, level) for level in {row['level'] for row in rows})
    for species in {species for species in found if held[species]} - asked:
        rows = [row for row in found[species] if row['method'] == 'grass' and row['time'] in TIMES]
        for (mid, least), fits in common_places(policy.data, rows).items():
            route = policy.nav.walk(snapshot, mid)
            if route is not None:
                choices.append((species == missed, not fits, len(route), -least, species, mid,
                                [row for row in rows if row['map'] == mid]))
    ranked = ((species, rows) for *_, species, _, rows in sorted(choices, key=lambda row: row[:6]) if caught(species, rows))
    return next((species for species, rows in islice(ranked, 6) if reachable(policy, snapshot, rows)), None)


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
