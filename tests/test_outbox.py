"""Alerts go first and are kept until they are accepted. Events that come all the time become one summary an hour."""
from contextlib import closing
import logging

import pytest

from pokesim import notify, outbox
from pokesim.outbox import FIRST_WAIT, HOUR, Outbox
from pokesim.store import Store

PHONE = {'url': 'https://push.test/phone', 'token': '', 'provider': 'ntfy', 'chat_id': ''}
CHAT = {'url': 'https://push.test/chat', 'token': '', 'provider': 'discord', 'chat_id': ''}


class Service:
    """A push service that refuses the destinations in ``down``, and a clock the test moves."""

    def __init__(self, monkeypatch, targets=(PHONE,), kept=None):
        self.now, self.down, self.sent, self.tried, self.kept = 1000.0, set(), [], 0, kept
        monkeypatch.setattr(outbox.threading, 'Thread', lambda target, args, daemon: type('T', (), {'start': lambda _: target()})())
        monkeypatch.setattr(outbox.threading, 'Timer', lambda wait, kick: type(
            'T', (), {'start': lambda _: setattr(self, 'wait', wait), 'cancel': lambda _: setattr(self, 'wait', None)})())
        self.box = Outbox(lambda kind, priority, adventure: None if targets is None else [
            target for target in targets if kind not in target.get('without', ())], self.deliver, clock=lambda: self.now)
        self.box.keep_in(lambda: self.kept, lambda rows: setattr(self, 'kept', rows))

    def deliver(self, target, title, body, tags, priority, image, click):
        self.tried += 1
        if target['url'] in self.down:
            raise RuntimeError('ntfy answered 429: limit reached')
        self.sent.append((target['url'].rsplit('/', 1)[1], title, body))

    def later(self, seconds):
        self.now += seconds
        self.box.kick()

    def titles(self):
        return [title for _, title, _ in self.sent]


def test_a_kind_that_keeps_coming_goes_out_once_and_then_as_one_summary_an_hour(monkeypatch):
    service = Service(monkeypatch)
    for win in range(1, 300):
        service.box.add('champion', f'League victory #{win}', '')
        service.box.add('trainer', 'Champion beaten', '')
        service.now += 30
    # Two and a half hours of wins every 30 seconds.
    assert service.titles() == ['League victory #1', 'Champion beaten', 'The last hour', 'The last hour']
    assert service.sent[2][2] == '121 League wins, 120 trainers beaten'
    service.box.add('badge', 'Earned the Boulder Badge', '')
    assert service.titles()[-1] == 'Earned the Boulder Badge'


def test_a_quiet_kind_goes_out_each_time(monkeypatch):
    service = Service(monkeypatch)
    for _ in range(3):
        service.box.add('evolve', 'It evolved', '')
        service.later(HOUR + 1)
    assert service.titles() == ['It evolved'] * 3 and not service.box.counts


def test_a_refused_alert_is_sent_again_with_a_growing_wait_and_logged_once(monkeypatch, caplog):
    service = Service(monkeypatch)
    service.down = {PHONE['url']}
    with caplog.at_level(logging.WARNING):
        service.box.add('stall', 'Stuck?', 'No progress', image=b'png')
        waits = []
        for _ in range(8):
            waits.append(round(service.wait))
            service.later(service.wait)
        assert waits == [60, 120, 240, 480, 960, 1920, 3600, 3600]
        for _ in range(500):
            service.box.add(None, 'Routine', '')
        assert service.tried == 9 and len(caplog.records) == 1
        service.down.clear()
        service.later(service.wait)
    assert service.sent[0][1] == 'Stuck?' and 'sent late' in service.sent[0][2]
    assert service.kept == [] and service.wait is None
    assert [record.getMessage() for record in caplog.records][1:] == [
        'Notifications go out again, 509 were held back or refused']


def test_a_waiting_alert_survives_a_restart_and_waits_for_its_destinations(monkeypatch):
    first = Service(monkeypatch)
    first.down = {PHONE['url']}
    first.box.add('stall', 'Stuck?', 'No progress', image=b'png')
    assert [row['title'] for row in first.kept] == ['Stuck?'] and 'image' not in first.kept[0]
    # A worker starts before the Library has told it where to send.
    waiting = Service(monkeypatch, targets=None, kept=first.kept)
    waiting.later(5)
    assert waiting.kept == first.kept and not waiting.sent
    after = Service(monkeypatch, kept=first.kept)
    assert after.titles() == ['Stuck?'] and after.kept == []


def test_a_worker_keeps_a_refused_alert_in_its_store_until_the_library_names_the_destination_again(tmp_path, monkeypatch):
    sent = []

    def publish(url, token, title, *args, **kwargs):
        if not sent:
            sent.append(None)
            raise RuntimeError('ntfy answered 429: limit reached')
        sent.append(title)
    monkeypatch.setattr(notify, 'publish', publish)
    monkeypatch.setattr(outbox.threading, 'Thread', lambda target, args, daemon: type('T', (), {'start': lambda _: target()})())
    monkeypatch.setattr(outbox.threading, 'Timer', lambda wait, kick: type('T', (), {'start': lambda _: None})())
    settings = {'enabled': True, 'url': PHONE['url'], 'token': '', 'name': 'Red', 'routes': {}, 'other': True, 'min_priority': 1}
    with closing(Store(tmp_path)) as store:
        worker = notify.LiveNtfy()
        worker.keep_in(store)
        worker.configure(settings)
        worker.send('Stuck?', 'No progress', priority=4, image=b'png', event_type='stall')
        assert [row['title'] for row in store.get(outbox.KEY)] == ['Stuck?']
        restarted = notify.LiveNtfy()
        restarted.keep_in(store)
        assert sent == [None]
        restarted.configure(settings)
        assert sent[1:] == ['Red · Stuck?'] and store.get(outbox.KEY) == []


def test_an_alert_goes_before_routine_messages_and_a_refusal_holds_back_only_its_destination(monkeypatch):
    service = Service(monkeypatch, targets=(PHONE, CHAT))
    service.down = {PHONE['url']}
    service.box.sending = True
    service.box.add('evolve', 'It evolved', '')
    service.box.add('stall', 'Stuck?', '')
    service.box.sending = False
    service.box.kick()
    assert service.sent == [('chat', 'Stuck?', ''), ('chat', 'It evolved', '')]
    service.down.clear()
    service.later(FIRST_WAIT)
    # The chat got the alert once, and only the phone was still owed it.
    assert service.sent[2:] == [('phone', 'Stuck?', '')]


def test_a_summary_holds_only_the_kinds_its_destination_wants(monkeypatch):
    service = Service(monkeypatch, targets=(PHONE, {**CHAT, 'without': ('trainer',)}))
    for kind in ('champion', 'trainer'):
        for _ in range(3):
            service.box.add(kind, kind, '')
    service.sent.clear()
    service.later(HOUR)
    assert service.sent == [('phone', 'The last hour', '2 League wins, 2 trainers beaten'),
                            ('chat', 'The last hour', '2 League wins')]


def test_an_alert_nobody_wants_any_more_or_from_days_ago_is_dropped(monkeypatch):
    service = Service(monkeypatch)
    service.down = {PHONE['url']}
    service.box.add('stall', 'Stuck?', '')
    service.later(outbox.ALERT_AGE + 1)
    assert service.kept == [] and not service.sent
    nobody = Service(monkeypatch, targets=(), kept=[{'kind': 'stall', 'title': 'Stuck?', 'body': '', 'tags': '', 'priority': 4,
                                                     'click': None, 'adventure': None, 'at': 1000.0, 'to': None}])
    assert nobody.kept == [] and not nobody.sent


def test_a_store_that_cannot_write_does_not_stop_the_sender(monkeypatch):
    service = Service(monkeypatch)

    def full(rows):
        raise OSError('disk full')
    service.box.save = full
    service.box.add('stall', 'Stuck?', '')
    assert service.titles() == ['Stuck?'] and not service.box.sending


def test_an_error_while_choosing_destinations_does_not_stop_the_sender_for_good(monkeypatch):
    service = Service(monkeypatch)
    targets, service.box.targets = service.box.targets, lambda *event: 1 / 0
    service.box.add('stall', 'Stuck?', '')
    assert not service.sent and [row['title'] for row in service.kept] == ['Stuck?']
    service.box.targets = targets
    service.later(1)
    assert service.titles() == ['Stuck?']


@pytest.mark.parametrize('counts, words', [({'champion': 1}, '1 League win'), ({'shiny_missed': 2}, '2 shiny missed')])
def test_the_summary_reads_as_words(counts, words):
    assert outbox.summary(outbox.Counter(counts)) == words
