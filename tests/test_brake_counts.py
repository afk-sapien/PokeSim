"""The night's line that says how often each emergency brake fired in the live games."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).parents[1] / 'tools' / 'brake_counts.py'


def run(*args, stdin=''):
    return subprocess.run([sys.executable, TOOL, *map(str, args)], input=stdin, capture_output=True, text=True, check=True).stdout


def test_the_logs_give_each_games_brakes_a_day(tmp_path):
    base = sqlite3.connect(tmp_path / 'app.sqlite')
    base.execute('create table adventures (id text, version text)')
    base.executemany('insert into adventures values (?, ?)', [('one', 'red'), ('two', 'gold'), ('three', 'blue')])
    base.commit()
    for name in ('one', 'two'):
        (tmp_path / 'adventures' / name / 'logs').mkdir(parents=True)
    still = 'WARNING pokesim.policies.still: A battle is not advancing: the input repeated'
    # Half a day of Red over both of its logs.
    (tmp_path / 'adventures/one/logs/worker.previous.log').write_text(f'2026-12-30 00:00:00,1 {still}\nTraceback\n', encoding='utf-8')
    (tmp_path / 'adventures/one/logs/worker.log').write_text(
        f'2026-12-30 06:00:00,1 {still}\n2026-12-30 12:00:00,1 INFO played on\n', encoding='utf-8')
    (tmp_path / 'adventures/two/logs/worker.log').write_text('2026-12-30 00:00:00,1 INFO played on\n', encoding='utf-8')
    assert json.loads(run('read', tmp_path)) == {'red': {'battle still': 4}, 'gold': {}, 'blue': {}}


def test_a_brake_ten_times_over_its_usual_number_is_marked(tmp_path):
    history = tmp_path / 'brakes.json'
    for n in (3, 2, 4):
        assert run('line', history, stdin=json.dumps({'red': {'battle still': n}})) == f'brakes a day: red battle still {n}\n'
    assert run('line', history, stdin=json.dumps({'red': {'battle still': 290, 'older save': 1}})) == (
        'brakes a day: red battle still 290 (!! usually 3), red older save 1\n')
    # One that never fired before counts from 20 on.
    assert '!! usually 0' in run('line', history, stdin=json.dumps({'gold': {'screen still': 20}}))
    assert run('line', history, stdin='{}') == 'brakes a day: none\n'
    assert len(json.loads(history.read_text(encoding='utf-8'))) == 6
