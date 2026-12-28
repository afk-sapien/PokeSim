"""Persist postgame priorities and outcomes across expeditions and restarts.

The outcomes ride in the policy's save. The stand-downs and spent frames live in the supervisor's
tables (runtime.supervision.Tables), so a reload keeps them, and their times are PlayClock frames.
"""
from copy import deepcopy

from ..planning import arbiter
from ..planning.monitor import STAND_DOWNS, STOOD_DOWN, Backoff, Monitor
from ..runtime.supervision import Tables


def category(project):
    if project.get('legendary'):
        return 'legendary'
    from .kinds import rules
    return rules(project['method']).category


def new_entry(project):
    """True when finishing the project registers a species the Pokédex does not have yet."""
    kind = category(project)
    if kind == 'legendary':
        return not project.get('repeat') or bool(project.get('needed_capture'))
    if kind == 'evolution':
        return not project.get('upgrade_evolution')
    return kind == 'collection' and (not project.get('repeat') or bool(project.get('needed_capture')))


# PlayClock frames a project that stood down waits, about 17 game minutes, doubled for each stand-down in a
# row. One that made some progress waits the base only.
RETRY = Backoff(60000, doublings=3)
# Keys the monitor remembers, oldest dropped first.
REMEMBERED = 128


class AdventureDirector:
    def __init__(self):
        self.outcomes = []
        self.completed = {}
        self.attach(Tables())

    def attach(self, tables):
        """Keep the stand-downs and spent frames in ``tables``, which Store.attach hands the policy."""
        self.progress = tables
        self.monitor = Monitor(tables, RETRY)

    def summary(self):
        return deepcopy({'outcomes': self.outcomes, 'completed': self.completed})

    def state_dict(self, clock=0):
        """The summary, and a copy of the tables with the frame they count on, for a run that starts from the save
        with no tables, as a scenario replay does."""
        return {**self.summary(), 'progress_clock': self.progress.now(clock),
                'progress': deepcopy({name: table for name, table in self.progress.items() if table})}

    def load(self, data, elapsed=0, attempts=None):
        """Take a save's outcomes, and its stand-downs only when there are none yet.

        An older save times its tables on the collection's ``elapsed`` frames, and the oldest holds only
        ``attempts`` retry times. Returns True when there were no tables, so the caller may take the save's
        budget figures as well.
        """
        self.outcomes = deepcopy(data.get('outcomes', []))[-24:]
        self.completed = dict(data.get('completed', {}))
        progress = data.get('progress')
        if not isinstance(progress, dict):
            # An older save kept only the failure counts, with its retry times in the collection.
            progress = {STAND_DOWNS: dict(data.get('failures', {}))}
        progress = deepcopy(progress)
        counts = progress.get(STAND_DOWNS) or {}
        for key, deadline in (attempts or {}).items():
            if deadline > elapsed:
                progress.setdefault(STOOD_DOWN, {})[key] = deadline - RETRY.wait(counts.get(key, 0))
        if not self.progress.adopt(progress, data.get('progress_clock', elapsed)):
            return False
        self.trim()
        return True

    def trim(self):
        self.monitor.trim(REMEMBERED)

    def waiting(self, key, clock):
        """``clock`` is a PlayClock frame."""
        return self.monitor.standing_down(key, clock)

    def forget_expired(self, clock):
        """Drop retry times that have passed. The counts stay, so the next stand-down still doubles."""
        self.monitor.expire(clock)

    @staticmethod
    def select(candidates, projects, pinned=None):
        """The project the utility arbiter picks from ``candidates``, or None.

        ``projects`` maps each candidate's key to its project. ``pinned`` is the key a manager set as the next
        activity.
        """
        pick = arbiter.choose(candidates, pinned=pinned)
        return None if pick is None else projects[pick.key]

    def finish(self, project, clock, success, reason, progressed=False, failure=None):
        """Record how ``project`` ended. One that did not succeed stands down (RETRY)."""
        key = project.get('key', project['method'])
        kind = category(project)
        if success:
            self.completed[kind] = self.completed.get(kind, 0) + 1
        if success or progressed and new_entry(project):
            self.monitor.clear(key)
            retry = 0
        else:
            # The key moves to the newest end so trimming drops the projects left alone longest.
            retry = self.monitor.stand_down(key, clock, progressed=progressed, most=RETRY.doublings + 1,
                                            failure=failure)
            self.trim()
        self.outcomes = (self.outcomes + [{
            'key': key, 'category': kind, 'status': 'completed' if success else 'advanced' if progressed else 'deferred',
            'reason': reason, 'clock': clock, 'retry_at': retry,
            'target': project.get('target_level', project.get('species')),
            'gains': deepcopy(project.get('gains', {})),
            'timing': {key: project['training_session'][key] for key in ('preparation_frames', 'active_frames')}
                      if project.get('training_session') else None,
        }])[-24:]
        return retry
