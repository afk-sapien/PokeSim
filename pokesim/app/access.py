"""Who may make each request to the Library: its address, its session and the right its route asks for."""
import hmac
import json
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import HTTPException
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.routing import Match, Mount

from ..web import pages
from ..web.pages import SPRITE_VERSION
from ..web.security import protect_response
from . import policy
from .policy import Actor, can

# Requests that need nobody's identity. Everything under /static/ counts too.
ANONYMOUS_PATHS = frozenset({'/health/live', '/health/ready'})
GAME_ASSET = re.compile(r'/(?:games|view)/[A-Za-z0-9_-]+/(static|sprites|shots)/')


def cache_policy(path, query, content_type):
    """How long a browser may reuse a response without asking again.

    Pages reference their stylesheets and scripts with a ?v= stamp that changes with
    the file, so those never need a round trip. Everything live stays uncached.
    """
    if (re.fullmatch(r'(?:/api/v1/item-artwork/images|/(?:games|view)/[A-Za-z0-9_-]+/item-artwork)/[0-9]+\.png', path)
            and 'v=' in query and content_type.startswith('image/png')):
        return 'private, max-age=86400'
    game = GAME_ASSET.match(path)
    kind = game[1] if game else ('static' if path.startswith('/static/') else None)
    if kind == 'static':
        # Only the stamp of the bytes served now. A page from before a push asks for the new file by its
        # old stamp, and keeping that for a year would show it again after the push is undone. The font's
        # stamp is a number in tokens.css, changed by hand with the font.
        mark = parse_qs(query).get('v', [''])[0]
        if mark and (path.endswith('.woff2') or mark == pages.fingerprint(path.partition('/static/')[2])):
            return 'public, max-age=31536000, immutable'
        if path.endswith('.woff2'):
            return 'public, max-age=604800'
        return 'no-cache'
    if kind == 'sprites' and content_type.startswith('image/png'):
        # Pages stamp portraits with Assets.sprite_version, which changes whenever the image
        # behind an address could. The old fixed stamp says nothing, so it is revalidated.
        stamp = parse_qs(query).get('v', [''])[0]
        if stamp and stamp != SPRITE_VERSION:
            return 'public, max-age=31536000, immutable'
        return 'private, no-cache'
    if re.fullmatch(r'/(games|view)/[A-Za-z0-9_-]+/api/pokedex', path):
        # Species reference data: reused only after an ETag check, which costs no rebuild.
        return 'private, no-cache'
    if kind == 'shots':
        # Event numbers can be reused after a rollback, so ask before reusing a shot.
        return 'private, no-cache'
    return 'no-store'


class Access:
    """The checks every Library request passes, and the same checks for a route that writes later."""

    def __init__(self, app, manager):
        self.app, self.manager = app, manager
        app.middleware('http')(self.answer)

    def route_action(self, request):
        """The declared action of the route this request reaches, and its path parameters.

        An unmatched path returns (None, {}) and gets FastAPI's own 404 or 405. A matched
        route with no declared action returns ('deny', {}).
        """
        for route in self.app.router.routes:
            matched, child = route.matches(request.scope)
            if matched != Match.FULL:
                continue
            if isinstance(route, Mount):
                return 'public', {}
            method = request.method
            action = policy.ROUTE_ACTIONS.get((method, route.path))
            if action is None and method == 'HEAD':
                action = policy.ROUTE_ACTIONS.get(('GET', route.path))
            return action or 'deny', child.get('path_params', {})
        return None, {}

    def owner_of(self, request):
        """Who a new adventure, import or request ID belongs to."""
        return request.state.actor.id or self.manager.default_owner()

    def check_route(self, request, actor):
        """A refusal for this request under accounts, or None to let it through."""
        action, params = self.route_action(request)
        if action in {None, 'public', 'game'}:
            return None
        if action == 'deny':
            return JSONResponse({'detail': 'Not found'}, status_code=404)
        if action == 'page':
            return self.check_page(request, actor)
        if actor.user is None:
            code = 'setup_required' if self.manager.needs_setup else 'login_required'
            return JSONResponse({'detail': 'Log in to PokeSim first', 'code': code}, status_code=401)
        if action.startswith('library.'):
            if can(actor, action):
                return None
            return JSONResponse({'detail': 'Only an admin can do this'}, status_code=403)
        return self.check_adventure(params.get('aid', ''), action, actor)

    def check_page(self, request, actor):
        if actor.user is not None:
            return None
        if self.manager.needs_setup:
            return RedirectResponse('/setup', status_code=303)
        return RedirectResponse('/login?' + urlencode({'next': request.url.path}), status_code=303)

    def check_adventure(self, aid, action, actor):
        try:
            adventure = self.manager.registry.adventure(aid)
        except (KeyError, ValueError):
            return JSONResponse({'detail': 'Adventure not found'}, status_code=404)
        if not can(actor, 'adventure.watch', adventure):
            return JSONResponse({'detail': 'Adventure not found'}, status_code=404)
        if not can(actor, action, adventure):
            return JSONResponse({'detail': 'Only the owner of this adventure can do this'}, status_code=403)
        return None

    def require_route(self, request, actor):
        refused = self.check_route(request, actor) if self.manager.auth_mode == 'accounts' else None
        if refused is not None:
            detail = json.loads(refused.body or b'{}').get('detail', 'You can no longer do this')
            raise HTTPException(refused.status_code, detail)

    async def recheck(self, request):
        """Read who is asking again once the body is in, and refuse if they may no longer do this."""
        actor = await run_in_threadpool(self.manager.actor, request)
        await run_in_threadpool(self.require_route, request, actor)
        request.state.actor = actor

    def save(self, request, write):
        """``write()`` in one hold of the registry's lock, so it reads and writes with nothing in between. A
        backup can hold that lock for minutes, so the adventure's owner is checked again here. Who is asking
        was read before: reading it can create a proxy's user or change their role. Call it through
        run_in_threadpool, since starts and trades can fill the pool asyncio.to_thread uses."""
        with self.manager.registry.lock:
            self.manager.check_available()
            self.require_route(request, request.state.actor)
            return write()

    async def answer(self, request, call_next):
        """The middleware around every request."""
        refused = self.refuse_origin(request) or await self.refuse_person(request)
        if refused is not None:
            return refused
        response = await call_next(request)
        protect_response(response)
        response.headers['Cache-Control'] = cache_policy(
            request.url.path, request.url.query, response.headers.get('content-type', ''))
        return response

    def refuse_origin(self, request):
        """A refusal for a request that reached the wrong address or came from another site, or None."""
        expected = urlsplit(self.manager.public_url)
        if request.headers.get('host') != expected.netloc:
            return JSONResponse({'detail': 'Use the configured PokeSim address'}, status_code=403)
        origin = request.headers.get('origin')
        if origin and origin != f'{expected.scheme}://{expected.netloc}':
            return JSONResponse({'detail': 'Requests must come from this PokeSim application'}, status_code=403)
        if request.url.path.startswith('/view/') and request.method not in {'GET', 'HEAD'}:
            return JSONResponse({'detail': 'This is a view-only link'}, status_code=403)
        if request.headers.get('sec-fetch-site') == 'cross-site' and (
                changing(request) or request.url.path == '/api/v1/session'):
            return JSONResponse({'detail': 'Requests must come from this PokeSim application'}, status_code=403)
        return None

    async def refuse_person(self, request):
        """Store who is asking on the request. A refusal when they may not do this, or None."""
        if not changing(request) and (request.url.path.startswith('/static/') or request.url.path in ANONYMOUS_PATHS):
            # Stylesheets, scripts and health checks are the same for everyone, so they skip the
            # session, share and grant lookups.
            request.state.actor = Actor()
            return None
        actor = await run_in_threadpool(self.manager.actor, request)
        request.state.actor = actor
        if changing(request):
            session = await run_in_threadpool(self.manager.browser_session, request, actor)
            csrf = request.headers.get('x-pokesim-csrf', '')
            if session is None or not csrf.isascii() or not hmac.compare_digest(csrf, session['csrf_token']):
                return JSONResponse({'detail': 'Reload this page before making changes'}, status_code=403)
        if self.manager.auth_mode != 'accounts':
            return None
        refused = await run_in_threadpool(self.check_route, request, actor)
        if refused is not None:
            protect_response(refused)
            refused.headers['Cache-Control'] = 'no-store'
            return refused
        if changing(request):
            request.state.recheck = self.recheck
        return None


def changing(request):
    return request.method not in {'GET', 'HEAD', 'OPTIONS'}
