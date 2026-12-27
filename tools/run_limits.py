"""Ends a test run that stops making progress or runs too long, so a hang cannot sit for hours unseen.

No test or private replay finishing for --stall-minutes (default 15) after collection ends, or the whole run
passing --wall-minutes (default 60), ends the run. It prints each test still running with its worker and how long it
has run, and the Python stacks of every thread in the main process and in each xdist worker, then interrupts
the run as Ctrl-C would. 0 turns a limit off.

When an xdist worker crashes, it also prints the last tests that worker finished, since the crash text shows
only the test it was running, and at the end how many tests never ran.

A crashed worker is not replaced (--max-worker-restart=0 in pyproject), so a segfault ends the run with its
crash text. One test has no time limit of its own: the private replays play in one fixture setup of about 11
minutes, which calls progress() for each replay that ends.
"""
from collections import deque
import contextlib
import faulthandler
import os
import signal
import sys
import tempfile
import threading
# Taken once here, since a test may replace the time module's clock and sleep with fakes for the whole process.
from time import monotonic, sleep

import psutil
import pytest

RECENT = 20
# A worker writes its stacks when the main process sends it this signal. Windows has no such signal.
DUMP = getattr(signal, 'SIGUSR1', None)
# Names the file progress() adds a byte to, which the xdist workers get from the main process.
PROGRESS = 'POKESIM_RUN_PROGRESS'


def progress():
    """Counts as a finished test for the stall limit, for a fixture that does many tests' work in one setup."""
    if path := os.environ.get(PROGRESS):
        with contextlib.suppress(OSError), open(path, 'ab') as file:
            file.write(b'.')


def pytest_addoption(parser):
    group = parser.getgroup('run limits')
    group.addoption('--stall-minutes', type=float, default=15.0,
                    help='end the run when no test or replay finishes for this many minutes, 0 for no limit')
    group.addoption('--wall-minutes', type=float, default=60.0,
                    help='end the run after this many minutes, 0 for no limit')


def pytest_configure(config):
    # Output capture points stderr at a file while a test runs, so the stacks go to a copy of the real one.
    err = os.dup(sys.stderr.fileno())
    if hasattr(config, 'workerinput'):
        if DUMP is not None:
            faulthandler.register(DUMP, file=err, all_threads=True)
    else:
        # The workers report every test to the main process, which keeps the clock for the whole run.
        config.pluginmanager.register(
            Limits(config.option.stall_minutes, config.option.wall_minutes,
                   open(err, 'w', buffering=1, encoding='utf-8')), 'run limits')


class Limits:
    def __init__(self, stall, wall, err):
        self.stall, self.wall, self.err = stall * 60, wall * 60, err
        self.start = monotonic()
        # The stall clock starts when collection ends, so a slow collection cannot end the run before any test.
        self.progress = None
        self.folder = tempfile.TemporaryDirectory(prefix='run-limits-')
        self.replays = os.environ[PROGRESS] = os.path.join(self.folder.name, 'progress')
        self.replayed = 0
        self.running = {}
        self.recent = {}
        self.workers = False
        self.collected, self.reported, self.lost = 0, set(), []
        self.lock = threading.Lock()
        threading.Thread(target=self.watch, name='run limits', daemon=True).start()

    def pytest_collection_finish(self):
        self.progress = monotonic()

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(self, node, ids):
        # Under xdist the main process collects nothing, and each worker collects for itself.
        self.progress = monotonic()
        self.collected = len(ids)

    def pytest_runtest_logstart(self, nodeid):
        with self.lock:
            self.running[nodeid] = (monotonic(), 'main')

    def pytest_runtest_logreport(self, report):
        worker = getattr(report, 'worker_id', 'main')
        with self.lock:
            self.reported.add(report.nodeid)
            if report.when == 'setup' and report.nodeid in self.running:
                self.running[report.nodeid] = (self.running[report.nodeid][0], worker)
            if report.when == 'teardown':
                self.recent.setdefault(worker, deque(maxlen=RECENT)).append(report.nodeid)

    def pytest_runtest_logfinish(self, nodeid):
        with self.lock:
            self.running.pop(nodeid, None)
            self.progress = monotonic()

    def pytest_enter_pdb(self):
        self.stall = self.wall = 0

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodeready(self, node):
        self.workers = True

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node, error):
        if error:
            worker = node.gateway.id
            with self.lock:
                recent = list(self.recent.get(worker, ()))
                self.lost.append(worker)
            self.write(f'run limits: {worker} went down. The last {len(recent)} tests it finished, oldest first:',
                       *recent)

    def pytest_sessionfinish(self):
        if self.lost and (missing := self.collected - len(self.reported)) > 0:
            self.write(f'run limits: {missing} of {self.collected} tests did not run, since {" and ".join(self.lost)} went down')

    def watch(self):
        while True:
            sleep(1)
            now = monotonic()
            with contextlib.suppress(OSError):
                if (replayed := os.stat(self.replays).st_size) != self.replayed:
                    self.replayed, self.progress = replayed, now
            if self.stall and self.progress is not None and now - self.progress > self.stall:
                return self.stop(f'no test or replay finished in {self.stall / 60:g} minutes')
            if self.wall and now - self.start > self.wall:
                return self.stop(f'the run passed its {self.wall / 60:g} minute limit')

    def stop(self, reason):
        now = monotonic()
        with self.lock:
            running = sorted(self.running.items(), key=lambda entry: entry[1][0])
        self.write(f'run limits: {reason}, so the run ends here. Still running:',
                   *(f'[{worker}] {nodeid} for {(now - began) / 60:.1f} minutes'
                     for nodeid, (began, worker) in running),
                   *([] if running else ['no test']))
        self.write('run limits: the stacks of the main process:')
        faulthandler.dump_traceback(self.err, all_threads=True)
        # With xdist the main process runs no test, so its only children are the workers.
        if self.workers and DUMP is not None:
            self.write("run limits: each worker's stacks:")
            # One worker at a time, since stacks written at once interleave line by line.
            for worker in psutil.Process().children():
                with contextlib.suppress(psutil.Error):
                    worker.send_signal(DUMP)
                sleep(1)
        # The main thread may be asleep in a test, so the interrupt goes to that thread where the platform can.
        if hasattr(signal, 'pthread_kill'):
            signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)
        else:
            signal.raise_signal(signal.SIGINT)
        # A main thread stuck in native code never sees the interrupt.
        sleep(120)
        self.write('run limits: the run did not stop on the interrupt, so it exits with code 3')
        os._exit(3)

    def write(self, *lines):
        print('\n' + '\n  '.join(lines), file=self.err, flush=True)
