"""Invariant counters: repeated work a healthy run never does, counted during any run.

- pc_churn: one Pokémon moved between the party and the PC, per 60 game minutes.
- goal_flap: one goal stood down, per 60 game minutes.
- task_repeat: one menu task started outside battle and outside a running hunt's own casts, per 60 game
  minutes, or one trade preparation phase begun, per preparation, or either held too long in one stretch.
- back_outs: back-outs of any screen, per 60 game minutes.
- quiet_unclimbed: a rung of the recovery ladder overdue by one rung interval, in a quiet stretch with no
  durable progress (docs/design/progress-and-recovery.md section 6).
- egg_behind: Gen II only, a training walk battle begun while the trainee holds the Lucky Egg and another
  member goes out first, so the egg pays no one.
- pick_repeat: the picks of one project since the last progress (docs/design/finished-adventures.md
  section 2.f). The planner reads the same count (sections 2.b and 2.c).
- idle_finished: a finished adventure with nothing to do, in game minutes of one stretch.

The ladder gate and the stuck replays fail a run past a limit whatever its baseline says. A live adventure
asks for help for 60 game minutes after it trips.
"""
import functools
import logging
from collections import Counter, deque

from . import progress_events
from .events import league_wins
from .gen2.standdown import DECISION_FRAMES, MOST_DECISIONS
from .runtime import ledger as progress_ledger
from .runtime.achievement import ACTIVITY, Achievements, durable
from .runtime.ledger import INTERVAL as RUNG_INTERVAL
from .runtime.ledger import LAST_RUNG
from .runtime.ledger import LIMIT as QUIET_LIMIT
from .runtime.ledger import pokemon_key
from .runtime.supervision import HOLD
from .stalls import FRAMES_PER_GAME_MINUTE as MINUTE
from .stalls import GEN1_HELD_RISE, held, raced
from .state.journal import best_level, last_progress_id, progress_rows
from .state.schema import busy

log = logging.getLogger(__name__)

WINDOW = 60 * MINUTE
# The most frames one healthy hunt spares over its whole life (spare).
HUNT_CAP = MOST_DECISIONS * DECISION_FRAMES
# The hunts whose spared frames the PlayClock keeps, newest first.
KEPT_HUNTS = 8
REPEATED = 'The run keeps repeating work a healthy run never does.'
# The recovery actions that climb, beside the Supervisor ladder's own rungs (runtime/supervision.py).
STAND_DOWN, BACK_OUT, RELOAD_IN_PLACE, BATTLE_RELOAD = 'stand-down', 'back out', 'reload in place', 'reload'

# Limits are counts in any 60 game minutes, phases begun in one trade preparation, or game minutes in one
# stretch, each twice the worst value on healthy runs of its generation. Gen II counts pick_repeat with no
# limit (docs/design/finished-adventures.md section 2.f).
REPEAT_LIMIT = 14
# Game minutes. Only leaves room for a short gap between two draws.
IDLE_LIMIT = 10
LIMITS = {
    1: {'pc_churn': 16, 'goal_flap': 4, 'task_repeat': 168, 'task_minutes': 3.6, 'trade_repeat': 2,
        'trade_minutes': 22.2, 'back_outs': 12, 'quiet_unclimbed': 0, 'pick_repeat': REPEAT_LIMIT,
        'idle_minutes': IDLE_LIMIT},
    2: {'pc_churn': 10, 'goal_flap': 6, 'task_repeat': 64, 'task_minutes': 2.2, 'trade_repeat': 2,
        'trade_minutes': 10.8, 'back_outs': 0, 'quiet_unclimbed': 0, 'egg_behind': 0,
        'idle_minutes': IDLE_LIMIT},
}
CLASSES = {'pc_churn': 'pc_churn', 'goal_flap': 'goal_flap', 'task_repeat': 'task_repeat',
           'task_minutes': 'task_repeat', 'trade_repeat': 'task_repeat', 'trade_minutes': 'task_repeat',
           'back_outs': 'back_outs', 'quiet_unclimbed': 'quiet_unclimbed', 'pick_repeat': 'pick_repeat',
           'egg_behind': 'egg_behind', 'idle_minutes': 'idle_finished'}
# These counters each trip on their own, and again once their help window has passed, so one false trip
# does not blind the rest. Every other class trips once a run.
REARMED = frozenset(metric for metric, kind in CLASSES.items() if kind == 'task_repeat')
# The commonest back-out classes a trip names. The rest are counted together.
NAMED_CLASSES = 3
# The trade preparation phases the run itself drives. A rendezvous waits on the other player.
TIMED_PHASES = {'travelling', 'storage'}
# A finished adventure wins these again and again, so they are no progress for pick_repeat.
LAPS = frozenset({'league', 'checkpoint'})
# The kind ``progressed`` takes for the purse, and the most a purse holds in either generation.
PURSE, PURSE_CAP = 'purse', 999999


class Window:
    """Events per key in the last 60 game minutes, and the most any key had at once. ``name(events)`` names
    that most instead of its key."""

    def __init__(self, name=None):
        self.events, self.worst, self.name = {}, [0, None], name

    def add(self, key, frame, count=1, tag=None):
        """Returns the total of ``key`` in the window."""
        if len(self.events) > 256:
            self.events = {k: kept for k, kept in self.events.items() if kept and kept[-1][0] > frame - WINDOW}
        events = self.events.setdefault(key, deque())
        events.append((frame, count, tag))
        while events[0][0] <= frame - WINDOW:
            events.popleft()
        total = sum(n for _, n, _ in events)
        if total > self.worst[0]:
            self.worst = [total, key if self.name is None else self.name(events)]
        return total


def back_out_classes(events):
    """Text naming the commonest classes first, or None when no back-out names its class."""
    classes = Counter()
    for _, n, tag in events:
        if tag is not None:
            classes[tag] += n
    if not classes:
        return None
    named = []
    for (screen, cause, goal, where), n in classes.most_common(NAMED_CLASSES):
        on = f'the {screen} screen' if screen else 'an unnamed screen'
        what = [cause, f'goal {goal}' if goal else 'no goal'] + ([f'at {where}'] if where else [])
        named.append(f'{n} on {on} ({", ".join(what)})')
    rest = sum(n for _, n, _ in events) - sum(n for _, n in classes.most_common(NAMED_CLASSES))
    return ', '.join(named + ([f'and {rest} more'] if rest else []))


class Held:
    """What is in hand, since when, and the longest stretch any judged one held."""

    def __init__(self, same):
        self.same, self.longest = same, [0, None]
        self.reset()

    def reset(self):
        self.primed, self.ref, self.key, self.since, self.timed = False, None, None, 0, False

    def look(self, ref, key, frame, timed=True):
        """(whether a new one started, the stretch held up to now as (key, frames) or None). The first look
        after a reset starts nothing."""
        started = self.primed and not self.same(ref, self.ref)
        if not self.primed:
            self.primed, self.ref, self.key, self.since, self.timed = True, ref, key, frame, timed
        held = (self.key, frame - self.since) if self.ref is not None and self.timed else None
        if held and held[1] > self.longest[0]:
            self.longest = [held[1], held[0]]
        if started:
            self.ref, self.key, self.since, self.timed = ref, key, frame, timed
        return started and ref is not None, held


class Quiet:
    """The frames since the run's last durable progress, and the rungs the stretch climbed.

    Durable progress is a durable achievement (runtime/achievement.py). Experience, position and catches
    end nothing.
    A ``supervised`` stretch judges no reading itself: its worker's Supervisor knows what the run already
    had before a restart and reports each achievement (achieved).
    Frames are PlayClock frames less those a healthy hunt spent from its budget (``exempt``). A rung reads up
    to ``settled`` (progress_events.settled), so it never counts a frame a coming decision can spare.
    """

    def __init__(self, generation, limit=QUIET_LIMIT, interval=RUNG_INTERVAL, supervised=False, exempt=None,
                 settled=None):
        self.generation, self.limit, self.interval = generation, limit, interval
        self.since = None
        self.achievements, self.maps = None if supervised else Achievements(), set()
        self.count = self.longest = 0
        # [most frames from a stretch's last climb to the progress that ended it, that climb's kind].
        self.climbs = [0, None]
        # Called with the frame and kind of each climb, or None.
        self.acted = None
        self.exempt = exempt
        self.settled = settled

    def counted(self, frame):
        """``frame`` less the exempt frames. Every frame the stretch keeps is one of these."""
        return frame - (self.exempt() if self.exempt is not None else 0)

    def judged(self, frame):
        return self.counted(self.settled(frame) if self.settled is not None else frame)

    def start(self, at):
        self.since, self.rung, self.due, self.last = at, 0, at + self.limit, None

    def progress(self, frame):
        at = self.counted(frame)
        if self.since is not None:
            if self.last is not None and at - self.last[0] > self.climbs[0]:
                self.climbs = [at - self.last[0], self.last[1]]
            self.longest = max(self.longest, at - self.since)
        self.start(at)

    def climbed(self, frame, kind):
        """Past the stretch's limit a recovery action climbs the next rung, and a hold climbs to the last at
        once. Before the limit it is only measured."""
        if self.acted is not None:
            self.acted(frame, kind)
        at = self.counted(frame)
        if self.since is None:
            self.start(at)
        self.last = at, kind
        if kind == HOLD:
            self.rung = LAST_RUNG
        elif self.rung < LAST_RUNG and (seen := self.judged(frame)) >= self.since + self.limit:
            self.rung, self.due = self.rung + 1, seen + self.interval

    def look(self, snapshot, trusted, frame, wins=None):
        """Returns the new counts. A rung overdue by one interval counts once and passes the stretch on to the
        next rung."""
        if self.since is None:
            self.start(self.counted(frame))
        if trusted and self.achievements is not None and self.durable(snapshot, wins):
            self.progress(frame)
        at = self.judged(frame)
        counted = 0
        while self.rung < LAST_RUNG and at > self.due + self.interval:
            self.rung, self.due, counted = self.rung + 1, self.due + self.interval, counted + 1
        self.count += counted
        self.longest = max(self.longest, at - self.since)
        return counted

    def durable(self, snapshot, wins=None):
        """The first read of each best only sets it. ``wins`` replace the snapshot's Hall of Fame count."""
        if wins is None:
            wins = getattr(snapshot, 'hall_of_fame_count', 0) or 0
        where = getattr(snapshot, 'map', None)
        if where is not None:
            self.maps.add(where)
        count = held(snapshot) if self.generation == 1 and GEN1_HELD_RISE and hasattr(snapshot, 'box_counts') else None
        return any(reason not in ACTIVITY for reason in self.achievements.observe(snapshot, len(self.maps), wins, count))


def stand_downs(generation, policy, seen):
    """Goal keys stood down since the last call. ``seen`` is changed and carries what was already counted."""
    if generation == 2:
        stood = (getattr(policy, 'monitor_tables', None) or {}).get('stood_down') or {}
        if stood == seen:
            return []
        found = [key for key, when in stood.items() if seen.get(key) != when]
        seen.clear()
        seen.update(stood)
        return found
    outcomes = getattr(getattr(getattr(policy, 'collection', None), 'director', None), 'outcomes', None)
    last = outcomes[-1] if outcomes else None
    if last is None or seen.get('last') is last:
        return []
    seen['last'] = last
    return [last['key']] if last['status'] == 'deferred' else []


def party_read(snapshot):
    """Counter of (trainer ID, DVs, evolution family), so an evolution or a hatch moves nothing. None when the
    read is missing, in battle, glitched or mid join."""
    if snapshot is None or getattr(snapshot, 'in_battle', 0) or not getattr(snapshot, 'valid', True):
        return None
    party = getattr(snapshot, 'party', None) or ()
    if any(getattr(mon, 'pending', False) for mon in party):
        return None
    return Counter(pokemon_key(mon) for mon in party)


def menu_task(policy):
    """(menu task or None, key). A Gen II hunt's key also names its target species, since the hunt's budget
    ends each target and several healthy hunts in one hour would otherwise add up."""
    menu = getattr(policy, 'menu', None)
    if menu is not None:
        from .gen2.collection import hunt_key
        species = getattr(getattr(policy, 'goal', None), 'species', None)
        return menu, policy.task_key(menu) + ((hunt_key(species),) if species is not None else ())
    shortcut = getattr(policy, 'shortcut', None)
    machine = getattr(shortcut, 'machine', None)
    return (machine, shortcut.key) if machine is not None else (None, None)


def idle_when_finished(generation, policy, snapshot):
    """Whether a finished adventure's plan is empty. Gen II waits for the cartridge clock while entries are
    missing, so only a full Pokédex counts there, and an egg being walked is work."""
    collection = getattr(policy, 'collection', None)
    if generation == 2:
        return (getattr(collection, 'get', {}.get)('phase') == 'waiting'
                and getattr(getattr(policy, 'goal', None), 'key', None) == 'collection_idle'
                and len(getattr(snapshot, 'owned', ())) >= 251)
    return (getattr(getattr(policy, 'goal', None), 'key', None) == 'collect_plan'
            and bool(getattr(collection, 'finished', False)) and collection.project is None and not collection.walk)


def hunt_cast(policy, menu):
    """Whether ``menu`` is the running hunt's own cast: a rod, or in Gen II also Headbutt or Rock Smash. The
    hunt's budget already limits those."""
    casts = getattr(policy, 'hunt_casts', None)
    return menu is not None and casts is not None and casts(menu) is True


def label(key):
    return ' '.join(str(part) for part in key) if isinstance(key, tuple) else str(key)


def progressed(kind, net=0, identity=None, score=None, best=None):
    """Whether one progress row is progress, for pick_repeat (docs/design/finished-adventures.md 2.f).

    ``score`` and ``best`` are a Pokémon's level and its best before, None at its first. For kind PURSE they
    are the purse now and at the last pick.
    """
    if kind == PURSE:
        return best is not None and score is not None and best < PURSE_CAP and score > best
    if net and kind not in LAPS:
        return True
    return kind in ('level', 'improve') and bool(identity) and score is not None and (best is None or score > best)


def method(key):
    """The method a project key names, such as ``rematch``, without its tier or target."""
    parts = (key or '').split(':')
    return parts[1] if parts[0].isdigit() and len(parts) > 1 else parts[0]


class Repeats:
    """pick_repeat: the picks of each project key since the last progress (progressed).

    ``since`` and ``worst`` are the most one key has now and had ever, each as [picks, method]. A goal row is
    one pick, written as its project ends. Rows must be taken in id order, and ``after`` is the last one read.
    ``seed`` gives a Pokémon's best level from the rows before a row id. ``dry`` maps each key whose last pick
    made no progress to the clock then, for the planner's filler cooldown. ``strikes`` is the most one key has
    of picks whose own draw held no excuse (excused), and that is what trips. ``excuses`` holds the excuse of
    each key's newest pick. ``seen`` is the goal watch's key at the last decision and ``drawn`` the excuse then.
    """

    def __init__(self, seed=None):
        self.picks, self.since, self.worst, self.levels, self.seed = Counter(), [0, None], [0, None], {}, seed
        self.unexcused, self.strikes = Counter(), [0, None]
        self.excuses, self.seen, self.drawn = {}, None, False
        self.after = self.key = self.purse = self.last = None
        self.failed = False
        # The goal rows taken, the goal count at each Pokémon's last new best, and whether a progress row
        # came since the last goal row.
        self.goals, self.best_at, self.fresh = 0, {}, False
        self.dry, self.now = {}, 0
        # ``run`` is the project the last draw started, as (key, newest progress row id, purse) then.
        self.run = self.store = None

    def take(self, row, kind, goal, net, species, identity, score):
        if kind == 'goal':
            self.goals += 1
            self.picks[goal] += 1
            if self.picks[goal] > self.since[0]:
                self.since = [self.picks[goal], method(goal)]
                if self.since[0] > self.worst[0]:
                    self.worst = list(self.since)
            if not self.excuses.get(goal, False):
                self.unexcused[goal] += 1
                if self.unexcused[goal] > self.strikes[0]:
                    self.strikes = [self.unexcused[goal], method(goal)]
            if self.fresh:
                self.dry.pop(goal, None)
            else:
                self.dry[goal] = self.now
            self.fresh, self.last = False, goal
            return
        best = None
        if kind in ('level', 'improve') and identity and score is not None:
            mon = species, identity
            if mon not in self.levels:
                self.levels[mon] = self.seed(species, identity, row) if self.seed else None
            best = self.levels[mon]
            if best is None or score > best:
                self.levels[mon], self.best_at[mon] = score, self.goals
        if progressed(kind, net, identity, score, best):
            self.clear()
            self.fresh = True

    def clear(self):
        self.picks.clear()
        self.unexcused.clear()
        self.since, self.strikes = [0, None], [0, None]

    def paid(self, money):
        """``money`` is None when the read is not one to trust. A rise is read after the goal row of the pick
        it came in, so that pick was not dry."""
        if money is None:
            return
        if progressed(PURSE, score=money, best=self.purse):
            self.clear()
            self.dry.pop(self.last, None)
        self.purse = money

    def since_best(self, mon):
        """The picks since ``mon``, (species, identity), last passed its best level."""
        return self.goals - self.best_at.get(mon, 0)

    def read(self, db, after):
        """Returns the last id read. A rewound row counts nothing."""
        self.seed = functools.partial(best_level, db)
        for row, _, kind, goal, net, rewound, species, identity, score in progress_rows(db, after):
            after = row
            if not rewound:
                self.take(row, kind, goal, net, species, identity, score)
        return after

    def began(self, key, money):
        found = self.reading(last_progress_id)
        self.run = None if found is None else (key, found, money)

    def ended(self, money, clock):
        """Before a draw, cool the project the last draw started when its run made no progress. Its goal row
        comes too late for this draw, which would pick it once more. A purse rise read later takes the
        cooldown back (paid)."""
        run, self.run = self.run, None
        if run is None:
            return
        key, after, purse = run
        if self.reading(lambda db: progress_after(db, after)) is False and not progressed(PURSE, score=money, best=purse):
            self.dry[key] = clock

    def reading(self, read):
        """``read(db)``, or None when there is no store or it cannot be read now. A failure must never cost the
        run anything."""
        if self.store is None:
            return None
        try:
            with self.store.reading() as db:
                return read(db)
        except Exception as error:
            if not busy(error) and not self.failed:
                self.failed = True
                log.exception('The repeat count cannot read the progress rows')
            return None


def progress_after(db, after):
    """Whether a row after id ``after`` is progress. A rewound row counts nothing."""
    for row, _, kind, _, net, rewound, species, identity, score in progress_rows(db, after).fetchall():
        best = best_level(db, species, identity, row) if kind in ('level', 'improve') and identity else None
        if not rewound and progressed(kind, net, identity, score, best):
            return True
    return False


def excused(policy):
    """The last draw found the adventure finished or offered only filler, so its picks are not waste."""
    collection = getattr(policy, 'collection', None)
    return bool(getattr(collection, 'finished', False) or getattr(collection, 'only_filler', False))


def look_picks(host, snapshot, repeats):
    """Feed ``repeats`` the progress rows ``host`` wrote since its project last changed, then the purse.

    The goal watch takes a new project after this count, so a changed key is the pick of the decision before,
    whose excuse is Repeats.drawn. The rows must come before the purse, since they were written before it
    rose. The first read only takes the newest row id, so rows from before the worker started do not count.
    A failure must never cost the run anything.
    """
    watch, store = getattr(host, 'goal_watch', None), getattr(host, 'store', None)
    if watch is None or not hasattr(store, 'reading'):
        return
    repeats.store = store
    drawn, repeats.drawn = repeats.drawn, excused(host.policy)
    if watch.key != repeats.seen:
        # Note the pick before the read below, which can fail and come again for the same pick.
        repeats.seen = watch.key
        repeats.excuses[watch.key] = drawn
    if repeats.after is not None and watch.key == repeats.key:
        return
    trusted = snapshot is not None and getattr(snapshot, 'valid', True) and getattr(snapshot, 'started', True)
    repeats.now = host.play_clock.frames
    after = repeats.reading(lambda db: last_progress_id(db) if repeats.after is None else repeats.read(db, repeats.after))
    if after is None:
        return
    repeats.after = after
    repeats.key = watch.key
    repeats.paid(getattr(snapshot, 'money', None) if trusted else None)


def count(host, snapshot, trade=None, wins=None):
    """Count one decision. ``trade`` is the trade preparation's state, ``wins`` replace the snapshot's Hall of
    Fame count. The worker's frame goes back on every reload, so the counts go by the PlayClock."""
    counters = getattr(host, 'invariants', None)
    if counters is None:
        return
    look_picks(host, snapshot, counters.repeats)
    for kind in counters.observe(host.policy, snapshot, host.play_clock.frames, trade, wins):
        log.warning('%s tripped: %s', kind, counters.tripped[kind])


def attach(host, policy):
    """Wire a Gen I ``policy`` to ``host``'s store and counters. The host, its store and the policy must share
    one goal watch, and the counters and the collection one pick_repeat count."""
    from .policies.progression import gain_band
    host.goal_watch = host.store.goal_watch = policy.goal_watch = progress_events.GoalWatch()
    host.goal_watch.readiness = lambda snapshot, key, species: gain_band(
        snapshot, key, species, losses=getattr(policy, 'losses', None))
    if hasattr(policy, 'collection'):
        policy.collection.repeats = host.invariants.repeats


def attach_gen2(host, policy):
    """Wire a Gen II ``policy`` to ``host``'s store. The host, its store and the policy must share one goal
    watch. Its gains read ``host.policy`` each time, since a new game replaces it."""
    from .gen2.readiness import BOSS_TABLE, aces
    from .planning.league import gain_band
    host.goal_watch = host.store.goal_watch = policy.goal_watch = progress_events.GoalWatch()
    host.goal_watch.readiness = lambda snapshot, key, species: gain_band(
        BOSS_TABLE, snapshot, aces(host.data), getattr(host.policy, 'losses', None))


def worker(host, generation):
    """The counters of a live worker. Boot and an owner restart both build them here, so they cannot differ."""
    return Invariants(generation, acted=lambda frame, kind: progress_ledger.of(host).acted(frame, kind),
                      supervised=True, exempt=lambda: progress_events.exempt(host.store),
                      settled=lambda frame: progress_events.settled(host.store, frame))


def decided(host, snapshot, memory, preparation=None):
    """What follows a Gen I decision on ``host``, the live worker or a headless run. Returns the queued journal
    entries for the host to journal. The cartridge's Hall of Fame count stops at 255, so the count reads
    events.league_wins."""
    from .policies.collection import hunt_method
    count(host, snapshot, preparation.state if preparation else None, league_wins(snapshot, memory))
    collection = getattr(host.policy, 'collection', None)
    if preparation or collection is None:
        return []
    events = write_activity_rows(host, collection)
    if (watch := getattr(host, 'goal_watch', None)) is not None:
        # Before watch.observe: the read charged the goal the watch still holds.
        spare(host, watch, collection)
        tier = 'RACE' if (collection.project or {}).get('method') == 'marathon' else ''
        watch.observe(host.store, collection.project_key, tier, hunt=collection.hunt(),
                      place=getattr(snapshot, 'map', None), method=hunt_method(collection.project),
                      **watch.doing(getattr(host.policy, 'goal', None), ('collect_hunt',)))
    return events


def write_activity_rows(host, collection):
    """Write the progress rows ``collection`` queued and return its journal entries, less the Marathon rows
    already written before a reload (policies.marathon.written)."""
    from .policies.marathon import written
    project = collection.project if (collection.project or {}).get('method') == 'marathon' else None
    rows = written(host.store, collection.take_activity_events(), project)
    return progress_events.drain(host.store, raced(host, rows))


def reported(host, snapshot, journal):
    """What follows a Gen II decision on ``host``, after its count. Marathon rows already written before a
    reload are dropped (policies.marathon.written). ``spare`` must run before the watch takes the goal now
    running, since the search read charged the goal it still holds."""
    from .events import Event
    from .gen2.collection import HUNT_GOALS
    from .gen2.marathon import race, take_events
    from .gen2.standdown import goal_key, hunt, hunt_method
    from .policies.marathon import written
    policy = host.policy
    rows = written(host.store, take_events(policy), race(policy))
    for row in progress_events.drain(host.store, raced(host, rows)):
        journal(Event(**row))
    if (watch := getattr(host, 'goal_watch', None)) is not None:
        spare(host, watch, policy)
        watch.observe(host.store, *goal_key(policy), hunt=hunt(policy), place=getattr(snapshot, 'map', None),
                      method=hunt_method(policy), **watch.doing(getattr(policy, 'goal', None), HUNT_GOALS))


def spare(host, watch, collection):
    """Count the frames this decision charged to a healthy hunt's budget as no quiet (PlayClock.exempt).

    ``collection`` is the Gen I Collection or the Gen II policy, whose ``charged`` is taken once. A charge
    names its project, so one to a project the watch does not hold spares nothing. One hunt spares at most
    HUNT_CAP frames (allowance). A charge with no record is the walk between expeditions, which only the
    steps left to its return bound (GoalWatch.walking).

    Every frame up to this decision is then settled, so the quiet thresholds read up to it
    (progress_events.settled)."""
    charge, collection.charged = getattr(collection, 'charged', None), None
    clock = host.play_clock
    if charge:
        frames, key, pace, record = charge
        if frames > 0 and key == watch.key:
            if record is None:
                clock.exempt += frames if watch.walking(clock.frames) else 0
            elif watch.healthy(clock.frames, pace):
                clock.exempt += allowance(clock, live(collection, record), frames)
    clock.settled = clock.frames


def live(collection, record):
    """The copy of the goal run ``record`` that ``collection`` holds now, or ``record`` once that run ended.

    A decision may replace the charged record with a copy, and only the kept copy is saved. Every copy of a
    run shares its spec (GoalSpec.__copy__, GoalRun.replace), so the spec names the run."""
    spec = getattr(record, 'spec', None)
    if spec is not None:
        for run in collection.hunt_runs():
            if getattr(run, 'spec', None) is spec:
                return run
    return record


def allowance(clock, record, frames):
    """The part of ``frames`` the hunt kept as ``record`` may still spare, at most HUNT_CAP over its life.

    The PlayClock keeps what each hunt number spared, and a load does not rewind it, so a reload or a restart
    never refills a hunt. A number older than the KEPT_HUNTS newest counts as capped, never as a new hunt.
    A person's request has a limit of its own, so it may spare every healthy frame."""
    if record.get('request') is not None:
        return frames
    number = record.get('hunt_number')
    if number is None:
        clock.hunts += 1
        number = record['hunt_number'] = clock.hunts
    elif len(clock.spared) >= KEPT_HUNTS and number < min(clock.spared):
        record['capped'] = True
        return 0
    spent = clock.spared.get(number, 0)
    granted = max(0, min(frames, HUNT_CAP - spent))
    clock.spared[number] = spent + granted
    while len(clock.spared) > KEPT_HUNTS:
        del clock.spared[min(clock.spared)]
    if spent + granted >= HUNT_CAP:
        record['capped'] = True
    return granted


def help_request(host):
    counters = getattr(host, 'invariants', None)
    return counters.help(host.play_clock.frames) if counters is not None else None


def note_climb(host, kind):
    counters = getattr(host, 'invariants', None)
    if counters is not None:
        counters.quiet.climbed(host.play_clock.frames, kind)


def note_progress(host):
    """For durable progress only ``host`` can judge, such as a better copy caught."""
    counters = getattr(host, 'invariants', None)
    if counters is not None:
        counters.quiet.progress(host.play_clock.frames)


def achieved(host, reasons):
    """``reasons`` come from Supervisor.progressed. Only durable ones end the quiet stretch."""
    if durable(reasons):
        note_progress(host)


class Invariants:
    """The counters of one run. ``observe`` returns the classes that just tripped, and ``tripped`` maps each
    tripped class to what last tripped it. ``acted``, ``supervised``, ``exempt`` and ``settled`` are Quiet's."""

    def __init__(self, generation, limits=None, acted=None, supervised=False, exempt=None, settled=None):
        self.generation, self.limits = generation, LIMITS[generation] if limits is None else limits
        self.windows = {metric: Window() for metric in ('pc_churn', 'goal_flap', 'task_repeat', 'trade_repeat')}
        self.windows['back_outs'] = Window(back_out_classes)
        self.task = Held(lambda a, b: a is b)
        self.phase = Held(lambda a, b: a == b)
        self.idle = Held(lambda a, b: a == b)
        self.quiet = Quiet(generation, supervised=supervised, exempt=exempt, settled=settled)
        self.quiet.acted = acted
        # Kept over a reload, which is no progress.
        self.repeats = Repeats()
        # [picks, method] past the pick_repeat limit under each excuse, or None.
        self.finished = None
        self.only_filler = None
        self.names, self.tripped, self.stood = {}, {}, []
        self.when = {}   # The frame each class last tripped on.
        self.counter_when = {}   # The frame each counter last tripped on.
        self.eggs = 0   # Walk battles begun with the egg behind another member (look_egg).
        self.reset()

    def reset(self):
        """After a reload, whose counts and stand-downs can go back. The windows and the quiet stretch stay,
        since a reload is no progress."""
        self.party = self.last = self.backouts = self.seen = self.battle = None
        self.task.reset()
        self.phase.reset()
        self.idle.reset()

    def over(self, metric, value):
        limit = self.limits.get(metric)
        if metric.endswith('_minutes') and limit is not None:
            limit *= MINUTE
        return limit is not None and value > limit and self.armed(metric)

    def armed(self, metric):
        if metric in REARMED:
            return metric not in self.counter_when or self.frame - self.counter_when[metric] >= WINDOW
        return CLASSES[metric] not in self.tripped

    def trip(self, metric, message, found):
        self.tripped[CLASSES[metric]] = message
        self.when[CLASSES[metric]] = self.counter_when[metric] = self.frame
        found.append(CLASSES[metric])

    def help(self, frame):
        """The help request of the class that tripped last, for 60 game minutes after it, or None. ``trip`` is
        the frame it tripped on."""
        if not self.when:
            return None
        kind = max(self.when, key=self.when.get)
        if frame - self.when[kind] >= WINDOW:
            return None
        return {'reason': f'{REPEATED} {kind}: {self.tripped[kind]}.', 'kind': kind, 'trip': self.when[kind]}

    def observe(self, policy, snapshot, frame, trade=None, wins=None):
        """``trade`` and ``wins`` as in ``count``."""
        found, self.frame = [], frame
        read = party_read(snapshot)
        self.look_party(snapshot, read, frame, found)
        self.look_stand_downs(policy, frame, found)
        if self.stood:
            self.quiet.climbed(frame, STAND_DOWN)
        menu, key = menu_task(policy)
        # The battle timeout judges a battle and the hunt's budget its casts. A cast held too long still
        # trips task_minutes.
        outside = not getattr(snapshot, 'in_battle', 0)
        counted = outside and not hunt_cast(policy, menu)
        self.look_held(self.task, 'task', menu, label(key), frame, outside, found, counted=counted)
        phase = (trade or {}).get('phase')
        self.look_held(self.phase, 'trade', phase, phase, frame, phase in TIMED_PHASES, found)
        if phase is None:
            # A player may trade many times an hour, so a phase counts again only within one preparation.
            self.windows['trade_repeat'].events.clear()
        backouts = getattr(policy, 'backouts', None)
        if backouts is not None and self.backouts is not None and backouts > self.backouts:
            # ``backed_out`` is (screen, cause, goal) of the last back-out only, so a rise of more than one
            # between reads counts under it.
            noted = getattr(policy, 'backed_out', None)
            tag = None if noted is None else (*noted, getattr(snapshot, 'map_name', None))
            window = self.windows['back_outs']
            count = window.add(None, frame, backouts - self.backouts, tag)
            if self.over('back_outs', count):
                named = back_out_classes(window.events[None])
                self.trip('back_outs', f'{count} back-outs in 60 game minutes, more than {self.limits["back_outs"]}'
                          + (f': {named}' if named else ''), found)
            if self.generation == 2:
                self.quiet.climbed(frame, BACK_OUT)
        self.backouts = backouts
        if self.generation == 2:
            self.look_egg(policy, snapshot, found)
        self.look_quiet(snapshot, read is not None and getattr(snapshot, 'started', True), frame, found, wins)
        self.look_repeats(policy, found)
        self.look_idle(policy, snapshot, frame, found)
        return found

    def look_idle(self, policy, snapshot, frame, found):
        idle = idle_when_finished(self.generation, policy, snapshot)
        _, stretch = self.idle.look(idle or None, None, frame, idle)
        if stretch is not None and self.over('idle_minutes', stretch[1]):
            self.trip('idle_minutes', 'a finished adventure had nothing to do for more than '
                      f'{self.limits["idle_minutes"]:g} game minutes', found)

    def look_repeats(self, policy, found):
        """Only picks with no excuse trip (Repeats.strikes, docs/design/finished-adventures.md section 2.e).
        While the last draw holds an excuse, a count past the limit is only reported."""
        if not self.over('pick_repeat', self.repeats.since[0]):
            return
        collection = getattr(policy, 'collection', None)
        if getattr(collection, 'finished', False):
            self.finished = list(self.repeats.since)
        elif getattr(collection, 'only_filler', False):
            self.only_filler = list(self.repeats.since)
        picks, key = self.repeats.strikes
        if self.over('pick_repeat', picks):
            self.trip('pick_repeat', f'one {key} project was picked {picks} times since the last progress, more than '
                      f'{self.limits["pick_repeat"]}', found)

    def look_egg(self, policy, snapshot, found):
        """A battle sends out the first member that can fight. The first read after a reload begins nothing."""
        battle = bool(getattr(snapshot, 'in_battle', 0))
        began, self.battle = battle and self.battle is False, battle
        goal = getattr(policy, 'goal', None)
        if not began or getattr(goal, 'lead', None) != 'train' or not getattr(snapshot, 'valid', True):
            return
        from .gen2.training import trainee_index
        slot = trainee_index(policy, snapshot)
        if slot is None or snapshot.party[slot].held_item != policy.data.items['LUCKY_EGG']:
            return
        first = next((index for index, mon in enumerate(snapshot.party) if mon.hp and not mon.egg), None)
        if first == slot:
            return
        self.eggs += 1
        if self.over('egg_behind', self.eggs):
            self.trip('egg_behind', f'{self.eggs} training walk battles began with the Lucky Egg on the trainee '
                      f'behind another member, more than {self.limits["egg_behind"]}', found)

    def look_quiet(self, snapshot, trusted, frame, found, wins):
        quiet = self.quiet
        if quiet.look(snapshot, trusted, frame, wins) and self.over('quiet_unclimbed', quiet.count):
            self.trip('quiet_unclimbed', f'no durable progress for {(quiet.counted(frame) - quiet.since) // MINUTE} game minutes, '
                      f'and rung {quiet.rung} was not climbed within {quiet.interval // MINUTE} game minutes of '
                      'coming due', found)

    def look_party(self, snapshot, read, frame, found):
        stable, self.last = read is not None and read == self.last, read
        if not stable or read == self.party:
            return
        for mon in snapshot.party:
            self.names[pokemon_key(mon)] = getattr(mon, 'nick', None) or str(mon.species)
        if self.party is not None:
            for who, moves in ((read - self.party) + (self.party - read)).items():
                count = self.windows['pc_churn'].add(who, frame, moves)
                if self.over('pc_churn', count):
                    self.trip('pc_churn', f'{self.names.get(who, who)} moved between the party and the PC {count} '
                              f'times in 60 game minutes, more than {self.limits["pc_churn"]}', found)
        self.party = read

    def look_stand_downs(self, policy, frame, found):
        primed, self.seen = self.seen is not None, {} if self.seen is None else self.seen
        self.stood = stand_downs(self.generation, policy, self.seen)
        if not primed:
            self.stood = []
        for key in self.stood:
            count = self.windows['goal_flap'].add(key, frame)
            if self.over('goal_flap', count):
                self.trip('goal_flap', f'{key} stood down {count} times in 60 game minutes, more than '
                          f'{self.limits["goal_flap"]}', found)

    def look_held(self, held, kind, ref, key, frame, timed, found, counted=True):
        started, stretch = held.look(ref, key, frame, timed)
        what = f'the {key} menu task' if kind == 'task' else f'the trade phase {key}'
        if started and counted:
            count = self.windows[f'{kind}_repeat'].add(key, frame)
            if self.over(f'{kind}_repeat', count):
                when = 'started {} times in 60 game minutes' if kind == 'task' else 'began {} times in one preparation'
                self.trip(f'{kind}_repeat', f'{what} {when.format(count)}, more than '
                          f'{self.limits[f"{kind}_repeat"]}', found)
        if stretch is not None and self.over(f'{kind}_minutes', stretch[1]):
            what = f'the {stretch[0]} menu task' if kind == 'task' else f'the trade phase {stretch[0]}'
            self.trip(f'{kind}_minutes', f'{what} held for more than {self.limits[f"{kind}_minutes"]:g} game minutes '
                      'in one stretch', found)

    def report(self):
        """The worst value of each counter as [value, key], with held time in game minutes, and what tripped.
        ``climb_minutes`` is the longest from a stretch's last climb to the progress that ended it."""
        report = {metric: list(window.worst) for metric, window in self.windows.items()}
        worst, who = report['pc_churn']
        report['pc_churn'] = [worst, self.names.get(who, who)]
        for metric, clock in (('task_minutes', self.task), ('trade_minutes', self.phase), ('idle_minutes', self.idle)):
            frames, key = clock.longest
            report[metric] = [round(frames / MINUTE, 1) if frames else 0, key]
        quiet = self.quiet
        report['quiet_unclimbed'] = [quiet.count, None]
        report['climb_minutes'] = [round(quiet.climbs[0] / MINUTE, 1) if quiet.climbs[0] else 0, quiet.climbs[1]]
        report['quiet_minutes'] = [round(quiet.longest / MINUTE, 1) if quiet.longest else 0, None]
        report['pick_repeat'] = list(self.repeats.worst)
        if self.generation == 2:
            report['egg_behind'] = [self.eggs, None]
        report['tripped'] = dict(self.tripped)
        return report

    def reported(self):
        """The excused pick_repeat counts, each as [picks, method]. They fail nothing."""
        return {name: list(value) for name, value in (('finished', self.finished), ('only_filler', self.only_filler))
                if value is not None}
