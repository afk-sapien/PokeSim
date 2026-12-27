"""Every route of the Library app in the order it is served, with the right it asks for.

The first route that matches a request answers it, so the order counts as much as the right does."""
import pytest
from pokesim.app import policy
from pokesim.app.manager import Manager, create_app

# A line that starts with * is served on a Library with accounts alone.
ROUTES = """
mount /static
GET /settings page
GET /notifications page
GET / page
GET /trading public
GET /trade public
GET /health/live public
GET /health/ready public
GET /api/v1/session public
POST /api/v1/open-notice/dismiss library.settings
GET /openapi.json public
GET /docs public
GET /setup public
GET /login public
GET /invite/{token} public
POST /api/v1/auth/login public
POST /api/v1/auth/logout public
POST /api/v1/auth/setup public
POST /api/v1/auth/invite public
POST /api/v1/auth/password library.read
GET /api/v1/users library.users
PATCH /api/v1/users/{uid} library.users
DELETE /api/v1/users/{uid} library.users
DELETE /api/v1/users/{uid}/sessions library.users
GET /api/v1/invites library.users
POST /api/v1/invites library.users
DELETE /api/v1/invites/{iid} library.users
GET /api/v1/auth/settings library.users
GET /api/v1/adventures/{aid}/sharing adventure.own
POST /api/v1/adventures/{aid}/grants adventure.own
DELETE /api/v1/adventures/{aid}/grants/{uid} adventure.own
POST /api/v1/adventures/{aid}/transfer adventure.own
POST /api/v1/adventures/{aid}/shares adventure.own
DELETE /api/v1/adventures/{aid}/shares/{sid} adventure.own
GET /s/{token} public
GET /auth/oidc/login public
GET /auth/oidc/callback public
GET /api/v1/inbox library.read
POST /api/v1/inbox/read library.read
GET /api/v1/adventures library.read
GET /api/v1/adventures/{aid} adventure.watch
GET /api/v1/assets library.read
POST /api/v1/assets/rom library.cartridges
GET /api/v1/cartridges library.read
POST /api/v1/cartridges library.cartridges
DELETE /api/v1/cartridges/{version} library.cartridges
POST /api/v1/adventures library.create
POST /api/v1/adventures/{aid}/start adventure.own
POST /api/v1/adventures/{aid}/stop adventure.own
DELETE /api/v1/adventures/{aid} adventure.own
POST /api/v1/adventures/{aid}/archive adventure.own
PATCH /api/v1/adventures/{aid} adventure.own
PATCH /api/v1/adventures/{aid}/play adventure.manage
PATCH /api/v1/adventures/{aid}/speed adventure.manage
GET /api/v1/settings library.read
PATCH /api/v1/settings library.settings
GET /api/v1/portraits library.read
POST /api/v1/portraits/community library.settings
POST /api/v1/portraits/default library.settings
GET /api/v1/portraits/preview/{dex}.png library.read
GET /api/v1/item-artwork library.read
POST /api/v1/item-artwork/install library.settings
POST /api/v1/item-artwork/default library.settings
GET /api/v1/item-artwork/images/{item}.png library.read
GET /api/v1/watchdog library.read
PATCH /api/v1/watchdog library.settings
GET /api/v1/running-caps library.read
PUT /api/v1/running-caps library.settings
GET /api/v1/notifications library.alerts
PATCH /api/v1/notifications library.alerts
POST /api/v1/notifications/test library.alerts
POST /api/v1/notifications/integrations library.alerts
PATCH /api/v1/notifications/integrations/{integration_id} library.alerts
DELETE /api/v1/notifications/integrations/{integration_id} library.alerts
POST /api/v1/notifications/integrations/{integration_id}/test library.alerts
GET /api/v1/interactions library.read
POST /api/v1/interactions/trades library.read
GET /api/v1/interactions/trade-builder/targets library.read
GET /api/v1/interactions/trade-builder/limits library.read
GET /api/v1/interactions/trade-builder/pokemon library.read
POST /api/v1/interactions/trade-builder library.read
POST /api/v1/interactions/trade-builder/{mid}/cancel library.read
* GET /api/v1/interactions/trade-offers library.read
GET /api/v1/interactions/trade-offers/targets library.read
GET /api/v1/interactions/trade-offers/limits library.read
GET /api/v1/interactions/trade-offers/pokemon library.read
* POST /api/v1/interactions/trade-offers library.read
* GET /api/v1/interactions/trade-offers/{oid} library.read
* POST /api/v1/interactions/trade-offers/{oid}/accept library.read
* POST /api/v1/interactions/trade-offers/{oid}/decline library.read
* POST /api/v1/interactions/trade-offers/{oid}/cancel library.read
GET /api/v1/interactions/auto-settings library.read
PUT /api/v1/interactions/auto-settings library.read
POST /api/v1/interactions/{tid}/cancel library.read
POST /api/v1/interactions/{tid}/recover library.read
GET /api/v1/backups library.backups
DELETE /api/v1/backups/{bid} library.backups
POST /api/v1/backups library.backups
GET /api/v1/backups/{bid}/download library.backups
GET /api/v1/backups/{bid}/inspect library.backups
POST /api/v1/backups/upload library.backups
POST /api/v1/backups/{bid}/load library.backups
POST /api/v1/imports library.backups
POST /api/v1/shutdown library.shutdown
GET HEAD /view/{aid}/{path:path} game
GET HEAD POST /games/{aid}/{path:path} game
""".strip().splitlines()


def served(app):
    for route in app.routes:
        methods = sorted(getattr(route, 'methods', None) or ())
        rights = {str(policy.ROUTE_ACTIONS.get((method, route.path))) for method in methods}
        yield ' '.join([*(methods or ['mount']), route.path, *sorted(rights)])


@pytest.mark.parametrize('auth', ['none', 'accounts'])
def test_the_routes_keep_their_order_and_the_right_each_asks_for(auth, tmp_path, monkeypatch):
    monkeypatch.delenv('AUTH', raising=False)
    manager = Manager(tmp_path, 'http://testserver', auth=auth)
    try:
        routes = list(served(create_app(manager)))
    finally:
        manager.close()
    assert routes == [line.removeprefix('* ') for line in ROUTES if auth == 'accounts' or not line.startswith('* ')]
