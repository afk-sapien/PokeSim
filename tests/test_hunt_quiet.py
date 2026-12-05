"""A healthy hunt holds the quiet lines at its budget end (docs/design/progress-and-recovery.md 4.3 item 3
and 4.5, the worker half of steps 4 and 5).

The worker's StallWatch, the quiet_unclimbed rung (invariants.Quiet) and the progress ledger read one end,
and the worker sends its alert and stall lines in its status, so the watchdog's no_progress reads the same
source (tests/test_watchdog.py). A hunt that stands down on its own budget after a healthy run decided to,
so each stretch starts again at the decision that reads its budget out (Collection.budget_out). A frame
past the end a decision read, with budget left, starts nothing.
"""
from contextlib import closing
from types import SimpleNamespace

from pokesim import progress_events
from pokesim.events import RunMemory
from pokesim.invariants import Invariants, attach, decided
from pokesim.runtime.ledger import ProgressLedger
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE, StallWatch
from pokesim.store import Store

# A hosted Seafoam hunt: its budget in frames, and the most frames its place prices one target met at.
BUDGET, PRICE = 553_217, 154_406
# The game minutes played after a healthy hunt's budget end, past the plain stall line of two game hours.
AFTER = 150


class Hunt:
    """A Red hunt as a decision reads it (invariants.decided): its key, the frames its budget has left, the
    frames it expects per target met (Collection.encounter_frames), its target, any species, and whether the
    decision spent its budget (Collection.spent_budget). Out of budget it stands down (Collection.budget_out),
    and a plain goal runs next. A ``price`` of None is a plain goal from the start. ``away`` is the first and
    last game minute of a support trip, or a visit that sets the hunt aside, when it meets nothing and its
    budget counts nothing. ``counted`` is the most frames one decision counts, as Collection counts at most
    120 a read. Several visits are a list of those pairs."""
    repeats = None

    def __init__(self, budget=BUDGET, price=PRICE, away=None, counted=None):
        self.budget, self.price, self.counted = budget, price, counted
        self.away = [away] if isinstance(away, tuple) else away or []
        self.frame = self.spent = 0
        self.spent_budget = self.budget_out = False
        self.project_key, self.project = ('hunt', {'method': 'surf'}) if price else ('walk', {'method': 'walk'})

    @property
    def hunting(self):
        return self.project_key == 'hunt'

    def searching(self, frame):
        return self.hunting and not any(first <= frame // MINUTE <= last for first, last in self.away)

    @property
    def remaining(self):
        return self.budget - self.spent if self.hunting else 0

    def encounter_frames(self):
        return self.price if self.hunting else None

    def hunt(self, snapshot):
        return (None, None) if self.hunting else None

    def take_activity_events(self):
        return []

    def decide(self, frame):
        delta, self.frame = frame - self.frame, frame
        self.spent_budget, self.budget_out = self.searching(frame), False
        if self.spent_budget:
            self.spent += min(delta, self.counted or delta)
            if self.spent >= self.budget:
                self.budget_out = True
                self.project_key, self.project = 'walk', {'method': 'walk'}


def worker(store, collection):
    """A live worker as Emulator wires it, its last progress at frame 0, where the goal began, and an
    autosave since, so the stretch keeps no fresh save until it starts again."""
    host = SimpleNamespace(store=store, policy=SimpleNamespace(collection=collection),
                           play_clock=SimpleNamespace(frames=0), invariants=Invariants(1), stall=StallWatch())
    store.clock = lambda: host.play_clock.frames
    attach(host, host.policy)
    host.supervisor = SimpleNamespace(ledger=ProgressLedger(store))
    host.stall.progress(0, 0.0)
    host.stall.fresh = False
    return host


SNAPSHOT = SimpleNamespace(party=(), in_battle=0, valid=True, started=True, money=0, map=1, x=1, y=1)


def play(tmp_path, collection, until, meet=None, alerts=False):
    """Play ``collection``'s goal at 1x pace for ``until`` game minutes, a decision each game minute with
    the guards' pass before it. A target is met every ``meet`` frames while it hunts. Returns the game
    minutes each line tripped at: the worker's stall (its capture and reload in place), a quiet_unclimbed
    rung, a progress ledger rung and, with ``alerts``, the watchdog's alert as it reads the worker's status.
    Also returns the host as play left it."""
    with closing(Store(tmp_path)) as store:
        host, trips, alerting = worker(store, collection), [], False
        decided(host, SNAPSHOT, RunMemory())
        ledger, quiet, stall = host.supervisor.ledger, host.invariants.quiet, host.stall
        rungs = [quiet.count, ledger.rung]
        for minute in range(1, until + 1):
            frame = host.play_clock.frames = minute * MINUTE
            stall.check(frame, frame / 60)
            if stall.capture_due(frame):
                trips.append((minute, 'stall'))
            if meet and collection.searching(frame) and frame // meet > (frame - MINUTE) // meet:
                progress_events.encounter(store, 1, b'\x00\x00')
            collection.decide(frame)
            decided(host, SNAPSHOT, RunMemory())
            ledger.look(SNAPSHOT)
            if quiet.count > rungs[0]:
                trips.append((minute, 'rung'))
            if ledger.rung > rungs[1]:
                trips.append((minute, 'ledger'))
            rungs = [quiet.count, ledger.rung]
            if alerts:
                # The watchdog's no_progress, as pokesim/app/watchdog.py reads the worker's status.
                now = stall.game_minutes(frame) >= stall.limits(frame)[0]
                if now and not alerting:
                    trips.append((minute, 'alert'))
                alerting = now
        return trips, host


# The game minute of the decision that reads the hunt's budget out, and the first game minute each plain
# line passes from there: an hour for the alert and two for the stall.
END = BUDGET // MINUTE
STOOD_DOWN = END + 1
ALERT_AFTER_END, STALL_AFTER_END = STOOD_DOWN + 60, STOOD_DOWN + 120


def test_a_healthy_seafoam_hunt_neither_stalls_nor_climbs_a_rung_until_two_game_hours_after_its_budget(tmp_path):
    """The Seafoam hunt meets its targets at the rate its place prices, so it plays its whole budget, two
    and a half game hours, with no stall, no reload and no rung. Its stand-down on its own budget is a
    decision, so nothing trips there either: each stretch starts again at the decision that reads the
    budget out, and the plain lines pass two game hours later, as for any goal."""
    trips, host = play(tmp_path, Hunt(), END + AFTER, meet=PRICE)
    assert trips == [(STALL_AFTER_END, 'stall'), (STALL_AFTER_END, 'ledger')]
    # The guards' pass past the budget end runs before the stand-down decision and holds. The decision
    # starts each stretch again, with a fresh save to keep.
    assert host.stall.frame == host.invariants.quiet.since == host.supervisor.ledger.since == STOOD_DOWN * MINUTE
    assert host.supervisor.ledger.began == 'hunt' and host.stall.fresh


def test_a_frame_past_the_hunts_end_with_budget_left_starts_nothing_again(tmp_path):
    """Collection counts at most 120 frames a read, so play can pass the end a decision read while budget
    is left. Only the hunt's own verdict, its budget out, starts the stretch again. A hunt with 20 game
    minutes of budget that counts half of each minute ends its hold at minute 39, where the guards pass, and
    reads its budget out a decision later. At 39 nothing starts again and no fresh save is kept."""
    hunt = Hunt(budget=20 * MINUTE, price=4 * MINUTE, counted=MINUTE // 2)
    trips, host = play(tmp_path, hunt, 39, meet=4 * MINUTE, alerts=True)
    assert trips == [] and hunt.hunting and not host.stall.fresh
    assert host.stall.frame == host.invariants.quiet.since == host.supervisor.ledger.since == 0
    assert host.stall.ends == host.invariants.quiet.ends == host.supervisor.ledger.ends == 39 * MINUTE + MINUTE // 2


def test_a_healthy_hunt_sends_its_end_as_the_lines_in_force(tmp_path):
    """The status says what is in force: a healthy hunt with 20 game minutes of budget left, 10 minutes
    into its stretch, sends 30 minutes for the alert and the stall, not the plain hour and two."""
    _, host = play(tmp_path, Hunt(budget=30 * MINUTE, price=10 * MINUTE), 10, meet=10 * MINUTE)
    assert host.stall.limits(10 * MINUTE) == (30.0, 30.0)


def test_the_worker_sends_a_healthy_hunts_budget_end_as_both_lines(tmp_path):
    """The status a healthy hunt sends holds the watchdog's alert at the budget end, and once the hunt
    stands down the plain hour from there."""
    trips, _ = play(tmp_path, Hunt(), END + AFTER, meet=PRICE, alerts=True)
    assert trips == [(ALERT_AFTER_END, 'alert'), (STALL_AFTER_END, 'stall'), (STALL_AFTER_END, 'ledger')]


# The game minute a healthy Seafoam hunt, 100 quiet game minutes in, leaves its search for a side visit.
LEAVES = 100


def test_a_short_side_visit_from_a_healthy_hunt_trips_nothing(tmp_path):
    """A support trip, or a visit that sets the hunt aside, spends no budget, so an end read there would
    move a frame forward each frame and never arrive. Its lines are the plain ones from the frame the visit
    began. A 5 game minute heal from a healthy hunt 100 quiet game minutes in is no alert, and the hold at
    the budget end returns when the hunt spends again."""
    hunt = Hunt(away=(LEAVES, LEAVES + 4))
    trips, host = play(tmp_path, hunt, 200, meet=PRICE, alerts=True)
    assert trips == []
    assert host.stall.frame == host.invariants.quiet.since == host.supervisor.ledger.since == (END + 6) * MINUTE


def test_a_stuck_side_visit_from_a_healthy_hunt_alerts_an_hour_after_it_began_and_stalls_at_two(tmp_path):
    """The same visit stuck: the watchdog alerts 60 game minutes after the visit began, and the stall and a
    ledger rung come 120 after, never sooner than the plain lines from the stretch start."""
    trips, host = play(tmp_path, Hunt(away=(LEAVES, 10_000)), LEAVES + 130, meet=PRICE, alerts=True)
    assert trips == [(LEAVES + 60, 'alert'), (LEAVES + 120, 'stall'), (LEAVES + 120, 'ledger')]
    assert host.stall.frame == host.invariants.quiet.since == host.supervisor.ledger.since == 0
    assert host.stall.limits(LEAVES * MINUTE) == (LEAVES + 60, LEAVES + 120)
    # A restart keeps where the visit began: the stall watch, the ledger and the goal watch save it, and the
    # next decision gives it to the quiet rung again.
    assert host.stall.state_dict()['visit'] == host.supervisor.ledger.state()['visit'] == LEAVES * MINUTE
    assert host.invariants.quiet.visit == host.goal_watch.visit == LEAVES * MINUTE


def test_side_visits_with_no_hunt_frame_between_are_one_visit(tmp_path):
    """A heal, then a release that sets the hunt aside, with no hunt frame between, is one visit: the lines
    run from the heal's start, so switching from one to the other does not start them again."""
    hunt = Hunt(away=[(LEAVES, LEAVES + 4), (LEAVES + 5, 10_000)])
    trips, _ = play(tmp_path, hunt, LEAVES + 70, meet=PRICE, alerts=True)
    assert trips == [(LEAVES + 60, 'alert')]


def test_a_side_visit_after_a_hunt_that_was_not_healthy_keeps_the_plain_lines(tmp_path):
    """Only a healthy hunt's visit has its own lines. A hunt that met no target keeps the plain lines from
    the stretch start, away or not."""
    trips, _ = play(tmp_path, Hunt(away=(30, 10_000)), 150, alerts=True)
    assert trips == PLAIN


# Each run below plays two and a half game hours, inside the Seafoam budget.
PLAIN = [(60, 'alert'), (120, 'stall'), (120, 'ledger')]


def test_a_hunt_that_meets_no_target_keeps_the_plain_lines(tmp_path):
    assert play(tmp_path, Hunt(), 150, alerts=True)[0] == PLAIN


def test_a_hunt_under_a_quarter_of_its_expected_rate_keeps_the_plain_lines(tmp_path):
    """A target every 100,000 frames where the place prices one every 20,000 is a fifth of the rate."""
    assert play(tmp_path, Hunt(price=20_000), 150, meet=100_000, alerts=True)[0] == PLAIN


def test_a_plain_goal_alerts_at_an_hour_of_play_and_stalls_at_two(tmp_path):
    assert play(tmp_path, Hunt(price=None), 150, alerts=True)[0] == PLAIN
