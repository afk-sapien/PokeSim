"""A swarm: for the rest of the day a phone friend's call changes what lives at one place (item_sources.CALLERS).

It changes only the chances that the hunts are priced with. What is worth a hunt stays the same.
"""
from pokecore.gen2.state import read_swarms

from ..events import LOW
from . import postgame
from .item_sources import CALLERS


def follow(policy, memory):
    """Give the hunts the encounter rows of today, note a swarm that began and drop the hunts at one that ended. Called
    in the overworld alone, so a hunt is never dropped in its battle."""
    data, state = policy.data, policy.collection
    now, before = read_swarms(memory, data.game), tuple(state.get('swarms') or ())
    data.swarm(now)
    if now == before:
        return
    state['swarms'] = list(now)
    from .collection import plan_events
    plan_events(policy).extend(filter(None, (_told(data, key) for key in now if key not in before)))
    ended = {(row['map'], row['method']) for key in before if key not in now for row in data.swarms.get(key, ())}
    if _at(state.get('target'), ended):
        state['target'] = None
    if _at(postgame.searching(policy), ended):
        postgame.own(policy)
        postgame.finish(policy)


def swarming(policy, row):
    """Whether the species of the encounter row ``row`` swarms at its place today."""
    callers = (_caller(policy.data, key) for key in policy.collection.get('swarms') or ())
    return any((row['species'], row['map']) == (caller.swarm, policy.data.map_ids[caller.place]) for caller in callers if caller)


def _at(row, places):
    return bool(row) and (row['map'], row['method']) in places


def _caller(data, key):
    return next((row for row in CALLERS if row.swarm and data.game in row.games
                 and key == (row.fish or data.map_ids[row.place])), None)


def _told(data, key):
    """The journal row of the swarm ``key``. A notable one would be sent to the phone."""
    caller = _caller(data, key)
    if caller is None or all(row['species'] != caller.swarm for row in data.swarms.get(key, ())):
        return None
    word = 'on' if caller.place.startswith('ROUTE') else 'in'
    return {'type': 'swarm', 'title': f'{data.species[caller.swarm]["name"]} are swarming {word} '
            f'{data.maps[data.map_ids[caller.place]]["name"]}', 'body': f'{caller.name} called about it.',
            'priority': LOW, 'notable': False, 'species': caller.swarm}
