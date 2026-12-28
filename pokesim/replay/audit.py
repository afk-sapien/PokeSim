"""Replay copied checkpoints forward and audit where the frames go.

    python -m pokesim.replay audit run ROM STATE FRAMES OUT_JSON [--data-root DIR] [--seed N] [--reseed-goals]
                        [--lead-in N] [--randomizer CODE] [--fair-wild-dvs [KEY]]
    python -m pokesim.replay audit report BEFORE_DIR AFTER_DIR

``run`` plays with the policy of the checkout in the working directory. Red, Blue and Yellow need
POKESIM_GEN1_VARIANT set to match the cartridge, and Gold, Silver and Crystal need ``--data-root``. The KEY
of ``--fair-wild-dvs`` is the hex seed under ``fair-wild-dvs-v1`` in an adventure's store. Use
``--reseed-goals`` to compare two code versions (rung.GoalSeeds).
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, os.getcwd())

from pokesim.replay.rung import HUNTS, TRAINING, run_one

LIMIT_POINTS = 2.0
LARGE_SHARE = 0.15
ALL_TARGETS = 'every target, the run file predates split rows'


def load(folder):
    games = defaultdict(lambda: {'frames': 0, 'goals': Counter(), 'wasted': Counter(), 'stalls': Counter(),
                                 'titles': {}, 'runs': 0, 'errors': 0, 'recoveries': 0})
    for path in sorted(Path(folder).glob('*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        name = _older if not data.get('rows') else lambda key: key
        game = games[data['game']]
        game['runs'] += 1
        game['frames'] += data['frames']
        game['errors'] += data['errors']
        game['recoveries'] += data['recoveries']
        game.setdefault('randomizers', set()).add(data.get('randomizer') or 'off')
        game['goals'].update({name(key): value for key, value in data['frames_by_goal'].items()})
        game['wasted'].update({name(key): value for key, value in data['wasted'].items()})
        for key, title in data['titles'].items():
            game['titles'].setdefault(name(key), ALL_TARGETS if name(key) != key else title)
        game['stalls'].update(name(entry['goal']) for entry in data['stand_downs'])
        game['stalls']['(reloads)'] += data.get('reloads', 0)
        for key, counts in data.get('flees', {}).items():
            game.setdefault('flees', defaultdict(Counter))[name(key)].update(counts)
    return games


def flee_lines(old, new):
    rows = sorted({key for game in (old, new) if game for key in game.get('flees', {})})
    if not rows:
        return []
    lines = ['| goal | attempts | failures | wasted before | wasted after |', '|---|---|---|---|---|']
    for key in rows:
        counts = (new or {}).get('flees', {}).get(key, Counter())
        lines.append(f'| {key} | {counts["attempts"]} | {counts["failures"]} | '
                     f'{_row(old, key)[2]:.1f} | {_row(new, key)[2]:.1f} |')
    return lines


def _older(key):
    """The row of a goal key in an older run file, which keeps all hunts or trainees together."""
    return f'{key} (all)' if key in HUNTS | TRAINING else key


def _row(game, key):
    if not game or not game['frames']:
        return 0.0, 0, 0.0
    frames = game['frames']
    return 100 * game['goals'][key] / frames, game['stalls'][key], 100 * game['wasted'][key] / frames


def report(args):
    before, after = load(args.before), load(args.after)
    flags = []
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name), after.get(name)
        keys = set()
        for game in (old, new):
            if game:
                keys |= {key for key, value in game['goals'].items() if value >= 0.01 * game['frames']}
                keys |= {key for key in game['stalls'] if game['stalls'][key]}
        print(f'\n## {name}')
        for label, game in (('before', old), ('after', new)):
            if game:
                stalls = sum(game['stalls'].values())
                wasted = 100 * sum(game['wasted'].values()) / max(game['frames'], 1)
                print(f'{label}: {game["runs"]} runs, {game["frames"]} frames, {stalls} stalls, {wasted:.1f}% wasted, '
                      f'{game["errors"]} errors, {game["recoveries"]} recoveries, '
                      f'randomizer {", ".join(sorted(game["randomizers"]))}')
        print('| goal | share before | share after | stalls before | stalls after | wasted before | wasted after |')
        print('|---|---|---|---|---|---|---|')
        rank = new or old
        for key in sorted(keys, key=lambda k: -rank['goals'][k]):
            share0, stalls0, waste0 = _row(old, key)
            share1, stalls1, waste1 = _row(new, key)
            title = (new or old)['titles'].get(key) or (old or new)['titles'].get(key) or ''
            print(f'| {key} {title} | {share0:.1f} | {share1:.1f} | {stalls0} | {stalls1} | {waste0:.1f} | {waste1:.1f} |')
            if share1 - share0 > LIMIT_POINTS or waste1 - waste0 > LIMIT_POINTS:
                flags.append(f'{name} {key}: share {share0:.1f} to {share1:.1f}, wasted {waste0:.1f} to {waste1:.1f}')
            if share1 > 100 * LARGE_SHARE:
                flags.append(f'{name} {key}: {share1:.1f}% of frames ({title})')
        lines = flee_lines(old, new)
        if lines:
            print('\n### Battle stance runs')
            print('\n'.join(lines))
    print('\n## Flags')
    for line in flags or ['none']:
        print('-', line)


def main(argv=None, prog=None):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__.split('\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    one = commands.add_parser('run')
    one.add_argument('rom')
    one.add_argument('state')
    one.add_argument('frames', type=int)
    one.add_argument('out')
    one.add_argument('--data-root')
    one.add_argument('--seed', type=int, default=7)
    one.add_argument('--reseed-goals', action='store_true',
                     help='seed the game random numbers at each goal start, for comparing code versions')
    one.add_argument('--lead-in', type=int, default=0, help='frames to idle before the policy starts')
    one.add_argument('--randomizer', default='', help='share code of a randomized run, such as PSR1-RED-WS-12345')
    one.add_argument('--fair-wild-dvs', nargs='?', const=True, type=bytes.fromhex, metavar='KEY',
                     help='play Fair wild DVs, keyed by the seed or by an adventure\'s hex key')
    both = commands.add_parser('report')
    both.add_argument('before')
    both.add_argument('after')
    args = parser.parse_args(argv)
    run_one(args) if args.command == 'run' else report(args)


if __name__ == '__main__':
    main()
