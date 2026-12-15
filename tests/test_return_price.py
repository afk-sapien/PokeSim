"""A walking return that waits delivered in the cartridge, priced by one rule in both generations
(values.delivered_return): a new entry with no copy held, otherwise one better-DV catch that gains
SMALL a week while it waits. Its age comes from the claim's delivered_at (state/claims.py)."""
from contextlib import closing
from dataclasses import replace
import json
import os
import random
from types import SimpleNamespace

import pytest

from pokesim.planning import values
from pokesim.planning.arbiter import Tier, rank
from pokesim.state import claims as ledger, schema
from pokesim.store import Store

DAY = 86400
NOW = 1_800_000_000.0
# The age of the migrated row: delivered 17 days and an hour before NOW.
DELIVERED = NOW - 17 * DAY - 3600


@pytest.fixture
def gold():
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    from pokesim.gen2.data import GameData
    return GameData.load(directory, 'gold')


@pytest.fixture
def clock(monkeypatch):
    """The wall clock the returns' age is read from, fixed at NOW."""
    monkeypatch.setattr(values, 'clock', lambda: NOW, raising=False)


def migrated(tmp_path, monkeypatch, *rows, kv=None):
    """An adventure's store whose database was written at schema version 5, before delivered_at, with
    ``rows`` as (source, key, state, ts, species) claims, opened as the current PokeSim opens it."""
    version = schema.VERSION
    monkeypatch.setattr(schema, 'VERSION', 5)
    with closing(schema.connect(tmp_path / 'pokesim.sqlite')) as db:
        if 'delivered_at' in schema._columns(db, 'claims'):
            # The ledger as version 5 made it.
            db.execute('ALTER TABLE claims DROP COLUMN delivered_at')
        for source, key, state, ts, species in rows:
            db.execute('INSERT INTO claims(source, key, state, frame, ts, species, seed, reasons, reward_id) '
                       "VALUES (?, ?, ?, 5000, ?, ?, NULL, '', NULL)", (source, key, state, ts, species))
        for name, value in (kv or {}).items():
            db.execute('INSERT INTO kv VALUES (?, ?)', (name, json.dumps(value)))
        db.commit()
    monkeypatch.setattr(schema, 'VERSION', version)
    return Store(tmp_path)


def test_a_migrated_17_day_old_lugia_return_outranks_a_level_90_training_step(gold, tmp_path, monkeypatch, clock):
    """Bundle eight: a Gold run left a delivered Lugia waiting for weeks while the postgame trained,
    since a return whose species the PC holds was priced as filler. Its claim's age now lifts it."""
    from pokesim.gen2 import postgame, quests
    from pokesim.gen2.collection import journey
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import identity
    from tests.test_gen2_less_waiting import clock as rtc, expedition, lead, mon, snapshot, stub_activities
    store = migrated(tmp_path, monkeypatch, ('legendary', '249', ledger.DELIVERED, DELIVERED, 249))
    with store.reading() as db:
        row = ledger.get(db, 'legendary', '249')
    lugia = Goal('legend_lugia', 'Seek Lugia in the Whirl Islands', 'WHIRL_ISLAND_LUGIA_CHAMBER', 9, 9)
    train = Goal('collection_train', 'Train MON toward level 100', 'SILVER_CAVE_ROOM_1', 9, 31)
    trainee = mon(157, box=None, level=90, trainer_id=1, dvs=(2,) * 5)
    # The PC holds a perfect Lugia, so a better roll alone is worth next to nothing.
    state = snapshot([lead(), trainee], [mon(249, box=2, dvs=(15,) * 5, level=60)])

    def plan():
        policy = expedition(gold)
        policy.returned, policy.returned_at = {249}, {249: row.get('delivered_at')}
        policy.collection['postgame'] = postgame.migrate({'activity': {
            'kind': 'train', 'identity': identity(trainee), 'species': 157, 'level_goal': 100}})
        return policy

    stub_activities(monkeypatch, **{'postgame.journey': train})
    monkeypatch.setattr(quests, 'legends', lambda policy, snapshot, Goal, returned=frozenset():
                        lugia if 249 in returned else None)
    assert journey(plan(), state, rtc(), Goal).key == 'legend_lugia'
    # Delivered today, the same return waits behind the training step.
    monkeypatch.setattr(values, 'clock', lambda: DELIVERED + 3600)
    assert journey(plan(), state, rtc(), Goal).key == 'collection_train'


def test_a_migrated_17_day_old_snorlax_return_outranks_a_level_90_training_step(tmp_path, monkeypatch, clock):
    """The Red, Blue and Yellow side: an owned Snorlax whose return waited 17 days, with a copy in the
    party, against a level 90 trainee short of its level 100 credit."""
    from pokesim import step_events
    from pokesim.policies.collection import candidate
    from pokesim.policies.navigation import Navigator
    from test_collection import sid, snorlax_world
    from test_strategy import mon
    store = migrated(tmp_path, monkeypatch, ('event', 'snorlax', ledger.DELIVERED, DELIVERED, 143),
                     kv={step_events.KEY: {'clocks': {'snorlax': step_events.new_clock(0, 50)}}})
    c, s, _ = snorlax_world()
    # A perfect Snorlax in the party, so a better roll alone is worth next to nothing.
    held = mon(species=sid(143), level=50, hp=200, max_hp=200, dvs=(15,) * 5)
    s = replace(s, owned=frozenset(range(1, 152)), party=s.party + (held,))
    c.returned_events = step_events.available(store)
    c.clock = 10000
    training = candidate({'key': 'train', 'method': 'train', 'mastery_needed': True, 'initial_level': 90,
                          'target_level': 100, 'parent': sid(143)}, 0, {}, 0, s.owned)
    assert training.tier == Tier.UPGRADE

    def snorlax():
        nav = Navigator()
        nav.update_story(s)
        options, projects, _, _ = c.offers(s, nav, random.Random(1))
        return next(option for option in options if projects[option.key].get('event_return') == 'snorlax')
    assert rank([training, snorlax()])[0].key != 'train'
    # Delivered today, the same return waits behind the training step.
    monkeypatch.setattr(values, 'clock', lambda: DELIVERED + 3600)
    assert rank([training, snorlax()])[0] is training


def test_both_generations_price_a_waiting_return_with_the_one_rule(gold, monkeypatch, clock):
    from pokesim.gen2.collection import return_price
    from pokesim.policies.collection import candidate
    from tests.test_gen2_less_waiting import lead, mon, snapshot
    from test_collection import sid
    asked = []
    rule = values.delivered_return
    monkeypatch.setattr(values, 'delivered_return', lambda *args: asked.append(args) or rule(*args))
    policy = SimpleNamespace(data=gold, demand={}, returned_at={249: NOW - 14 * DAY})
    held = snapshot([lead()], [mon(249, box=2, dvs=(15,) * 5, level=60)])
    tier, value = return_price(policy, held, 249)
    # Two weeks of waiting add SMALL twice.
    assert tier == Tier.UPGRADE and value == pytest.approx(values.quality_catch(asked[-1][1]) + 2 * values.SMALL)
    assert asked[-1][0] and asked[-1][2] == 14
    option = candidate({'key': 'snorlax', 'method': 'static', 'species': sid(143), 'event_return': 'snorlax',
                        'repeat': True, 'held': True, 'return_days': 2, 'map': 1}, 0, {sid(143): 25.0}, 0,
                       frozenset(range(1, 152)))
    assert asked[-1] == (True, 0.25, 2)
    assert (option.tier, option.value) == (Tier.UPGRADE, values.quality_catch(0.25) + 2 * values.SMALL / 7)
    # No copy held, in either generation: the return is a new entry, whatever the Pokédex says.
    assert return_price(policy, snapshot([lead()]), 249) == (Tier.PROGRESS, values.NEW_ENTRY)
    option = candidate({'key': 'snorlax', 'method': 'static', 'species': sid(143), 'event_return': 'snorlax',
                        'repeat': True, 'held': False, 'return_days': 2, 'map': 1}, 0, {}, 0, frozenset(range(1, 152)))
    assert (option.tier, option.value) == (Tier.PROGRESS, values.NEW_ENTRY)
    # A plan that needs another copy still makes the copy itself the work.
    policy.demand = {249: 1}
    assert return_price(policy, held, 249) == (Tier.PROGRESS, values.NEW_ENTRY)


def test_a_returns_age_counts_whole_days_from_the_clock(clock):
    assert values.days_since(None) == 0
    assert values.days_since(NOW - DAY + 1) == 0
    assert values.days_since(NOW - 7 * DAY) == 7
    # A clock set back never makes a return younger than new.
    assert values.days_since(NOW + DAY) == 0
    assert values.delivered_return(False, 0.5, 30) == (Tier.PROGRESS, values.NEW_ENTRY)
    assert values.delivered_return(True, 0.5, 0) == (Tier.UPGRADE, values.quality_catch(0.5))
    assert values.delivered_return(True, 0.5, 14)[1] == pytest.approx(values.quality_catch(0.5) + 2 * values.SMALL)


def test_the_migration_dates_each_delivered_claim_from_its_last_write(tmp_path, monkeypatch):
    store = migrated(tmp_path, monkeypatch, ('legendary', '249', ledger.DELIVERED, DELIVERED, 249),
                     ('legendary', '250', ledger.CONSUMED, DELIVERED, 250),
                     ('legendary', '243', ledger.OPEN, DELIVERED, 243))
    with store.reading() as db:
        assert schema.version(db) == schema.VERSION == 6
        assert {row['key']: row['delivered_at'] for row in ledger.rows(db, 'legendary')} == {
            '249': DELIVERED, '250': None, '243': None}


def test_a_delivery_keeps_its_date_across_saves_and_a_reload(tmp_path, monkeypatch):
    """put rewrites ts on every write, so the delivery's own date is kept apart from it."""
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


def test_the_observed_returns_carry_their_delivery_dates(tmp_path, monkeypatch, clock):
    from pokesim import return_claims, step_events
    store = migrated(tmp_path, monkeypatch, ('legendary', '150', ledger.DELIVERED, DELIVERED, 150),
                     ('legendary', '144', ledger.CONSUMED, DELIVERED, 144),
                     ('event', 'snorlax', ledger.DELIVERED, DELIVERED, 143),
                     kv={step_events.KEY: {'clocks': {'snorlax': step_events.new_clock(0, 50)}}})
    assert return_claims.delivered_at(store) == {150: DELIVERED}
    assert step_events.available(store)['snorlax']['delivered_at'] == DELIVERED
