"""Lifetime tallies of journal entries, which outlive journal pruning. Counted in the transaction that writes them."""
from .state import kv, tracking

KEY = 'adventure-counters-v1'
TYPES = {'faint': 'faints', 'blackout': 'blackouts', 'trainer': 'trainers_defeated',
         'evolve': 'evolutions', 'release': 'releases'}
NAMES = (*TYPES.values(), 'trainer_losses')
# Journal text of a wild blackout in both generations. Any other blackout is a trainer loss.
WILD = ' fighting a '


def _load(db):
    value = kv.get(db, KEY)
    if value is not None:
        value['counts'] = {**dict.fromkeys(NAMES, 0), **value.get('counts', {})}
        return value
    first, since = tracking.journal_start(db)
    # Ids only grow, so a journal that no longer starts at entry 1 has been pruned.
    complete = first == 1 or first is None and not tracking.issued(db)
    return {'counts': dict.fromkeys(NAMES, 0), 'through': 0, 'complete_history': complete,
            'since': None if complete else since}


def _catch_up(db, value, until):
    """Count up to but not including ``until``. ``through`` only moves forward, so each entry counts once."""
    for kind, body in tracking.entries(db, value['through'], until, TYPES):
        value['counts'][TYPES[kind]] += 1
        if kind == 'blackout' and WILD not in (body or ''):
            value['counts']['trainer_losses'] += 1
    value['through'] = max(value['through'], until - 1)


def _save(db, value):
    kv.put(db, KEY, value)


def initialize(db):
    value = _load(db)
    _catch_up(db, value, tracking.newest_entry(db) + 1)
    _save(db, value)


def record(db, eid, kind):
    """Must run in the transaction that writes entry ``eid``, after it is written."""
    if kind not in TYPES:
        return
    value = _load(db)
    if eid <= value['through']:
        return
    _catch_up(db, value, eid + 1)
    _save(db, value)


def status(store):
    with store.reading() as db:
        value = _load(db)
        # Not saved: a stopped adventure's page never writes.
        _catch_up(db, value, tracking.newest_entry(db) + 1)
    counts = value['counts']
    battles = counts['trainers_defeated'] + counts['trainer_losses']
    return {**counts, 'trainer_battles': battles,
            'trainer_win_rate': round(100 * counts['trainers_defeated'] / battles, 1) if battles else None,
            'complete_history': value['complete_history'], 'since': value['since']}
