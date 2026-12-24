"""Play fresh whole games of every cartridge before a public release, and fail when one gives up.

  uv run --locked --extra acceleration python tools/fresh_pass.py <cartridge folder> <output folder>

It plays Red, Blue, Gold, Silver and Crystal on 8 seeds each and Yellow on 4, eight games at once, with
`tools/stage_ladder.py snapshot` underneath, and takes the load gate's heavy lock first, so never wrap it in
that lock. All of it takes about 31 minutes. A Gen I game ends at its eighth badge and a Gen II game back in the
world after its first Hall of Fame. A game that stalls goes back to its last good save and plays on, as the
application does. A game gives up after six stalls or too many errors, and one that has not reached its end
after 40 game hours counts as not finished.

The pass prints the stalls per game and goal, so a rare one still shows, and exits 1 when any game gave up, did
not finish or left no report. Such a game's line says where it was: goal, map, badges, highest level, money and
the hours since its last badge. Each game's report, stall bundles and log.txt, which has that line for every
game hour, go under OUTPUT/<game>-<seed>. They hold private game data, so the output folder must stay outside the
checkout or under data/ and must be new or empty. Gold, Silver and Crystal need GEN2_DATA_DIR or --data-root.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))   # run as a script, so the tools package below resolves
from tools import stage_ladder  # noqa: E402

LADDER = ROOT / 'tools' / 'stage_ladder.py'
SEEDS = {'red': 8, 'blue': 8, 'yellow': 4, 'gold': 8, 'silver': 8, 'crystal': 8}
FIRST_SEED = 7
JOBS = 8
GAME_HOURS = 40
HELD = 'POKESIM_FRESH_PASS_HELD'
# One thread a game, since eight games already fill the machine.
THREADS = {name: '1' for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'NUMBA_NUM_THREADS')}


def cartridges(folder):
    """The clean cartridge of each game in ``folder``, whatever its file is named."""
    from pokesim.cartridges import CARTRIDGES
    files = stage_ladder._cartridges(folder)
    found = {cartridge.version: (files[cartridge.sha1], cartridge.generation) for cartridge in CARTRIDGES
             if cartridge.sha1 in files}
    lacking = [game for game in SEEDS if game not in found]
    if lacking:
        raise SystemExit(f'{folder} has no clean cartridge of {", ".join(lacking)}')
    return found


def play(args, env, rom, generation, name, seed):
    """Play one game in its own process and return its snapshot report, or why there is none."""
    folder = args.out / name
    folder.mkdir()
    command = ['nice', '-n', '10', sys.executable, str(LADDER), 'snapshot', str(rom), str(folder), '--seed', str(seed),
               '--until', 'champion_first' if generation == 2 else 'badges_8', '--game-hours', str(args.game_hours)]
    if args.data_root:
        command += ['--data-root', str(args.data_root)]
    with open(folder / 'log.txt', 'w', encoding='utf-8') as log:
        code = subprocess.run(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, check=False).returncode
    path = folder / 'snapshot-report.json'
    if not path.exists():
        return {'failed': f'exit {code} and no report, see {folder / "log.txt"}', 'stalls': []}
    return json.loads(path.read_text(encoding='utf-8'))


def problem(report):
    """Why a game does not count as finished, or None."""
    if 'failed' in report:
        return report['failed']
    place = f', at {report["where"]}' if 'where' in report else ''
    if report.get('gave_up'):
        return f'gave up after {report["game_minutes"]} game minutes: {report["gave_up"]}{place}'
    if not report['finished']:
        return f'did not reach its end in {report["game_minutes"]} game minutes{place}'
    return None


def summary(reports):
    """The lines to print for {name: report} and whether every game finished."""
    lines, stalls = [], defaultdict(list)
    for game in SEEDS:
        ours = {name: report for name, report in reports.items() if name.rpartition('-')[0] == game}
        if ours:
            done = [report['game_minutes'] for report in ours.values() if problem(report) is None]
            hours = f', {sum(done) / len(done) / 60:.1f} game hours on average' if done else ''
            errors = sum(report.get('errors', 0) for report in ours.values())
            lines.append(f'{game:<8} {len(done)} of {len(ours)} finished{hours}, {errors} errors')
        for name, report in ours.items():
            for stall in report['stalls']:
                goal = stall.get('goal')
                stalls[game, str(goal.get('key') if isinstance(goal, dict) else goal)].append(name)
    lines.append(f'{sum(map(len, stalls.values()))} stalls')
    lines += [f'  {game:<8} {goal:<28} {len(names)} in {len(set(names))} games: {", ".join(sorted(set(names)))}'
              for (game, goal), names in stalls.items()]
    problems = [f'{name}: {why}' for name, report in reports.items() if (why := problem(report))]
    return lines + problems, not problems


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('roms', type=Path, help='a folder holding the six clean cartridges')
    parser.add_argument('out', type=Path, help='a new or empty folder for the runs')
    parser.add_argument('--jobs', type=int, default=JOBS)
    parser.add_argument('--game-hours', type=float, default=GAME_HOURS)
    parser.add_argument('--data-root', type=Path, help='Gen II game data, by default GEN2_DATA_DIR')
    args = parser.parse_args(argv)
    args.roms, args.out = args.roms.resolve(), args.out.resolve()
    if not stage_ladder.private(args.out):
        raise SystemExit('The runs hold private game data. Choose a folder outside the checkout or under data/.')
    if args.out.exists() and any(args.out.iterdir()):
        raise SystemExit(f'{args.out} is not empty. A kept rung would skip its game, so choose a new folder.')
    found = cartridges(args.roms)
    if os.environ.get(HELD) != '1':
        command = ['sh', str(ROOT / 'tools' / 'load_gate.sh'), 'heavy', sys.executable, str(Path(__file__).resolve()),
                   *argv]
        return subprocess.run(command, env=dict(os.environ, **{HELD: '1'}), check=False).returncode
    args.out.mkdir(parents=True, exist_ok=True)
    # Each game sets its own Gen I variant from its cartridge.
    env = {key: value for key, value in os.environ.items()
           if key not in ('POKESIM_GEN1_VARIANT', 'RANDOMIZER', 'ROM_PATH')} | THREADS
    began = time.monotonic()
    games = [(f'{game}-{seed}', *found[game], seed) for game, count in SEEDS.items()
             for seed in range(FIRST_SEED, FIRST_SEED + count)]

    def one(game):
        name, rom, generation, seed = game
        report = play(args, env, rom, generation, name, seed)
        print(f'{name}: {problem(report) or "finished"}, {len(report["stalls"])} stalls', flush=True)
        return name, report

    with ThreadPoolExecutor(args.jobs) as pool:
        reports = dict(pool.map(one, games))
    lines, passed = summary(reports)
    print('\n'.join(lines))
    print(f'fresh pass {"passed" if passed else "failed"}: {len(reports)} games in '
          f'{(time.monotonic() - began) / 60:.0f} minutes, runs in {args.out}')
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
