import hashlib
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from pokesim.app.registry import identifier
from pokesim.runtime.participant import (PREFIX, _compact_released, _promote, _records,
                                          recover_storage, Participant)
from pokesim.store import Store


def committed(store):
    tid = identifier()
    stage = store.dir / 'interactions' / tid
    stage.mkdir(parents=True)
    raw = b'complete-private-checkpoint'
    path = stage / 'staged.state'
    path.write_bytes(raw)
    result = {'id': tid, 'decision': 'COMMIT', 'phase': 'committed', 'source_name': 'source.state',
              'source_metadata': {'format': 1, 'policy_state': {}, 'run_memory': {}},
              'staged': {'state_path': str(path), 'checkpoint_sha256': hashlib.sha256(raw).hexdigest()}}
    store.set(PREFIX + tid, result)
    return result


def test_recovery_publishes_only_committed_state_once(tmp_path):
    store = Store(tmp_path)
    record = committed(store)
    recover_storage(store)
    path = store.latest_state()
    assert store.checkpoint_metadata(path)['trade_id'] == record['id']
    assert store.get('trade_barrier') == record['id']
    assert len(store.events(types=['trade'])) == 1
    recover_storage(store)
    assert len(store.events(types=['trade'])) == 1
    assert store.get('trade_hold')['id'] == record['id']
    store.close()


@pytest.mark.parametrize('map_id,location', [(174, 'Indigo Plateau lobby'),
                                           (89, 'Vermilion Pokémon Center'),
                                           (None, 'Pokémon Center')])
def test_trade_journal_uses_the_owning_adventures_center(tmp_path, map_id, location):
    store = Store(tmp_path)
    try:
        record = committed(store)
        if map_id is not None:
            record['source_center_map'] = map_id
        _promote(store, record)
        assert store.events(types=['trade'])[0]['map'] == location
    finally:
        store.close()


def test_uncommitted_files_never_become_autosaves(tmp_path):
    store = Store(tmp_path)
    record = committed(store)
    record.update(decision=None, phase='staged')
    store.set(PREFIX + record['id'], record)
    recover_storage(store)
    assert store.latest_state() is None
    assert store.get('trade_hold')['id'] == record['id']
    with pytest.raises(ValueError, match='commit'):
        _promote(store, record)
    store.close()


def test_released_trade_cannot_rewind_later_gameplay(tmp_path):
    store = Store(tmp_path)
    record = committed(store)
    recover_storage(store)
    record['phase'] = 'released'
    store.set(PREFIX + record['id'], record)
    newer = store.write_checkpoint(b'newer-gameplay', {'policy_state': {}, 'run_memory': {}, 'trade_id': record['id']})
    before = newer.read_bytes()
    recover_storage(store)
    assert store.latest_state() == newer
    assert newer.read_bytes() == before
    store.close()


def test_damaged_commit_fails_closed_without_barrier_change(tmp_path):
    store = Store(tmp_path)
    record = committed(store)
    Path(record['staged']['state_path']).write_bytes(b'damaged')
    with pytest.raises(ValueError, match='checksum'):
        recover_storage(store)
    assert store.get('trade_barrier') is None
    assert not store.autosaves()
    store.close()


def test_abort_recovery_clears_only_its_own_hold(tmp_path):
    store = Store(tmp_path)
    tid = identifier()
    record = {'id': tid, 'decision': 'ABORT', 'phase': 'aborting'}
    store.set(PREFIX + tid, record)
    store.set('trade_hold', {'id': tid, 'phase': 'prepared'})
    store.set('interaction_preparation', {'id': tid, 'phase': 'ready'})
    recover_storage(store)
    assert store.get('trade_hold') is None
    assert store.get('interaction_preparation') is None
    assert store.get(PREFIX + tid)['phase'] == 'aborted'
    store.close()


def test_abort_before_prepare_leaves_a_permanent_tombstone(tmp_path):
    store = Store(tmp_path)
    participant = Participant(SimpleNamespace(store=store, emulator=None), SimpleNamespace())
    tid = identifier()
    assert participant.abort({'id': tid})['phase'] == 'aborted'
    assert store.get(PREFIX + tid)['decision'] == 'ABORT'
    with pytest.raises(ValueError, match='parameters changed'):
        participant.prepare({'id': tid, 'plan_digest': 'late', 'selected_key': 'late'})
    store.close()


@pytest.mark.parametrize('earlier', [None, 'aborted', 'released'])
def test_a_late_gen2_answer_leaves_the_trade_preparing_now_alone(tmp_path, earlier):
    """The late answer is a retried abort or release of an earlier exchange, or an abort of one that never
    began here."""
    from pokesim.gen2.preparation import Preparation
    from pokesim.gen2.trading import Participant as Gen2Participant
    store = Store(tmp_path)
    old, now = identifier(), identifier()
    if earlier:
        store.set(PREFIX + old, {'id': old, 'phase': earlier, 'decision': 'ABORT' if earlier == 'aborted' else 'COMMIT'})
    state = {'id': now, 'phase': 'travelling', 'time_capsule': True, 'original_party': ['kept-team']}
    store.set('interaction_preparation', state)
    saves = []
    emu = SimpleNamespace(generation=2, policy=SimpleNamespace(collection={}), _autosave=lambda: saves.append(1))
    emu.preparation = live = Preparation(emu, state)
    participant = Gen2Participant(SimpleNamespace(store=store, emulator=emu), SimpleNamespace())
    answer = participant.release if earlier == 'released' else participant.abort
    record = answer({'id': old})
    assert emu.preparation is live
    assert 'time_capsule_original' not in record and 'time_capsule_restore' not in emu.policy.collection
    assert store.get('interaction_preparation') == state and saves == []
    store.close()


@pytest.mark.parametrize('generation', [1, 2])
def test_an_abort_of_an_unfinished_exchange_leaves_another_preparation_running(tmp_path, generation):
    from pokesim.gen2.trading import Participant as Gen2Participant
    store = Store(tmp_path)
    old, now = identifier(), identifier()
    store.set(PREFIX + old, {'id': old, 'phase': 'preparing', 'decision': None, 'was_paused': True, 'was_manual': True})
    state = {'id': now, 'phase': 'travelling'}
    store.set('interaction_preparation', state)
    restored = []
    live = SimpleNamespace(state=state)
    emu = SimpleNamespace(generation=generation, preparation=live, paused=False, manual_mode=False,
                          policy=SimpleNamespace(collection={}, on_restore=lambda: restored.append(1)))
    owner = Gen2Participant if generation == 2 else Participant
    record = owner(SimpleNamespace(store=store, emulator=emu), SimpleNamespace()).abort({'id': old})
    assert (record['phase'], store.get(PREFIX + old)['phase']) == ('aborted', 'aborted')
    assert emu.preparation is live and store.get('interaction_preparation') == state
    assert not emu.paused and not emu.manual_mode and not restored
    store.close()


def test_startup_never_reads_finished_exchanges(tmp_path):
    """A released record holds a whole policy snapshot, which is slow to read."""
    store = Store(tmp_path)
    record = committed(store)
    record['phase'] = 'released'
    store.set(PREFIX + record['id'], record)
    pending = {'id': identifier(), 'decision': None, 'phase': 'preparing'}
    store.set(PREFIX + pending['id'], pending)
    assert [row['id'] for row in _records(store)] == [pending['id']]
    store.close()


def test_release_drops_the_staged_snapshot(tmp_path):
    store = Store(tmp_path)
    record = committed(store)
    recover_storage(store)
    participant = Participant(SimpleNamespace(store=store, emulator=None),
                              SimpleNamespace())
    participant.emu = SimpleNamespace(paused=True, policy=SimpleNamespace(on_restore=lambda: None),
                                      stuck_frame=0)
    store.set(PREFIX + record['id'], {**store.get(PREFIX + record['id']), 'phase': 'applied'})
    released = participant.release({'id': record['id']})
    assert released['phase'] == 'released'
    assert 'source_metadata' not in store.get(PREFIX + record['id'])
    store.close()


def test_compaction_only_strips_released_snapshots(tmp_path):
    store = Store(tmp_path)
    stale = committed(store)
    stale['phase'] = 'released'
    store.set(PREFIX + stale['id'], stale)
    live = committed(store)
    _compact_released(store)
    assert 'source_metadata' not in store.get(PREFIX + stale['id'])
    assert store.get(PREFIX + live['id'])['source_metadata'] == live['source_metadata']
    store.close()


def test_a_busy_emulator_answers_retryable_rather_than_internal_error(tmp_path):
    """runtime.call raises TimeoutError when the emulator thread is busy, an OSError and not a RuntimeError."""
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from pokesim.runtime.participant import install

    app = FastAPI()
    app.state.bootstrap = {'adventure_id': 'a' * 32, 'generation': 'b' * 32,
                           'settings': {'data_dir': str(tmp_path)}}
    store = SimpleNamespace(dir=tmp_path, get=lambda key: None, set=lambda key, value: None)

    def call(function, timeout=30):
        raise TimeoutError('The operation is still pending. Retry the same operation ID.')

    install(app, SimpleNamespace(call=call, store=store, emulator=SimpleNamespace()))
    response = TestClient(app).post('/internal/participant/stage', json={})
    assert response.status_code == 409, response.text
    assert 'Retry the same operation' in response.json()['detail']


@pytest.mark.parametrize('listing', ['inventory', 'manual-inventory'])
def test_a_busy_game_answers_an_inventory_request_busy_without_a_traceback(tmp_path, caplog, listing):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from pokesim.runtime.participant import install

    app = FastAPI()
    app.state.bootstrap = {'adventure_id': 'a' * 32, 'generation': 'b' * 32,
                           'settings': {'data_dir': str(tmp_path)}}
    store = SimpleNamespace(dir=tmp_path, get=lambda key: None, set=lambda key, value: None)

    def call(function, timeout=30):
        raise TimeoutError('The adventure is busy')

    install(app, SimpleNamespace(call=call, store=store, emulator=SimpleNamespace()))
    response = TestClient(app, raise_server_exceptions=False).get('/internal/participant/' + listing)
    assert response.status_code == 409, response.text
    assert response.json()['detail'] == 'The adventure is busy'
    assert not [record for record in caplog.records if record.exc_info]


def finished(store, phase, age):
    import os
    tid = identifier()
    folder = store.dir / 'interactions' / tid
    folder.mkdir(parents=True)
    (folder / 'staged.state').write_bytes(b'x' * 64)
    os.utime(folder, (age, age))
    store.set(PREFIX + tid, {'id': tid, 'phase': phase, 'decision': 'COMMIT' if phase == 'released' else 'ABORT',
                             'source_metadata': {'policy_state': 'p' * 4096}})
    return tid


def test_startup_keeps_only_the_newest_finished_exchange_folders(tmp_path):
    from pokesim.runtime.participant import _prune_finished
    store = Store(tmp_path)
    try:
        old = [finished(store, phase, 1000 + index) for index, phase in enumerate(['released', 'aborted'] * 3)]
        live = committed(store)['id']
        stray = store.dir / 'interactions' / 'no-record'
        stray.mkdir()
        assert _prune_finished(store, keep=2) == 4
        left = {path.name for path in (store.dir / 'interactions').iterdir()}
        assert left == {old[-2], old[-1], live, 'no-record'}
        assert _prune_finished(store, keep=0) == 0
    finally:
        store.close()


@pytest.mark.parametrize('ending', ['release', 'abort'])
def test_a_running_adventure_keeps_only_the_newest_finished_exchange_folders(tmp_path, ending):
    from pokesim.runtime.participant import KEEP_FINISHED
    store = Store(tmp_path)
    try:
        old = [finished(store, 'released', 1000 + index) for index in range(KEEP_FINISHED)]
        record = committed(store)
        if ending == 'release':
            store.set(PREFIX + record['id'], {**record, 'phase': 'applied'})
        else:
            store.set(PREFIX + record['id'], {**record, 'decision': None, 'phase': 'staged'})
        participant = Participant(SimpleNamespace(store=store, emulator=None), SimpleNamespace())
        participant.emu = SimpleNamespace(paused=True, policy=SimpleNamespace(on_restore=lambda: None),
                                          stuck_frame=0, preparation=None, manual_mode=False)
        getattr(participant, ending)({'id': record['id']})
        left = {path.name for path in (store.dir / 'interactions').iterdir()}
        assert left == {*old[1:], record['id']}
    finally:
        store.close()


def test_aborted_exchanges_lose_their_snapshot_like_released_ones(tmp_path):
    store = Store(tmp_path)
    try:
        tids = [finished(store, phase, 1000) for phase in ('released', 'aborted')]
        live = committed(store)['id']
        _compact_released(store)
        assert all('source_metadata' not in store.get(PREFIX + tid) for tid in tids)
        assert 'source_metadata' in store.get(PREFIX + live)
    finally:
        store.close()


@pytest.mark.parametrize('journal', ['delete', 'wal'])
def test_startup_gives_back_a_large_amount_of_free_database_space(tmp_path, journal):
    """In WAL the VACUUM writes the rebuilt file into the -wal, and the file keeps its size until a
    checkpoint moves the pages back."""
    from pokesim.runtime.participant import _reclaim
    store = Store(tmp_path)
    try:
        assert store.db.execute(f'PRAGMA journal_mode={journal}').fetchone()[0] == journal
        path = store.dir / 'pokesim.sqlite'
        wal = path.with_name('pokesim.sqlite-wal')
        for index in range(40):
            store.set(f'bulk:{index}', 'x' * 100_000)
        store.db.execute("DELETE FROM kv WHERE k LIKE 'bulk:%'")
        store.db.commit()
        grown = path.stat().st_size
        assert _reclaim(store, threshold=10 ** 9) == 0 and path.stat().st_size == grown
        assert _reclaim(store, threshold=2 ** 20) > 2 ** 20
        assert path.stat().st_size < grown / 4
        assert not wal.exists() or wal.stat().st_size == 0
        store.set('after', 1)
        assert store.get('after') == 1
    finally:
        store.close()


def test_startup_leaves_a_file_alone_whose_rebuild_could_outlast_the_start(tmp_path, monkeypatch):
    """Red had 573 MB in use. Its rebuild took longer than the 45 seconds a worker has, and it was started twice."""
    from pokesim.runtime import participant
    store = Store(tmp_path)
    try:
        for index in range(80):
            store.set(f'bulk:{index}', 'x' * 100_000)
        store.db.execute("DELETE FROM kv WHERE k LIKE 'bulk:1%'")
        store.db.commit()
        path = store.dir / 'pokesim.sqlite'
        grown = path.stat().st_size
        monkeypatch.setattr(participant, 'REBUILD_BYTES', 2 ** 20)
        assert participant._reclaim(store, threshold=2 ** 20) == 0 and path.stat().st_size == grown
        monkeypatch.setattr(participant, 'REBUILD_BYTES', 2 ** 30)
        assert participant._reclaim(store, threshold=2 ** 20) > 2 ** 20 and path.stat().st_size < grown
    finally:
        store.close()


@pytest.mark.skipif(not Path('/proc/self/fd').is_dir(), reason='needs /proc to see the open files')
def test_the_rebuilt_copy_waits_beside_the_database_and_not_in_the_temporary_folder(tmp_path):
    """Red's file of 1.7 GB could not shrink in a container whose /tmp holds 268 MB."""
    from pokesim.state import ledgers
    folder, seen = tmp_path / "a game's folder", set()
    folder.mkdir()
    db = sqlite3.connect(folder / 'pokesim.sqlite')

    def look():
        for file in Path('/proc/self/fd').iterdir():
            try:
                seen.add(os.readlink(file).removesuffix(' (deleted)'))
            except OSError:
                pass

    try:
        db.execute('CREATE TABLE bulk (v)')
        db.executemany('INSERT INTO bulk VALUES (?)', [('x' * 100_000,)] * 100)
        db.commit()
        db.set_progress_handler(look, 50)
        ledgers.vacuum(db)
        assert {Path(path).parent for path in seen if 'etilqs_' in path} == {folder}
        assert db.execute('PRAGMA temp_store_directory').fetchone() is None
    finally:
        db.close()


def test_startup_says_free_space_waits_for_a_later_checkpoint_while_another_connection_reads(
        tmp_path, monkeypatch, caplog):
    """A reader holds off the checkpoint, so the file keeps its size and the rebuilt pages sit in the -wal."""
    from pokesim.runtime.participant import _reclaim
    from pokesim.state import schema
    monkeypatch.setattr(schema, 'BUSY_SECONDS', 0.05)
    store = Store(tmp_path)
    reader = None
    try:
        path = store.dir / 'pokesim.sqlite'
        for index in range(40):
            store.set(f'bulk:{index}', 'x' * 100_000)
        store.db.execute("DELETE FROM kv WHERE k LIKE 'bulk:%'")
        store.db.commit()
        grown = path.stat().st_size
        reader = sqlite3.connect(path)
        reader.execute('BEGIN')
        reader.execute('SELECT count(*) FROM kv').fetchone()
        with caplog.at_level('INFO'):
            assert _reclaim(store, threshold=2 ** 20) == 0
        assert path.stat().st_size == grown
        messages = [record.getMessage() for record in caplog.records if record.name == 'pokesim.runtime.participant']
        assert len(messages) == 1 and 'reclaimed' not in messages[0]
        assert 'at a later checkpoint, since another connection was reading it' in messages[0]
    finally:
        if reader:
            reader.close()
        store.close()


def _silent_coordinator(tmp_path, monkeypatch, emulator, participant_type=None, start=0):
    """Install a participant on a wall clock the test moves, as a worker that starts at ``start`` does.
    Returns (note sender, clock mover, timers)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from pokesim.runtime import participant as module

    now, timers = [start], []
    monkeypatch.setattr(module, 'wall', lambda: now[0])
    monkeypatch.setattr(module, 'start_timer', lambda seconds, function: timers.append((now[0] + seconds, function)) or True)
    store = SimpleNamespace(dir=tmp_path, get=lambda key: None, set=lambda key, value: None)
    app = FastAPI()
    app.state.bootstrap = {'adventure_id': 'a' * 32, 'generation': 'b' * 32,
                           'settings': {'data_dir': str(tmp_path)}}
    module.install(app, SimpleNamespace(call=lambda function, timeout=30: function(), store=store, emulator=emulator),
                   *([participant_type] if participant_type else []))
    client = TestClient(app)

    def note(requests, **extra):
        response = client.post('/internal/participant/collection_demand', json={'requests': requests, **extra})
        assert response.status_code == 200, response.text

    def at(seconds):
        # Run the timers that are due by then, as their threads would.
        now[0] = seconds
        while due := [timer for timer in timers if timer[0] <= seconds]:
            timers.remove(due[0])
            due[0][1]()
    return note, at, timers


def _withdrawals(caplog):
    return sum('no note from the coordinator' in record.getMessage() for record in caplog.records)


def test_a_request_is_withdrawn_only_once_the_coordinator_falls_silent_on_the_wall_clock(tmp_path, monkeypatch, caplog):
    # The silence counts in wall time, since adventures play at different speeds.
    from pokesim.play_clock import PlayClock
    from pokesim.policies.collection import Collection
    from pokesim.runtime.participant import COORDINATOR_SILENCE_SECONDS as silence

    caplog.set_level('INFO', 'pokesim.runtime.participant')
    collection = Collection()
    note, at, timers = _silent_coordinator(
        tmp_path, monkeypatch, SimpleNamespace(policy=SimpleNamespace(collection=collection), play_clock=PlayClock()))
    note({'69': 2})
    at(1000)
    note({'69': 2})
    at(silence)
    assert collection.demand() == {69: 2}
    at(silence + 999)
    assert collection.demand() == {69: 2}
    at(silence + 1000)
    assert collection.demand() == {}
    note({'69': 1})
    at(2 * silence + 999)
    assert collection.demand() == {69: 1}
    at(2 * silence + 1000)
    assert collection.demand() == {}
    note({'69': 1})
    note({})
    assert collection.demand() == {}
    at(4 * silence)
    assert collection.demand() == {} and _withdrawals(caplog) == 2 and len(timers) == 1


def test_a_gen2_request_is_withdrawn_only_once_the_coordinator_falls_silent_on_the_wall_clock(tmp_path, monkeypatch, caplog):
    # The withdrawal acts as an empty note, so it also clears the peer supply and the peer count.
    from pokesim.gen2.trading import Participant
    from pokesim.runtime.participant import COORDINATOR_SILENCE_SECONDS as silence

    caplog.set_level('INFO', 'pokesim.runtime.participant')
    policy = SimpleNamespace(demand={})
    note, at, timers = _silent_coordinator(tmp_path, monkeypatch, SimpleNamespace(policy=policy), Participant)
    note({'69': 2}, supply=[16], peers=1)
    at(1000)
    note({'69': 2}, supply=[16], peers=1)
    at(silence + 999)
    assert (policy.demand, policy.peer_supply, policy.peers) == ({69: 2}, {16}, 1)
    at(silence + 1000)
    assert (policy.demand, policy.peer_supply, policy.peers) == ({}, set(), 0)
    note({'69': 1}, supply=[], peers=1)
    at(2 * silence + 999)
    assert policy.demand == {69: 1}
    at(2 * silence + 1000)
    assert policy.demand == {} and policy.peers == 0
    note({'69': 1}, supply=[16], peers=1)
    note({}, supply=[], peers=0)
    at(4 * silence)
    assert policy.demand == {} and _withdrawals(caplog) == 2 and len(timers) == 1


def test_a_saved_gen2_request_goes_a_full_silence_after_the_reload(tmp_path, monkeypatch):
    # A Gen II request comes back with the save, but no wall time does, so the silence counts from the reload.
    from pokesim.gen2.trading import Participant
    from pokesim.runtime.participant import COORDINATOR_SILENCE_SECONDS as silence

    reload = 50_000
    policy = SimpleNamespace(demand={69: 2})
    note, at, timers = _silent_coordinator(tmp_path, monkeypatch, SimpleNamespace(policy=policy), Participant,
                                           start=reload)
    at(reload + silence - 1)
    assert policy.demand == {69: 2}
    at(reload + silence)
    assert policy.demand == {}
    # A later reload of an older save brings the request back.
    policy.demand = {69: 2}
    at(reload + 2 * silence)
    assert policy.demand == {}
