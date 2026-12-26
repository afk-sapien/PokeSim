"""Invariant counters: repeated work a healthy run never does, counted during any run.

Eight classes of waste each have a counter.

- pc_churn: one Pokémon moved between the party and the PC, per 60 game minutes.
- goal_flap: one goal stood down, per 60 game minutes.
- task_repeat: one menu task started outside battle and outside a running hunt's own casts, per 60 game
  minutes, or one trade preparation phase begun, per preparation, or either held past a game-minute budget
  in one stretch.
- back_outs: back-outs of a screen, per 60 game minutes, whatever their screen or cause. A trip names the
  classes in its window, each by screen kind, cause, goal and map.
- quiet_unclimbed: a rung of the recovery ladder overdue by one rung interval, in a quiet stretch with no
  durable progress (Quiet, docs/design/progress-and-recovery.md section 6).
- egg_behind: Gen II only, a training walk battle begun while the trainee holds the Lucky Egg and another
  member goes out first, so the egg pays no one.
- pick_repeat: the picks of one project since the last progress (docs/design/finished-adventures.md
  section 2.f), from the progress rows a live worker's store holds (Repeats). The planner reads the same
  count for its filler cooldown and its party_first expiry (sections 2.b and 2.c). A pick started by a
  draw that found the adventure finished (section 2.e) or offered only filler never counts towards a
  trip. The adventure is reported as finished or only_filler while its last draw says so.
- idle_finished: a finished adventure with nothing to do, in game minutes of one stretch (idle_when_finished).

quiet_unclimbed finds an adventure that is stuck, and pick_repeat finds waste. A stuck adventure gains
nothing durable at all. A wasteful one may still win, as a League lap whose Hall of Fame entry ends a quiet
stretch (Quiet), while the same project picked again gains it nothing, so pick_repeat counts the lap as no
progress (LAPS).

The first four limits are twice the worst value measured on healthy runs of their generation,
pick_repeat's, Gen I's only, is twice the worst on the deep fixtures, quiet_unclimbed's is 0 and
idle_finished's is IDLE_LIMIT. A run past a limit has tripped that class, and the ladder gate and the
stuck replays fail it whatever its baseline says. A live adventure counts the same way and asks for help,
named by the class, for 60 game minutes after it trips.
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
from .state.journal import best_level, counted_from, last_progress_id, progress_rows
from .state.schema import busy

log = logging.getLogger(__name__)

WINDOW = 60 * MINUTE
# The most frames one healthy hunt spares over its whole life (spare), 280,000: the most any Gold, Silver
# or Crystal goal may spend without progress (gen2/standdown.py MOST_DECISIONS).
HUNT_CAP = MOST_DECISIONS * DECISION_FRAMES
# The hunts whose spared frames the PlayClock keeps, newest first.
KEPT_HUNTS = 8
# The start of the reason of a help request for a tripped class.
REPEATED = 'The run keeps repeating work a healthy run never does.'
# A quiet stretch's first rung is due at its limit and each later rung one interval after the last
# climb, the progress ledger's own values (runtime/ledger.py). A stretch at the last rung is held and
# counts nothing more (progress-and-recovery.md sections 4.4 and 6).
# The recovery actions that climb, beside the Supervisor ladder's own rungs (runtime/supervision.py).
STAND_DOWN, BACK_OUT, RELOAD_IN_PLACE, BATTLE_RELOAD = 'stand-down', 'back out', 'reload in place', 'reload'

# The limits of each generation: counts in any 60 game minutes, phases begun in one trade preparation, or
# game minutes in one stretch. Each is twice the worst value on healthy runs of that generation: the ladder
# gate at 30, 60 and 120 game minutes, the stuck replays that pass, and trade preparations from saved
# states that end ready. Gen I's trade limit is past its travel deadline, which ends a preparation first.
# quiet_unclimbed's limit is 0, so its first overdue rung trips.
# pick_repeat's limit is 14, twice the healthy worst of 7 (Yellow's rematch and Silver's training on the deep
# fixtures). No Gen II adventure showed the stuck repeat, so Gen II counts pick_repeat with no limit
# (docs/design/finished-adventures.md section 2.f).
REPEAT_LIMIT = 14
# egg_behind's limit is 0, Gen II's only: the training walk decides the Lucky Egg and the lead as one
# (gen2/training.py walk_lead), so a healthy run never begins a walk battle with the egg behind another member.
# The most game minutes a finished adventure may go with nothing to do. A finished game gets new goals and
# never idles, so this only leaves room for a short gap between two draws.
IDLE_LIMIT = 10
LIMITS = {
    1: {'pc_churn': 16, 'goal_flap': 4, 'task_repeat': 168, 'task_minutes': 3.6, 'trade_repeat': 2,
        'trade_minutes': 22.2, 'back_outs': 12, 'quiet_unclimbed': 0, 'pick_repeat': REPEAT_LIMIT,
        'idle_minutes': IDLE_LIMIT},
    2: {'pc_churn': 10, 'goal_flap': 6, 'task_repeat': 64, 'task_minutes': 2.2, 'trade_repeat': 2,
        'trade_minutes': 10.8, 'back_outs': 0, 'quiet_unclimbed': 0, 'egg_behind': 0,
        'idle_minutes': IDLE_LIMIT},
}
# The class each counter trips.
CLASSES = {'pc_churn': 'pc_churn', 'goal_flap': 'goal_flap', 'task_repeat': 'task_repeat',
           'task_minutes': 'task_repeat', 'trade_repeat': 'task_repeat', 'trade_minutes': 'task_repeat',
           'back_outs': 'back_outs', 'quiet_unclimbed': 'quiet_unclimbed', 'pick_repeat': 'pick_repeat',
           'egg_behind': 'egg_behind', 'idle_minutes': 'idle_finished'}
# The four counters of the task_repeat class each trip on their own, and again once their help window has
# passed, so one false trip does not blind the rest. Every other class trips once a run.
REARMED = frozenset(metric for metric, kind in CLASSES.items() if kind == 'task_repeat')
# The back-out classes a trip or the report names, commonest first. The rest are counted together.
NAMED_CLASSES = 3
# The trade preparation phases the run itself drives. A rendezvous waits on the other player and the
# other phases end a preparation, so their time is not judged.
TIMED_PHASES = {'travelling', 'storage'}
# A League win and a marathon checkpoint are laps: a finished adventure wins them again and again, so they
# are no progress for pick_repeat.
LAPS = frozenset({'league', 'checkpoint'})
# The kind ``progressed`` takes for the purse, and the most a purse holds in either generation.
PURSE, PURSE_CAP = 'purse', 999999


class Window:
    """Events per key in the last 60 game minutes, and the most any key had at once. ``name``, when given,
    names that most from the events of its window instead of by its key."""

    def __init__(self, name=None):
        self.events, self.worst, self.name = {}, [0, None], name

    def add(self, key, frame, count=1, tag=None):
        """Note ``count`` events of ``key`` at ``frame``, each of class ``tag``, and return its total in the
        window."""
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
    """The back-outs in ``events`` by class, commonest first, each as how many on which screen with its
    cause, goal and map. None when no back-out names its class."""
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
    """What is in hand, since when, and the longest stretch any judged one held. A menu task is the same
    task while it is the same object, a phase while it has the same name."""

    def __init__(self, same):
        self.same, self.longest = same, [0, None]
        self.reset()

    def reset(self):
        self.primed, self.ref, self.key, self.since, self.timed = False, None, None, 0, False

    def look(self, ref, key, frame, timed=True):
        """Note what is in hand at ``frame``. Returns whether a new one started, and the stretch that held
        up to now as (key, frames), or None when nothing judged was in hand. The first look after a reset
        starts nothing."""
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
    """The quiet stretch of quiet_unclimbed: the frames since the run's last durable progress, and the
    rungs the stretch climbed.

    Durable progress is a durable achievement (runtime/achievement.py), with a map seen for the first
    time as a new area and the Hall of Fame entries as League wins, and what only the worker can judge
    (``progress``). Experience, position and catches are activity and end nothing. A climb is any of
    today's recovery actions (``climbed``). The stretch lives in memory, so a new counter starts a new one.

    A ``supervised`` stretch judges no reading itself. Its worker's Supervisor reads the bests and flags the
    store keeps, and the worker tells the stretch of each durable achievement (achieved), so the counters a
    worker restart builds earn nothing the run already had. A headless run has no Supervisor and judges each
    reading here.

    A frame a healthy hunt spent from its budget is no quiet (``exempt``, spare), so the stretch, its rungs
    and its longest count PlayClock frames less those (``counted``). A rung reads up to the frame ``settled``
    gives (progress_events.settled), so it never counts a frame a decision still to come can spare
    (``judged``).
    """

    def __init__(self, generation, limit=QUIET_LIMIT, interval=RUNG_INTERVAL, supervised=False, exempt=None,
                 settled=None):
        self.generation, self.limit, self.interval = generation, limit, interval
        self.since = None
        self.achievements, self.maps = None if supervised else Achievements(), set()
        self.count = self.longest = 0
        # The most frames from a stretch's last climb to the progress that ended it, and that climb's kind.
        self.climbs = [0, None]
        # Told of each climb, with its frame and kind, as the progress ledger is in a worker.
        self.acted = None
        # The frames a healthy hunt spent from its budget now (PlayClock.exempt), or None where no hunt is
        # spared.
        self.exempt = exempt
        # The frame a rung reads up to at a frame (progress_events.settled), or None to read the frame itself.
        self.settled = settled

    def counted(self, frame):
        """The PlayClock ``frame`` less the frames a healthy hunt spent from its budget by then. Every frame
        the stretch keeps is one of these."""
        return frame - (self.exempt() if self.exempt is not None else 0)

    def judged(self, frame):
        """The counted frame a rung reads at ``frame``: the settled frame less the exempt frames."""
        return self.counted(self.settled(frame) if self.settled is not None else frame)

    def start(self, at):
        self.since, self.rung, self.due, self.last = at, 0, at + self.limit, None

    def progress(self, frame):
        """End the stretch with durable progress at ``frame`` and start the next."""
        at = self.counted(frame)
        if self.since is not None:
            if self.last is not None and at - self.last[0] > self.climbs[0]:
                self.climbs = [at - self.last[0], self.last[1]]
            self.longest = max(self.longest, at - self.since)
        self.start(at)

    def climbed(self, frame, kind):
        """Note a recovery action of ``kind`` at ``frame``. Past the stretch's limit it climbs the next
        rung, and a hold climbs to the last at once. Before the limit it is only measured."""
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
        """Read ``snapshot`` at ``frame``, when the read is ``trusted``, and return the new counts. A rung
        overdue by one interval counts once and passes the stretch on to the next rung."""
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
        """Whether ``snapshot`` holds new durable progress. The first read of each best only sets it.
        ``wins`` are the run's League wins, read in place of the snapshot's Hall of Fame count."""
        if wins is None:
            wins = getattr(snapshot, 'hall_of_fame_count', 0) or 0
        where = getattr(snapshot, 'map', None)
        if where is not None:
            self.maps.add(where)
        count = held(snapshot) if self.generation == 1 and GEN1_HELD_RISE and hasattr(snapshot, 'box_counts') else None
        return any(reason not in ACTIVITY for reason in self.achievements.observe(snapshot, len(self.maps), wins, count))


def stand_downs(generation, policy, seen):
    """Stand-downs since the last call, as goal keys. ``seen`` carries what was already counted. Gold,
    Silver and Crystal keep each goal's last stand-down frame, Red, Blue and Yellow their director's last
    outcome."""
    if generation == 2:
        stood = (getattr(policy, 'monitor_tables', None) or {}).get('stood_down') or {}
        if stood == seen:
            # A deep postgame table holds hundreds of goals and rarely changes between two steps.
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
    """The party as a count of each Pokémon's identity, its trainer ID, DVs and evolution family, so an
    evolution or a hatch moves nothing. None when the read is not one to trust: missing, in battle, glitched
    or mid join."""
    if snapshot is None or getattr(snapshot, 'in_battle', 0) or not getattr(snapshot, 'valid', True):
        return None
    party = getattr(snapshot, 'party', None) or ()
    if any(getattr(mon, 'pending', False) for mon in party):
        return None
    return Counter(pokemon_key(mon) for mon in party)


def menu_task(policy):
    """The menu task in hand and its key: a Gold, Silver or Crystal menu task, or a Red, Blue or Yellow
    shortcut. A Gold, Silver or Crystal hunt's task also names the species its goal searches for, since the
    hunt's own budget ends each target (gen2/collection.py observe_search). Three healthy hunts in one game
    hour cast more often between them than one target left past its budget."""
    menu = getattr(policy, 'menu', None)
    if menu is not None:
        from .gen2.collection import hunt_key
        species = getattr(getattr(policy, 'goal', None), 'species', None)
        return menu, policy.task_key(menu) + ((hunt_key(species),) if species is not None else ())
    shortcut = getattr(policy, 'shortcut', None)
    machine = getattr(shortcut, 'machine', None)
    return (machine, shortcut.key) if machine is not None else (None, None)


def idle_when_finished(generation, policy, snapshot):
    """Whether a finished adventure's plan is empty.

    Gen I's planner says when it is finished (finished_test), and its placeholder goal with no project and no
    walk to a return is an empty plan. Gen II waits for the cartridge clock while entries are missing, so only
    a full Pokédex counts, and an egg being walked is work ('hatching')."""
    collection = getattr(policy, 'collection', None)
    if generation == 2:
        return (getattr(collection, 'get', {}.get)('phase') == 'waiting'
                and getattr(getattr(policy, 'goal', None), 'key', None) == 'collection_idle'
                and len(getattr(snapshot, 'owned', ())) >= 251)
    return (getattr(getattr(policy, 'goal', None), 'key', None) == 'collect_plan'
            and bool(getattr(collection, 'finished', False)) and collection.project is None and not collection.walk)


def hunt_cast(policy, menu):
    """Whether ``menu`` is the running hunt's own cast, as the policy's ``hunt_casts`` tells it: a rod in every
    game, and Headbutt or Rock Smash in Gold, Silver and Crystal. The hunt's own budget ends a hunt
    (policies/collection.py spend_budget, gen2/collection.py observe_search), as the battle timeout ends a
    battle. A Red hunt cast 169 times inside its budget in one game hour, and a Gold headbutt hunt 65 times."""
    casts = getattr(policy, 'hunt_casts', None)
    return menu is not None and casts is not None and casts(menu) is True


def label(key):
    return ' '.join(str(part) for part in key) if isinstance(key, tuple) else str(key)


def progressed(kind, net=0, identity=None, score=None, best=None):
    """Whether one progress row is progress, for pick_repeat (docs/design/finished-adventures.md 2.f).

    A net row is, unless it is a lap. A level or improve row is when it names its Pokémon and its level,
    ``score``, passes that Pokémon's best, ``best``, which is None before its first. For the purse, kind
    PURSE, ``score`` is the purse now and ``best`` the purse at the last pick: a rise is progress while the
    purse was below its cap, since a full purse cannot rise.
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
    """pick_repeat: the picks of each project key since the last progress (progressed), the most one key
    has now, ``since``, and the most one key had, ``worst``, each as [picks, method]. A goal row is one
    pick, written as its project ends.

    The planner reads the same rows. ``dry`` maps each key whose last pick made no progress to the clock
    then, ``now``, for the filler cooldown, and ``since_best`` counts the picks since a Pokémon's last new
    best level, for the party_first expiry (docs/design/finished-adventures.md sections 2.b and 2.c).

    It takes the progress rows in id order (take). The best level of each Pokémon starts from ``seed``,
    which gives it from the rows before a row id, or None. A live worker reads its rows each time its
    project changes (look_picks), so ``after`` is the last row read, ``key`` the project then and ``purse``
    the purse then. A project's goal row is read after the next draw, so the draw cools a dry project
    itself (began and ended) from the ``store`` look_picks attaches.

    ``unexcused`` counts only the picks since the last progress whose own draw held no excuse (excused), and
    ``strikes`` is the most one key has of them, as [picks, method]. That is what trips (look_repeats).
    ``excuses`` holds the excuse of each key's newest pick, which a new pick of the key writes over, so one
    whose goal row never came lends it to no later pick. ``seen`` is the goal watch's key at the last decision
    and ``drawn`` the excuse then.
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
        # The project the last draw started, as (key, newest progress row id, purse) then, and the store.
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
        """Note the purse at a pick, ``money`` or None when the read is not one to trust. A rise is read
        after the goal row of the pick it came in, so that pick was not dry."""
        if money is None:
            return
        if progressed(PURSE, score=money, best=self.purse):
            self.clear()
            self.dry.pop(self.last, None)
        self.purse = money

    def since_best(self, mon):
        """The picks since ``mon``, (species, identity), last passed its best level, or since the count
        began when it has not."""
        return self.goals - self.best_at.get(mon, 0)

    def read(self, db, after):
        """Take the rows after id ``after`` and return the last id read. A rewound row counts nothing."""
        self.seed = functools.partial(best_level, db)
        for row, _, kind, goal, net, rewound, species, identity, score in progress_rows(db, after):
            after = row
            if not rewound:
                self.take(row, kind, goal, net, species, identity, score)
        return after

    def began(self, key, money):
        """Note that a draw started project ``key`` with the purse at ``money``, and where its rows begin."""
        found = self.reading(last_progress_id)
        self.run = None if found is None else (key, found, money)

    def ended(self, money, clock):
        """Before a draw, cool the project the last draw started, from ``clock``, when its run made no
        progress: no row after the one noted as it began is progress (progressed), and the purse ``money``
        is not above the purse then. Its goal row is written after the draw and read at the next decision
        (look_picks), too late for this draw, which would pick it once more. The goal row still counts the
        pick, and a purse rise read then takes the cooldown back (paid)."""
        run, self.run = self.run, None
        if run is None:
            return
        key, after, purse = run
        if self.reading(lambda db: progress_after(db, after)) is False and not progressed(PURSE, score=money, best=purse):
            self.dry[key] = clock

    def reading(self, read):
        """``read`` of the store's database, or None when there is no store or it cannot be read now. A
        failure other than a busy database is logged once and costs the run nothing."""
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
    """Whether a row after id ``after`` is progress (progressed), each level against its Pokémon's best in
    the rows before it. A rewound row counts nothing."""
    for row, _, kind, _, net, rewound, species, identity, score in progress_rows(db, after).fetchall():
        best = best_level(db, species, identity, row) if kind in ('level', 'improve') and identity else None
        if not rewound and progressed(kind, net, identity, score, best):
            return True
    return False


def excused(policy):
    """Whether the last draw found the adventure finished or offered only filler (Collection.finished and
    only_filler), so the picks it starts are not waste."""
    collection = getattr(policy, 'collection', None)
    return bool(getattr(collection, 'finished', False) or getattr(collection, 'only_filler', False))


def look_picks(host, snapshot, repeats):
    """Feed ``repeats`` the progress rows ``host`` wrote since its project last changed, then the purse.

    The goal watch takes a new project after this count, so a changed key is the pick of the decision
    before, and the excuse of its draw is the one noted then (Repeats.drawn). This decision may have drawn
    again already.

    The goal watch writes a project's goal row as the project ends, so it is read at the next decision.
    The rows come first, since they were written before the purse rose. The first read only takes the
    newest row id, so the rows from before the worker started count nothing beyond the best levels. A read
    the database refuses waits for the next decision, and any other failure is logged once and costs the
    run nothing.
    """
    watch, store = getattr(host, 'goal_watch', None), getattr(host, 'store', None)
    if watch is None or not hasattr(store, 'reading'):
        return
    repeats.store = store
    drawn, repeats.drawn = repeats.drawn, excused(host.policy)
    if watch.key != repeats.seen:
        # A new pick, noted before the read below, which can fail and come again for the same pick.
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


def stored_repeats(db):
    """pick_repeat over every progress row a store holds, as [picks, method].

    It counts from when the store writes both goal rows and level rows that name their Pokémon
    (counted_from), and the rows before only set best levels. The rows hold no purse, so the purse rule
    is the live worker's only.
    """
    start, repeats = counted_from(db), Repeats()
    for row, frame, kind, goal, net, rewound, species, identity, score in progress_rows(db):
        if (frame or 0) >= start:
            if not rewound:
                repeats.take(row, kind, goal, net, species, identity, score)
        elif kind in ('level', 'improve') and identity and score is not None:
            mon = species, identity
            repeats.levels[mon] = max(score, repeats.levels.get(mon, score))
    return list(repeats.worst)


def count(host, snapshot, trade=None, wins=None):
    """Count one decision of a live worker, the step the ladder gate counts. ``host`` keeps its counters
    in ``invariants``, ``trade`` is its trade preparation's state, ``wins`` the run's League wins in place
    of the snapshot's Hall of Fame count. The worker's frame goes back on every reload, so its counts go
    by the PlayClock, which never does. A class that trips is logged once."""
    counters = getattr(host, 'invariants', None)
    if counters is None:
        return
    look_picks(host, snapshot, counters.repeats)
    for kind in counters.observe(host.policy, snapshot, host.play_clock.frames, trade, wins):
        log.warning('%s tripped: %s', kind, counters.tripped[kind])


def attach(host, policy):
    """Wire a Red, Blue or Yellow ``policy`` to ``host``'s store and counters, as the live worker and a
    headless run both do: one goal watch on the host, its store and the policy, its level gains judged
    against the next boss (gain_band), and the counters' pick_repeat count on the policy's collection,
    which its filler cooldown and party_first expiry read."""
    from .policies.progression import gain_band
    host.goal_watch = host.store.goal_watch = policy.goal_watch = progress_events.GoalWatch()
    host.goal_watch.readiness = lambda snapshot, key, species: gain_band(
        snapshot, key, species, losses=getattr(policy, 'losses', None))
    if hasattr(policy, 'collection'):
        policy.collection.repeats = host.invariants.repeats


def attach_gen2(host, policy):
    """Wire a Gold, Silver or Crystal ``policy`` to ``host``'s store, as the live worker and a headless run
    both do: one goal watch on the host, its store and the policy, its level gains judged against the next
    boss (planning.league.gain_band). The gains read the policy ``host`` holds then, which a new game
    replaces."""
    from .gen2.readiness import BOSS_TABLE, aces
    from .planning.league import gain_band
    host.goal_watch = host.store.goal_watch = policy.goal_watch = progress_events.GoalWatch()
    host.goal_watch.readiness = lambda snapshot, key, species: gain_band(
        BOSS_TABLE, snapshot, aces(host.data), getattr(host.policy, 'losses', None))


def worker(host, generation):
    """The counters of a live worker on ``host``, built at boot and again at an owner restart by this one
    helper, so the two cannot differ: the progress ledger hears each climb, and the Quiet rung reads the
    frames a healthy hunt spent from its budget and the settled frame through the host's store
    (progress_events.exempt and settled)."""
    return Invariants(generation, acted=lambda frame, kind: progress_ledger.of(host).acted(frame, kind),
                      supervised=True, exempt=lambda: progress_events.exempt(host.store),
                      settled=lambda frame: progress_events.settled(host.store, frame))


def decided(host, snapshot, memory, preparation=None):
    """What follows a Red, Blue or Yellow decision on ``host``, the live worker or a headless run: count it
    (count), then, outside a trade preparation, write the activity rows the decision queued and let the
    goal watch take the running project. Returns the journal entries the queue held, for the host to
    journal. The count reads the run's League wins (events.league_wins, from the run's ``memory``) in
    place of the cartridge's Hall of Fame count, which stops at 255."""
    from .policies.collection import hunt_method
    count(host, snapshot, preparation.state if preparation else None, league_wins(snapshot, memory))
    collection = getattr(host.policy, 'collection', None)
    if preparation or collection is None:
        return []
    events = write_activity_rows(host, collection)
    if (watch := getattr(host, 'goal_watch', None)) is not None:
        # The read charged the goal that ran since the last decision, which the watch still holds.
        spare(host, watch, collection)
        tier = 'RACE' if (collection.project or {}).get('method') == 'marathon' else ''
        watch.observe(host.store, collection.project_key, tier, hunt=collection.hunt(),
                      place=getattr(snapshot, 'map', None), method=hunt_method(collection.project),
                      **watch.doing(getattr(host.policy, 'goal', None), ('collect_hunt',)))
    return events


def write_activity_rows(host, collection):
    """Write the progress rows a Red, Blue or Yellow ``collection`` queued and return its journal entries, less
    the Marathon rows a reload to a save taken during the race already wrote (policies.marathon.written). A
    checkpoint among them restarts the quiet stretch (stalls.raced)."""
    from .policies.marathon import written
    project = collection.project if (collection.project or {}).get('method') == 'marathon' else None
    rows = written(host.store, collection.take_activity_events(), project)
    return progress_events.drain(host.store, raced(host, rows))


def reported(host, snapshot, journal):
    """What follows a Gold, Silver or Crystal decision on ``host``, the live worker (Emulator._report_marathon)
    or a headless run (gen2/adapter.py), after its count: the Johto Marathon's start and finish go to
    ``journal`` and its checkpoint rows to progress_events. A row a reload to a save taken during the race
    already wrote is dropped (policies.marathon.written), and a checkpoint left restarts the quiet stretch
    (stalls.raced). Then, as after a Red, Blue or Yellow decision (decided), the search read's charge goes to
    the goal the watch still holds (spare) before the watch takes the goal now running."""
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
    """Count the frames this decision charged to the running hunt's budget as no quiet when its ``watch``
    saw a wild battle on the hunt's map within SHARE paces (progress_events.GoalWatch.healthy).
    ``collection`` is Red, Blue or Yellow's Collection or the Gold, Silver or Crystal policy, whose search
    read charged them (Collection.charged, gen2/collection.py observe_search). They go on ``host``'s
    PlayClock.exempt, which StallWatch, the quiet_unclimbed rung (Quiet), the progress ledger and the Gold,
    Silver and Crystal no-progress guard all read. Every other frame is quiet: a side trip, a hunt that is
    not healthy, and a hunt from the decision that finds it no longer healthy. Health is judged on spending
    decisions only. A charge is taken once, so a decision whose read charged nothing new spares nothing.

    A charge carries the key of the project it was charged to, that project's pace at the read (the frames
    from one wild battle on its map to the next) and its record, so a project the decision installs after it
    judges nothing. The watch judges by the last battle of the goal it holds, so a charge to any other
    project spares nothing. One hunt spares at most HUNT_CAP frames (allowance), counted on the record as
    the decision left it (live), and its own budget, three times its price, ends it before then (Gold,
    Silver and Crystal's standdown.spend, Red, Blue and Yellow's Kind.budget).

    A charge with no record is the walk between expeditions. It is no hunt, so no cap or budget bounds it, only
    the steps left to its return (GoalWatch.walking).

    Every frame up to this decision is then settled (PlayClock.settled): no decision to come spares one, so
    the quiet thresholds read up to it (progress_events.settled)."""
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

    The read charges the record it reads, and a build later in the decision may replace it with a copy, as
    each Gold, Silver or Crystal journey does with the postgame activity (gen2/postgame.py own). Every copy
    of a run shares its spec (GoalSpec.__copy__, GoalRun.replace), so the spec names the run, and the number
    and the cap land on the copy the state keeps whatever the decision copied. A record that is no goal run
    is its own copy."""
    spec = getattr(record, 'spec', None)
    if spec is not None:
        for run in collection.hunt_runs():
            if getattr(run, 'spec', None) is spec:
                return run
    return record


def allowance(clock, record, frames):
    """The part of ``frames`` the hunt kept as ``record`` may still spare, at most HUNT_CAP over its life.

    A hunt takes the next number from the PlayClock the first time it spares, and the PlayClock keeps what
    each of the newest KEPT_HUNTS numbers spared. A load rewinds neither (PlayClock.restore), and a save
    keeps the number in the record, so a hunt taken up again from an older save goes on from what it spared
    and a reload or a restart never refills it. The charge that reaches the cap marks the record
    ``capped``, and the hunt ends at its next read as at its budget. A number older than the kept ones
    left them with its count, so that hunt counts as capped and spares nothing, never as a new hunt."""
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
    """The help request of ``host``'s counters (Invariants.help) at its PlayClock frame, or None."""
    counters = getattr(host, 'invariants', None)
    return counters.help(host.play_clock.frames) if counters is not None else None


def note_climb(host, kind):
    """Note a recovery action of ``kind`` by ``host`` at its PlayClock frame (Quiet.climbed)."""
    counters = getattr(host, 'invariants', None)
    if counters is not None:
        counters.quiet.climbed(host.play_clock.frames, kind)


def note_progress(host):
    """Note durable progress that only ``host`` can judge, such as a better copy caught (Quiet.progress)."""
    counters = getattr(host, 'invariants', None)
    if counters is not None:
        counters.quiet.progress(host.play_clock.frames)


def achieved(host, reasons):
    """Note the ``reasons`` its Supervisor found in a reading of ``host`` (Supervisor.progressed). The
    durable ones end the quiet stretch, as they end the progress ledger's."""
    if durable(reasons):
        note_progress(host)


class Invariants:
    """The counters of one run. ``observe`` after each step returns the classes that just tripped, each
    once a run but task_repeat, whose four counters each trip on their own and again once their help
    window has passed (REARMED). ``tripped`` maps each tripped class to what last tripped it. ``acted`` is
    told of each recovery action (Quiet.climbed). A live worker's counters are ``supervised`` (Quiet).
    ``exempt`` reads the frames a healthy hunt spent from its budget, ``settled`` the frame a rung reads up
    to (Quiet)."""

    def __init__(self, generation, limits=None, acted=None, supervised=False, exempt=None, settled=None):
        self.generation, self.limits = generation, LIMITS[generation] if limits is None else limits
        self.windows = {metric: Window() for metric in ('pc_churn', 'goal_flap', 'task_repeat', 'trade_repeat')}
        self.windows['back_outs'] = Window(back_out_classes)
        self.task = Held(lambda a, b: a is b)
        self.phase = Held(lambda a, b: a == b)
        self.idle = Held(lambda a, b: a == b)
        self.quiet = Quiet(generation, supervised=supervised, exempt=exempt, settled=settled)
        self.quiet.acted = acted
        # Fed by the live worker (count), and kept over a reload, which is no progress.
        self.repeats = Repeats()
        # [picks, method] past the pick_repeat limit while the planner found the adventure finished, or while
        # its last draw offered only filler.
        self.finished = None
        self.only_filler = None
        self.names, self.tripped, self.stood = {}, {}, []
        self.when = {}   # The frame each class last tripped on.
        self.counter_when = {}   # The frame each counter last tripped on.
        self.eggs = 0   # Walk battles begun with the egg behind another member (look_egg).
        self.reset()

    def reset(self):
        """Forget the last reads. A reload restores the policy and the party, so its counts and stand-downs
        can go back, and the next observe starts from what it holds then. The windows and the quiet
        stretch are kept, since a reload is no progress."""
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
        """Whether counter ``metric`` may trip: a task_repeat counter not tripped in its help window, any
        other while its class has not tripped."""
        if metric in REARMED:
            return metric not in self.counter_when or self.frame - self.counter_when[metric] >= WINDOW
        return CLASSES[metric] not in self.tripped

    def trip(self, metric, message, found):
        self.tripped[CLASSES[metric]] = message
        self.when[CLASSES[metric]] = self.counter_when[metric] = self.frame
        found.append(CLASSES[metric])

    def help(self, frame):
        """The help request of the class that tripped last, its reason, its class as ``kind`` and the frame
        it tripped on as ``trip``, until 60 game minutes after it tripped. None when no class asks."""
        if not self.when:
            return None
        kind = max(self.when, key=self.when.get)
        if frame - self.when[kind] >= WINDOW:
            return None
        return {'reason': f'{REPEATED} {kind}: {self.tripped[kind]}.', 'kind': kind, 'trip': self.when[kind]}

    def observe(self, policy, snapshot, frame, trade=None, wins=None):
        """Count what the run did up to ``frame``. ``trade`` is the trade preparation's state, if one is
        under way, ``wins`` the run's League wins (count)."""
        found, self.frame = [], frame
        read = party_read(snapshot)
        self.look_party(snapshot, read, frame, found)
        self.look_stand_downs(policy, frame, found)
        if self.stood:
            self.quiet.climbed(frame, STAND_DOWN)
        menu, key = menu_task(policy)
        # Each battle turn begins a move or ball task, and the battle timeout already judges a battle. A running
        # hunt's own cast is its budget's to judge. A cast still held too long trips task_minutes.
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
            # The policy notes the screen, cause and goal of its last back-out, and the read adds the map. A
            # step backs out at most once, so a rise of more than one between reads counts under the last.
            noted = getattr(policy, 'backed_out', None)
            tag = None if noted is None else (*noted, getattr(snapshot, 'map_name', None))
            window = self.windows['back_outs']
            count = window.add(None, frame, backouts - self.backouts, tag)
            if self.over('back_outs', count):
                named = back_out_classes(window.events[None])
                self.trip('back_outs', f'{count} back-outs in 60 game minutes, more than {self.limits["back_outs"]}'
                          + (f': {named}' if named else ''), found)
            if self.generation == 2:
                # A Red, Blue or Yellow back-out is a B press, a Gold, Silver or Crystal one leaves a screen.
                self.quiet.climbed(frame, BACK_OUT)
        self.backouts = backouts
        if self.generation == 2:
            self.look_egg(policy, snapshot, found)
        self.look_quiet(snapshot, read is not None and getattr(snapshot, 'started', True), frame, found, wins)
        self.look_repeats(policy, found)
        self.look_idle(policy, snapshot, frame, found)
        return found

    def look_idle(self, policy, snapshot, frame, found):
        """Trip idle_finished once a finished adventure has had nothing to do past its limit in one stretch."""
        idle = idle_when_finished(self.generation, policy, snapshot)
        _, stretch = self.idle.look(idle or None, None, frame, idle)
        if stretch is not None and self.over('idle_minutes', stretch[1]):
            self.trip('idle_minutes', 'a finished adventure had nothing to do for more than '
                      f'{self.limits["idle_minutes"]:g} game minutes', found)

    def look_repeats(self, policy, found):
        """Trip pick_repeat once the picks with no excuse (Repeats.strikes) pass its limit. The draw that starts a
        pick excuses it when the planner found the adventure finished (its finished test,
        docs/design/finished-adventures.md section 2.e) or it offered only filler, the same state seen from the
        draw. While the last draw holds either excuse, the count of every pick past the limit is reported."""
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
        """Count a battle the training walk begins (its goal owns the lead as 'train', Goal.lead) while the
        trainee holds the Lucky Egg and the first member that can fight, the one the battle sends out, is
        another. The first read after a reload begins nothing."""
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
        ``quiet_unclimbed`` is the stretch counts, ``climb_minutes`` the longest a stretch went from its last
        climb to the progress that ended it, by that climb's kind, and ``quiet_minutes`` the longest stretch.
        ``pick_repeat`` is the most picks of one project since the last progress, by its method."""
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
        """What is reported and fails nothing, each as [picks, method]: ``finished``, the pick_repeat count past
        its limit while the planner found the adventure finished, and ``only_filler``, the same count while
        the last draw offered only filler."""
        return {name: list(value) for name, value in (('finished', self.finished), ('only_filler', self.only_filler))
                if value is not None}
