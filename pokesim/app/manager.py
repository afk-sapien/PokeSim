"""The common desktop and container application entry point."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager, suppress
import hmac
import ipaddress
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import shutil
import socket
import sys
import threading
import time
import webbrowser

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from .. import config, game_data, stall_truth
from ..build_info import build_info
from ..capability import CoreBackendCapabilityError
from ..checkpoints import CheckpointStore
from ..desktop_setup import MAX_ROM, user_directory
from ..platform_io import lock_file
from ..request_body import after_body, json_body
from ..web import pages
from ..web.security import public_origin
from .access import Access
from .assets import Assets
from .auth import AuthStore, SetupCode
from . import games, loops, policy, trade_settings
from .errors import Conflict, NotFound, NotReady, Refused
from .policy import Actor, can
from .registry import LIBRARY_OWNER, Registry, identifier, validate_id
from .supervisor import Supervisor

log = logging.getLogger(__name__)
# Browsers with no login. One address keeps a few tabs, and the whole table stays small.
ANONYMOUS_PER_ADDRESS = 16
ANONYMOUS_SESSIONS = 1024
CLI_HEADER = 'x-pokesim-cli-token'
SESSION_COOKIE = 'pokesim_session'
SHARE_COOKIE = 'pokesim_share'
# The answer to a request that failed with an error no app type describes.
UNEXPECTED = 'PokeSim hit an unexpected error. The log has the details.'


class CapReached(Exception):
    """A start would put more adventures running than a cap allows."""


def loopback(host):
    """Whether a server listening on this address serves only its own machine."""
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Manager:
    def __init__(self, root, public_url='http://127.0.0.1:8000', *, game_data_dir=None,
                 reference_archive=None, child_factory=None, auth='none'):
        self.public_url = public_origin(public_url)
        # run() sets the address the server listens on. The open notice reads it.
        self.listen_host = '127.0.0.1'
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = (self.root / 'application.lock').open('a+b')
        try:
            lock_file(self.lock)
            # Left by a backup, upload, Load or import cut off by a stop. The lock above keeps out any other copy
            # of the app, and a folder that cannot be removed never stops a start.
            for pattern in ('backups/*.pending', 'backups/.pokesim-backup-*', '.pokesim-verify-*', '.pokesim-import-*'):
                for path in self.root.glob(pattern):
                    with suppress(OSError):
                        shutil.rmtree(path, ignore_errors=True) if path.is_dir() and not path.is_symlink() else path.unlink()
            self.registry = Registry(self.root)
            self.auth = AuthStore(self.root)
            self.auth_mode = self.resolve_auth(auth)
            self.oidc = self.proxy = None
            self.trusted_proxies = []
            self.gateways = set()
            if self.auth_mode == 'accounts':
                from .providers import OIDC, ProxyAuth, default_gateways, proxy_networks
                self.oidc = OIDC.from_env(self.public_url)
                self.proxy = ProxyAuth.from_env()
                self.trusted_proxies = proxy_networks(os.environ.get('AUTH_TRUSTED_PROXIES', ''))
                self.gateways = default_gateways()
                # Kept in app.sqlite, which backups carry, so a restored copy asks for setup
                # again instead of opening without a login.
                self.registry.set_setting('accounts', True)
        except BaseException:
            for name in ('auth', 'registry'):
                if hasattr(self, name):
                    getattr(self, name).close()
            self.lock.close()
            raise
        self.setup_code = SetupCode()
        self.cli_token = None
        if self.auth_mode == 'accounts' and self.auth.setup_done():
            self.bind_library_owner()
        self.assets = Assets(self.registry, game_data_dir, reference_archive)
        # Rating a Red, Blue or Yellow trade in this process imports the Gen I tables, which load from
        # GAME_DATA_DIR or DATA_DIR/game-data. The image sets neither to a folder that holds them, so
        # this process reads them where the app keeps them, as its adventure and cable workers do.
        if 'GAME_DATA_DIR' not in os.environ and not (game_data.directory() / 'current.json').exists():
            os.environ['GAME_DATA_DIR'] = str(self.assets.game_data_dir)
        # That rating also reads the TMs each species learns from the cartridge at ROM_PATH. The image
        # names one it does not hold, so this process reads the library's own cartridge of the version
        # its game data is, as each adventure reads its own. A library without one rates by the HMs
        # alone, as a run without a cartridge does.
        if not config.ROM_PATH.is_file():
            versions = ('yellow',) if game_data.current_variant() == 'yellow' else ('red', 'blue')
            owned = [self.assets.root / 'roms' / row['id'] / 'rom.gb' for row in self.registry.roms()
                     if row['version'] in versions]
            config.ROM_PATH = next((path for path in owned if path.is_file()), config.ROM_PATH)
            if config.ROM_PATH.is_file():
                os.environ['ROM_PATH'] = str(config.ROM_PATH)
            else:
                os.environ.pop('ROM_PATH', None)
        self.supervisor = Supervisor(self.registry, self.assets, self.public_url,
                                     **({'child_factory': child_factory} if child_factory else {}))
        from .notifications import NotificationCenter
        self.notifications = NotificationCenter(self.registry, self.supervisor, self.public_url)
        self.maintenance = threading.RLock()
        self.cap_lock = threading.Lock()
        self.supervisor.admission = self.maintenance
        self.suspended = False
        self.closing = False
        self._closed = False
        self.tasks = set()
        # Background threads started off the event loop, which shutdown waits for.
        self.threads = set()
        self.sessions = {}
        self.session_lock = threading.Lock()
        from .coordinator import Coordinator
        self.coordinator = Coordinator(self)
        from .trade_builder import TradeBuilder
        self.builder = TradeBuilder(self)
        from .offers import TradeOffers
        self.offers = TradeOffers(self)
        from .watchdog import Watchdog
        self.watchdog = Watchdog(self)
        from .lease import Leases
        self.leases = Leases(self)

    @staticmethod
    def validate_adventure_settings(values):
        allowed = {'trainer_name', 'rival_name', 'speed', 'starter', 'policy', 'auto_start', 'seed', 'fast_text', 'battle_animations',
                   'autosave_seconds', 'keep_autosaves', 'stream_fps', 'viewer_only', 'league_rewards',
                   'mew_event', 'celebi_event', 'extra_store_items', 'fair_wild_dvs', 'legendary_return_steps', 'event_return_steps', 'mew_return_steps',
                   'fossil_preference', 'dojo_preference', 'event_retention_days', 'palette', 'randomizer', 'nicknames'}
        from ..runtime.settings import without_retired
        # A backup or an older library can still hold a retired setting, which is dropped.
        values = without_retired(values) if isinstance(values, dict) else values
        if not isinstance(values, dict) or not set(values) <= allowed:
            raise Conflict('Unsupported adventure settings')
        result = {'starter': 'random', 'policy': 'strategic', 'auto_start': False, **values}
        from .validation import validate_trainer_name
        for name in ('trainer_name', 'rival_name'):
            if name in result:
                result[name] = validate_trainer_name(result[name])
        if 'palette' in result:
            from .validation import validate_palette
            validate_palette(result['palette'])
        if 'speed' in result:
            from .validation import validate_speed
            validate_speed(result['speed'])
        from .validation import validate_starter
        validate_starter(result['starter'])
        if result['policy'] not in {'strategic', 'guided_random', 'smart_random'}:
            raise Conflict('Unknown adventure policy')
        for name in ('auto_start', 'fast_text', 'battle_animations', 'viewer_only', 'league_rewards', 'mew_event', 'celebi_event',
                     'extra_store_items', 'fair_wild_dvs'):
            if name in result and type(result[name]) is not bool:
                raise Conflict(f'{name} must be a boolean')
        from ..runtime.settings import PLAY_SETTINGS
        from .validation import validate_play_settings
        played = {name: result[name] for name in PLAY_SETTINGS if name in result}
        if played:
            validate_play_settings(played)
        # Off is stored as absent, so releases that predate the setting still open the adventure.
        if result.get('fair_wild_dvs') is False:
            del result['fair_wild_dvs']
        # Play settings at their default are stored as absent for the same reason.
        for name, default in PLAY_SETTINGS.items():
            if result.get(name, default) == default:
                result.pop(name, None)
        if 'randomizer' in result:
            from .validation import validate_randomizer
            result['randomizer'] = validate_randomizer(result['randomizer'])
            if not result['randomizer']:
                del result['randomizer']
        # Every notable event keeps a full save state beside its screenshot, which is about
        # 40 MB an hour, so an adventure needs a way to bound its own journal. Zero keeps all.
        for name, low, high in [('autosave_seconds', 1, 86400), ('keep_autosaves', 1, 10000),
                                ('event_return_steps', 0, 1000000000), ('mew_return_steps', 0, 1000000000),
                                ('stream_fps', 1, 60), ('legendary_return_steps', 0, 1000000000), ('event_retention_days', 0, 36500)]:
            if name in result and (type(result[name]) is not int or not low <= result[name] <= high):
                raise Conflict(f'{name} must be between {low} and {high}')
        for name, choices in {'fossil_preference': {'auto', 'helix', 'dome', 'amber'},
                              'dojo_preference': {'auto', 'hitmonlee', 'hitmonchan'}}.items():
            if name in result and (not isinstance(result[name], str) or result[name] not in choices):
                raise Conflict(f'Unknown {name}')
        if result.get('seed') is not None and type(result['seed']) is not int:
            raise Conflict('Seed must be an integer')
        return result

    def start_adventure(self, aid):
        try:
            self.check_available()
            with self.maintenance, self.supervisor._lock(aid):
                row = self.registry.adventure(aid)
                # Only the Start and Stop buttons come here. The rows are written while no worker holds the
                # adventure's database, after a stop and before a start.
                running = aid in getattr(self.supervisor, 'children', {})
                if row['desired_state'] == 'stopped':
                    if self.coordinator.reserved(aid):
                        return row
                    # The next start runs on its autopilot, so no Pause or Resume from this run follows it.
                    result = self.leases.stop_worker(aid, preserve_desired=True)
                    if running:
                        stall_truth.lifecycle(self.root / 'adventures' / aid, 'stop', 'owner')
                    return result
                self.supervisor.setup_retries.pop(aid, None)
                if not running:
                    stall_truth.lifecycle(self.root / 'adventures' / aid, 'start', 'owner')
            # The start takes its own locks, and it downloads data and boots the worker without the
            # maintenance lock, so a backup or another adventure's start never waits behind it.
            return self.supervisor.start(aid)
        except Exception as error:
            row = self.registry.adventure(aid)
            if row['desired_state'] == 'running':
                self.registry.transition(aid, 'failed', f'it did not start: {error}', error=str(error))
            raise

    def check_available(self):
        if self.suspended or self.closing:
            raise Conflict('PokeSim is saving, backing up, or shutting down')

    def running_caps(self):
        """The server-wide cap and the per-member cap on running adventures. None means no cap."""
        caps = self.registry.setting('running_caps', {})
        return {'server': caps.get('server'), 'member': caps.get('member')}

    @staticmethod
    def suggested_member_cap():
        """2 on a Pi or another arm64 machine with 4 GB of RAM or less, otherwise 4."""
        import platform
        import psutil
        small = platform.machine().lower() in {'aarch64', 'arm64', 'armv7l'} and psutil.virtual_memory().total <= 4 * 1024 ** 3
        return 2 if small else 4

    def check_running_cap(self, aid):
        """Refuse a start over a cap. Adventures already running are never stopped."""
        caps = self.running_caps()
        if self.registry.adventure(aid)['desired_state'] == 'running':
            return
        running = [row for row in self.registry.adventures()
                   if row['id'] != aid and not row['archived'] and row['desired_state'] == 'running']
        if caps['server'] is not None and len(running) >= caps['server']:
            raise CapReached(f'{len(running)} of {caps["server"]} adventures are running on this server. '
                             'Stop one before starting another')
        if caps['member'] is None or self.auth_mode != 'accounts':
            return
        owner = self.registry.adventure(aid).get('owner_id')
        user = self.auth.user(owner) if owner else None
        if user is None or user['role'] == 'admin':
            return
        mine = sum(row.get('owner_id') == owner for row in running)
        if mine >= caps['member']:
            raise CapReached(f'{user["display_name"]} has {mine} of {caps["member"]} adventures running. '
                             'Stop one before starting another')

    def start(self):
        self.announce_setup()
        self.watchdog.install()
        from .deletion import recover_deletions
        recover_deletions(self)
        from ..checkpoints import compress_event_states
        threading.Thread(target=compress_event_states, args=(self.root / 'adventures', self.maintenance),
                         kwargs={'stop': lambda: self.closing}, name='compress-event-states', daemon=True).start()
        self.coordinator.recover()
        for adventure in self.registry.adventures():
            if self.closing:
                return
            if (not adventure['archived'] and adventure['state'] != 'recovering'
                    and not self.registry.deleting(adventure['id'])
                    and (adventure['desired_state'] == 'running' or adventure['settings'].get('auto_start'))):
                try:
                    if adventure['desired_state'] != 'running':
                        # Started only because it starts with PokeSim, so it takes a place under the caps
                        # like any other start. One already running keeps its place.
                        with self.cap_lock:
                            try:
                                self.check_running_cap(adventure['id'])
                            except CapReached as error:
                                self.registry.transition(adventure['id'], 'stopped',
                                                         'it starts with PokeSim but the running cap is full',
                                                         error=str(error))
                                continue
                            self.registry.update(adventure['id'], desired_state='running')
                    stall_truth.lifecycle(self.root / 'adventures' / adventure['id'], 'start', 'boot')
                    try:
                        self.supervisor.start(adventure['id'])
                    except NotReady:
                        if self.closing:
                            raise
                        # A host still busy after a power cut can keep a worker from getting ready in
                        # time for minutes. The failed start stopped that worker and left the adventure
                        # failed, so it restarts later like a worker that exited, waiting twice as long
                        # after each start that is not ready. The other adventures start meanwhile.
                        # Any other error fails the adventure at once.
                        self.supervisor.schedule_restart(adventure['id'], 'it was not ready in time at startup')
                except Exception as error:
                    self.registry.transition(adventure['id'], 'failed', f'it did not start with PokeSim: {error}',
                                             error=str(error))
        self.supervisor.run_monitor()
        self.coordinator.start_scheduler()
        self.watchdog.run()
        if self.auth_mode == 'accounts':
            # An open Library has no trade offers, so offers stored before 0.5.0 stay as they are.
            self.offers.run()
            self.leases.run()
            threading.Thread(target=self.resume_orphans, name='resume-manual', daemon=True).start()

    def loop_problems(self):
        """Background loops whose thread died or whose heartbeat is too old, for /health/ready.

        A backup, a migration or an import holds the registry's lock until it ends, and the
        supervisor's monitor waits for that lock, so while one runs only a dead loop counts."""
        owners = (self.supervisor, self.coordinator, self.watchdog, getattr(self, 'offers', None),
                  getattr(self, 'leases', None))
        found = [getattr(owner, 'monitor', None) or getattr(owner, 'loop', None) for owner in owners]
        return loops.problems(found, held=self.suspended)

    def resume_orphans(self):
        """Leases do not survive a restart, so a worker still in manual mode goes back to the autopilot."""
        for aid in list(self.supervisor.children):
            if self.closing:
                return
            try:
                child = self.supervisor.child(aid)
                if child.request('GET', '/api/summary', timeout=5).get('manual_mode') and not self.leases.holder(aid):
                    child.request('POST', '/api/control', {'action': 'resume'}, timeout=5)
            except Exception:
                log.info('Could not check adventure %s for manual mode', aid, exc_info=True)

    def close(self):
        if self._closed:
            return
        self.closing = True
        self.watchdog.close()
        self.leases.close()
        self.offers.close()
        self.coordinator.close()
        errors = self.supervisor.close()
        if errors:
            log.error('Shutdown requires attention: %s', ', '.join(errors))
        self.registry.close()
        self.auth.close()
        self.lock.close()
        self._closed = True

    def background(self, function, *args):
        """Run `function` in a thread, which shutdown waits for.

        Callers run this after their changes are saved, so it never refuses. Off the event loop
        a thread of its own runs it, since a callback handed to a loop that is stopping is lost.
        """
        def call():
            try:
                function(*args)
            except Exception:
                log.exception('Background application operation failed')
            finally:
                self.threads.discard(threading.current_thread())
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            thread = threading.Thread(target=call, name='pokesim-background', daemon=True)
            self.threads.add(thread)
            thread.start()
            return None

        async def run():
            await asyncio.to_thread(call)
        task = asyncio.create_task(run())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def join_background(self, seconds=60):
        """Wait for the background threads, and any they start, for up to `seconds`."""
        deadline = time.monotonic() + seconds
        while self.threads and time.monotonic() < deadline:
            for thread in list(self.threads):
                thread.join(max(0, deadline - time.monotonic()))

    # Accounts ---------------------------------------------------------------------------
    def resolve_auth(self, requested):
        """none or accounts. With AUTH unset a Library stays open until it uses accounts.

        It uses accounts once it had them (an admin, or the setting a start with accounts keeps),
        or when the environment sets up a login: OpenID Connect, a trusted proxy or a first admin.
        """
        if requested == 'auto':
            requested = os.environ.get('AUTH', '').strip().lower() or 'auto'
        if requested in {'none', 'accounts'}:
            return requested
        if requested != 'auto':
            raise ValueError('AUTH must be none or accounts')
        # A first admin in the environment asks for accounts too, or bootstrap_admin finds nothing to set up.
        admin = os.environ.get('POKESIM_ADMIN_USER', '').strip() and os.environ.get('POKESIM_ADMIN_PASSWORD')
        configured = os.environ.get('OIDC_ISSUER') or os.environ.get('AUTH_PROXY_HEADER') or admin
        if configured or self.auth.setup_done() or self.registry.setting('accounts'):
            return 'accounts'
        return 'none'

    @property
    def needs_setup(self):
        return self.auth_mode == 'accounts' and not self.auth.setup_done()

    def open_notice(self):
        """Whether an open Library tells its visitors that anyone who reaches it controls PokeSim.

        Only a server that listens beyond its own machine says so, and only until an admin
        dismisses it. The desktop app and a server on 127.0.0.1 never do.
        """
        return not loopback(self.listen_host) and not self.registry.setting('open_notice_dismissed')

    def announce_setup(self):
        """Log a fresh one-time setup code while the Library has no admin."""
        if self.needs_setup:
            log.warning('PokeSim needs its first admin. Open %s/setup and enter this one-time code: %s',
                        self.public_url, self.setup_code.issue())

    def bootstrap_admin(self, username, password):
        """Create the first admin from POKESIM_ADMIN_USER and POKESIM_ADMIN_PASSWORD, so a
        server that nobody opens in a browser first does not wait on the setup page."""
        if not self.needs_setup or not username or not password:
            return None
        with self.auth.lock:
            user = self.auth.create_user(username, password, role='admin')
        self.bind_library_owner(user['id'])
        self.auth.audit('setup', user_id=user['id'], target='environment')
        log.info('Created the first admin %s from the environment', user['username'])
        return user

    def default_owner(self):
        return self.auth.library_owner()

    def bind_library_owner(self, uid=None):
        """Give adventures from before setup, and adventures of missing users, to the first admin.
        A library owner that was deleted is replaced by `uid`, or else the oldest admin."""
        owner = self.auth.rebind_library_owner(uid)
        if owner == LIBRARY_OWNER:
            return []
        # Under the registry's lock, so nobody new gets an adventure between the read of the users and the move.
        with self.registry.lock:
            moved = self.registry.rebind_owners(owner, {user['id'] for user in self.auth.users()})
        if moved:
            log.info('Gave %d adventures from before setup to the first admin', len(moved))
        return moved

    def issue_cli_token(self):
        """A token for `pokesim` commands on this machine. The file is readable only by its owner, and a
        command reads the whole old token or the whole new one, never an empty file."""
        token = secrets.token_urlsafe(32)
        # The staged file is mkstemp's, readable only by its owner, and the rename keeps that.
        CheckpointStore.atomic_write(self.root / 'cli.token', token.encode('ascii'))
        self.cli_token = token
        return token

    def cli_request(self, request):
        sent = request.headers.get(CLI_HEADER, '')
        return bool(self.cli_token and sent.isascii() and hmac.compare_digest(sent, self.cli_token))

    def open_user(self):
        """The user every request acts as when accounts are off."""
        return {'id': self.auth.library_owner(), 'username': 'owner', 'display_name': 'Library owner',
                'role': 'admin', 'can_create': True, 'disabled': False, 'placeholder': True}

    def proxy_user(self, name, role):
        """The user a trusted proxy names. It gets its own identity, never a local account's."""
        owns = False
        with self.auth.lock:
            user = self.auth.identity_user('proxy', 'header', name)
            if user is None:
                first = self.needs_setup
                user = self.auth.create_user(self.auth.free_username(name), role=role, display_name=name)
                self.auth.link_identity(user['id'], 'proxy', 'header', name)
                self.auth.audit('user.create', user_id=user['id'], target='proxy')
                # Setup is done from here on, so its route never binds the older adventures and ROMs. The first
                # admin is their owner before the lock is free, and gets them after it (AuthStore.lock).
                if first and role == 'admin':
                    self.auth.rebind_library_owner(user['id'])
                    owns = True
        if owns:
            self.bind_library_owner()
        # Only a real change rechecks, in the background, since this runs on every request.
        if user['role'] != role:
            from . import ownership
            try:
                user = ownership.change_user(self, user['id'], role=role, wait=False)
            except ValueError:
                log.warning('The proxy names %s as a member, but they are the last admin', name)
        return user

    def actor(self, request):
        """Who is behind this request. Under AUTH=none everyone is the admin, as before accounts."""
        if self.auth_mode == 'none':
            return Actor(self.open_user())
        user = None
        if self.proxy:
            named = self.proxy.identify(request)
            if named:
                user = self.proxy_user(*named)
        if user is None:
            session = self.auth.session(request.cookies.get(SESSION_COOKIE))
            # A proxy user's stored session only holds their CSRF token. Once the proxy stops naming
            # them, say after they leave its groups, the cookie lets nobody in.
            user = session['user'] if session and not session['proxied'] else None
        if user is None and self.cli_request(request):
            user = self.auth.user(self.auth.library_owner())
        if user is not None and user['disabled']:
            user = None
        share = self.auth.share(request.cookies.get(SHARE_COOKIE))
        return self.actor_for(user, share['adventure_id'] if share else None)

    def actor_for(self, user, share=None):
        grants = self.auth.grants_for(user['id']) if user and user['role'] != 'admin' else {}
        return Actor(user, grants, share)

    def fresh_actor(self, actor):
        """`actor` read again from the accounts, or None once that user is gone or disabled."""
        if self.auth_mode == 'none':
            return actor
        user = self.auth.user(actor.id) if actor.id else None
        if user is None or user['disabled']:
            return None
        return self.actor_for(user, actor.share)

    def browser_session(self, request, actor=None):
        """The session that holds this browser's CSRF token: a stored login or an anonymous one."""
        session_id = request.cookies.get(SESSION_COOKIE, '')
        if self.auth_mode == 'accounts':
            stored = self.auth.session(session_id)
            if stored is not None:
                # A proxy login wins over a stale session cookie of someone else.
                if actor is None or actor.id == stored['user_id']:
                    return stored
                return None
        with self.session_lock:
            session = self.sessions.get(session_id)
            if session and session['expires'] > time.time():
                return session
        return None

    @property
    def anonymous_seconds(self):
        """Without accounts this is the browser's whole session. With them it only lasts until a login."""
        return 86400 if self.auth_mode == 'none' else 3600

    def anonymous_session(self, role, address=None):
        """A new CSRF token for a browser with no login. A full table drops its oldest sessions, first
        those of the same address, so cookieless requests can never turn every new browser away."""
        session_id = secrets.token_urlsafe(32)
        now = time.time()
        current = {'csrf_token': secrets.token_urlsafe(32), 'role': role, 'expires': now + self.anonymous_seconds,
                   'address': address}
        with self.session_lock:
            # A dict keeps insertion order, so the first entries are the oldest.
            self.sessions = {key: value for key, value in self.sessions.items() if value['expires'] > now}
            same = [key for key, value in self.sessions.items() if value['address'] == address]
            for key in same[:max(0, len(same) - ANONYMOUS_PER_ADDRESS + 1)]:
                del self.sessions[key]
            while len(self.sessions) >= ANONYMOUS_SESSIONS:
                del self.sessions[next(iter(self.sessions))]
            self.sessions[session_id] = current
        return session_id, current

    def end_anonymous_session(self, request):
        with self.session_lock:
            self.sessions.pop(request.cookies.get(SESSION_COOKIE, ''), None)

    def set_session_cookie(self, response, raw, max_age):
        response.set_cookie(SESSION_COOKIE, raw, httponly=True, samesite='strict',
                            secure=self.public_url.startswith('https:'), max_age=max_age)

    def client_address(self, request):
        """The browser's address. Behind a proxy that AUTH_TRUSTED_PROXIES names, the one it forwards.

        Direct clients that Docker's port mapping NATs arrive from the default gateway, so a
        forwarded address from the gateway never counts, even inside a trusted network.
        """
        from .providers import forwarded_client, host_address
        peer = request.client.host if request.client else None
        networks = self.trusted_proxies
        if networks and host_address(peer) in self.gateways:
            networks = []
        return forwarded_client(peer, ','.join(request.headers.getlist('x-forwarded-for')), networks)


def create_app(manager, shutdown=lambda: None, stopping=lambda: False):
    @asynccontextmanager
    async def lifespan(app):
        manager.background(manager.start)
        try:
            yield
        finally:
            manager.closing = True
            manager.supervisor.closed.set()
            manager.assets.cancelled.set()
            await asyncio.to_thread(manager.coordinator.close)
            if manager.tasks:
                await asyncio.gather(*list(manager.tasks), return_exceptions=True)
            await asyncio.to_thread(manager.join_background)
            await asyncio.to_thread(manager.close)
            if app.state.children is not None:
                await app.state.children.aclose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.manager = manager
    # One pooled client for every proxied game request. Building a client loads a TLS
    # context, which alone cost 20 to 60 ms a request, and a fresh one reconnects each time.
    app.state.children = None

    @app.exception_handler(NotFound)
    async def not_found(request, error):
        return JSONResponse({'detail': str(error)}, status_code=404)

    @app.exception_handler(Conflict)
    @app.exception_handler(Refused)
    async def conflict(request, error):
        return JSONResponse({'detail': str(error)}, status_code=409)

    @app.exception_handler(ValueError)
    @app.exception_handler(KeyError)
    @app.exception_handler(RuntimeError)
    async def untyped(request, error):
        """A builtin error with no app type is a bug, so it is logged with its traceback and answered 500.

        The answer leaves the message out, since it was never written for the person who asked.
        The watchdog picks up the error record and alerts like any other unexpected error.
        """
        log.error('%s %s failed with a %s that has no app error type', request.method, request.url.path,
                  type(error).__name__, exc_info=error)
        return JSONResponse({'detail': UNEXPECTED}, status_code=500)

    @app.exception_handler(CoreBackendCapabilityError)
    async def unsupported(request, error):
        return JSONResponse({'detail': str(error)}, status_code=501)

    from .trade_builder import ViewOnlyError

    @app.exception_handler(ViewOnlyError)
    async def view_only(request, error):
        return JSONResponse({'detail': str(error)}, status_code=403)

    from .offers import Changed, LimitReached, NoLongerManaged, OwnerOnly
    from .ownership import NoLongerOwner, owned_by

    @app.exception_handler(NoLongerOwner)
    @app.exception_handler(NoLongerManaged)
    @app.exception_handler(OwnerOnly)
    async def owner_only(request, error):
        return JSONResponse({'detail': str(error)}, status_code=403)

    @app.exception_handler(LimitReached)
    async def too_many_offers(request, error):
        return JSONResponse({'detail': str(error)}, status_code=429)

    @app.exception_handler(Changed)
    async def offer_changed(request, error):
        return JSONResponse({'detail': str(error), 'changed': True, 'offer': error.offer}, status_code=409)

    @app.exception_handler(CapReached)
    async def cap_reached(request, error):
        return JSONResponse({'detail': str(error), 'cap': True}, status_code=409)

    # A browser that leaves while sending a body has gone, so there is no one to tell.
    @app.exception_handler(ClientDisconnect)
    async def departed(request, error):
        return Response(status_code=499)

    access = Access(app, manager)
    owner_of, save = access.owner_of, access.save

    # Compress text on the way out. Frames and portraits are already compressed, and
    # the live stream must reach the browser frame by frame.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6,
                       exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, 'multipart/x-mixed-replace'))

    app.mount('/static', StaticFiles(directory=pages.STATIC), name='static')

    @app.get('/', response_class=HTMLResponse)
    @app.get('/notifications', response_class=HTMLResponse)
    @app.get('/settings', response_class=HTMLResponse)
    def home(request: Request):
        from ..web.library import render_library
        return render_library(request.url.path.strip('/') or 'library')

    @app.get('/trade')
    @app.get('/trading')
    def retired_trade_page():
        # Trading lives inside each game now. Old library links land on the library.
        return RedirectResponse('/', status_code=308)

    @app.get('/health/live')
    def live():
        return {'ok': not manager.closing, 'application_id': manager.registry.application_id}

    # Neither check takes the registry's lock, which a backup holds until its archive is written.
    @app.get('/health/ready')
    def ready():
        body = {'ok': not manager.closing}
        problems = [] if manager.closing else manager.loop_problems()
        if problems:
            # A dead or frozen background loop means games stop being restarted or traded, so
            # the container health check sees it.
            return JSONResponse({**body, 'ok': False, 'problems': problems}, status_code=503)
        return body

    @app.get('/api/v1/session')
    def session(request: Request):
        actor = request.state.actor
        if manager.auth_mode == 'none':
            current = manager.browser_session(request)
            extra = {'auth': 'none', 'authenticated': True, 'user': None,
                     'setup_recommended': manager.open_notice()}
            if current is not None:
                return {'csrf_token': current['csrf_token'], 'role': current['role'], **extra}
            session_id, current = manager.anonymous_session('admin', manager.client_address(request))
            response = JSONResponse({'csrf_token': current['csrf_token'], 'role': current['role'], **extra})
            manager.set_session_cookie(response, session_id, manager.anonymous_seconds)
            return response
        from .accounts import session_payload
        current = manager.browser_session(request, actor)
        if actor.user is not None and (current is None or 'user_id' not in current):
            # A proxy or command line login gets a stored session to hold its CSRF token.
            raw, current = manager.auth.create_session(actor.id, manager.client_address(request),
                                                       request.headers.get('user-agent'))
            response = JSONResponse(session_payload(manager, actor, current))
            manager.set_session_cookie(response, raw, 14 * 86400)
            return response
        if current is not None:
            return session_payload(manager, actor, current)
        session_id, current = manager.anonymous_session(None, manager.client_address(request))
        response = JSONResponse(session_payload(manager, actor, current))
        manager.set_session_cookie(response, session_id, manager.anonymous_seconds)
        return response

    @app.post('/api/v1/open-notice/dismiss')
    def dismiss_open_notice():
        manager.registry.set_setting('open_notice_dismissed', True)
        return {'setup_recommended': manager.open_notice()}

    def api_reference(request):
        """The API reference is for admins. Without accounts it stays off unless API_DOCS turns it on.
        Everyone else gets the same 404 as for a path that does not exist."""
        from .providers import env_flag
        allowed = request.state.actor.admin if manager.auth_mode == 'accounts' else env_flag('API_DOCS')
        if not allowed:
            raise HTTPException(404, 'Not Found')
        return app.openapi()

    @app.get('/openapi.json', include_in_schema=False)
    def openapi_schema(request: Request):
        return api_reference(request)

    @app.get('/docs', include_in_schema=False, response_class=HTMLResponse)
    def api_docs(request: Request):
        from ..web.api_docs import render_api_docs
        return render_api_docs(api_reference(request), policy.ROUTE_ACTIONS)

    from .accounts import install as install_accounts
    install_accounts(app, manager)
    from . import inbox as inbox_module
    inbox_module.install(app, manager)

    def listed(row, actor):
        return {**row, 'resources': manager.supervisor.resources(row['id']), 'access': policy.adventure_role(actor, row)}

    def problems_for(actor, rows):
        """The watchdog's problems `actor` may read. `rows` are the adventures they can see."""
        attention = manager.watchdog.public()
        if actor.admin:
            return attention
        # Library problems are for admins. A member sees those of adventures they can watch.
        shown = {row['id'] for row in rows}
        return {**attention, 'problems': [problem for problem in attention['problems'] if problem['adventure_id'] in shown]}

    @app.get('/api/v1/adventures')
    def adventures(request: Request):
        actor = request.state.actor
        rows = policy.visible_adventures(actor, manager.registry.adventures())
        return {'adventures': [listed(row, actor) for row in rows], 'attention': problems_for(actor, rows),
                **inbox_module.summary(manager, actor)}

    @app.get('/api/v1/adventures/{aid}')
    def adventure(aid: str, request: Request):
        return listed(manager.registry.adventure(aid), request.state.actor)

    def shelf(request):
        """Whose adventures the Library shelf lists: a member's own under accounts, otherwise everyone's."""
        return owner_of(request) if manager.auth_mode == 'accounts' and not request.state.actor.admin else None

    @app.get('/api/v1/assets')
    def assets(request: Request):
        return {'roms': manager.registry.roms(), 'cartridges': manager.assets.cartridge_slots(shelf(request))}

    async def read_cartridge(request):
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > MAX_ROM:
                raise HTTPException(413, 'The cartridge file is too large. Game Boy ROMs are at most 2 MB, and a ZIP may be at most 4 MB.')
        await after_body(request)
        return bytes(raw)

    async def add_cartridge(request, slot=None):
        manager.check_available()
        raw = await read_cartridge(request)
        result = await asyncio.to_thread(manager.assets.add_cartridge, raw, slot, owner_of(request))
        manager.background(manager.assets.install_portraits_quietly, result.pop('raw'))
        return result

    @app.post('/api/v1/assets/rom')
    async def add_rom(request: Request):
        # Kept for scripts and older pages: the cartridge row, as before, plus where it went.
        result = await add_cartridge(request)
        return {**result['rom'], 'title': result['title'], 'message': result['message']}

    @app.get('/api/v1/cartridges')
    def cartridges(request: Request):
        from ..cartridges import supported_names
        # The new adventure form reads its cartridges here, and with them the server's default for animations.
        return {'slots': manager.assets.cartridge_slots(shelf(request)), 'supported': supported_names(),
                'battle_animations': config.BATTLE_ANIMATIONS}

    @app.post('/api/v1/cartridges')
    async def upload_cartridge(request: Request, slot: str | None = None):
        result = await add_cartridge(request, slot or None)
        return {**result, 'slots': manager.assets.cartridge_slots(shelf(request))}

    @app.delete('/api/v1/cartridges/{version}')
    def remove_cartridge(version: str, request: Request):
        manager.check_available()
        result = manager.assets.remove_cartridge(version)
        return {**result, 'slots': manager.assets.cartridge_slots(shelf(request))}

    @app.post('/api/v1/adventures')
    async def create(request: Request):
        manager.check_available()
        data = await json_body(request)
        settings = manager.validate_adventure_settings({
            'trainer_name': data.get('trainer_name', ''),
            'rival_name': data.get('rival_name', ''),
            'starter': data.get('starter', 'random'),
            'speed': data.get('speed', 1),
            'league_rewards': data.get('league_rewards', True),
            'mew_event': data.get('mew_event', True),
            'celebi_event': data.get('celebi_event', True),
            'extra_store_items': data.get('extra_store_items', True),
            **({'fair_wild_dvs': data['fair_wild_dvs']} if 'fair_wild_dvs' in data else {}),
            **({'nicknames': data['nicknames']} if 'nicknames' in data else {}),
            'battle_animations': data.get('battle_animations', config.BATTLE_ANIMATIONS),
            **({'randomizer': data['randomizer']} if data.get('randomizer') else {}),
            'legendary_return_steps': data.get('legendary_return_steps', 1000000),
            'event_return_steps': data.get('event_return_steps', 100000),
            'mew_return_steps': data.get('mew_return_steps', 1000000),
            'fossil_preference': data.get('fossil_preference', 'auto'),
            'dojo_preference': data.get('dojo_preference', 'auto'),
        })
        # The registry refuses a ROM that is not on the Library shelf.
        return await run_in_threadpool(save, request, lambda: manager.registry.create(
            data.get('name', ''), data.get('rom_id', ''), settings, data.get('request_id', identifier()), owner=owner_of(request)))

    @app.post('/api/v1/adventures/{aid}/start')
    async def start(aid: str, request: Request):
        manager.check_available()
        manager.registry.adventure(aid)
        data = await json_body(request)

        def write():
            if manager.registry.adventure(aid)['archived']:
                raise Conflict('Restore this adventure before starting')
            manager.check_running_cap(aid)
            accepted = manager.registry.request_lifecycle(aid, 'start', data.get('request_id', identifier()),
                                                          owner=owner_of(request))
            if accepted:
                manager.registry.transition(aid, 'starting', 'its owner pressed Start', error=None)
            return accepted

        def admit():
            # One start at a time passes the cap check, so two starts cannot both take the last place.
            with manager.cap_lock:
                return save(request, write)
        if await run_in_threadpool(admit):
            manager.background(manager.start_adventure, aid)
        return manager.registry.adventure(aid)

    @app.post('/api/v1/adventures/{aid}/stop')
    async def stop(aid: str, request: Request):
        manager.check_available()
        manager.registry.adventure(aid)
        data = await json_body(request)

        def write():
            """Ask for the stop, and say whether to carry it out now."""
            accepted = manager.registry.request_lifecycle(aid, 'stop', data.get('request_id', identifier()),
                                                          owner=owner_of(request))
            waits = accepted and manager.coordinator.reserved(aid)
            if waits:
                manager.registry.update(aid, summary={'message': 'Will stop after the pending trade is resolved'})
            return accepted and not waits
        if await run_in_threadpool(save, request, write):
            manager.background(manager.start_adventure, aid)
        return manager.registry.adventure(aid)

    @app.delete('/api/v1/adventures/{aid}')
    async def delete(aid: str, request: Request):
        from .deletion import delete_adventure
        data = await json_body(request)
        result = await asyncio.to_thread(delete_adventure, manager, aid, data.get('confirmation'),
                                         getattr(request.state, 'actor', None))
        manager.auth.forget_adventure(aid)
        return result

    @app.post('/api/v1/adventures/{aid}/archive')
    async def archive(aid: str, request: Request):
        from .deletion import write_archived
        manager.check_available()
        manager.registry.adventure(aid)
        refusal = 'Stop this adventure and resolve its trades before archiving'

        def write():
            if manager.coordinator.reserved(aid):
                raise Conflict(refusal)
            return manager.registry.update(aid, archived=True, desired_state='stopped')
        return await run_in_threadpool(write_archived, manager, aid, lambda: save(request, write), refusal)

    def changed_settings(adventure, changes):
        """The adventure's settings with the owner's ``changes``, or a Conflict that says what may not change."""
        from .validation import validate_generation_settings, validate_randomizer
        if not isinstance(changes, dict):
            raise Conflict('Settings must be an object')
        if {'trainer_name', 'rival_name'} & set(changes):
            raise Conflict('Trainer and rival names are chosen when creating an adventure')
        # The seed shapes the whole world, so changing it mid-adventure would contradict the save.
        if 'randomizer' in changes:
            if validate_randomizer(changes['randomizer']) != adventure['settings'].get('randomizer', ''):
                raise Conflict('The randomizer is chosen when creating an adventure')
            changes = {key: value for key, value in changes.items() if key != 'randomizer'}
        if adventure['state'] == 'running' and set(changes) - {'auto_start', 'speed', 'palette', 'fair_wild_dvs'}:
            raise Conflict('Stop the adventure before changing these settings')
        settings = manager.validate_adventure_settings({**adventure['settings'], **changes})
        validate_generation_settings(settings, adventure['version'])
        return settings

    @app.patch('/api/v1/adventures/{aid}')
    async def edit(aid: str, request: Request):
        manager.check_available()
        data = await json_body(request)
        if set(data) - {'name', 'settings', 'archived'}:
            raise Conflict('Unsupported adventure changes')
        stopped = 'Archive state can only change while stopped'

        def write():
            adventure = manager.registry.adventure(aid)
            if manager.coordinator.reserved(aid):
                raise Conflict('Settings are frozen until the trade is resolved')
            values = {}
            if 'name' in data:
                name = str(data['name']).strip()
                if not 1 <= len(name) <= 120:
                    raise Conflict('Choose a name of 1 to 120 characters')
                values['name'] = name
            if 'archived' in data:
                if type(data['archived']) is not bool or adventure['state'] not in {'stopped', 'failed'}:
                    raise Conflict(stopped)
                values['archived'] = data['archived']
            if 'settings' in data:
                values['settings'] = changed_settings(adventure, data['settings'])
            return manager.registry.update(aid, **values) if values else adventure
        if 'archived' in data:
            from .deletion import write_archived
            result = await run_in_threadpool(write_archived, manager, aid, lambda: save(request, write), stopped)
        else:
            result = await run_in_threadpool(save, request, write)
        if 'speed' in data.get('settings', {}):
            result['pace_pending'] = await asyncio.to_thread(manager.supervisor.push_speed, aid)
        if 'palette' in data.get('settings', {}):
            result['palette_pending'] = await asyncio.to_thread(manager.supervisor.push_palette, aid)
        if 'fair_wild_dvs' in data.get('settings', {}):
            result['fair_wild_dvs_pending'] = await asyncio.to_thread(manager.supervisor.push_fair_wild_dvs, aid)
        return result

    def save_settings(request, aid, changes):
        """Save already checked ``changes`` to the settings of an adventure no trade holds."""
        def write():
            adventure = manager.registry.adventure(aid)
            if manager.coordinator.reserved(aid):
                raise Conflict('Settings are frozen until the trade is resolved')
            return manager.registry.update(
                aid, settings=manager.validate_adventure_settings({**adventure['settings'], **changes}))
        return save(request, write)

    @app.patch('/api/v1/adventures/{aid}/play')
    async def edit_play(aid: str, request: Request):
        """Change how the bot plays. Running or stopped, the change is saved and a running game gets it live."""
        manager.check_available()
        from .validation import validate_play_settings
        changes = validate_play_settings(await json_body(request))
        result = await run_in_threadpool(save_settings, request, aid, changes)
        result['play_pending'] = await asyncio.to_thread(manager.supervisor.push_play, aid)
        return result

    @app.patch('/api/v1/adventures/{aid}/speed')
    async def edit_speed(aid: str, request: Request):
        """Change the simulation speed, which a manager may as well as the owner. A running game gets it live."""
        manager.check_available()
        data = await json_body(request)
        if set(data) != {'speed'}:
            raise Conflict('Send the speed only')
        result = await run_in_threadpool(save_settings, request, aid, data)
        result['pace_pending'] = await asyncio.to_thread(manager.supervisor.push_speed, aid)
        return result

    @app.get('/api/v1/settings')
    def settings(request: Request):
        from ..nicknames import nickname_defaults, nickname_catalog, saved_parts
        parts = {**nickname_defaults(), **saved_parts(manager.registry)}
        # Where the library lives on disk, and which commits run it, are for the person who runs the server.
        place = {'data_dir': str(manager.root), 'app_revision': build_info()['revision'],
                 'pages_revision': pages.pages_revision()} if request.state.actor.admin else {}
        return {**place, **parts, 'nickname_catalog': nickname_catalog(parts)}

    @app.patch('/api/v1/settings')
    async def set_settings(request: Request):
        manager.check_available()
        from ..nicknames import nickname_defaults, save_parts, saved_parts
        from .validation import validate_parts
        changes = validate_parts(await json_body(request))
        await run_in_threadpool(save, request, lambda: save_parts(manager.registry, validate_parts(
            {**nickname_defaults(), **saved_parts(manager.registry), **changes})))
        pending = await asyncio.to_thread(manager.supervisor.update_nicknames)
        return {**settings(request), 'pending': pending}

    @app.get('/api/v1/portraits')
    def portraits():
        return manager.assets.portraits.status()

    @app.post('/api/v1/portraits/community')
    def install_portraits():
        manager.check_available()
        if manager.assets.portraits.begin():
            manager.background(manager.assets.portraits.install)
        return portraits()

    @app.post('/api/v1/portraits/default')
    def restore_portraits():
        manager.check_available()
        manager.assets.portraits.restore()
        return portraits()

    @app.get('/api/v1/portraits/preview/{dex}.png')
    def portrait_preview(dex: int):
        path = manager.assets.portraits.path(dex, preview=True)
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, media_type='image/png')

    @app.get('/api/v1/item-artwork')
    def item_artwork():
        return manager.assets.item_artwork.status()

    @app.post('/api/v1/item-artwork/install')
    def install_item_artwork():
        manager.check_available()
        if manager.assets.item_artwork.begin():
            manager.background(manager.assets.item_artwork.install)
        return item_artwork()

    @app.post('/api/v1/item-artwork/default')
    def hide_item_artwork():
        manager.check_available()
        manager.assets.item_artwork.restore()
        return item_artwork()

    @app.get('/api/v1/item-artwork/images/{item}.png')
    def item_image(item: int):
        path = manager.assets.item_artwork.path(item)
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, media_type='image/png')

    @app.get('/api/v1/watchdog')
    def watchdog(request: Request):
        actor = request.state.actor
        return problems_for(actor, policy.visible_adventures(actor, manager.registry.adventures()))

    @app.patch('/api/v1/watchdog')
    async def set_watchdog(request: Request):
        manager.check_available()
        data = await json_body(request)
        if not isinstance(data, dict) or set(data) != {'enabled'}:
            raise HTTPException(422, 'Send {"enabled": true} or {"enabled": false}')
        try:
            return await asyncio.to_thread(manager.watchdog.set_enabled, data['enabled'])
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @app.get('/api/v1/running-caps')
    def running_caps(request: Request):
        running = [row for row in manager.registry.adventures()
                   if not row['archived'] and row['desired_state'] == 'running']
        mine = sum(row.get('owner_id') == request.state.actor.id for row in running)
        return {**manager.running_caps(), 'running': len(running), 'mine': mine,
                'suggested_member': manager.suggested_member_cap(),
                'can_change': can(request.state.actor, 'library.settings')}

    @app.put('/api/v1/running-caps')
    async def set_running_caps(request: Request):
        manager.check_available()
        data = await json_body(request)
        if not isinstance(data, dict) or not data or set(data) - {'server', 'member'}:
            raise HTTPException(422, 'Send server, member or both')
        for value in data.values():
            if value is not None and (type(value) is not int or not 1 <= value <= 1000):
                raise HTTPException(422, 'A cap is a whole number from 1 to 1000, or null for no cap')

        def write():
            manager.registry.set_setting('running_caps', {**manager.running_caps(), **data})
            manager.auth.audit('caps.update', user_id=request.state.actor.id, target=json.dumps(data, sort_keys=True))
            return running_caps(request)
        return await run_in_threadpool(save, request, write)

    @app.get('/api/v1/notifications')
    def notifications():
        return manager.notifications.public()

    @app.patch('/api/v1/notifications')
    async def set_notifications(request: Request):
        manager.check_available()
        data = await json_body(request)
        pending = await asyncio.to_thread(manager.notifications.update, data)
        return {**manager.notifications.public(), 'pending': pending}

    @app.post('/api/v1/notifications/test')
    async def test_notification(request: Request):
        data = await json_body(request)
        return await asyncio.to_thread(manager.notifications.test, data)

    @app.post('/api/v1/notifications/integrations')
    async def add_notification_integration(request: Request):
        manager.check_available()
        data = await json_body(request)
        pending = await asyncio.to_thread(manager.notifications.save_integration, data)
        return {**manager.notifications.public(), 'pending': pending}

    @app.patch('/api/v1/notifications/integrations/{integration_id}')
    async def edit_notification_integration(integration_id: str, request: Request):
        manager.check_available()
        data = await json_body(request)
        pending = await asyncio.to_thread(manager.notifications.save_integration, data, integration_id)
        return {**manager.notifications.public(), 'pending': pending}

    @app.delete('/api/v1/notifications/integrations/{integration_id}')
    async def remove_notification_integration(integration_id: str):
        manager.check_available()
        pending = await asyncio.to_thread(manager.notifications.delete_integration, integration_id)
        return {**manager.notifications.public(), 'pending': pending}

    @app.post('/api/v1/notifications/integrations/{integration_id}/test')
    async def test_notification_integration(integration_id: str, request: Request):
        data = await json_body(request)
        return await asyncio.to_thread(manager.notifications.test, data, integration_id)

    def require(request, action, *aids):
        """Refuse unless this person may do `action` on every adventure named. Trades with
        someone else's adventure go through trade offers."""
        actor = request.state.actor
        if actor.admin:
            return
        for aid in aids:
            try:
                row = manager.registry.adventure(validate_id(aid))
            except (KeyError, ValueError, TypeError):
                raise HTTPException(404, 'Adventure not found') from None
            if not can(actor, 'adventure.watch', row):
                raise HTTPException(404, 'Adventure not found')
            if not can(actor, action, row):
                raise HTTPException(403, 'You cannot trade for this adventure. Send its owner an offer instead'
                                    if action == 'adventure.own' else 'You cannot trade for this adventure')

    def owned_ids(request):
        """The adventures this person owns, or None for an admin, who sees every one."""
        actor = request.state.actor
        if actor.admin:
            return None
        return {row['id'] for row in manager.registry.adventures() if can(actor, 'adventure.own', row)}

    def trade_participants(tid):
        try:
            return manager.registry.transaction(validate_id(tid))['plan']['participants']
        except (KeyError, ValueError):
            raise HTTPException(404, 'Trade not found') from None

    @app.get('/api/v1/interactions')
    def interactions(request: Request):
        status = manager.coordinator.status()
        owned = owned_ids(request)
        if owned is None:
            return status
        mine = lambda row: bool({row['left_id'], row['right_id']} & owned)  # noqa: E731
        return {**status, 'participants': [aid for aid in status['participants'] if aid in owned],
                **{key: [row for row in status[key] if mine(row)] for key in ('active', 'history', 'recent_failures', 'queued')},
                'attention': None, 'message': None}

    @app.post('/api/v1/interactions/trades')
    async def trade(request: Request):
        manager.check_available()
        data = await json_body(request)
        require(request, 'adventure.own', data.get('left_id'), data.get('right_id'))
        row = await asyncio.to_thread(manager.coordinator.propose, data, request.state.actor)
        manager.background(manager.coordinator.execute, row['id'])
        return row

    # Trade builder: the owner picks a Pokémon in two of their adventures and trades them.
    @app.get('/api/v1/interactions/trade-builder/targets')
    async def trade_builder_targets(request: Request, from_id: str, from_key: str | None = None):
        await run_in_threadpool(require, request, 'adventure.own', from_id)
        owned = await run_in_threadpool(owned_ids, request)
        limit = {} if owned is None else {'visible': owned}
        return await asyncio.to_thread(manager.builder.targets, validate_id(from_id), from_key, **limit)

    @app.get('/api/v1/interactions/trade-builder/limits')
    async def trade_builder_limits(request: Request, from_id: str, from_key: str, to_id: str):
        await run_in_threadpool(require, request, 'adventure.own', from_id, to_id)
        return await asyncio.to_thread(manager.builder.limits, validate_id(from_id), from_key, validate_id(to_id))

    @app.get('/api/v1/interactions/trade-builder/pokemon')
    async def trade_builder_pokemon(request: Request, adventure_id: str):
        await run_in_threadpool(require, request, 'adventure.own', adventure_id)
        return await asyncio.to_thread(manager.builder.pokemon, validate_id(adventure_id))

    @app.post('/api/v1/interactions/trade-builder')
    async def create_built_trade(request: Request):
        manager.check_available()
        data = await json_body(request)
        await run_in_threadpool(require, request, 'adventure.own', data.get('from_id'), data.get('to_id'))
        trade = await asyncio.to_thread(manager.builder.create, data, request.state.actor)
        manager.background(manager.coordinator.drain_manual)
        return trade

    @app.post('/api/v1/interactions/trade-builder/{mid}/cancel')
    async def cancel_built_trade(mid: str, request: Request):
        def cancel():
            queued = manager.coordinator.manual_status(validate_id(mid))
            require(request, 'adventure.own', queued['left_id'], queued['right_id'])
            return manager.builder.cancel(mid)
        return await asyncio.to_thread(cancel)

    # Trade offers: one adventure asks another, often someone else's, for a trade. Accepting queues a manual trade.
    def open_to_offers(request, aid):
        """Refuse unless this person manages the adventure, or it is shared with them and its owner
        takes offers for it. Open to offers never shows an adventure to someone it is not shared with."""
        actor = request.state.actor
        try:
            row = manager.registry.adventure(validate_id(aid))
        except (KeyError, ValueError, TypeError):
            raise HTTPException(404, 'Adventure not found') from None
        if actor.admin or can(actor, 'adventure.manage', row):
            return row
        if not can(actor, 'adventure.watch', row):
            raise HTTPException(404, 'Adventure not found')
        if not row['archived'] and trade_settings.get(manager.registry, row['id'])['open_to_offers']:
            return row
        raise HTTPException(403, 'This adventure does not take trade offers')

    def offer_targets(request, from_id, from_key):
        actor = request.state.actor
        sender = manager.registry.adventure(from_id)
        games = [row for row in manager.registry.adventures() if not row['archived']]
        settings = None if actor.admin else trade_settings.many(manager.registry, [row['id'] for row in games])
        visible = None if actor.admin else {
            row['id'] for row in games if can(actor, 'adventure.manage', row)
            or (can(actor, 'adventure.watch', row) and settings[row['id']]['open_to_offers'])}
        result = manager.offers.targets(from_id, from_key, **({} if visible is None else {'visible': visible}))
        rows = {row['id']: row for row in games}
        names = {}
        for target in result['adventures']:
            game = rows.get(target['id']) or {}
            # Trading between two of your own adventures goes through the trade builder, without an offer.
            target['offer'] = not (can(actor, 'adventure.own', sender) and can(actor, 'adventure.own', game))
            target['owner_name'] = manager.offers._owner_name(game, names)
        return result

    def offer_side(request, oid, side):
        offer = manager.registry.trade_offer(validate_id(oid))
        require(request, 'adventure.manage', offer[side])
        return offer

    def with_accounts(route):
        """Register an offer route only on a Library with accounts. An offer goes to another person,
        so an open Library has none. The picker reads (targets, limits, pokemon) serve Make a
        trade in both modes."""
        return route if manager.auth_mode == 'accounts' else (lambda handler: handler)

    @with_accounts(app.get('/api/v1/interactions/trade-offers'))
    async def trade_offers(request: Request, adventure_id: str):
        await run_in_threadpool(require, request, 'adventure.manage', adventure_id)
        return await asyncio.to_thread(manager.offers.for_adventure, validate_id(adventure_id))

    @app.get('/api/v1/interactions/trade-offers/targets')
    async def trade_offer_targets(request: Request, from_id: str, from_key: str | None = None):
        await run_in_threadpool(require, request, 'adventure.manage', from_id)
        return await asyncio.to_thread(offer_targets, request, validate_id(from_id), from_key)

    @app.get('/api/v1/interactions/trade-offers/limits')
    async def trade_offer_limits(request: Request, from_id: str, from_key: str, to_id: str):
        await run_in_threadpool(require, request, 'adventure.manage', from_id)
        await run_in_threadpool(open_to_offers, request, to_id)
        return await asyncio.to_thread(manager.offers.limits, validate_id(from_id), from_key, validate_id(to_id))

    @app.get('/api/v1/interactions/trade-offers/pokemon')
    async def trade_offer_pokemon(request: Request, adventure_id: str):
        await run_in_threadpool(open_to_offers, request, adventure_id)
        return await asyncio.to_thread(manager.offers.pokemon, validate_id(adventure_id))

    @with_accounts(app.post('/api/v1/interactions/trade-offers'))
    async def create_trade_offer(request: Request):
        manager.check_available()
        data = await json_body(request)
        await run_in_threadpool(require, request, 'adventure.manage', data.get('from_id'))
        await run_in_threadpool(open_to_offers, request, data.get('to_id'))
        offer = await asyncio.to_thread(manager.offers.create, data, request.state.actor)
        if offer['status'] == 'accepted':
            manager.background(manager.coordinator.drain_manual)
        return offer

    @with_accounts(app.get('/api/v1/interactions/trade-offers/{oid}'))
    async def trade_offer(oid: str, request: Request):
        def read():
            offer = manager.registry.trade_offer(validate_id(oid))
            try:
                require(request, 'adventure.manage', offer['from_id'])
            except HTTPException:
                require(request, 'adventure.manage', offer['to_id'])
            return manager.offers.status(oid)
        return await asyncio.to_thread(read)

    @with_accounts(app.post('/api/v1/interactions/trade-offers/{oid}/accept'))
    async def accept_trade_offer(oid: str, request: Request):
        manager.check_available()
        data = await json_body(request)
        if set(data) - {'to_key', 'confirm'} or not isinstance(data.get('confirm', False), bool):
            raise HTTPException(400, 'Send to_key and confirm only')
        await run_in_threadpool(offer_side, request, oid, 'to_id')
        offer = await asyncio.to_thread(manager.offers.accept, oid, request.state.actor, data.get('to_key'),
                                        data.get('confirm', False))
        if offer['status'] == 'accepted':
            manager.background(manager.coordinator.drain_manual)
        return offer

    @with_accounts(app.post('/api/v1/interactions/trade-offers/{oid}/decline'))
    async def decline_trade_offer(oid: str, request: Request):
        await run_in_threadpool(offer_side, request, oid, 'to_id')
        return await asyncio.to_thread(manager.offers.decline, oid, request.state.actor)

    @with_accounts(app.post('/api/v1/interactions/trade-offers/{oid}/cancel'))
    async def cancel_trade_offer(oid: str, request: Request):
        await run_in_threadpool(offer_side, request, oid, 'from_id')
        return await asyncio.to_thread(manager.offers.withdraw, oid)

    # Automatic trading settings: on or off, per adventure.
    @app.get('/api/v1/interactions/auto-settings')
    async def auto_settings(request: Request, adventure_id: str):
        await run_in_threadpool(require, request, 'adventure.watch', adventure_id)

        def read():
            aid = validate_id(adventure_id)
            # Only the owner changes these switches. The page hides them from everyone else.
            return {**auto_settings_public(aid), 'can_change': can(request.state.actor, 'adventure.own', manager.registry.adventure(aid))}
        return await asyncio.to_thread(read)

    @app.put('/api/v1/interactions/auto-settings')
    async def set_auto_settings(adventure_id: str, request: Request):
        manager.check_available()
        await run_in_threadpool(require, request, 'adventure.own', adventure_id)
        aid = validate_id(adventure_id)
        data = await json_body(request)
        if not data or set(data) - set(trade_settings.SWITCHES):
            raise HTTPException(400, 'Send enabled, open_to_offers or across_owners')

        def write():
            if manager.builder.viewer_only(aid):
                raise HTTPException(403, 'This adventure is view-only')
            # Ownership is read again under the guard a transfer holds, which resets these switches,
            # so an old owner's request that was still sending its body cannot turn them back on.
            with owned_by(manager, request.state.actor, (aid,)):
                try:
                    trade_settings.update(manager.registry, aid, **data)
                except ValueError as error:
                    raise HTTPException(400, str(error)) from error
            return auto_settings_public(aid)
        return await asyncio.to_thread(write)

    def auto_settings_public(aid):
        manager.registry.adventure(aid)
        return {'adventure_id': aid, **trade_settings.get(manager.registry, aid),
                'viewer_only': manager.builder.viewer_only(aid)}

    @app.post('/api/v1/interactions/{tid}/cancel')
    async def cancel(tid: str, request: Request):
        if not request.state.actor.admin:
            await run_in_threadpool(lambda: require(request, 'adventure.own', *trade_participants(tid)))
        return await asyncio.to_thread(manager.coordinator.cancel, tid)

    @app.post('/api/v1/interactions/{tid}/recover')
    async def recover(tid: str, request: Request):
        if not request.state.actor.admin:
            await run_in_threadpool(lambda: require(request, 'adventure.own', *trade_participants(tid)))
        manager.registry.transaction(tid)
        manager.background(manager.coordinator.recover_one, tid)
        return manager.registry.transaction(tid)

    @app.get('/api/v1/backups')
    def backups():
        directory = manager.root / 'backups'
        rows = []
        for path in directory.glob('*.zip'):
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            rows.append({'id': path.stem, 'path': str(path), 'created_at': stat.st_mtime,
                         'size_bytes': stat.st_size})
        return {'backups': sorted(rows, key=lambda row: (row['created_at'], row['id']), reverse=True)}

    @app.delete('/api/v1/backups/{bid}')
    def delete_backup(bid: str):
        validate_id(bid)
        (manager.root / 'backups' / (bid + '.zip')).unlink(missing_ok=True)
        return {'deleted': bid}

    @app.post('/api/v1/backups')
    async def backup():
        from .backup import create_backup
        return await asyncio.to_thread(create_backup, manager)

    @app.get('/api/v1/backups/{bid}/download')
    def download_backup(bid: str):
        validate_id(bid)
        path = manager.root / 'backups' / (bid + '.zip')
        if not path.is_file():
            raise HTTPException(404, 'Backup not found')
        return FileResponse(path, filename='pokesim-' + bid + '.zip')

    def backup_path(bid):
        validate_id(bid)
        path = manager.root / 'backups' / (bid + '.zip')
        if not path.is_file():
            raise HTTPException(404, 'Backup not found')
        return path

    @app.get('/api/v1/backups/{bid}/inspect')
    def inspect_saved_backup(bid: str):
        from .backup import inspect_backup
        return inspect_backup(manager, backup_path(bid))

    @app.post('/api/v1/backups/upload')
    async def upload_backup(request: Request):
        from .backup import FREE_RESERVE, MAX_EXPANDED, inspect_backup, size_text
        manager.check_available()
        directory = manager.root / 'backups'
        directory.mkdir(exist_ok=True)
        bid = identifier()
        pending = directory / (bid + '.pending')
        try:
            total = 0
            with pending.open('xb') as output:
                async for chunk in request.stream():
                    total += len(chunk)
                    # The same bound create_backup keeps, so any backup this app wrote uploads.
                    if total > MAX_EXPANDED:
                        raise HTTPException(413, f'Backup upload exceeds {size_text(MAX_EXPANDED)}')
                    if shutil.disk_usage(directory).free - len(chunk) < FREE_RESERVE:
                        raise HTTPException(507, 'Not enough free disk space for this backup')
                    output.write(chunk)
            await after_body(request)
            result = await asyncio.to_thread(inspect_backup, manager, pending)
            os.utime(pending, (time.time(), result['created_at']))
            pending.replace(directory / (bid + '.zip'))
            return {'id': bid, **result}
        finally:
            pending.unlink(missing_ok=True)

    @app.post('/api/v1/backups/{bid}/load')
    async def load_saved_backup(bid: str, request: Request):
        from .backup import load_backup_adventure
        values = await json_body(request)
        return await asyncio.to_thread(load_backup_adventure, manager, backup_path(bid),
                                       values.get('adventure_id'), values.get('name'), values.get('request_id'),
                                       owner=owner_of(request))

    @app.post('/api/v1/imports')
    async def import_data(request: Request):
        from .migration import import_archive
        manager.check_available()
        imports = manager.root / 'imports'
        imports.mkdir(exist_ok=True)
        path = imports / (identifier() + '.zip')
        try:
            total = 0
            with path.open('xb') as output:
                async for chunk in request.stream():
                    total += len(chunk)
                    if total > 512 * 1024**2:
                        raise HTTPException(413, 'Import archive exceeds 512 MB')
                    output.write(chunk)
            await after_body(request)
            return await asyncio.to_thread(import_archive, manager, path, owner=owner_of(request))
        finally:
            path.unlink(missing_ok=True)

    @app.post('/api/v1/shutdown')
    def quit_app():
        return JSONResponse({'ok': True}, background=BackgroundTask(shutdown))

    games.install(app, manager, stopping)
    return app


def configure_logging(root):
    """Windowed bundles have no console streams, including during Uvicorn setup."""
    root = Path(root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None:
        sys.stdout = (root / 'manager-output.log').open('a', encoding='utf-8')
    if sys.stderr is None:
        sys.stderr = (root / 'manager-errors.log').open('a', encoding='utf-8')
    formatter = logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s')
    logging.basicConfig(level=logging.INFO, format=formatter._fmt)
    handler = RotatingFileHandler(root / 'manager.log', maxBytes=2_000_000,
                                  backupCount=3, encoding='utf-8')
    handler.setFormatter(formatter)
    logging.getLogger().addHandler(handler)
    return handler


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog='pokesim',
        description='Run one PokeSim application with multiple adventures',
        epilog='Commands: adventures (list, create, start, stop), import, import-pair, backup, '
               'restore, admin, desktop, legacy. Each takes its own --help, for example '
               '"pokesim adventures create --help". Running pokesim with no command serves the library.')
    parser.add_argument('--desktop', action='store_true')
    parser.add_argument('--data-dir', type=Path)
    parser.add_argument('--host')
    parser.add_argument('--port', type=int)
    parser.add_argument('--public-url')
    parser.add_argument('--game-data-dir', type=Path)
    parser.add_argument('--reference-archive', type=Path)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args(argv)
    root = args.data_dir or (user_directory() / 'library' if args.desktop else Path(os.environ.get('POKESIM_APP_DIR', 'pokesim-app')))
    host = args.host or ('127.0.0.1' if args.desktop else os.environ.get('HOST', '127.0.0.1'))
    port = args.port if args.port is not None else (0 if args.desktop else int(os.environ.get('PORT', '8000')))
    configure_logging(root)
    logging.getLogger('httpx').setLevel(logging.WARNING)
    import uvicorn
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if os.name == 'nt':
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # Accepted sockets inherit this. Without it every response on a reused
        # connection waits out a 40 ms delayed acknowledgement before its body is sent.
        listener.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        listener.bind((host, port))
        listener.listen(128)
        actual_port = listener.getsockname()[1]
        browser_host = '127.0.0.1' if host in {'0.0.0.0', '::'} else host
        public_url = args.public_url or os.environ.get('PUBLIC_URL') or f'http://{browser_host}:{actual_port}'
        # The desktop app serves one person on their own machine, so it opens without a login
        # unless AUTH asks for one. A server decides from its library (see resolve_auth).
        auth = 'none' if args.desktop and not os.environ.get('AUTH') else 'auto'
        try:
            manager = Manager(root, public_url, game_data_dir=args.game_data_dir,
                              reference_archive=args.reference_archive, auth=auth)
        except BlockingIOError:
            identity = json.loads((root / 'manager.json').read_text(encoding='utf-8'))
            if args.desktop and not args.no_browser:
                webbrowser.open(identity['url'])
            return
        manager.listen_host = host
        # Commands on this machine connect to local_url. PUBLIC_URL can name a published container
        # port or a proxy, which this process does not listen on.
        identity = {'url': public_url, 'local_url': f'http://{browser_host}:{actual_port}',
                    'application_id': manager.registry.application_id}
        CheckpointStore.atomic_write(manager.root / 'manager.json', json.dumps(identity).encode())
        manager.bootstrap_admin(os.environ.get('POKESIM_ADMIN_USER', '').strip(), os.environ.get('POKESIM_ADMIN_PASSWORD', ''))
        manager.issue_cli_token()
        server = None
        app = create_app(manager, shutdown=lambda: setattr(server, 'should_exit', True),
                         stopping=lambda: server.should_exit)
        # Forwarded addresses are read only from proxies that AUTH_TRUSTED_PROXIES names
        # (see client_address), never from whoever connects.
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=actual_port, proxy_headers=False,
                                             loop='asyncio', log_level='warning', timeout_graceful_shutdown=60))
        if args.desktop and not args.no_browser:
            def open_browser():
                for _ in range(200):
                    if server.started:
                        webbrowser.open(public_url)
                        return
                    time.sleep(0.05)
            threading.Thread(target=open_browser, daemon=True).start()
        log.info('PokeSim library: %s', public_url)
        config.warn_removed_trading(log)
        try:
            server.run(sockets=[listener])
        finally:
            manager.close()


if __name__ == '__main__':
    main()
