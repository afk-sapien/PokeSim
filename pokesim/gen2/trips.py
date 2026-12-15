"""The legend trips the collection takes, followed from their first step to their end for one log line each.

A trip's price is its setup, its walk and its battle (collection.LEGEND_FRAMES). The line says what a trip took,
so the price can be checked against it in every area: its kind, how it ended, its frames from the first step,
the maps its walk was priced at and the frames until it first stood on its goal's map.
"""
import logging

log = logging.getLogger(__name__)

# The trips by goal key, with their kind and the species they go for. Lugia and Ho-Oh wait at one spot, Suicune
# and Celebi appear by an event, and the roaming beasts are tracked over Johto.
TRIPS = {
    'legend_lugia': ('static', (249,)),
    'legend_ho_oh': ('static', (250,)),
    'legend_suicune': ('event', (245,)),
    'legend_celebi': ('event', (251,)),
    'collection_roam_hunt': ('roamer', (243, 244, 245)),
}


def copies(snapshot, species):
    """Copies of ``species`` in the party and the boxes, eggs left out."""
    mons = tuple(getattr(snapshot, 'party', ())) + tuple(getattr(snapshot, 'stored', ()))
    return sum(1 for mon in mons if mon.species in species and not mon.egg)


def follow(policy, snapshot, goal):
    """Follow the legend trip ``goal`` is a step of, and return ``goal``.

    A trip starts when its goal, or a setup step that prepares it (Goal.trip), is the collection's goal. It ends
    at the first goal that is neither, which writes its line (ended).
    """
    state = policy.collection
    trip = None if goal is None else getattr(goal, 'trip', None) or goal
    running = state.get('legend_trip')
    if running is not None and (trip is None or trip.key != running['key']):
        ended(policy, snapshot, state.pop('legend_trip'))
        running = None
    if trip is None or trip.key not in TRIPS:
        return goal
    if running is None:
        from .collection import MAP_FRAMES, Rungs
        kind, species = TRIPS[trip.key]
        running = state['legend_trip'] = {
            'key': trip.key, 'kind': kind, 'start': policy.clock, 'copies': copies(snapshot, species),
            'maps': round(Rungs(policy, snapshot).travel(goal) / MAP_FRAMES), 'walked': None}
    if running['walked'] is None and policy.data.map_ids.get(trip.map_name) == snapshot.map:
        running['walked'] = policy.clock - running['start']
    return goal


def ended(policy, snapshot, trip):
    """Write the line for ``trip``, which just ended, and return it.

    It ended caught when a copy of its species joined the party or the boxes, given up when a roaming beasts'
    search ran out of time (quests.roamers), and left otherwise: missed, fled or set aside for other work.
    """
    kind, species = TRIPS[trip['key']]
    if copies(snapshot, species) > trip['copies']:
        outcome = 'caught'
    elif kind == 'roamer' and policy.collection.get('roam_after', 0) > policy.decisions:
        outcome = 'given up'
    else:
        outcome = 'left'
    walked = 'no' if trip['walked'] is None else trip['walked']
    line = (f'A legend trip ended: {kind}, {outcome}, {policy.clock - trip["start"]} frames, '
            f'{trip["maps"]} priced maps, {walked} frames walked')
    log.info(line)
    return line
