"""Money earned and spent by source. The kind of each purse change is inferred, as neither game records it."""
from .state import kv

KEY = 'adventure-statistics-v1'
SOURCES = ('battles', 'other', 'shops', 'blackouts')
EARNED, SPENT = ('battles', 'other'), ('shops', 'blackouts')
# Both generations halve the purse within a few seconds of the last Pokémon fainting.
BLACKOUT_FRAMES = 1800


class MoneyFlow:
    def __init__(self):
        self.fainted = None

    def reset(self):
        self.fainted = None

    def observe(self, value, before, after, now):
        """``before`` and ``after`` must be continuous observations, with no reload between them."""
        flow = value.get('money')
        if flow is None:
            flow = value['money'] = {'since': now, **dict.fromkeys(SOURCES, 0)}
        for snapshot in (before, after):
            if snapshot.all_fainted:
                self.fainted = snapshot.frame
        change = after.money - before.money
        if change > 0:
            flow['battles' if after.in_battle or before.in_battle else 'other'] += change
        elif change < 0:
            blackout = self.fainted is not None and 0 <= after.frame - self.fainted <= BLACKOUT_FRAMES
            flow['blackouts' if blackout else 'shops'] -= change


def status(store):
    with store.reading() as db:
        value = kv.get(db, KEY, {})
    flow = value.get('money')
    if not flow:
        return {'available': False, 'since': None, 'complete_history': False, 'earned': None, 'spent': None,
                'net': None, 'sources': dict.fromkeys(SOURCES)}
    earned, spent = sum(flow[key] for key in EARNED), sum(flow[key] for key in SPENT)
    started = value.get('started_at')
    return {'available': True, 'since': flow['since'],
            'complete_history': started is not None and flow['since'] - started < 60,
            'earned': earned, 'spent': spent, 'net': earned - spent,
            'sources': {key: flow[key] for key in SOURCES}}
