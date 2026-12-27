"""Library routes for trades between adventures: automatic ones, the trade builder and trade offers."""
import asyncio

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from ..request_body import json_body
from . import trade_settings
from .ownership import owned_by
from .policy import can
from .registry import validate_id


class TradeRights:
    """What the person asking may do with the adventures a trade names."""

    def __init__(self, manager):
        self.manager = manager

    def require(self, request, action, *aids):
        """Refuse unless this person may do `action` on every adventure named. Trades with
        someone else's adventure go through trade offers."""
        actor = request.state.actor
        if actor.admin:
            return
        for aid in aids:
            row = self.watched(actor, aid)
            if not can(actor, action, row):
                raise HTTPException(403, 'You cannot trade for this adventure. Send its owner an offer instead'
                                    if action == 'adventure.own' else 'You cannot trade for this adventure')

    def named(self, aid):
        try:
            return self.manager.registry.adventure(validate_id(aid))
        except (KeyError, ValueError, TypeError):
            raise HTTPException(404, 'Adventure not found') from None

    def watched(self, actor, aid):
        row = self.named(aid)
        if not can(actor, 'adventure.watch', row):
            raise HTTPException(404, 'Adventure not found')
        return row

    def owned_ids(self, request):
        """The adventures this person owns, or None for an admin, who sees every one."""
        actor = request.state.actor
        if actor.admin:
            return None
        return {row['id'] for row in self.manager.registry.adventures() if can(actor, 'adventure.own', row)}

    def participants(self, tid):
        try:
            return self.manager.registry.transaction(validate_id(tid))['plan']['participants']
        except (KeyError, ValueError):
            raise HTTPException(404, 'Trade not found') from None

    def open_to_offers(self, request, aid):
        """Refuse unless this person manages the adventure, or it is shared with them and its owner
        takes offers for it. Open to offers never shows an adventure to someone it is not shared with."""
        actor = request.state.actor
        row = self.named(aid)
        if actor.admin or can(actor, 'adventure.manage', row):
            return row
        if not can(actor, 'adventure.watch', row):
            raise HTTPException(404, 'Adventure not found')
        if not row['archived'] and trade_settings.get(self.manager.registry, row['id'])['open_to_offers']:
            return row
        raise HTTPException(403, 'This adventure does not take trade offers')

    def offer_side(self, request, oid, side):
        offer = self.manager.registry.trade_offer(validate_id(oid))
        self.require(request, 'adventure.manage', offer[side])
        return offer


def offer_targets(manager, request, from_id, from_key):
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


def auto_settings_public(manager, aid):
    manager.registry.adventure(aid)
    return {'adventure_id': aid, **trade_settings.get(manager.registry, aid),
            'viewer_only': manager.builder.viewer_only(aid)}


def install(app, manager):
    rights = TradeRights(manager)
    require = rights.require
    install_trades(app, manager, rights)
    install_builder(app, manager, rights)
    install_offers(app, manager, rights)
    install_auto_settings(app, manager, rights)

    @app.post('/api/v1/interactions/{tid}/cancel')
    async def cancel(tid: str, request: Request):
        if not request.state.actor.admin:
            await run_in_threadpool(lambda: require(request, 'adventure.own', *rights.participants(tid)))
        return await asyncio.to_thread(manager.coordinator.cancel, tid)

    @app.post('/api/v1/interactions/{tid}/recover')
    async def recover(tid: str, request: Request):
        if not request.state.actor.admin:
            await run_in_threadpool(lambda: require(request, 'adventure.own', *rights.participants(tid)))
        manager.registry.transaction(tid)
        manager.background(manager.coordinator.recover_one, tid)
        return manager.registry.transaction(tid)


def install_trades(app, manager, rights):
    @app.get('/api/v1/interactions')
    def interactions(request: Request):
        status = manager.coordinator.status()
        owned = rights.owned_ids(request)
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
        rights.require(request, 'adventure.own', data.get('left_id'), data.get('right_id'))
        row = await asyncio.to_thread(manager.coordinator.propose, data, request.state.actor)
        manager.background(manager.coordinator.execute, row['id'])
        return row


def install_builder(app, manager, rights):
    """Trade builder: the owner picks a Pokémon in two of their adventures and trades them."""
    require = rights.require

    @app.get('/api/v1/interactions/trade-builder/targets')
    async def trade_builder_targets(request: Request, from_id: str, from_key: str | None = None):
        await run_in_threadpool(require, request, 'adventure.own', from_id)
        owned = await run_in_threadpool(rights.owned_ids, request)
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


def install_offers(app, manager, rights):
    """Trade offers: one adventure asks another, often someone else's, for a trade. Accepting queues a manual trade."""
    require, open_to_offers = rights.require, rights.open_to_offers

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
        return await asyncio.to_thread(offer_targets, manager, request, validate_id(from_id), from_key)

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
        await run_in_threadpool(rights.offer_side, request, oid, 'to_id')
        offer = await asyncio.to_thread(manager.offers.accept, oid, request.state.actor, data.get('to_key'),
                                        data.get('confirm', False))
        if offer['status'] == 'accepted':
            manager.background(manager.coordinator.drain_manual)
        return offer

    @with_accounts(app.post('/api/v1/interactions/trade-offers/{oid}/decline'))
    async def decline_trade_offer(oid: str, request: Request):
        await run_in_threadpool(rights.offer_side, request, oid, 'to_id')
        return await asyncio.to_thread(manager.offers.decline, oid, request.state.actor)

    @with_accounts(app.post('/api/v1/interactions/trade-offers/{oid}/cancel'))
    async def cancel_trade_offer(oid: str, request: Request):
        await run_in_threadpool(rights.offer_side, request, oid, 'from_id')
        return await asyncio.to_thread(manager.offers.withdraw, oid)


def install_auto_settings(app, manager, rights):
    """Automatic trading settings: on or off, per adventure."""
    @app.get('/api/v1/interactions/auto-settings')
    async def auto_settings(request: Request, adventure_id: str):
        await run_in_threadpool(rights.require, request, 'adventure.watch', adventure_id)

        def read():
            aid = validate_id(adventure_id)
            # Only the owner changes these switches. The page hides them from everyone else.
            return {**auto_settings_public(manager, aid),
                    'can_change': can(request.state.actor, 'adventure.own', manager.registry.adventure(aid))}
        return await asyncio.to_thread(read)

    @app.put('/api/v1/interactions/auto-settings')
    async def set_auto_settings(adventure_id: str, request: Request):
        manager.check_available()
        await run_in_threadpool(rights.require, request, 'adventure.own', adventure_id)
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
            return auto_settings_public(manager, aid)
        return await asyncio.to_thread(write)
