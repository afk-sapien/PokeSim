"""When a walk goes on under the goal the plan gave it, without asking the plan again.

A decision that reads something new to choose its goal must add it to ``read``.
"""
from __future__ import annotations

from ...planning.monitor import SPENT
from ..collection import time_of_day, weekday
from ..requests import queue

# PlayClock frames (10 seconds). Bounds how late a walk sees a change ``read`` does not name, such as an expired wait.
LONGEST = 600
SNAPSHOT = ('map', 'party', 'stored', 'items', 'pockets', 'money', 'coins', 'event_flags', 'owned', 'seen', 'egg_ready',
            'roamers')
# What the app and trading partners ask of the policy.
REQUESTS = ('demand', 'returned', 'peer_supply', 'peers')


def beside(policy, snapshot, goal):
    """The objects within two tiles of the goal, the reach of a talk over a counter, now or in the map data."""
    objects = getattr(snapshot, 'objects', ())
    if goal is None or not objects or policy.data.map_ids.get(goal.map_name) != snapshot.map:
        return set()
    homes = policy.data.maps[snapshot.map]['objects']

    def near(x, y):
        return abs(x - goal.x) + abs(y - goal.y) <= 2
    return {(index, x, y) for index, x, y in objects
            if near(x, y) or 0 < index <= len(homes) and near(homes[index - 1]['x'], homes[index - 1]['y'])}


def read(policy, snapshot, mem, goal):
    """What the plan chose ``goal`` by, as it stands now. Spent budgets change on every step, so they are left
    out. One that runs out shows as a stand-down in the other tables."""
    errand = policy.trip.goal
    return ([getattr(snapshot, name, None) for name in SNAPSHOT], [getattr(policy, name, None) for name in REQUESTS],
            [row.id for row in queue(policy)], beside(policy, snapshot, goal), time_of_day(mem), weekday(mem),
            None if errand is None else errand.key, dict(policy.completed),
            {name: dict(table) for name, table in policy.monitor_tables.items() if name != SPENT})


class KeptWalk:
    """The plan's last answer and the walk under it. Never saved."""

    def __init__(self):
        self.goal = self.seen = self.walk = None
        self.asked, self.settled = 0, False

    def answered(self, policy, snapshot, mem, goal):
        """Note the plan's answer. It settles once given twice, since asking may itself move the plan on."""
        self.settled, self.goal = goal == self.goal, goal
        self.asked, self.seen = policy.clock, read(policy, snapshot, mem, goal) if self.settled else None

    def walked(self, policy, snapshot):
        """Note the step the walk leaves a tile on. Another press on the same tile is no new step."""
        here = snapshot.x, snapshot.y
        if self.walk is None or self.walk[1] != here:
            self.walk = policy.decisions, here

    def goes_on(self, policy, snapshot, mem, release):
        """Whether this step walks on under the goal of the step before (``policy.under``). ``release`` is what is left of
        the release visit under way."""
        goal = policy.under
        if goal is None or not self.settled or self.walk is None:
            return False
        (decision, before), here = self.walk, (snapshot.x, snapshot.y)
        # One step may turn on its tile, or wait where no path starts, as on ice. After two, something is in the way.
        if policy.decisions - decision > 1 + (here != before):
            return False
        if (policy.clock - self.asked >= LONGEST or here == (goal.x, goal.y) and policy.constant(snapshot) == goal.map_name
                or self.seen != read(policy, snapshot, mem, self.goal)):
            return False
        # The plan does not give this goal, so it ends when nothing is left to release.
        return goal.key != 'collection_release' or release is not None
