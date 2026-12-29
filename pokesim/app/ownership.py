"""Moving adventures between people: a transfer, a revoked share and deleting a user."""
from contextlib import contextmanager
import logging
import threading

from . import inbox
from .errors import Conflict, NotFound
from .offers import OPEN, PENDING

log = logging.getLogger(__name__)
deleting = threading.Lock()


class NoLongerOwner(PermissionError):
    """The caller lost the adventure, or the right to own it, while the request ran."""


def require_owner(manager, actor, adventure):
    """Call it holding `offers.guard`, which a transfer holds while the owner changes."""
    from .policy import can
    fresh = manager.fresh_actor(actor)
    if fresh is None or not can(fresh, 'adventure.own', adventure):
        raise NoLongerOwner('You no longer own this adventure')


@contextmanager
def owned_by(manager, actor, aids):
    """Hold `offers.guard` and refuse unless `actor` still owns each of `aids`. A transfer ends trades under
    the same guard, so none queued inside it outlasts one. Without an actor nothing is checked."""
    if actor is None:
        yield
        return
    with manager.offers.guard:
        for aid in aids:
            require_owner(manager, actor, manager.registry.adventure(aid))
        yield


def end_offer(manager, offer, status, reason, why, actor=None):
    ended = manager.registry.update_trade_offer(offer['id'], expect=(PENDING,), status=status, reason=reason)
    if ended is not None:
        inbox.offer_ended(manager, ended, why, actor)
    return ended


def unshare(manager, aid, uid, actor=None):
    """`uid` lost their share of `aid`, or can only watch it now. Pending offers they sent from it end.
    Offers they sent to it from an adventure of their own stay."""
    for offer in manager.registry.trade_offers(aid, statuses=[PENDING]):
        if offer.get('sender_id') == uid and offer['from_id'] == aid:
            end_offer(manager, offer, 'withdrawn', 'Sharing of the adventure ended', 'sharing of an adventure ended', actor)


def change_user(manager, uid, actor=None, *, wait=True, **changes):
    """Every role change must go through here, so what the old role allowed ends. Call it without holding
    `auth.lock`, since the recheck takes adventure turns. A caller on the event loop passes `wait=False`."""
    result = manager.auth.update_user(uid, **changes, successor=actor.id if actor else None)
    if wait:
        recheck(manager, uid, actor)
    else:
        manager.background(recheck, manager, uid, actor)
    return result


def recheck(manager, uid, actor=None):
    """`uid` changed role or was disabled: end the offers and leases they may no longer have."""
    from .policy import can
    user = manager.auth.user(uid)
    if user is None:
        return
    who = manager.actor_for(user)

    def allowed(aid, action):
        try:
            return can(who, action, manager.registry.adventure(aid))
        except KeyError:
            return False
    # Under `offers.guard`, so an offer they are making meanwhile is either refused or ended here.
    with manager.offers.guard:
        for offer in manager.registry.trade_offers(statuses=[PENDING]):
            if offer.get('sender_id') == uid and not allowed(offer['from_id'], 'adventure.manage'):
                end_offer(manager, offer, 'withdrawn', 'The person who sent it can no longer manage the adventure',
                          'the person who sent it can no longer manage the adventure', actor)
    with manager.leases.lock:
        held = list(manager.leases.leases)
    for aid in held:
        if not allowed(aid, 'adventure.play'):
            manager.leases.forget(aid, uid)


def end_trades(manager, aid, actor=None):
    """End the open offers and queued trades of `aid`. Call it holding `offers.guard`."""
    # An accept under way finishes first, so its trade is in the line below, or it finds the offer ended.
    for offer in manager.registry.trade_offers(aid, statuses=list(OPEN)):
        if offer['status'] != PENDING:
            continue
        status = 'withdrawn' if offer['from_id'] == aid else 'declined'
        end_offer(manager, offer, status, 'The adventure changed hands', f"{inbox.adventure_name(manager, aid)} changed hands", actor)
    coordinator = manager.coordinator
    for entry in coordinator._manual_entries():
        if aid not in (entry.get('left_id'), entry.get('right_id')):
            continue
        if entry['state'] == 'starting':
            # Its owners are checked again before it is recorded. This stops it if it got past.
            coordinator._manual_update(entry['id'], cancel_requested=True)
        elif entry['state'] == 'queued':
            try:
                coordinator.cancel_queued(entry['id'])
            except (KeyError, ValueError):
                log.info('Queued trade %s started before the transfer could cancel it', entry['id'])


def transfer(manager, aid, to_uid, actor):
    """The old owner keeps nothing on it."""
    adventure = manager.registry.adventure(aid)
    user = manager.auth.user(to_uid)
    if user is None or user['placeholder'] or user['disabled']:
        raise NotFound('User not found')
    old = adventure['owner_id']
    if old == to_uid:
        raise Conflict(f'{user["display_name"]} already owns this adventure')
    return hand_on(manager, aid, old, to_uid, actor)


def hand_on(manager, aid, old, to_uid, actor):
    """Move `aid` from `old` to `to_uid`, who was already checked."""
    # Under `offers.guard`, so an offer the old owner makes meanwhile is either ended here or refused.
    with manager.offers.guard:
        # Another transfer may have moved the adventure since `actor` was read.
        adventure = manager.registry.adventure(aid)
        require_owner(manager, actor, adventure)
        old = adventure['owner_id']
        if old == to_uid:
            raise Conflict('They already own this adventure')
        if manager.coordinator.reserved(aid):
            raise Conflict('This adventure is in a trade. Hand it over once the trade is finished')
        end_trades(manager, aid, actor)
        result = give(manager, aid, old, to_uid, actor)
    manager.leases.forget(aid, old)
    return result


def give(manager, aid, old, to_uid, actor):
    """Record `to_uid` as the owner of `aid`, once `old` was released from it."""
    result = manager.registry.set_owner(aid, to_uid)
    # Shares live in auth.sqlite. This must follow the owner change, so no link the old owner makes meanwhile
    # outlasts it.
    if manager.auth.hand_over(aid, to_uid):
        inbox.links_ended(manager, aid, to_uid, actor)
    manager.auth.audit('adventure.transfer', user_id=actor.id, adventure_id=aid, target=f'{old} {to_uid}')
    return result


def delete_user(manager, uid, plan, actor):
    """`plan` maps each adventure they own to a new owner's id or 'archive', which leaves it stopped under
    the admin. One deletion runs at a time, so two plans never hand the same adventure on at once."""
    with deleting:
        return _delete_user(manager, uid, plan, actor)


def _delete_user(manager, uid, plan, actor):
    user = manager.auth.user(uid)
    if user is None or user['placeholder']:
        raise NotFound('User not found')
    if uid == actor.id:
        raise Conflict('You cannot delete your own account')
    # From here no adventure is created for, imported by or given to them, so `owned` stays whole.
    registry = manager.registry
    with registry.lock:
        known = uid in registry.leaving
        registry.leaving.add(uid)
    try:
        return _delete_owner(manager, uid, user, plan, actor)
    except BaseException:
        if not known and manager.auth.user(uid) is not None:
            with registry.lock:
                registry.leaving.discard(uid)
        raise


def _delete_owner(manager, uid, user, plan, actor):
    owned = [row['id'] for row in manager.registry.adventures() if row.get('owner_id') == uid]
    if not isinstance(plan, dict) or set(plan) != set(owned):
        raise Conflict('Choose a new owner or Archive for each of their adventures')
    for aid, target in plan.items():
        if manager.coordinator.reserved(aid):
            raise Conflict('Let their running trades finish before you archive their adventures or hand them over')
        if target == 'archive':
            continue
        if not isinstance(target, str) or target == uid:
            raise Conflict('Choose a new owner or Archive for each of their adventures')
        found = manager.auth.user(target)
        if found is None or found['placeholder'] or found['disabled']:
            raise NotFound('User not found')
    if user['role'] == 'admin' and not user['disabled'] and manager.auth._admins() <= 1:
        raise Conflict('Keep at least one admin')
    # The account goes first: its last-admin and new-owner checks can refuse, and nothing below may.
    manager.auth.delete_user(uid, heirs=[target for target in plan.values() if target != 'archive'],
                             successor=actor.id)
    # A retry cannot find the account, so each step below runs even when the one before it failed.
    leaving = set()
    for aid, target in plan.items():
        # One hold of the guard for both, as in hand_on. A deletion of the adventure holds it too.
        with manager.offers.guard:
            attempt(end_trades, manager, aid, actor)
            if attempt(manager.registry.deleting, aid):
                # Another Delete by an admin, or the next start, finishes its deletion.
                leaving.add(aid)
                log.info('Adventure %s is already being deleted, so it keeps its removed owner', aid)
            elif target == 'archive':
                attempt(archive, manager, aid, uid, actor)
            else:
                attempt(give, manager, aid, uid, target, actor)
        attempt(manager.leases.forget, aid, uid)
    # Offers this user sent from adventures shared with them. Under the guard, as in recheck.
    with manager.offers.guard:
        for offer in attempt(manager.registry.trade_offers, statuses=[PENDING]) or ():
            if offer.get('sender_id') == uid:
                attempt(end_offer, manager, offer, 'withdrawn', 'The person who sent it was removed',
                        'the person who sent it was removed', actor)
    with manager.leases.lock:
        held = list(manager.leases.leases)
    for aid in held:
        attempt(manager.leases.forget, aid, uid)
    attempt(manager.auth.audit, 'user.delete', user_id=actor.id, target=uid)
    # Last, once every record is saved: stop the archived adventures.
    for aid, target in plan.items():
        if target == 'archive' and aid not in leaving:
            attempt(manager.background, manager.start_adventure, aid)
    return {'ok': True, 'adventures': plan}


def archive(manager, aid, uid, actor):
    manager.registry.set_owner(aid, actor.id)
    manager.registry.update(aid, archived=True, desired_state='stopped')
    manager.auth.audit('adventure.archive', user_id=actor.id, adventure_id=aid, target=uid)


def attempt(step, *args, **kwargs):
    """Run one cleanup step of a deletion that already happened. A failure is logged, not raised."""
    try:
        return step(*args, **kwargs)
    except Exception:
        log.exception('A step of deleting a user failed: %s', getattr(step, '__name__', step))
        return None
