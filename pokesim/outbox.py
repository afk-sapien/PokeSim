"""The order and pace in which one sender's notifications go out.

Push services limit the messages of a day. So alerts go first and are kept until accepted, and a kind of event
that already came within the last hour is only counted, for one summary an hour.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import logging
import threading
import time

log = logging.getLogger(__name__)

ALERTS = frozenset({'stall', 'pc_full', 'bag_full'})
# Both a kv key and a Library setting.
KEY = 'alerts-waiting-v1'
HOUR = 3600
FIRST_WAIT = 60
KEPT_ALERTS = 20
ALERT_AGE = 2 * 24 * HOUR
NAMES = {'champion': ('League win', 'League wins'), 'trainer': ('trainer beaten', 'trainers beaten'),
         'evolve': ('evolution', 'evolutions'), 'level': ('level milestone', 'level milestones'),
         'catch': ('catch', 'catches'), 'obtain': ('Pokémon received', 'Pokémon received'),
         'item': ('item found', 'items found'), 'map': ('new area', 'new areas'), 'badge': ('badge', 'badges'),
         'trade': ('trade', 'trades'), 'release': ('Pokémon released', 'Pokémon released'),
         'blackout': ('blackout', 'blackouts'), 'hatch': ('egg hatched', 'eggs hatched')}


def key(target):
    """Hashed, since a destination's address holds its credentials."""
    parts = (target.get('provider', 'ntfy'), target['url'], target.get('token', ''), target.get('chat_id', ''))
    return hashlib.sha256('\n'.join(map(str, parts)).encode()).hexdigest()[:16]


def summary(counts):
    """``543 League wins, 12 evolutions``, the most frequent first."""
    names = {kind: NAMES.get(kind, (kind.replace('_', ' '),) * 2) for kind in counts}
    return ', '.join(f'{count:,} {names[kind][count > 1]}' for kind, count in counts.most_common())


class Outbox:
    """``targets(kind, priority, adventure)`` gives destinations, or None while they are not known yet.
    ``deliver(target, title, body, tags, priority, image, click)`` sends or raises."""

    def __init__(self, targets, deliver, *, clock=time.time, home=None):
        self.targets, self.deliver, self.clock, self.home = targets, deliver, clock, home
        self.name = ''
        self.lock = threading.Lock()
        self.alerts, self.fresh = [], []
        # Routine events since the last summary, by (kind, priority).
        self.counts, self.summary_at = Counter(), 0
        self.seen = {}
        # key(target): {held, wait, until} of each destination that refuses.
        self.refusing = {}
        self.save = lambda rows: None
        self.sending = self.again = False
        self.timer = None

    def keep_in(self, load, save):
        self.alerts, self.save = list(load() or ()), save
        if self.alerts:
            self.kick()

    def add(self, kind, title, body, *, tags='', priority=3, image=None, click=None, adventure=None):
        now = self.clock()
        message = {'kind': kind, 'title': title, 'body': body, 'tags': tags, 'priority': priority, 'click': click,
                   'adventure': adventure, 'at': now, 'image': image}
        with self.lock:
            last, self.seen[kind] = self.seen.get(kind), now
            if kind in ALERTS:
                # 'to' is None until the first try, then the destinations that have not accepted it.
                self.alerts = [*self.alerts, {**message, 'to': None}][-KEPT_ALERTS:]
            elif kind is not None and last is not None and now - last < HOUR:
                if not self.counts:
                    self.summary_at = now + HOUR
                self.counts[kind, priority] += 1
            else:
                self.fresh.append(message)
        if kind in ALERTS:
            self._keep()
        return self.kick()

    def kick(self):
        with self.lock:
            if self.sending:
                self.again = True
                return None
            self.sending = True
        thread = threading.Thread(target=self._send_due, args=(), daemon=True)
        thread.start()
        return thread

    def _send_due(self):
        while True:
            try:
                self._send_alerts()
                message = self._next_routine()
                if message is not None:
                    self._send_routine(message)
                    continue
            except Exception:
                log.exception('Cannot send notifications')
            with self.lock:
                if self.again:
                    self.again = False
                    continue
                self.sending = False
                self._set_timer()
                return

    def _set_timer(self):
        if self.timer is not None:
            self.timer.cancel()
        due = [self.refusing[name]['until'] for alert in self.alerts for name in alert['to'] or () if name in self.refusing]
        if self.counts:
            due.append(self.summary_at)
        self.timer = threading.Timer(max(1, min(due) - self.clock()), self.kick) if due else None
        if self.timer is not None:
            self.timer.daemon = True
            self.timer.start()

    def _keep(self):
        with self.lock:
            rows = [{name: value for name, value in alert.items() if name != 'image'} for alert in self.alerts]
        try:
            self.save(rows)
        except Exception:
            log.exception('Cannot keep the alerts that wait')

    def _send_alerts(self):
        changed = False
        for alert in list(self.alerts):
            targets = self.targets(alert['kind'], alert['priority'], alert['adventure'])
            if targets is None:
                continue
            owed = [target for target in targets if alert['to'] is None or key(target) in alert['to']]
            left = [key(target) for target in owed if not self._post(target, alert)]
            over = not left or self.clock() - alert['at'] > ALERT_AGE
            changed = changed or over or left != alert['to']
            alert['to'] = left
            if over:
                with self.lock:
                    self.alerts = [other for other in self.alerts if other is not alert]
        if changed:
            self._keep()

    def _next_routine(self):
        with self.lock:
            if self.fresh:
                return self.fresh.pop(0)
            if not self.counts or self.clock() < self.summary_at:
                return None
            counts, self.counts = self.counts, Counter()
            return {'counts': counts}

    def _send_routine(self, message):
        if 'counts' not in message:
            for target in self.targets(message['kind'], message['priority'], message['adventure']) or ():
                self._post(target, message)
            return
        wanted = {}
        for (kind, priority), count in message['counts'].items():
            for target in self.targets(kind, priority, None) or ():
                wanted.setdefault(key(target), (target, Counter()))[1][kind] += count
        for target, counts in wanted.values():
            self._post(target, {'title': 'The last hour', 'body': summary(counts), 'tags': '', 'priority': 3,
                                'click': self.home() if self.home else None, 'at': self.clock()})

    def _post(self, target, message):
        """False when it did not go out. A refusing destination's wait doubles up to an hour."""
        now, name = self.clock(), key(target)
        refusal = self.refusing.get(name)
        if refusal and now < refusal['until']:
            # A waiting alert is tried again and again, so only routine messages count.
            refusal['held'] += 'to' not in message
            return False
        body = message['body']
        if now - message['at'] > 10 * FIRST_WAIT:
            body = f"{body}\nFrom {time.strftime('%d %B, %H:%M UTC', time.gmtime(message['at']))}, sent late."
        try:
            self.deliver(target, f"{self.name} · {message['title']}" if self.name else message['title'], body,
                         message['tags'], message['priority'], message.get('image'), message['click'])
        except Exception as error:  # noqa: BLE001
            if refusal is None:
                log.warning('Notification failed: %s. The next ones are counted until one goes out.', error)
                refusal = self.refusing[name] = {'held': 0, 'wait': FIRST_WAIT}
            else:
                refusal['wait'] = min(refusal['wait'] * 2, HOUR)
            refusal['held'] += 1
            refusal['until'] = now + refusal['wait']
            return False
        if refusal:
            del self.refusing[name]
            log.warning('Notifications go out again, %d were held back or refused', refusal['held'])
        return True
