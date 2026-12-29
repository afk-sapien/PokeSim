"""The Johto Marathon, on the engine in pokesim.policies.marathon.

Every leg walks both ways without Surf and without a one-way ledge. Ilex Forest needs Cut and Route 36
needs Sudowoodo gone. Fly and Surf are used only on the untimed way to the starting line.
"""
from .. import progress_events
from ..policies import marathon as engine
from ..stalls import ended
from .navigation import can_cut

NAME = 'Johto Marathon'
# Each checkpoint is the tile below a Pokémon Center door, or below Elm's Lab door in New Bark Town.
TOWNS = (
    ('NEW_BARK_TOWN', 6, 4),
    ('CHERRYGROVE_CITY', 29, 4),
    ('VIOLET_CITY', 31, 26),
    ('AZALEA_TOWN', 15, 10),
    ('GOLDENROD_CITY', 15, 28),
    ('ECRUTEAK_CITY', 23, 28),
    ('GOLDENROD_CITY', 15, 28),
    ('AZALEA_TOWN', 15, 10),
    ('VIOLET_CITY', 31, 26),
    ('CHERRYGROVE_CITY', 29, 4),
    ('NEW_BARK_TOWN', 6, 4),
)
# Activities the postgame finishes before the first race.
PROJECTS = 4


def course(data):
    cached = getattr(data, 'johto_marathon', None)
    if cached is None:
        cached = data.johto_marathon = _course(data)
    return cached


def _course(data):
    maps = data.maps
    return engine.Course(
        name=NAME,
        points=tuple((data.map_ids[town], x, y) for town, x, y in TOWNS),
        town=lambda map_id: maps[map_id]['name'],
        center=lambda map_id: maps.get(map_id, {}).get('constant', '').endswith('POKECENTER_1F'),
        body='New Bark Town to Ecruteak and back, with 10 checkpoints. '
             'Wild Pokémon have not agreed to stay off the course.')


# The cooldown counts on the policy's PlayClock frame, which a reload never moves back. A record without
# this mark is from an older save, which timed its cooldown on the emulator's frame.
CLOCK = 'play'


def records(policy):
    return policy.collection.setdefault('marathon', {'records': {}, 'next': 0, 'clock': CLOCK})


def cooled_down(policy, snapshot):
    data = records(policy)
    if data.get('clock') == CLOCK:
        return policy.clock >= data['next']
    return snapshot.frame >= data.get('next', 0)


def sudowoodo_cleared(snapshot):
    # The fought flag alone is not enough, since a returned Sudowoodo stands on Route 36 again.
    return snapshot.event('EVENT_FOUGHT_SUDOWOODO') and snapshot.event('EVENT_ROUTE_36_SUDOWOODO')


def eligible(policy, snapshot, finished):
    """Whether a race may start now. A reload keeps no-route waits, so one from an earlier race would end this one."""
    return ('champion' in policy.completed and finished >= PROJECTS and cooled_down(policy, snapshot)
            and closed(policy, snapshot) is None)


def closed(policy, snapshot):
    """Why the course cannot be run now, or None."""
    if not can_cut(snapshot):
        return 'Needs a Pokémon that knows Cut'
    if not sudowoodo_cleared(snapshot):
        return 'Sudowoodo blocks Route 36'
    legs = range(len(course(policy.data).points))
    blocked = any(no_way(policy, {**engine.candidate(), 'checkpoint': leg}) for leg in legs)
    return 'No way along the whole course now' if blocked else None


def candidate(snapshot):
    return {'kind': 'marathon', **engine.candidate(), 'started_frame': snapshot.frame, 'progress_frame': snapshot.frame}


def racing(policy):
    """True once the runner is past the starting line."""
    return bool(checkpoint(policy))


def race(policy):
    activity = (policy.collection.get('postgame') or {}).get('activity')
    return activity if activity and activity['kind'] == 'marathon' else None


def checkpoint(policy):
    """The checkpoints reached, counting the starting line, or None outside a race."""
    activity = race(policy)
    return activity['checkpoint'] if activity else None


def observe(policy, snapshot, activity):
    previous = getattr(policy, 'marathon_previous', None)
    delta = max(0, snapshot.frame - previous.frame) if previous is not None else 0
    before = activity['checkpoint']
    overworld = policy.menu is None
    progressed, _ = engine.observe(activity, snapshot, delta, previous, overworld, course(policy.data))
    policy.marathon_previous = snapshot if snapshot.valid else None
    # Battles, menus and any change of tile do not count toward the idle limit.
    walked = previous is not None and (previous.map, previous.x, previous.y) != (snapshot.map, snapshot.x, snapshot.y)
    if progressed or walked or snapshot.in_battle or not overworld:
        activity['progress_frame'] = snapshot.frame
    if before == 0 and activity['checkpoint'] == 1:
        events(policy).append(engine.start_event(course(policy.data), activity))
    events(policy).extend(progress_events.checkpoints(before, activity['checkpoint'], 'marathon', activity.get('race')))


def done(policy, snapshot, activity):
    return (activity['checkpoint'] == len(course(policy.data).points)
            or snapshot.frame - activity['started_frame'] >= engine.BUDGET
            or snapshot.frame - activity['progress_frame'] >= engine.IDLE_LIMIT)


def no_way(policy, activity):
    """Whether the race's next leg has no route. Other work runs while that leg waits, and its steps would
    keep the race open."""
    from .policy import Goal
    return policy.no_route_waiting(goal(policy, activity, Goal))


def finish(policy, activity):
    data = records(policy)
    finished = activity['checkpoint'] == len(course(policy.data).points)
    if finished:
        ended(policy)
    races = dict(data['records'])
    events(policy).append(engine.finish(races, activity, finished, course(policy.data)))
    policy.collection['marathon'] = {**data, 'records': races, 'next': policy.clock + engine.INTERVAL, 'clock': CLOCK}
    policy.marathon_previous = None
    if activity.get('request') is not None:
        from .requests import raced
        raced(policy, activity['request'], finished)


def events(policy):
    """Journal entries waiting for the emulator, which adds a screenshot to each."""
    if not hasattr(policy, 'marathon_events'):
        policy.marathon_events = []
    return policy.marathon_events


def take_events(policy):
    taken, policy.marathon_events = events(policy), []
    return taken


def goal(policy, activity, Goal):
    town, x, y = engine.target(activity, course(policy.data))
    label = f'{NAME} · {engine.objective(activity, course(policy.data))}'
    return Goal('collection_marathon', label, policy.data.maps[town]['constant'], x, y)


def details(policy):
    activity = (policy.collection.get('postgame') or {}).get('activity')
    project = {**activity, 'method': 'marathon'} if activity and activity['kind'] == 'marathon' else None
    return engine.details(records(policy)['records'], project, course(policy.data))
