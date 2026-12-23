"""Explicit child launch, bounded health checks and restart policy."""
from __future__ import annotations

from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import json
import logging
import os
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import threading
import time

import httpx
import psutil

from .. import stall_truth
from ..downloads import DataDownloadError
from ..nicknames import saved_parts
from . import lifecycle
from .errors import Conflict, NotReady, Refused
from .loops import Loop
from .registry import digest, identifier
from .resources import ObservedSpeed, ProcessUsage
from ..runtime.settings import PLAY_SETTINGS

log = logging.getLogger(__name__)

GEN2_VERSIONS = {'gold', 'silver', 'crystal'}
SETUP_RETRIES = 3
SETUP_DELAYS = (30, 120, 300)
VIEWER_IDLE = 300   # seconds before an unwatched stopped-adventure viewer closes
# The monitor checks each worker this often, and fails one whose health stays stale this long.
# Both are read on each pass, so a test can shorten them.
MONITOR_SECONDS = 3
STALE_SECONDS = 60
MONITOR_STALE = 180   # seconds without monitor progress before /health/ready fails
# The monitor checks this many workers at once. A pass waits this long for each check, then goes on
# without one that is still running. Read on each pass, so a test can shorten the wait.
CHECK_WORKERS = 4
CHECK_SECONDS = 30
SETUP_REPORT_WAIT = 1   # seconds a download's progress line waits for the registry before it is dropped
# A worker that exits or goes unhealthy restarts after 10 seconds, then 20, 40 and so on up to 30
# minutes. Ten healthy minutes in a row put the wait back to 10 seconds.
RESTART_FIRST_SECONDS = 10
RESTART_MAX_SECONDS = 30 * 60
RESTART_RESET_SECONDS = 10 * 60


def restart_delay(made):
    """Seconds to wait before the next automatic restart, after `made` restarts in a row."""
    return min(RESTART_FIRST_SECONDS * 2 ** min(made, 20), RESTART_MAX_SECONDS)


class WorkerError(Refused):
    """The worker answered with an error, with its HTTP status."""
    def __init__(self, detail, status):
        super().__init__(detail)
        self.status = status


class Child:
    def __init__(self, bootstrap, command=None):
        self.bootstrap = bootstrap
        self.token = bootstrap['token']
        self.generation = bootstrap['generation']
        self.notified = None
        self.observer = None   # aid, line -> None, for the library watchdog
        self.watch = None      # (time, latest /api/summary) kept by the monitor
        self.process = None
        self.usage = None
        self.url = None
        # One client per worker, set with the url. Building one took about 5 ms, and the monitor alone
        # sends a few requests to each worker every few seconds.
        self.client = None
        self.logs = deque(maxlen=100)
        self.command = command or ([sys.executable, '--worker'] if getattr(sys, 'frozen', False)
                                   else [sys.executable, '-m', 'pokesim.runtime.worker'])
        self.ready = queue.Queue(maxsize=1)
        self.log_path = Path(bootstrap['settings']['data_dir']) / 'logs' / 'worker.log'

    def start(self, timeout=45):
        env = os.environ.copy()
        if not getattr(sys, 'frozen', False):
            root = str(Path(__file__).resolve().parents[2])
            env['PYTHONPATH'] = root + os.pathsep + env.get('PYTHONPATH', '')
        self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True, bufsize=1, env=env)
        try:
            self.usage = ProcessUsage(self.process.pid)
        except (psutil.Error, OSError):
            self.usage = None
        threading.Thread(target=self._stdout, daemon=True, name='worker-readiness').start()
        threading.Thread(target=self._stderr, daemon=True, name='worker-logs').start()
        try:
            self.process.stdin.write(json.dumps(self.bootstrap) + '\n')
            self.process.stdin.flush()
            try:
                message = self.ready.get(timeout=timeout)
            except queue.Empty:
                # The worker-logs thread may still be appending, so walk a copy.
                last = next((line for line in reversed(tuple(self.logs)) if line.strip()), '')
                cause = last if len(last) <= 200 else last[:197] + '...'
                alive = 'still running' if self.process.poll() is None else f'exited with {self.process.returncode}'
                raise NotReady(f'Worker was not ready after {timeout} seconds ({alive}). '
                               f'Last output: {cause or "none"}. Full log: {self.log_path}') from None
            if (message.get('event') != 'ready' or message.get('protocol') != 1
                    or message.get('adventure_id') != self.bootstrap['adventure_id']
                    or message.get('generation') != self.generation
                    or message.get('host') != '127.0.0.1'
                    or type(message.get('port')) is not int or not 1 <= message['port'] <= 65535):
                raise Refused(message.get('error') or 'Invalid worker readiness response')
            self.client = httpx.Client(trust_env=False)
            self.url = f"http://127.0.0.1:{message['port']}"
            return self
        except BaseException:
            try:
                self.stop(timeout=5)
            except RuntimeError:
                # stop() has already terminated the child. Reporting its shutdown
                # deadline here would bury the reason the worker never came up.
                log.warning('Worker for %s ignored the shutdown request after a failed start',
                            self.bootstrap['adventure_id'])
            raise

    def _stdout(self):
        while line := self.process.stdout.readline(16385):
            if len(line) > 16384:
                continue
            try:
                message = json.loads(line)
                if isinstance(message, dict) and message.get('event') in {'ready', 'error'}:
                    try:
                        self.ready.put_nowait(message)
                    except queue.Full:
                        pass
            except ValueError:
                self.logs.append(line[-2000:].rstrip())
        try:
            self.ready.put_nowait({'event': 'error', 'error': 'Worker exited before becoming ready'})
        except queue.Full:
            pass

    def _stderr(self):
        while line := self.process.stderr.readline(4097):
            self.logs.append(line[-4000:].rstrip())
            if self.observer is not None:
                try:
                    self.observer(self.bootstrap['adventure_id'], line)
                except Exception:  # noqa: BLE001
                    pass
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                if self.log_path.exists() and self.log_path.stat().st_size > 2 * 1024 * 1024:
                    self.log_path.replace(self.log_path.with_suffix('.previous.log'))
                with self.log_path.open('a', encoding='utf-8') as output:
                    output.write(line[-4000:])
            except OSError:
                pass

    def request(self, method, path, data=None, timeout=20, headers=None):
        if not self.url or self.process.poll() is not None:
            raise Refused('Adventure worker is not running')
        response = self.client.request(method, self.url + path, json=data, timeout=timeout,
                                       headers={**(headers or {}), 'Authorization': 'Bearer ' + self.token})
        if response.is_error:
            try:
                detail = response.json().get('detail', response.text[:300])
            except ValueError:
                detail = response.text[:300]
            raise WorkerError(str(detail), response.status_code)
        return response.json()

    def stop(self, timeout=50):
        if self.process is None:
            return
        running = self.process.poll() is None
        if running and self.url:
            try:
                self.request('POST', '/internal/shutdown', {}, timeout=2)
            except (OSError, RuntimeError, httpx.HTTPError):
                pass
        if self.client is not None:
            # A worker that exited by itself has its connections closed here too.
            self.client.close()
        if running:
            if self.process.stdin:
                try:
                    self.process.stdin.close()
                except OSError:
                    pass
            try:
                self.process.wait(timeout=max(0.1, timeout))
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    # A worker blocked in the kernel outlives even a kill. Escaping as TimeoutExpired
                    # ended the live monitor thread, and no game was restarted for 19 hours.
                    try:
                        self.process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        pass
                raise Refused('Worker exceeded the shutdown deadline. Its previous safe save was retained.')
        if self.process.returncode not in (None, 0):
            raise Refused(f'Worker exited with code {self.process.returncode}. Inspect its diagnostics.')


class AdventureRunning(Refused):
    """A stopped view was asked for while the adventure's worker was already starting or running."""


class Supervisor:
    def __init__(self, registry, assets, public_url, child_factory=Child):
        self.registry = registry
        self.assets = assets
        self.public_url = public_url.rstrip('/')
        self.child_factory = child_factory
        self.children = {}
        # Read-only workers that show a stopped adventure's newest save: aid -> [child, last use].
        # They stay out of children, which backup, deletion and the watchdog treat as running games.
        self.viewers = {}
        self.guard = threading.RLock()
        self.admission = threading.RLock()
        self.locks = {}
        self.restarts = {}   # aid -> [automatic restarts in a row, monotonic due time or None, why]
        self.setup_retries = {}   # aid -> (due time, automatic attempts made) after a failed data download
        self.unhealthy_since = {}
        self.notifications = None   # installed by the manager: adventure row -> worker notification settings
        self.worker_output = None   # installed by the watchdog: aid, stderr line -> None
        self.closed = threading.Event()
        self.thread = None
        self.check_pool = None   # made on the first pass with a worker to check
        self.checks = {}   # aid -> the future of its latest check, read and written by the monitor only
        self.check_started = {}   # aid -> perf_counter time its running check began
        # Tests swap `closed` for a stand-in and shorten MONITOR_SECONDS, so both are looked up each pass.
        self.monitor = Loop('adventure-supervisor', self.monitor_once, lambda: MONITOR_SECONDS,
                            lambda seconds: self.closed.wait(seconds), stale=MONITOR_STALE, logger=log)

    def _lock(self, aid):
        with self.guard:
            return self.locks.setdefault(aid, threading.RLock())

    def child(self, aid):
        with self.guard:
            child = self.children.get(aid)
        if child is None or not child.url or child.process.poll() is not None:
            raise Refused('This adventure is stopped or still starting')
        return child

    def resources(self, aid):
        with self.guard:
            child = self.children.get(aid)
        if child is None or child.process is None or child.process.poll() is not None:
            return None
        usage = getattr(child, 'usage', None)
        reading = usage.sample() if usage is not None else None
        return {**(reading or {}), **child.pace.sample()}

    def _settings(self, aid, adventure):
        settings = {**adventure['settings'],
                    **saved_parts(self.registry),
                    'speed': adventure['settings'].get('speed', 1),
                    'rom_path': str(self.assets.rom_path(adventure['rom_id'])),
                    'data_dir': str(self.registry.root / 'adventures' / aid),
                    'game_data_dir': str(self.assets.game_data_dir),
                    'public_url': self.public_url + f'/games/{aid}'}
        settings.pop('auto_start', None)
        return settings

    def viewer(self, aid):
        """Return a read-only worker for a stopped adventure, launching one from its newest save.

        A new view reads the registry before it takes the adventure's lock, never while it holds it.
        A backup holds the registry's lock while it waits for this lock to stop and start the
        adventure, so a view that waited for the registry here left both waiting for good.
        """
        with self._lock(aid):
            view = self._live_view(aid)
        if view is not None:
            return view
        adventure = self.registry.adventure(aid)
        settings = self._settings(aid, adventure)
        with self._lock(aid):
            # A start or another view may have come in while the registry was read.
            view = self._live_view(aid)
            if view is not None:
                return view
            self.close_viewer(aid)
            data = self.registry.root / 'adventures' / aid
            if not (data / 'pokesim.sqlite').is_file() or next((data / 'states').glob('auto-*.state'), None) is None:
                raise Refused('This adventure has no save to show yet')
            bootstrap = dict(protocol=1, adventure_id=aid, generation=identifier(),
                             token=secrets.token_urlsafe(32), settings=settings,
                             adventure_name=adventure['name'], frozen=True)
            child = self.child_factory(bootstrap)
            child.start()
            with self.guard:
                self.viewers[aid] = [child, time.monotonic()]
            return child

    def _live_view(self, aid):
        """The adventure's stopped view while its worker still runs, else None. The caller holds the
        adventure's lock. Refused while PokeSim shuts down or the adventure's own worker runs."""
        if self.closed.is_set():
            raise Refused('PokeSim is shutting down')
        with self.guard:
            entry = self.viewers.get(aid)
            running = aid in self.children
        if running:
            raise AdventureRunning('This adventure is running')
        if entry and entry[0].url and entry[0].process.poll() is None:
            entry[1] = time.monotonic()
            return entry[0]
        return None

    def close_viewer(self, aid):
        with self.guard:
            entry = self.viewers.pop(aid, None)
        if entry:
            try:
                entry[0].stop(timeout=5)
            except RuntimeError:
                log.warning('The stopped view of adventure %s did not exit cleanly', aid)

    def close_idle_viewers(self, idle=VIEWER_IDLE):
        if not self.viewers:
            return
        now = time.monotonic()
        with self.guard:
            stale = [aid for aid, (child, used) in self.viewers.items()
                     if now - used >= idle or child.process is None or child.process.poll() is not None]
        for aid in stale:
            with self._lock(aid):
                self.close_viewer(aid)

    def start(self, aid, recovery=False):
        """Start the adventure's worker.

        Admission and the adventure's lock are held only to register the worker and to commit its
        start. The data download runs under neither, and the worker boots under the adventure's
        lock alone, so a backup, a trade or another adventure's start never waits behind them. A
        stop or a backup that lands meanwhile wins, and this start then returns the adventure as
        that left it.
        """
        with self.admission, self._lock(aid):
            adventure = self.registry.adventure(aid)
            if self.closed.is_set():
                raise Refused('PokeSim is shutting down')
            # A running game owns the adventure, so its read-only view closes first.
            self.close_viewer(aid)
            if not recovery and adventure['desired_state'] != 'running':
                return adventure
            if adventure['archived']:
                raise Conflict('Restore this adventure from the archive before starting')
            with self.guard:
                existing = self.children.get(aid)
                # A worker another start is still downloading data for has no process yet.
                if existing is not None and (existing.process is None or existing.process.poll() is None):
                    if getattr(existing, 'stopping', False):
                        raise Conflict('Its last worker has not exited yet. Start it again in a moment.')
                    return self.registry.transition(aid, 'running' if existing.url else 'starting',
                                                    'its worker is already running', error=None)
                generation = identifier()
                settings = self._settings(aid, adventure)
                bootstrap = dict(protocol=1, adventure_id=aid, generation=generation,
                                 token=secrets.token_urlsafe(32), settings=settings, adventure_name=adventure['name'])
                child = self.child_factory(bootstrap)
                child.pace = ObservedSpeed()
                child.observer = self.worker_output
                # The worker starts with these play settings, so only later changes are sent.
                child.play_settings = {name: settings.get(name, default) for name, default in PLAY_SETTINGS.items()}
                self.children[aid] = child
                self.registry.transition(aid, 'starting', 'recovering a trade' if recovery else 'starting its worker',
                                         generation=generation, error=None)
        try:
            self.prepare(aid, adventure, settings)
            # The boot takes no other lock. A backup holds the registry's lock while it waits for
            # this one to stop the worker, so the boot must never wait for the registry.
            with self._lock(aid):
                if self.closed.is_set():
                    raise Refused('PokeSim is shutting down')
                if self.owns(aid, child):
                    child.start()
            with self.admission, self._lock(aid):
                if self.owns(aid, child):
                    try:
                        self.sync_notifications(aid, child)
                        self.sync_nicknames(child)
                    except Exception:
                        log.warning('Adventure %s will receive notification settings when it reconnects', aid)
                    self.setup_retries.pop(aid, None)
                    return self.registry.transition(aid, 'recovering' if recovery else 'running',
                                                    'its worker started', error=None)
        except Exception as error:
            with self.admission, self._lock(aid):
                with self.guard:
                    owned = self.children.get(aid) is child
                    if owned:
                        self.children.pop(aid)
                if owned:
                    self.registry.transition(aid, 'failed', f'its worker did not start: {error}', error=str(error))
                    self.schedule_setup_retry(aid, error)
            if owned:
                raise
        # A stop or a backup took the adventure over while this start ran, and stopped the worker
        # if it had one. Stopping it again only makes sure no second worker is left on its save.
        try:
            child.stop(timeout=5)
        except RuntimeError:
            pass
        return self.registry.adventure(aid)

    def owns(self, aid, child):
        """Whether `child` is still the adventure's worker, so its start goes on."""
        with self.guard:
            return self.children.get(aid) is child

    def prepare(self, aid, adventure, settings):
        """Download the game data the adventure needs and extract its cartridge's portraits."""
        def report(message):
            # A progress line is best effort. A backup holds the registry's lock while its restart
            # waits for the data lock this download holds, so a line never waits long for it.
            if self.registry.lock.acquire(timeout=SETUP_REPORT_WAIT):
                try:
                    self.registry.update(aid, summary={'setup': message})
                finally:
                    self.registry.lock.release()
        if adventure['version'] in GEN2_VERSIONS:
            self.assets.prepare_gen2(adventure['version'], report)
        elif adventure['version'] == 'yellow':
            self.assets.prepare(report, 'yellow')
        else:
            self.assets.prepare(report)
        self.assets.install_portraits(Path(settings['rom_path']).read_bytes())

    def schedule_setup_retry(self, aid, error, manual=False):
        """After a failed download, try again later a few times so a brief outage heals itself."""
        if manual:
            self.setup_retries.pop(aid, None)
        if not isinstance(error, DataDownloadError):
            self.setup_retries.pop(aid, None)
            return
        attempts = self.setup_retries.get(aid, (0, 0))[1]
        if attempts < SETUP_RETRIES:
            delay = SETUP_DELAYS[attempts]
            self.setup_retries[aid] = (time.monotonic() + delay, attempts + 1)
            try:
                summary = {**(self.registry.adventure(aid).get('summary') or {}), 'next_retry': time.time() + delay}
                self.registry.update(aid, summary=summary)
            except KeyError:
                pass
        else:
            self.setup_retries.pop(aid, None)

    def run_setup_retries(self):
        if not self.setup_retries:
            return
        now = time.monotonic()
        for aid, (due, _) in list(self.setup_retries.items()):
            if due > now or self.closed.is_set():
                continue
            try:
                row = self.registry.adventure(aid)
            except KeyError:
                self.setup_retries.pop(aid, None)
                continue
            if row['state'] != 'failed' or row['desired_state'] != 'running' or row['archived']:
                self.setup_retries.pop(aid, None)
                continue
            self.setup_retries[aid] = (float('inf'), self.setup_retries[aid][1])
            try:
                self.start(aid)
            except Exception:
                log.warning('Automatic retry of adventure %s data preparation did not succeed', aid)
                if aid in self.setup_retries and self.setup_retries[aid][0] == float('inf'):
                    self.setup_retries.pop(aid)

    def schedule_restart(self, aid, why):
        """Restart a worker later, waiting twice as long after each restart that did not last."""
        with self.guard:
            made = self.restarts.get(aid, [0, None])[0]
            delay = restart_delay(made)
            self.restarts[aid] = [made + 1, time.monotonic() + delay, why]
        log.warning('Adventure %s restarts in %d seconds because %s, restart %d in a row', aid, delay, why, made + 1)
        try:
            summary = {**(self.registry.adventure(aid).get('summary') or {}), 'next_retry': time.time() + delay}
            self.registry.update(aid, summary=summary)
        except KeyError:
            pass

    def run_restarts(self):
        """Start each worker whose restart is due. The count stays until the worker has been healthy
        for RESTART_RESET_SECONDS, so a worker that keeps exiting waits longer each time."""
        now = time.monotonic()
        with self.guard:
            due = [aid for aid, (_, at, _) in self.restarts.items() if at is not None and at <= now]
        for aid in due:
            if self.closed.is_set():
                return
            with self.guard:
                if aid not in self.restarts:
                    continue
                self.restarts[aid][1] = None
                why = self.restarts[aid][2]
            try:
                row = self.registry.adventure(aid)
            except KeyError:
                with self.guard:
                    self.restarts.pop(aid, None)
                continue
            if row['desired_state'] != 'running' or row['archived']:
                # The owner stopped it, so their next Start begins with a short wait again.
                with self.guard:
                    self.restarts.pop(aid, None)
                continue
            if row['state'] != 'failed':
                continue
            stall_truth.lifecycle(self.registry.root / 'adventures' / aid, 'start', 'supervisor', why=why)
            try:
                self.start(aid)
            except Exception:
                log.exception('Could not restart adventure %s', aid)
                self.schedule_restart(aid, 'its restart did not start')

    def stop(self, aid, preserve_desired=False, only_if_stopped=False):
        """Stop the adventure's worker. With `only_if_stopped`, stop it only while the owner still
        wants it stopped, read under the lock a Start takes, and return None when they started it."""
        # A shutdown takes admission too. A backup holds it while it stops each worker under the
        # adventure's lock and then the registry's, so a shutdown stop that held the next adventure's
        # lock first would wait on the backup while the backup waited on it.
        with self.admission, self._lock(aid):
            row = self.registry.adventure(aid)
            if only_if_stopped:
                if row['desired_state'] != 'stopped':
                    return None
                preserve_desired = True
            if not preserve_desired:
                self.registry.update(aid, desired_state='stopped')
            with self.guard:
                child = self.children.get(aid)
            if child is None:
                return self.registry.transition(aid, 'stopped', 'stopped with no worker running')
            self.registry.transition(aid, 'stopping', 'stopping its worker')
            child.stopping = True
            try:
                child.stop()
            except Exception as error:
                self.registry.transition(aid, 'failed', f'its worker did not stop: {error}', error=str(error))
                # A worker that outlived its kill may still hold its store, so it keeps its place and
                # no start boots a second one beside it. The monitor forgets it once it exits.
                if child.process is None or child.process.poll() is not None:
                    with self.guard:
                        self.children.pop(aid, None)
                raise
            with self.guard:
                self.children.pop(aid, None)
            return self.registry.transition(aid, 'stopped', 'its worker stopped', error=None)

    def push_speed(self, aid):
        with self.admission:
            with self.guard:
                child = self.children.get(aid)
            if child is None:
                return False
            try:
                speed = self.registry.adventure(aid)['settings'].get('speed', 1)
                self._apply_speed(child, speed)
            except (RuntimeError, OSError, httpx.HTTPError):
                log.warning('Adventure %s will receive its pace when it reconnects', aid)
                return True
            return False

    @staticmethod
    def _apply_speed(child, speed):
        result = child.request('POST', '/internal/speed', {'speed': speed}, timeout=5)
        if result.get('speed') != speed:
            raise Refused('Worker did not acknowledge the adventure pace')

    def sync_speed(self, aid, child, actual):
        with self.admission:
            if self.closed.is_set() or self.children.get(aid) is not child:
                return
            speed = self.registry.adventure(aid)['settings'].get('speed', 1)
            if actual != speed:
                self._apply_speed(child, speed)

    def push_palette(self, aid):
        with self.admission:
            with self.guard:
                child = self.children.get(aid)
            if child is None or self.registry.adventure(aid)['version'] in GEN2_VERSIONS:
                return False
            try:
                value = self.registry.adventure(aid)['settings'].get('palette', 'original')
                self._apply_palette(child, value)
            except (RuntimeError, OSError, httpx.HTTPError):
                log.warning('Adventure %s will receive its palette when it reconnects', aid)
                return True
            return False

    @staticmethod
    def _apply_palette(child, value):
        result = child.request('POST', '/internal/palette', {'palette': value}, timeout=5)
        if result.get('palette') != value:
            raise Refused('Worker did not acknowledge the adventure palette')

    def sync_palette(self, aid, child, actual):
        with self.admission:
            if self.closed.is_set() or self.children.get(aid) is not child:
                return
            if actual is None:
                return   # This worker reports no palette (Generation II), so there is nothing to apply.
            value = self.registry.adventure(aid)['settings'].get('palette', 'original')
            if actual != value:
                self._apply_palette(child, value)

    def push_fair_wild_dvs(self, aid):
        with self.admission:
            with self.guard:
                child = self.children.get(aid)
            if child is None or self.registry.adventure(aid)['version'] in GEN2_VERSIONS:
                return False
            try:
                self._apply_fair_wild_dvs(child, self.registry.adventure(aid)['settings'].get('fair_wild_dvs', False))
            except (RuntimeError, OSError, httpx.HTTPError):
                log.warning('Adventure %s will receive its fair wild DVs setting when it reconnects', aid)
                return True
            return False

    @staticmethod
    def _apply_fair_wild_dvs(child, value):
        result = child.request('POST', '/internal/fair-wild-dvs', {'fair_wild_dvs': value}, timeout=5)
        if result.get('fair_wild_dvs') is not value:
            raise Refused('Worker did not acknowledge the fair wild DVs setting')

    def sync_fair_wild_dvs(self, aid, child, actual):
        with self.admission:
            if self.closed.is_set() or self.children.get(aid) is not child:
                return
            if actual is None:
                return   # Generation II reports no such setting.
            value = self.registry.adventure(aid)['settings'].get('fair_wild_dvs', False)
            if actual is not value:
                self._apply_fair_wild_dvs(child, value)

    def sync_optional(self, aid, child, status):
        """Apply settings that may lag behind. A refusal is reported on the setting and never judges health."""
        errors = {}
        for name, sync, actual in (('speed', self.sync_speed, status.get('speed')),
                                   ('palette', self.sync_palette, status.get('palette')),
                                   ('fair_wild_dvs', self.sync_fair_wild_dvs, status.get('fair_wild_dvs'))):
            try:
                sync(aid, child, actual)
            except (RuntimeError, OSError, KeyError, httpx.HTTPError) as error:
                errors[name] = str(error) or error.__class__.__name__
        if errors != getattr(child, 'sync_errors', {}):
            for name, message in errors.items():
                log.warning('Adventure %s has not accepted its %s setting: %s', aid, name, message)
            child.sync_errors = errors
        return errors

    def push_notifications(self):
        """Apply the Library notification settings to running adventures without restarting them."""
        with self.guard:
            children = list(self.children.items())
        pending = []
        for aid, child in children:
            try:
                self.sync_notifications(aid, child)
            except (RuntimeError, OSError, KeyError, httpx.HTTPError):
                pending.append(aid)
                log.warning('Adventure %s will receive notification settings when it reconnects', aid)
        return pending

    def sync_notifications(self, aid, child):
        if self.notifications is None or not child.url:
            return
        settings = self.notifications(self.registry.adventure(aid))
        fingerprint = digest(settings)
        if getattr(child, 'notified', None) != fingerprint:
            child.request('POST', '/internal/notifications', settings, timeout=5)
            child.notified = fingerprint

    def sync_nicknames(self, child):
        if not child.url:
            return
        parts = {'nickname_prefixes': [], 'nickname_suffixes': [], **saved_parts(self.registry)}
        fingerprint = digest(parts)
        if getattr(child, 'nickname_settings', None) != fingerprint:
            child.request('POST', '/internal/nicknames', parts, timeout=5)
            child.nickname_settings = fingerprint

    def play_settings(self, aid):
        """Play settings a running worker follows live. On is stored as absent."""
        settings = self.registry.adventure(aid)['settings']
        return {name: settings.get(name, default) for name, default in PLAY_SETTINGS.items()}

    def push_play(self, aid):
        """Send play settings to a running worker. True means they apply when it reconnects."""
        with self.guard:
            child = self.children.get(aid)
        if child is None:
            return False
        try:
            self.sync_play(aid, child)
        except (RuntimeError, OSError, KeyError, httpx.HTTPError):
            log.warning('Adventure %s will receive its play settings when it reconnects', aid)
            return True
        return not child.url

    def sync_play(self, aid, child):
        if not child.url:
            return
        values = self.play_settings(aid)
        if getattr(child, 'play_settings', None) != values:
            if child.request('POST', '/internal/play', values, timeout=5) != values:
                raise Refused('Worker did not acknowledge the play settings')
            child.play_settings = values

    def update_nicknames(self):
        with self.guard:
            children = list(self.children.items())
        pending = []
        for aid, child in children:
            try:
                self.sync_nicknames(child)
                if not child.url:
                    pending.append(aid)
            except (RuntimeError, OSError, httpx.HTTPError):
                pending.append(aid)
        return pending

    def run_monitor(self):
        self.thread = self.monitor.start()

    def _monitor(self):
        self.monitor.run()

    def monitor_once(self):
        """One pass of the monitor. Each step and each child has its own guard, so a failure is
        logged and the rest of the pass still runs."""
        with self.monitor.guard('Retrying game data downloads'):
            self.run_setup_retries()
        with self.monitor.guard('Restarting adventures whose workers stopped'):
            self.run_restarts()
        with self.monitor.guard('Closing idle stopped views'):
            self.close_idle_viewers()
        self.monitor.beat()
        with self.guard:
            children = list(self.children.items())
        self.check_all(children)
        with self.monitor.guard('Failing adventures with no worker'):
            self.fail_missing_workers()

    def check_all(self, children):
        """Check the workers on a small pool, each with CHECK_SECONDS of its own. A check that runs
        longer goes on by itself while the pass moves on, and its adventure is skipped until it
        ends, so one stuck worker never holds up the others or the pass."""
        live = {aid for aid, _ in children}
        for aid in [aid for aid, future in self.checks.items() if future.done() and aid not in live]:
            del self.checks[aid]
        if not children or self.closed.is_set():
            return
        if self.check_pool is None:
            self.check_pool = ThreadPoolExecutor(CHECK_WORKERS, thread_name_prefix='adventure-check')
        pending = {}
        for aid, child in children:
            earlier = self.checks.get(aid)
            if earlier is not None and not earlier.done():
                continue
            try:
                future = self.check_pool.submit(self.check_one, aid, child)
            except RuntimeError:
                break   # close() shut the pool down while this pass queued its checks
            self.checks[aid] = future
            pending[future] = aid
        while pending and not self.closed.is_set():
            done, _ = wait(pending, timeout=1, return_when=FIRST_COMPLETED)
            for future in done:
                del pending[future]
                self.monitor.beat()
            now = time.perf_counter()
            for future, aid in list(pending.items()):
                if now - self.check_started.get(aid, now) >= CHECK_SECONDS:
                    del pending[future]
                    log.warning('The supervisor check of adventure %s has run for %d seconds, '
                                'so this pass goes on without it', aid, CHECK_SECONDS)
            if pending and self.overrun(now) >= CHECK_WORKERS:
                # Every pool thread holds a check past its time, so the checks still queued could
                # not start. They are dropped, and the next pass queues them again.
                for future in pending:
                    future.cancel()
                log.warning('Every supervisor check thread is busy past its time, so %d adventures '
                            'wait for the next pass', len(pending))
                break

    def overrun(self, now):
        """How many checks are running past CHECK_SECONDS."""
        return sum(1 for aid, future in self.checks.items()
                   if not future.done() and now - self.check_started.get(aid, now) >= CHECK_SECONDS)

    def check_one(self, aid, child):
        self.check_started[aid] = time.perf_counter()
        try:
            with self.monitor.guard(f'The supervisor check of adventure {aid}'):
                self.check(aid, child)
        finally:
            self.check_started.pop(aid, None)

    def fail_missing_workers(self):
        """Fail an adventure the registry records as running when no worker runs for it, so the
        library never shows Running for a game that is not there. It is read again under the locks
        a start and a stop take, so a worker that is starting or stopping is left alone."""
        for adventure in self.registry.adventures():
            aid = adventure['id']
            if adventure['state'] not in lifecycle.LIVE or self.closed.is_set():
                continue
            with self.guard:
                if aid in self.children:
                    continue
            with self.admission, self._lock(aid):
                with self.guard:
                    if aid in self.children:
                        continue
                if self.registry.adventure(aid)['state'] in lifecycle.LIVE:
                    self.registry.transition(aid, 'failed', 'the registry said it ran but no worker was running',
                                             error='Adventure worker was not running')

    def check(self, aid, child):
        """Restart a worker that exited, read a live one's summary, and fail one that stays silent
        or whose game stops moving."""
        if child.process is None or not child.url:
            return
        if child.process.poll() is not None:
            with self.admission, self._lock(aid):
                with self.guard:
                    if self.children.get(aid) is not child:
                        return
                    self.children.pop(aid)
                current = self.registry.adventure(aid)
                # A worker the monitor stopped for going quiet keeps that reason, not a bare exit.
                error = (current['error'] if current['state'] == 'failed' and current['error']
                         else 'Adventure worker exited unexpectedly')
                adventure = self.registry.transition(aid, 'failed', 'its worker exited', error=error)
            # A worker in an unfinished trade waits for the trade's recovery rather than a restart.
            unresolved = any(aid in row['plan'].get('participants', []) for row in self.registry.transactions(True))
            if adventure['desired_state'] == 'running' and not unresolved:
                self.schedule_restart(aid, 'its worker exited')
            return
        try:
            child.request('GET', '/healthz', timeout=3)
            status = child.request('GET', '/api/summary', timeout=3)
            child.pace.observe(status.get('performance'))
            child.watch = (time.time(), status)
            settings_errors = self.sync_optional(aid, child, status)
            # A worker pauses itself for a cable trade or for manual play, so the library
            # says which rather than showing Running beside a speed that reads Paused.
            trading = bool(self.registry.transactions(True, adventure_id=aid))
            # The frame count only goes up while the game plays, so a count that stands still
            # while nothing paused it means the game loop is stuck behind a live web server.
            frames = (status.get('performance') or {}).get('frames')
            previous, child.frames_seen = getattr(child, 'frames_seen', None), frames
            frozen = (frames is not None and frames == previous and not status.get('paused')
                      and not status.get('manual_mode') and not trading)
            if frozen:
                if self.unhealthy(aid, child, 'its game stopped moving', 'Adventure game stopped moving'):
                    return
            else:
                self.unhealthy_since.pop(aid, None)
                self.healthy(aid, child)
            # The stored summary holds only what the Library shows, and it is written only when that
            # changes. The frame and play time change on every pass and live in child.watch.
            summary = {'paused': status.get('paused', False),
                       'manual_mode': bool(status.get('manual_mode')), 'trading': trading,
                       'stalled': (status.get('progress') or {}).get('state') == 'stalled',
                       'settings_errors': settings_errors}
            current = self.registry.adventure(aid)
            stored = current.get('summary') or {}
            # The collection figures carry the hour they were read, so a stopped adventure says when,
            # and figures that do not change write the summary at most once an hour. The hours played
            # are whole and kept with them, for the Library card.
            # Before the game is read the last figures stay, as the registry keeps them on any write.
            if isinstance(status.get('collection'), dict):
                summary['collection'] = {**status['collection'], 'as_of': int(child.watch[0] // 3600 * 3600)}
                if clock := status.get('play_clock'):
                    summary['collection'].update(played_hours=int(clock['seconds'] // 3600),
                                                 played_at_least=bool(clock.get('lower_bound')))
            elif 'collection' in stored:
                summary['collection'] = stored['collection']
            if current['generation'] == child.generation and summary != stored:
                self.registry.update(aid, summary=summary)
            try:
                self.sync_notifications(aid, child)
                self.sync_nicknames(child)
                self.sync_play(aid, child)
            except (RuntimeError, OSError, KeyError, httpx.HTTPError):
                # Undelivered notification settings never make a healthy game look stale.
                log.warning('Adventure %s has not accepted its notification settings yet', aid)
        except (RuntimeError, OSError, httpx.HTTPError):
            self.unhealthy(aid, child, 'its worker stopped answering', 'Adventure health remained stale')

    def unhealthy(self, aid, child, why, error):
        """Fail and stop a worker that stays unhealthy for STALE_SECONDS, and say whether it did.
        The worker's exit then schedules a restart. One missed check is logged as news, since the
        next one most often finds the worker well again. A second in a row warns."""
        first = aid not in self.unhealthy_since
        since = self.unhealthy_since.setdefault(aid, time.monotonic())
        child.healthy_since = None
        log.log(logging.INFO if first else logging.WARNING, 'Adventure %s is unhealthy because %s', aid, why)
        if time.monotonic() - since < STALE_SECONDS or self.closed.is_set():
            return False
        with self.admission, self._lock(aid):
            if self.children.get(aid) is child:
                self.registry.transition(aid, 'failed', why, error=f'{error} for {STALE_SECONDS} seconds')
                try:
                    child.stop(timeout=5)
                except RuntimeError:
                    pass
        self.unhealthy_since.pop(aid, None)
        return True

    def healthy(self, aid, child):
        """Forget past restarts once a worker has stayed healthy for RESTART_RESET_SECONDS."""
        now = time.monotonic()
        since = getattr(child, 'healthy_since', None)
        if since is None:
            child.healthy_since = now
        elif now - since >= RESTART_RESET_SECONDS:
            with self.guard:
                made = self.restarts.pop(aid, [0])[0]
            if made:
                log.info('Adventure %s ran well for %d minutes, so its next restart waits %d seconds again',
                         aid, RESTART_RESET_SECONDS // 60, RESTART_FIRST_SECONDS)

    def close(self):
        self.closed.set()
        self.assets.cancelled.set()
        if self.check_pool is not None:
            # A check that is running ends by itself. Queued ones never start.
            self.check_pool.shutdown(wait=False, cancel_futures=True)
        with self.guard:
            ids = list(self.children)
            viewers = list(self.viewers)
        for aid in viewers:
            self.close_viewer(aid)
        errors = []
        def stop_one(aid):
            try:
                self.stop(aid, preserve_desired=True)
            except Exception as error:
                errors.append(str(error))
        threads = [threading.Thread(target=stop_one, args=(aid,)) for aid in ids]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 58
        for thread in threads:
            thread.join(max(0, deadline - time.monotonic()))
        if self.thread:
            self.thread.join(timeout=4)
        if any(thread.is_alive() for thread in threads):
            raise RuntimeError('Some workers have not stopped. Application ownership is retained.')
        if self.thread and self.thread.is_alive():
            raise RuntimeError('Supervisor is still finishing a request. Application ownership is retained.')
        return errors
