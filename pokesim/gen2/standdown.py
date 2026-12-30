"""Objectives that cannot progress stand down for a while instead of repeating forever.

The record lives in the supervisor's tables (runtime/supervision.py), which a reload keeps. A stand-down waits
in PlayClock frames and a budget counts decisions. A hunt's budget is counted per site and its stand-down per
species.
"""
import json

from pokecore.identity import family

from ..planning.cost import DECISIONS_PER_BATTLE, DECISIONS_PER_MAP, FRAMES_PER_BATTLE
from ..planning.cost import search_expected as search_expected
from ..planning.monitor import SPENT, STAND_DOWNS, STOOD_DOWN, Backoff, Monitor, hold_key
from ..planning.unreachable import ATTEMPTS

# Frames per decision, the unit of the hunt and postgame estimates.
DECISION_FRAMES = FRAMES_PER_BATTLE // DECISIONS_PER_BATTLE
# Frames.
STAND_DOWN = 50000 * DECISION_FRAMES
BACKOFF = Backoff(STAND_DOWN)

# The most a goal may spend without progress, about two game hours.
MOST_DECISIONS = 14000
# A training trip is expected to cross a few maps and then win a battle before the trainee gains experience.
TRAINING_DECISIONS = 4 * DECISIONS_PER_MAP + DECISIONS_PER_BATTLE


def monitor(policy, backoff=BACKOFF):
    return Monitor(policy.monitor_tables, backoff=backoff)


def exhausted(policy, key, budget, amount=1, events=()):
    """Count ``amount`` against ``key`` and say when it reached ``budget`` without progress.

    The count is kept with the save and cleared by any progress event, and again once it runs out.
    """
    tracker = monitor(policy)
    tracker.start(key, budget=budget)
    if not tracker.observe(key, amount, events).stand_down:
        return False
    tracker.set_spent(key, 0)
    return True


def bound(expected):
    """The decisions a goal expected to take ``expected`` may spend without progress before it stands down."""
    return min(MOST_DECISIONS, round(3 * expected))


def spend(policy, key, expected, events=(), amount=1, progressed=False, count=None):
    """Count decisions against ``key`` and stand it down once it spent its bound without progress. A hunt
    counts under ``count``, its site (hunt_count), and stands down under its species."""
    if not exhausted(policy, count or key, bound(expected), amount, events):
        return False
    monitor(policy).stand_down(key, policy.clock, progressed=progressed)
    return True


def forget(policy, key):
    monitor(policy).set_spent(key, 0)


def hunt_key(species):
    return f'hunt:{int(species)}'


def hunt_count(species, row):
    """The budget key of a hunt at one site. The same site picked again keeps its count, so a hunt dropped and
    picked again each night still reaches its bound."""
    return 'hunt:' + json.dumps([int(species), row.get('map'), row.get('method')])


def forget_hunt(policy, species):
    spent, prefix = policy.monitor_tables.get(SPENT) or {}, 'hunt:' + json.dumps([int(species)])[:-1] + ','
    for key in [key for key in spent if key.startswith(prefix)]:
        forget(policy, key)


def train_key(identity):
    return 'train:' + json.dumps(identity)


def project_scope(project):
    """[identity, family, goal], which name one training project for the counts kept over all of it.

    Two Pokémon of different families can share trainer and DVs, and the family stays the same through
    evolution. A project dropped and picked again for the same goal keeps what it counted.
    """
    goal = ['level', project.get('level_goal', 100)] if project.get('terminal') else ['species', project.get('target')]
    return [project['identity'], family(project.get('species')), goal]


def lead_key(project):
    """A trainee that gave the lead of the training walk back to a partner for its project."""
    return 'lead:' + json.dumps(project_scope(project))


def egg_key(project):
    """A trainee that goes without the Lucky Egg for its project, since the egg could not be moved."""
    return 'egg:' + json.dumps(project_scope(project))


def goal_key(policy):
    """(running goal's key or None, its tier), for the goal rows in progress_events."""
    collection = getattr(policy, 'collection', None)
    if not isinstance(collection, dict):
        return None, ''
    from .kinds import running
    rules, record = running(collection)
    return rules.goal_key(record) if rules else (None, '')


def hunt(policy):
    """The running goal's counters, map, kind and aim, for the encounter counters and the Stats page, or None.

    Must follow goal_key, so the counters land under the same goal. A target of None takes any species, and a
    map of None takes encounters anywhere.
    """
    collection = getattr(policy, 'collection', None)
    if not isinstance(collection, dict):
        return None
    from .kinds import running
    rules, record = running(collection)
    counters = rules.counters(record) if rules else None
    return None if counters is None else (*counters, rules.place(record), rules.kind, rules.aim)


def hunt_method(policy):
    """The encounter method of the row the running goal walks, such as grass or good rod, or None."""
    collection = getattr(policy, 'collection', None)
    if not isinstance(collection, dict):
        return None
    from .kinds import Activity, running
    rules, record = running(collection)
    if rules is None or not isinstance(record, dict):
        return None
    row = rules.search_row(record) if isinstance(rules, Activity) else record
    return (row or {}).get('method')


def site_key(mid):
    """A training site that gave a whole stint without experience."""
    return f'site:{int(mid)}'


def rung_key(name):
    """A collection rung the stuck watchdog gave up on, once every reload replayed the same trouble."""
    return f'rung:{name}'


def kind_key(kind):
    """A kind of postgame search the stuck guard loaded one save for twice with no durable progress between."""
    return f'kind:{kind}'


def explore_key(script):
    """A trainer or berry tree the exploring turn goes to."""
    return f'explore:{script}'


def setup_key(key):
    """The count of setup steps started for the trip under candidate ``key`` since that trip last started."""
    return f'setup:{key}'


def team_key(team):
    return 'team:' + json.dumps(list(team))


def pc_key(team):
    """The count of PC presses that changed nothing while assembling ``team``."""
    return 'pc:' + json.dumps(list(team))


def visits_key(label):
    """The count of PC visits that put together the team of the trip ``label`` names, whichever team it asks for."""
    return f'team visits:{label}'


def stand_down(policy, key, backoff=BACKOFF, failure=None):
    """Set ``key`` aside and return the clock frame it may be tried again at. ``failure`` is a kind from
    planning/decide.py."""
    return monitor(policy, backoff).stand_down(key, policy.clock, failure=failure)


def standing_down(policy, key, backoff=BACKOFF):
    until = monitor(policy, backoff).until(key)
    return until is not None and policy.clock < until


def migrate(policy, decisions):
    """Move an older save's retry records, timed in decisions, onto the monitor's tables.

    The save stood at ``decisions``. Its records are dropped when the adventure already has tables, since those
    are newer.
    """
    state = policy.collection
    failed = state.pop('activity_failed', None)
    if isinstance(failed, dict) and failed.get('team') is not None:
        state.setdefault(STOOD_DOWN, {})[team_key(failed['team'])] = failed.get('until', 0) - STAND_DOWN // DECISION_FRAMES
    state.pop('carrier_decisions', None)
    state.pop('attempts', None)
    blocked = state.pop('activity_blocked', None)
    if blocked and state.get('activity_team') is not None:
        state.setdefault(SPENT, {})[pc_key(state['activity_team'])] = blocked
    activity = (state.get('postgame') or {}).get('activity')
    if isinstance(activity, dict):
        activity.pop('unavailable_steps', None)
    from .tower import migrate as tower
    tower(policy)
    saved = {name: state.pop(name) for name in (STOOD_DOWN, STAND_DOWNS, SPENT, ATTEMPTS) if name in state}
    policy.monitor_tables.adopt(saved, decisions, DECISION_FRAMES)
    # Older saves counted a hunt under its species alone, which belongs to no site.
    spent = policy.monitor_tables.get(SPENT) or {}
    for key in [key for key in spent if key.startswith('hunt:') and key[5:].isdigit()]:
        del spent[key]


def stalled_alone(policy, source, snapshot):
    """The one key of a held goal or a person's request that stalled, or None for the bot's own work."""
    if source == 'holds':
        return hold_key(policy.goal.key)
    from .requests import stall_key
    return stall_key(policy, source, snapshot)


def explored(policy):
    """The key of the trainer or tree the goal walks to, in a set."""
    walks = policy.goal is not None and policy.goal.key == 'collection_explore' and policy.collection.get('explore')
    return {explore_key(walks[1])} if walks else set()


def stalled_objectives(policy, source=None, snapshot=None):
    """{'keys': the objectives in progress, 'team': the activity team or None}, which a reload stands down.

    A park passes ``source``, the pipeline source of the goal that stopped, and gets only that goal's keys. A
    stalled trip for the Lucky Egg, which ``snapshot`` shows, sets only the egg aside, never the training
    project. A search is not what stalled while an errand ran.
    """
    state, goal = policy.collection, policy.goal
    alone = stalled_alone(policy, source, snapshot)
    if alone:
        return {'keys': [alone], 'team': None}
    keys = explored(policy)
    target = state.get('target')
    if target and source in (None, 'hunt'):
        keys.add(hunt_key(target['species']))
    training = state.get('training')
    from .training import egg_fetch
    if training and goal is not None and snapshot is not None and egg_fetch(policy, snapshot):
        keys.add(egg_key(training))
    elif training and goal is not None and goal.key.startswith('collection_train'):
        keys.add(train_key(training['identity']))
        if training.get('site') and not training.get('gained'):
            keys.add(site_key(policy.data.map_ids[training['site']]))
    from .pipeline import ERRANDS
    from .postgame import stall_key
    picked = getattr(policy, 'picked', None)
    errand = picked is not None and picked[0] in ERRANDS
    search = stall_key(policy) if source == 'postgame' or source is None and not target and not errand else None
    if search:
        keys.add(search)
    team = state.get('activity_team') if goal is not None and goal.key == 'collection_activity_team' else None
    if team:
        keys.update((team_key(team), visits_key(goal.label)))
    return {'keys': sorted(keys), 'team': team}


def carry_over(policy, stalled, failure=None):
    """Stand the stalled objectives down in the policy a reload just restored, or in the running one."""
    state = policy.collection
    for key in stalled['keys']:
        stand_down(policy, key, failure=failure)
    target = state.get('target')
    if target and hunt_key(target['species']) in stalled['keys']:
        state['target'] = None
    training = state.get('training')
    if training and train_key(training['identity']) in stalled['keys']:
        state['training'] = None
    from .postgame import finish, stall_key
    # A search whose kind stands down ends too, though the save restored it on another map.
    activity = (state.get('postgame') or {}).get('activity')
    if stall_key(policy) in stalled['keys'] or activity and kind_key(activity['kind']) in stalled['keys']:
        finish(policy)
    if any(key.startswith(explore_key('')) for key in stalled['keys']):
        state['explore'] = None
    if stalled['team']:
        state.pop('activity_team', None)
        forget(policy, pc_key(stalled['team']))
