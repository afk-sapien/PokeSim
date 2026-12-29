"""A walking return that waits delivered in the cartridge: it goes before the turns, and its claim keeps its date."""
from contextlib import closing
from dataclasses import replace
import json
import random

import pytest

from pokesim.policies.collection import visits
from pokesim.state import claims as ledger, schema
from pokesim.store import Store

DAY = 86400
NOW = 1_800_000_000.0
# The age of the migrated row: delivered 17 days and an hour before NOW.
DELIVERED = NOW - 17 * DAY - 3600


def migrated(tmp_path, monkeypatch, *rows, kv=None):
    """A store written at schema version 5, which has no delivered_at, and opened by the current PokeSim. ``rows`` are
    (source, key, state, ts, species) claims."""
    version = schema.VERSION
    monkeypatch.setattr(schema, 'VERSION', 5)
    with closing(schema.connect(tmp_path / 'pokesim.sqlite')) as db:
        if 'delivered_at' in schema._columns(db, 'claims'):
            db.execute('ALTER TABLE claims DROP COLUMN delivered_at')
        for source, key, state, ts, species in rows:
            db.execute('INSERT INTO claims(source, key, state, frame, ts, species, seed, reasons, reward_id) '
                       "VALUES (?, ?, ?, 5000, ?, ?, NULL, '', NULL)", (source, key, state, ts, species))
        for name, value in (kv or {}).items():
            db.execute('INSERT INTO kv VALUES (?, ?)', (name, json.dumps(value)))
        db.commit()
    monkeypatch.setattr(schema, 'VERSION', version)
    return Store(tmp_path)


def test_a_return_is_fetched_before_any_turn_however_good_the_held_copy_is(tmp_path, monkeypatch):
    from pokesim import step_events
    from pokesim.policies.navigation import Navigator
    from test_collection import sid, snorlax_world
    from test_strategy import mon
    store = migrated(tmp_path, monkeypatch, ('event', 'snorlax', ledger.DELIVERED, DELIVERED, 143),
                     kv={step_events.KEY: {'clocks': {'snorlax': step_events.new_clock(0, 50)}}})
    c, s, _ = snorlax_world()
    held = mon(species=sid(143), level=50, hp=200, max_hp=200, dvs=(15,) * 5)
    s = replace(s, owned=frozenset(range(1, 152)), party=s.party + (held,))
    c.returned_events = step_events.available(store)
    nav = Navigator()
    nav.update_story(s)
    options, projects, _, _ = c.offers(s, nav, random.Random(1))
    waiting = [visits(projects[option.key]) for option in options]
    assert any(projects[option.key].get('event_return') == 'snorlax' for option in options)
    assert waiting == sorted(waiting, reverse=True) and not all(waiting)


def test_the_migration_dates_each_delivered_claim_from_its_last_write(tmp_path, monkeypatch):
    store = migrated(tmp_path, monkeypatch, ('legendary', '249', ledger.DELIVERED, DELIVERED, 249),
                     ('legendary', '250', ledger.CONSUMED, DELIVERED, 250),
                     ('legendary', '243', ledger.OPEN, DELIVERED, 243))
    with store.reading() as db:
        assert schema.version(db) == schema.VERSION == 6
        assert {row['key']: row['delivered_at'] for row in ledger.rows(db, 'legendary')} == {
            '249': DELIVERED, '250': None, '243': None}


def test_a_delivery_keeps_its_date_across_saves_and_a_reload(tmp_path, monkeypatch):
    """put rewrites ts on every write."""
    now = [NOW]
    monkeypatch.setattr(ledger.time, 'time', lambda: now[0])
    store = Store(tmp_path)
    with store.transaction() as db:
        ledger.put(db, 'legendary', '249', ledger.DELIVERED, frame=5000, species=249, seed='a')
    now[0] += 3 * DAY
    with store.transaction() as db:
        # A later save of the same delivered row, as a seed or reasons change writes it.
        ledger.put(db, 'legendary', '249', ledger.DELIVERED, frame=5000, species=249, seed='b')
        assert ledger.get(db, 'legendary', '249')['delivered_at'] == NOW
        assert ledger.get(db, 'legendary', '249')['ts'] == NOW + 3 * DAY
    now[0] += DAY
    with store.transaction() as db:
        # A reload to a save from before the delivery opens it, and the next safe frame delivers it again.
        assert ledger.reopen_after(db, 4000) == [('legendary', '249')]
        assert ledger.get(db, 'legendary', '249')['delivered_at'] == NOW
        now[0] += DAY
        ledger.put(db, 'legendary', '249', ledger.DELIVERED, frame=4500, species=249, seed='b')
        assert ledger.get(db, 'legendary', '249')['delivered_at'] == NOW


@pytest.mark.parametrize('closing_state', [ledger.CONSUMED, ledger.DECLINED])
def test_a_closed_return_forgets_its_date_and_the_next_delivery_starts_a_new_age(tmp_path, monkeypatch, closing_state):
    now = [NOW]
    monkeypatch.setattr(ledger.time, 'time', lambda: now[0])
    store = Store(tmp_path)
    with store.transaction() as db:
        ledger.put(db, 'event', 'snorlax', ledger.DELIVERED, frame=5000, species=143)
        now[0] += 5 * DAY
        ledger.put(db, 'event', 'snorlax', closing_state, frame=6000, species=143)
        assert ledger.get(db, 'event', 'snorlax')['delivered_at'] is None
        now[0] += 5 * DAY
        # The next walking milestone opens it and the cartridge takes it again.
        ledger.put(db, 'event', 'snorlax', ledger.OPEN, frame=7000, species=143)
        assert ledger.get(db, 'event', 'snorlax')['delivered_at'] is None
        now[0] += DAY
        ledger.put(db, 'event', 'snorlax', ledger.DELIVERED, frame=8000, species=143)
        assert ledger.get(db, 'event', 'snorlax')['delivered_at'] == NOW + 11 * DAY


def test_a_headless_checkpoint_carries_no_delivery_date_and_its_load_dates_the_delivery(tmp_path, monkeypatch):
    """Two runs of one save write the same manifest, so the date stays out and each load stamps its own."""
    from pokesim import store_observe
    now = [NOW]
    monkeypatch.setattr(ledger.time, 'time', lambda: now[0])
    source = Store(tmp_path / 'source')
    with source.transaction() as db:
        ledger.put(db, 'legendary', '249', ledger.DELIVERED, frame=5000, species=249)
        ledger.put(db, 'legendary', '250', ledger.OPEN, frame=5000, species=250)
    with source.reading() as db:
        carried = store_observe.rows(db, 2)
    assert all('delivered_at' not in row and 'ts' not in row for row in carried['claims'])
    now[0] += 30 * DAY
    loaded = Store(tmp_path / 'loaded')
    store_observe.put_rows(loaded, carried, 2)
    with loaded.reading() as db:
        assert {row['key']: row['delivered_at'] for row in ledger.rows(db, 'legendary')} == {
            '249': NOW + 30 * DAY, '250': None}


def test_an_observed_return_carries_its_delivery_date(tmp_path, monkeypatch):
    from pokesim import step_events
    store = migrated(tmp_path, monkeypatch, ('event', 'snorlax', ledger.DELIVERED, DELIVERED, 143),
                     kv={step_events.KEY: {'clocks': {'snorlax': step_events.new_clock(0, 50)}}})
    assert step_events.available(store)['snorlax']['delivered_at'] == DELIVERED
