import hashlib
import json
import sqlite3

import pytest

from pokesim import config
from pokesim.replay.progress import (Axis, Episode, Flag, LedgerChecks, Readiness, Replayed, Row, Status, alarms,
                                     connect, ground_truth, ledger_score, load, main, rebuild, reclassified, replay,
                                     score, segments, shadow_ledger, stored_rows)
from pokesim.progress_events import HOUR
from pokesim.runtime.ledger import INTERVAL, LAST_RUNG, LIMIT
from pokesim.runtime.reload import FRAMES_PER_SECOND
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE
from pokesim.stalls import GEN1_HELD_RISE

T0 = 1_700_000_000


def playtime(seconds):
    return f'{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}'


def store(folder, version='red', events=(), receipts=(), progress=()):
    """A small adventure folder with only the tables the replay reads."""
    folder.mkdir(parents=True)
    (folder / 'adventure.json').write_text(json.dumps({'id': folder.name, 'version': version}), encoding='utf-8')
    db = sqlite3.connect(folder / 'pokesim.sqlite')
    db.execute('CREATE TABLE events (id INTEGER PRIMARY KEY, ts REAL, type TEXT, title TEXT, body TEXT, detail TEXT, '
               'map TEXT, playtime TEXT)')
    db.execute('CREATE TABLE capture_receipts (recorded_at REAL, fingerprint TEXT, dex INTEGER)')
    db.execute('CREATE TABLE progress (ts REAL, badges INTEGER, owned INTEGER, league INTEGER, level100 INTEGER, '
               'perfect INTEGER)')
    db.execute('CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT)')
    for i, (ts, kind, title, body, *place) in enumerate(events, 1):
        db.execute('INSERT INTO events VALUES (?, ?, ?, ?, ?, NULL, ?, ?)',
                   (i, ts, kind, title, body, place[0] if place else 'Route 1', playtime(int(ts - T0) + 3600)))
    db.executemany('INSERT INTO capture_receipts VALUES (?, ?, ?)', receipts)
    db.executemany('INSERT INTO progress VALUES (?, ?, ?, ?, ?, ?)', progress)
    db.commit()
    db.close()
    return folder


def shadow(folder, rows):
    """Add the writers' progress_events rows, (ts, frame, kind, species, net, rewound), to a store. Rows
    that also give (goal, identity, score) get a table with those columns, as today's writers keep."""
    noted = bool(rows) and len(rows[0]) == 9
    db = sqlite3.connect(folder / 'pokesim.sqlite')
    db.execute('CREATE TABLE progress_events (id INTEGER PRIMARY KEY, frame INTEGER, ts REAL, kind TEXT, '
               'species INTEGER, net INTEGER, rewound INTEGER' + (', goal TEXT, identity TEXT, score INTEGER)' if noted else ')'))
    columns = 'ts, frame, kind, species, net, rewound' + (', goal, identity, score' if noted else '')
    db.executemany(f'INSERT INTO progress_events ({columns}) VALUES ({", ".join("?" * len(rows[0]))})', rows)
    db.commit()
    db.close()
    return folder


def truth(folder, rows):
    """Add stall_truth rows, (frame, ts, kind, source, detail), as stall_truth.record writes them."""
    db = sqlite3.connect(folder / 'pokesim.sqlite')
    db.execute("CREATE TABLE stall_truth (id INTEGER PRIMARY KEY AUTOINCREMENT, frame INTEGER, ts REAL NOT NULL, "
               "kind TEXT NOT NULL, source TEXT NOT NULL DEFAULT '', detail_json TEXT NOT NULL DEFAULT '{}')")
    db.executemany('INSERT INTO stall_truth (frame, ts, kind, source, detail_json) VALUES (?, ?, ?, ?, ?)',
                   [(frame, ts, kind, source, json.dumps(detail)) for frame, ts, kind, source, detail in rows])
    db.commit()
    db.close()
    return folder


def quiet(folder, version='red', hours=10, maps=('Route 1',), extra=(), receipts=()):
    """A new area, then a playtime entry every ten minutes, which keeps the worker running and is no
    progress. Each entry stands in ``maps`` in turn."""
    events = [(T0, 'map', 'Found Route 2', '')] + [
        (T0 + i * 600, 'playtime', 'Played on', '', maps[i % len(maps)]) for i in range(1, hours * 6 + 1)]
    return store(folder, version=version, events=sorted([*events, *extra]), receipts=receipts)


def played(adventure):
    """The playtime axis the store's entries give, one frame per frame of play."""
    return Axis([(e.ts, (e.ts - T0 + 3600) * 60) for e in adventure.events], 'playtime')


def churning(tmp_path):
    """Four hours of catching the same thing every five minutes, then the live stall alert."""
    events = [(T0, 'badge', 'Won the Boulder Badge', '')]
    receipts = []
    for i in range(1, 49):
        ts = T0 + i * 300
        events.append((ts, 'catch', 'Caught Rattata', ''))
        receipts.append((ts, f'catch-{i}', 19))
    events.append((T0 + 49 * 300, 'stall', 'Stuck? 2 game hours without progress', 'after 120 real minutes'))
    return store(tmp_path / 'adv', events=events, receipts=receipts)


def test_rebuild_kinds_and_net(tmp_path):
    events = [
        (T0, 'obtain', 'Received Eevee from a gift', ''),
        (T0 + 10, 'release', 'Said goodbye to a spare Eevee Lv 25', ''),
        (T0 + 20, 'badge', 'Won the Boulder Badge', ''),
        (T0 + 30, 'map', 'Found Route 2', ''),
        (T0 + 40, 'item', 'Got a Potion', ''),
        (T0 + 50, 'item', 'Got a Potion', ''),
        (T0 + 60, 'trainer', 'Beat Youngster', ''),
        (T0 + 70, 'trainer', 'Beat Youngster', ''),
        (T0 + 80, 'marathon', 'Kanto Marathon is on!', ''),
        (T0 + 190, 'marathon', 'Kanto Marathon finished!', ''),
        (T0 + 200, 'champion', 'Became Champion', ''),
    ]
    adv = load(store(tmp_path / 'adv', events=events, receipts=[(T0 + 5, 'catch-1', 19)],
                     progress=[(T0, 0, 1, 0, 0, 0), (T0 + 100, 1, 3, 0, 1, 0)]))
    rows = rebuild(adv, Axis([], 'wall'))
    kinds = [(r.kind, r.net, r.key) for r in rows]
    assert ('receive', 0, 'eevee') in kinds and ('release', 0, 'eevee') in kinds
    assert ('catch', 0, 'dex:19') in kinds
    assert [r.net for r in rows if r.kind == 'item'] == [1, 0]
    assert sum(r.kind == 'event' for r in rows) == 1
    assert sum(r.kind == 'checkpoint' for r in rows) == 11
    assert sum(r.kind == 'dex' for r in rows) == 2 and sum(r.kind == 'improve' for r in rows) == 1
    assert {r.kind for r in rows if r.net} == {'badge', 'area', 'item', 'event', 'checkpoint', 'league', 'dex', 'improve'}


def test_called_off_marathon_has_no_checkpoints(tmp_path):
    events = [(T0, 'marathon', 'Johto Marathon is on!', ''), (T0 + 60, 'marathon', 'Johto Marathon called off', '')]
    adv = load(store(tmp_path / 'adv', version='gold', events=events))
    assert not [r for r in rebuild(adv, Axis([], 'wall')) if r.kind == 'checkpoint']


def test_duplicate_catches_stall_old_misses_new_catches(tmp_path):
    adv = load(churning(tmp_path))
    end = adv.events[-1].ts
    axis = Axis([(e.ts, (e.ts - T0 + 3600) * 60) for e in adv.events], 'playtime')
    episodes = ground_truth(adv, axis)
    assert len(episodes) == 1
    old, new, churn, _ = replay(adv, axis, rebuild(adv, axis), end - 86400, end)
    assert not [f for f in old if f.check == 'stallwatch']
    assert [f for f in new if f.check == 'stallwatch']
    assert churn
    assert score(episodes, old, end - 86400, end)['missed'] == 1
    assert score(episodes, new, end - 86400, end)['caught'] == 1


def test_the_ledger_climbs_a_quiet_stretch_at_its_limit_then_each_interval(tmp_path):
    adv = load(quiet(tmp_path / 'adv'))
    axis = played(adv)
    *_, ledger = replay(adv, axis, rebuild(adv, axis), T0, T0 + 10 * 3600)
    since, climbs = axis(T0), ledger['ledger']['climbs']
    assert [c['rung'] for c in climbs] == list(range(1, LAST_RUNG + 1))
    assert [c['frame'] for c in climbs] == [since + LIMIT + k * INTERVAL for k in range(LAST_RUNG)]
    assert {c['since'] for c in climbs} == {since} and {c['tier'] for c in climbs} == {'frozen'}
    assert {c['trigger'] for c in climbs} == {'quiet'}
    # The rungs of one stretch are one alarm from its start, and the last rung holds it.
    raised = alarms(ledger['ledger']['flags'])
    assert len(raised) == 1 and raised[0].start == since
    assert ledger['ledger']['held'][0][0] == since + LIMIT + (LAST_RUNG - 1) * INTERVAL
    # A stretch whose player keeps moving circles rather than freezes.
    adv = load(quiet(tmp_path / 'moving', maps=('Route 1', 'Route 2')))
    *_, moving = replay(adv, played(adv), rebuild(adv, played(adv)), T0, T0 + 10 * 3600)
    assert {c['tier'] for c in moving['ledger']['climbs']} == {'circling'}


def test_a_new_best_level_ends_the_ledger_stretch_and_a_repeat_does_not(tmp_path):
    def grew(minute, level):
        return (T0 + minute * 60, 'level', f'PIDGEY grew to level {level}', '')
    adv = load(quiet(tmp_path / 'adv', hours=5, extra=[grew(1, 10), grew(100, 10), grew(110, 11)]))
    axis = played(adv)
    *_, ledger = replay(adv, axis, rebuild(adv, axis), T0, T0 + 5 * 3600)
    # The first sight only sets a best, and a reload's repeat of it ends nothing.
    assert ledger['ledger']['climbs'][0]['frame'] == axis(T0 + 110 * 60) + LIMIT
    assert ledger['ledger']['stretches'][0]['ended_by'] == 'level'
    # Without the best-level count, as section 5.4 measures both ways, the level-ups end nothing.
    assert ledger['ledger_no_levels']['climbs'][0]['frame'] == axis(T0) + LIMIT


@pytest.mark.skipif(not GEN1_HELD_RISE, reason='the held rise is gone')
def test_a_new_most_held_ends_the_ledger_stretch_in_red_blue_and_yellow_only(tmp_path):
    receipts = [(T0 + i * 1800, f'catch-{i}', 19) for i in range(1, 10)]
    for version in ('red', 'gold'):
        adv = load(quiet(tmp_path / version, version=version, hours=5, receipts=receipts))
        axis = played(adv)
        *_, ledger = replay(adv, axis, rebuild(adv, axis), T0, T0 + 5 * 3600)
        if version == 'red':
            assert not ledger['ledger']['climbs']
            assert ledger['ledger_no_held']['climbs'][0]['frame'] == axis(T0) + LIMIT
        else:
            assert 'ledger_no_held' not in ledger
            assert ledger['ledger']['climbs'][0]['frame'] == axis(T0) + LIMIT


def test_false_alarms_and_healthy_fires_split_by_the_top_rung_they_reached(tmp_path):
    # A badge at minute 250 ends the first stretch at rung 2, and the next stretch reaches rung 3 by minute 600.
    adv = load(quiet(tmp_path / 'adv', extra=[(T0 + 250 * 60, 'badge', 'Won the Boulder Badge', '')]))
    axis = played(adv)
    *_, ledger = replay(adv, axis, rebuild(adv, axis), T0, T0 + 10 * 3600)
    result = ledger_score([], ledger['ledger'], T0, T0 + 10 * 3600, [])
    assert [c['rung'] for c in ledger['ledger']['climbs']] == [1, 2, 1, 2, 3]
    assert result['false_alarms'] == 2 and result['false_alarms_by_top_rung'] == {'2': 1, '3': 1}
    assert result['healthy_false_fires'] == 2 and result['healthy_by_top_rung'] == {'2': 1}


def test_the_shadow_ledger_keeps_the_live_rows_and_scores_them(tmp_path):
    # PlayClock frames run 36 times faster than wall time on this statistics axis.
    rate = 1000 * HOUR / 100000
    folder = truth(store(tmp_path / 'adv', events=[(T0, 'map', 'Found Route 2', '')]), [
        (20000 * rate, T0 + 20000, 'ledger', 'ledger',
         {'rung': 1, 'since': 20000 * rate - LIMIT, 'tier': 'frozen', 'trigger': 'quiet', 'quiet_game_minutes': 120,
          'hidden': {}}),
        (80000 * rate, T0 + 80000, 'help', '', {'request': 'stall'}),
        (80010 * rate, T0 + 80010, 'ledger', 'ledger',
         {'rung': 2, 'since': 80010 * rate - LIMIT - INTERVAL, 'tier': 'circling', 'trigger': 'quiet',
          'quiet_game_minutes': 204, 'hidden': {}}),
    ])
    adv = load(folder)
    axis = Axis([(T0, 0), (T0 + 100000, 1000 * HOUR)], 'statistics')
    live = shadow_ledger(adv, axis, ground_truth(adv, axis), T0, T0 + 100000)
    assert [(c['ts'], c['frame'], c['rung'], c['tier']) for c in live['climbs']] == [
        (T0 + 20000, 20000 * rate, 1, 'frozen'), (T0 + 80010, 80010 * rate, 2, 'circling')]
    scored = live['score']
    assert (scored['stalls'], scored['caught'], scored['false_alarms']) == (1, 1, 1)
    assert scored['detect_frames']['median'] == 10 * rate + 2 * config.STUCK_RELOAD_SECONDS * FRAMES_PER_SECOND
    assert scored['false_alarms_by_top_rung'] == {'1': 1}


def test_a_loop_climbs_the_ledger_to_its_last_rung_at_once():
    clock = [216000.0]
    checks = LedgerChecks(False, Replayed(clock), Status())
    checks.restart()
    assert checks.tick(T0, clock[0], []) == []
    clock[0] += 3600
    flags = checks.tick(T0 + 60, clock[0], [Flag(T0 + 60, clock[0], 'loopguard')])
    assert [(f.check, f.since) for f in flags] == [('ledger', 216000)]
    assert [(c['rung'], c['trigger']) for c in checks.climbs] == [(LAST_RUNG, 'loop')]
    # A worker restart reads the kept stretch back, so it climbs nothing again.
    checks.restart()
    clock[0] += 3600
    assert checks.tick(T0 + 120, clock[0], []) == [] and checks.ledger.since == 216000


def test_stall_truth_rows_join_the_ground_truth_and_restarts_do_not(tmp_path):
    # PlayClock frames run 36 times faster than wall time on this statistics axis.
    rate = 1000 * HOUR / 100000
    folder = truth(store(tmp_path / 'adv', events=[(T0, 'map', 'Found Route 2', '')]), [
        (50000 * rate, T0 + 50000, 'bundle', '', {'stall': 'quiet', 'quiet_game_minutes': 150}),
        (80000 * rate, T0 + 80000, 'help', '', {'request': 'stall'}),
        (90000 * rate, T0 + 90000, 'restart', 'owner', {'action': 'start'}),
        (95000 * rate, T0 + 95000, 'restart', 'boot', {}),
        (97000 * rate, T0 + 97000, 'restart', 'supervisor', {'why': 'its worker exited'}),
        (99000 * rate, T0 + 99000, 'ledger', 'ledger', {'rung': 1, 'hidden': {}}),
    ])
    adv = load(folder)
    axis = Axis([(T0, 0), (T0 + 100000, 1000 * HOUR)], 'statistics')
    episodes = ground_truth(adv, axis)
    assert [e.sources for e in episodes] == [['bundle row'], ['help row']]
    bundle, asked = episodes
    assert (bundle.start_frame, bundle.end_frame) == (50000 * rate - 150 * MINUTE, 50000 * rate)
    assert bundle.start_ts == pytest.approx(axis.when(bundle.start_frame)) and bundle.end_ts == T0 + 50000
    # Two stuck spells are game time, so they span the same frames however fast the axis runs.
    assert asked.end_frame - asked.start_frame == 2 * config.STUCK_RELOAD_SECONDS * FRAMES_PER_SECOND
    assert asked.start_ts == pytest.approx(axis.when(asked.start_frame))
    assert asked.end_ts - asked.start_ts == pytest.approx(2 * config.STUCK_RELOAD_SECONDS * FRAMES_PER_SECOND / rate)
    assert [(row.kind, row.source) for row in adv.truth if row.kind == 'restart'] == [
        ('restart', 'owner'), ('restart', 'boot'), ('restart', 'supervisor')]
    assert axis.when(axis(T0 + 1234.5)) == pytest.approx(T0 + 1234.5)


def test_cli_reports_the_ledger_beside_the_old_checks(tmp_path):
    folder = churning(tmp_path / 'stores')
    truth(folder, [(None, T0 + 49 * 300 + 5, 'help', '', {'request': 'quiet_unclimbed'})])
    out = tmp_path / 'out' / 'report.json'
    assert main(['run', str(tmp_path / 'stores'), '--days', '7', '--out', str(out)]) == 0
    report = json.loads(out.read_text(encoding='utf-8'))
    result = report['inputs'][0]['adventures'][0]
    # Each catch is a new most held, so the ledger misses the churn as the old checks do, and catches it without.
    assert (result['ledger']['caught'], result['ledger']['missed'], result['ledger']['missed_by_limit']) == (0, 1, 1)
    assert result['ledger']['missed_by_source'] == {'help row': 1, 'stall alert': 1}
    variants = result['ledger_variants']
    assert (variants['ledger_no_held']['caught'], variants['ledger_no_held']['missed_by_limit']) == (1, 0)
    assert set(variants) == {'ledger_no_levels', 'ledger_no_held'}
    assert result['quiet_unclimbed'] == 1 and result['ledger_bar']
    assert report['ledger_bar']['pass'] is False and report['constants']['ledger_limit_frames'] == LIMIT


def test_the_old_watchdog_reads_the_worker_quiet_stretch_as_main_does(tmp_path):
    # Playtime entries every 10 minutes keep the worker running, and none of them is progress.
    events = [(T0, 'map', 'Found Route 2', '')] + [(T0 + i * 600, 'playtime', 'Played on', '') for i in range(1, 25)]
    # A catch every 50 minutes and no other progress for four hours. Red counts each as a held rise.
    receipts = [(T0 + minute * 60, f'catch-{minute}', 19) for minute in range(50, 240, 50)]

    def quiet(name, receipts):
        adv = load(store(tmp_path / name, events=events, receipts=receipts))
        axis = Axis([(e.ts, (e.ts - T0 + 3600) * 60) for e in adv.events], 'playtime')
        old, *_ = replay(adv, axis, [], T0, T0 + 4 * 3600)
        return [f for f in old if f.check == 'watchdog']
    assert quiet('none', []) and bool(quiet('caught', receipts)) is not GEN1_HELD_RISE


def test_the_old_watchdog_restarts_on_a_gold_silver_or_crystal_catch_improve_row_as_the_worker_does(tmp_path):
    # A Gen II worker restarts its stall clock on a copy that wrote an improve row (GoalWatch.take_kept),
    # rewound or not. A level gain's improve row and any Gen I improve row restart nothing.
    events = [(T0, 'map', 'Found Route 29', '')] + [(T0 + i * 600, 'playtime', 'Played on', '') for i in range(1, 25)]

    def quiet(name, version, key):
        adv = load(store(tmp_path / name, version=version, events=events))
        axis = Axis([(e.ts, (e.ts - T0 + 3600) * 60) for e in adv.events], 'playtime')
        rows = [Row(T0 + minute * 60, axis(T0 + minute * 60), 'improve', minute % 100 // 50, key)
                for minute in range(50, 240, 50)]
        old, *_ = replay(adv, axis, rows, T0, T0 + 4 * 3600)
        return [f for f in old if f.check == 'watchdog']
    assert quiet('gold-none', 'gold', 'level') and quiet('red-kept', 'red', '')
    assert not quiet('gold-kept', 'gold', '') and not quiet('crystal-kept', 'crystal', '')


def test_score_counts_false_alarms_and_time_to_detect():
    episode = Episode(1000, 100 * HOUR, 8200, 102 * HOUR, ['label'])
    flags = [Flag(5000, 101 * HOUR, 'stallwatch'), Flag(5060, 101 * HOUR + 60, 'watchdog'),
             Flag(90000, 200 * HOUR, 'stallwatch')]
    result = score([episode], flags, 0, 100000)
    assert (result['caught'], result['missed'], result['false_alarms']) == (1, 0, 1)
    assert result['detect_frames'] == {'median': HOUR, 'worst': HOUR}
    assert result['detect_minutes']['median'] == pytest.approx(4000 / 60, abs=0.1)


def test_one_quiet_stretch_is_one_alarm():
    episode = Episode(1000, 100 * HOUR, 8200, 102 * HOUR, ['label'])
    # A stall alert, the watchdog beside it and the repeat alert six hours on, all after the same last progress.
    stretch = [Flag(5000, 101 * HOUR, 'stallwatch', 99 * HOUR), Flag(5060, 101 * HOUR + 60, 'watchdog', 99 * HOUR),
               Flag(27000, 107 * HOUR, 'stallwatch', 99 * HOUR)]
    raised = alarms(stretch)
    assert len(raised) == 1 and (raised[0].start, raised[0].end) == (99 * HOUR, 107 * HOUR)
    result = score([episode], stretch, 0, 100000)
    assert (result['caught'], result['false_alarms'], result['alarms']) == (1, 0, 1)
    # Without the stretch they share, the repeat six hours on is a second alarm, and a false one.
    assert score([episode], [Flag(f.ts, f.frame, f.check) for f in stretch], 0, 100000)['false_alarms'] == 1
    # A stretch far from every stall is one false alarm.
    far = [Flag(90000, 200 * HOUR, 'stallwatch', 197 * HOUR), Flag(91000, 206 * HOUR, 'stallwatch', 197 * HOUR)]
    assert score([episode], far, 0, 100000)['false_alarms'] == 1


def test_rebuilt_level_gains_count_inside_the_band(tmp_path):
    grew = lambda ts, name, level: (ts, 'level', f'{name} grew to level {level}', '')
    events = [grew(T0, 'CHARMANDER', 22), grew(T0 + 10, 'CHARMANDER', 23), grew(T0 + 20, 'CHARMANDER', 24),
              (T0 + 30, 'blackout', 'Blacked out', '', 'Pewter Gym'),
              grew(T0 + 40, 'CHARMANDER', 25), grew(T0 + 50, 'CHARMANDER', 25), grew(T0 + 60, 'PIDGEY', 4),
              (T0 + 70, 'badge', 'Beat Brock! Got the Boulder Badge', ''), grew(T0 + 80, 'CHARMANDER', 26)]
    rows = rebuild(load(store(tmp_path / 'adv', events=events)), Axis([], 'wall'))
    # Brock's target is 23 and a loss to him raises it. A reload's repeat and a Pokémon far under the
    # party's best are not progress, and after the badge the next boss's band counts.
    assert [(r.kind, r.net) for r in rows if r.kind in ('level', 'improve')] == [
        ('improve', 1), ('improve', 1), ('level', 0), ('improve', 1), ('level', 0), ('level', 0), ('improve', 1)]


def test_from_the_third_loss_to_a_leader_a_low_fighter_counts_too(tmp_path):
    lost = [(T0 + n, 'blackout', 'Blacked out', '', 'Cinnabar Gym') for n in (30, 40, 50)]
    folder = shadow(store(tmp_path / 'adv', events=lost), [
        (T0 + 10, None, 'level', 6, 0, 0, 'train_volcano', 'a', 50),
        (T0 + 45, None, 'level', 6, 0, 0, 'train_volcano', 'b', 30),
        (T0 + 60, None, 'level', 6, 0, 0, 'train_volcano', 'b', 31),
        (T0 + 70, None, 'level', 6, 0, 0, 'train_volcano', 'b', 31),
    ])
    assert [r.net for r in reclassified(load(folder), Axis([], 'wall'))][1:] == [0, 1, 0]


def test_a_badge_ends_the_losses_in_a_row_and_the_league_has_no_waits(tmp_path):
    lost = [(T0 + n, 'blackout', 'Blacked out', '', place) for n, place in enumerate(
        ['Cinnabar Gym', 'Cinnabar Gym', "Lance's Room"])]
    won = (T0 + 5, 'badge', 'Beat Blaine! Got the Volcano Badge', '')
    tracker = Readiness(False)
    for entry in load(store(tmp_path / 'adv', events=[*lost, won])).events:
        if entry.type == 'badge':
            assert tracker.waits() == {'volcano': {'losses': 2}}
        tracker.entry(entry)
    assert tracker.waits() == {}
    # Lance's Room raises the League's bar as before, and a training gain reads both.
    assert tracker.levels() == {'league': 1}
    assert tracker.gain('a', 60, 'train_league', 6) == 'level'


def test_reclassified_rows_use_the_band_and_the_goal(tmp_path):
    events = [(T0, 'champion', 'Became Champion', ''), (T0 + 25, 'blackout', 'Blacked out', '', "Lance's Room")]
    rematch = '0:rematch:0:'
    folder = shadow(store(tmp_path / 'adv', events=events), [
        (T0 + 10, None, 'level', 6, 0, 0, rematch, 'a', 60),
        (T0 + 20, None, 'improve', 6, 1, 0, rematch, 'a', 66),
        (T0 + 30, None, 'level', 6, 0, 0, rematch, 'a', 67),
        (T0 + 40, None, 'improve', 6, 1, 0, rematch, 'a', 67),
        (T0 + 50, None, 'badge', None, 1, 0, '', '', None),
    ])
    adv = load(folder)
    rows = reclassified(adv, Axis([], 'wall'))
    # A rematch counts gains toward the League's target, 65 and 75 after a loss there, and a repeat level never.
    assert [(r.kind, r.net) for r in rows] == [('improve', 1), ('level', 0), ('improve', 1), ('level', 0), ('badge', 1)]
    assert [r.kind for r in stored_rows(adv, Axis([], 'wall'))] == ['level', 'improve', 'level', 'improve', 'badge']


def test_labels_add_and_clear_stalls(tmp_path):
    adv = load(churning(tmp_path))
    axis = Axis([], 'wall')
    cleared = ground_truth(adv, axis, [{'adventure': 'adv', 'start': T0, 'end': T0 + 49 * 300, 'stall': False}])
    assert cleared == []
    added = ground_truth(adv, axis, [{'adventure': 'adv', 'start': T0 - 50000, 'end': T0 - 40000}])
    assert len(added) == 2 and added[0].sources == ['label']


def test_the_reload_report_the_runtime_journals_is_a_stall(tmp_path):
    from pokesim.runtime.supervision import report
    adv = load(store(tmp_path / 'adv', events=[(T0, 'stall', *report('no progress', 'Route 1'))]))
    assert [episode.sources for episode in ground_truth(adv, Axis([], 'wall'))] == [['reload report']]
    # Its two stuck spells are game seconds, which run 36 times faster than wall time on this axis.
    axis = Axis([(T0 - 100000, 0), (T0 + 100000, 2000 * HOUR)], 'statistics')
    [episode] = ground_truth(adv, axis)
    assert (episode.end_ts, episode.end_frame) == (T0, axis(T0))
    assert episode.end_frame - episode.start_frame == 2 * config.STUCK_RELOAD_SECONDS * FRAMES_PER_SECOND
    assert episode.start_ts == pytest.approx(axis.when(episode.start_frame))


def test_segments_split_on_long_gaps(tmp_path):
    events = [(T0, 'map', 'a', ''), (T0 + 600, 'map', 'b', ''), (T0 + 20000, 'map', 'c', '')]
    assert len(segments(load(store(tmp_path / 'adv', events=events)))) == 2


def test_a_worker_stopped_for_a_long_gap_goes_on_with_its_quiet_stretch_unless_the_owner_starts_a_new_game(tmp_path):
    """The live worker keeps its quiet stretch through a restart (STALL_KEY), so the replay's next run does
    too. 40 game minutes of quiet, two stopped hours, then 50 more reach the watchdog's 60 after 20. An owner's
    new game empties the kept stretch, as the restart command does."""
    gap = 7200
    before = [(T0 + i * 600, 'playtime', 'Played on', '') for i in range(1, 5)]
    after = [(T0 + 2400 + gap + i * 600, 'playtime', 'Played on', '') for i in range(6)]
    events = [(T0, 'map', 'Found Route 2', ''), *before, *after]
    # The PlayClock stands still while the worker is stopped, so the gap holds 10 played minutes.
    axis = Axis([(ts, (ts - T0 - (gap - 600 if ts > T0 + 2400 else 0)) * 60) for ts, *_ in events], 'playtime')

    def watchdog(name, rows=()):
        folder = store(tmp_path / name, events=events)
        adv = load(truth(folder, rows) if rows else folder)
        assert len(segments(adv)) == 2
        old, *_ = replay(adv, axis, [], T0, events[-1][0])
        return [(round((f.frame - f.since) / MINUTE), f.since) for f in old if f.check == 'watchdog']
    assert watchdog('kept') == [(60, 0)]
    new_game = (None, T0 + 2400 + gap / 2, 'restart', 'owner', {'action': 'new_game'})
    assert watchdog('new-game', [new_game]) == []


def test_connect_is_read_only(tmp_path):
    folder = churning(tmp_path)
    db = connect(folder / 'pokesim.sqlite')
    with pytest.raises(sqlite3.OperationalError):
        db.execute('DELETE FROM events')
    db.close()


def test_cli_writes_report_and_leaves_input_alone(tmp_path, capsys):
    folder = churning(tmp_path / 'stores')
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}
    out = tmp_path / 'out' / 'report.json'
    assert main(['run', str(tmp_path / 'stores'), '--days', '7', '--out', str(out)]) == 0
    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}
    assert before == after
    report = json.loads(out.read_text(encoding='utf-8'))
    result = report['inputs'][0]['adventures'][0]
    assert result['new']['caught'] == 1 and result['old']['missed'] == 1
    assert 'No stall bundles in this input.' in report['inputs'][0]['notes']
    assert report['ambiguities'] and report['missing_sources']
    capsys.readouterr()
    assert main(['report', str(out)]) == 0
    assert 'Bar:' in capsys.readouterr().out


def test_stored_rows_keep_their_frames_and_key_the_loop_by_dex(tmp_path):
    folder = shadow(store(tmp_path / 'adv'), [
        (T0 + 50, 5000, 'receive', 133, 0, 0),
        (T0 + 20, None, 'badge', None, 1, 0),
        (T0 + 100, 6000, 'release', 133, 0, 0),
        (T0 + 110, 7000, 'dex', 133, 1, 1),
    ])
    adv = load(folder)
    axis = [(T0, 0), (T0 + 100, 6000)]
    rows = stored_rows(adv, Axis(axis, 'statistics'))
    assert [(r.ts, r.frame, r.kind, r.net, r.key) for r in rows] == [
        (T0 + 20, 1200, 'badge', 1, ''), (T0 + 50, 5000, 'receive', 0, 'dex:133'),
        (T0 + 100, 6000, 'release', 0, 'dex:133'), (T0 + 110, 7000, 'dex', 0, '')]
    assert [r.frame for r in stored_rows(adv, Axis(axis, 'playtime'))] == [1200, 3000, 6000, 6600]


def test_the_replay_reads_stored_rows_when_the_window_has_any(tmp_path):
    stores = tmp_path / 'stores'
    shadow(churning(stores), [(T0 + i * 300, None, 'catch', 19, 0, 0) for i in range(1, 49)])
    store(stores / 'plain', events=[(T0, 'map', 'Found Route 2', '')])

    def sources(*extra):
        out = tmp_path / 'out' / f'report{len(extra)}{"".join(extra)}.json'
        assert main(['run', str(stores), '--days', '7', '--out', str(out), *extra]) == 0
        report = json.loads(out.read_text(encoding='utf-8'))
        return {result['adventure']: result['rows_source'] for result in report['inputs'][0]['adventures']}
    assert sources() == {'adv': 'stored', 'plain': 'rebuilt'}
    assert sources('--rows', 'rebuilt')['adv'] == 'rebuilt'
    assert sources('--rows', 'stored') == {'adv': 'stored', 'plain': 'stored'}
    assert sources('--rows', 'reclassified')['adv'] == 'reclassified'


def test_a_blackout_names_the_boss_the_way_the_supervisor_does():
    from pokesim.replay.progress import loss_key
    assert [loss_key(name) for name in ("Lance's Room", "Champion's Room", "Karen's Room")] == ['league'] * 3
    assert loss_key('Silver Cave Room 3') == 'red'
    assert loss_key('Pewter Gym') == 'Pewter Gym'
    assert [loss_key(name) for name in ('Route 1', '', None)] == [None] * 3


def test_cli_refuses_report_inside_input(tmp_path):
    churning(tmp_path / 'stores')
    with pytest.raises(SystemExit):
        main(['run', str(tmp_path / 'stores'), '--out', str(tmp_path / 'stores' / 'report.json')])
