from dataclasses import replace
from types import SimpleNamespace
import random
from unittest.mock import Mock

import pytest

from pokesim import config, legendary_returns
from pokesim.catches import CatchTracker, SUPPORTED, status as catch_status
from pokesim.legendary import LegendaryRecovery
from pokesim.legendary_returns import (
    KEY, STEPS, STEP_ADDRESS, STEP_SIGNATURE, StepTracker, claims, observe, status,
)
from pokesim.policies.battle import choose_battle
from pokesim.policies.collection import Collection
from pokesim.policies.progression import Goal
from pokesim.store import Store
from pokesim.strategy_data import ITEMS, MAPS
from test_collection import sid, state
from test_legendary_recovery import failed
from test_strategy import mon


@pytest.fixture
def tracking(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'LEGENDARY_RETURN_STEPS', 100)
    store = Store(tmp_path)
    CatchTracker(store, sorted(SUPPORTED)[0])
    steps = StepTracker(store, sorted(SUPPORTED)[0])
    try:
        yield store, steps
    finally:
        store.close()


def walk(steps, total):
    for _ in range(total):
        steps.completed(None)
    steps.flush(force=True)


def test_hook_checks_known_rom_signature_and_counts_each_completed_step(tracking):
    store, steps = tracking
    class Memory:
        def __getitem__(self, key):
            assert key == (0, slice(STEP_ADDRESS, STEP_ADDRESS + len(STEP_SIGNATURE)))
            return STEP_SIGNATURE
    registered = []
    pb = SimpleNamespace(memory=Memory(), hook_register=lambda *args: registered.append(args))
    steps.attach(pb)
    bank, address, callback, context = registered[0]
    assert (bank, address) == (0, STEP_ADDRESS)
    for _ in range(255):
        callback(context)
    steps.flush(force=True)
    assert status(store)['steps'] == 255
    restarted = StepTracker(store, sorted(SUPPORTED)[0])
    restarted.completed(None)
    restarted.flush(force=True)
    assert status(store)['steps'] == 256
    pb.memory = SimpleNamespace()
    StepTracker(store, 'unverified').attach(pb)
    assert len(registered) == 1


def test_wrong_instruction_is_rejected(tracking):
    _, steps = tracking
    class Memory:
        def __getitem__(self, key):
            return bytes(len(STEP_SIGNATURE))
    with pytest.raises(ValueError, match='signature'):
        steps.attach(SimpleNamespace(memory=Memory()))


def test_a_step_that_changes_nothing_reads_the_claims_again_only_after_a_write(tracking):
    """observe runs on every step and reads the claims first thing in its transaction. Until something
    writes, that read is the one kept from the step before, and a milestone's read after its own write
    still sees the claim it opened."""
    store, steps = tracking
    s, memory = failed(150, owned=frozenset({150}), map=MAPS['PALLET_TOWN'])
    walk(steps, 99)
    observe(store, s, memory)
    queries = []
    store.db.set_trace_callback(queries.append)
    for _ in range(3):
        assert observe(store, s, memory) == ([], False)
    assert sum('FROM claims' in q for q in queries) == 1
    walk(steps, 1)
    events, changed = observe(store, s, memory)
    assert changed and len(events) == 1
    assert claims(store) == ({150}, set())


@pytest.mark.parametrize('dex', [144, 145, 146, 150])
def test_milestone_reopens_only_encounter_bits_and_catch_consumes_once(tracking, dex):
    store, steps = tracking
    s, memory = failed(dex, owned=frozenset({dex}), map=MAPS['PALLET_TOWN'])
    original = bytes(memory)
    walk(steps, 99)
    assert observe(store, s, memory) == ([], False)
    assert bytes(memory) == original
    walk(steps, 1)
    events, changed = observe(store, s, memory)
    assert changed and len(events) == 1
    assert sum(a != b for a, b in zip(original, memory)) == 2
    assert claims(store) == ({dex}, set())
    tracker = CatchTracker(store, sorted(SUPPORTED)[0])
    tracker.record('capture', dex)
    tracker.record('capture', dex)
    assert catch_status(store)['total'] == 1
    assert claims(store) == (set(), {dex})
    # Restoring encounter flags from before the catch does not earn another claim.
    memory[:] = bytes(len(memory))
    events, changed = observe(store, s, memory)
    assert changed and not events
    assert bytes(memory) == original
    assert LegendaryRecovery().observe(s, memory, 0, blocked=claims(store)[1]) == ([], False)
    assert StepTracker(store, sorted(SUPPORTED)[0]).value['total'] == 100
    walk(steps, 100)
    assert len(observe(store, s, memory)[0]) == 1
    assert claims(store) == ({dex}, set())


@pytest.mark.parametrize('dex', [144, 150])
def test_a_scenario_return_survives_the_store_observe_and_a_reload(tracking, tmp_path, monkeypatch, dex):
    """A scenario's returned edit set the collection's returns, and the next store observe read them back from
    the run's empty claims ledger, so a replayed trip back ended at once. The edit opens the claims in the run's
    own ledger, which delivers them as an adventure's does, and a reload to the checkpoint opens them again."""
    import hashlib
    import json
    from pokesim import scenarios
    store, steps = tracking
    s, memory = failed(dex, owned=frozenset({dex}), map=MAPS['PALLET_TOWN'])
    spent = bytes(memory)
    walk(steps, 1)
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'rom_sha1': hashlib.sha1(b'red').hexdigest()}),
                                               encoding='utf-8')
    (tmp_path / 'red.gb').write_bytes(b'red')
    run = SimpleNamespace(pb=SimpleNamespace(memory=memory), store=store,
                          policy=SimpleNamespace(collection=SimpleNamespace()))
    monkeypatch.setattr(scenarios, 'HeadlessRun', lambda *args, **kwargs: run)
    scenario = scenarios.Scenario(folder=tmp_path, name='return', checkpoint=checkpoint, edits={'returned': [dex]})
    scenarios.open_run(scenario, tmp_path / 'red.gb')
    assert observe(store, s, memory)[1] and claims(store) == ({dex}, set())
    CatchTracker(store, sorted(SUPPORTED)[0]).record('capture', dex)
    assert claims(store) == (set(), {dex})
    # A reload to the checkpoint, where the encounter is spent, opens the claim again.
    memory[:] = spent
    scenarios.open_returns(run, scenario.edits)
    assert observe(store, s, memory)[1] and claims(store) == ({dex}, set())


@pytest.mark.parametrize('change', [{'in_battle': 1}, {'textbox': True}, {'start_menu': True},
                                    {'map': MAPS['CERULEAN_CAVE_B1F']}])
def test_reset_waits_for_safe_unloaded_room(tracking, change):
    store, steps = tracking
    walk(steps, 100)
    s, memory = failed(owned=frozenset({150}), map=MAPS['PALLET_TOWN'], **{
        key: value for key, value in change.items() if key != 'map'})
    s = replace(s, **change)
    original = bytes(memory)
    assert not observe(store, s, memory)[1]
    assert bytes(memory) == original
    safe = replace(s, in_battle=0, textbox=False, start_menu=False, map=MAPS['PALLET_TOWN'])
    assert observe(store, safe, memory)[1]


def test_unclaimed_return_does_not_accumulate_and_failed_catch_can_retry(tracking):
    store, steps = tracking
    s, memory = failed(owned=frozenset({150}), map=MAPS['PALLET_TOWN'])
    walk(steps, 100)
    observe(store, s, memory)
    walk(steps, 400)
    assert observe(store, s, memory)[0] == []
    ready, _ = claims(store)
    recovery = LegendaryRecovery({'pending': {'150': 0}, 'attempts': {'150': 1}})
    assert recovery.observe(s, memory, 0, repeat=ready)[1]
    CatchTracker(store, sorted(SUPPORTED)[0]).record('success', 150)
    assert claims(store) == (set(), {150})
    assert observe(store, s, memory)[0] == []


def test_no_unencountered_legendary_or_disabled_reset(tracking, monkeypatch):
    store, steps = tracking
    walk(steps, 100)
    s, memory = failed(owned=frozenset())
    assert observe(store, s, memory) == ([], False)
    assert not claims(store)[0]
    monkeypatch.setattr(config, 'LEGENDARY_RETURN_STEPS', 0)
    walk(steps, 100)
    assert observe(store, replace(s, owned=frozenset({150})), memory) == ([], False)
    assert not status(store)['enabled']


def test_owned_legendary_return_is_planned_and_finished_by_receipt(monkeypatch):
    c = Collection()
    c.completed_champion = True
    c.returned_legendaries = {150}
    c.clock = 2000
    monkeypatch.setattr(c, 'sources', lambda: {sid(150): [{'map': MAPS['CERULEAN_CAVE_B1F'],
                    'method': 'static', 'fragment': 'MEWTWO', 'flag': 'EVENT_BEAT_MEWTWO'}]})
    monkeypatch.setattr(c.director, 'select', lambda options, projects: next(
        p for p in projects.values() if p.get('legendary_return')))
    nav = Mock()
    nav.distance_lookup.return_value = lambda _: 20
    nav.visits, nav.blocked = [], {}
    s = state(owned=frozenset({150}))
    c.choose(s, nav, random.Random(1), Goal('collect_plan', 'Plan', 'Plan'))
    assert c.project['legendary_return'] and c.project['repeat']
    assert c.repeat_target(sid(150)) == sid(150)
    c.observe(s)
    assert c.project is not None
    c.returned_legendaries = set()
    c.closed_legendaries = {150}
    c.observe(replace(s, frame=120))
    assert c.project is None


def test_refused_legendary_return_closes_until_the_next_milestone(tracking, monkeypatch):
    store, steps = tracking
    s, memory = failed(owned=frozenset({150}), map=MAPS['PALLET_TOWN'])
    walk(steps, 100)
    observe(store, s, memory)
    c = Collection()
    c.completed_champion = True
    c.clock = 2000
    c.returned_legendaries, c.closed_legendaries = claims(store)
    monkeypatch.setattr(c, 'sources', lambda: {sid(150): [{'map': MAPS['CERULEAN_CAVE_B1F'],
                    'method': 'static', 'fragment': 'MEWTWO', 'flag': 'EVENT_BEAT_MEWTWO'}]})
    offered = []
    monkeypatch.setattr(c.director, 'select', lambda options, projects: offered.append(projects) or next(
        (p for p in projects.values() if p.get('legendary_return')), None))
    nav = Mock()
    nav.distance_lookup.return_value = lambda _: 20
    nav.visits, nav.blocked = [], {}
    plan = state(owned=frozenset({150}))
    c.choose(plan, nav, random.Random(1), Goal('collect_plan', 'Plan', 'Plan'))
    assert c.project['legendary_return']
    # The PC already holds a better Mewtwo, so the battle refuses the catch.
    monkeypatch.setattr('pokesim.policies.collection.catch_worth',
                        lambda *args: SimpleNamespace(keep=False, reason='Rarer', rarity=0.5))
    battle = replace(plan, map=MAPS['CERULEAN_CAVE_B1F'], in_battle=1, enemy_species=sid(150))
    assert c.repeat_target(sid(150), battle.map, battle, (1, 1)) is None
    for number in c.declined_returns:
        legendary_returns.decline(store, number)
    assert claims(store) == (set(), {150})
    c.returned_legendaries, c.closed_legendaries = claims(store)
    c.observe(replace(plan, frame=120))
    assert c.project is None
    offered.clear()
    c.choose(replace(plan, frame=240), nav, random.Random(1), Goal('collect_plan', 'Plan', 'Plan'))
    assert not any(p.get('legendary_return') for projects in offered for p in projects.values())
    assert not (c.project or {}).get('legendary_return')
    # The declined encounter is hidden again, and the #217 retry timers leave it hidden however long the wait.
    assert observe(store, s, memory) == ([], True)
    hidden = bytes(memory)
    recovery = LegendaryRecovery({'pending': {'150': 0}, 'attempts': {'150': 1}})
    ready, closed = claims(store)
    for frame in range(0, 120 * 5000, 120):
        assert recovery.observe(replace(s, frame=frame), memory, frame, repeat=ready, blocked=closed) == ([], False)
    assert bytes(memory) == hidden
    assert observe(store, s, memory) == ([], False)
    walk(steps, 100)
    assert len(observe(store, s, memory)[0]) == 1
    assert claims(store) == ({150}, set())


@pytest.mark.parametrize('dex', [144, 145, 146, 150])
def test_returned_owned_legendary_uses_protected_capture_routine(dex):
    me = mon(level=100, hp=300, max_hp=300, moves=(33,), pp=(35,))
    enemy = mon(species=sid(dex), level=70, hp=200, max_hp=200)
    s = state(owned=frozenset({dex}), party=(me,), in_battle=1,
              items=((ITEMS['ULTRA_BALL'], 20),))
    # A Tackle whose critical at the top roll leaves it standing risks nothing, so it comes before a ball.
    assert choose_battle(s, me, enemy, 0, repeat_species=sid(dex)).kind == 'fight'
    assert choose_battle(replace(s, items=()), me, enemy, 0, repeat_species=sid(dex)).kind == 'run'
    assert choose_battle(s, me, enemy, 0, repeat_species=sid(dex), catch_attempts=50).kind == 'run'


def test_interval_change_starts_a_new_milestone_without_revoking_ready_claims(tracking, monkeypatch):
    store, steps = tracking
    s, memory = failed(owned=frozenset({150}), map=MAPS['PALLET_TOWN'])
    walk(steps, 100)
    observe(store, s, memory)
    monkeypatch.setattr(config, 'LEGENDARY_RETURN_STEPS', 500)
    assert observe(store, s, memory)[0] == []
    assert status(store)['remaining'] == 500
    assert claims(store)[0] == {150}
    CatchTracker(store, sorted(SUPPORTED)[0]).record('caught', 150)
    walk(steps, 499)
    observe(store, s, memory)
    assert status(store)['remaining'] == 1
    assert not claims(store)[0]
    walk(steps, 1)
    observe(store, s, memory)
    assert claims(store)[0] == {150}


def test_receipt_failure_does_not_consume_return(tracking):
    import sqlite3
    store, steps = tracking
    s, memory = failed(owned=frozenset({150}), map=MAPS['PALLET_TOWN'])
    walk(steps, 100)
    observe(store, s, memory)
    tracker = CatchTracker(store, sorted(SUPPORTED)[0])
    store.db.execute("CREATE TRIGGER reject_count BEFORE UPDATE ON kv WHEN NEW.k='capture-statistics-v1' "
                     "BEGIN SELECT RAISE(ABORT, 'failed')" + chr(59) + " END")
    with pytest.raises(sqlite3.IntegrityError, match='failed'):
        tracker.record('catch', 150)
    assert claims(store)[0] == {150}
    assert catch_status(store)['total'] == 0


def test_failed_return_expedition_leaves_room_for_retry():
    from test_strategy import flags
    c = Collection()
    c.returned_legendaries = {150}
    c.project = {'method': 'static', 'species': sid(150), 'legendary_return': True,
                 'repeat': True, 'initial_count': 0, 'flag': 'EVENT_BEAT_MEWTWO', 'key': 'return'}
    c.remaining = 180000
    c.observe(state(owned=frozenset({150}), event_flags=flags('EVENT_BEAT_MEWTWO')))
    assert c.project is None
    assert c.returned_legendaries == {150}


def test_disabled_walking_does_not_create_a_backlog_when_reenabled(tracking, monkeypatch):
    store, steps = tracking
    s, memory = failed(owned=frozenset({150}), map=MAPS['PALLET_TOWN'])
    monkeypatch.setattr(config, 'LEGENDARY_RETURN_STEPS', 0)
    observe(store, s, memory)
    walk(steps, 1000)
    monkeypatch.setattr(config, 'LEGENDARY_RETURN_STEPS', 100)
    assert observe(store, s, memory)[0] == []
    assert status(store)['remaining'] == 100
    walk(steps, 100)
    assert len(observe(store, s, memory)[0]) == 1


def test_a_reload_from_before_a_return_writes_it_again_without_a_second_notice(tracking):
    from pokesim import rewards
    store, steps = tracking
    play = [500]
    store.clock = lambda: play[0]
    s, memory = failed(owned=frozenset({150}), map=MAPS['PALLET_TOWN'])
    original = bytes(memory)
    walk(steps, 100)
    assert len(observe(store, s, memory)[0]) == 1
    returned = bytes(memory)
    # A save from after the return already holds its encounter.
    assert rewards.rewound(store, {'play_clock': {'frames': 600}}) == []
    # A save from before it does not, so the claim opens and the encounter is written again.
    memory[:] = original
    assert rewards.rewound(store, {'play_clock': {'frames': 400}}) == [('legendary', '150')]
    assert claims(store) == (set(), set())
    play[0] = 450
    assert observe(store, s, memory) == ([], True)
    assert bytes(memory) == returned and claims(store) == ({150}, set())


def test_a_restart_lets_the_new_games_legendaries_wait_at_home(tracking):
    store, steps = tracking
    s, memory = failed(owned=frozenset({150}), map=MAPS['PALLET_TOWN'])
    walk(steps, 100)
    observe(store, s, memory)
    CatchTracker(store, sorted(SUPPORTED)[0]).record('capture', 150)
    assert claims(store) == (set(), {150})
    store.restart(1, {})
    assert claims(store) == (set(), set())
    # The last game's caught Mewtwo no longer hides the new game's from Cerulean Cave.
    fresh = bytearray(len(memory))
    assert observe(store, replace(s, owned=frozenset()), fresh) == ([], False)
    assert fresh == bytes(len(memory))


def test_the_schema_moves_return_tickets_into_claims_rows_once(tmp_path):
    import json
    import sqlite3
    from pokesim import return_claims, rewards
    from pokesim.state import claims as ledger
    Store(tmp_path).close()
    gen1, gen2 = return_claims.KEYS
    with sqlite3.connect(tmp_path / 'pokesim.sqlite') as db:
        db.execute('PRAGMA user_version = 2')
        for key, tickets in ((gen1, {'150': {'cycle': 2, 'state': 'caught'}, '144': {'cycle': 2, 'state': 'available'}}),
                             (gen2, {'249': {'cycle': 1, 'state': 'pending'}})):
            db.execute('INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)',
                       (key, json.dumps({'cycle': 2, 'interval': 100, 'next_at': 300, 'tickets': tickets})))
    store = Store(tmp_path)
    try:
        assert {dex: row['state'] for dex, row in return_claims.rows(store.db).items()} == {
            150: ledger.CONSUMED, 144: ledger.DELIVERED, 249: ledger.OPEN}
        assert store.get(KEY) == store.get(gen2) == {'cycle': 2, 'interval': 100, 'next_at': 300}
        assert claims(store) == ({144}, {150})
        # A moved row has no frame, so no reload reopens it.
        assert rewards.rewound(store, {'play_clock': {'frames': 0}}) == []
    finally:
        store.close()
