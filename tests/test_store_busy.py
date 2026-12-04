"""Busy writes to the stores, docs/design/store-busy-writes.md."""
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokesim import stall_truth
from pokesim.app.auth import AuthStore
from pokesim.app.registry import Registry
from pokesim.runtime.emulator import BEFORE_RESTART_CHECKPOINT
from pokesim.state import schema, tracking
from pokesim.store import Store


def wal_only_rows(path, table, columns, rows):
    """A WAL database at ``path`` whose ``table`` is in the file and whose ``rows`` are only in its -wal.

    The connection comes back open, since a clean close would move the rows into the file. The caller
    copies the file and the -wal, then closes it.
    """
    db = sqlite3.connect(path)
    db.execute('PRAGMA journal_mode=wal')
    db.execute('PRAGMA wal_autocheckpoint=0')
    db.execute(f'CREATE TABLE {table} ({", ".join(columns)})')
    db.commit()
    db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    db.executemany(f'INSERT INTO {table} VALUES ({",".join("?" * len(columns))})', rows)
    db.commit()
    return db


def holder(path):
    """A second connection that holds the write lock on ``path`` until it is closed."""
    other = sqlite3.connect(path, isolation_level=None)
    other.execute('BEGIN IMMEDIATE')
    return other


def waited(connection):
    """How long a write on ``connection`` waits for the held lock before it fails busy."""
    start = time.monotonic()
    with pytest.raises(sqlite3.OperationalError) as failed:
        connection.execute('BEGIN IMMEDIATE')
    assert schema.busy(failed.value)
    return time.monotonic() - start


def test_every_writer_waits_the_one_busy_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(schema, 'BUSY_SECONDS', 0.05)
    adventure = tmp_path / 'adventure'
    adventure.mkdir()
    registry = Registry(tmp_path / 'application')
    accounts = AuthStore(tmp_path / 'application')
    store = schema.connect(adventure / 'pokesim.sqlite')
    try:
        for path, connection in ((adventure / 'pokesim.sqlite', store), (registry.root / 'app.sqlite', registry.db),
                                 (accounts.path, accounts.db)):
            other = holder(path)
            try:
                assert waited(connection) < 1
            finally:
                other.close()
        other = holder(adventure / 'pokesim.sqlite')
        try:
            start = time.monotonic()
            stall_truth.lifecycle(adventure, 'restart', 'owner')
            assert time.monotonic() - start < 1
        finally:
            other.close()
    finally:
        store.close()
        registry.db.close()
        accounts.db.close()


# The nine hooks of section 4. Each builds its tracker and gives back the hook to fire and what it has
# written so far: the receipts and the count they stand behind.

def rows(store, table):
    return store.db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]


def tally(store, kind):
    return store.db.execute('SELECT COALESCE(SUM(total), 0) FROM activity_counts WHERE kind=?', (kind,)).fetchone()[0]


def gen1_activity(store):
    from test_activity_ledger import action
    from pokesim.activity_ledger import KEY, ActivityLedger
    from pokesim.catches import SUPPORTED
    tracker = ActivityLedger(store, sorted(SUPPORTED)[0])
    store.set(KEY, {'started_at': 123, 'available': True})
    return lambda: action(tracker, 'wild'), lambda: (rows(store, 'activity_receipts'), tally(store, 'wild'))


def gen2_activity(store):
    from test_gen2_activity import Emulator, fake_data
    from pokesim.gen2 import activity
    pb = Emulator()
    activity.Ledger(store, fake_data(), fresh=True).attach(pb)
    pb.memory.put('wBattleMode', 1)
    pb.memory.put('wTempEnemyMonSpecies', 16)
    return lambda: pb.run('InitEnemyWildmon'), lambda: (rows(store, 'activity_receipts'), tally(store, 'wild'))


def gen1_shiny(store):
    from pokesim.shiny import ShinyTracker, status
    tracker = ShinyTracker(store, 'ea9bcae617fdf159b045185467ae58b2e4a48b9a')
    memory = bytearray(65536)
    memory[0xcfe5] = 153
    memory[0xcff1:0xcff3] = b'\x2a\xaa'
    memory[0xd057] = 1
    pb = SimpleNamespace(memory=memory)
    return lambda: tracker.encounter(pb), lambda: (rows(store, tracking.SHINY_RECEIPTS[1]), status(store)['seen'])


def gen1_catch(store):
    from test_catches import capture
    from pokesim.catches import SUPPORTED, CatchTracker, status
    tracker = CatchTracker(store, sorted(SUPPORTED)[0], fresh=True)
    return lambda: tracker.completed(capture()), lambda: (rows(store, 'capture_receipts'), status(store)['total'])


GEN2 = {'wBattleMode': 0xD22D, 'wBattleType': 0xD230, 'wWildMon': 0xD20C, 'wEnemyMonDVs': 0xD206,
        'wEnemyMonSpecies': 0xD1F0, 'wContestMonSpecies': 0xDCE7, 'wPartySpecies': 0xDA00, 'wPartyMons': 0xDA10}


def gen2_tracker(store, **values):
    """A Gold tracker over a flat bus that holds ``values`` at the symbols above."""
    from test_gen2_shiny import Ram
    from pokesim.gen2.tracking import Tracker
    data = SimpleNamespace(game='gold', symbols={name: (1, address) for name, address in GEN2.items()})
    ram = Ram(data)
    for name, value in values.items():
        ram.put(name, value)
    return Tracker(store, data, fresh=True), SimpleNamespace(memory=ram)


def shinies(store, kind):
    from pokesim import shiny
    return rows(store, tracking.SHINY_RECEIPTS[2]), shiny.status(store, 2)[kind]


def captures(store):
    from pokesim.gen2.tracking import CAPTURES
    return rows(store, 'capture_receipts'), store.get(CAPTURES)['total']


def gen2_hatch(store):
    egg = bytearray(48)
    egg[0] = 25
    egg[21:23] = b'\x2a\xaa'
    tracker, pb = gen2_tracker(store, wPartySpecies=bytes((0xFD, 0xFF)), wPartyMons=bytes(egg))
    return lambda: tracker.hatching(pb), lambda: shinies(store, 'acquired')


def gen2_shiny(store):
    tracker, pb = gen2_tracker(store, wEnemyMonSpecies=130, wBattleMode=1, wEnemyMonDVs=b'\x2a\xaa')
    return lambda: tracker.encountered(pb), lambda: shinies(store, 'seen')


def gen2_contest_shiny(store):
    tracker, pb = gen2_tracker(store, wEnemyMonSpecies=123, wBattleMode=1, wBattleType=6, wEnemyMonDVs=b'\x2a\xaa')
    return lambda: tracker.contest_caught(pb), lambda: shinies(store, 'acquired')


def gen2_contest_keep(store):
    tracker, pb = gen2_tracker(store, wContestMonSpecies=123)
    return lambda: tracker.contest_kept(pb), lambda: captures(store)


def gen2_catch(store):
    tracker, pb = gen2_tracker(store, wWildMon=19, wBattleMode=1)
    return lambda: tracker.captured(pb), lambda: captures(store)


HOOKS = {'gen1-activity': gen1_activity, 'gen2-activity': gen2_activity, 'gen1-shiny': gen1_shiny,
         'gen1-catch': gen1_catch, 'gen2-hatch': gen2_hatch, 'gen2-shiny': gen2_shiny,
         'gen2-contest-shiny': gen2_contest_shiny, 'gen2-contest-keep': gen2_contest_keep, 'gen2-catch': gen2_catch}


@pytest.fixture
def busy_store(tmp_path, monkeypatch):
    """A store whose writes give up after 0.05 seconds, as a hosted one does after BUSY_SECONDS."""
    monkeypatch.setattr(schema, 'BUSY_SECONDS', 0.05)
    store = Store(tmp_path)
    yield store
    store.close()


@pytest.mark.parametrize('hook', HOOKS.values(), ids=HOOKS)
def test_a_hook_write_waits_out_a_busy_database_and_lands_once(busy_store, hook):
    """A busy write raised out of the tick and lost the receipt and its count together."""
    fire, written = hook(busy_store)
    other = holder(busy_store.dir / 'pokesim.sqlite')
    try:
        fire()
        assert written() == (0, 0)
    finally:
        other.close()
    assert busy_store.flush_hook_writes()
    assert written() == (1, 1)
    fire()
    assert busy_store.flush_hook_writes() and written() == (1, 1)


def queue_a_catch(store):
    """Queue a hook write behind a busy database and return the connection that holds it.

    The write keeps a catch receipt, which a new game resets, and a wild encounter tally, which it keeps.
    """
    from pokesim.activity_ledger import increment

    def write(db):
        tracking.add_capture(db, 'catch', 25, time.time())
        if tracking.add_activity_receipt(db, 'wild', b'wild'):
            increment(db, 'wild', 25)
    other = holder(store.dir / 'pokesim.sqlite')
    store.hook_write(write)
    assert rows(store, 'capture_receipts') == 0
    return other


@pytest.fixture(params=[1, 2], ids=['gen1', 'gen2'])
def emu(request, tmp_path, monkeypatch):
    from test_restart_failures import old_game
    monkeypatch.setattr(schema, 'BUSY_SECONDS', 0.05)
    if request.param == 2:
        from pokesim.gen2 import emulator as module
        monkeypatch.setattr(module, 'Policy', lambda *args, **kwargs: SimpleNamespace(trade_preferences=None))
    emu = old_game(tmp_path, request.param)
    yield emu
    emu.store.close()


def test_a_write_queued_before_a_rewind_lands_before_the_load(emu):
    """The write belongs to play that happened, so it lands first, as an immediate write would have."""
    emu.store.write_checkpoint(b'old', emu._manifest(), 'old.state')
    queue_a_catch(emu.store).close()
    loaded = []
    emu._load_state_file = Mock(side_effect=lambda path: loaded.append(rows(emu.store, 'capture_receipts')))
    assert emu.replace_game('load_state', 'old.state') is None
    assert loaded == [1]


def test_a_write_queued_before_a_new_game_lands_in_the_old_game(emu):
    """Written after the restart, the old game's catch would count in the new game."""
    queue_a_catch(emu.store).close()
    assert emu.replace_game('restart') is None
    assert emu.store.flush_hook_writes()
    assert rows(emu.store, 'capture_receipts') == 0 and tally(emu.store, 'wild') == 1


def test_a_new_game_waits_while_the_queued_write_cannot_land(emu):
    from test_restart_failures import OLD_GOAL
    from pokesim.runtime.emulator import HOOK_WRITES_WAIT
    other = queue_a_catch(emu.store)
    try:
        assert emu.replace_game('restart') == HOOK_WRITES_WAIT
        assert emu.store.get('policy_state') == OLD_GOAL and len(emu.store.autosaves()) == 2
        assert emu.store.state_path(BEFORE_RESTART_CHECKPOINT) is None
        emu._boot.assert_not_called()
    finally:
        other.close()
    assert emu.store.flush_hook_writes() and rows(emu.store, 'capture_receipts') == 1


def test_a_reload_writes_what_is_queued_first_and_loads_anyway_while_busy(emu, monkeypatch):
    """A guard's reload or a recovery cannot wait, and no load reads a row the hooks write."""
    loaded = []

    def metadata(path):
        loaded.append(rows(emu.store, 'capture_receipts'))
        raise ValueError('stop before the load')
    monkeypatch.setattr(emu.store, 'checkpoint_metadata', metadata)
    other = queue_a_catch(emu.store)
    try:
        with pytest.raises(ValueError, match='before the load'):
            emu._load_state_file(emu.store.states / 'old.state')
    finally:
        other.close()
    with pytest.raises(ValueError, match='before the load'):
        emu._load_state_file(emu.store.states / 'old.state')
    assert loaded == [0, 1]
