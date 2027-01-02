"""Which rung of the collection works next in Gold, Silver and Crystal (docs/design/goal-queue.md section 7).

A long turn goes to one rung at a time (planning/rotation.py). A short visit goes before it, the one that waited
longest first, and the turn goes on with the time it had left.
"""
from __future__ import annotations

from dataclasses import replace

from pokecore.identity import family

from ..planning.jobs import BETTER, BREED, CATCH, EVOLVE, MARATHON, SHINY, TRAIN
from ..planning.rotation import EXPLORE, RARE, Rotation, Work
from . import jobs

# The rungs that can fill a turn of each kind. A postgame activity is named by its own kind (postgame.ACTIVITY).
RUNGS = {CATCH: ('hunt', 'legends'), SHINY: ('postgame',), TRAIN: ('postgame',), BETTER: ('postgame',),
         EVOLVE: ('training',), BREED: ('breed',), MARATHON: ('postgame',), EXPLORE: ('explore',)}

# Frames between two looks for short work during a turn.
LOOK = 3600


def visiting(policy, snapshot):
    """Whether a short visit is under way that ends before a trip to the PC, which would lose its steps. With no place left
    for a catch the trip goes first."""
    return snapshot.can_catch and getattr(getattr(policy, 'turns', None), 'visit', None) is not None


class Turns:
    def __init__(self, data=None):
        data = data or {}
        self.rotation = Rotation(data.get('rotation'))
        # The rung and the subject of the turn under way, and the clock its last decision was made at.
        self.rung, self.subject, self.clock = data.get('rung'), data.get('subject'), data.get('clock')
        # The clock each visit on offer was first seen at, by rung.
        self.since = dict(data.get('since', {}))
        # The clock all short work was last asked for, or None to ask again, and the rung of the visit under way. Never saved.
        self.looked = self.visit = None
        # The turn under way and the ones after it as jobs of the queue, or None before the first. Never saved.
        self.job = self.coming = None

    def to_dict(self):
        return {'rotation': self.rotation.to_dict(), 'rung': self.rung, 'subject': self.subject, 'clock': self.clock,
                'since': dict(self.since)}

    def tick(self, policy):
        """Charge the turn under way for the time since the last decision, when that one worked on it."""
        if self.rung is not None and self.clock is not None and getattr(policy, 'ladder_record', None) == self.rung:
            self.rotation.charge(max(0, policy.clock - self.clock))
        self.clock = policy.clock

    def looks(self, clock):
        """Whether to ask for short work. A turn under way asks once a minute, since a hunt decides after each battle."""
        return self.rung is None or self.rotation.over or not self.fresh(clock)

    def fresh(self, clock):
        """Whether all short work was asked for within the last minute."""
        return self.looked is not None and 0 <= clock - self.looked < LOOK

    def waited(self, name, clock):
        return self.since.setdefault(name, clock)

    def seen(self, asked, offered):
        """Forget the wait of each rung that was ``asked`` and has nothing on offer any more."""
        self.since = {name: since for name, since in self.since.items() if name not in asked or name in offered}

    def work(self, policy, snapshot, kind, rung, goal):
        """What a turn of ``rung`` with ``goal`` is, read while the rung's own writes stand."""
        from .collection import held_again
        from .postgame import kept_chance
        job = jobs.of(policy, snapshot, rung, goal)
        first = rung == 'legends' or rung == 'hunt' and not (job and held_again(policy, snapshot, job.species))
        third = kind == EVOLVE and bool((policy.collection.get('training') or {}).get('spare'))
        # The quests of the legendaries share their steps, so they are one subject.
        subject = rung if rung == 'legends' or job is None or job.species is None else family(job.species)
        activity = kind == BETTER and (policy.collection.get('postgame') or {}).get('activity') or {}
        work = Work(kind, subject, (getattr(goal, 'trip', None) or goal).map_name, first=first,
                    legend=rung == 'legends', third=third, rare='tail' in activity and kept_chance(activity['tail']) < RARE)
        return replace(work, item=job and replace(job, turn=work.name))

    def goes_on(self, work):
        return work.kind == self.rotation.kind and work.subject == self.subject

    def begin(self, rung, work, coming):
        """Start the turn ``work``, whose ``item`` is its job and its offer."""
        self.rotation.begin(work)
        self.rung, self.subject, self.job, self.coming = rung, work.subject, work.item[0], coming

    def leave(self, policy, snapshot):
        """Close a turn a person skipped, a marathon's too, which no other work ends."""
        if self.rung is not None and self.rotation.stopped and not snapshot.in_battle and not getattr(policy, 'ladder_survey', False):
            self.end(policy)

    def end(self, policy):
        """Close the turn under way. What its hunt or training counted stays in the monitor's tables."""
        from .postgame import finish
        state = policy.collection
        finish(policy)
        state['target'] = None
        if state.get('training') and state['training'].get('request') is None:
            state['training'] = None
        self.rung = self.subject = self.job = None


def take(rungs, ask, fun):
    """Offer the turn under way, or once it is over what each kind could do next, in the order they come.

    ``ask(kind, rung, start)`` offers one rung, which starts nothing new without ``start``. ``fun`` offers what runs
    between two turns, at most once a day.
    """
    policy, turns = rungs.policy, rungs.policy.turns
    if not rungs.survey:
        # A battle that starts belongs to the turn it began in.
        if turns.rung is not None and (not turns.rotation.over or rungs.snapshot.in_battle):
            ask(turns.rotation.kind, turns.rung, False)
            if rungs.active():
                return
        elif turns.rung is not None and not turns.rotation.stopped:
            from .swarms import rest
            rest(policy, rungs.snapshot, turns.rotation.kind)
        turns.end(policy)
    fun()
    if rungs.active() and not rungs.survey:
        return
    for kind, names in RUNGS.items():
        for rung in names:
            ask(kind, rung, True)
    rungs.settle(turns.rotation.order(rungs.works.values()))
