"""Objectives that cannot progress stand down for a while instead of repeating forever.

A hunt or a training project that stalled is remembered by key: ``hunt:<species>`` or
``train:<identity>``. A reload for lack of progress stands these keys down in the policy it
restores, so the run does not walk straight back into the same trouble.

The shared ``Monitor`` keeps the record in the supervisor's tables (runtime/supervision.py), which a
reload keeps. A stand-down waits on the PlayClock and a budget counts decisions. A hunt's budget is
counted per site (hunt_count), the site its bound is priced for, and its stand-down is per species.
"""
import json
import logging

from pokecore.identity import family

# search_expected is shared now. Hunts and the postgame still take it from here.
from ..planning.cost import DECISIONS_PER_BATTLE, DECISIONS_PER_MAP, FRAMES_PER_BATTLE
from ..planning.cost import search_expected as search_expected
from ..planning.monitor import SPENT, STAND_DOWNS, STOOD_DOWN, Backoff, Monitor, hold_key
from ..planning.unreachable import ATTEMPTS

log = logging.getLogger(__name__)

# Heal trips that may turn the walk to one goal back before what it serves is set aside (count_heal).
HEAL_LIMIT = 6
# Frames per decision, the unit of the hunt and postgame estimates: a wild battle takes about 1500
# frames and 75 decisions with the walking that finds it.
DECISION_FRAMES = FRAMES_PER_BATTLE // DECISIONS_PER_BATTLE
# Frames an objective that stood down waits before it is tried again, 50000 decisions.
STAND_DOWN = 50000 * DECISION_FRAMES
BACKOFF = Backoff(STAND_DOWN)

# A goal stands down once it spent three times its expected decisions (planning/cost.py) without
# progress, and never later than about two game hours.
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
    """The decisions a goal expected to take ``expected`` may spend without progress before it stands down:
    three times that, and never more than MOST_DECISIONS. A hunt's price counts the targets it meets in it."""
    return min(MOST_DECISIONS, round(3 * expected))


def spend(policy, key, expected, events=(), amount=1, progressed=False, count=None):
    """Count decisions against ``key`` and stand it down once it spent its bound without progress. A hunt
    counts under ``count``, its site (hunt_count), and stands down under its species."""
    if not exhausted(policy, count or key, bound(expected), amount, events):
        return False
    monitor(policy).stand_down(key, policy.clock, progressed=progressed)
    return True


def forget(policy, key):
    """Drop what ``key`` spent toward its budget, as when its goal is met or abandoned."""
    monitor(policy).set_spent(key, 0)


def hunt_key(species):
    return f'hunt:{int(species)}'


def hunt_count(species, row):
    """The decisions a hunt for ``species`` spent at the site of encounter ``row``: its map and method, the
    site the hunt's bound is priced for. A pick at another site starts its count afresh, and the same site
    picked again keeps its count, so a hunt dropped and picked again each night still reaches its bound."""
    return 'hunt:' + json.dumps([int(species), row.get('map'), row.get('method')])


def forget_hunt(policy, species):
    """Drop what a hunt for ``species`` spent at each of its sites, as when it is caught or its search ends."""
    spent, prefix = policy.monitor_tables.get(SPENT) or {}, 'hunt:' + json.dumps([int(species)])[:-1] + ','
    for key in [key for key in spent if key.startswith(prefix)]:
        forget(policy, key)


def train_key(identity):
    return 'train:' + json.dumps(identity)


def project_scope(project):
    """The trainee and the goal that name one training project, for the counts kept over the whole project.

    Two Pokémon of different families can share trainer and DVs (training.find), so the trainee is its
    identity and its family root, which stays the same through evolution. A terminal project trains its
    Pokémon up to a level and follows it through evolution, so its level goal names it, and the next ten-level
    project for the same Pokémon starts its counts afresh. Any other project trains toward the species its
    Pokémon evolves into, and ends when it does. A project dropped and picked again for the same goal is the
    same project, so it keeps what it counted.
    """
    goal = ['level', project.get('level_goal', 100)] if project.get('terminal') else ['species', project.get('target')]
    return [project['identity'], family(project.get('species')), goal]


def lead_key(project):
    """A trainee that gave the lead of the training walk back to a partner for its project (training.heal_trip)."""
    return 'lead:' + json.dumps(project_scope(project))


def egg_key(project):
    """A trainee that goes without the Lucky Egg for its project, after the game kept refusing to move the egg
    or no box could make room to fetch it (training.held_wanted). The project trains on with the Exp. Share."""
    return 'egg:' + json.dumps(project_scope(project))


def goal_key(policy):
    """The running goal's key and tier, for the goal rows in progress_events.

    A postgame activity goes by its kind, a hunt by its species and training by its Pokémon. A
    marathon is the RACE tier.
    """
    collection = getattr(policy, 'collection', None)
    if not isinstance(collection, dict):
        return None, ''
    from .kinds import running
    rules, record = running(collection)
    return rules.goal_key(record) if rules else (None, '')


def hunt(policy):
    """The running goal's target species, map, kind and what it looks for (Kind.aim), for the encounter
    counters and the Stats page, or None.

    It follows goal_key, so the counters land under the same goal. A target of None takes any
    species, as a shiny session does. A map of None takes encounters anywhere (progress_events.GoalWatch).
    """
    collection = getattr(policy, 'collection', None)
    if not isinstance(collection, dict):
        return None
    from .kinds import running
    rules, record = running(collection)
    counters = rules.counters(record) if rules else None
    return None if counters is None else (*counters, rules.place(record), rules.kind, rules.aim)


def hunt_method(policy):
    """The encounter method of the row the running goal walks, such as grass or good rod: the Pokédex
    hunt's target or a search's row. The goal watch logs a hunt's end line with it (progress_events.END_LINE)
    and reads it only while ``hunt`` gives a hunt."""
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
    """A kind of postgame search the stuck guard loaded one save for twice with no durable progress between
    (docs/design/trained-out-adventure.md item 2)."""
    return f'kind:{kind}'


def setup_key(key):
    """The setup steps started for the trip offered under candidate ``key`` since that trip last started
    (collection.count_setup)."""
    return f'setup:{key}'


def heal_key(keys, map_name):
    """The heal trips that turned the walk to ``map_name`` back for the objectives ``keys`` (count_heal)."""
    return f'heal:{"+".join(keys)}@{map_name}'


def team_key(team):
    return 'team:' + json.dumps(list(team))


def pc_key(team):
    """The count of PC presses that changed nothing while assembling ``team``."""
    return 'pc:' + json.dumps(list(team))


def stand_down(policy, key, backoff=BACKOFF, failure=None):
    """Set ``key`` aside and return when it may be tried again. ``failure`` is the kind of failure
    (planning/decide.py) that set it aside."""
    return monitor(policy, backoff).stand_down(key, policy.clock, failure=failure)


def standing_down(policy, key, backoff=BACKOFF):
    until = monitor(policy, backoff).until(key)
    return until is not None and policy.clock < until


def migrate(policy, decisions):
    """Move a save's older retry records onto the monitor's tables.

    A save from before the tables left it kept them in its collection state, timed in decisions, and
    stood at ``decisions``. An adventure with no tables yet takes them, each stand-down with the wait it
    had left (runtime/supervision.py). Otherwise the save's are older than the adventure's and are dropped.
    """
    state = policy.collection
    failed = state.pop('activity_failed', None)
    if isinstance(failed, dict) and failed.get('team') is not None:
        state.setdefault(STOOD_DOWN, {})[team_key(failed['team'])] = failed.get('until', 0) - STAND_DOWN // DECISION_FRAMES
    # Older saves counted carrier decisions, refused PC presses and loading steps in their own fields.
    state.pop('carrier_decisions', None)
    # Older saves kept the decision of each hunt's last failed attempt, which a stand-down replaces.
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
    # Older saves counted a hunt's decisions under its species alone, across every site it searched. The count
    # is kept per site now (hunt_count), so theirs belongs to no site and is dropped.
    spent = policy.monitor_tables.get(SPENT) or {}
    for key in [key for key in spent if key.startswith('hunt:') and key[5:].isdigit()]:
        del spent[key]


def count_heal(policy, snapshot, goal):
    """Count a heal trip that takes over the walk to ``goal``, the decision's journey goal, and set what
    ``goal`` serves aside once HEAL_LIMIT did with the run never standing on the goal's map, which clears
    the count.

    The battles on such a walk give levels and new tiles, which reset the stuck clocks, so no other guard saw
    a Crystal run turn back from one gift about 590 times. The count is kept per objective and map: what a
    park of the goal sets aside (stalled_objectives), or its rung when it has none. The story, a boss and an
    activity under way have nothing else to run, so they are never counted, except the walk to the
    Bug-Catching Contest, which waits for another day.
    """
    from .contest import CONTEST_KEY
    contest = goal.key == 'contest_enter'
    started = policy.goal.key == 'heal' and not policy.heal.counted
    arrived = snapshot.map == policy.data.map_ids[goal.map_name]
    if not (started or arrived) or not contest and policy.story_site(goal) != 'rung':
        return
    stalled = ({'keys': [CONTEST_KEY], 'team': None} if contest
               else stalled_objectives(policy, policy.ladder_rung, snapshot, goal))
    keys = stalled['keys'] = stalled['keys'] or [rung_key(policy.ladder_rung)]
    key = heal_key(keys, goal.map_name)
    policy.heal.counted = policy.heal.counted or started
    if arrived:
        if monitor(policy).spent(key):
            forget(policy, key)
    elif started and exhausted(policy, key, HEAL_LIMIT):
        log.warning('%d heal trips turned the walk back, setting %s aside', HEAL_LIMIT, keys)
        carry_over(policy, stalled)
        if contest:
            policy.collection.pop('contest', None)


def stalled_objectives(policy, source=None, snapshot=None, goal=None):
    """Keys of the objectives in progress, which a reload for lack of progress stands down. ``goal`` is the
    goal they are read for, the running one unless given.

    A park passes ``source``, the pipeline source of the goal that stopped, and gets only that goal's keys,
    so it never sets aside another goal while the one that stopped comes straight back. An activity that
    holds the collection, such as the box goal, goes by its own key (hold_key), the hunt rung by its
    target and the postgame rung by its search. A stalled trip for the Lucky Egg, which ``snapshot`` shows,
    sets only the egg aside, never the training project. A search is not what stalled while an errand the
    last pick put first ran (``policy.picked``, pipeline.ERRANDS), so it stays.
    """
    state, goal = policy.collection, goal or policy.goal
    if source == 'holds':
        return {'keys': [hold_key(goal.key)], 'team': None}
    keys = set()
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
            # A reload for lack of progress ends the stint, and a stint with no experience fails its site.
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
        keys.add(team_key(team))
    return {'keys': sorted(keys), 'team': team}


def carry_over(policy, stalled, failure=None):
    """Stand the stalled objectives down in the policy a reload just restored, or in the running one when
    the stall parks them, each with the kind of ``failure`` that stopped them.

    The earlier stand-downs need no carrying, since the reload keeps the monitor's tables.
    """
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
    if stalled['team']:
        state.pop('activity_team', None)
        forget(policy, pc_key(stalled['team']))
