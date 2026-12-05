"""The progress sweep: a game is stalled only after too long without real progress for its stage.

The rows come from the original games' progress tables and journals.
"""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace

import pytest

from pokesim import adventure_records, progress_events
from pokesim.app import progress_sweep
from pokesim.app.watchdog import Limits, Watchdog
from pokesim.events import Event
from pokesim.gen2 import journal as gen2_journal
from pokesim.gen2.emulator import Event as Gen2Event
from pokesim.state import schema
from pokesim.store import Store
from test_watchdog import AID, Clock, FakeRegistry, Process, game, status

HOUR = 3600
# Red, 7 badges to the League: Victory Road and the Elite Four took 4.4 hours with no new progress row.
RED_STORY = [(1789857822.1669958, 7, 59, None, 0, None, None), (1789857955.821814, 7, 60, None, 0, None, None),
             (1789857971.118649, 8, 60, None, 0, None, None), (1789859537.870777, 8, 64, None, 0, None, None)]
RED_LAST_AREA = 1789859427.5016992
RED_LEAGUE = (1789875222.0901506, 8, 64, None, 1, None, None)
# Silver Cave, training BEEFSCOUT (collection_train) after its last Pokédex change.
SILVER = (1794230405.0635643, 16, 251, 251, 2383, 166, 0)


class Adventure:
    def __init__(self, root, aid=AID):
        folder = root / 'adventures' / aid
        folder.mkdir(parents=True)
        self.db = sqlite3.connect(folder / 'pokesim.sqlite', isolation_level=None)
        schema.migrate(self.db)

    def row(self, row):
        self.db.execute('INSERT INTO progress(ts, badges, owned, seen, league, level100, perfect) '
                        'VALUES (?,?,?,?,?,?,?)', row)

    def event(self, ts, kind, title='entry', place=''):
        self.db.execute('INSERT INTO events(ts, type, title, map) VALUES (?,?,?,?)', (ts, kind, title, place))

    def caught(self, ts, species):
        """A catch's receipt, its journal entry and its Pokédex entry's row, as a new Pokédex entry writes them."""
        self.db.execute("INSERT INTO progress_events(ts, kind, species, net) VALUES (?, 'catch', ?, 0)", (ts, species))
        self.db.execute("INSERT INTO progress_events(ts, kind, species, net) VALUES (?, 'dex', ?, 1)", (ts, species))
        self.event(ts, 'catch')


@pytest.fixture
def sweep(tmp_path):
    clock = Clock()
    registry = FakeRegistry()
    sent = []
    manager = SimpleNamespace(
        registry=registry, closing=False, suspended=False, root=tmp_path,
        supervisor=SimpleNamespace(children={}, worker_output=None),
        coordinator=SimpleNamespace(reserved=lambda aid: False),
        notifications=SimpleNamespace(alert=lambda title, body, adventure_id=None: sent.append((title, body)) and None))
    # Only the sweep may speak here: the quiet and liveness checks read worker summaries these tests keep still.
    watchdog = Watchdog(manager, clock=clock, limits=Limits(no_progress=10 ** 9, not_live=10 ** 9, sweep=0),
                        environ={})
    adventure = Adventure(tmp_path)

    def start(now, version='red', seen=None):
        clock.now = now
        watchdog.started = now - Limits().grace - 1
        registry.rows = [game(version=version)]
        manager.supervisor.children[AID] = SimpleNamespace(process=Process(), watch=(now, seen or status()))

    def at(now, seen=None):
        clock.now = now
        child = manager.supervisor.children[AID]
        child.watch = (now, seen or child.watch[1])
        watchdog.tick()
        return [row for row in watchdog.public()['problems'] if row['kind'] == 'stalled']

    def kinds():
        return sorted(row['kind'] for row in watchdog.public()['problems'])
    return SimpleNamespace(adventure=adventure, start=start, at=at, sent=sent, kinds=kinds, watchdog=watchdog)


def test_the_story_limit_is_twice_the_slowest_stage_with_a_three_hour_floor():
    assert progress_sweep.limit(1, 8, 0) == 2 * 15684
    assert progress_sweep.limit(1, 3, 0) == 3 * HOUR
    # Gold, Silver and Crystal keep playing the story in Kanto after their first League win.
    assert progress_sweep.limit(2, 8, 5) == 3 * HOUR
    assert progress_sweep.limit(2, 16, 1) == progress_sweep.limit(1, 8, 1) == 24 * HOUR


def test_red_at_the_league_is_not_stalled_for_as_long_as_the_original_took(sweep):
    for row in RED_STORY:
        sweep.adventure.row(row)
    sweep.adventure.event(RED_LAST_AREA, 'map')
    last = RED_STORY[-1][0]
    sweep.start(last)
    assert sweep.at(RED_LEAGUE[0]) == []
    assert sweep.at(last + 2 * 15684 - 60) == []
    stalled = sweep.at(last + 2 * 15684 + 60)
    assert [row['message'] for row in stalled] == [
        'Mischievous Badge Hunt has gone 8 hours and 43 minutes without a badge, a new area, a new Pokédex entry '
        'or a League win, at 8 badges.']
    sweep.adventure.row(RED_LEAGUE)
    assert sweep.at(last + 2 * 15684 + 120) == []
    assert [title for title, _ in sweep.sent] == ['Needs attention', 'Recovered']


def test_the_stalled_alert_names_the_battle_a_hold_leaves_the_game_in(sweep):
    for row in RED_STORY:
        sweep.adventure.row(row)
    sweep.adventure.event(RED_LAST_AREA, 'map')
    last = RED_STORY[-1][0]
    held = status(progress={'last_achievement': {'id': 7}, 'hold': {'kind': 'trainer', 'place': 'Route 22'}})
    sweep.start(last, seen=held)
    stalled = sweep.at(last + 2 * 15684 + 60)
    assert [row['message'] for row in stalled] == [
        'Mischievous Badge Hunt has gone 8 hours and 43 minutes without a badge, a new area, a new Pokédex entry '
        'or a League win, at 8 badges. It is held in a trainer battle at Route 22.']


def test_a_gen2_postgame_that_only_gains_trainee_levels_is_not_stalled(sweep):
    sweep.adventure.row(SILVER)
    start = SILVER[0]
    sweep.start(start, 'silver')
    level = 60
    for minute in range(25, 40 * 60, 25):
        if minute % 50 == 0:
            level += 1
            sweep.adventure.event(start + minute * 60, 'level', f'BEEFSCOUT grew to level {level}')
        if minute % 60 < 25:
            assert sweep.at(start + minute * 60) == []
    assert sweep.at(start + 40 * HOUR) == []
    assert sweep.sent == []


def test_a_postgame_day_without_a_level_league_win_or_dex_change_is_one_alert(sweep):
    sweep.adventure.row(SILVER)
    start = SILVER[0]
    sweep.adventure.event(start + HOUR, 'level', 'BEEFSCOUT grew to level 83')
    sweep.start(start + HOUR, 'silver')
    # Exp, repeat catches and other entries keep coming, and none of them is progress.
    for hour in range(2, 25):
        sweep.adventure.event(start + hour * HOUR, 'catch', 'Caught Golbat!')
        sweep.adventure.event(start + hour * HOUR + 1, 'trainer', 'Beat Cooltrainer Nick')
        sweep.adventure.event(start + hour * HOUR + 2, 'release', 'Said goodbye to a spare Golbat')
        assert sweep.at(start + hour * HOUR + 3) == []
    stalled = sweep.at(start + 25 * HOUR + 60)
    assert [row['message'] for row in stalled] == [
        'Mischievous Badge Hunt has gone 24 hours and 1 minute without a League win, a Pokédex change or a level up.']
    for hour in range(26, 30):
        assert len(sweep.at(start + hour * HOUR)) == 1
    assert sweep.sent == [('Needs attention', stalled[0]['message'])]
    sweep.adventure.row((start + 30 * HOUR, *SILVER[1:5], 167, 0))
    assert sweep.at(start + 30 * HOUR + 60) == []
    assert [title for title, _ in sweep.sent] == ['Needs attention', 'Recovered']


def test_story_levels_do_not_count_and_a_new_area_does(sweep):
    for row in RED_STORY[:2]:
        sweep.adventure.row(row)
    last = RED_STORY[1][0]
    sweep.adventure.event(last + HOUR, 'level', 'SPOONMAYOR grew to level 40')
    sweep.start(last)
    assert len(sweep.at(last + 3 * HOUR + 60)) == 1
    sweep.adventure.event(last + 3 * HOUR + 90, 'map', 'Found Route 23')
    assert sweep.at(last + 3 * HOUR + 120) == []


def test_a_reload_that_rewinds_past_a_catch_is_no_progress(tmp_path):
    """A reload round goes back to a save from before a catch, so the next row is one lower, and the
    replay's catch writes the old count again. Neither row is progress."""
    adventure = Adventure(tmp_path)
    start, catch = RED_STORY[0], RED_STORY[1]
    adventure.row(start)
    adventure.row(catch)
    adventure.row((catch[0] + HOUR, *start[1:]))
    adventure.row((catch[0] + 2 * HOUR, *catch[1:]))
    path = tmp_path / 'adventures' / AID / 'pokesim.sqlite'
    assert progress_sweep.read(path, 1).last == catch[0]
    adventure.row((catch[0] + 3 * HOUR, 7, 61, None, 0, None, None))
    assert progress_sweep.read(path, 1).last == catch[0] + 3 * HOUR


@pytest.mark.parametrize('species, progress', [(19, True), (16, False)])
def test_a_new_entry_after_a_rewind_is_progress_and_a_replayed_one_is_not(tmp_path, species, progress):
    """A rewind from 60 owned to 59, then a catch of a species this game never had, writes 60 again, the old
    high. It is a new Pokédex entry. The replayed catch of the species the rewind took writes the same counts
    and is not."""
    adventure = Adventure(tmp_path)
    start, catch = RED_STORY[0], RED_STORY[1]
    adventure.row(start)
    adventure.caught(catch[0], 16)
    adventure.row(catch)
    adventure.row((catch[0] + HOUR, *start[1:]))
    adventure.caught(catch[0] + 2 * HOUR, species)
    adventure.row((catch[0] + 2 * HOUR, *catch[1:]))
    path = tmp_path / 'adventures' / AID / 'pokesim.sqlite'
    assert progress_sweep.read(path, 1).last == (catch[0] + 2 * HOUR if progress else catch[0])


class Game:
    """One game's journal as the running game writes it, through Store.add_event. The headline row, the
    entry and each of its progress rows take their own times in that order, so a receive row an entry
    writes comes after the row its owned count rose in."""

    def __init__(self, store, generation):
        self.store, self.generation = store, generation
        self.event = Gen2Event if generation == 2 else Event
        # Seven badges and 59 owned, the Red story rows' counts.
        self.owned = set(range(100, 159))
        self.write('badge')

    def snapshot(self):
        return SimpleNamespace(valid=True, started=True, badges=0b1111111, owned=set(self.owned), seen=set(self.owned),
                               map_name='Route 1', playtime=(0, 0, 0), generation=self.generation, in_battle=0)

    def write(self, kind, **fields):
        self.store.add_event(self.event(kind, 'entry', **fields), self.snapshot(), None, None)

    def entry(self, species, kind):
        """A new owned species, journaled as each game does it."""
        before = self.snapshot()
        self.owned.add(species)
        if self.generation == 1:
            # events.py: one entry for the species, a catch, an obtain or an evolution, tagged dex.
            self.write(kind, progress='dex', species=species)
            return
        # gen2/emulator.py: the Pokédex entry for any new owned species first, then the party's own entries.
        names = SimpleNamespace(species={})
        self.store.add_event(gen2_journal.catch(names, species, before, self.snapshot(), Gen2Event),
                             self.snapshot(), None, None)
        if kind == 'hatch':
            self.write('hatch', species=species)
        elif kind == 'evolve':
            self.write('evolve')

    def catch(self, species):
        # The cartridge hook writes the receipt before the next reading journals the catch.
        progress_events.write(self.store, 'catch', species=species)
        self.entry(species, 'catch')

    def rewind(self, *species):
        """A reload to a save from before these catches. The next entry writes the lower row."""
        self.owned -= set(species)
        self.write('trainer')

    def row(self):
        """The time of the newest headline row."""
        return self.store.db.execute('SELECT ts FROM progress ORDER BY rowid DESC LIMIT 1').fetchone()[0]

    def last(self):
        return progress_sweep.read(self.store.dir / 'pokesim.sqlite', self.generation).last


@pytest.fixture
def played(tmp_path):
    store = Store(tmp_path / 'adventures' / AID)
    yield lambda generation: Game(store, generation)
    store.close()


def test_a_gen2_hatch_below_the_old_high_is_progress_and_the_next_replay_is_not(played):
    """Gold journals a hatched species' Pokédex entry, with the owned rise, before the hatch entry and its
    receive row. A replayed catch after it restores the old high and is no new entry."""
    gold = played(2)
    gold.catch(16)
    gold.catch(19)
    gold.rewind(16, 19)
    gold.entry(175, 'hatch')
    hatched = gold.row()
    gold.catch(16)
    assert hatched <= gold.last() < gold.row()


@pytest.mark.parametrize('generation', [1, 2])
def test_a_first_evolution_below_the_old_high_is_progress(played, generation):
    """An evolution writes no catch or receive row, only its Pokédex entry."""
    run = played(generation)
    run.catch(16)
    run.catch(19)
    run.rewind(16, 19)
    run.entry(17, 'evolve')
    assert run.last() >= run.row()


def test_a_gen1_obtain_below_the_old_high_is_progress(played):
    """Red writes an obtain's receive row in the entry's own transaction, after its headline row."""
    red = played(1)
    red.catch(16)
    red.catch(19)
    red.rewind(16, 19)
    red.entry(25, 'obtain')
    assert red.last() >= red.row()


@pytest.mark.parametrize('generation', [1, 2])
def test_a_reload_loop_replaying_one_catch_never_moves_the_last_progress(played, generation):
    run = played(generation)
    run.catch(16)
    first = run.last()
    for _ in range(3):
        run.rewind(16)
        run.catch(16)
        assert run.last() == first


def test_a_restart_counts_the_new_game_from_its_own_start(tmp_path):
    """An owner restart keeps the old game's progress rows. The new game's counts are lower, and each
    of its own rises is progress."""
    adventure = Adventure(tmp_path)
    for row in RED_STORY:
        adventure.row(row)
    restart = RED_STORY[-1][0] + HOUR
    adventure.db.execute('INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)',
                         (adventure_records.KEY, json.dumps(adventure_records.fresh(restart))))
    adventure.row((restart + 60, 0, 1, None, 0, None, None))
    adventure.row((restart + HOUR, 1, 5, None, 0, None, None))
    assert progress_sweep.read(tmp_path / 'adventures' / AID / 'pokesim.sqlite', 1).last == restart + HOUR


def test_the_sweep_reads_the_restart_under_the_records_key():
    # The sweep cannot import adventure_records, which needs the game data, so it names the key itself.
    assert progress_sweep.RECORDS == adventure_records.KEY


def test_a_kept_improvement_restarts_the_hour_without_progress(sweep):
    """A rarer or shiny copy of a species already owned adds no Pokédex entry, so the worker summary
    stays the same. Its improve row is progress all the same."""
    sweep.watchdog.limits = Limits(not_live=10 ** 9, sweep=0)
    sweep.adventure.row(SILVER)
    start = SILVER[0]
    sweep.start(start, 'silver', status(play_clock={'seconds': 0}))
    sweep.at(start)
    for minute in (50, 100, 150):
        sweep.adventure.db.execute("INSERT INTO progress_events(ts, kind, net) VALUES (?, 'improve', 1)",
                                   (start + minute * 60 - 30,))
        sweep.at(start + minute * 60, status(play_clock={'seconds': minute * 60}))
        assert 'no_progress' not in sweep.kinds()
    sweep.at(start + 211 * 60, status(play_clock={'seconds': 211 * 60}))
    assert 'no_progress' in sweep.kinds()


def test_a_database_from_before_progress_events_reads_no_improvement(tmp_path):
    path = tmp_path / 'pokesim.sqlite'
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE progress (ts REAL, badges INTEGER, owned INTEGER, seen INTEGER, league INTEGER, '
                   'level100 INTEGER, perfect INTEGER)')
        db.execute('CREATE TABLE events (id INTEGER PRIMARY KEY, ts REAL, type TEXT, map TEXT)')
        db.execute('INSERT INTO progress VALUES (?,?,?,?,?,?,?)', SILVER)
        db.commit()
    reading = progress_sweep.read(path, 2)
    assert reading.postgame and reading.improved == 0


def test_a_library_outside_the_app_reads_the_same_way(tmp_path):
    red = Adventure(tmp_path, 'a' * 32)
    for row in RED_STORY:
        red.row(row)
    (tmp_path / 'adventures' / ('a' * 32) / 'adventure.json').write_text('{"name": "Red", "version": "red"}', encoding='utf-8')
    Adventure(tmp_path, 'b' * 32)
    (tmp_path / 'adventures' / ('b' * 32) / 'adventure.json').write_text('{"name": "Gold", "version": "gold"}', encoding='utf-8')
    now = RED_STORY[-1][0] + 2 * 15684 + 360
    assert progress_sweep.library(tmp_path, now) == [
        f'{"a" * 32} Red: STALLED, 8.8 h without progress, limit 8.7 h, 8 badges',
        f'{"b" * 32} Gold: no progress yet']


def test_time_held_still_never_counts(sweep):
    sweep.adventure.row(SILVER)
    start = SILVER[0]
    sweep.start(start, 'silver')
    assert sweep.at(start + 20 * HOUR, status(paused=True)) == []
    assert sweep.at(start + 30 * HOUR, status(paused=True)) == []
    assert sweep.at(start + 53 * HOUR, status()) == []
    assert len(sweep.at(start + 54 * HOUR + 60)) == 1


# Gold at Violet Gym with 0 badges: the last progress row, then two reloads 34 minutes apart.
VIOLET_ROW = (1794247024.4673505, 0, 4, None, 0, None, None)
VIOLET_STALLS = (1794247332.24468, 1794249403.3313262)


def test_two_stalls_at_one_place_within_an_hour_alert_at_once(sweep):
    sweep.adventure.row(VIOLET_ROW)
    sweep.adventure.event(VIOLET_STALLS[0] - 600, 'stall', 'Stuck?', 'Route 31')
    sweep.adventure.event(VIOLET_STALLS[0], 'stall', 'Stuck? The adventure had to reload twice', 'Violet Gym')
    sweep.start(VIOLET_STALLS[0] + 60, 'gold')
    # One stall here and one somewhere else is the game's own recovery doing its job.
    assert sweep.at(VIOLET_STALLS[0] + 60) == [] and sweep.kinds() == []
    sweep.adventure.event(VIOLET_STALLS[1], 'stall', 'Stuck? The adventure had to reload twice', 'Violet Gym')
    sweep.at(VIOLET_STALLS[1] + 60)
    # The three hour floor is still far off, and the repeat does not wait for it.
    assert sweep.kinds() == ['repeat_stall']
    assert sweep.sent == [('Needs attention', 'Mischievous Badge Hunt got stuck 2 times at Violet Gym within 35 minutes.')]
    sweep.at(VIOLET_STALLS[0] + HOUR + 60)
    assert sweep.kinds() == [] and [title for title, _ in sweep.sent] == ['Needs attention', 'Recovered']


def test_full_boxes_and_a_day_without_a_catch_alert(sweep):
    sweep.adventure.row(SILVER)
    start = SILVER[0]
    sweep.adventure.event(start, 'catch', 'Caught Golbat!')
    full = status(watch={'map': 1, 'owned': 251, 'badges': 16, 'hall_of_fame': 3, 'boxes_full': True})
    sweep.start(start, 'silver')
    sweep.at(start + 23 * HOUR, full)
    assert 'boxes_full' not in sweep.kinds()
    sweep.at(start + 24 * HOUR + 60, full)
    assert 'boxes_full' in sweep.kinds()
    assert ('Needs attention', 'Mischievous Badge Hunt has full boxes and has caught nothing for 24 hours and 1 minute.') in sweep.sent
    sweep.at(start + 24 * HOUR + 120, status())
    assert 'boxes_full' not in sweep.kinds()


def test_the_supervisor_summary_says_when_every_box_is_full():
    from pokesim.web.app import status_summary
    def boxes(*counts):
        return status_summary({'game': {'storage': {'box_counts': list(counts), 'capacity': 20}}})['watch']['boxes_full']
    assert boxes(20, 20, 20) is True
    assert boxes(20, 19, 20) is False
    assert boxes() is False
