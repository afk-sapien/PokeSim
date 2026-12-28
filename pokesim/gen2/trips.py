"""One log line per legend trip, to check the trip prices (collection.LEGEND_FRAMES) against what trips took."""
import logging

log = logging.getLogger(__name__)

# {goal key: (kind, species)}.
TRIPS = {
    'legend_lugia': ('static', (249,)),
    'legend_ho_oh': ('static', (250,)),
    'legend_suicune': ('event', (245,)),
    'legend_celebi': ('event', (251,)),
    'collection_roam_hunt': ('roamer', (243, 244, 245)),
}
# A roaming search moves the beast as well as hunting it, and both steps are one trip.
SAME_TRIP = {'collection_roam_shift': 'collection_roam_hunt'}


def copies(snapshot, species):
    mons = tuple(getattr(snapshot, 'party', ())) + tuple(getattr(snapshot, 'stored', ()))
    return sum(1 for mon in mons if mon.species in species and not mon.egg)


def fought(snapshot, species):
    """Whether ``species`` is one legend that stays at its spot and has been fought."""
    from .returns import STATICS
    event = getattr(snapshot, 'event', None)
    return len(species) == 1 and species[0] in STATICS and event is not None and event(STATICS[species[0]][1][0])


def refused(policy, species):
    """The ``species`` whose walking return the battle refused. store_observe moves a declined one out of
    policy.returned."""
    declined, returns = set(getattr(policy, 'declined', ())), set(getattr(policy, 'returned', ()))
    return {dex for dex in species if dex in declined or dex not in returns}


def follow(policy, snapshot, goal):
    """Follow the legend trip ``goal`` is a step of, and return ``goal`` unchanged. A setup step (Goal.trip) counts
    as part of its trip."""
    state = policy.collection
    trip = None if goal is None else getattr(goal, 'trip', None) or goal
    key = None if trip is None else SAME_TRIP.get(trip.key, trip.key)
    running = state.get('legend_trip')
    if running is not None and key != running['key']:
        ended(policy, snapshot, state.pop('legend_trip'))
        running = None
    if key not in TRIPS:
        return goal
    if running is None:
        from .collection import MAP_FRAMES, Rungs
        kind, species = TRIPS[key]
        running = state['legend_trip'] = {
            'key': key, 'kind': kind, 'start': policy.clock, 'copies': copies(snapshot, species),
            'maps': round(Rungs(policy, snapshot).travel(goal) / MAP_FRAMES), 'walked': None,
            'fought': fought(snapshot, species), 'returning': sorted(set(species) - refused(policy, species))}
    if running['walked'] is None and policy.data.map_ids.get(trip.map_name) == snapshot.map:
        running['walked'] = policy.clock - running['start']
    return goal


def ended(policy, snapshot, trip):
    """Write the line for ``trip`` and return it.

    'set aside' means other work took the goal first. A trip taken up again after that writes one line per
    stretch.
    """
    kind, species = TRIPS[trip['key']]
    if copies(snapshot, species) > trip['copies']:
        outcome = 'caught'
    elif refused(policy, trip.get('returning', ())):
        outcome = 'refused'
    elif fought(snapshot, species) and not trip.get('fought', True):
        outcome = 'missed'
    elif kind == 'roamer' and policy.collection.get('roam_after', 0) > policy.decisions:
        outcome = 'given up'
    else:
        outcome = 'set aside'
    walked = 'no' if trip['walked'] is None else trip['walked']
    line = (f'A legend trip ended: {kind}, {outcome}, {policy.clock - trip["start"]} frames, '
            f'{trip["maps"]} priced maps, {walked} frames walked')
    log.info(line)
    return line
