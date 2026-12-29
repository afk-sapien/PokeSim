"""Every route of an adventure's own server in the order it is served, with the lowest role that reaches it.

The first route that matches a request answers it, so the order counts as much as the role does."""
from types import SimpleNamespace

import pytest

from pokesim.app.games import public_game_path
from pokesim.store import Store
from pokesim.web.app import create_app
from pokesim.web.security import role_allows

from test_visual_pass_fixes import gen2_emulator

ROLES = ('viewer', 'player', 'manager', 'owner')
ROUTES = """
mount /static
mount /shots
GET / viewer
GET /pokedex viewer
GET /team viewer
GET /journey viewer
GET /pc viewer
GET /queue viewer
GET /journal viewer
GET /journal/stats viewer
GET /stats viewer
GET /stats/pokemon viewer
GET /stats/items viewer
GET /item-artwork viewer
GET /api/statistics/activity viewer
GET /api/shiny-log viewer
GET /api/statistics viewer
GET /trading viewer
GET /api/pokedex viewer
GET /api/pokedex/status viewer
GET /api/trading viewer
POST /api/pc/release manager
POST /api/pc/favor manager
POST /api/trading/preferences manager
GET /sprites/shiny/{dex}.png viewer
GET /sprites/{dex}.png viewer
GET /api/state viewer
GET /api/summary viewer
GET /healthz viewer
GET /api/events viewer
GET /api/progress viewer
GET /api/events/{eid} viewer
GET /api/states manager
GET /api/catalogue viewer
GET /api/queue viewer
GET /api/queue/jobs viewer
POST /api/queue/jobs manager
GET /api/queue/options viewer
POST /api/queue manager
POST /api/trade manager
POST /api/control player
POST /api/export-save owner
GET /api/audio viewer
GET /frame.jpg viewer
GET /stream viewer
GET /events/{eid} viewer
GET /feed.xml viewer
""".strip().splitlines()


def served(app):
    for route in app.routes:
        methods = sorted(getattr(route, 'methods', None) or ())
        lowest = {next(role for role in ROLES if role_allows(role, method, route.path)) for method in methods}
        yield ' '.join([*(methods or ['mount']), route.path, *sorted(lowest)])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('options', [{}, {'base_path': '/games/x', 'browser_origin': 'http://testserver'}],
                         ids=['alone', 'in a Library'])
def test_the_routes_keep_their_order_and_the_role_each_needs(tmp_path, generation, options):
    emu = gen2_emulator() if generation == 2 else SimpleNamespace(generation=1, status=lambda: {})
    assert list(served(create_app(emu, Store(tmp_path), **options))) == ROUTES


def test_the_library_passes_on_every_route_but_its_own_two():
    routes = [route.split()[:2] for route in ROUTES if not route.startswith('mount') and '{' not in route]
    refused = [path for method, path in routes if not public_game_path(method, path.lstrip('/'))]
    # The supervisor asks for the summary itself, and a trade in a Library goes through both games.
    assert refused == ['/api/summary', '/api/trade']
