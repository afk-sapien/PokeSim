"""``python -m pokesim.replay``: record a rung at a commit, compare two runs, bisect a regression.

    python -m pokesim.replay record --rung silver/badges_6 --at main --roms ROMS [--twice]
    python -m pokesim.replay diverge A B --rung silver/badges_6 --roms ROMS [--a-pyboy own]
    python -m pokesim.replay bisect --rung silver/badges_6 --good A --bad B --suspects 344,346 --roms ROMS
    python -m pokesim.replay capture BUNDLE --name seafoam-boulders [--issue N]
    python -m pokesim.replay find-stalls --rom ROM --output OUT [--checkpoint STATE] [--until-champion]
    python -m pokesim.replay stuck-scenarios run [WORD...] | show SCENARIO
    python -m pokesim.replay audit run ROM STATE FRAMES OUT_JSON | report BEFORE_DIR AFTER_DIR
    python -m pokesim.replay check-endurance --rom ROM --checkpoint STATE --output OUT [--baseline CHECKOUT]
    python -m pokesim.replay validate-progress --rom ROM --checkpoint STATE --output OUT_JSON
    python -m pokesim.replay progress run STORES_DIR --days 14 --out REPORT_JSON | report REPORT_JSON
    python -m pokesim.replay play-gen2 ROM --game crystal --output OUT [--load STATE]
    python -m pokesim.replay profile-simulation capture --source DIR ... | run --fixture DIR --output OUT
    python -m pokesim.replay soak-release --image ID --rom ROM --source DIR --output OUT [--hours H]
    python -m pokesim.replay summarize-soak OUT

Each run plays the rung as the ladder gate does, with the commit's own code and lock, and keeps
its trace. pyboy-rs is held at the running checkout's version unless ``--pyboy own`` asks for
each commit's own. Reports go beside the runs as JSON and Markdown. ``capture`` keeps a stall
bundle as a stuck scenario with its row in scenarios/index.toml. The commands from
``find-stalls`` on keep their own options, which ``--help`` after the command lists.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path

from . import capture, diverge
from .envs import CURRENT, DEFAULT_CACHE, OWN, ROOT, resolve
from .rung import GATE_FRAMES, GATE_WASTE_POINTS
from .search import BOTH, STALL, WASTE, Options, bisect, markdown, record, twice

# Commands with their own options, by module in this package. Each loads only when it runs.
TOOLS = {
    'find-stalls': ('find_stalls', 'play an isolated adventure and keep a replayable bundle for every stall'),
    'stuck-scenarios': ('stuck_scenarios', 'replay the stuck scenarios, or describe one'),
    'audit': ('audit', 'replay copied checkpoints forward and audit where the frames go'),
    'check-endurance': ('check_endurance', 'compare bounded checkpoint replays of two checkouts'),
    'validate-progress': ('validate_progress', 'replay a copied checkpoint without rewinds and report progress'),
    'progress': ('progress', 'replay journal history through the stall checks and the progress model'),
    'play-gen2': ('play_gen2', 'run an isolated Gen II policy scenario and keep failure evidence'),
    'profile-simulation': ('profile_simulation', 'profile the whole simulation loop on a private copy of an adventure'),
    'soak-release': ('soak_release', 'run bounded, isolated release endurance and fresh-campaign checks'),
    'summarize-soak': ('summarize_soak', 'summarize recorded endurance samples'),
}


def _options(args):
    data_root = args.data_root
    if data_root is None and os.environ.get('GEN2_DATA_DIR'):
        data_root = Path(os.environ['GEN2_DATA_DIR'])
    data_dir = args.data_dir or Path(os.environ.get('DATA_DIR') or ROOT / 'data')
    return Options(roms=args.roms, ladders=args.ladders or data_dir / 'ladder', data_root=data_root, data_dir=data_dir,
                   cache=args.cache, out=args.out or data_dir / 'ladder' / 'replay', frames=args.frames, pyboy=args.pyboy)


def _folder(options, rung):
    ladder, _, name = rung.partition('/')
    return Path(options.out) / f'{ladder}-{name}'


def _write(base, report, text):
    base.parent.mkdir(parents=True, exist_ok=True)
    base.with_suffix('.json').write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    base.with_suffix('.md').write_text(text, encoding='utf-8')
    print(text, end='')
    print(f'Written to {base.with_suffix(".md")}')


def cmd_record(args):
    options = _options(args)
    sha = resolve(args.at)
    runs = [record(options, args.rung, sha, n) for n in ((1, 2) if args.twice else (1,))]
    for run in runs:
        print(json.dumps(run.brief()))
    if not all(run.ok for run in runs):
        print('a run failed, see log.txt in its folder', file=sys.stderr)
        return 1
    if args.twice:
        check = twice(runs[0], runs[1])
        print(f'Same head twice: {"yes" if check["same_head"] else "no"}')
        if not check['same_head']:
            print(f'Same play twice: {"yes" if check["same"] else "no"}, {check["reason"]}')
            report = check['diverge']
            _write(_folder(options, args.rung) / f'self-{sha[:12]}', report,
                   diverge.markdown(report, f'{args.rung} at {sha[:12]} against itself'))
        if not check['same']:
            return 1
    return 0


def cmd_diverge(args):
    options = _options(args)
    a, b = resolve(args.a), resolve(args.b)
    a_pyboy = args.a_pyboy or options.pyboy
    first, second = record(options, args.rung, a, pyboy=a_pyboy), record(options, args.rung, b)
    for run in (first, second):
        if not run.ok:
            print(f'the run at {run.commit[:12]} failed, see {run.folder / "log.txt"}', file=sys.stderr)
            return 2
    report = diverge.compare(first.folder, second.folder)
    label = f'{a[:12]}' + ('' if a_pyboy == options.pyboy else f'-pyboy-{a_pyboy}')
    _write(_folder(options, args.rung) / f'diverge-{label}-{b[:12]}', report,
           diverge.markdown(report, f'{args.rung}: {label} against {b[:12]}'))
    return _same_play_code(report) if args.require_same else 0


def _same_play_code(report):
    cut = [name.upper() for name in 'ab' if report[name]['truncated'] or not report[name]['records']]
    if cut:
        print(f'the recording of {" and ".join(cut)} is cut off or empty, so it proves nothing', file=sys.stderr)
        return 2
    return 0 if report['same_records'] or report['clock_only'] else 1


def cmd_bisect(args):
    options = _options(args)
    numbers = [int(item) for item in args.suspects.replace('#', '').split(',') if item.strip()]
    kinds = [WASTE, STALL] if args.predicate == BOTH else [args.predicate]
    report = bisect(options, args.rung, args.good, args.bad, numbers, kinds, args.jobs, args.stall_key,
                    not args.no_self_check, args.waste_points)
    _write(_folder(options, args.rung) / f'bisect-{report["good"][:12]}-{report["bad"][:12]}', report,
           markdown(report))
    return 2 if report.get('stopped') else 0


def parse(argv=None):
    parser = argparse.ArgumentParser(prog='python -m pokesim.replay', description=__doc__.splitlines()[0])
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--rung', required=True, help='LADDER/RUNG, such as silver/badges_6')
    common.add_argument('--roms', type=Path, required=True, help='a folder holding the clean cartridges')
    common.add_argument('--data-dir', type=Path, help='the data folder with Gen I game data, by default DATA_DIR or data')
    common.add_argument('--ladders', type=Path, help='the ladders folder, by default ladder in the data folder')
    common.add_argument('--data-root', type=Path, help='Gen II game data, by default GEN2_DATA_DIR')
    common.add_argument('--cache', type=Path, default=DEFAULT_CACHE, help='where checkouts and environments go')
    common.add_argument('--out', type=Path, help='where runs go, by default ladder/replay in the data folder')
    common.add_argument('--frames', type=int, default=GATE_FRAMES, help='frames to play from the rung')
    common.add_argument('--pyboy', choices=(CURRENT, OWN), default=CURRENT,
                        help="pyboy-rs for every commit: this checkout's (current) or each commit's own")
    commands = parser.add_subparsers(dest='command', required=True)
    one = commands.add_parser('record', parents=[common], help='play the rung at one commit')
    one.add_argument('--at', required=True, help='a commit or ref')
    one.add_argument('--twice', action='store_true', help='play it twice and check both traces match')
    one.set_defaults(action=cmd_record)
    two = commands.add_parser('diverge', parents=[common], help='where two commits part on the rung')
    two.add_argument('a')
    two.add_argument('b')
    two.add_argument('--a-pyboy', choices=(CURRENT, OWN), help='pyboy-rs for A alone, such as its own')
    two.add_argument('--require-same', action='store_true', help='exit 1 when the two do not play the same')
    two.set_defaults(action=cmd_diverge)
    search = commands.add_parser('bisect', parents=[common], help='the first bad pull request on the rung')
    search.add_argument('--good', required=True)
    search.add_argument('--bad', required=True)
    search.add_argument('--suspects', required=True, help='pull request numbers, such as 344,346')
    search.add_argument('--jobs', type=int, default=4, help='runs at once')
    search.add_argument('--predicate', choices=(WASTE, STALL, BOTH), default=WASTE)
    search.add_argument('--stall-key', help='a run is bad when its stall reason has this text')
    search.add_argument('--waste-points', type=float, default=GATE_WASTE_POINTS,
                        help='wasted share points over the good end that make a run bad')
    search.add_argument('--no-self-check', action='store_true', help='skip recording each end twice')
    search.set_defaults(action=cmd_bisect)
    capture.arguments(commands.add_parser('capture', help='keep a stall bundle as a stuck scenario in scenarios/index.toml'))
    for name, (_, summary) in TOOLS.items():
        commands.add_parser(name, help=summary, add_help=False)  # main() runs these before parsing.
    return parser.parse_args(argv)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in TOOLS:
        module = importlib.import_module(f'{__package__}.{TOOLS[argv[0]][0]}')
        return module.main(argv[1:], prog=f'python -m pokesim.replay {argv[0]}')
    args = parse(argv)
    return args.action(args)


if __name__ == '__main__':
    raise SystemExit(main())
