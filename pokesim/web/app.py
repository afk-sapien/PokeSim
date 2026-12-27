"""An adventure's own server: who may reach it, and its routes in the order they are served."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import (control_routes, page_routes, pages, pokemon_routes, state_routes, statistics_routes,
               stream_routes)
from .security import ROLE_HEADER, ROLES_BELOW_OWNER, VIEWER_HEADER, role_allows, viewer_allows
from .serving import ROLE, VIEWING, Game


def refusal(request, viewing, role, frozen):
    """Why this request may not pass, as an answer, or None."""
    if viewing and not viewer_allows(request.method, request.url.path):
        return JSONResponse({'detail': 'You can only watch this adventure'}, status_code=403)
    if not role_allows(role, request.method, request.url.path):
        return JSONResponse({'detail': 'Your role on this adventure does not allow this'}, status_code=403)
    # A save download only reads the stopped adventure's files.
    if frozen and request.method not in {'GET', 'HEAD'} and request.url.path != '/api/export-save':
        return JSONResponse({'detail': 'This adventure is stopped. Start it to make changes.'}, status_code=409)


def install_boundary(app, game):
    @app.middleware('http')
    async def viewer_boundary(request, call_next):
        # The one gate for watchers, through a view link or a Can watch share: they only watch,
        # and never read saves. The library refuses a view link's changes first, so this
        # message reaches a signed-in watcher.
        viewing = request.headers.get(VIEWER_HEADER) == '1'
        role = request.headers.get(ROLE_HEADER)
        role = 'viewer' if viewing else role if role in ROLES_BELOW_OWNER else 'owner'
        refused = refusal(request, viewing, role, game.frozen)
        if refused is not None:
            return refused
        token = VIEWING.set(viewing)
        role_token = ROLE.set(role)
        try:
            return await call_next(request)
        finally:
            ROLE.reset(role_token)
            VIEWING.reset(token)


def create_app(emu, store, *, base_path: str = '', adventure_id: str = '', adventure_name: str = '',
               browser_origin: str | None = None) -> FastAPI:
    game = Game(emu, store, base_path, adventure_id, adventure_name)
    app = FastAPI(title="pokesim", docs_url=None, redoc_url=None, openapi_url=None)
    if browser_origin is not None:
        from .security import install_browser_boundary
        install_browser_boundary(app, browser_origin)
    install_boundary(app, game)
    app.mount("/static", StaticFiles(directory=pages.STATIC), name="static")
    app.mount("/shots", StaticFiles(directory=store.shots), name="shots")
    # The first route that matches answers, so the order counts (tests/test_game_routes.py).
    for install in (page_routes.install, statistics_routes.install, pokemon_routes.install_trading_page,
                    pokemon_routes.install_pokedex, pokemon_routes.install_trading, pokemon_routes.install_pc,
                    pokemon_routes.install_sprites, state_routes.install_state, state_routes.install_events,
                    state_routes.install_goals, control_routes.install_trade, control_routes.install_control,
                    control_routes.install_export, stream_routes.install, state_routes.install_journal):
        install(app, game)
    return app
