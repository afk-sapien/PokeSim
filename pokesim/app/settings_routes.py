"""Library routes for its settings: nicknames, artwork, the watchdog, running caps and notifications."""
import asyncio
import json

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from ..build_info import build_info
from ..request_body import json_body
from ..web import pages
from . import policy
from .adventure_routes import problems_for
from .policy import can


def install(app, manager, access):
    install_nicknames(app, manager, access)
    install_artwork(app, manager)
    install_watchdog(app, manager)
    install_running_caps(app, manager, access)
    install_notifications(app, manager)


def install_nicknames(app, manager, access):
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
        await run_in_threadpool(access.save, request, lambda: save_parts(manager.registry, validate_parts(
            {**nickname_defaults(), **saved_parts(manager.registry), **changes})))
        pending = await asyncio.to_thread(manager.supervisor.update_nicknames)
        return {**settings(request), 'pending': pending}


def install_artwork(app, manager):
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


def install_watchdog(app, manager):
    @app.get('/api/v1/watchdog')
    def watchdog(request: Request):
        actor = request.state.actor
        return problems_for(manager, actor, policy.visible_adventures(actor, manager.registry.adventures()))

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


def install_running_caps(app, manager, access):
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
        return await run_in_threadpool(access.save, request, write)


def install_notifications(app, manager):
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
