"""What the pages read of the Generation II policy: its goals, the goal that runs and its state."""
from __future__ import annotations

from ...planning import catalogue as listing
from pokecore.gen2.ram import Memory
from .. import jobs
from ..collection import time_of_day
from .state import STUCK_WAITS, Goal


class DescribePart:
    def describe(self):
        return f'strategic ({self.mode})'

    def request_options(self, snapshot, kind, target):
        from ..request_options import options
        if snapshot is None or self.memory is None:
            raise ValueError('Not available now')
        return options(self, snapshot, Memory(self.memory, self.data), kind, target)

    def catalogue(self, snapshot, query=None, limit=listing.LIMIT):
        from ..collection import GOAL_PARAM, RUNGS, catalogue
        kinds = [listing.kind(name, about, [GOAL_PARAM]) for name, about in RUNGS.items()]
        if snapshot is None or self.memory is None:
            rows, reason = [], 'Not available now'
        else:
            rows, reason = catalogue(self, snapshot, Memory(self.memory, self.data), Goal)
        return listing.body(2, kinds, rows, reason, query, limit)

    # The activities of the postgame's last draw, best first (postgame.choose), or None before the first. Never saved.
    postgame_ranking = None

    def bot_story(self, snapshot):
        return jobs.story(self, snapshot)

    def bot_job(self, snapshot):
        if self.memory is None:
            return jobs.record.Now()
        return jobs.now(self, snapshot, time_of_day(Memory(self.memory, self.data)))

    def bot_jobs(self, snapshot):
        return None if self.memory is None else jobs.ranked(self, snapshot, time_of_day(Memory(self.memory, self.data)))

    def bot_pick(self):
        return self.postgame_ranking

    def bot_job_met(self, snapshot, job):
        return jobs.met(snapshot, job)

    def goal_record(self):
        """The goal that runs now in the shape both generations share (docs/design/typed-goals.md section 4)."""
        goal = self.goal
        if goal is None:
            return None
        offer = getattr(self, 'goal_offer', None)
        offer = offer if offer is not None and offer.goal is goal else None
        return {'key': goal.key, 'kind': None if offer is None else offer.kind, 'title': goal.label,
                'tier': None if offer is None else listing.tier_name(offer.candidate.tier),
                'done': False, 'stop': None, 'parked': None if offer is None else listing.why(offer.parked)}

    def details(self):
        from ..collection import active_target
        from ..marathon import details as marathon_details
        return {'action': self.mode, 'decisions': self.decisions, 'starter': self.starter, 'goal': self.goal_record(),
                'milestones': dict(self.completed), 'recoveries': self.recoveries, 'visited_tiles': len(self.nav.visits),
                'objective': {'key': self.goal.key, 'label': self.goal.label, 'reason': self.goal.label} if self.goal else {},
                'collection': {'version': self.data.game, 'dex_total': 251,
                               'phase': self.collection.get('phase', 'journey'),
                               'hunting': (active_target(self) or {}).get('species'),
                               'npc_trades': [row['index'] for row in self.collection.get('npc_trades', [])],
                               'marathon': marathon_details(self)},
                'blocked': self.unreachable_waits >= STUCK_WAITS,
                'reason': self.goal.label if self.goal else 'Start the adventure'}
