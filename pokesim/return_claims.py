"""Legendary and event returns as rows in the claims ledger, for both generations
(docs/design/goal-system.md section 7).

A walking milestone opens a claim, writing the encounter or clearing the flags in the cartridge delivers
it, and a capture or visit consumes it. One the PC would not keep is declined. A reload to a save from
before the delivery reopens it (``claims.reopen_after``).

``legendary`` claims are keyed by dex number, ``event`` ones by activity, such as ``trade_6``, and ``mew``
ones by number, from 1. A Mew claim opens at the League win after a finished walk, and its clock waits
until the gift is delivered.
"""
from . import config
from .events import Event
from .state import claims as ledger
from .store import kept

SOURCE = 'legendary'
EVENT = 'event'
REFUSED = 'Not better than the copy the PC holds'
SKIPPED = 'The PC would release it as a spare'
# Read by the schema version 3 migration.
KEYS = ('legendary-returns-v1', 'gen2-legendary-returns-v1')
STATES = {'pending': ledger.OPEN, 'available': ledger.DELIVERED, 'caught': ledger.CONSUMED,
          'declined': ledger.DECLINED}
# Read by the schema version 4 migration. Gen II journals a capture on its next safe frame, so its clocks
# also keep the last cycle reported.
EVENT_KEYS = (('step-events-v1', False), ('gen2-event-returns-v1', True))
MEW = 'mew'
MEW_SPECIES = 151
# Indexed by generation - 1.
MEW_KEYS = ('mew-returns-v1', 'gen2-mew-returns-v1')


def legendary_clock(saved, total, every):
    """A copy of the ``saved`` walking clock. A changed setting starts it again from step ``total``, and 0 stops it."""
    clock = dict(saved or {'cycle': 0, 'interval': every, 'next_at': every})
    if clock['interval'] != every or not every:
        clock.update(interval=every, next_at=total + every if every else 0)
    return clock


def pass_milestones(clock, total):
    """Move ``clock`` past step ``total``. Returns whether the walk reached a milestone."""
    if total < clock['next_at']:
        return False
    passed = 1 + (total - clock['next_at']) // clock['interval']
    clock['cycle'] += passed
    clock['next_at'] += passed * clock['interval']
    return True


def legendary_progress(walking, clock, every):
    """The walk toward the next milestone, for the statistics page."""
    total = walking.get('total', 0)
    remaining = max(0, clock.get('next_at', every) - total) if every else None
    return {'enabled': bool(every), 'steps': total, 'interval': every,
            'progress': max(0, every - remaining) if every else 0, 'remaining': remaining,
            'cycles': clock.get('cycle', 0), 'started_at': walking.get('started_at')}


def rows(db):
    return {int(row['key']): row for row in ledger.rows(db, SOURCE)}


@kept
def kept_rows(store):
    """Kept until the database changes, so no caller may change the dicts."""
    with store.reading() as db:
        return rows(db)


def earn(db, dexes, frame):
    for dex in dexes:
        row = ledger.get(db, SOURCE, str(dex))
        if row is None or row['state'] not in (ledger.OPEN, ledger.DELIVERED):
            ledger.put(db, SOURCE, str(dex), ledger.OPEN, frame=frame, species=dex)


def deliver(db, dex, frame):
    """``frame`` is the PlayClock frame the encounter entered the cartridge."""
    ledger.put(db, SOURCE, str(dex), ledger.DELIVERED, frame=frame, species=dex)


def consume(db, dex):
    """Must run in the transaction of the capture receipt."""
    row = ledger.get(db, SOURCE, str(dex))
    if row and row['state'] == ledger.DELIVERED:
        ledger.put(db, SOURCE, str(dex), ledger.CONSUMED, frame=row['frame'], species=dex)


def decline(store, dex):
    from .progress_events import frame
    with store.transaction() as db:
        row = ledger.get(db, SOURCE, str(dex))
        if row and row['state'] == ledger.DELIVERED:
            ledger.put(db, SOURCE, str(dex), ledger.DECLINED, frame=frame(store), species=dex, reasons=REFUSED)


@kept
def claims(store):
    """(dex numbers whose return waits in the cartridge, those closed until the next milestone)."""
    with store.reading() as db:
        found = ledger.rows(db, SOURCE)
    ready = frozenset(int(row['key']) for row in found if row['state'] == ledger.DELIVERED)
    closed = frozenset(int(row['key']) for row in found if row['state'] in (ledger.CONSUMED, ledger.DECLINED))
    return (ready if getattr(config, 'LEGENDARY_RETURN_STEPS', 1000000) else frozenset()), closed


def adopt(db):
    """Move each kv ticket into a row once. A moved row has no frame, so a reload never reopens it."""
    from .state import kv
    for key in KEYS:
        value = kv.get(db, key)
        if not value or 'tickets' not in value:
            continue
        for dex, ticket in value.pop('tickets').items():
            if ledger.get(db, SOURCE, dex) is None:
                ledger.put(db, SOURCE, dex, STATES.get(ticket.get('state'), ledger.OPEN), species=int(dex))
        kv.put(db, key, value)


def events(db):
    return {row['key']: row for row in ledger.rows(db, EVENT)}


@kept
def kept_events(store):
    """Kept until the database changes, so no caller may change the dicts."""
    with store.reading() as db:
        return events(db)


def mark(db, key, state, frame, dex=None, reasons=''):
    ledger.put(db, EVENT, key, state, frame=frame, species=dex, reasons=reasons)


def skipped(db, key, state, events, name, dex, keeps, now):
    """Whether a due return or gift is declined because the PC would release it. A run of skips makes one event."""
    if keeps is None or keeps(dex):
        return False
    if state != ledger.DECLINED:
        mark(db, key, ledger.DECLINED, now, dex, SKIPPED)
        events.append(Event('event_skip', f'Skipped the {name}',
                            'The PC would release it as a spare, so it waits for the next walking milestone.', priority=1))
    return True


def consume_event(db, key):
    """Must run in the transaction of the capture receipt."""
    row = ledger.get(db, EVENT, key)
    if row and row['state'] == ledger.DELIVERED:
        ledger.put(db, EVENT, key, ledger.CONSUMED, frame=row['frame'], species=row['species'])


def delivered(store):
    with store.reading() as db:
        return {row['key']: row for row in ledger.rows(db, EVENT, ledger.DELIVERED)}


def adopt_events(db):
    """Move each event ticket's state into a row once, and keep the rest as the activity's clock.

    A moved row has no frame, so a reload never reopens it.
    """
    from .state import kv
    for key, notes in EVENT_KEYS:
        value = kv.get(db, key)
        if not value or 'tickets' not in value:
            continue
        clocks = value.setdefault('clocks', {})
        for name, ticket in value.pop('tickets').items():
            state, skipped = ticket.pop('state', 'walking'), ticket.pop('skipped', False)
            cycle = ticket.get('cycle', 0)
            claim = {'available': ledger.DELIVERED, 'caught': ledger.CONSUMED}.get(state)
            if state == 'walking':
                claim = ledger.DECLINED if skipped else ledger.CONSUMED if cycle else None
            if notes:
                # A capture the journal has not reported yet is reported on the next safe frame.
                ticket['noted'] = cycle - 1 if state == 'caught' else cycle
            clocks[name] = ticket
            if claim and ledger.get(db, EVENT, name) is None:
                ledger.put(db, EVENT, name, claim, species=ticket.get('dex'),
                           reasons=SKIPPED if claim == ledger.DECLINED else '')
        kv.put(db, key, value)


def open_mew(db):
    return next(iter(ledger.rows(db, MEW, ledger.OPEN)), None)


def earn_mew(db, generation, frame):
    """Open the next Mew claim if the walk ended before the League win counted now, and stop the clock
    until it is delivered. Returns whether it opened one."""
    from .rewards import championship_count, ledger as league
    from .state import kv
    key = MEW_KEYS[generation - 1]
    clock = kv.get(db, key)
    armed = (clock or {}).get('armed_after_win')
    if armed is None or championship_count(league(db)) <= armed or open_mew(db):
        return False
    number = sum(ledger.counts(db, MEW).values()) + 1
    ledger.put(db, MEW, str(number), ledger.OPEN, frame=frame, species=MEW_SPECIES)
    kv.put(db, key, {**clock, 'next_at': None, 'armed_after_win': None})
    return True


def deliver_mew(db, number, generation, *, frame, seed, reward_id=None, total, every, reasons=''):
    """Start the stopped clock again from step ``total``. A claim a reload reopened finds it already walking."""
    from .state import kv
    key = MEW_KEYS[generation - 1]
    row = ledger.get(db, MEW, number)
    if row is None or row['state'] != ledger.OPEN:
        raise ValueError('The Mew return claim changed')
    ledger.put(db, MEW, number, ledger.DELIVERED, frame=frame, species=MEW_SPECIES, seed=seed,
               reward_id=reward_id, reasons=reasons)
    clock = kv.get(db, key) or {}
    if clock.get('next_at', 0) is None:
        kv.put(db, key, {**clock, 'next_at': total + every})


def mew_delivered(db):
    return ledger.counts(db, MEW)[ledger.DELIVERED]


def adopt_mew(db):
    """Move each Mew clock's delivered count into rows once. They have no frame, so a reload never reopens them."""
    from .state import kv
    for key in MEW_KEYS:
        value = kv.get(db, key)
        if not value or 'delivered' not in value:
            continue
        for number in range(1, value.pop('delivered') + 1):
            if ledger.get(db, MEW, str(number)) is None:
                ledger.put(db, MEW, str(number), ledger.DELIVERED, species=MEW_SPECIES)
        kv.put(db, key, value)
