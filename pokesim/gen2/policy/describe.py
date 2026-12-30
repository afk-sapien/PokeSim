"""What the pages read of the Generation II policy: its goals, the goal that runs and its state."""
from __future__ import annotations

from ...planning import catalogue as listing
from ...planning.jobs import Teller
from pokecore.gen2.ram import Memory
from .. import jobs
from .state import STUCK_WAITS, Goal


class DescribePart(Teller):
    job_rules = jobs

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

    def bot_jobs(self, snapshot):
        return self.turns.coming

    def bot_pick(self):
        return self.turns.coming

    def rotation_of(self):
        return self.turns.rotation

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
        goal = self.goal
        reason = goal.reason or goal.label if goal else 'Start the adventure'
        return {'action': self.mode, 'decisions': self.decisions, 'starter': self.starter, 'goal': self.goal_record(),
                'milestones': dict(self.completed), 'recoveries': self.recoveries, 'visited_tiles': len(self.nav.visits),
                'objective': {'key': goal.key, 'label': goal.label, 'reason': reason} if goal else {},
                'collection': {'version': self.data.game, 'dex_total': 251,
                               'phase': self.collection.get('phase', 'journey'),
                               'hunting': (active_target(self) or {}).get('species'),
                               'npc_trades': [row['index'] for row in self.collection.get('npc_trades', [])],
                               'marathon': marathon_details(self)},
                'blocked': self.unreachable_waits >= STUCK_WAITS,
                'reason': reason}
