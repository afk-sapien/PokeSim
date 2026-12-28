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
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware
from starlette.background import BackgroundTask

from .. import config, game_data, stall_truth
from ..checkpoints import CheckpointStore
from ..desktop_setup import user_directory
from ..platform_io import SERVER_LOOP, lock_file
from ..web import pages
from ..web.security import public_origin
from .access import Access
from .assets import Assets
from .auth import AuthStore, SetupCode
from . import adventure_routes, backup_routes, error_answers, games, loops, policy, settings_routes, trade_routes
from .errors import CapReached, Conflict, NotReady
from .policy import Actor
from .registry import LIBRARY_OWNER, Registry
from .supervisor import Supervisor

log = logging.getLogger(__name__)
# Browsers with no login.
ANONYMOUS_PER_ADDRESS = 16
ANONYMOUS_SESSIONS = 1024
CLI_HEADER = 'x-pokesim-cli-token'
SESSION_COOKIE = 'pokesim_session'
SHARE_COOKIE = 'pokesim_share'


def loopback(host):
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
        # run() sets the real one. The open notice reads it.
        self.listen_host = '127.0.0.1'
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = (self.root / 'application.lock').open('a+b')
        try:
            lock_file(self.lock)
            # Left by a backup, upload, Load or import cut off by a stop. Safe only under the lock above, which
            # keeps out any other copy of the app.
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
        # Rating a Gen I trade in this process loads the Gen I tables from GAME_DATA_DIR or
        # DATA_DIR/game-data, and the image sets neither to a folder that holds them.
        if 'GAME_DATA_DIR' not in os.environ and not (game_data.directory() / 'current.json').exists():
            os.environ['GAME_DATA_DIR'] = str(self.assets.game_data_dir)
        # That rating also reads the TMs each species learns from the cartridge at ROM_PATH. The image names
        # one it does not hold. Without a cartridge it rates by the HMs alone.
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
        # Background threads shutdown waits for.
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
        # A backup or an older library can still hold a retired setting.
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
        # Defaults are stored as absent, so releases that predate a setting still open the adventure.
        if result.get('fair_wild_dvs') is False:
            del result['fair_wild_dvs']
        for name, default in PLAY_SETTINGS.items():
            if result.get(name, default) == default:
                result.pop(name, None)
        if 'randomizer' in result:
            from .validation import validate_randomizer
            result['randomizer'] = validate_randomizer(result['randomizer'])
            if not result['randomizer']:
                del result['randomizer']
        # Notable events keep full save states, about 40 MB an hour. event_retention_days of zero keeps all.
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
                # Write the lifecycle rows only while no worker holds the adventure's database, after a stop
                # and before a start.
                running = aid in getattr(self.supervisor, 'children', {})
                if row['desired_state'] == 'stopped':
                    if self.coordinator.reserved(aid):
                        return row
                    result = self.leases.stop_worker(aid, preserve_desired=True)
                    if running:
                        stall_truth.lifecycle(self.root / 'adventures' / aid, 'stop', 'owner')
                    return result
                self.supervisor.setup_retries.pop(aid, None)
                if not running:
                    stall_truth.lifecycle(self.root / 'adventures' / aid, 'start', 'owner')
            # Outside the maintenance lock: a start downloads data and boots the worker, and a backup or
            # another start must not wait behind it.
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
        """None means no cap."""
        caps = self.registry.setting('running_caps', {})
        return {'server': caps.get('server'), 'member': caps.get('member')}

    @staticmethod
    def suggested_member_cap():
        import platform
        import psutil
        small = platform.machine().lower() in {'aarch64', 'arm64', 'armv7l'} and psutil.virtual_memory().total <= 4 * 1024 ** 3
        return 2 if small else 4

    def check_running_cap(self, aid):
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
                        # A host still busy after a power cut can keep a worker from getting ready for
                        # minutes, so it restarts later. Any other error fails the adventure at once.
                        self.supervisor.schedule_restart(adventure['id'], 'it was not ready in time at startup')
                except Exception as error:
                    self.registry.transition(adventure['id'], 'failed', f'it did not start with PokeSim: {error}',
                                             error=str(error))
        self.supervisor.run_monitor()
        self.coordinator.start_scheduler()
        self.watchdog.run()
        if self.auth_mode == 'accounts':
            # An open Library has no trade offers. Stored ones stay as they are.
            self.offers.run()
            self.leases.run()
            threading.Thread(target=self.resume_orphans, name='resume-manual', daemon=True).start()

    def loop_problems(self):
        """For /health/ready. The supervisor's monitor waits for the registry's lock, which a backup, a
        migration or an import holds until it ends, so while one runs only a dead loop counts."""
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
        """Run `function` in a thread, which shutdown waits for. Callers have already saved their changes, so
        it never refuses. A callback handed to a stopping event loop is lost, so off the loop it gets a
        thread of its own."""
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

    def resolve_auth(self, requested):
        """'none' or 'accounts'. With AUTH unset a Library uses accounts once it had them, or when the
        environment sets up a login."""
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
        """Whether an open Library tells its visitors that anyone who reaches it controls PokeSim."""
        return not loopback(self.listen_host) and not self.registry.setting('open_notice_dismissed')

    def announce_setup(self):
        if self.needs_setup:
            log.warning('PokeSim needs its first admin. Open %s/setup and enter this one-time code: %s',
                        self.public_url, self.setup_code.issue())

    def bootstrap_admin(self, username, password):
        """Create the first admin from POKESIM_ADMIN_USER and POKESIM_ADMIN_PASSWORD."""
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
        """Give adventures from before setup, and adventures of missing users, to the library owner. A deleted
        one is replaced by `uid`, or else the oldest admin."""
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
        """A token for `pokesim` commands on this machine."""
        token = secrets.token_urlsafe(32)
        # Atomic, so a command never reads an empty file. mkstemp makes it readable only by its owner.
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
                # The setup route no longer runs, so bind the first admin as library owner here. The older
                # adventures move after the lock is free, since registry.lock must not be taken in it.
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
        """Who is behind this request. Under AUTH=none everyone is the admin."""
        if self.auth_mode == 'none':
            return Actor(self.open_user())
        user = None
        if self.proxy:
            named = self.proxy.identify(request)
            if named:
                user = self.proxy_user(*named)
        if user is None:
            session = self.auth.session(request.cookies.get(SESSION_COOKIE))
            # A proxy user's stored session only holds their CSRF token. It must let nobody in once the
            # proxy stops naming them.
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
        """The stored login or anonymous session that holds this browser's CSRF token."""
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
        """A full table drops its oldest sessions, first those of the same address, so cookieless requests can
        never turn every new browser away."""
        session_id = secrets.token_urlsafe(32)
        now = time.time()
        current = {'csrf_token': secrets.token_urlsafe(32), 'role': role, 'expires': now + self.anonymous_seconds,
                   'address': address}
        with self.session_lock:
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


def open_session(manager, request):
    """For a Library without accounts."""
    current = manager.browser_session(request)
    extra = {'auth': 'none', 'authenticated': True, 'user': None,
             'setup_recommended': manager.open_notice()}
    if current is not None:
        return {'csrf_token': current['csrf_token'], 'role': current['role'], **extra}
    session_id, current = manager.anonymous_session('admin', manager.client_address(request))
    response = JSONResponse({'csrf_token': current['csrf_token'], 'role': current['role'], **extra})
    manager.set_session_cookie(response, session_id, manager.anonymous_seconds)
    return response


def account_session(manager, request):
    from .accounts import session_payload
    actor = request.state.actor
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
    # One pooled client for every proxied game request: building one loads a TLS context, 20 to 60 ms.
    app.state.children = None

    error_answers.install(app)
    access = Access(app, manager)

    # The live stream must reach the browser frame by frame, so it is not compressed.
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
            # With a dead or frozen background loop, games stop being restarted or traded.
            return JSONResponse({**body, 'ok': False, 'problems': problems}, status_code=503)
        return body

    @app.get('/api/v1/session')
    def session(request: Request):
        return open_session(manager, request) if manager.auth_mode == 'none' else account_session(manager, request)

    @app.post('/api/v1/open-notice/dismiss')
    def dismiss_open_notice():
        manager.registry.set_setting('open_notice_dismissed', True)
        return {'setup_recommended': manager.open_notice()}

    def api_reference(request):
        """Admins only. Without accounts it stays off unless API_DOCS turns it on."""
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

    adventure_routes.install(app, manager, access)

    settings_routes.install(app, manager, access)
    trade_routes.install(app, manager)
    backup_routes.install(app, manager, access)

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
        # Accepted sockets inherit this. Without it every response on a reused connection waits out a 40 ms
        # delayed acknowledgement.
        listener.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        listener.bind((host, port))
        listener.listen(128)
        actual_port = listener.getsockname()[1]
        browser_host = '127.0.0.1' if host in {'0.0.0.0', '::'} else host
        public_url = args.public_url or os.environ.get('PUBLIC_URL') or f'http://{browser_host}:{actual_port}'
        # The desktop app serves one person on their own machine.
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
        # Commands on this machine connect to local_url: PUBLIC_URL can name a port or proxy this process does
        # not listen on.
        identity = {'url': public_url, 'local_url': f'http://{browser_host}:{actual_port}',
                    'application_id': manager.registry.application_id}
        CheckpointStore.atomic_write(manager.root / 'manager.json', json.dumps(identity).encode())
        manager.bootstrap_admin(os.environ.get('POKESIM_ADMIN_USER', '').strip(), os.environ.get('POKESIM_ADMIN_PASSWORD', ''))
        manager.issue_cli_token()
        server = None
        app = create_app(manager, shutdown=lambda: setattr(server, 'should_exit', True),
                         stopping=lambda: server.should_exit)
        # proxy_headers stays off: client_address reads forwarded addresses only from trusted proxies.
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=actual_port, proxy_headers=False,
                                             loop=SERVER_LOOP, log_level='warning', timeout_graceful_shutdown=60))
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
