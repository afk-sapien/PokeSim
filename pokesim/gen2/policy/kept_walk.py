"""When a walk goes on under the goal the plan gave it, without asking the plan again.

The plan used to be asked on every step of a walk and nearly always gave the goal it gave the step before.
This is the one place that decides when it is asked. A decision that reads something new to choose its goal
adds what it reads to ``read``.
"""
from __future__ import annotations

from ...planning.monitor import SPENT
from ..collection import time_of_day, weekday

# The longest walk on one answer, in PlayClock frames (10 seconds of play). It bounds how late the walk sees
# a change that ``read`` does not name, such as a wait that runs out on the clock.
LONGEST = 600
# The parts of the snapshot the plan chooses by.
SNAPSHOT = ('map', 'party', 'stored', 'items', 'pockets', 'money', 'coins', 'event_flags', 'owned', 'seen', 'egg_ready',
            'roamers')
# What the app and trading partners ask of the policy.
REQUESTS = ('demand', 'pin', 'returned', 'peer_supply', 'peers')


def beside(policy, snapshot, goal):
    """Where the people and things at the goal's tile stand: the ones within two tiles of it, which is as far
    as a talk over a counter reaches, and the ones whose place in the map data is, wherever they are now."""
    objects = getattr(snapshot, 'objects', ())
    if goal is None or not objects or policy.data.map_ids.get(goal.map_name) != snapshot.map:
        return set()
    homes = policy.data.maps[snapshot.map]['objects']

    def near(x, y):
        return abs(x - goal.x) + abs(y - goal.y) <= 2
    return {(index, x, y) for index, x, y in objects
            if near(x, y) or 0 < index <= len(homes) and near(homes[index - 1]['x'], homes[index - 1]['y'])}


def read(policy, snapshot, mem, goal):
    """What the plan chose ``goal`` by, as it stands now. A search writes its spent budget on every step, so the
    budgets are left out: one that runs out stands its goal down, which is in the tables."""
    errand = policy.trip.goal
    return ([getattr(snapshot, name, None) for name in SNAPSHOT], [getattr(policy, name, None) for name in REQUESTS],
            beside(policy, snapshot, goal), time_of_day(mem), weekday(mem),
            None if errand is None else errand.key, dict(policy.completed),
            {name: dict(table) for name, table in policy.monitor_tables.items() if name != SPENT})


class KeptWalk:
    """The plan's last answer and the walk under it. Never saved."""

    def __init__(self):
        self.goal = self.seen = self.walk = None
        self.asked, self.settled = 0, False

    def answered(self, policy, snapshot, mem, goal):
        """Note the plan's answer. One that differs from the answer before is asked for once more, since the
        asking itself may have moved the plan on."""
        self.settled, self.goal = goal == self.goal, goal
        self.asked, self.seen = policy.clock, read(policy, snapshot, mem, goal) if self.settled else None

    def walked(self, policy, snapshot):
        """Note that this step walks a route, the only kind of step the next one may go on from."""
        self.walk = policy.decisions, (snapshot.x, snapshot.y)

    def goes_on(self, policy, snapshot, mem):
        """Whether this step walks on under the goal of the step before (``policy.under``)."""
        goal = policy.under
        if goal is None or not self.settled or self.walk is None:
            return False
        (decision, before), here = self.walk, (snapshot.x, snapshot.y)
        # A battle, a menu or a talk came between, or the step did not move because something blocked it.
        if decision != policy.decisions - 1 or here == before:
            return False
        # A release is judged again on every step until it is done.
        if goal.key == 'collection_release' or policy.clock - self.asked >= LONGEST:
            return False
        if here == (goal.x, goal.y) and policy.constant(snapshot) == goal.map_name:
            return False
        return self.seen == read(policy, snapshot, mem, self.goal)
