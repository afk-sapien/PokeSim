"""Library routes for the adventures themselves and the cartridges they start from."""
import asyncio

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from .. import config
from ..desktop_setup import MAX_ROM
from ..request_body import after_body, json_body
from . import inbox, policy
from .errors import Conflict
from .registry import identifier

FROZEN = 'Settings are frozen until the trade is resolved'


def problems_for(manager, actor, rows):
    """The watchdog's problems `actor` may read. `rows` are the adventures they can see."""
    attention = manager.watchdog.public()
    if actor.admin:
        return attention
    # Library problems are for admins. A member sees those of adventures they can watch.
    shown = {row['id'] for row in rows}
    return {**attention, 'problems': [problem for problem in attention['problems'] if problem['adventure_id'] in shown]}


def new_settings(manager, data):
    return manager.validate_adventure_settings({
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


def changed_settings(manager, adventure, changes):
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


def write_edit(manager, aid, data, stopped):
    adventure = manager.registry.adventure(aid)
    if manager.coordinator.reserved(aid):
        raise Conflict(FROZEN)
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
        values['settings'] = changed_settings(manager, adventure, data['settings'])
    return manager.registry.update(aid, **values) if values else adventure


def install(app, manager, access):
    install_reads(app, manager)
    install_cartridges(app, manager, access)
    install_lifecycle(app, manager, access)
    install_removal(app, manager, access)
    install_edits(app, manager, access)


def install_reads(app, manager):
    def listed(row, actor):
        return {**row, 'resources': manager.supervisor.resources(row['id']), 'access': policy.adventure_role(actor, row)}

    @app.get('/api/v1/adventures')
    def adventures(request: Request):
        actor = request.state.actor
        rows = policy.visible_adventures(actor, manager.registry.adventures())
        return {'adventures': [listed(row, actor) for row in rows], 'attention': problems_for(manager, actor, rows),
                **inbox.summary(manager, actor)}

    @app.get('/api/v1/adventures/{aid}')
    def adventure(aid: str, request: Request):
        return listed(manager.registry.adventure(aid), request.state.actor)


def install_cartridges(app, manager, access):
    def shelf(request):
        """Whose adventures the Library shelf lists: a member's own under accounts, otherwise everyone's."""
        return access.owner_of(request) if manager.auth_mode == 'accounts' and not request.state.actor.admin else None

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
        result = await asyncio.to_thread(manager.assets.add_cartridge, raw, slot, access.owner_of(request))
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


def install_lifecycle(app, manager, access):
    """Create, start and stop."""
    owner_of, save = access.owner_of, access.save

    @app.post('/api/v1/adventures')
    async def create(request: Request):
        manager.check_available()
        data = await json_body(request)
        settings = new_settings(manager, data)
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


def install_removal(app, manager, access):
    """Delete and archive."""
    save = access.save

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


def install_edits(app, manager, access):
    """Change an adventure's name, place and settings."""
    save = access.save

    @app.patch('/api/v1/adventures/{aid}')
    async def edit(aid: str, request: Request):
        manager.check_available()
        data = await json_body(request)
        if set(data) - {'name', 'settings', 'archived'}:
            raise Conflict('Unsupported adventure changes')
        stopped = 'Archive state can only change while stopped'

        def write():
            return write_edit(manager, aid, data, stopped)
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
                raise Conflict(FROZEN)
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
