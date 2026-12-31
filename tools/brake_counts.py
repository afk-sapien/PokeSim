"""How often each emergency brake fired in the live games, a day, from the worker logs they keep.

``brake_counts.py read DATA`` runs beside the app and prints {game: {brake: times a day}}. ``brake_counts.py line HISTORY``
reads that on stdin, prints one line and adds the day to HISTORY. A brake ten times over its usual number is marked."""
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median

BRAKES = {'battle still': 'A battle is not advancing', 'screen still': 'the screen has not changed for',
          'plan dropped': 'stationary objective abandoned', 'older save': ' game minutes, reloading ',
          'reload in place': 'reloaded the stalled game in place'}
TIMES_USUAL, ENOUGH, DAYS = 10, 20, 14


def lines(logs):
    """(time, line) of each dated line in the older worker log and then the newer one."""
    for path in (logs / 'worker.previous.log', logs / 'worker.log'):
        for line in path.open(errors='replace') if path.exists() else ():
            try:
                yield datetime.fromisoformat(line[:19]), line
            except ValueError:
                pass


def read(data):
    base = sqlite3.connect(f'file:{data}/app.sqlite?mode=ro', uri=True)
    counts, days = defaultdict(Counter), Counter()
    for folder, game in base.execute('select id, version from adventures'):
        counts[game].update()
        first = last = None
        for last, found in lines(Path(data, 'adventures', folder, 'logs')):
            first = first or last
            counts[game].update(brake for brake, text in BRAKES.items() if text in found)
        days[game] += (last - first).total_seconds() / 86400 if first else 0
    return {game: {brake: round(n / max(days[game], 1 / 24)) for brake, n in fired.items()} for game, fired in counts.items()}


def line(found, history):
    parts = []
    for game, fired in sorted(found.items()):
        for brake, n in sorted(fired.items()):
            usual = median([day.get(game, {}).get(brake, 0) for day in history] or [n])
            mark = f' (!! usually {usual:g})' if n >= max(ENOUGH, TIMES_USUAL * usual) else ''
            parts += [f'{game} {brake} {n}{mark}'] if n else []
    return 'brakes a day: ' + (', '.join(parts) or 'none')


if __name__ == '__main__':
    if sys.argv[1] == 'read':
        print(json.dumps(read(sys.argv[2])))
    else:
        path, today = Path(sys.argv[2]), json.load(sys.stdin)
        past = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
        print(line(today, past))
        path.write_text(json.dumps([*past, today][-DAYS:]), encoding='utf-8')
