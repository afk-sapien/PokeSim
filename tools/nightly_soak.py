"""The nightly postgame soak (docs/design/nightly-soak.md).

    python tools/nightly_soak.py run --fixtures DIR --results DIR [--day DAY] [--copies DIR] [--gate DIR]

plays every folder with a fixture.json under --fixtures at once, one child process each, from a fresh copy
of its adventure at seed 12345, for the game hours its game's measured rate fills in 90 minutes. It takes
the load gate's heavy lock and five test slots itself, and while any heavy run waits it pauses every child
and lets go of them. It writes <day>-soak.json to --results, and for each class a child tripped, the
newest autosave before the trip to <day>-soak/<fixture>/. Progress goes to stderr. The one line on stdout
is what the night's verdict line gains, empty for a clean soak. It exits 1 when a child failed or the
soak broke, and 0 when it is clean or short.

    python tools/nightly_soak.py child --fixture DIR --work DIR --report FILE --keep DIR --frames N

is one child. SIGUSR1 pauses its run, SIGUSR2 resumes it and SIGTERM stops it.
"""
import argparse
from contextlib import closing
from datetime import date, datetime
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
GAME_HOUR = 216_000        # frames, at 60 a second
SEED = 12345
# Game hours per real hour of each game's slowest fixture with all ten playing at once, the slower of the
# whole nights of 2026-12-18 and 2026-12-19 on the test machine (docs/design/nightly-soak.md, section 4).
RATES = {'red': 90.7, 'blue': 95.0, 'yellow': 92.7, 'gold': 70.1, 'silver': 73.1, 'crystal': 75.0}
FILL_MINUTES = 90          # what each child's budget fills at its game's rate
WALL_SECONDS = 2 * 3600    # from the first take of the lock, paused time included
FIRST_TAKE_SECONDS = 3600  # the longest the soak waits for the lock before it starts
FREE_SECONDS = 60          # how long the heavy lock stays free before the soak takes it back
TICK_SECONDS = 2
GRACE_SECONDS = 120        # for a stopped child to write its report
MEMORY_FLOOR_MB = 2048
START_MEMORY_MB = 4096     # the floor plus the 2,010 MB the six children and their copies took, as measured
COPIES_FLOOR_MB = 5734     # twice the 2,867 MB a full night's six copies peaked at, as measured
LOCKS = ('heavy', 'slot1', 'slot2', 'slot3', 'slot4', 'slot5')
MB = 2 ** 20


def log(message):
    print(f'soak: {message}', file=sys.stderr, flush=True)


def stamp():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def write(path, record):
    path = Path(path)
    part = path.with_name(path.name + '.part')
    part.write_text(json.dumps(record, indent=2, default=str) + '\n', encoding='utf-8')
    os.replace(part, path)


def budget_hours(game):
    """The game hours a child of ``game`` plays, what its measured rate fills in FILL_MINUTES. A game with
    no measured rate takes the slowest."""
    return int(RATES.get(game, min(RATES.values())) * FILL_MINUTES / 60)


def game_of(fixture):
    from pokesim.cartridges import identify
    rom = fixture / 'rom.gb'
    cartridge = identify(rom.read_bytes()) if rom.is_file() else None
    return cartridge.version if cartridge is not None else None


def available_mb():
    for line in Path('/proc/meminfo').read_text(encoding='utf-8').splitlines():
        if line.startswith('MemAvailable:'):
            return int(line.split()[1]) // 1024
    raise RuntimeError('no MemAvailable in /proc/meminfo')


def lockers(path, exclude=None):
    """The pids holding and the pids waiting on the flock of ``path``, from /proc/locks."""
    try:
        status = os.stat(path)
    except FileNotFoundError:
        return set(), set()
    token = f'{os.major(status.st_dev):02x}:{os.minor(status.st_dev):02x}:{status.st_ino}'
    holders, waiters = set(), set()
    for line in Path('/proc/locks').read_text(encoding='utf-8').splitlines():
        fields = line.split()
        if token in fields:
            pid = int(fields[fields.index(token) - 1])
            if pid != exclude:
                (waiters if '->' in fields else holders).add(pid)
    return holders, waiters


class Gate:
    """The load gate's heavy lock and five test slots (tools/load_gate.sh), taken in its order. It never
    blocks on a lock, so it never shows as a waiter and a heavy run that waits always goes first."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.held = []

    def take(self):
        """Takes the next free locks in order, and returns True once it holds all six."""
        import fcntl  # Linux only, as the soak is, so the tests of its pure parts import it anywhere
        self.directory.mkdir(parents=True, exist_ok=True)
        while len(self.held) < len(LOCKS):
            handle = open(self.directory / LOCKS[len(self.held)], 'a', encoding='utf-8')
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.close()
                return False
            self.held.append(handle)
        return True

    def release(self):
        while self.held:
            self.held.pop().close()

    def others(self):
        """The other processes holding and waiting on the heavy lock."""
        return lockers(self.directory / 'heavy', exclude=os.getpid())


class Night:
    """One soak: its children, the lock, the floors and what they measured."""

    def __init__(self, fixtures, copies, keep, gate, child, stopping):
        self.fixtures, self.copies, self.keep, self.gate = fixtures, copies, keep, gate
        self.child, self.stopping = child, stopping
        self.budgets = {fixture.name: budget_hours(game_of(fixture)) for fixture in fixtures}
        self.processes, self.yields = {}, []
        self.broken, self.short, self.taken = None, False, None
        self.lowest_mb, self.peak_load, self.peak_copies_mb = available_mb(), 0.0, 0
        self.copies_free = shutil.disk_usage(copies).free

    def sample(self):
        now = available_mb()
        self.lowest_mb = min(self.lowest_mb, now)
        self.peak_load = max(self.peak_load, os.getloadavg()[0])
        used = (self.copies_free - shutil.disk_usage(self.copies).free) // MB
        self.peak_copies_mb = max(self.peak_copies_mb, used)
        return now

    def start(self):
        for fixture in self.fixtures:
            work = self.copies / fixture.name
            work.mkdir()
            command = [*self.child, '--fixture', str(fixture), '--work', str(work),
                       '--report', str(work / 'report.json'), '--keep', str(self.keep / fixture.name),
                       '--frames', str(self.budgets[fixture.name] * GAME_HOUR)]
            with open(work / 'child.log', 'wb') as output:
                self.processes[fixture.name] = subprocess.Popen(
                    command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
        log(f'playing {", ".join(f"{name} {hours} game hours" for name, hours in self.budgets.items())}')

    def alive(self):
        return [process for process in self.processes.values() if process.poll() is None]

    def tell(self, number):
        for process in self.alive():
            process.send_signal(number)

    def stop(self):
        self.tell(signal.SIGTERM)
        deadline = time.monotonic() + GRACE_SECONDS
        for process in self.processes.values():
            try:
                process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def kill(self):
        for process in self.alive():
            process.kill()
        for process in self.processes.values():
            process.wait()

    def play(self):
        first = time.monotonic() + FIRST_TAKE_SECONDS
        while not self.gate.take():
            if self.stopping:
                self.broken = 'stopped from outside'
                return
            if time.monotonic() > first:
                self.broken = f'the heavy lock stayed busy for {FIRST_TAKE_SECONDS / 60:g} minutes'
                self.gate.release()
                return
            time.sleep(TICK_SECONDS)
        self.taken = time.monotonic()
        log('took the heavy lock and the five slots')
        self.start()
        playing, free_since, paused_at = True, None, None
        while self.alive():
            time.sleep(TICK_SECONDS)
            memory, now = self.sample(), time.monotonic()
            if self.stopping:
                self.broken = 'stopped from outside'
                self.stop()
            elif memory < MEMORY_FLOOR_MB:
                self.broken = f'available memory fell to {memory} MB'
                self.kill()
            elif now - self.taken > WALL_SECONDS:
                self.short = True
                log('wall limit, stopping the children')
                self.stop()
            if self.broken or self.short:
                break
            holders, waiters = self.gate.others()
            if playing and waiters:
                self.tell(signal.SIGUSR1)
                self.gate.release()
                playing, free_since, paused_at = False, None, now
                self.yields.append({'start': stamp()})
                log('a heavy run waits, so the children pause and the soak lets go of the lock')
            elif not playing:
                if waiters or (holders and not self.gate.held):
                    # A heavy run holds or wants the lock, or came while the soak took the slots back.
                    self.gate.release()
                    free_since = None
                elif self.gate.held or (free_since is not None and now - free_since >= FREE_SECONDS):
                    if self.gate.take():
                        self.tell(signal.SIGUSR2)
                        playing = True
                        self.yields[-1].update(end=stamp(), seconds=round(now - paused_at, 1))
                        log('took the lock back, the children resume')
                    elif not self.gate.held:
                        free_since = None
                elif free_since is None:
                    free_since = now
        if not playing and paused_at is not None and 'end' not in self.yields[-1]:
            self.yields[-1].update(end=stamp(), seconds=round(time.monotonic() - paused_at, 1))
        self.gate.release()

    def reports(self):
        children = {}
        for name, process in self.processes.items():
            path = self.copies / name / 'report.json'
            try:
                report = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                report = {'fixture': name, 'finished': False}
            report['exit_code'] = process.returncode
            report['budget_hours'] = self.budgets[name]
            if report['exit_code'] != 0 or report.get('fatal_error') or report.get('load_error'):
                lines = (self.copies / name / 'child.log').read_text(encoding='utf-8', errors='replace').splitlines()
                report['log_tail'] = lines[-20:]
            children[name] = report
        return children


def verdict(children, broken, short):
    """What the night's verdict line gains, and whether the soak fails the night. What a child reports
    and fails nothing (invariants.Invariants.reported), such as an adventure found finished, is named
    after the rest."""
    parts, failed, noted = [], bool(broken), []
    for name in sorted(children):
        report = children[name]
        parts += [f'SOAK {kind} {name}' for kind in sorted(report.get('trips', {}))]
        noted += [f'SOAK report {metric} {name} {value} {key}'
                  for metric, (value, key) in sorted((report.get('reported') or {}).items())]
        if report.get('fatal_error'):
            parts.append(f'SOAK fatal_error {name}')
        elif not broken and not report.get('load_error') and (
                not report.get('finished') or report.get('exit_code') != 0
                or (report.get('stopped') != 'parent' and report.get('executed_frames', 0) < report.get('frames', 0))):
            parts.append(f'SOAK died {name}')
    failed = failed or bool(parts)
    if broken:
        parts.append(f'SOAK BROKE {broken}')
    elif short:
        played = sum(report.get('game_hours', 0) for report in children.values())
        budget = sum(report.get('budget_hours', 0) for report in children.values())
        parts.append(f'SOAK SHORT {played:.1f} of {budget} game hours')
    return ''.join(f' | {part}' for part in parts + noted), failed


def default_copies():
    """The RAM disk where there is one, since the root disk of the test machine is nearly full."""
    shm = Path('/dev/shm')
    return shm if shm.is_dir() and os.access(shm, os.W_OK) else Path(tempfile.gettempdir())


def run(args, child=None, stopping=()):
    from pokesim.build_info import source_info
    child = child or [sys.executable, str(Path(__file__).resolve()), 'child']
    day = args.day or date.today().isoformat()
    results = Path(args.results)
    results.mkdir(parents=True, exist_ok=True)
    record = {'day': day, 'commit': source_info(ROOT), 'started': stamp()}
    started = time.monotonic()
    fixtures = sorted(path.parent for path in Path(args.fixtures).glob('*/fixture.json'))
    copies_root = Path(args.copies) if args.copies else default_copies()
    free = shutil.disk_usage(copies_root).free // MB
    children, night = {}, None
    if not fixtures:
        broken = 'no fixture'
    elif free < COPIES_FLOOR_MB:
        broken = f'{free} MB free for the copies, under {COPIES_FLOOR_MB}'
    elif (memory := available_mb()) < START_MEMORY_MB:
        broken = f'available memory is {memory} MB, under {START_MEMORY_MB}'
    else:
        copies = Path(tempfile.mkdtemp(prefix='pokesim-soak-', dir=copies_root))
        try:
            night = Night(fixtures, copies, results / f'{day}-soak', Gate(args.gate), child, stopping)
            night.play()
            children = night.reports()
        finally:
            shutil.rmtree(copies, ignore_errors=True)
        broken = night.broken or next(
            (f'{name} does not load' for name, report in children.items() if report.get('load_error')), None)
    suffix, failed = verdict(children, broken, night is not None and night.short)
    record.update(ended=stamp(), seconds=round(time.monotonic() - started, 1), broken=broken,
                  short=night is not None and night.short, verdict=suffix, children=children)
    if night is not None:
        record.update(wall_seconds=round(time.monotonic() - night.taken, 1) if night.taken else None,
                      paused_seconds=round(sum(entry.get('seconds', 0) for entry in night.yields), 1),
                      yields=night.yields, lowest_available_mb=night.lowest_mb,
                      peak_load=round(night.peak_load, 2), peak_copies_mb=night.peak_copies_mb,
                      budget_hours=night.budgets)
    write(results / f'{day}-soak.json', record)
    log(f'done{suffix or ", clean"}')
    print(suffix)
    return 1 if failed else 0


# ---------------- one child ----------------
def last_row(database):
    """The highest stall_truth id in ``database``, 0 when it has none."""
    from pokesim import state
    if not database.exists():
        return 0
    with closing(state.connect(database, read_only=True)) as db:
        try:
            return db.execute('SELECT COALESCE(MAX(id), 0) FROM stall_truth').fetchone()[0]
        except sqlite3.OperationalError:
            return 0


def new_rows(database, after):
    """The stall_truth rows past id ``after`` in ``database``, counted by kind."""
    from pokesim import state
    if not database.exists():
        return {}
    with closing(state.connect(database, read_only=True, timeout=30)) as db:
        try:
            return dict(db.execute('SELECT kind, COUNT(*) FROM stall_truth WHERE id > ? GROUP BY kind ORDER BY kind',
                                   (after,)).fetchall())
        except sqlite3.OperationalError:
            return {}


def keep(states, frame, target):
    """Copies the newest autosave in ``states`` played at or before PlayClock ``frame``, with its metadata,
    to ``target``, and returns its name. None when there is no such autosave."""
    best = None
    for state in states.glob('auto-*.state'):
        try:
            played = json.loads(state.with_suffix('.json').read_text(encoding='utf-8'))['play_clock']['frames']
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if played <= frame and (best is None or played > best[0]):
            best = played, state
    if best is None:
        return None
    target.mkdir(parents=True, exist_ok=True)
    try:
        for path in (best[1], best[1].with_suffix('.json')):
            shutil.copy2(path, target / path.name)
    except OSError:
        return None
    return best[1].name


def prepare(fixture, work):
    """A fresh copy of the fixture's adventure in ``work`` and the settings that play it."""
    from pokesim.cartridges import identify
    from pokesim.runtime import SimulationSettings
    meta = json.loads((fixture / 'fixture.json').read_text(encoding='utf-8'))
    data = work / 'adventure'
    shutil.copytree(fixture / 'adventure', data)
    cartridge = identify((fixture / 'rom.gb').read_bytes())
    game_data = fixture / 'game-data'
    if cartridge is not None and cartridge.generation == 2:
        # The deep Gen II fixtures' own Gen II data fails verification on today's tree, so a Gen II child
        # plays with the suite's (docs/design/nightly-soak.md, fact 13).
        source = os.environ.get('GEN2_DATA_DIR')
        if not source:
            raise RuntimeError('a Gen II fixture needs GEN2_DATA_DIR')
        game_data = work / 'game-data'
        shutil.copytree(fixture / 'game-data', game_data)
        shutil.rmtree(game_data / 'gen2', ignore_errors=True)
        shutil.copytree(Path(source) / 'gen2', game_data / 'gen2')
    settings = SimulationSettings.from_dict({
        **meta['settings'], 'rom_path': str(fixture / 'rom.gb'), 'data_dir': str(data),
        'game_data_dir': str(game_data), 'speed': 0, 'ntfy_url': '', 'ntfy_token': '', 'seed': SEED})
    return settings, data, cartridge


def child(args):
    fixture, work = args.fixture.resolve(), args.work.resolve()
    report = {'fixture': fixture.name, 'frames': args.frames, 'finished': False, 'trips': {}, 'signals': []}
    pending = []
    for number, name in ((signal.SIGUSR1, 'pause'), (signal.SIGUSR2, 'resume'), (signal.SIGTERM, 'stop')):
        # Each signal keeps when it came, so a pause that comes while the child still loads counts in full.
        signal.signal(number, lambda *_, name=name: pending.append((name, time.monotonic())))
    started = time.monotonic()
    try:
        from pokesim.runtime import SimulationRuntime
        settings, data, cartridge = prepare(fixture, work)
        first = last_row(data / 'pokesim.sqlite')
        runtime = SimulationRuntime(settings)
        runtime.start()
    except Exception as error:
        report['load_error'] = f'{type(error).__name__}: {error}'
        write(args.report, report)
        return 1
    emu = runtime.emulator
    report.update(game=cartridge.version if cartridge else None, start_frame=emu.frame,
                  start_play_frame=emu.play_clock.frames)
    log(f'{fixture.name} playing {args.frames} frames from PlayClock frame {emu.play_clock.frames}')
    paused, paused_at = 0.0, None

    def measure():
        import resource
        report.update(end_frame=emu.frame, end_play_frame=emu.play_clock.frames,
                      executed_frames=emu.executed_frames, game_hours=round(emu.executed_frames / GAME_HOUR, 2),
                      wall_seconds=round(time.monotonic() - started, 1), paused_seconds=round(paused, 1),
                      fatal_error=str(emu.fatal_error) if emu.fatal_error else None,
                      invariants=emu.invariants.report(), reported=emu.invariants.reported(),
                      stall_truth=new_rows(data / 'pokesim.sqlite', first),
                      # Gen I party reads caught mid-write since the core last booted (pokesim.ram._read_party).
                      torn_party_reads=getattr(emu.pb.memory, 'torn_party_reads', 0),
                      peak_rss_mb=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)

    while emu.thread.is_alive():
        while pending:
            name, at = pending.pop(0)
            report['signals'].append(name)
            if name == 'stop' and not emu.stopping:
                report['stopped'] = 'parent'
                emu.stopping = True
                emu.commands.put(('stop', None))
            elif name == 'pause' and paused_at is None:
                emu.commands.put(('pause', None))
                paused_at = at
            elif name == 'resume' and paused_at is not None:
                emu.commands.put(('resume', None))
                paused += at - paused_at
                paused_at = None
        if emu.executed_frames >= args.frames and not emu.stopping:
            report['stopped'] = 'budget'
            emu.stopping = True
            # The Gen II loop ends only on a stop command, as profile-simulation's budget knows.
            emu.commands.put(('stop', None))
        when = emu.invariants.when.copy()
        for kind in sorted(set(when) - set(report['trips'])):
            report['trips'][kind] = {'frame': when[kind], 'message': emu.invariants.tripped.get(kind),
                                     'kept': keep(data / 'states', when[kind], args.keep)}
            log(f'{fixture.name} tripped {kind} at PlayClock frame {when[kind]}')
            measure()
            write(args.report, report)
        emu.thread.join(timeout=1)
    if paused_at is not None:
        paused += time.monotonic() - paused_at
    measure()
    runtime.close()
    report['finished'] = True
    write(args.report, report)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    night = commands.add_parser('run')
    night.add_argument('--fixtures', type=Path, required=True)
    night.add_argument('--results', type=Path, required=True)
    night.add_argument('--day')
    night.add_argument('--copies', type=Path)
    night.add_argument('--gate', type=Path, default=Path(
        os.environ.get('POKESIM_LOAD_GATE') or Path.home() / '.local' / 'state' / 'pokesim-load'))
    one = commands.add_parser('child')
    one.add_argument('--fixture', type=Path, required=True)
    one.add_argument('--work', type=Path, required=True)
    one.add_argument('--report', type=Path, required=True)
    one.add_argument('--keep', type=Path, required=True)
    one.add_argument('--frames', type=int, required=True)
    args = parser.parse_args(argv)
    if args.command == 'child':
        return child(args)
    os.nice(max(0, 10 - os.nice(0)))
    stopping = []
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda number, frame: stopping.append(number))
    return run(args, stopping=stopping)


if __name__ == '__main__':
    sys.exit(main())
