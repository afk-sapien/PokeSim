"""Shadow-mode progress rows in both generations (docs/design/goal-system.md, section 4)."""
import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from pokesim import progress_events
from pokesim.events import Event
from pokesim.runtime.achievement import Achievements
from pokesim.state import schema
from pokesim.store import Store
from test_behavior_parity import PAIRS, gen1_catches, gen1_checkpoint, gen2_catches, gen2_checkpoint
from test_behavior_parity import gen2_data as gen2_data  # noqa: F401 (a fixture)
from test_collection import sid

SNAPSHOT = SimpleNamespace(map_name='Route 1', playtime=(0, 0, 0), valid=False, started=False)


def rows(store, *kinds):
    marks = ','.join('?' * len(kinds))
    return store.db.execute(f'SELECT kind, frame, goal, tier, species, identity, score, net FROM progress_events '
                            f'WHERE kind IN ({marks}) ORDER BY id', kinds).fetchall()


def test_both_marathons_write_a_net_row_for_a_checkpoint(tmp_path, gen2_data, monkeypatch):  # noqa: F811
    for name, (_, queue) in (('gen1', gen1_checkpoint()), ('gen2', gen2_checkpoint(gen2_data, monkeypatch))):
        store = Store(tmp_path / name)
        store.clock = lambda: 600
        try:
            assert progress_events.drain(store, queue) == []
            [(kind, frame, goal, tier, _, _, score, net)] = rows(store, 'checkpoint')
            assert (kind, frame, tier, score, net) == ('checkpoint', 600, 'RACE', 1, 1) and goal
        finally:
            store.close()


def test_a_drain_keeps_the_journal_entries():
    entry = {'type': 'activity', 'title': 'The Kanto Marathon is on!'}
    store = SimpleNamespace(clock=None)
    assert progress_events.drain(store, [entry]) == [entry]


def test_a_checkpoint_row_comes_only_past_the_starting_line():
    assert progress_events.checkpoints(0, 1, 'race') == []
    assert [row['score'] for row in progress_events.checkpoints(1, 3, 'race')] == [1, 2]


@pytest.mark.parametrize(('gen1', 'gen2'), PAIRS)
def test_both_write_two_catch_rows_with_no_net_for_a_duplicate_catch(tmp_path, gen1, gen2):
    first, second = gen1_catches(tmp_path, gen1), gen2_catches(tmp_path, gen2)
    try:
        for store in (first, second):
            catches = rows(store, 'catch')
            assert [(kind, species, net) for kind, _, _, _, species, _, _, net in catches] == [('catch', 16, 0)] * 2
            # Two copies of one species keep apart by their trainer id or DVs.
            assert len({row[5] for row in catches}) == 2
    finally:
        first.close()
        second.close()


def test_both_count_a_catch_and_a_gift_as_no_net_progress(tmp_path):
    from pokesim import catches
    from pokesim.gen2 import tracking
    first, second = gen1_catches(tmp_path, 'red'), gen2_catches(tmp_path, 'gold')
    try:
        with first.lock, first.db:
            catches.record_gift(first.db, 7, sid(16))
        with second.lock, second.db:
            tracking.record_gift(second.db, 7, 16)
        for store in (first, second):
            found = rows(store, 'catch', 'receive')
            assert [row[0] for row in found].count('receive') == 1
            assert sum(row[-1] for row in found) == 0
    finally:
        first.close()
        second.close()


def test_a_journal_release_and_trade_write_their_rows(tmp_path):
    store = Store(tmp_path)
    store.clock = lambda: 42
    try:
        store.add_event(Event('release', 'Released Pidgey', species=16), SNAPSHOT, None, None)
        store.add_event(Event('trade', 'Traded Pidgey for Abra'), SNAPSHOT, None, None)
        store.add_event(Event('badge', 'Boulder Badge'), SNAPSHOT, None, None)
        assert [(kind, frame, species, net) for kind, frame, _, _, species, _, _, net in
                rows(store, 'release', 'receive', 'badge')] == [('release', 42, 16, 0), ('receive', 42, None, 0)]
    finally:
        store.close()


def test_a_cable_trade_row_takes_the_receiving_adventures_frame(tmp_path):
    from test_managed_participant import committed
    from pokesim.runtime.participant import _promote
    store = Store(tmp_path)
    try:
        # A restart promotes the commit before the emulator starts, so the saved clock gives the frame.
        store.set('play_clock', {'frames': 9000})
        _promote(store, committed(store))
        # A running adventure's live clock gives it, and a retried commit writes no second row.
        store.clock = lambda: 12000
        record = committed(store)
        _promote(store, record)
        _promote(store, record)
        assert [(kind, frame) for kind, frame, *_ in rows(store, 'receive')] == [('receive', 9000), ('receive', 12000)]
    finally:
        store.close()


def test_a_goal_row_comes_when_the_running_goal_changes(tmp_path):
    store = Store(tmp_path)
    try:
        watch = progress_events.GoalWatch()
        for key, tier in (('race', 'RACE'), ('race', 'RACE'), ('hunt:16', ''), (None, '')):
            watch.observe(store, key, tier)
        assert [(goal, tier) for _, _, goal, tier, *_ in rows(store, 'goal')] == [('race', 'RACE'), ('hunt:16', '')]
    finally:
        store.close()


def test_a_gen2_goal_key_names_the_activity_hunt_or_training():
    from pokesim.gen2.standdown import goal_key, hunt_key
    policy = SimpleNamespace(collection={'target': None})
    assert goal_key(policy) == (None, '')
    policy.collection['target'] = {'species': 16}
    assert goal_key(policy) == (hunt_key(16), '')
    policy.collection['postgame'] = {'activity': {'kind': 'marathon'}}
    assert goal_key(policy) == ('marathon', 'RACE')


def test_both_forget_the_rows_on_a_new_game(tmp_path):
    first, second = gen1_catches(tmp_path, 'red'), gen2_catches(tmp_path, 'gold')
    try:
        first.restart(1, {})
        second.restart(2, {})
        for store in (first, second):
            assert store.db.execute('SELECT COUNT(*) FROM progress_events').fetchone()[0] == 0
    finally:
        first.close()
        second.close()


def watched(tmp_path, at=42):
    """A store with a PlayClock frame and a running goal, as an emulator leaves it."""
    store = Store(tmp_path)
    store.clock = lambda: at
    store.goal_watch = progress_events.GoalWatch()
    return store


def counts(store):
    return [tuple(row) for row in store.db.execute('SELECT goal, hour, encounters, target '
                                                   'FROM encounter_counts ORDER BY goal, hour')]


def test_gen1_journal_entries_say_which_progress_they_are():
    from pokesim.events import RunMemory, diff
    from pokesim.ram import PartyMon
    from test_events import snap
    memory = RunMemory(seen_maps={1})
    before = snap(in_battle=1, enemy_species=0x54, enemy_level=3)
    caught = snap(in_battle=1, enemy_species=0x54, enemy_level=3, owned=frozenset({1, 25}), seen=frozenset({1, 25}),
                  party=before.party + (PartyMon(0x54, 10, 10, 3, 'PIKACHU'),))
    [catch] = [event for event in diff(before, caught, memory) if event.type == 'catch']
    assert (catch.progress, catch.species) == ('dex', 25)
    # An evolution into a new species is a new entry. One into a species already owned is not.
    bulbasaur, ivysaur = PartyMon(0x99, 30, 30, 16, 'BULBASAUR'), PartyMon(0x09, 35, 35, 16, 'BULBASAUR')
    [new] = diff(snap(party=(bulbasaur,)), snap(party=(ivysaur,), owned=frozenset({1, 2})), memory)
    [old] = diff(snap(party=(bulbasaur,), owned=frozenset({1, 2})), snap(party=(ivysaur,), owned=frozenset({1, 2})),
                 memory)
    assert (new.type, new.progress, new.species) == ('evolve', 'dex', 2) and (old.type, old.progress) == ('evolve', '')
    [gift] = diff(snap(), snap(owned=frozenset({1, 25})), memory)
    assert (gift.type, gift.progress, gift.species) == ('obtain', 'dex', 25)
    [badge] = diff(snap(), snap(badges=1), memory)
    [area] = diff(snap(), snap(map=2), memory)
    [league] = diff(snap(map=2), snap(map=118), memory)
    [bicycle] = [event for event in diff(snap(), snap(items=((0x06, 1),)), memory) if event.type == 'item']
    assert [(event.type, event.progress) for event in (badge, area, league)] == [
        ('badge', 'badge'), ('map', 'area'), ('champion', 'league')]
    assert (bicycle.progress, bicycle.needed) == ('item', True)


def test_a_gen1_ground_pickup_is_an_item_row_that_was_not_needed():
    from dataclasses import replace

    from pokesim.events import RunMemory, diff
    from pokesim.strategy_data import ITEMS, WORLD
    from test_pickups import cave, hidden
    before = cave()
    index = next(i for i, obj in enumerate(WORLD[before.map]['objects']) if obj[4].endswith('FULL_HEAL'))
    after = replace(hidden(before, index), items=before.items + ((ITEMS['FULL_HEAL'], 1),))
    [pickup] = [event for event in diff(before, after, RunMemory(seen_maps={before.map})) if event.type == 'item']
    assert (pickup.progress, pickup.needed) == ('item', False)


def test_gen2_journal_entries_say_which_progress_they_are():
    from pokesim.gen2.emulator import Event as Entry
    from test_gen2_journal import DATA, run, snap
    for dex, before in ((16, snap()), (245, snap(in_battle=1, enemy_level=40))):
        event = journal_catch(DATA, dex, before, Entry)
        assert (event.progress, event.species) == ('dex', dex)
    events = run(snap(), snap(pockets={'key': ((7, 1),), 'machines': ((201, 1),)}))
    assert [(event.progress, event.needed) for event in events] == [('item', True)] * 2


def journal_catch(data, dex, before, event):
    from pokesim.gen2 import journal
    return journal.catch(data, dex, before, before, event)


def test_a_tagged_entry_writes_its_row_under_the_running_goal(tmp_path):
    from pokesim.gen2.emulator import Event as Entry
    store = watched(tmp_path)
    try:
        store.goal_watch.observe(store, 'hunt:16')
        store.add_event(Event('badge', 'Boulder Badge', progress='badge'), SNAPSHOT, None, None)
        store.add_event(Event('item', 'Picked up Potion', progress='item', needed=False), SNAPSHOT, None, None)
        store.add_event(Entry('catch', 'Pidgey joined the Pokédex', progress='dex', species=16), SNAPSHOT, None, None)
        store.add_event(Entry('item', 'Got the HM01', progress='item', needed=True), SNAPSHOT, None, None)
        assert [(kind, frame, goal, species, net) for kind, frame, goal, _, species, _, _, net in
                rows(store, 'badge', 'item', 'dex')] == [
            ('badge', 42, 'hunt:16', None, 1), ('item', 42, 'hunt:16', None, 0), ('dex', 42, 'hunt:16', 16, 1),
            ('item', 42, 'hunt:16', None, 1)]
    finally:
        store.close()


def test_story_flags_write_an_event_row_only_for_a_flag_this_run_has_not_seen(tmp_path):
    store = watched(tmp_path)
    try:
        store.goal_watch.observe(store, 'marathon', 'RACE')
        achievements = Achievements(store)
        # The first reading takes the flags already set, and an empty one is no reading.
        for flags in (b'', b'\x01\x00', b'\x01\x00', b'\x03\x00', b'\x01\x00', b'\x03\x00', b'\x03\x80'):
            achievements.flagged(flags)
        assert [(goal, tier, score, net) for _, _, goal, tier, _, _, score, net in rows(store, 'event')] == [
            ('marathon', 'RACE', 2, 1), ('marathon', 'RACE', 3, 1)]
        # A worker started again takes the flags set as its first reading.
        Achievements(store).flagged(b'\x07\x80')
        assert len(rows(store, 'event')) == 2
    finally:
        store.close()


def test_a_league_win_a_reload_took_back_is_no_event_after_the_worker_starts_again(tmp_path):
    """A Gold League run restarted from its entry save, and the worker started again before the
    replay. The Elite Four flags it set again wrote net rows each time. Only a flag never seen counts."""
    store = watched(tmp_path)
    try:
        store.goal_watch.observe(store, 'funds_will', 'UPKEEP')
        achievements = Achievements(store)
        achievements.flagged(b'\x01\x00')
        achievements.flagged(b'\x07\x00')     # Will and Koga beaten
        assert len(rows(store, 'event')) == 1
        # The reload clears the two wins and a new worker reads the store again.
        watch = store.goal_watch = progress_events.GoalWatch()
        watch.observe(store, 'funds_will', 'UPKEEP')
        achievements = Achievements(store)
        for flags in (b'\x01\x00', b'\x03\x00', b'\x07\x00'):
            achievements.flagged(flags)
        assert len(rows(store, 'event')) == 1
        achievements.flagged(b'\x0f\x00')     # Bruno, never beaten before
        assert [score for *_, score, net in rows(store, 'event')] == [3, 4]
        # A new game starts with no flags seen, and its rows start empty.
        store.restart(2, {})
        assert progress_events.stored_flags(store) == b''
        achievements = Achievements(store)
        achievements.flagged(b'\x01\x00')
        achievements.flagged(b'\x03\x00')
        assert [score for *_, score, net in rows(store, 'event')] == [2]
    finally:
        store.close()


def test_wild_encounters_count_per_goal_and_game_hour(tmp_path):
    at = [10]
    store = Store(tmp_path)
    store.clock = lambda: at[0]
    watch = store.goal_watch = progress_events.GoalWatch()
    try:
        progress_events.encounter(store, 16)
        watch.observe(store, 'hunt:16', hunt=(16,))
        for species in (16, 16, 19):
            progress_events.encounter(store, species)
        at[0] = progress_events.HOUR + 5
        progress_events.encounter(store, 16)
        progress_events.encounter(store, 16)
        watch.observe(store, 'shiny', hunt=(None,))
        progress_events.encounter(store, 19)
        watch.flush(store)
        assert counts(store) == [('', 0, 1, 0), ('hunt:16', 0, 3, 2), ('hunt:16', 1, 2, 2), ('shiny', 1, 1, 1)]
        # Without a PlayClock, as for a page or a trade worker, nothing is counted.
        store.clock = None
        progress_events.encounter(store, 16)
        assert watch.pending == []
    finally:
        store.close()


def test_a_hunt_keeps_its_last_battle_only_on_its_own_map_and_starts_again_when_its_binding_changes(tmp_path):
    """A hunt's binding is its target, place and kind. A wild battle off the hunt's map counts as an
    encounter and not as the hunt's last battle (docs/design/trained-out-adventure.md section 6), judged
    by the map at the last decision. A new binding under the same goal key starts the hunt again, from the
    PlayClock frame it changed at, so a key held across two places, targets or kinds never lends one's
    last battle to the other."""
    at = [10]
    store = Store(tmp_path)
    store.clock = lambda: at[0]
    watch = store.goal_watch = progress_events.GoalWatch()
    try:
        watch.observe(store, 'shiny', hunt=(None, 7, 'shiny'), place=7)
        assert watch.last == 10
        at[0] = 15
        progress_events.encounter(store, 16)
        assert watch.last == 15
        at[0] = 20
        watch.observe(store, 'shiny', hunt=(None, 7, 'shiny'), place=8)
        progress_events.encounter(store, 16)
        assert watch.last == 15
        watch.observe(store, 'shiny', hunt=(None, 7, 'shiny'), place=7)
        assert watch.last == 15
        progress_events.encounter(store, 16)
        assert watch.last == 20
        # The hunt moves to another map under the same key.
        at[0] = 30
        watch.observe(store, 'shiny', hunt=(None, 9, 'shiny'), place=9)
        assert watch.last == 30
        progress_events.encounter(store, 19)
        # Another target, and another kind, under the same key.
        at[0] = 40
        watch.observe(store, 'shiny', hunt=(19, 9, 'shiny'), place=9)
        assert watch.last == 40
        at[0] = 50
        watch.observe(store, 'shiny', hunt=(19, 9, 'quality'), place=9)
        assert watch.last == 50
        # A hunt with no map of its own counts its battles anywhere.
        watch.observe(store, 'shiny', hunt=(19, None, 'quality'), place=4)
        at[0] = 60
        progress_events.encounter(store, 19)
        assert watch.last == 60
        watch.flush(store)
        # The off-map encounter is a row with no target met.
        assert counts(store) == [('shiny', 0, 5, 4)]
    finally:
        store.close()


@contextmanager
def held(store):
    """Another connection in the middle of a write, as a legacy pair trade writes a worker's store, so the
    store's next commit waits out its busy timeout and fails with "database is locked" as it did on a slow
    host. A reader no longer holds up a commit in WAL."""
    store.db.execute('PRAGMA busy_timeout=20')
    writer = sqlite3.connect(store.dir / 'pokesim.sqlite', timeout=0.02)
    try:
        writer.execute('BEGIN IMMEDIATE')
        yield
    finally:
        writer.rollback()
        writer.close()
        store.db.execute('PRAGMA busy_timeout=5000')


def test_a_busy_database_keeps_the_shadow_rows_for_the_next_decision(tmp_path, caplog):
    store = watched(tmp_path)
    watch = store.goal_watch
    try:
        watch.observe(store, 'race', 'RACE')
        achievements = Achievements(store)
        achievements.flagged(b'\x01\x00')
        for _ in range(3):
            progress_events.encounter(store, 16)
        with held(store), caplog.at_level('WARNING'):
            watch.observe(store, 'hunt:16', hunt=(16, None))
            assert achievements.flagged(b'\x03\x00')
        # Nothing was written and nothing failed the pass. The flag counted on its reading, under the goal running then.
        assert counts(store) == [] and rows(store, 'goal', 'event') == []
        assert not [record for record in caplog.records if record.levelname == 'ERROR']
        assert any('3 encounters wait' in record.getMessage() for record in caplog.records)
        assert len(watch.pending) == 3 and (watch.key, watch.hunt, achievements.flags) == ('race', None, b'\x03\x00')
        # The failed transactions rolled back, so the next decision writes each row once.
        watch.observe(store, 'hunt:16', hunt=(16, None))
        assert not achievements.flagged(b'\x03\x00')
        watch.observe(store, 'hunt:16', hunt=(16, None))
        assert counts(store) == [('race', 0, 3, 0)] and watch.pending == []
        assert [(kind, goal, score) for kind, _, goal, _, _, _, score, _ in rows(store, 'goal', 'event')] == [
            ('goal', 'race', None), ('event', 'race', 2)]
    finally:
        store.close()


def test_a_busy_database_costs_the_queued_rows_but_never_the_journal_entries(tmp_path):
    store = watched(tmp_path)
    entry = {'type': 'activity', 'title': 'The Kanto Marathon is on!'}
    try:
        with held(store):
            assert progress_events.drain(store, [progress_events.queued('checkpoint', goal='race', tier='RACE', score=1),
                                                 entry]) == [entry]
        assert rows(store, 'checkpoint') == []
    finally:
        store.close()


def test_a_database_error_that_is_not_busy_still_fails_the_pass():
    class Broken:
        @contextmanager
        def transaction(self):
            raise sqlite3.OperationalError('disk I/O error')
            yield

    watch = progress_events.GoalWatch()
    watch.pending = [('hunt:16', 0, None, 16)]
    with pytest.raises(sqlite3.OperationalError):
        watch.flush(Broken())
    with pytest.raises(sqlite3.OperationalError):
        progress_events.drain(Broken(), [progress_events.queued('checkpoint', goal='race', tier='RACE', score=1)])
    # Only SQLite's own busy codes count, not an error that only reads like one.
    assert not schema.busy(sqlite3.OperationalError('database is locked'))


def test_the_gen1_wild_battle_hook_counts_every_wild_encounter(tmp_path):
    from pokesim.shiny import ShinyTracker
    store = watched(tmp_path)
    try:
        tracker = ShinyTracker(store, 'ea9bcae617fdf159b045185467ae58b2e4a48b9a')
        memory = bytearray(65536)
        memory[0xcfe5], memory[0xcff1:0xcff3], memory[0xd057] = 0x99, b'\x22\x22', 2
        tracker.encounter(SimpleNamespace(memory=memory))
        memory[0xd057] = 1
        tracker.encounter(SimpleNamespace(memory=memory))
        assert [species for *_, species in store.goal_watch.pending] == [1]
    finally:
        store.close()


def test_a_reload_writes_a_plan_row_that_names_its_reason(tmp_path):
    store = watched(tmp_path, at=7)
    try:
        store.goal_watch.observe(store, 'hunt:16')
        progress_events.reload(store, 'battle cannot end')
        assert [tuple(row) for row in rows(store, 'plan')] == [
            ('plan', 7, 'hunt:16', '', None, 'reload:battle cannot end', None, 0)]
    finally:
        store.close()
    # A store that cannot write costs the run nothing.
    progress_events.reload(SimpleNamespace(), 'stuck')


def reloading(tmp_path):
    """A Red and a Gold worker whose stuck guard goes back to a save, with what each ``_unstick`` reads."""
    from pokesim import emulator
    from pokesim.checkpoints import CheckpointStore
    from pokesim.play_clock import PlayClock
    from pokesim.runtime.supervision import Supervisor
    store = CheckpointStore(tmp_path)
    store.write_checkpoint(b'recent', {'policy_state': {}, 'run_memory': {}})
    game = SimpleNamespace(store=SimpleNamespace(autosaves=store.autosaves, state_path=store.state_path,
                                                 checkpoint_metadata=store.checkpoint_metadata),
                           snapshot=SimpleNamespace(map=emulator.MAPS['ROUTE_1']), reloads=0, frame=10 ** 6,
                           play_clock=PlayClock(), adventure_seed=7, supervisor=Supervisor(),
                           _restore_first_valid=lambda paths: paths[0], _tick=lambda n: None,
                           _behind_barrier=lambda metadata: False, _state_bytes=lambda: b'')
    gen2 =SimpleNamespace(supervisor=Supervisor(), snapshot=SimpleNamespace(valid=True, started=True, map_name='Route 29'),
                           store=SimpleNamespace(autosaves=lambda: []), play_clock=PlayClock(), adventure_seed=7,
                           policy=SimpleNamespace(recoveries=4, menu=None, on_restore=lambda: None, collection={},
                                                  goal=None, decisions=0, in_league=lambda snapshot: False),
                           reloads=0, last_reload=0, audio=SimpleNamespace(clear=lambda: None),
                           statistics=SimpleNamespace(previous=None), options_written=(True, True), _tick=lambda n: None,
                           _reset_watch=lambda: None, _boot=lambda **_: SimpleNamespace(), _sync_clock=lambda: None,
                           pb=SimpleNamespace(stop=lambda save: None), _event=lambda event, snapshot: None)
    return game, gen2


def test_both_reloads_write_the_reload_row(tmp_path, monkeypatch):
    from pokesim import emulator
    from pokesim.gen2.emulator import Emulator as Gen2
    from pokesim.runtime import capture
    reasons = []
    monkeypatch.setattr(progress_events, 'reload', lambda store, why: reasons.append(why))
    # The stall truth's reload row goes first, before the load, while the worker still holds the stall.
    monkeypatch.setattr(capture, 'reload_row', lambda host, why, target, pin: reasons.append(f'row {why}'))
    game, gen2 = reloading(tmp_path)
    emulator.Emulator._unstick(game, game.frame, 'battle cannot end')
    Gen2._unstick(gen2, 0.0, 'stuck')
    assert reasons == ['row battle cannot end', 'battle cannot end', 'row stuck', 'stuck']


class Pinned(SimpleNamespace):
    """A policy that holds a manager's pin until ``drop_pin``."""

    def drop_pin(self):
        label, self.pin = self.pin.label, None
        return label


def test_the_reload_row_records_the_pin_that_was_in_force(tmp_path, monkeypatch):
    """``_unstick`` drops the manager's pin before it goes back to a save, so the row the reload writes
    names the pin that held at the stall, not the none left after the drop."""
    from pokesim import emulator, stall_truth
    from pokesim.gen2.emulator import Emulator as Gen2
    from pokesim.runtime import capture
    pins = []
    monkeypatch.setattr(progress_events, 'reload', lambda store, why: None)
    monkeypatch.setattr(capture, 'report', lambda host, snapshot, kind, why='': {'kind': kind})
    monkeypatch.setattr(stall_truth, 'write', lambda store, kind, **detail: pins.append(detail['pin']))
    game, gen2 = reloading(tmp_path)
    held = SimpleNamespace(label='Hunt', to_dict=lambda: {'key': 'hunt:16', 'started': True})
    game.policy, game._event = Pinned(pin=held), lambda event, snapshot: None
    gen2.policy = Pinned(pin=held, **vars(gen2.policy))
    emulator.Emulator._unstick(game, game.frame, 'battle cannot end')
    Gen2._unstick(gen2, 0.0, 'stuck')
    assert pins == [{'key': 'hunt:16', 'started': True}] * 2
    assert game.policy.pin is None and gen2.policy.pin is None


def test_the_hunt_helpers_name_the_target_map_and_kind():
    from pokesim.gen2.standdown import hunt
    from pokesim.policies.collection import Collection
    policy = SimpleNamespace(collection={'target': None})
    assert hunt(policy) is None
    policy.collection['target'] = {'species': 16}
    assert hunt(policy) == (16, None, 'hunt', 'catch')
    policy.collection['target'] = {'species': 16, 'map': 3}
    assert hunt(policy) == (16, 3, 'hunt', 'catch')
    policy.collection['postgame'] = {'activity': {'kind': 'shiny', 'row': {'map': 5}}}
    assert hunt(policy) == (None, 5, 'postgame.shiny', 'shiny')
    policy.collection['postgame'] = {'activity': {'kind': 'marathon'}}
    assert hunt(policy) is None
    collection = Collection()
    assert collection.hunt() is None
    collection.project = {'method': 'gift', 'species': sid(133)}
    assert collection.hunt() is None
    collection.project = {'method': 'grass', 'species': sid(16)}
    assert collection.hunt() == (16, None, 'grass', 'catch')
    collection.project = {'method': 'grass', 'species': sid(16), 'map': 12, 'dv_hunt': True}
    assert collection.hunt() == (16, 12, 'grass.quality', 'better')


@pytest.mark.parametrize(('gen1', 'gen2'), PAIRS)
def test_both_write_one_improve_row_for_a_copy_the_worth_oracle_kept_better(tmp_path, gen1, gen2, monkeypatch):
    """A catch the worth oracle kept for an improve reason writes one net ``improve`` row under the goal
    that asked, and a plain catch or a new entry writes none (its dex row is the progress)."""
    from pokesim.catches import CatchTracker
    from pokesim.gen2 import activity
    from pokesim.gen2.tracking import Tracker
    from pokesim.pcvalue import FAMILY, Worth
    from test_behavior_parity import GEN1_ROMS, replace_game
    from test_gen2_activity import Emulator, fake_data

    def watching(store):
        store.clock = lambda: 7
        store.goal_watch = progress_events.GoalWatch()
        store.goal_watch.key, store.goal_watch.tier = 'hunt:16', 'PROGRESS'
        return store

    first = watching(Store(tmp_path / 'gen1'))
    tracker = CatchTracker(first, GEN1_ROMS[gen1], fresh=True)
    # The two DV bytes the cartridge holds and the five DVs worth reads from them, HP from the other four.
    raw, five = (0x9a, 0xbc), (10, 9, 10, 11, 12)
    first.goal_watch.expect(16, five, Worth(True, 'Rarer'))
    first.goal_watch.expect(19, five, Worth(True, 'New entry'))
    for trainer, species in ((1, 16), (2, 16), (3, 19)):
        memory = bytearray(0x10000)
        memory[0xd11c], memory[0xd057] = sid(species), 1
        memory[0xd359:0xd35b] = trainer.to_bytes(2, 'big')
        memory[0xcff1:0xcff3] = bytes(raw)
        tracker.completed(SimpleNamespace(memory=memory))

    second = watching(Store(tmp_path / 'gen2'))
    data = replace_game(fake_data(), gen2)
    activity.start(second, fresh=True)
    gen2_tracker = Tracker(second, data, fresh=True)
    # A repeat of the exact same capture is not counted twice, so each catch differs in its DVs.
    for dvs, noted in (((0x9a, 0xbc), True), ((0x9a, 0xbd), False), ((0x22, 0x22), False)):
        pb = Emulator()
        for name, value in (('wWildMon', 16), ('wBattleMode', 1), ('wBattleType', 0)):
            pb.memory.put(name, value)
        pb.memory.put('wEnemyMonDVs', *dvs)
        if noted:
            # Both rules key a copy by the two DV bytes the cartridge holds, from the five DVs worth reads.
            second.goal_watch.expect(16, five, Worth(True, FAMILY))
        gen2_tracker.captured(pb)
    try:
        for store in (first, second):
            assert [(kind, frame, goal, tier, species, net) for kind, frame, goal, tier, species, _, _, net
                    in rows(store, 'improve')] == [('improve', 7, 'hunt:16', 'PROGRESS', 16, 1)]
            assert len(rows(store, 'catch')) == 3 and store.goal_watch.expected == {}
    finally:
        first.close()
        second.close()


MON = progress_events.identity(4321, bytes((0x9a, 0xbc)), 157)


def gain(store, level, mon=MON):
    """A level gain's journal entry, as both emulators write it, and the row it left."""
    store.add_event(Event('level', f'TYPHLOSION grew to level {level}', species=157, identity=mon, score=level),
                    SNAPSHOT, None, None)
    return tuple(rows(store, 'level', 'improve')[-1])


def test_a_level_gain_toward_the_readiness_target_is_an_improve_row(tmp_path, caplog):
    store = watched(tmp_path)
    asked = []
    store.goal_watch.key = 'hive'
    store.goal_watch.readiness = lambda snapshot, key, species: asked.append((key, species)) or (10, 23)
    try:
        assert gain(store, 12) == ('improve', 42, 'hive', '', 157, MON, 12, 1)
        # The hook hears the running goal and the species, which a postgame goal can set its band by.
        assert asked == [('hive', 157)]
        # A level counts once for each Pokémon, so a reload that gains it again writes a plain level row.
        assert [gain(store, level)[0] for level in (12, 13)] == ['level', 'improve']
        assert gain(store, 12, progress_events.identity(4321, bytes((0x11, 0x11)), 157))[0] == 'improve'
        # Under the band a gain is a new member's training, far from the boss team, and no progress.
        assert gain(store, 9, progress_events.identity(4321, bytes((0x22, 0x22)), 157))[0] == 'level'
        # Past the target, or under the best level the Pokémon already reached, a gain is no progress.
        assert [gain(store, level)[0] for level in (24, 23)] == ['level', 'level']
        # With no next boss, or a hook that fails, the gain still writes its entry and a level row.
        store.goal_watch.readiness = lambda snapshot, key, species: None
        assert gain(store, 25)[0] == 'level'
        store.goal_watch.readiness = lambda snapshot, key, species: 1 / 0
        assert gain(store, 26)[0] == 'level' and 'Cannot read the readiness target' in caplog.text
        assert store.db.execute("SELECT COUNT(*) FROM events WHERE type = 'level'").fetchone()[0] == 9
    finally:
        store.close()


def test_a_gen1_level_gain_names_the_pokemon_and_its_new_level():
    from dataclasses import replace
    from pokesim.events import RunMemory, diff
    from pokesim.ram import PartyMon
    from test_events import snap
    before = PartyMon(0x99, 20, 20, 5, 'BULBASAUR', dvs=(10, 9, 10, 11, 12), trainer_id=4321)
    grew = [event for event in diff(snap(party=(before,)), snap(party=(replace(before, level=6),)),
                                    RunMemory(seen_maps={1})) if event.type == 'level']
    assert [(event.species, event.identity, event.score) for event in grew] == [
        (1, progress_events.identity(4321, bytes((0x9a, 0xbc)), 1), 6)]


# Silver's League loop from the a7a83b0 soak, by play time: the rooms entered for the first time, the
# ace's level gains and the blackouts, with the room each happened in. The live StallWatch raised it at
# the blackout at 25:15:14, 133 game minutes after the first one.
LANCE_LOOP = (
    ('22:54:46', 'map', "Karen's Room", None), ('22:56:33', 'level', "Karen's Room", 66),
    ('22:58:42', 'map', "Lance's Room", None), ('23:02:12', 'blackout', "Lance's Room", None),
    ('23:07:40', 'level', "Koga's Room", 67), ('23:14:43', 'level', "Karen's Room", 68),
    ('23:21:50', 'blackout', "Lance's Room", None), ('23:25:33', 'level', "Will's Room", 69),
    ('23:35:14', 'blackout', "Bruno's Room", None), ('23:37:17', 'level', "Will's Room", 70),
    ('23:45:24', 'level', "Bruno's Room", 71), ('23:55:12', 'blackout', "Lance's Room", None),
    ('23:57:51', 'level', "Will's Room", 72), ('24:06:00', 'level', "Bruno's Room", 73),
    ('24:14:01', 'blackout', "Lance's Room", None), ('24:19:26', 'level', "Koga's Room", 74),
    ('24:27:43', 'level', "Karen's Room", 75), ('24:38:08', 'blackout', "Lance's Room", None),
    ('24:56:53', 'level', "Will's Room", 76), ('25:06:12', 'level', "Karen's Room", 77),
    ('25:15:14', 'blackout', "Lance's Room", None), ('25:19:52', 'level', "Koga's Room", 78),
    ('25:28:55', 'level', "Karen's Room", 79), ('25:38:40', 'blackout', "Lance's Room", None))


def lance_loop(tmp_path, aim):
    """The new model's flags on the loop with the writer's rows when the readiness target is ``aim``,
    as game minutes after the first blackout."""
    from pokesim.replay.progress import Adventure, Axis, Entry, Row, replay
    from pokesim.stalls import FRAMES_PER_GAME_MINUTE
    store = watched(tmp_path / str(aim))
    store.goal_watch.readiness = lambda snapshot, key, species: (0, aim)
    start, entries, found = 1_700_000_000, [], []
    try:
        for i, (played, kind, room, level) in enumerate(LANCE_LOOP, 1):
            hours, minutes, seconds = map(int, played.split(':'))
            at = (hours * 60 + minutes) * 60 + seconds
            ts, frame = start + at, at * 60
            title = {'map': f'Arrived at {room}', 'level': f'TYPHLOSION grew to level {level}',
                     'blackout': 'Blacked out!'}[kind]
            entries.append(Entry(i, ts, kind, title, '', room, played))
            if kind == 'map':
                found.append(Row(ts, frame, 'area', 1))
            elif kind == 'level':
                store.clock = lambda frame=frame: frame
                row = gain(store, level)
                found.append(Row(ts, frame, row[0], row[-1]))
    finally:
        store.close()
    axis = Axis([(entry.ts, (entry.ts - start) * 60) for entry in entries], 'playtime')
    _, flags, *_ = replay(Adventure('silver', 'silver', entries, [], [], [], [], []), axis, found,
                          entries[0].ts, entries[-1].ts)
    first = axis(next(entry.ts for entry in entries if entry.type == 'blackout'))
    return [(flag.check, round((flag.frame - first) / FRAMES_PER_GAME_MINUTE, 1)) for flag in flags]


def test_a_loop_of_league_losses_is_still_caught_with_level_gains_counted(tmp_path):
    # Every gain is over Lance's Lv 50 ace, the League's target, so none counts and the loop is caught
    # by both quiet lines of StallWatch's stretch from Lance's room: the watchdog's an hour in and the stall
    # two game hours in, both before the live StallWatch at 133 minutes. The watchdog keeps no clock of its
    # own, so a new room no longer starts its hour again. The sixth blackout in the League within two game
    # hours is a loss loop, whatever the gains.
    assert lance_loop(tmp_path, 50) == [('watchdog', 56.6), ('lossloop', 95.9), ('stallwatch', 116.6)]
    # A target over every gain would hide the loop from the quiet checks, but not from the loss loop.
    assert lance_loop(tmp_path, 99) == [('lossloop', 95.9)]
    # With a target of 70 the loop goes quiet after Lv 70 and the quiet checks catch it one and two game hours on.
    assert lance_loop(tmp_path, 70) == [('watchdog', 95.6), ('lossloop', 95.9), ('stallwatch', 155.6)]


def test_six_losses_to_one_boss_within_two_game_hours_are_a_loss_loop():
    from pokesim.stalls import FRAMES_PER_GAME_MINUTE, LossLoop
    minute = FRAMES_PER_GAME_MINUTE
    loop = LossLoop()
    # Losses to other bosses, or ones spread over more than two game hours, are no loop.
    assert [loop.note('league', at * 30 * minute) for at in range(5)] == [None] * 5
    assert loop.note('red', 121 * minute) is None
    # Two game hours after the fifth loss, all five have left the window and the count starts at one.
    for at in range(241, 246):
        assert loop.note('league', at * minute) is None
    assert loop.reason is None
    assert loop.note('league', 246 * minute) == 'Lost to league 6 times in 5 game minutes.'
    # A loop starts the count for that boss again, and the counts outlive a worker restart.
    assert loop.state_dict() == {'red': [121 * minute]}
    assert LossLoop(loop.state_dict()).losses == {'red': [121 * minute]}


def test_a_loss_loop_is_told_until_two_game_hours_pass_without_another_loss():
    from pokesim.stalls import FRAMES_PER_GAME_MINUTE, LossLoop
    minute = FRAMES_PER_GAME_MINUTE
    loop = LossLoop()
    for at in range(0, 50, 10):
        loop.note('volcano', at * minute)
    assert loop.losing(40 * minute) is None
    loop.note('volcano', 50 * minute)
    assert loop.losing(50 * minute) == {'boss': 'volcano', 'losses': 6, 'game_minutes': 50}
    # Each loss after it adds to the same loop, which a restart keeps.
    loop.note('volcano', 100 * minute)
    loop.note('league', 101 * minute)
    loop = LossLoop(loop.state_dict(), found=loop.found)
    assert loop.losing(110 * minute) == {'boss': 'volcano', 'losses': 7, 'game_minutes': 100}
    assert loop.losing(220 * minute) is not None and loop.losing(221 * minute) is None
    # A win ends it at once, and nothing else does.
    assert not loop.won(['experience'], 'volcano') and loop.losing(110 * minute) is not None
    assert loop.won(['badges'], 'volcano')
    assert loop.losing(110 * minute) is None


def test_a_win_forgets_the_losses_to_that_boss_alone():
    from pokesim.stalls import FRAMES_PER_GAME_MINUTE, LossLoop
    minute = FRAMES_PER_GAME_MINUTE
    loop = LossLoop()
    for at in range(5):
        loop.note('volcano', at * minute)
        loop.note('league', at * minute)
    assert loop.won(['badges'], 'volcano') and not loop.won(['badges'], 'volcano')
    # A fresh loss to the beaten leader is its first, and the League keeps its five.
    assert loop.note('volcano', 6 * minute) is None
    assert LossLoop(loop.state_dict()).note('league', 6 * minute) == 'Lost to league 6 times in 6 game minutes.'
    # The Hall of Fame ends the League's own count, which the run has left by then.
    assert loop.won(['wins'], None) and loop.note('league', 7 * minute) is None
