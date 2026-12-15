"""The legend trips the collection takes, followed from their first step to their end or a set-aside, each of
which writes one log line.

A trip's price is its setup, its walk and its battle (collection.LEGEND_FRAMES). The line says what a trip took,
so the price can be checked against it in every area: its kind, how it ended, its frames from the first step,
the maps its walk was priced at and the frames until it first stood on its goal's map. The share of static
trips that end missed counts the attempts a trip takes.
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
# A roaming search moves the beast as well as hunting it, and both steps are one trip.
SAME_TRIP = {'collection_roam_shift': 'collection_roam_hunt'}


def copies(snapshot, species):
    """Copies of ``species`` in the party and the boxes, eggs left out."""
    mons = tuple(getattr(snapshot, 'party', ())) + tuple(getattr(snapshot, 'stored', ()))
    return sum(1 for mon in mons if mon.species in species and not mon.egg)


def fought(snapshot, species):
    """Whether the legend ``species`` waits for, one that stays at its spot, has been fought."""
    from .returns import STATICS
    event = getattr(snapshot, 'event', None)
    return len(species) == 1 and species[0] in STATICS and event is not None and event(STATICS[species[0]][1][0])


def refused(policy, species):
    """Species of ``species`` whose walking return the battle refused: declined this battle, or no longer a return
    (store_observe moves a declined claim out of policy.returned)."""
    declined, returns = set(getattr(policy, 'declined', ())), set(getattr(policy, 'returned', ()))
    return {dex for dex in species if dex in declined or dex not in returns}


def follow(policy, snapshot, goal):
    """Follow the legend trip ``goal`` is a step of, and return ``goal``.

    A trip starts when its goal, or a setup step that prepares it (Goal.trip), is the collection's goal. It ends
    at the first goal that is neither, which writes its line (ended).
    """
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
    """Write the line for ``trip``, which just ended, and return it.

    It ended caught when a copy of its species joined the party or the boxes, refused when the battle declined a
    walking return (its claim closes until the next milestone), missed when a legend that waits at its spot was
    fought and not caught (knocked out or fled from, so it is met again after a wait, legendary.Recovery), given up
    when a roaming beasts' search ran out of time (quests.roamers), and set aside otherwise: other work took the
    collection's goal before the trip ended. A set-aside is not an end of the trip, so a trip set aside and taken up
    again writes one line per stretch, and a roaming search can write several.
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
