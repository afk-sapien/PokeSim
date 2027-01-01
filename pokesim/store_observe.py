"""The part of a Gen I observation that an adventure store keeps.

The application (Emulator._observe_snapshot) and a headless run (adapter.py) both use ``observe``, so
both play the same offers, returns and goals.
"""
from __future__ import annotations

from .ram import read_snapshot


def decline_returns(store, policy):
    from .legendary_returns import decline
    collection = getattr(policy, 'collection', None)
    declined = getattr(collection, 'declined_returns', None)
    if isinstance(declined, set):
        for number in declined:
            decline(store, number)
        collection.declined_returns = set()


def keeps_another(policy, snapshot):
    """A test of whether the PC would keep one more copy of a dex number, or None when the policy has no PC. A missing
    entry waits for a free place."""
    rating = getattr(policy, 'catch_rating', None)
    if rating is None:
        return None
    from .policies.collection import improves
    from .strategy_data import SPECIES

    def keeps(number):
        species = next(sid for sid, row in SPECIES.items() if row['dex'] == number)
        return number not in snapshot.owned or improves(snapshot, species, (), rating(snapshot))
    return keeps


def observe_returns(host, snap):
    """``(events, restored)``. Skipped while nothing the returns read has moved: the store, the snapshot's
    fields and the in-game trades' flags, which no snapshot holds."""
    from .step_events import trade_flags
    store = host.store
    epoch = store.epoch()
    inputs = (store, epoch, snap.valid, snap.started, snap.map, snap.in_battle, snap.textbox, snap.start_menu,
              snap.hall_of_fame_count, snap.owned, snap.items, snap.party, snap.stored_pokemon,
              snap.stored_details, snap.event_flags, snap.hidden_objects, trade_flags(host.pb.memory))
    if epoch is not None and inputs == getattr(host, 'returns_settled', None):
        return [], False
    events, restored = _move_returns(host, snap)
    host.returns_settled = None if events or restored or store.epoch() != epoch else inputs
    return events, restored


def _move_returns(host, snap):
    from . import champion_shop, legendary_returns, mew_returns, step_events
    store, memory = host.store, host.pb.memory
    mew_returns.observe(store, snap)
    champion_shop.observe(store, snap)
    events, restored = legendary_returns.observe(store, snap, memory)
    activity_events, changed = step_events.observe(store, snap, memory, keeps_another(host.policy, snap))
    return events + activity_events, restored or changed or bool(activity_events)


def observe(host, snap, now, *, returns=True):
    """``now`` is a PlayClock frame. ``returns`` is False during a trade hold or manual play.

    Returns ``(events, snap, restored)``. Restoring an encounter writes game memory, so ``snap`` is then
    read again and ``restored`` is True."""
    events, restored = [], False
    if returns:
        store, policy, memory = host.store, host.policy, host.pb.memory
        collection = getattr(policy, 'collection', None)
        from . import champion_shop, step_events
        from .return_claims import claims
        tracker = getattr(host, 'step_tracker', None)
        if tracker is not None:
            tracker.flush()
        events, restored = observe_returns(host, snap)
        if hasattr(policy, 'shop_offers'):
            policy.shop_offers = champion_shop.ready(store)
        if collection is not None:
            collection.returned_events = step_events.available(store)
            walking = policy.goal.key == 'collect_plan' and collection.project is None
            collection.wait_for(step_events.next_return(store, snap, memory) if walking else None)
        if restored:
            snap = read_snapshot(memory, host.frame)
        decline_returns(store, policy)
        ready, closed = claims(store)
        if collection is not None:
            collection.returned_legendaries, collection.closed_legendaries = ready, closed
        recovery_events, recovered = host.legendary_recovery.observe(snap, memory, now, repeat=ready,
                                                                     blocked=closed)
        restored |= recovered
        events += recovery_events
        if restored:
            snap = read_snapshot(memory, host.frame)
    milestones = getattr(host, 'milestones', None)
    if milestones is not None:
        milestones.observe(snap)
        collection = getattr(host.policy, 'collection', None)
        if collection is not None:
            from .milestones import status
            collection.milestones = status(host.store)
    return events, snap, restored


def rows(db, generation):
    """The rows a headless checkpoint carries: each kv value by key and the return claims, oldest first.

    League rewards and Gen II Mew claims stay out, since a headless run earns none. Wall-clock times
    stay out so two runs of one save write the same manifest. put_rows dates them anew."""
    from .legendary_returns import STEPS
    from .return_claims import EVENT, MEW, SOURCE
    from .state import claims, domains, kv
    values = {domain.key: kv.get(db, domain.key) for domain in domains.carried(generation)
              if kv.exists(db, domain.key)}
    if STEPS in values:
        values[STEPS] = {name: value for name, value in values[STEPS].items() if name != 'started_at'}
    sources = (SOURCE, EVENT, MEW) if generation == 1 else (SOURCE, EVENT)
    return {'kv': values, 'claims': [{field: row[field] for field in claims.FIELDS if field not in CLOCKS}
                                     for source in sources for row in claims.rows(db, source)]}


# The claims fields a checkpoint leaves out (rows) and its load dates (put_rows).
CLOCKS = ('ts', 'delivered_at')


def put_rows(store, carried, generation):
    import time

    from .state import claims, domains, kv
    now = time.time()

    def value(row, field):
        if field == 'ts':
            return now
        if field == 'delivered_at':
            return now if row['state'] == claims.DELIVERED else None
        return row[field]
    with store.transaction() as db:
        for domain in domains.carried(generation):
            if domain.key in carried['kv']:
                kv.put(db, domain.key, carried['kv'][domain.key])
        db.executemany(f'INSERT OR REPLACE INTO claims({", ".join(claims.FIELDS)}) '
                       f'VALUES ({", ".join("?" * len(claims.FIELDS))})',
                       [tuple(value(row, field) for field in claims.FIELDS) for row in carried['claims']])
