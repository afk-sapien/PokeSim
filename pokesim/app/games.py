"""One adventure's pages and API under /games/ and /view/: who may use them, and their way to its worker."""
import asyncio
from contextlib import asynccontextmanager
import json
import logging
from pathlib import Path
import re
import time
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from ..web import pages
from ..web.pages import LEASE_META, SPRITE_META, SPRITE_VERSION
from ..web.security import LEASE_HEADER, ROLE_HEADER, VIEWER_HEADER, viewer_allows
from . import policy
from .policy import can
from .supervisor import AdventureRunning

log = logging.getLogger(__name__)
# An open screen stream checks this often that its viewer may still watch.
STREAM_RECHECK_SECONDS = 5
# The control requests that wait in an adventure's press line, how many presses may wait, and
# how long a press, or Take Control, Resume or Pause, may wait before it is dropped.
LINE_ACTIONS = frozenset({'press', 'take_control', 'resume', 'pause'})
PRESS_LINE_MAX = 8
PRESS_WAIT_SECONDS = 2
CONTROL_WAIT_SECONDS = 10
GAME_READ_PATHS = {'', 'pokedex', 'team', 'journey', 'pc', 'journal', 'journal/stats', 'stats', 'stats/pokemon', 'stats/items', 'trading',
                   'api/pokedex', 'api/pokedex/status', 'api/trading', 'api/interactions',
                   'api/audio', 'api/lease', 'api/state', 'api/events', 'api/progress', 'api/statistics', 'api/statistics/activity', 'api/shiny-log', 'api/states', 'api/goals', 'api/catalogue', 'healthz', 'frame.jpg', 'stream', 'feed.xml', 'item-artwork'}

# Pages a person opens. A stopped adventure answers these with its status page, not raw JSON.
GAME_PAGES = {'', 'pokedex', 'team', 'journey', 'pc', 'journal', 'journal/stats', 'stats', 'stats/pokemon',
              'stats/items', 'trading'}
LIBRARY_ASSETS = {'routes.js', 'tokens.css', 'panel.css', 'panel.js', 'panel-trading.css',
                  'adventure-trading.js', 'trade-progress.js', 'trade-ui.js', 'trade-tabs.js',
                  'fonts/pokesim-panel.woff2', 'mon-grid.js',
                  'mon-grid.css', 'types.js', 'types.css'}
WORKER_HEADERS = {'content-type', 'cache-control', 'location', 'content-disposition', 'etag',
                  'x-audio-state', 'x-audio-sequence', 'x-audio-rate', 'x-audio-speed',
                  'x-audio-mode', 'x-audio-dropped'}


def public_game_path(method, path):
    """Allow public routes before HTTP client URL normalization can change them."""
    if method == 'POST':
        return path in {'api/control', 'api/lease', 'api/trading/preferences', 'api/pc/release', 'api/pc/favor',
                        'api/export-save'}
    if method not in {'GET', 'HEAD'}:
        return False
    if path in GAME_READ_PATHS:
        return True
    if any(part in {'', '.', '..'} for part in path.split('/')):
        return False
    return bool(re.fullmatch(r'(?:api/events|events)/[0-9]+|(?:sprites|sprites/shiny|shots|item-artwork)/[0-9]+\.png'
                             r'|static/[A-Za-z0-9_.-]+|static/fonts/[A-Za-z0-9_.-]+', path))


def read_preview(path):
    """Read a trade preview whole, or None once the trade has cleaned it up.

    Link workers replace the preview ten times a second and the coordinator removes the
    folder when the trade ends, so the size has to come from the bytes actually read.
    A FileResponse sizes the file before opening it and can promise more than it sends.
    """
    try:
        return Path(path).read_bytes()
    except OSError:
        return None


def action_of(data):
    """The action a control or lease request names. It is looked up in tables, so only text or none passes."""
    action = data.get('action')
    if action is not None and not isinstance(action, str):
        raise HTTPException(400, 'Send the action as text')
    return action


def line_action(body):
    try:
        action = action_of(json.loads(body or b'{}'))
    except (ValueError, AttributeError):
        return None
    return action if action in LINE_ACTIONS else None


def starting(path):
    """The page of an adventure that is on its way up. Anything but a page is refused."""
    retry = {'Retry-After': '2'}
    if path in GAME_PAGES:
        return HTMLResponse('<!doctype html><title>PokeSim</title><p>This adventure is starting. Reload in a moment.</p>',
                            status_code=503, headers=retry)
    raise HTTPException(503, 'This adventure is starting', headers=retry)


def not_running(path, viewer, adventure, download):
    """The page of an adventure with neither a worker nor a save to show. Anything but a page is refused."""
    if path in GAME_PAGES and viewer:
        return HTMLResponse('<!doctype html><title>PokeSim</title><p>This adventure is not running right now.</p>', status_code=409)
    if path in GAME_PAGES:
        from ..web.library import render_library
        return HTMLResponse(render_library('stopped', adventure))
    if download and adventure['state'] in {'stopped', 'failed'}:
        raise HTTPException(409, 'This adventure has no save to download yet')
    raise HTTPException(409, 'This adventure is stopped or starting')


class Games:
    """Takes a game request from the browser to the adventure's worker, or answers it for a stopped one."""

    def __init__(self, app, manager, stopping):
        self.app, self.manager, self.stopping = app, manager, stopping
        # Each adventure's line: its lock, how many requests are in it, how many of those are presses,
        # and who has a Take Control in it.
        self.press_lines = app.state.press_lines = {}

    def access(self, aid, path, request, viewer, body):
        """Whether this person may make this game request, and the adventure role the worker sees.

        A watcher gets the view-only game. A player or manager gets the game with only the
        controls their role allows. A share link counts only under /view/, which is also the
        only path its cookie is sent to. Control presses also need the control lease. The rights
        are read again here, after the body arrived, so a change while it streamed counts.
        """
        actor = self.manager.actor(request)
        if not viewer:
            actor = policy.Actor(actor.user, actor.grants)
        if actor.user is None and actor.share is None:
            if path in GAME_PAGES and request.method == 'GET':
                target = '/setup' if self.manager.needs_setup else '/login?' + urlencode({'next': request.url.path})
                return RedirectResponse(target, status_code=303)
            raise HTTPException(401, 'Log in to PokeSim first')
        adventure = self.watched(aid, actor)
        control = None
        if request.method == 'POST' and path == 'api/control':
            try:
                control = action_of(json.loads(body or b'{}'))
            except (ValueError, AttributeError):
                raise HTTPException(400, 'Invalid JSON') from None
        action = policy.game_action(request.method, path, control)
        if action is None:
            raise HTTPException(404)
        if not can(actor, action, adventure):
            raise HTTPException(403, 'Your role on this adventure does not allow this')
        if control in policy.LEASE_ACTIONS and not self.manager.leases.holds(aid, actor):
            # Only the holder takes a place in the press line. Its press is checked again at the front.
            raise HTTPException(409, 'Ask for control first. Someone else may hold it.')
        if control in policy.LEASE_ACTIONS or control in {'resume', 'pause'}:
            # The lease it goes with is read at the front of the press line (see lease_access).
            request.state.lease_control = (actor, adventure, control)
        return 'viewer' if viewer else policy.adventure_role(actor, adventure)

    def watched(self, aid, actor):
        """The adventure, or a 404 that does not tell a stranger whether it exists."""
        try:
            adventure = self.manager.registry.adventure(aid)
        except (KeyError, ValueError):
            raise HTTPException(404, 'Adventure not found') from None
        if not can(actor, 'adventure.watch', adventure):
            raise HTTPException(404, 'Adventure not found')
        return adventure

    def lease_access(self, aid, request):
        """The lease a control request goes with, read at the front of the press line, so a change
        while it waited counts."""
        manager = self.manager
        _, _, control = request.state.lease_control
        # The wait for the front can take seconds, so the rights are read again here too.
        actor = manager.actor(request)
        actor = policy.Actor(actor.user, actor.grants)
        try:
            adventure = manager.registry.adventure(aid)
        except (KeyError, ValueError):
            raise HTTPException(404, 'Adventure not found') from None
        if not can(actor, policy.CONTROL_ACTIONS[control], adventure):
            raise HTTPException(403, 'Your role on this adventure does not allow this')
        request.state.lease_control = (actor, adventure, control)
        if control in policy.LEASE_ACTIONS:
            generation = manager.leases.stamp(aid, actor)
            if generation is None:
                raise HTTPException(409, 'Ask for control first. Someone else may hold it.')
            # The press goes on only while its generation is still the newest (see send).
            request.state.lease_generation = generation
        if control == 'press':
            manager.leases.touch(aid, actor)
        if control == 'resume' and not (manager.leases.holds(aid, actor) or can(actor, 'adventure.manage', adventure)):
            raise HTTPException(403, 'Only the person in control or a manager can resume the autopilot')
        if control in {'resume', 'pause'}:
            # The autopilot takes over again, or the manager stopped it, so nobody holds control.
            # Only the lease held now ends (see end_lease).
            request.state.ends_lease = (control, manager.leases.current(aid))

    def lease_route(self, aid, request, body):
        """The control lease of one adventure: GET reads it, POST acts on it."""
        from .lease import END_CHOICES, LeaseRefused
        manager = self.manager
        # Read again now that the body arrived, like access.
        actor = manager.actor(request)
        if request.url.path.startswith('/games/'):
            actor = policy.Actor(actor.user, actor.grants)
        adventure = manager.registry.adventure(aid)
        if request.method != 'POST':
            return manager.leases.status(aid, actor, adventure)
        try:
            data = json.loads(body or b'{}')
        except ValueError:
            raise HTTPException(400, 'Invalid JSON') from None
        if not isinstance(data, dict) or set(data) - {'action', 'user_id', 'end'}:
            raise HTTPException(400, 'Unsupported lease request')
        action = action_of(data)
        if action == 'setting':
            if not can(actor, 'adventure.own', adventure):
                raise HTTPException(403, 'Only the owner chooses what happens when control ends')
            if data.get('end') not in END_CHOICES:
                raise HTTPException(400, 'Choose resume or pause')
            manager.registry.set_setting('lease_end:' + aid, data['end'])
            return manager.leases.status(aid, actor, adventure)
        try:
            return manager.leases.act(aid, actor, adventure, action, data.get('user_id'))
        except PermissionError as error:
            raise HTTPException(403, str(error)) from None
        except LeaseRefused as error:
            raise HTTPException(409, str(error)) from None

    def still_allowed(self, request, aid):
        """Re-run the watch check for an open stream: a revoked grant, link or session closes it."""
        if self.manager.auth_mode != 'accounts':
            return True
        actor = self.manager.actor(request)
        if not request.url.path.startswith('/view/'):
            actor = policy.Actor(actor.user, actor.grants)
        try:
            return can(actor, 'adventure.watch', self.manager.registry.adventure(aid))
        except KeyError:
            return False

    async def answer(self, aid, path, request, viewer=False):
        if not public_game_path(request.method, path):
            raise HTTPException(404)
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 65536:
                raise HTTPException(413, 'Game request is too large')
        body = bytes(body)
        role = 'viewer' if viewer else 'owner'
        if self.manager.auth_mode == 'accounts':
            # Checked before the press line, so only someone allowed to press takes a place in it.
            access = await run_in_threadpool(self.access, aid, path, request, viewer, body)
            if isinstance(access, Response):
                return access
            role = access
            viewer = role == 'viewer'
        action = line_action(body) if request.method == 'POST' and path == 'api/control' else None
        if action:
            # Presses, Take Control, Resume and Pause go to the worker one at a time and in the
            # order they arrived, so a Resume never overtakes a press. The line is an asyncio
            # lock, so a queued press holds no thread while it waits.
            lease_control = getattr(request.state, 'lease_control', None)
            async with self.press_line(aid, request, action, lease_control[0].id if lease_control else None):
                if getattr(request.state, 'lease_control', None) is not None:
                    await run_in_threadpool(self.lease_access, aid, request)
                return await self.forward(aid, path, request, viewer, body, role)
        return await self.forward(aid, path, request, viewer, body, role)

    @asynccontextmanager
    async def press_line(self, aid, request, action, user_id=None):
        line = self.press_lines.setdefault(aid, [asyncio.Lock(), 0, 0, set()])
        # Only presses are capped, and only presses count toward it. Each person has one Take
        # Control in line at a time. Resume and Pause always join, still in order.
        pressing = action == 'press'
        taking = action == 'take_control' and user_id is not None
        if pressing and line[2] >= PRESS_LINE_MAX:
            raise HTTPException(429, 'The adventure is behind on presses. Wait a moment and press again.')
        if taking and user_id in line[3]:
            raise HTTPException(429, 'Take Control is already on its way. Wait a moment.')
        line[1] += 1
        line[2] += pressing
        if taking:
            line[3].add(user_id)
        # The wait is timed on the lease clock, which is the monotonic clock outside tests.
        clock = self.manager.leases.clock
        joined = clock()
        try:
            async with line[0]:
                # A request that waited behind a stalled worker, or whose page went away, would only
                # change the game late, so it is dropped instead.
                if await request.is_disconnected():
                    raise HTTPException(409, 'The page that sent this press closed')
                if clock() - joined > (PRESS_WAIT_SECONDS if pressing else CONTROL_WAIT_SECONDS):
                    raise HTTPException(409, 'That press waited too long and was dropped. Press again.' if pressing else
                                        'The game took too long to get to this. Look again and retry.')
                yield
        finally:
            line[1] -= 1
            line[2] -= pressing
            if taking:
                line[3].discard(user_id)
            if not line[1]:
                self.press_lines.pop(aid, None)

    async def forward(self, aid, path, request, viewer, body, role):
        """Answer from the Library where it can, and from the adventure's worker otherwise.

        Everything here that reads the registry, the coordinator or the disk runs in a worker
        thread. This handler shares one event loop with every page of every adventure, so a
        blocking call here (a registry lock held across a commit, a slow trade history) would
        stall the whole library, not just this request. Starlette's request pool, not the
        default executor: background trades hold default-executor threads for minutes.
        """
        if path == 'api/lease':
            return await run_in_threadpool(self.lease_route, aid, request, body)
        adventure = await run_in_threadpool(self.manager.registry.adventure, aid)
        response = await self.library_answer(aid, path, request, viewer, role, adventure)
        if response is not None:
            return response
        response, path = await self.portrait(aid, path, request)
        if response is not None:
            return response
        response, stopped_view = await self.while_stopped(aid, path, request, viewer, adventure)
        if response is not None:
            return response
        if path in {'frame.jpg', 'stream'}:
            response = await self.trade_preview(aid, path, request)
            if response is not None:
                return response
        child = stopped_view or self.manager.supervisor.child(aid)
        if request.method == 'POST' and await run_in_threadpool(self.manager.coordinator.reserved, aid):
            raise HTTPException(409, 'A trade holds this adventure')
        return await self.worker_answer(aid, path, request, viewer, body, role, child)

    async def library_answer(self, aid, path, request, viewer, role, adventure):
        """What the Library itself serves inside a game: the trading page, item artwork and shared files."""
        manager = self.manager
        reading = request.method in {'GET', 'HEAD'}
        if path == 'trading' and reading:
            return HTMLResponse(pages.render_game_page('adventure-trading.html', base_path=f"/{'view' if viewer else 'games'}/{aid}",
                adventure_id=aid, adventure_name=adventure['name'], viewer=role in {'viewer', 'player'},
                sprite_version=await run_in_threadpool(manager.assets.sprite_version, aid),
                accounts=manager.auth_mode == 'accounts'))
        if path == 'api/interactions' and reading:
            return JSONResponse(await run_in_threadpool(manager.coordinator.adventure_status, aid,
                                                        role not in {'manager', 'owner'}))
        # Item artwork is a library setting, served here too so a view link never needs /api/v1/.
        if path == 'item-artwork':
            status = await run_in_threadpool(manager.assets.item_artwork.status)
            return JSONResponse({'active': status['active'], 'revision': status['revision']})
        item = re.fullmatch(r'item-artwork/([0-9]{1,3})\.png', path)
        if item:
            image = await run_in_threadpool(manager.assets.item_artwork.path, int(item[1]),
                                            version=adventure['version'])
            if image is None:
                raise HTTPException(404)
            return FileResponse(image, media_type='image/png')
        asset = path.removeprefix('static/')
        if path.startswith('static/') and reading and asset in LIBRARY_ASSETS:
            return FileResponse(pages.STATIC / asset)
        return None

    async def portrait(self, aid, path, request):
        """The Library's portrait for a sprite address, or None and the address to ask the worker for."""
        sprite = re.fullmatch(r'sprites/(shiny/)?([0-9]{1,3})\.png', path)
        if not sprite or request.method not in {'GET', 'HEAD'}:
            return None, path
        dex = int(sprite[2])
        if not 1 <= dex <= 251:
            raise HTTPException(404)
        image = await run_in_threadpool(self.manager.assets.sprite_path, aid, dex, bool(sprite[1]))
        if image is None and sprite[1]:
            # No shiny artwork (Generation I, or a cartridge that could not be read): the
            # normal portrait stands in.
            image = await run_in_threadpool(self.manager.assets.sprite_path, aid, dex)
            path = f'sprites/{dex}.png'
        return None if image is None else FileResponse(image, media_type='image/png'), path

    async def while_stopped(self, aid, path, request, viewer, adventure):
        """For an adventure that is not running: a finished answer, or the read only view of its newest
        save to ask. Both are None while it runs."""
        view = None
        download = request.method == 'POST' and path == 'api/export-save'
        if (adventure['state'] in {'stopped', 'failed'} and not adventure['archived']
                and (request.method in {'GET', 'HEAD'} or download)):
            # A stopped adventure is shown, and its save downloaded, read only from its newest save.
            try:
                view = await run_in_threadpool(self.manager.supervisor.viewer, aid)
            except AdventureRunning:
                # The registry still says stopped while a start brings the worker up. The page
                # asks again once the adventure reports running.
                log.info('Adventure %s is starting, so it has no stopped view', aid)
                return starting(path), None
            except (RuntimeError, OSError, KeyError):
                log.info('Adventure %s has no stopped view', aid, exc_info=True)
        if view is None and adventure['state'] not in {'running', 'recovering'}:
            return not_running(path, viewer, adventure, download), None
        return None, view

    async def trade_preview(self, aid, path, request):
        """The screen of the trade this adventure is in, or None when it is in none."""
        manager = self.manager
        active = next((row for row in await run_in_threadpool(manager.registry.transactions, True)
                       if aid in row['plan']['participants'] and row['decision'] is None), None)
        if not active:
            return None
        side = 'left' if active['plan']['participants'][0] == aid else 'right'
        preview_path = (manager.root / 'interactions' / active['id'] / 'attempts'
                        / active['plan']['attempt_id'] / 'outputs' / (side + '.jpg'))
        if path == 'frame.jpg':
            raw = await run_in_threadpool(read_preview, preview_path)
            return None if raw is None else Response(raw, media_type='image/jpeg')
        if not await run_in_threadpool(preview_path.is_file):
            return None
        return StreamingResponse(self.provisional_frames(aid, request, active['id'], preview_path),
                                 media_type='multipart/x-mixed-replace',
                                 headers={'Content-Type': 'multipart/x-mixed-replace' + chr(59) + ' boundary=frame'})

    async def provisional_frames(self, aid, request, tid, preview_path):
        checked = time.monotonic()
        try:
            while not self.manager.closing and not self.stopping():
                if time.monotonic() - checked >= STREAM_RECHECK_SECONDS:
                    if not await run_in_threadpool(self.still_allowed, request, aid):
                        break
                    checked = time.monotonic()
                current = await run_in_threadpool(self.manager.registry.transaction, tid)
                if current['decision'] is not None:
                    break
                raw = await run_in_threadpool(preview_path.read_bytes)
                yield b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + raw + b'\r\n'
                await asyncio.sleep(0.1)
        except (OSError, asyncio.CancelledError):
            return

    async def worker_answer(self, aid, path, request, viewer, body, role, child):
        """Send the request to the adventure's worker and pass its answer on."""
        if self.app.state.children is None:
            self.app.state.children = httpx.AsyncClient(
                trust_env=False, timeout=httpx.Timeout(20, read=30),
                limits=httpx.Limits(max_connections=None, max_keepalive_connections=32))
        client = self.app.state.children
        target = httpx.URL(child.url).copy_with(path='/' + path, query=request.scope['query_string'])
        headers = {'Authorization': 'Bearer ' + child.token, **({VIEWER_HEADER: '1'} if viewer else {}),
                   **({ROLE_HEADER: role} if role in {'player', 'manager'} else {})}
        if request.headers.get('content-type'):
            headers['Content-Type'] = request.headers['content-type']
        if path == 'api/pokedex' and request.headers.get('if-none-match'):
            # The species reference only changes with the cartridge, so browsers revalidate it.
            headers['If-None-Match'] = request.headers['if-none-match']
        ends_lease = getattr(request.state, 'ends_lease', None)
        generation = getattr(request.state, 'lease_generation', None)
        if generation is not None:
            headers[LEASE_HEADER] = str(generation)

        async def send():
            # No await between this check and the send. A handover starts its generation on another
            # thread, so a press that passes here during one was sent by the holder, and the worker
            # drops it if the take_control got there first.
            if generation is not None and self.manager.leases.generation(aid) != generation:
                return None
            return await client.send(client.build_request(
                request.method, target, content=body, headers=headers), stream=True)

        if ends_lease:
            response = await run_in_threadpool(self.end_lease, aid, *ends_lease)
            if response is None:
                raise HTTPException(409, 'Control changed hands. Look again and retry.')
            return response
        try:
            response = await send()
        except httpx.HTTPError as error:
            raise HTTPException(503, 'The adventure is reconnecting') from error
        if response is None:
            raise HTTPException(409, 'Control changed hands. Look again and retry.')
        if (path in GAME_PAGES and request.method == 'GET' and response.status_code == 200
                and response.headers.get('content-type', '').startswith('text/html')):
            return await self.stamped_page(aid, response)
        safe_headers = {key: value for key, value in response.headers.items() if key.lower() in WORKER_HEADERS}
        return StreamingResponse(self.relay(aid, path, request, response), status_code=response.status_code,
                                 headers=safe_headers)

    def end_lease(self, aid, action, current):
        """Resume or Pause ends the lease read for it and becomes what the worker should do. The
        library sends it, and the sweep sends it again until the worker answers. Should the
        worker refuse it, the lease comes back as it was."""
        desired = self.manager.leases.choose(aid, action, current)
        if desired is None:
            return None
        outcome = self.manager.leases.answer(aid, desired)
        if outcome == 'applied':
            return JSONResponse({'ok': True})
        if outcome == 'superseded':
            return None
        if outcome == 'refused':
            raise HTTPException(desired.status or 409, desired.detail or 'The adventure refused that')
        waiting = ('is busy. It will {} once it can' if outcome == 'deferred'
                   else 'did not answer. It will {} when the game answers').format(action)
        return JSONResponse({'ok': True, 'applied': False, 'detail': f'The adventure {waiting}.',
                             'generation': desired.generation}, status_code=202)

    async def stamped_page(self, aid, response):
        """The adventure renders its pages without knowing which portraits the library
        serves for it, so the library stamps them here. Pages are a few kilobytes."""
        try:
            page = await response.aread()
        finally:
            await response.aclose()
        stamp = await run_in_threadpool(self.manager.assets.sprite_version, aid)
        meta = SPRITE_META % stamp
        if self.manager.leases.enforced:
            # The page asks the library who holds control only when there is a lease to ask about.
            meta += LEASE_META
        page = page.replace((SPRITE_META % SPRITE_VERSION).encode(), meta.encode(), 1)
        return Response(page, status_code=200, media_type=response.headers['content-type'])

    async def relay(self, aid, path, request, response):
        """The worker's answer, decoded here rather than forwarded raw: `content-encoding` is not one of
        WORKER_HEADERS, so a compressed answer would otherwise reach the browser as undeclared gzip."""
        checked = time.monotonic()
        try:
            async for chunk in response.aiter_bytes():
                # The server waits for open requests before any game saves, and a screen never
                # ends by itself. A finite reply, such as a save export, still finishes whole.
                if path == 'stream' and self.stopping():
                    return
                if path == 'stream' and time.monotonic() - checked >= STREAM_RECHECK_SECONDS:
                    if not await run_in_threadpool(self.still_allowed, request, aid):
                        return
                    checked = time.monotonic()
                yield chunk
        finally:
            await response.aclose()


def install(app, manager, stopping):
    game = Games(app, manager, stopping)

    # A view link: the same game pages, watched without controls. Expose only /view/ to share.
    @app.api_route('/view/{aid}/{path:path}', methods=['GET', 'HEAD'])
    async def view(aid: str, path: str, request: Request):
        if not viewer_allows(request.method, path):
            raise HTTPException(403, 'This is a view-only link')
        return await game.answer(aid, path, request, viewer=True)

    @app.api_route('/games/{aid}/{path:path}', methods=['GET', 'POST', 'HEAD'])
    async def games(aid: str, path: str, request: Request):
        return await game.answer(aid, path, request)
