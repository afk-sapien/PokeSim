"""Walk targets that had no route, so the goal picker leaves them for a while.

Nothing reloads, since a reload replays the same missing route after a full stall timeout. ``now`` is in
PlayClock frames.
"""
from .monitor import Backoff, Monitor

# Name of the table of failed attempts inside the monitor's saved state.
ATTEMPTS = 'no_route'
# The first wait is a game minute, so a route a person only closed for a moment comes back soon.
FRAMES = Backoff(3600, doublings=4)
# Attempts remembered, oldest dropped first.
REMEMBERED = 32


def key(goal, place, targets):
    if len(targets) == 1:
        return f'route:{goal}:{place}:{targets[0][-2]},{targets[0][-1]}'
    return f'route:{goal}:{place}'


class NoRoute:
    def __init__(self, state, backoff):
        self.monitor = Monitor(state, backoff)

    def record(self, goal, place, targets, now, origin=None, progress=None, opens=None):
        """Record a failed walk and return when it may be tried again.

        ``origin`` is the map the walk stood on and ``progress`` how far the story was then. ``opens`` is
        when a way closed only for a moment opens, which ends the wait early.
        """
        name = key(goal, place, targets)
        until = self.monitor.stand_down(name, now)
        if opens is not None:
            until = min(until, opens)
        rows = self.monitor.rows(ATTEMPTS)
        rows.pop(name, None)
        rows[name] = {'goal': goal, 'map': place, 'targets': [list(target) for target in targets[:8]],
                      'origin': origin, 'at': now, 'until': until, 'progress': progress}
        for old in list(rows)[:-REMEMBERED]:
            del rows[old]
            self.monitor.clear(old)
        return until

    def waiting(self, goal, place, targets, now):
        name = key(goal, place, targets)
        row = self.monitor.rows(ATTEMPTS).get(name)
        return bool(targets) and self.monitor.standing_down(name, now) and (row is None or now < row['until'])

    def goal_waiting(self, goal, now):
        """Whether a walk to ``goal``, to any of its places, still waits."""
        return any(row['goal'] == goal and now < row['until'] for row in self.attempts())

    def walled(self, goal, place, targets, progress):
        """Whether the walk last failed with the story still at ``progress``. A wall such as a crowd at a door
        stays until the story moves."""
        row = self.monitor.rows(ATTEMPTS).get(key(goal, place, targets))
        return row is not None and row.get('progress') == progress

    def attempts(self):
        """Oldest first."""
        return list(self.monitor.rows(ATTEMPTS).values())
