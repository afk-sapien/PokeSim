"""The part of a Gen II observation that an adventure store keeps, shared by the application (Emulator._observe)
and a headless run (adapter.py) so both play the same offers and returns."""
from __future__ import annotations

from . import champion_shop


def catalogue(host):
    plan = host.policy.collection.get(champion_shop.PLAN)
    return champion_shop.catalogue(host.data, plan, champion_shop.ready(host.store, host.data, host.steps.value))


def shop(host, snapshot):
    """Update the Champion counter's offers. Returns the purchases that landed, each ``(item, count, price)``."""
    host.steps.flush()
    walking = host.steps.value
    champion_shop.observe(host.store, snapshot, walking)
    stock = getattr(host, 'store_stock', None)
    purchases = list(stock.purchases) if stock else []
    if stock:
        stock.purchases.clear()
    for item, _, _ in purchases:
        champion_shop.consume(host.store, host.data, item, walking)
        plan = host.policy.collection.get(champion_shop.PLAN)
        if plan and plan['item'] == item:
            plan['bought'] = True
    host.policy.shop_offers = champion_shop.ready(host.store, host.data, walking)
    return purchases


def observe_returns(host, snapshot):
    """Move the walking returns on: ``(events, changed)``, as in ``observe``.

    Skipped after a look that changed nothing, until ``returns.inputs`` or the store changes, a clock comes due
    or a load takes walked steps back."""
    from . import returns
    store, walking = host.store, host.steps.value
    epoch, total = store.epoch(), walking.get('total', 0)
    inputs = store, epoch, walking.get('available', True), returns.inputs(snapshot, host.pb.memory)
    settled, since, due = getattr(host, 'returns_settled', None) or (None, 0, 0)
    if epoch is not None and inputs == settled and since <= total < due:
        return [], False
    events, changed = _move_returns(host, snapshot)
    quiet = not events and not changed and store.epoch() == epoch
    host.returns_settled = (inputs, total, returns.next_due(store, total)) if quiet else None
    return events, changed


def _move_returns(host, snapshot):
    from . import returns
    from .release import keeps_another
    store, policy, memory, walking = host.store, host.policy, host.pb.memory, host.steps.value
    events, changed = returns.observe(store, snapshot, memory, walking)
    activity, reopened = returns.observe_events(store, snapshot, memory, walking,
                                                lambda dex, gift=False: keeps_another(policy, snapshot, dex, gift=gift))
    return events + activity, changed or reopened


def observe(host, snapshot, now):
    """Observe the returns and the legendary retries at PlayClock frame ``now``.

    Returns ``(events, changed)``. ``changed`` says cartridge RAM was written, so the snapshot must be read
    again."""
    from . import returns
    from .. import return_claims
    from .emulator import Event
    from .legendary import first_notice
    store, policy, memory = host.store, host.policy, host.pb.memory
    events, changed = observe_returns(host, snapshot)
    declined = getattr(policy, 'declined', None)
    if isinstance(declined, set):
        for dex in declined:
            returns.decline(store, dex)
        policy.declined = set()
    ready, closed = returns.claims(store)
    policy.returned = ready | returns.returned_events(store)
    policy.returned_at = return_claims.delivered_at(store)
    retries = host.legendary_recovery
    for species in retries.observe(snapshot, memory, now, repeat=ready, blocked=closed):
        changed = True
        if first_notice(store, species, retries.attempts.get(str(species), 0)):
            events.append(Event('legendary_retry', f'{host.data.species[species]["name"]} can be encountered again',
                                'The encounter ended without a catch. Used supplies and adventure progress '
                                'are preserved.'))
    return events, changed
