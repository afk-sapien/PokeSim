"""The Pokédex, the PC, the trading page and the sprites of an adventure."""
from __future__ import annotations

from functools import lru_cache
import hashlib
from typing import Literal

from fastapi import Header, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel

from .. import config
from ..trade import preferences
from .serving import fast_json, pick, view_only

# The page polls trading, state and the Pokédex every few seconds. Full Pokémon records
# (moves, stats, experience) stay available to Python callers through emu.status(); the
# routes below send each page only what it draws.
OFFER_FIELDS = ('trade_key', 'dex', 'species', 'name', 'nick', 'level', 'box', 'position', 'slot', 'egg', 'shiny',
                'perfect_dvs', 'preference', 'editable', 'setting')
HOLDER_FIELDS = ('dex', 'species', 'nick', 'name', 'level', 'dv_stars', 'shiny', 'egg', 'box', 'position', 'slot')


class TradePreference(BaseModel):
    key: str
    state: Literal['auto', 'first', 'keep', 'offered', 'withdrawn', 'locked', 'unlocked']


class ReleaseRequest(BaseModel):
    key: str
    box: int
    position: int
    confirm: str = ''
    cancel: bool = False


class PcFavor(BaseModel):
    favor: Literal['shiny', 'dvs'] | None = None


def slim_offers(result):
    """Trading pages draw an offer's name, place and controls, never its moves or stats."""
    if isinstance(result, dict) and isinstance(result.get('offers'), list):
        result = {**result, 'offers': [pick(mon, OFFER_FIELDS) for mon in result['offers']]}
    return result


def live_status(*args, **kwargs):
    from .pokedex import live_status as implementation
    return implementation(*args, **kwargs)


def pc_values(game, payload, live=True):
    """Add each boxed Pokémon's PC value (pcvalue.annotate), the owner's pending requests and the
    Favor setting. The PC draws without them while the adventure is busy. The values wait on the
    game, so ?values=0 leaves them out for a page that draws the boxes first or never shows them."""
    from ..pcvalue import DEADLOCK  # pcvalue loads Red and Blue data, which a Gold-only Library lacks
    emu, store = game.emu, game.store
    storage = payload.get('storage')
    try:
        values, deadlock = emu.pc_values() if live and hasattr(emu, 'pc_values') else ({}, False)
    except (RuntimeError, TimeoutError, ValueError):
        values, deadlock = {}, False
    requests = store.release_requests()
    if isinstance(storage, dict):
        party, boxed = payload.get('party') or [], storage.get('pokemon') or []
        rows = [*party, *boxed]
        # A request marks the one Pokémon it names, never its twin (preferences.picked).
        asked = {index - len(party) for index in
                 preferences.picked(requests, [preferences.base(mon.get('trade_key')) for mon in rows],
                                    rows.__getitem__)}

        # A field is sent only when set, so a full PC stays inside the page's payload budget.
        def mark(index, mon):
            value = values.get((mon.get('box', 0) - 1, mon.get('position', 0) - 1))
            return {**mon, **({'pc_value': value} if value else {}),
                    **({'release_requested': True} if index in asked else {})}
        storage = {**storage, 'pokemon': [mark(index, mon) for index, mon in enumerate(boxed)]}
    return {**payload, 'storage': storage, 'pc_favor': store.pc_favor(),
            'pc_deadlock': DEADLOCK if deadlock else None}


def pokedex_status(game, plan=True, records=True):
    emu, store = game.emu, game.store
    status = emu.status()
    league_rewards = status.get('league_rewards', {}) if getattr(config, 'LEAGUE_REWARDS', False) else None
    if game.gen2:
        from ..gen2.web import live_status as gen2_live_status
        # The PC and Trading pages never draw the Pokédex plan, the costliest part to build.
        payload = gen2_live_status(status.get("game"), (status.get("strategy") or {}).get("collection"),
                                   league_rewards=league_rewards, plan=plan, data=emu.data)
        from ..gen2.tracking import apply as achievements
        from ..gen2.league import apply as league_partners
        return preferences.apply(achievements(league_partners(payload, store, emu.data), store, emu.data), store.trade_preferences())
    payload = live_status(status.get("game"), (status.get("strategy") or {}).get("collection"),
                          league_rewards=league_rewards, records=records)
    from ..catches import status as catch_status
    payload['catches'] = catch_status(store)
    from ..league_partners import apply as league_partners
    payload = league_partners(payload, store)
    from ..milestones import apply as milestones
    return preferences.apply(milestones(payload, store), store.trade_preferences())


def page_view(game, payload, view, values):
    """What the page that asked for ``view`` draws of the Pokédex status."""
    if view == 'party':
        # The Live page's popup draws one party member as the PC does, lock included, never the boxes.
        return {**{key: value for key, value in payload.items() if key not in ('plan', 'storage', 'daycare')},
                'viewer_only': view_only()}
    if view == 'pc':
        # The PC draws party and boxes in full but never the collection plan. It hides the lock for watchers.
        return {**pc_values(game, {key: value for key, value in payload.items() if key != 'plan'}, values),
                'viewer_only': view_only()}
    if view == 'dex':
        # The Pokédex lists who holds each species, never their moves or stats.
        storage = payload.get('storage')
        if isinstance(storage, dict):
            storage = {**storage, 'pokemon': [pick(mon, HOLDER_FIELDS) for mon in storage.get('pokemon') or []]}
        return {**payload, 'party': [pick(mon, HOLDER_FIELDS) for mon in payload.get('party') or []],
                'storage': storage, 'daycare': payload.get('daycare') and pick(payload['daycare'], HOLDER_FIELDS)}
    return payload


class ReferenceData:
    """The Pokédex reference of each version this game can show, with the version it shows by default."""

    def __init__(self, game):
        self.emu = game.emu
        if game.gen2:
            from ..gen2.web import Reference
            self.json, self.default = Reference(self.emu.data).json, self.emu.data.game
            self.versions = (self.default,)
        else:
            from .pokedex import DEFAULT_VERSION, VERSIONS, reference_json
            self.json, self.default, self.versions = reference_json, DEFAULT_VERSION, VERSIONS
        # Species reference data never changes while the adventure runs, so it is built,
        # and given a validator, once per version.
        self.answer = lru_cache(maxsize=8)(self.build)

    def build(self, version):
        body = self.json(version)
        return body, '"' + hashlib.sha256(body).hexdigest()[:32] + '"'

    def shown(self, version):
        if version is None and len(self.versions) == 1:
            # A Gen II adventure only ever has its own cartridge's Pokédex.
            version = self.default
        if version is None:
            collection = (self.emu.status().get("strategy") or {}).get("collection") or {}
            version = collection.get("version") or self.default
        if version not in self.versions:
            raise HTTPException(400, "Unknown game version")
        return version


def install_pokedex(app, game):
    reference = ReferenceData(game)

    @app.get("/api/pokedex")
    def pokedex_reference(version: str | None = Query(None), if_none_match: str | None = Header(None)):
        body, etag = reference.answer(reference.shown(version))
        headers = {'ETag': etag, 'Cache-Control': 'private, no-cache'}
        if if_none_match and etag in (tag.strip().removeprefix('W/') for tag in if_none_match.split(',')):
            return Response(status_code=304, headers=headers)
        return Response(body, media_type="application/json", headers=headers)

    @app.get("/api/pokedex/status")
    def pokedex_route(view: Literal['pc', 'dex', 'party'] | None = Query(None), values: bool = Query(True)):
        # The popup never draws a boxed Pokémon and the Pokédex only who holds each species.
        payload = pokedex_status(game, plan=view not in ('pc', 'party'), records=view not in ('party', 'dex'))
        return fast_json(page_view(game, payload, view, values))


def install_trading_page(app, game):
    @app.get('/trading', response_class=HTMLResponse)
    def trading_page():
        # Trades need the Library. A game served on its own keeps its trade locks on the PC page.
        return game.page('adventure-trading.html') if game.base_path else RedirectResponse('/pc')


def install_trading(app, game):
    emu, store, gen2, base_path, adventure_id = game.emu, game.store, game.gen2, game.base_path, game.adventure_id

    @app.get('/api/trading')
    def trading_status():
        from . import trading
        participant = getattr(app.state, 'participant', None)
        if not gen2 and base_path and participant is not None:
            # The library's broker reads this inventory, so the page shows the same one.
            payload = participant.runtime.call(participant.inventory)
        else:
            payload = pokedex_status(game, plan=not gen2)
        if gen2:
            from ..gen2.trading import status

            def build():
                return status(emu, payload, adventure_id)
            # The offers read the cartridge's memory, the player's trainer ID among the release owners, and pyboy
            # lends it to one thread at a time. While the game plays they are read on its thread.
            try:
                result = emu.call(build, timeout=10) if emu.thread.is_alive() else build()
            except TimeoutError as error:
                raise HTTPException(503, 'The game is busy. Try again in a moment.') from error
            return fast_json(slim_offers({**result, 'viewer_only': view_only()}))
        if base_path:
            result = trading.unavailable(payload, adventure_id, 'Useful exchanges happen automatically with eligible adventures in this library.')
            result.update(connected=True, managed=True, trading={'managed': True, 'enabled': True})
            return slim_offers({**result, 'viewer_only': view_only(),
                                'holding': bool(store.get('trade_hold'))})
        result = trading.unavailable(payload, payload['version'], 'Trades need this game in a PokeSim Library.')
        return slim_offers({**result, 'viewer_only': view_only(),
                            'holding': bool(store.get('trade_hold'))})


def cancel_release(game, choice):
    """Drop every saved request that names this copy, such as one saved while it had a twin."""
    store, payload = game.store, pokedex_status(game, plan=False)
    rows = [*(payload.get('party') or []), *((payload.get('storage') or {}).get('pokemon') or [])]
    spot = next((index for index, mon in enumerate(rows) if mon.get('trade_key') == choice.key
                 and (mon.get('box'), mon.get('position')) == (choice.box, choice.position)), None)
    roots = [preferences.base(mon.get('trade_key')) for mon in rows]
    for key in store.release_requests():
        if key == choice.key or spot in preferences.answering(key, roots, rows.__getitem__):
            store.set_release_request(key, '')


def install_pc(app, game):
    emu, store = game.emu, game.store

    @app.post('/api/pc/release')
    def pc_release(choice: ReleaseRequest):
        """Ask for a boxed Pokémon to go first at the next PC visit, or cancel that request."""
        if view_only():
            raise HTTPException(403, 'This instance is view-only')
        if choice.cancel:
            cancel_release(game, choice)
            return {'ok': True, 'request': None}
        try:
            value = emu.request_release(choice.box - 1, choice.position - 1, choice.key, choice.confirm)
        except (ValueError, RuntimeError, TimeoutError) as error:
            raise HTTPException(409, str(error)) from error
        return {'ok': True, 'request': value}

    @app.post('/api/pc/favor')
    def pc_favor(choice: PcFavor):
        """Favor shiny or Favor DVs doubles that part of every PC score."""
        if view_only():
            raise HTTPException(403, 'This instance is view-only')
        store.set('pc_favor', choice.favor)
        return {'ok': True, 'favor': choice.favor}

    @app.post('/api/trading/preferences')
    def trading_preference(choice: TradePreference):
        if view_only():
            raise HTTPException(403, 'This instance is view-only')
        try:
            emu.set_trade_preference(choice.key, choice.state)
        except (ValueError, RuntimeError, TimeoutError) as error:
            raise HTTPException(409, str(error)) from error
        return {'ok': True}


def install_sprites(app, game):
    store, gen2 = game.store, game.gen2

    @app.get("/sprites/shiny/{dex}.png")
    def shiny_sprite(dex: int):
        # Only Generation II has shiny palettes. Without a shiny image the normal one stands in.
        if gen2 and 1 <= dex <= 251:
            path = (store.dir / "sprites" / "shiny" / f"{dex}.png").resolve()
            if path.parent == (store.dir / "sprites" / "shiny").resolve() and path.is_file():
                return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, no-cache"})
        return sprite(dex)

    @app.get("/sprites/{dex}.png")
    def sprite(dex: int):
        if not 1 <= dex <= (251 if gen2 else 151):
            raise HTTPException(404)
        path = (store.dir / "sprites" / f"{dex}.png").resolve()
        root = (store.dir / "sprites").resolve()
        if path.parent == root and path.is_file():
            return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, no-cache"})
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96">'
               f'<rect width="96" height="96" rx="20" fill="#e5ece6"/>'
               f'<circle cx="48" cy="39" r="19" fill="#719389"/>'
               f'<text x="48" y="79" text-anchor="middle" font-family="sans-serif" '
               f'font-size="18" fill="#27463d">{dex:03d}</text></svg>')
        return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-cache"})
