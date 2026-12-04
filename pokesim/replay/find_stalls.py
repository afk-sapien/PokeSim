"""Play an isolated adventure at full speed and keep a replayable bundle for every stall.

Starts from a fresh cartridge or a copied checkpoint, never from live data. A stall is a
stretch of game time with no achievement. Each one leaves stall-NN/ in the output folder:
the moment it was noticed, the rolling checkpoint from before it began, a screenshot and
a report. Both checkpoints replay with python -m pokesim.replay validate-progress. Outputs
contain private game data and must remain outside the checkout.
"""
import argparse
from collections import Counter, deque
from pokecore.emulator_state import runtime_provenance
import io
import json
from pathlib import Path
import time

from pokesim.runtime.achievement import durable
from pokesim.runtime.capture import keep_run
from pokesim.runtime.supervision import CANNOT_END, Supervisor
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE, GEN1_HELD_RISE, PROGRESS_EVENTS, StallWatch, held

LEAGUE_ROOMS = ('LORELEIS_ROOM', 'BRUNOS_ROOM', 'AGATHAS_ROOM', 'LANCES_ROOM', 'CHAMPIONS_ROOM', 'HALL_OF_FAME')


def clock(frames):
    return f'{frames // (60 * MINUTE)}:{frames // MINUTE % 60:02d}'


def recovered(stall, ended_by, frame):
    """Close ``stall`` as ended at ``frame`` by ``ended_by``."""
    stall['ended_after_minutes'] = (frame - stall['noticed_frame']) // MINUTE
    stall['ended_by'] = ended_by
    print(f'  recovered after {stall["ended_after_minutes"]} more minutes: {ended_by}', flush=True)


def main(argv=None, prog=None):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--rom', type=Path, required=True)
    parser.add_argument('--checkpoint', type=Path, help='copied checkpoint to continue, fresh cartridge if omitted')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--hours', type=float, default=60, help='game hours to play')
    parser.add_argument('--stall-minutes', type=int, default=90, help='game minutes without an achievement')
    parser.add_argument('--give-up-minutes', type=int, default=360,
                        help='stop after this many game minutes in one stall, 0 to keep playing')
    parser.add_argument('--until-champion', action='store_true', help='stop at the first Hall of Fame entry')
    parser.add_argument('--seed', type=int, default=7, help='vary the choices, including from a checkpoint')
    parser.add_argument('--fair-wild-dvs', nargs='?', const=True, type=bytes.fromhex, metavar='KEY',
                        help='play Fair wild DVs, keyed by the seed or by an adventure\'s hex key')
    parser.add_argument('--adventure', type=Path, metavar='JSON',
                        help="an adventure.json or fixture.json whose settings the run plays, so a patched "
                             "cartridge's checkpoint plays on that cartridge")
    args = parser.parse_args(argv)
    if args.hours <= 0 or args.stall_minutes <= 0 or args.give_up_minutes < 0:
        parser.error('--hours and --stall-minutes must be positive')
    if args.adventure:
        from pokesim.randomized import use_adventure
        try:
            use_adventure(args.adventure, args.rom)
        except ValueError as error:
            parser.error(str(error))
    root = Path(__file__).resolve().parents[2]
    if args.output.resolve().is_relative_to(root) and not args.output.resolve().is_relative_to(root / 'data'):
        parser.error('Outputs contain private game data. Choose a folder outside the checkout.')
    # These modules read the game data as they load, so --help works on a machine without game data.
    from pokesim.emulator import boss_attempt
    from pokesim.runtime.headless import HeadlessRun
    from pokesim.policies.progression import milestones
    from pokesim.ram import read_snapshot
    from pokesim.screen import Screen
    from pokesim.strategy_data import MAPS
    league = {MAPS[name] for name in LEAGUE_ROOMS}
    args.output.mkdir(parents=True, exist_ok=True)
    rolling = args.output / 'rolling'
    rolling.mkdir(exist_ok=True)

    # Hunting explores, so the seed must vary the choices a checkpoint would otherwise repeat.
    run = HeadlessRun(args.rom, args.checkpoint, args.seed, reseed=True, fair_wild_dvs=args.fair_wild_dvs)
    start = run.frame
    # The quiet window, which a boss loss starts again as the application's does.
    window = StallWatch()
    window.progress(start, 0)
    budget = int(args.hours * 60 * MINUTE)
    recent = deque(maxlen=8)                      # rolling checkpoints, oldest first
    next_roll = next_report = run.frame
    stalls, timeline, modes = [], [], Counter()
    # The stall under way, and what ended it inside a boss attempt, which stands only once the attempt is won.
    open_stall = pending = None
    escapes, league_entry = 0, args.output / 'league-entry.state'
    previous, outcome = None, 'budget reached'
    # The best so far, kept across a League restart as the application keeps it.
    supervisor = Supervisor()
    wall = time.monotonic()

    def report(snapshot):
        details = run.policy.details()
        return {'frame': run.frame, 'game_clock': clock(run.frame - start), 'map': snapshot.map_name,
                'position': [snapshot.x, snapshot.y], 'badges': bin(snapshot.badges).count('1'),
                'money': snapshot.money, 'owned': len(snapshot.owned),
                'party': [[mon.name, mon.level, mon.hp] for mon in snapshot.party],
                'objective': details.get('objective'), 'action': details.get('action'),
                'reason': details.get('reason'), 'recoveries': run.policy.recoveries,
                'recent_failures': details.get('history', [])[-5:], 'screen': Screen(run.pb.memory).text}

    try:
        while run.frame - start < budget:
            # The read journals as the application's observe step does, and leaves its entries in run.events.
            snapshot = run.read()
            events = run.events
            if (previous is not None and snapshot.valid and snapshot.map == MAPS['LORELEIS_ROOM']
                    and previous.map not in league and not snapshot.in_battle):
                run.save(league_entry)          # the application keeps the same save to restart a lost attempt
            if snapshot.valid:
                boss, blackout = boss_attempt(run.policy, previous, snapshot)
                attempt = supervisor.held is not None
                supervisor.watch_boss(boss, blackout, window, frame=run.frame, now=0)
                if attempt and supervisor.held is None:
                    # The attempt ended. A won one keeps the stall's end, and a lost one gives it back.
                    if pending and not blackout:
                        recovered(open_stall, *pending)
                        open_stall = None
                    pending = None
            # Progress as the application counts it: any achievement (runtime/achievement.py).
            reasons = (supervisor.progressed(snapshot, len(run.memory.seen_maps), run.memory.championships,
                                             held(snapshot) if GEN1_HELD_RISE else None)
                       if snapshot.valid and snapshot.started else [])
            previous = snapshot
            gained = [event for event in events if event.type in PROGRESS_EVENTS]
            if reasons:
                window.progress(run.frame, 0, durable=bool(durable(reasons)))
                escapes = 0
                if open_stall and not pending:
                    ended_by = gained[0].title if gained else f'More {reasons[0]}'
                    if supervisor.held is None:
                        recovered(open_stall, ended_by, run.frame)
                        open_stall = None
                    else:
                        pending = ended_by, run.frame
            for event in gained:
                if event.type in ('badge', 'champion', 'item', 'trainer'):
                    timeline.append({'game_clock': clock(run.frame - start), 'type': event.type, 'title': event.title})
                    print(f'{clock(run.frame - start)} {event.title}', flush=True)
            if args.until_champion and snapshot.started and milestones(snapshot)['champion']:
                outcome = 'champion'
                break
            quiet = run.frame - window.frame
            why = window.quiet_reason(run.frame, args.stall_minutes * MINUTE)
            if snapshot.started and snapshot.valid and not open_stall and why:
                before = next((path for frame, path, _ in recent if frame <= window.frame), recent[0][1] if recent else None)
                # A checkpoint inside a battle that cannot end is no way out of it.
                calm = next((path for _, path, fighting in reversed(recent) if not fighting), None)
                png = io.BytesIO()
                run.pb.screen.image.save(png, format='PNG')
                open_stall = {'kind': 'quiet', 'noticed_frame': run.frame, 'quiet_minutes': quiet // MINUTE,
                              'stall_reason': why, **report(snapshot)}
                folder = keep_run(run, args.output / f'stall-{len(stalls) + 1:02d}', open_stall, before=before,
                                  png=png.getvalue())
                open_stall = {'folder': folder.name, **open_stall, 'has_before': bool(before)}
                stalls.append(open_stall)
                objective = (open_stall['objective'] or {}).get('title')
                print(f'{clock(run.frame - start)} STALL {folder.name}: {quiet // MINUTE} quiet minutes on '
                      f'{snapshot.map_name}, objective "{objective}", money {snapshot.money}', flush=True)
                if snapshot.in_battle and (calm or before):
                    # Some original-game battles cannot end, such as a frozen last partner against a
                    # foe that only uses Agility. The application reloads a save from before the battle,
                    # and restarts the League attempt if that did not help.
                    escapes += 1
                    restart = escapes >= 2 and snapshot.map in league and league_entry.exists()
                    run.reload(league_entry if restart else calm or folder / 'before.state', CANNOT_END)
                    open_stall['escape'] = 'restarted the League attempt' if restart else 'reloaded a checkpoint from before the battle'
                    kept = json.loads((folder / 'report.json').read_text(encoding='utf-8'))
                    kept['escape'] = open_stall['escape']
                    (folder / 'report.json').write_text(json.dumps(kept, indent=2), encoding='utf-8')
                    print(f'  battle could not end, {open_stall["escape"]}', flush=True)
                    # Watch again from here, so a second dead end is noticed instead of waited out. The
                    # reload loses a boss attempt under way, as in the application.
                    supervisor.lost(window, frame=run.frame, now=0)
                    supervisor.achievements.restored()
                    window.progress(run.frame, 0)
                    previous, open_stall = None, None
                    recent.clear()
            if open_stall and not pending and args.give_up_minutes and run.frame - open_stall['noticed_frame'] >= args.give_up_minutes * MINUTE:
                outcome = f'gave up in {open_stall["folder"]}'
                break
            # Prefer a moment outside battle, but never go a whole hour without a checkpoint.
            if (run.frame >= next_roll and snapshot.started and snapshot.valid
                    and (not snapshot.in_battle or run.frame >= next_roll + 30 * MINUTE)):
                path = rolling / f'{run.frame:010d}.state'
                run.save(path)
                if len(recent) == recent.maxlen:
                    for suffix in ('.state', '.json'):
                        recent[0][1].with_suffix(suffix).unlink(missing_ok=True)
                recent.append((run.frame, path, bool(snapshot.in_battle)))
                next_roll = run.frame + 30 * MINUTE
            if run.frame >= next_report:
                print(f'{clock(run.frame - start)} {snapshot.map_name} badges {bin(snapshot.badges).count("1")} '
                      f'owned {len(snapshot.owned)} money {snapshot.money} · {run.policy.goal.title}', flush=True)
                next_report = run.frame + 120 * MINUTE
            before_step = run.frame
            run.step(snapshot)
            modes[run.policy.mode] += run.frame - before_step
        final = read_snapshot(run.pb.memory, run.frame)
        run.save(args.output / 'final.state')
        summary = {'outcome': outcome, 'edition': run.policy.collection.version, 'seed': args.seed,
                   'started_from': str(args.checkpoint) if args.checkpoint else 'fresh cartridge',
                   'game_hours': round((run.frame - start) / (60 * MINUTE), 2),
                   'wall_minutes': round((time.monotonic() - wall) / 60, 1),
                   'stall_minutes': args.stall_minutes, 'stalls': stalls, 'timeline': timeline,
                   'mode_frames': dict(modes.most_common(12)), 'final': report(final),
                   'emulator': runtime_provenance()}
        (args.output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
        print(json.dumps({'outcome': outcome, 'game_hours': summary['game_hours'], 'wall_minutes': summary['wall_minutes'],
                          'stalls': [(row['folder'], row['map'], (row['objective'] or {}).get('title'),
                                      row.get('ended_after_minutes')) for row in stalls],
                          'badges': summary['final']['badges'], 'owned': summary['final']['owned']}))
    finally:
        run.stop()
    return 1 if stalls else 0


if __name__ == '__main__':
    raise SystemExit(main())
