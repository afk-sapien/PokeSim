"""Resolved legacy peer evidence must agree before either import becomes visible."""
from hashlib import sha1, sha256
import json
from pathlib import Path
import shutil
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from pokesim.app.legacy_import import import_pair, validate_pair
from pokesim.app.registry import LIBRARY_OWNER, Registry
from pokesim.checkpoints import CheckpointStore
from pokesim.store import Store


@pytest.fixture
def legacy(tmp_path):
    coordinator = tmp_path / 'legacy-coordinator'
    coordinator.mkdir()
    (coordinator / 'public').mkdir()
    (coordinator / 'policy.json').write_text(json.dumps({'peers': {'red': {}, 'blue': {}}}), encoding='utf-8')
    (coordinator / 'public' / 'status.json').write_text(json.dumps({'history': [{'id': '12345'}]}), encoding='utf-8')
    work = coordinator / 'transactions' / '12345'
    sources, roms, states, hashes = {}, {}, {}, {}
    for name in ('red', 'blue'):
        rom = tmp_path / f'{name}.gb'
        rom.write_bytes(name.encode())
        roms[name] = rom
        source = tmp_path / f'legacy-{name}'
        store = Store(source)
        store.set('trade_barrier', '12345')
        with store.lock, store.db:
            store.db.execute('INSERT INTO completed_trades VALUES (?)', ('trade:12345',))
        store.close()
        before = Store(work / 'before' / name)
        before.close()
        metadata = {'rom_sha1': sha1(rom.read_bytes()).hexdigest(), 'pyboy_version': '2.7.0',
                    'policy': 'strategic', 'policy_state': {}, 'run_memory': {}, 'trade_id': '12345'}
        path = CheckpointStore(work / 'after' / name).write_checkpoint(b'committed-' + name.encode(), metadata)
        states[name], hashes[name] = str(path), sha256(path.read_bytes()).hexdigest()
        CheckpointStore(source / 'states').write_checkpoint(b'progressed-' + name.encode(), metadata)
        sources[name] = source
    (work / 'result.json').write_text(json.dumps({'id': '12345', 'status': 'staged', 'states': states, 'hashes': hashes}),
                                      encoding='utf-8')
    registry = Registry(tmp_path / 'application')
    class Assets:
        def install_rom(self, raw, owner):
            return registry.add_rom(sha256(raw).hexdigest(), sha1(raw).hexdigest(), raw.decode())
    manager = SimpleNamespace(root=registry.root, registry=registry, assets=Assets(), default_owner=lambda: LIBRARY_OWNER,
        maintenance=threading.RLock(), suspended=False, validate_adventure_settings=lambda value: value)
    yield manager, sources, roms, coordinator
    registry.db.close()


def test_pair_registration_preserves_history_and_unblocks_both(legacy):
    manager, sources, roms, coordinator = legacy
    imported = import_pair(manager, sources=sources, roms=roms, coordinator_root=coordinator, stopped=True,
                           request_id='a' * 32)
    assert len(imported) == 2
    assert all(row['state'] == 'stopped' and not row['provenance']['trading_blocked'] for row in imported)
    assert len({row['provenance']['legacy_group_id'] for row in imported}) == 1
    for row in imported:
        with sqlite3.connect(manager.root / 'adventures' / row['id'] / 'pokesim.sqlite') as db:
            assert db.execute('SELECT id FROM completed_trades').fetchall() == [('trade:12345',)]
        peer = row['version']
        source_state = CheckpointStore(sources[peer] / 'states').latest_state()
        copied_state = manager.root / 'adventures' / row['id'] / 'states' / source_state.name
        assert copied_state.read_bytes() == source_state.read_bytes()
    assert imported == import_pair(manager, sources=sources, roms=roms, coordinator_root=coordinator,
                                   stopped=True, request_id='a' * 32)
    assert len(manager.registry.adventures()) == 2


@pytest.mark.parametrize('command', ['import-pair', 'import'])
def test_the_import_commands_keep_a_past_pair_trade_in_the_journal_and_the_counts(legacy, monkeypatch, capsys, command):
    from pokesim import activity_ledger, trade_statistics
    from pokesim.app import cli
    from pokesim.state import journal, ledgers
    manager, sources, roms, coordinator = legacy
    # What the old coordinator wrote to each game when it completed the exchange. Red sent a
    # Machoke and got a Vulpix.
    moved = {'red': (41, 82), 'blue': (82, 126)}
    for name, (sent, received) in moved.items():
        store = Store(sources[name])
        with store.transaction() as db:
            trade_statistics.record(db, 'legacy:12345', sent, received)
            journal.add(db, 1.0, 'trade', 'Traded with the other game', 'An old pair trade', 1, 4, 'PALLET TOWN')
        before = activity_ledger.status(store)['pokemon']
        store.close()
        assert sum(row['traded_out'] for row in before) == sum(row['traded_in'] for row in before) == 1
        moved[name] = before
    manager.close = lambda: None
    monkeypatch.setattr('pokesim.app.manager.Manager', lambda root: manager)
    if command == 'import-pair':
        arguments = ['--red', sources['red'], '--blue', sources['blue'], '--red-rom', roms['red'], '--blue-rom', roms['blue'],
                     '--coordinator-root', coordinator]
    else:
        arguments = [sources['red'], '--rom', roms['red'], '--name', 'Red alone']
    cli.main([command, *map(str, arguments), '--stopped'])
    printed = json.loads(capsys.readouterr().out)
    rows = printed['adventures'] if command == 'import-pair' else [printed]
    assert [row['version'] for row in rows] == (['red', 'blue'] if command == 'import-pair' else ['red'])
    for row in rows:
        store = Store(manager.root / 'adventures' / row['id'])
        with store.transaction() as db:
            assert [row[0] for row in db.execute('SELECT id FROM completed_trades')] == ['trade:12345']
            assert ledgers.legacy_trades(db) == 1
        assert [(event['title'], event['body']) for event in store.events(types=['trade'])] == [
            ('Traded with the other game', 'An old pair trade')]
        assert activity_ledger.status(store)['pokemon'] == moved[row['version']]
        assert store.get('trade_barrier') == '12345'
        store.close()


def test_a_traded_adventure_imported_alone_says_in_plain_words_why_trading_is_off(legacy):
    from pokesim.app.migration import import_directory
    manager, sources, roms, _ = legacy
    row = import_directory(manager, sources['red'], rom=roms['red'], name='Red alone', stopped=True)
    assert row['provenance']['trading_blocked'] is True
    # The Library card shows the reason: what is wrong and what to do, without migration jargon.
    reason = row['provenance']['reason']
    assert reason.startswith('Trading is off') and 'still plays' in reason and 'pokesim import-pair' in reason
    assert 'coherent' not in reason and 'peers' not in reason


def test_an_adventure_imported_before_the_plain_wording_reads_it_too(legacy):
    from pokesim.app.migration import import_directory
    from pokesim.app.registry import BLOCKED_REASON, OLD_BLOCKED_REASON
    manager, sources, roms, _ = legacy
    row = import_directory(manager, sources['red'], rom=roms['red'], name='Red alone', stopped=True)
    manager.registry.update(row['id'], provenance={**row['provenance'], 'reason': OLD_BLOCKED_REASON})
    assert manager.registry.adventure(row['id'])['provenance']['reason'] == BLOCKED_REASON
    # Any other stored reason reads as stored.
    manager.registry.update(row['id'], provenance={**row['provenance'], 'reason': 'Restored backup copies do not automatically trade'})
    assert manager.registry.adventure(row['id'])['provenance']['reason'] == 'Restored backup copies do not automatically trade'


def test_stopped_confirmation_required(legacy):
    manager, sources, roms, coordinator = legacy
    with pytest.raises(ValueError, match='stopped'):
        import_pair(manager, sources=sources, roms=roms, coordinator_root=coordinator)
    assert manager.registry.adventures() == []


@pytest.mark.parametrize('fault', ['active', 'hold', 'barrier', 'lineage', 'status', 'hash', 'rom'])
def test_incomplete_legacy_evidence_never_imports_either_peer(legacy, fault):
    manager, sources, roms, coordinator = legacy
    if fault == 'active':
        (coordinator / 'active.json').write_text('{}', encoding='utf-8')
    elif fault in {'hold', 'barrier'}:
        store = Store(sources['red'])
        store.set('trade_hold' if fault == 'hold' else 'trade_barrier', {'id': '12345'} if fault == 'hold' else 'other')
        store.close()
    elif fault == 'lineage':
        with sqlite3.connect(sources['red'] / 'pokesim.sqlite') as db:
            db.execute('INSERT INTO completed_trades VALUES (?)', ('trade:unknown',))
    elif fault == 'status':
        (coordinator / 'public' / 'status.json').write_text('{"history": []}', encoding='utf-8')
    elif fault == 'hash':
        path = next((coordinator / 'transactions' / '12345' / 'after' / 'red').glob('*.state'))
        path.write_bytes(b'corrupted')
    else:
        roms['red'].write_bytes(b'wrong-rom')
    with pytest.raises(ValueError):
        import_pair(manager, sources=sources, roms=roms, coordinator_root=coordinator, stopped=True)
    assert manager.registry.adventures() == []
    assert not manager.suspended


def test_copy_failure_cannot_register_half_a_pair(legacy, monkeypatch):
    manager, sources, roms, coordinator = legacy
    import pokesim.app.legacy_import as importer
    copy = importer._copy
    count = 0
    def fail_second(source, destination):
        nonlocal count
        count += 1
        if count == 2:
            raise OSError('Injected copy failure')
        copy(source, destination)
    monkeypatch.setattr(importer, '_copy', fail_second)
    with pytest.raises(OSError, match='copy failure'):
        import_pair(manager, sources=sources, roms=roms, coordinator_root=coordinator, stopped=True)
    assert manager.registry.adventures() == []


def test_peer_lineage_cannot_be_inferred_without_before_database(legacy):
    manager, sources, roms, coordinator = legacy
    (coordinator / 'transactions' / '12345' / 'before' / 'blue' / 'pokesim.sqlite').unlink()
    with pytest.raises(ValueError, match='missing'):
        validate_pair(sources, roms, coordinator)


def test_request_id_cannot_be_reused_with_changed_names(legacy):
    manager, sources, roms, coordinator = legacy
    import_pair(manager, sources=sources, roms=roms, coordinator_root=coordinator, stopped=True,
                request_id='a' * 32)
    with pytest.raises(ValueError, match='different sources'):
        import_pair(manager, sources=sources, roms=roms, coordinator_root=coordinator, stopped=True,
                    request_id='a' * 32, names={'red': 'Changed'})


def test_database_failure_rolls_back_both_import_rows(legacy):
    manager, sources, roms, coordinator = legacy
    connection = manager.registry.db
    class FailSecondAdventure:
        calls = 0
        def __getattr__(self, name):
            return getattr(connection, name)
        def __enter__(self):
            connection.__enter__()
            return self
        def __exit__(self, *args):
            return connection.__exit__(*args)
        def execute(self, sql, *args):
            if sql.startswith('INSERT INTO adventures'):
                self.calls += 1
                if self.calls == 2:
                    raise sqlite3.OperationalError('Injected registry failure')
            return connection.execute(sql, *args)
    manager.registry.db = FailSecondAdventure()
    with pytest.raises(sqlite3.OperationalError, match='registry failure'):
        import_pair(manager, sources=sources, roms=roms, coordinator_root=coordinator, stopped=True)
    assert manager.registry.adventures() == []
    assert list((manager.root / 'adventures').iterdir()) == []


@pytest.mark.parametrize('kind', ['mew_event', 'league_reward'])
def test_reward_barrier_lineage_is_preserved(legacy, kind):
    manager, sources, roms, coordinator = legacy
    result_path = coordinator / 'transactions' / '12345' / 'result.json'
    result = json.loads(result_path.read_text(encoding='utf-8'))
    result['kind'] = kind
    result_path.write_text(json.dumps(result), encoding='utf-8')
    (coordinator / 'public' / 'status.json').write_text(json.dumps({'history': [], 'events': [{'id': '12345'}]}),
                                                        encoding='utf-8')
    for source in sources.values():
        store = Store(source)
        with store.lock, store.db:
            store.db.execute('DELETE FROM completed_trades')
            store.db.execute('INSERT INTO completed_events VALUES (?)', ('12345',))
        store.set('league_rewards', {'earned': 3, 'delivered': 2})
        store.close()
    rows = import_pair(manager, sources=sources, roms=roms, coordinator_root=coordinator, stopped=True)
    for row in rows:
        store = Store(manager.root / 'adventures' / row['id'])
        assert store.get('league_rewards') == {'earned': 3, 'delivered': 2}
        assert not row['provenance']['trading_blocked']
        store.close()


def test_running_coordinator_lock_blocks_import(legacy):
    from pokesim.platform_io import lock_file
    manager, sources, roms, coordinator = legacy
    with (coordinator / 'lock').open('a+b') as stream:
        lock_file(stream)
        with pytest.raises(BlockingIOError):
            import_pair(manager, sources=sources, roms=roms, coordinator_root=coordinator, stopped=True)
    assert manager.registry.adventures() == []
    assert not manager.suspended


def test_destination_inside_source_is_rejected_before_copy(legacy):
    manager, sources, roms, coordinator = legacy
    manager.root = sources['red'] / 'nested-application'
    with pytest.raises(ValueError, match='legacy source'):
        import_pair(manager, sources=sources, roms=roms, coordinator_root=coordinator, stopped=True)
