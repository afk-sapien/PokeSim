"""Resume permanent adventure deletion without reviving a partially removed game."""
from contextlib import contextmanager
import json
import logging
import shutil

from .errors import Conflict
from .registry import DELETION as PREFIX, validate_id

log = logging.getLogger(__name__)


def _paths(manager, aid):
    source = manager.root / 'adventures' / aid
    trash = manager.root / '.deleted-adventures'
    target = trash / aid
    for path in (source.parent, source, trash, target):
        if path.is_symlink():
            raise Conflict('Adventure deletion refuses symbolic links')
    return source, target


def _end_offers(manager, aid, actor=None):
    """Pending offers from or to a game being deleted end, and both sides hear why."""
    from .inbox import adventure_name
    from .offers import PENDING
    from .ownership import end_offer
    why = f'{adventure_name(manager, aid)} was deleted'
    for offer in manager.registry.trade_offers(aid, statuses=[PENDING]):
        status = 'withdrawn' if offer['from_id'] == aid else 'declined'
        end_offer(manager, offer, status, 'The adventure was deleted', why, actor)


def _finish(manager, aid):
    source, target = _paths(manager, aid)
    if source.exists():
        if target.exists():
            raise Conflict('Deletion has conflicting directories. Preserve both for recovery.')
        target.parent.mkdir(exist_ok=True)
        source.rename(target)
    # The durable intent remains until the directory is gone. A retry never starts a game.
    if target.exists():
        shutil.rmtree(target)
    with manager.registry.lock, manager.registry.db:
        manager.registry.db.execute('DELETE FROM adventures WHERE id=?', (aid,))
        manager.registry.db.execute('UPDATE settings SET value=? WHERE key=?',
                                    (json.dumps({'complete': True}), PREFIX + aid))
    with manager.supervisor.guard:
        manager.supervisor.children.pop(aid, None)
        manager.supervisor.restarts.pop(aid, None)
        manager.supervisor.unhealthy_since.pop(aid, None)
    return {'deleted': aid}


def delete_adventure(manager, aid, confirmation, actor=None):
    from .ownership import require_owner
    validate_id(aid)
    # `offers.guard` is the lock a transfer holds, so the owner cannot change between the check below
    # and the deletion.
    with manager.maintenance, manager.offers.guard, manager.coordinator.guard, manager.supervisor._lock(aid):
        manager.check_available()
        marker = manager.registry.setting(PREFIX + aid)
        if marker and marker.get('complete'):
            return {'deleted': aid}
        row = manager.registry.adventure(aid)
        if actor is not None:
            require_owner(manager, actor, row)
        if confirmation != row['name']:
            raise Conflict('Type the adventure name to confirm permanent deletion')
        if row['state'] not in {'stopped', 'failed', 'deleting'} or row['desired_state'] != 'stopped':
            raise Conflict('Save and stop this adventure before deleting it')
        # Deletion lives in the archive: the page offers Delete only on archived adventures.
        if not row['archived']:
            raise Conflict('Archive this adventure before deleting it')
        if manager.coordinator.reserved(aid):
            raise Conflict('Resolve this adventure\'s trade before deleting it')
        with manager.supervisor.guard:
            child = manager.supervisor.children.get(aid)
            if child and child.process is not None and child.process.poll() is None:
                raise Conflict('The adventure worker is still running')
        manager.supervisor.close_viewer(aid)
        # A lease left from before the stop ends here, recorded, and each page in its line hears so.
        manager.leases.end(aid, 'deleted', apply=False)
        _paths(manager, aid)
        _end_offers(manager, aid, actor)
        with manager.registry.lock, manager.registry.db:
            # Only a game still in the archive goes. A restore since the check rolls this back.
            if not manager.registry.db.execute('UPDATE adventures SET archived=1 WHERE id=? AND archived=1',
                                               (aid,)).rowcount:
                raise Conflict('Archive this adventure before deleting it')
            manager.registry.db.execute('INSERT OR REPLACE INTO settings VALUES (?, ?)',
                                        (PREFIX + aid, json.dumps({'complete': False})))
            manager.registry.move(aid, 'deleting', 'it was deleted')
        return _finish(manager, aid)


def write_archived(manager, aid, values, refusal):
    """Write `values`, which change `archived`, while the adventure is stopped or failed.

    The adventure's lock is the one a deletion holds from its archive check to its last write, so a
    restore lands before a deletion looks or after it ends, never in between. Maintenance comes first,
    as in a start and a deletion: a backup holds it, and takes this lock while it holds the registry's."""
    with manager.maintenance, manager.supervisor._lock(aid):
        manager.check_available()
        if manager.registry.adventure(aid)['state'] not in {'stopped', 'failed'}:
            raise Conflict(refusal)
        return manager.registry.update(aid, **values)


@contextmanager
def deleted_if_cut_off(manager, aid):
    """Keep the new adventure `aid` marked for deletion while the block runs.

    A process killed inside the block, by a deploy, a container stop or the OOM killer, leaves the
    deletion for the next start to finish (recover_deletions). Any other way out, an error included,
    clears the mark. When the mark cannot be cleared, as on a full disk, the next start still deletes
    the adventure, so it is refused like any other whose deletion began."""
    key = PREFIX + validate_id(aid)
    manager.registry.importing.add(aid)
    try:
        manager.registry.set_setting(key, {'complete': False})
        try:
            yield
        finally:
            with manager.registry.lock, manager.registry.db:
                manager.registry.db.execute('DELETE FROM settings WHERE key=?', (key,))
    finally:
        manager.registry.importing.discard(aid)


def recover_deletions(manager):
    with manager.registry.lock:
        pending = [(row['key'][len(PREFIX):], json.loads(row['value'])) for row in
                   manager.registry.db.execute('SELECT key,value FROM settings WHERE key LIKE ?', (PREFIX + '%',))]
    for aid, marker in pending:
        if not marker.get('complete'):
            try:
                _finish(manager, validate_id(aid))
            except (OSError, ValueError):
                log.exception('Adventure deletion needs a retry: %s', aid)
