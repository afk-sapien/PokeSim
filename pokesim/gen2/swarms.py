"""A swarm: for the rest of the day a phone friend's call changes what lives at one place (item_sources.CALLERS).

It changes only the chances that the hunts are priced with. What is worth a hunt stays the same.
"""
from pokecore.gen2.state import read_swarms

from ..events import LOW
from ..planning.jobs import CATCH
from ..planning.rotation import HUNTS
from . import kinds, postgame
from .item_sources import CALLERS
from .standdown import hunt_key, standing_down


def follow(policy, snapshot, memory):
    """Give the hunts the encounter rows of today, note a swarm that began and drop the hunts at one that ended. Called
    in the overworld alone, so a hunt is never dropped in its battle."""
    data, state = policy.data, policy.collection
    now, before = read_swarms(memory, data.game), tuple(state.get('swarms') or ())
    data.swarm(now)
    if now:
        _spent(policy, snapshot)
    if now == before:
        return
    state['swarms'] = list(now)
    today = {caller.swarm for caller in (_caller(data, key) for key in now) if caller}
    state['swarm_rests'] = [row for row in state.get('swarm_rests') or () if row[1] in today]
    from .collection import plan_events
    plan_events(policy).extend(filter(None, (_told(data, key) for key in now if key not in before)))
    _move(policy, {(row['map'], row['method']) for key in before if key not in now for row in data.swarms.get(key, ())}, today)


def _spent(policy, snapshot):
    """Rest each hunt that used up its budget. Its search stood its key down then (collection.observe_search)."""
    for kind in HUNTS:
        record = _hunt(policy, kind)
        key = record and (hunt_key(record['species']) if kind == CATCH else kinds.activity(record).stall_key(record))
        if key and standing_down(policy, key):
            rest(policy, snapshot, kind)


def _move(policy, ended, today):
    """Drop the bot's own hunts at the places ``ended``, (map, method), and let a person's hunt there move on. ``today``
    is the species that swarm now, and a hunt for one of them elsewhere looks for its place anew as well."""
    def moves(row):
        return _at(row, ended) or bool(row) and row['species'] in today and not swarming(policy, row)

    state = policy.collection
    asked = state.get('request')
    if moves(state.get('target')):
        state['target'] = None
    if _at(postgame.searching(policy), ended):
        postgame.own(policy)
        postgame.finish(policy)
    if asked and moves(asked.get('row')):
        # It goes on at the best place there is now, or stays at the one the person chose (requests._hunt).
        state['request'] = asked.replace(spot=None)


def swarming(policy, row):
    """Whether the species of the encounter row ``row`` swarms at its place today."""
    callers = (_caller(policy.data, key) for key in policy.collection.get('swarms') or ())
    return any((row['species'], row['map']) == (caller.swarm, policy.data.map_ids[caller.place]) for caller in callers if caller)


def missing(policy, snapshot):
    """The species without a Pokédex entry that swarm today, but for one whose hunt there rests."""
    callers = (_caller(policy.data, key) for key in policy.collection.get('swarms') or ())
    return frozenset(caller.swarm for caller in callers if caller and caller.swarm not in snapshot.owned
                     and [CATCH, caller.swarm] not in (policy.collection.get('swarm_rests') or ()))


def left(policy, kind, rows):
    """``rows`` without those of a swarm where a hunt of ``kind`` rests."""
    rests = policy.collection.get('swarm_rests')
    return [row for row in rows if [kind, row['species']] not in rests or not swarming(policy, row)] if rests else rows


def rest(policy, snapshot, kind):
    """The hunt of ``kind`` used up its turn or its budget. When it was at a swarm and brought nothing it starts there no
    more today, since better odds would bring it back within hours."""
    from .collection import wanted
    record = _hunt(policy, kind)
    if not record or not swarming(policy, {**record.get('row', record), 'species': record['species']}):
        return
    if wanted(policy, snapshot, record['species']) if kind == CATCH else not kinds.activity(record).found(policy, snapshot, record):
        rests = policy.collection.get('swarm_rests') or []
        policy.collection['swarm_rests'] = [row for row in rests if row != [kind, record['species']]] + [[kind, record['species']]]


def _hunt(policy, kind):
    """The record of the bot's own hunt of ``kind``, or None, as for a turn that hunts nothing."""
    if kind == CATCH:
        return policy.collection.get('target')
    activity = (policy.collection.get('postgame') or {}).get('activity')
    return activity if kind in HUNTS and activity and activity['kind'] == postgame.ACTIVITY[kind] else None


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
