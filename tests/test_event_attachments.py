"""Routine journal entries keep their screenshot and save only for the newest few. Milestones keep their
screenshot and their save for the first of each kind and the newest repeats."""
import os
import time
from types import SimpleNamespace

import pytest

from pokesim import config
from pokesim.events import Event, RunMemory, diff
from pokesim.gen2 import journal as gen2_journal
from pokesim.gen2.emulator import Event as Gen2Event
from pokesim.ram import PartyMon
from pokesim.runtime import emulator
from pokesim.store import ATTACHMENT_ROUND, Store
from pokesim.web.event_page import render_event
from test_events import snap
from test_gen2_journal import FAMILIES, PIKACHU, RAICHU, member, snap as gen2_snap

MANIFEST = {'policy_state': {}, 'run_memory': {}, 'generation': 2}


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    yield store
    store.close()


def routine(store, title='Arrived at Route 29'):
    return store.add_event(Event('map', title, priority=2), snap(), b'png', b'state', MANIFEST)


def files(store, eid):
    return [store.shots / f'{eid}.png', store.states / f'event-{eid}.state', store.states / f'event-{eid}.json']


def kept(store, eid):
    row = store.event(eid)
    return row['shot'] is not None and row['state'] is not None and all(path.exists() for path in files(store, eid))


def test_the_default_keeps_five_hundred():
    assert config.EVENT_ATTACHMENT_KEEP == 500


def test_routine_entries_past_the_cap_lose_their_attachments_oldest_first(store):
    ids = [routine(store) for _ in range(5)]
    assert store.prune_attachments(2) == 3
    for eid in ids[:3]:
        row = store.event(eid)
        assert row['title'] == 'Arrived at Route 29', 'the journal text is kept forever'
        assert row['shot'] is None and row['state'] is None
        assert not any(path.exists() for path in files(store, eid)), 'the sidecar goes with its save'
    assert all(kept(store, eid) for eid in ids[3:])
    assert store.prune_attachments(2) == 0


def test_the_cap_keeps_the_newest_as_entries_arrive(store):
    first = routine(store)
    second = routine(store)
    assert store.prune_attachments(2) == 0
    third = routine(store)
    assert store.prune_attachments(2) == 1
    assert not kept(store, first) and kept(store, second) and kept(store, third)


def test_zero_keeps_every_attachment(store):
    ids = [routine(store) for _ in range(4)]
    assert store.prune_attachments(0) == 0
    assert all(kept(store, eid) for eid in ids)


def test_milestones_keep_their_attachments_and_do_not_count_toward_the_cap(store):
    badge = store.add_event(Event('badge', 'Earned the Zephyr Badge', priority=5), snap(), b'png', b'state', MANIFEST)
    catch = store.add_event(Event('catch', 'Caught Sentret', priority=4), snap(), b'png', None)
    ids = [routine(store) for _ in range(3)]
    assert store.prune_attachments(1) == 2
    assert kept(store, badge)
    assert store.event(catch)['shot'] == f'{catch}.png' and (store.shots / f'{catch}.png').exists()
    assert not kept(store, ids[0]) and not kept(store, ids[1]) and kept(store, ids[2])


def test_entries_with_only_a_screenshot_count_as_routine(store):
    faints = [store.add_event(Event('faint', 'Pidgey fainted', priority=1), snap(), b'png', None) for _ in range(3)]
    assert store.prune_attachments(1) == 2
    assert [store.event(eid)['shot'] for eid in faints] == [None, None, f'{faints[2]}.png']


def milestone(store, kind, title, priority=5):
    return store.add_event(Event(kind, title, priority=priority), snap(), b'png', b'state', MANIFEST)


def save_kept(store, eid):
    return store.event(eid)['state'] is not None and (store.states / f'event-{eid}.state').exists()


def test_the_default_keeps_a_thousand_repeat_milestone_saves():
    assert config.EVENT_MILESTONE_SAVE_KEEP == 1000


def test_repeat_league_victories_past_the_cap_lose_only_their_save_oldest_first(store):
    wins = [milestone(store, 'champion', f'Champion! League victory #{number}') for number in range(1, 6)]
    assert store.prune_milestone_saves(2) == 2
    assert save_kept(store, wins[0]), 'the first League victory keeps its save forever'
    for eid in wins[1:3]:
        row = store.event(eid)
        assert row['state'] is None and row['title'].startswith('Champion!')
        assert row['shot'] == f'{eid}.png' and (store.shots / f'{eid}.png').exists(), 'the journal keeps its screenshot'
        assert not (store.states / f'event-{eid}.state').exists() and not (store.states / f'event-{eid}.json').exists()
    assert all(save_kept(store, eid) for eid in wins[3:])
    assert store.prune_milestone_saves(2) == 0


def test_the_first_of_each_kind_keeps_its_save_and_does_not_count_toward_the_cap(store):
    firsts = [milestone(store, 'badge', 'Earned the Zephyr Badge'),
              milestone(store, 'catch', 'Caught Sentret', priority=4),
              milestone(store, 'trainer', 'Defeated Will')]
    rematches = [milestone(store, 'trainer', 'Defeated Will') for _ in range(3)]
    assert store.prune_milestone_saves(1) == 2
    assert all(save_kept(store, eid) for eid in firsts)
    assert [save_kept(store, eid) for eid in rematches] == [False, False, True]


def test_a_kind_whose_first_entry_has_no_save_keeps_its_oldest_save(store):
    store.add_event(Event('evolve', 'Pidgey evolved into Pidgeotto', priority=4), snap(), b'png', None)
    later = [milestone(store, 'evolve', 'Pidgey evolved into Pidgeotto', priority=4) for _ in range(3)]
    assert store.prune_milestone_saves(1) == 1
    assert [save_kept(store, eid) for eid in later] == [True, False, True]


def test_zero_keeps_every_milestone_save(store):
    wins = [milestone(store, 'champion', f'Champion! League victory #{number}') for number in range(1, 4)]
    assert store.prune_milestone_saves(0) == 0
    assert all(save_kept(store, eid) for eid in wins)


def test_routine_entries_are_left_to_the_routine_cap(store):
    ids = [routine(store) for _ in range(3)]
    assert store.prune_milestone_saves(1) == 0
    assert store.prune_milestone_shots(1) == 0
    assert all(kept(store, eid) for eid in ids)


def shot_kept(store, eid):
    return store.event(eid)['shot'] == f'{eid}.png' and (store.shots / f'{eid}.png').exists()


def test_the_default_keeps_a_thousand_repeat_milestone_screenshots():
    assert config.EVENT_MILESTONE_SHOT_KEEP == 1000


def test_repeat_milestones_past_the_cap_lose_only_their_screenshot_oldest_first(store):
    wins = [milestone(store, 'champion', f'Champion! League victory #{number}') for number in range(1, 6)]
    assert store.prune_milestone_shots(2) == 2
    assert shot_kept(store, wins[0]), 'the first League victory keeps its screenshot forever'
    for eid in wins[1:3]:
        row = store.event(eid)
        assert row['shot'] is None and row['title'].startswith('Champion!'), 'the journal keeps its text'
        assert not (store.shots / f'{eid}.png').exists()
        assert save_kept(store, eid), 'the save follows its own cap'
    assert all(shot_kept(store, eid) for eid in wins[3:])
    assert store.prune_milestone_shots(2) == 0


def test_thousands_of_rematches_keep_each_first_and_the_newest_thousand(store):
    firsts = [milestone(store, 'badge', 'Earned the Zephyr Badge'),
              milestone(store, 'catch', 'Caught Sentret', priority=4),
              milestone(store, 'evolve', 'Pidgey evolved into Pidgeotto', priority=4)]
    rematches = [store.add_event(Event('trainer', 'Defeated Will', priority=4), snap(), b'png', None)
                 for _ in range(3001)]
    # Each autosave clears one round, so a long journal never holds the game for long.
    assert [store.prune_milestone_shots(1000) for _ in range(5)] == [ATTACHMENT_ROUND] * 4 + [0]
    assert all(shot_kept(store, eid) for eid in firsts)
    assert shot_kept(store, rematches[0]), 'the first win over Will keeps its screenshot'
    assert not any(store.event(eid)['shot'] for eid in rematches[1:2001])
    assert all(shot_kept(store, eid) for eid in rematches[2001:])
    assert len(list(store.shots.iterdir())) == 3 + 1 + 1000
    assert store.event(rematches[1])['title'] == 'Defeated Will'


def gen1_evolution(nick):
    before = snap(party=(PartyMon(0x99, 30, 30, 16, nick),))
    after = snap(party=(PartyMon(0x09, 35, 35, 16, nick),), owned=frozenset({1, 2}), seen=frozenset({1, 2}))
    [event] = diff(before, after, RunMemory(seen_maps={1}))
    return event


def gen2_evolution(nick):
    before, after = (SimpleNamespace(**{**vars(member(species, 30)), 'nick': nick}) for species in (PIKACHU, RAICHU))
    [event] = gen2_journal.party_events(gen2_snap(party=(before,)), gen2_snap(party=(after,)), FAMILIES, Gen2Event)
    return event


@pytest.mark.parametrize('evolution', [gen1_evolution, gen2_evolution])
def test_evolutions_of_one_species_pair_under_different_nicknames_are_one_kind(store, evolution):
    ids = [store.add_event(evolution(nick), snap(), b'png', None) for nick in ('SPROUT', 'LEAF', 'BUDDY')]
    assert store.prune_milestone_shots(1) == 1
    assert [shot_kept(store, eid) for eid in ids] == [True, False, True], 'the first stays, then the newest repeat'
    assert store.event(ids[1])['title'] == evolution('LEAF').title, 'the journal keeps its text'
    assert store.prune_milestone_shots(1) == 0


def test_an_evolution_written_before_species_pairs_keeps_the_kind_its_title_gave_it(store):
    # Entries of older versions name the Pokémon in the title and carry no pair, so each is the first of its kind.
    old = [store.add_event(Event('evolve', f'{nick} evolved into Ivysaur!', priority=4), snap(), b'png', None)
           for nick in ('SPROUT', 'LEAF', 'BUDDY')]
    assert store.prune_milestone_shots(1) == 0
    new = [store.add_event(gen1_evolution(nick), snap(), b'png', None) for nick in ('SEED', 'MOSS', 'FERN')]
    assert store.prune_milestone_shots(1) == 1
    assert all(shot_kept(store, eid) for eid in old)
    assert [shot_kept(store, eid) for eid in new] == [True, False, True]


def test_a_milestone_with_no_screenshot_shows_none_on_its_page(store):
    wins = [milestone(store, 'champion', f'Champion! League victory #{number}') for number in range(1, 4)]
    store.prune_milestone_shots(1)
    page = render_event(dict(store.event(wins[1])), can_rewind=False)
    assert 'Champion! League victory #2' in page and '<img class="shot"' not in page


def test_zero_keeps_every_milestone_screenshot(store):
    wins = [milestone(store, 'champion', f'Champion! League victory #{number}') for number in range(1, 4)]
    assert store.prune_milestone_shots(0) == 0
    assert all(shot_kept(store, eid) for eid in wins)


def test_retention_deletes_old_routine_entries_and_keeps_old_milestones(store):
    """prune_milestone_saves and prune_milestone_shots bound the milestones' files instead."""
    badge = store.add_event(Event('badge', 'Earned the Zephyr Badge', priority=5), snap(), b'png', b'state', MANIFEST)
    old = routine(store)
    recent = routine(store)
    store.db.executemany('UPDATE events SET ts = ? WHERE id = ?', [(time.time() - 3 * 86400, eid) for eid in (badge, old)])
    store.db.commit()
    assert store.prune_events(1) == 1
    assert store.event(old) is None and not any(path.exists() for path in files(store, old))
    assert kept(store, badge)
    assert kept(store, recent)


PRUNE_INDEXES = ('events_attachments', 'events_shots', 'events_states')


def journal(store):
    """More of each kind of entry than its pass keeps, and an evolution whose first entry has no save."""
    for number in range(6):
        routine(store, f'Arrived at Route {number}')
        store.add_event(Event('faint', 'Pidgey fainted', priority=1), snap(), b'png', None)
    store.add_event(Event('evolve', 'Pidgey evolved into Pidgeotto', priority=4), snap(), b'png', None)
    for number in range(1, 5):
        milestone(store, 'champion', f'Champion! League victory #{number}')
        milestone(store, 'trainer', 'Defeated Will', priority=4)
        milestone(store, 'evolve', 'Pidgey evolved into Pidgeotto', priority=4)
        store.add_event(Event('catch', f'Caught Sentret #{number}', priority=4), snap(), b'png', None)
    milestone(store, 'badge', 'Earned the Zephyr Badge')


def prune(store):
    return [store.prune_attachments(3), store.prune_milestone_saves(2), store.prune_milestone_shots(2)]


@pytest.mark.parametrize('name,index', [
    ('prune_attachments', 'events_attachments'),
    ('prune_milestone_shots', 'events_shots'),
    ('prune_milestone_saves', 'events_states'),
])
def test_each_prune_pass_reads_only_the_entries_its_index_holds(store, name, index):
    # The autosave runs every pass, and a long journal is mostly entries whose files are gone already.
    journal(store)
    reads = []
    store.db.set_trace_callback(lambda sql: reads.append(sql) if sql.lstrip().startswith('SELECT') else None)
    assert getattr(store, name)(1) > 0
    store.db.set_trace_callback(None)
    assert len(reads) == 2, reads
    for sql in reads:
        plan = [row[3] for row in store.db.execute('EXPLAIN QUERY PLAN ' + sql)]
        scans = [step for step in plan if step.startswith(('SCAN', 'SEARCH')) and ' events' in step]
        assert scans and all(f'USING INDEX {index}' in step for step in scans), (sql, plan)


def test_the_prune_indexes_change_no_entry_a_pass_clears(tmp_path):
    with_indexes, without = Store(tmp_path / 'with'), Store(tmp_path / 'without')
    try:
        for store in (with_indexes, without):
            journal(store)
        for index in PRUNE_INDEXES:
            without.db.execute(f'DROP INDEX {index}')
        assert not without.db.execute(f"SELECT name FROM sqlite_master WHERE name IN {PRUNE_INDEXES}").fetchall()
        counts = [prune(store) for store in (with_indexes, without)]
        assert counts[0] == counts[1] and all(counts[0]), counts
        rows = [store.db.execute('SELECT id, shot, state FROM events ORDER BY id').fetchall()
                for store in (with_indexes, without)]
        assert [tuple(row) for row in rows[0]] == [tuple(row) for row in rows[1]]
        left = [sorted(path.relative_to(store.dir).as_posix() for path in store.dir.rglob('*')
                       if path.is_file() and not path.name.startswith('pokesim.sqlite'))
                for store in (with_indexes, without)]
        assert left[0] == left[1]
    finally:
        with_indexes.close()
        without.close()


def test_the_autosave_trims_repeat_milestone_screenshots(monkeypatch):
    calls = []
    monkeypatch.setattr(config, 'EVENT_MILESTONE_SHOT_KEEP', 7)
    store = SimpleNamespace(prune_milestone_shots=lambda keep: calls.append(keep), read=lambda key: None)
    for name in ('write_checkpoint', 'prune_autosaves', 'prune_events', 'prune_attachments', 'prune_milestone_saves',
                 'prune_reward_results'):
        setattr(store, name, lambda *a, **k: None)
    playing = SimpleNamespace(store=store, _state_bytes=lambda: b'state', _manifest=dict, snapshot=None)
    monkeypatch.setattr(emulator.capture, 'keep_before', lambda *a: None)
    monkeypatch.setattr(emulator.capture, 'prune_trace', lambda *a: None)
    emulator.EmulatorBase._write_autosave(playing)
    assert calls == [7]


@pytest.mark.parametrize('barrier', [key for key, _ in emulator.BARRIERS])
def test_the_autosave_trims_activity_receipts_once_no_page_offers_a_rewind(store, monkeypatch, barrier):
    from pokesim.state import tracking
    monkeypatch.setattr(tracking, 'ACTIVITY_RECEIPTS', 2)
    monkeypatch.setattr(tracking, 'RECEIPT_ROUND', 3)
    with store.transaction() as db:
        for number in range(5):
            tracking.add_activity_receipt(db, 'wild', bytes([number]))
    playing = SimpleNamespace(store=store, _state_bytes=lambda: b'state', _manifest=dict, snapshot=None)
    left = []
    for value in (None, 'an-exchange'):
        store.set(barrier, value)
        emulator.EmulatorBase._write_autosave(playing)
        left.append(store.db.execute('SELECT COUNT(*) FROM activity_receipts').fetchone()[0])
    assert left == [5, 2]


def test_a_journal_save_is_compressed_and_written_once_with_its_manifest(store, monkeypatch):
    import gzip
    compressed, written = [], []
    real_compress, real_write = gzip.compress, type(store.dir).write_bytes
    monkeypatch.setattr(gzip, 'compress', lambda data, *a, **k: compressed.append(data) or real_compress(data, *a, **k))
    monkeypatch.setattr(type(store.dir), 'write_bytes', lambda path, data: written.append(path.name) or real_write(path, data))
    playing = SimpleNamespace(store=store, _manifest=lambda: dict(MANIFEST, frame=7), _note_achievement=lambda *a: None)
    eid = emulator.EmulatorBase._journal(playing, Event('badge', 'Earned the Zephyr Badge', priority=5), snap(),
                                         b'png', b'state', push=False)
    assert compressed.count(b'state') == 1
    assert store.event(eid)['state'] == f'event-{eid}.state'
    assert store.checkpoint_metadata(store.states / f'event-{eid}.state')['frame'] == 7
    assert f'event-{eid}.state' not in written


def test_finished_custom_reward_saves_are_removed_and_the_pending_one_stays(store):
    from pokesim.runtime.reward_delivery import PENDING
    from pokesim.state.domains import PENDING_REWARD
    assert PENDING_REWARD == PENDING
    root = store.dir / 'custom-rewards'
    for name in ('done', 'pending', 'staging'):
        (root / name).mkdir(parents=True)
        (root / name / 'result.state').write_bytes(b'state')
    old = time.time() - 7200
    for name in ('done', 'pending'):
        os.utime(root / name, (old, old))
    store.set('custom-reward-pending-v1', {'id': 'pending', 'phase': 'committed', 'decision': 'COMMIT'})
    assert store.prune_reward_results() == 1
    assert sorted(path.name for path in root.iterdir()) == ['pending', 'staging']
    store.set('custom-reward-pending-v1', {'id': 'pending', 'phase': 'complete', 'decision': 'COMMIT'})
    assert store.prune_reward_results() == 1
    assert [path.name for path in root.iterdir()] == ['staging']
