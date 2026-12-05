"""A frame a healthy hunt spends from its budget is no quiet (docs/design/progress-and-recovery.md 4.3.1).

Each decision that charges the running hunt's budget (Collection.charged) adds those frames to the
PlayClock's exempt count while the hunt meets its targets at a quarter of the expected rate or better
(invariants.spare). Every other frame is quiet. The worker's StallWatch, the quiet_unclimbed rung
(invariants.Quiet) and the progress ledger all read that one count, so the watchdog's no_progress, which
reads the worker's quiet minutes (tests/test_watchdog.py), alerts at 60 quiet game minutes and the stall
comes at 120.
"""
from contextlib import closing
from types import SimpleNamespace

from pokesim import progress_events
from pokesim.events import RunMemory
from pokesim.invariants import Invariants, attach, decided, note_climb, spare
from pokesim.play_clock import PlayClock
from pokesim.runtime.ledger import ProgressLedger
from pokesim.stalls import ALERT_GAME_MINUTES, FRAMES_PER_GAME_MINUTE as MINUTE, worker_watch
from pokesim.store import Store
from test_progress_events import held

# A hosted Seafoam hunt: its budget in frames, and the most frames its place prices one target met at.
BUDGET, PRICE = 553_217, 154_406


class Hunt:
    """A Red hunt as a decision reads it (invariants.decided): its key, the frames its budget has left, the
    frames it expects per target met (Collection.encounter_frames), its target, any species, and the frames
    the decision charged to its budget with its key and price (Collection.charged). Out of budget it stands
    down and a plain goal runs next, as Collection ends the project in the read that spends the budget. A
    ``price`` of None is a
    plain goal from the start. ``away`` is the first and last game minute of a support trip, or a visit that
    sets the hunt aside, when it meets nothing and its budget counts nothing. Several are a list of those
    pairs."""
    repeats = None

    def __init__(self, budget=BUDGET, price=PRICE, away=None):
        self.budget, self.price = budget, price
        self.away = [away] if isinstance(away, tuple) else away or []
        self.frame = self.spent = 0
        self.charged = None
        self.project_key, self.project = ('hunt', {'method': 'surf'}) if price else ('walk', {'method': 'walk'})

    @property
    def hunting(self):
        return self.project_key == 'hunt'

    def searching(self, frame):
        return self.hunting and not any(first <= frame // MINUTE <= last for first, last in self.away)

    def encounter_frames(self):
        return self.price if self.hunting else None

    def hunt(self, snapshot):
        return (None, None) if self.hunting else None

    def take_activity_events(self):
        return []

    def decide(self, frame):
        delta, self.frame = frame - self.frame, frame
        spent = delta if self.searching(frame) else 0
        self.spent += spent
        self.charged = (spent, self.project_key, self.encounter_frames()) if spent else None
        if self.hunting and self.spent >= self.budget:
            self.project_key, self.project = 'walk', {'method': 'walk'}


def worker(store, collection):
    """A live worker as Emulator wires it, its last progress at frame 0, where the goal began, and an
    autosave since, so the stretch keeps no fresh save until it starts again."""
    host = SimpleNamespace(store=store, policy=SimpleNamespace(collection=collection), play_clock=PlayClock())
    store.clock = lambda: host.play_clock.frames
    store.exempt = lambda: host.play_clock.exempt
    store.settled = lambda: host.play_clock.settled
    host.invariants = Invariants(1, exempt=store.exempt, settled=lambda frame: progress_events.settled(store, frame))
    host.stall = worker_watch(store)
    attach(host, host.policy)
    host.supervisor = SimpleNamespace(ledger=ProgressLedger(store))
    host.stall.progress(0, 0.0)
    host.stall.fresh = False
    return host


SNAPSHOT = SimpleNamespace(party=(), in_battle=0, valid=True, started=True, money=0, map=1, x=1, y=1)


def play(tmp_path, collection, until, meet=None, meet_until=None):
    """Play ``collection``'s goal at 1x pace for ``until`` game minutes, a decision each game minute with
    the guards' pass before it. A target is met every ``meet`` frames while it hunts, up to game minute
    ``meet_until`` when given. Returns the game minutes each line tripped at: the watchdog's alert as it
    reads the worker's status, the worker's stall (its capture), a quiet_unclimbed rung and a progress
    ledger rung. Also returns the host as play left it."""
    with closing(Store(tmp_path)) as store:
        host, trips, alerting = worker(store, collection), [], False
        ledger, quiet, stall = host.supervisor.ledger, host.invariants.quiet, host.stall
        decided(host, SNAPSHOT, RunMemory())
        ledger.look(SNAPSHOT)
        rungs = [quiet.count, ledger.rung]
        for minute in range(1, until + 1):
            frame = host.play_clock.frames = minute * MINUTE
            stall.check(frame, frame / 60)
            # The watchdog's no_progress, as pokesim/app/watchdog.py reads the worker's status.
            now = stall.game_minutes(frame) >= ALERT_GAME_MINUTES
            if now and not alerting:
                trips.append((minute, 'alert'))
            alerting = now
            if stall.capture_due(frame):
                trips.append((minute, 'stall'))
            meeting = meet and (meet_until is None or minute <= meet_until)
            if meeting and collection.searching(frame) and frame // meet > (frame - MINUTE) // meet:
                progress_events.encounter(store, 1, b'\x00\x00')
            collection.decide(frame)
            decided(host, SNAPSHOT, RunMemory())
            ledger.look(SNAPSHOT)
            if quiet.count > rungs[0]:
                trips.append((minute, 'rung'))
            if ledger.rung > rungs[1]:
                trips.append((minute, 'ledger'))
            rungs = [quiet.count, ledger.rung]
        return trips, host


def quiet(host):
    """The worker's quiet game minutes now, as its status sends them."""
    return host.stall.game_minutes(host.play_clock.frames)


def lines(start, before=0):
    """The plain lines of a stretch whose quiet counts on from ``before`` game minutes at game minute
    ``start``: the alert at 60 quiet game minutes, and the stall and a ledger rung at 120. The guards' pass
    runs before the minute's decision and reads up to the last one's frame (progress_events.settled), so
    the alert and the stall trip at the pass after their line. The ledger reads after the decision."""
    line = start - before
    return [(line + 61, 'alert'), (line + 120, 'ledger'), (line + 121, 'stall')]


# A cheap hunt that meets a target every 5 game minutes, as its place expects. Its first 4 game minutes
# met none, so they were not healthy and count.
CHEAP = dict(price=5 * MINUTE)
FIRST = 4
# The game minute of a healthy hunt's last decision on its search before a side trip.
LEAVES = 100


def test_a_healthy_hunt_counts_only_the_minutes_before_its_first_target(tmp_path):
    trips, host = play(tmp_path, Hunt(**CHEAP), 150, meet=5 * MINUTE)
    assert trips == [] and quiet(host) == FIRST
    assert host.play_clock.exempt == (150 - FIRST) * MINUTE


def test_a_healthy_seafoam_hunt_plays_its_budget_and_the_plain_lines_go_on_after_it_stands_down(tmp_path):
    """The Seafoam hunt meets its targets at the rate its place prices, so it plays its whole budget, two
    and a half game hours, with no alert, stall or rung. Its 42 game minutes before the first target count.
    The read that spends its budget ends the hunt and is judged at the hunt's own rate, so it counts as no
    quiet. The stand-down starts nothing, and the walk after it counts on from there."""
    first = PRICE // MINUTE
    stood_down = BUDGET // MINUTE + 1
    trips, host = play(tmp_path, Hunt(), stood_down + 120, meet=PRICE)
    assert trips == lines(stood_down, before=first)
    assert host.stall.frame == host.invariants.quiet.since == host.supervisor.ledger.since == 0


def test_a_short_side_trip_from_a_healthy_hunt_trips_nothing(tmp_path):
    """A 5 game minute heal from a healthy hunt 100 game minutes in counts its 5 minutes and no more."""
    trips, host = play(tmp_path, Hunt(**CHEAP, away=(LEAVES + 1, LEAVES + 5)), LEAVES + 30, meet=5 * MINUTE)
    assert trips == [] and quiet(host) == FIRST + 5


def test_a_stuck_side_trip_from_a_healthy_hunt_alerts_an_hour_after_it_began_and_stalls_at_two(tmp_path):
    """The same trip stuck: the watchdog alerts 60 game minutes after it began, less the hunt's minutes
    before its first target, and the stall and a ledger rung come at 120."""
    trips, host = play(tmp_path, Hunt(**CHEAP, away=(LEAVES + 1, 10_000)), LEAVES + 130, meet=5 * MINUTE)
    assert trips == lines(LEAVES, before=FIRST)
    assert host.stall.frame == host.invariants.quiet.since == host.supervisor.ledger.since == 0


def test_a_heal_then_a_release_with_no_hunt_frame_between_count_as_one_stretch(tmp_path):
    hunt = Hunt(**CHEAP, away=[(LEAVES + 1, LEAVES + 5), (LEAVES + 6, 10_000)])
    trips, _ = play(tmp_path, hunt, LEAVES + 70, meet=5 * MINUTE)
    assert trips == lines(LEAVES, before=FIRST)[:1]


def test_a_hunt_that_meets_no_target_counts_every_frame(tmp_path):
    trips, host = play(tmp_path, Hunt(), 150)
    assert trips == lines(0) and host.play_clock.exempt == 0


def test_a_hunt_under_a_quarter_of_its_expected_rate_counts_every_frame(tmp_path):
    """A target every 100,000 frames where the place prices one every 20,000 is a fifth of the rate."""
    assert play(tmp_path, Hunt(price=20_000), 150, meet=100_000)[0] == lines(0)


def test_a_plain_goal_alerts_at_an_hour_of_play_and_stalls_at_two(tmp_path):
    assert play(tmp_path, Hunt(price=None), 150)[0] == lines(0)


def test_a_hunt_that_turns_unhealthy_counts_from_that_decision_on(tmp_path):
    """A hunt that met one target in 5 game minutes is healthy until 20 game minutes from its start, a
    quarter of its rate. From the decision at minute 21 every frame counts, on top of its first 4."""
    trips, _ = play(tmp_path, Hunt(**CHEAP), 150, meet=5 * MINUTE, meet_until=5)
    assert trips == lines(20, before=FIRST)


def test_a_hunt_that_spends_its_budget_on_the_first_decision_back_from_a_trip_raises_nothing_by_itself(tmp_path):
    """The hunt spends 29 of its 30 game minutes, goes on a 10 game minute trip and spends the last on the
    first decision back, at minute 40, a read that ends the hunt and is judged at the hunt's own rate. The
    stand-down raises nothing: the walk after it counts on from the 14 quiet game minutes it had."""
    hunt = Hunt(budget=30 * MINUTE, away=(30, 39), **CHEAP)
    trips, host = play(tmp_path, hunt, 150, meet=5 * MINUTE)
    assert not hunt.hunting and host.play_clock.exempt == (30 - FIRST) * MINUTE
    assert trips == lines(40, before=FIRST + 10)


def test_a_guard_between_decisions_counts_no_frame_the_next_decision_spares(tmp_path):
    """The guards run after each action, before the next decision reads the frames it charged
    (game_loop.act). Ten frames under the lines, a healthy hunt plays 12 more: every threshold reads the
    frame of the last decision that ran spare, so the guards capture nothing and climb no rung, and the
    decision spares the 12 frames, which leaves the stretch ten frames under the lines."""
    line = 120 * MINUTE
    with closing(Store(tmp_path)) as store:
        hunt = Hunt(**CHEAP)
        host = worker(store, hunt)
        ledger, quiet, stall = host.supervisor.ledger, host.invariants.quiet, host.stall
        decided(host, SNAPSHOT, RunMemory())
        ledger.look(SNAPSHOT)
        # A stretch that charged nothing up to ten frames under the lines, then a healthy hunt.
        host.play_clock.frames = hunt.frame = line - 10
        decided(host, SNAPSHOT, RunMemory())
        ledger.look(SNAPSHOT)
        host.goal_watch.key, host.goal_watch.found, host.goal_watch.began = 'hunt', 200, 0
        host.play_clock.frames = frame = line + 2
        # The guards' pass after the action, a recovery action among them, and a snapshot's ledger read.
        assert stall.check(frame, frame / 60) is None and not stall.capture_due(frame)
        assert stall.game_minutes(frame) == 119
        note_climb(host, 'reload')
        ledger.look(SNAPSHOT)
        assert (quiet.rung, ledger.rung) == (0, 0)
        hunt.decide(frame)
        decided(host, SNAPSHOT, RunMemory())
        ledger.look(SNAPSHOT)
        assert host.play_clock.exempt == 12 and stall.counted(frame) == line - 10
        assert not stall.stalled(frame) and (quiet.rung, ledger.rung) == (0, 0)


def test_a_guard_reads_no_more_than_one_read_behind_where_no_decision_spares(tmp_path):
    """A trade preparation's decisions run no spare (invariants.decided), and one read charges at most
    progress_events.READ_FRAMES. So a threshold never reads further back than that, and a stretch with no
    sparing decision trips its lines as before."""
    with closing(Store(tmp_path)) as store:
        host = worker(store, Hunt(price=None))
        decided(host, SNAPSHOT, RunMemory())
        frame = host.play_clock.frames = 121 * MINUTE
        decided(host, SNAPSHOT, RunMemory(), preparation=SimpleNamespace(state=None))
        assert host.stall.capture_due(frame)
        assert host.stall.counted(frame) == frame - progress_events.READ_FRAMES


def healthy_watch(key):
    """A host at game minute 10 and a goal watch on the hunt ``key``, which met 3 targets since frame 0."""
    host = SimpleNamespace(play_clock=PlayClock())
    host.play_clock.frames = 10 * MINUTE
    watch = progress_events.GoalWatch()
    watch.key, watch.found, watch.began = key, 3, 0
    return host, watch


def test_a_charge_is_judged_at_the_rate_of_the_hunt_it_was_charged_to():
    """The read that spends a hunt's last budget ends it, and the next goal can be running before spare reads
    the charge. The charge keeps its hunt's key and price from the read (Collection.charged), so the next
    goal's price, or its lack of one, judges nothing."""
    host, watch = healthy_watch('hunt')
    collection = SimpleNamespace(charged=(MINUTE, 'hunt', 5 * MINUTE), project_key='walk',
                                 encounter_frames=lambda: None)
    spare(host, watch, collection)
    assert host.play_clock.exempt == MINUTE and collection.charged is None
    # A charge is taken once.
    spare(host, watch, collection)
    assert host.play_clock.exempt == MINUTE


def test_a_charge_to_a_hunt_the_watch_does_not_hold_spares_nothing():
    """The watch judges by the rate of the hunt it holds, so another hunt's charge, even one priced as
    healthy, spares nothing."""
    host, watch = healthy_watch('hunt:a')
    spare(host, watch, SimpleNamespace(charged=(MINUTE, 'hunt:b', 5 * MINUTE)))
    assert host.play_clock.exempt == 0


def test_a_new_hunts_charge_spares_nothing_while_a_busy_database_keeps_the_old_one_in_the_watch(tmp_path):
    """While the database is busy the watch keeps the old goal and its rate (GoalWatch.observe), so the new
    hunt's charges count as quiet until the watch takes it, and from then on by its own rate."""
    with closing(Store(tmp_path)) as store:
        store.clock = lambda: 10 * MINUTE
        host, watch = healthy_watch('hunt:a')
        with held(store):
            watch.observe(store, 'hunt:b')
        assert watch.key == 'hunt:a'
        spare(host, watch, SimpleNamespace(charged=(MINUTE, 'hunt:b', 5 * MINUTE)))
        assert host.play_clock.exempt == 0
        watch.observe(store, 'hunt:b')
        spare(host, watch, SimpleNamespace(charged=(MINUTE, 'hunt:b', 5 * MINUTE)))
        assert watch.key == 'hunt:b' and host.play_clock.exempt == 0
