from __future__ import annotations

import asyncio
import contextvars
from functools import lru_cache
import hashlib
import hmac
import json
import math
import httpx
from pathlib import Path
import re
import secrets
import threading
import zlib

from fastapi import FastAPI, HTTPException, Query, Header
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Literal

from .. import config, stall_truth
from ..capability import CAPABILITY_ERRORS
from ..planning.catalogue import LIMIT as CATALOGUE_LIMIT
from .event_page import render_event
from .feed import render_feed
from .journal_art import annotate as species_art, species_index
from .pages import GEN2_CONTEXT, render_game_page
from .security import LEASE_HEADER, ROLE_HEADER, ROLES_BELOW_OWNER, VIEWER_HEADER, role_allows, viewer_allows
from ..trade import preferences

STATIC = Path(__file__).parent / "static"
BUTTONS = ('up', 'down', 'left', 'right', 'a', 'b', 'start', 'select')
# The longest an open screen stream stays silent. The library's proxy gives up on a child after 30.
STREAM_KEEPALIVE_SECONDS = 10
# Set for each request that arrived through a /view/ link.
VIEWING = contextvars.ContextVar('pokesim_viewing', default=False)
# The adventure role the library named for this request. Without accounts everyone is the owner.
ROLE = contextvars.ContextVar('pokesim_role', default='owner')
# What a player may send to api/control. Everything else there needs Can manage, and restart the owner.
PLAYER_CONTROLS = frozenset({'press', 'take_control', 'resume'})


class FrameBell:
    """Wakes each open screen stream as soon as the game publishes a frame.

    One thread waits on the emulator's frame condition while a stream is open and ends after the last
    one closes. An emulator without that condition never rings, and its streams poll as before."""

    def __init__(self, emu):
        cond = getattr(emu, 'frame_cond', None)
        self.emu, self.cond = emu, cond if isinstance(cond, threading.Condition) else None
        self.lock = threading.Lock()
        self.streams = {}
        self.thread = None

    def join(self):
        event = asyncio.Event()
        if self.cond is not None:
            with self.lock:
                self.streams[event] = asyncio.get_running_loop()
                if self.thread is None:
                    self.thread = threading.Thread(target=self._ring, name='pokesim-frame-bell', daemon=True)
                    self.thread.start()
        return event

    def leave(self, event):
        with self.lock:
            self.streams.pop(event, None)

    def _ring(self):
        seq = self.emu.frame_seq
        while True:
            with self.cond:
                fresh = self.cond.wait_for(lambda: self.emu.frame_seq != seq, timeout=1)
                seq = self.emu.frame_seq
            with self.lock:
                if not self.streams:
                    self.thread = None
                    return
                waiting = list(self.streams.items()) if fresh else []
            for event, loop in waiting:
                try:
                    loop.call_soon_threadsafe(event.set)
                except RuntimeError:    # that stream's loop has closed
                    self.leave(event)


def view_only():
    """True when this request may not change the adventure itself: a view link, a player, or VIEWER_ONLY."""
    return config.VIEWER_ONLY or VIEWING.get() or ROLE.get() in {'viewer', 'player'}


def control_allowed(action):
    role = ROLE.get()
    if config.VIEWER_ONLY or VIEWING.get() or role == 'viewer':
        return False
    if role == 'player':
        return action in PLAYER_CONTROLS
    return role == 'owner' or action != 'restart'


# Ownership barriers: a save from before one of these would undo a completed trade or custom reward.
REWIND_BARRIERS = (('trade_barrier', 'trade_id', 'This save predates the latest completed trade'),
                   ('custom-reward-barrier-v1', 'reward_id', 'This save predates the latest custom reward or purchase'))


def rewind_refusal(store, state_name):
    """Why this save cannot be loaded, or None. The emulator enforces the same barriers.

    A damaged save is refused here too, before the game keeps the present and records the owner's
    give-up for a rewind that cannot run.
    """
    try:
        metadata = store.checkpoint_metadata(store.state_path(state_name)) or {}
    except (ValueError, OSError, EOFError, zlib.error):
        return 'This save is damaged and cannot be loaded'
    for key, field, message in REWIND_BARRIERS:
        barrier = store.get(key)
        if barrier and metadata.get(field) != barrier:
            return message
    return None


# The page polls trading, state and the Pokédex every few seconds. Full Pokémon records
# (moves, stats, experience) stay available to Python callers through emu.status(); the
# routes below send each page only what it draws.
OFFER_FIELDS = ('trade_key', 'dex', 'species', 'name', 'nick', 'level', 'box', 'position', 'slot', 'egg', 'shiny',
                'perfect_dvs', 'preference', 'editable', 'setting')
HOLDER_FIELDS = ('dex', 'species', 'nick', 'name', 'level', 'dv_stars', 'shiny', 'egg', 'box', 'position', 'slot')


def pick(mon, fields):
    return {key: mon[key] for key in fields if key in mon} if isinstance(mon, dict) else mon


def slim_offers(result):
    """Trading pages draw an offer's name, place and controls, never its moves or stats."""
    if isinstance(result, dict) and isinstance(result.get('offers'), list):
        result = {**result, 'offers': [pick(mon, OFFER_FIELDS) for mon in result['offers']]}
    return result


def without_stored_pokemon(status):
    """Live state without the boxed Pokémon list, the bulk of the payload. Box counts stay."""
    game = status.get('game') if isinstance(status, dict) else None
    storage = game.get('storage') if isinstance(game, dict) else None
    if not isinstance(storage, dict) or 'pokemon' not in storage:
        return status
    return {**status, 'game': {**game, 'storage': {key: value for key, value in storage.items() if key != 'pokemon'}}}


# The plan fields the Live and Stats pages draw. The rest of the plan, the Red, Blue and Yellow collection
# list above all, is for the Pokédex, the bots and tools, which read the default view.
LIVE_PLAN_FIELDS = ('objective', 'goal', 'next', 'reason', 'action', 'visited_tiles', 'pin', 'trainee', 'trainee_goal')


def live_view(status):
    """Live state for the live page, which reads it every 2 seconds: the plan trimmed to what it draws."""
    strategy = status.get('strategy') if isinstance(status, dict) else None
    if not isinstance(strategy, dict):
        return status
    plan = pick(strategy, LIVE_PLAN_FIELDS)
    collection = strategy.get('collection')
    if isinstance(collection, dict) and 'version' in collection:
        plan['collection'] = {'version': collection['version']}
    return {**status, 'strategy': plan}


def status_summary(status):
    """What the supervisor and backups read: playback, health and pace, with no game data. The worker
    judges its own progress (StallWatch) and sends the quiet time in ``progress``, so the library
    watchdog keeps no fingerprint of the game. It reads only whether every box is full."""
    if not isinstance(status, dict):
        return status
    game = status.get('game') or {}
    storage = game.get('storage') or {}
    counts, capacity = storage.get('box_counts') or (), storage.get('capacity')
    watch = {'boxes_full': bool(counts and capacity and all(count >= capacity for count in counts))}
    return {**{key: value for key, value in status.items() if key not in ('game', 'strategy')},
            'game': {key: game[key] for key in ('map_name', 'playtime') if key in game}, 'watch': watch}


def fast_json(payload):
    """The same JSON FastAPI would send, without its per-value encoder walk.

    The PC and Pokédex payloads hold hundreds of Pokémon, and FastAPI's generic
    encoder takes about ten times as long as the standard library on them. Anything
    the standard library cannot write still goes through FastAPI's encoder.
    """
    try:
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    except (TypeError, ValueError):
        return payload
    return Response(body.encode(), media_type='application/json')


def live_status(*args, **kwargs):
    from .pokedex import live_status as implementation
    return implementation(*args, **kwargs)


class Control(BaseModel):
    action: str
    value: str | float | None = None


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


def create_app(emu, store, *, base_path: str = '', adventure_id: str = '', adventure_name: str = '',
               browser_origin: str | None = None) -> FastAPI:
    gen2 = getattr(emu, 'generation', 1) == 2
    if gen2:
        from functools import partial
        from ..gen2.web import Reference, live_status as gen2_status
        from ..gen2.web import live_party as gen2_party
        gen2_live_status = partial(gen2_status, data=emu.data)
        live_party = partial(gen2_party, data=emu.data)
        reference_json = Reference(emu.data).json
        DEFAULT_VERSION = emu.data.game
        VERSIONS = (DEFAULT_VERSION,)
    else:
        from .pokedex import DEFAULT_VERSION, VERSIONS, live_party, reference_json
    try:
        if gen2:
            journal_species = species_index({dex: row.get('name') for dex, row in emu.data.species.items()})
        else:
            from ..ram import DEX_NAMES
            journal_species = species_index(DEX_NAMES)
    except Exception:
        journal_species = {}
    if base_path and not re.fullmatch(r'/games/[A-Za-z0-9_-]+', base_path):
        raise ValueError('Invalid adventure base path')
    view_path = base_path.replace('/games/', '/view/', 1)

    def base():
        return view_path if VIEWING.get() else base_path

    def page(name: str, **context):
        return render_game_page(name, base_path=base(), adventure_id=adventure_id, viewer=VIEWING.get(),
                                adventure_name=adventure_name, **(GEN2_CONTEXT if gen2 else {}), **context)

    app = FastAPI(title="pokesim", docs_url=None, redoc_url=None, openapi_url=None)
    export_lock = threading.Lock()
    frozen = getattr(emu, 'frozen', False) is True
    if browser_origin is not None:
        from .security import install_browser_boundary
        install_browser_boundary(app, browser_origin)

    @app.middleware('http')
    async def viewer_boundary(request, call_next):
        # The one gate for watchers, through a view link or a Can watch share: they only watch,
        # and never read saves. The library refuses a view link's changes first, so this
        # message reaches a signed-in watcher.
        viewing = request.headers.get(VIEWER_HEADER) == '1'
        if viewing and not viewer_allows(request.method, request.url.path):
            return JSONResponse({'detail': 'You can only watch this adventure'}, status_code=403)
        role = request.headers.get(ROLE_HEADER)
        role = 'viewer' if viewing else role if role in ROLES_BELOW_OWNER else 'owner'
        if not role_allows(role, request.method, request.url.path):
            return JSONResponse({'detail': 'Your role on this adventure does not allow this'}, status_code=403)
        # A save download only reads the stopped adventure's files.
        if frozen and request.method not in {'GET', 'HEAD'} and request.url.path != '/api/export-save':
            return JSONResponse({'detail': 'This adventure is stopped. Start it to make changes.'}, status_code=409)
        token = VIEWING.set(viewing)
        role_token = ROLE.set(role)
        try:
            return await call_next(request)
        finally:
            ROLE.reset(role_token)
            VIEWING.reset(token)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.mount("/shots", StaticFiles(directory=store.shots), name="shots")

    @app.get("/", response_class=HTMLResponse)
    def index():
        return page('index.html')

    @app.get("/pokedex", response_class=HTMLResponse)
    def pokedex_page():
        return page('pokedex.html')

    @app.get("/team", response_class=HTMLResponse)
    def team_page():
        return RedirectResponse(f"{base()}/#team", status_code=307)

    @app.get("/journey", response_class=HTMLResponse)
    def journey_page():
        return RedirectResponse(f"{base()}/#journey-progress", status_code=307)

    @app.get("/pc", response_class=HTMLResponse)
    def pc_page():
        return page('pc.html')

    @app.get("/journal", response_class=HTMLResponse)
    def journal_page():
        return page('journal.html')

    @app.get('/journal/stats')
    def legacy_statistics_page():
        return RedirectResponse(f'{base()}/stats', status_code=308)

    @app.get('/stats', response_class=HTMLResponse)
    def statistics_page():
        return page('statistics.html')

    @app.get('/stats/pokemon', response_class=HTMLResponse)
    def pokemon_statistics_page():
        return page('activity.html', ledger_kind='pokemon', ledger_title='Pokémon stats',
                    ledger_lede='Every species: met, defeated, caught, traded and held.',
                    pokemon_current=' aria-current="page"', items_current='')

    @app.get('/stats/items', response_class=HTMLResponse)
    def item_statistics_page():
        return page('activity.html', ledger_kind='items', ledger_title='Item stats',
                    ledger_lede='Every item: bought, used and in the bag now.',
                    pokemon_current='', items_current=' aria-current="page"')

    @app.get('/item-artwork')
    def item_artwork():
        # The Library answers this before it reaches the game with its item icon setting.
        # A game served on its own has no icon pack, so its item ledger keeps the plain marks.
        return {'active': None, 'revision': None}

    @app.get('/api/statistics/activity')
    def activity_statistics():
        if gen2:
            from ..activity_ledger import gen2_status
            from ..gen2.champion_shop import status as gen2_shop
            return {**gen2_status(emu.data, (emu.status() or {}).get('game'), store),
                    'champion_shop': gen2_shop(store, emu.data)}
        from ..activity_ledger import status
        from ..champion_shop import status as shop_status
        return {**status(store, emu.status().get('game')), 'champion_shop': shop_status(store)}

    def shiny_names():
        if not gen2:
            from ..ram import DEX_NAMES
            return DEX_NAMES
        return {entry['dex']: entry['name'] for entry in emu.data.species.values() if 1 <= entry.get('dex', 0) <= 251}

    def shiny_records(shinies):
        """The ledger's counts with the newest shiny log entries and how many of each species there were."""
        from .. import shiny
        generation, names = 2 if gen2 else 1, shiny_names()
        with store.reading() as db:
            return {**shinies, 'log': shiny.log(db, generation, names), 'species': shiny.species(db, generation, names)}

    @app.get('/api/shiny-log')
    def shiny_log(before: int = Query(ge=1)):
        """Older shiny log entries than the receipt ``before``, a page at a time."""
        from ..shiny import OLDER_PAGE, log
        with store.reading() as db:
            return log(db, 2 if gen2 else 1, shiny_names(), OLDER_PAGE, before)

    def hunt_species(dex):
        return shiny_names().get(dex)

    def hunt_places(mid):
        """The map's display name for the running hunt, or None for a map without one."""
        if gen2:
            return emu.data.maps.get(mid, {}).get('name')
        from ..ram import MAP_NAMES
        return MAP_NAMES.get(mid)

    def current_hunt():
        """The running hunt, or None while none runs or a trade has the game."""
        from ..progress_events import paged
        from ..statistics import running_hunt
        return running_hunt(store, hunt_species, hunt_places) if paged(emu, store) else None

    def recent_moments(periods):
        """The recent windows, each moment with the species the journal draws for it."""
        for period in periods.values():
            for row in period['moments']:
                species_art(row, journal_species)
        return periods

    @app.get('/api/statistics')
    def statistics(since: float | None = Query(None, ge=0)):
        """``since`` is the reader's last visit, which their browser keeps, for the recent window ``last``."""
        from ..statistics import status, recent, overview, highlights, type_view
        from ..adventure_records import status as record_status
        from ..adventure_counters import status as tallies
        from ..money_flow import status as money_flow
        from ..goal_time import status as goal_time
        from ..catch_rates import status as catch_rates
        if gen2:
            from ..gen2.steps import STEPS, status as mew_status
            from ..gen2 import returns as gen2_returns
            from pokecore.gen2.battle_power import battle_power as gen2_power, reference_types, type_outcomes, type_powers
            from ..gen2.tracking import CAPTURES, apply as gen2_goals
            from ..shiny import status as gen2_shiny
            current = emu.status() or {}
            game = current.get('game') or {}
            goals = gen2_goals({'party': game.get('party', []), 'storage': game.get('storage')}, store)['milestones']
            walked = store.get(STEPS) or {}
            shinies = gen2_shiny(store, 2)
            if not shinies['available']:
                # No receipts were kept, so only what is held now is known.
                shinies.update(seen=None, acquired=None)
            held = [mon for mon in game.get('party', []) + (game.get('storage') or {}).get('pokemon', [])
                    if not mon.get('egg')]
            shinies['held'] = sum(bool(mon.get('shiny')) for mon in held)
            shinies = shiny_records(shinies)
            summary = overview(current, {'milestones': goals}, {
                'steps': walked.get('total'), 'available': bool(walked), 'started_at': walked.get('started_at')})
            catches = store.get(CAPTURES) or {'available': False}
            return {**status(store), 'generation': 2,
                    'overview': summary,
                    'milestone_records': record_status(store, 2),
                    'recent': recent_moments(recent(store, since=since, generation=2)),
                    'hunt': current_hunt(),
                    'legendary_returns': gen2_returns.status(store), 'event_returns': gen2_returns.event_status(store),
                    'highlights': highlights(game, (lambda mon: gen2_power(mon, emu.data),
                                                    lambda mon: None if mon.get('egg') else mon.get('dv_total')),
                                             emu.data.species),
                    'types': type_view(game, lambda mon: type_outcomes(mon, emu.data),
                                       lambda mon: type_powers(mon, emu.data),
                                       lambda: [emu.data.type_names.get(kind, str(kind))
                                                for kind in reference_types(emu.data)],
                                       emu.data.species),
                    'collection_records': {'catches': catches,
                                           'rates': catch_rates(store, catches, summary.get('play_clock')),
                                           'perfect_found': goals['perfect_found'],
                                           'perfect_count_is_minimum': goals['perfect_count_is_minimum'],
                                           'shiny': shinies},
                    'mew_returns': mew_status(store), 'tallies': tallies(store),
                    'marathon': ((current.get('strategy') or {}).get('collection') or {}).get('marathon', {}),
                    'money_flow': money_flow(store), 'goal_time': goal_time(store)}
        from ..legendary_returns import status as returns_status
        from ..battle_power import REFERENCE_TYPES, type_outcomes, type_powers
        from ..pokemon import TYPES
        from ..strategy_data import SPECIES
        current = emu.status()
        collection = (current.get('strategy') or {}).get('collection') or {}
        from ..milestones import apply as milestones
        from ..catches import status as catch_status
        records = milestones(current.get('game') or {}, store)
        goals = records['milestones']
        from .. import step_events, mew_returns
        returns = returns_status(store)
        summary, catches = overview(current, records, returns), catch_status(store)
        shinies = shiny_records(records['shiny'])
        return {**status(store), 'overview': summary,
                'milestone_records': record_status(store), 'recent': recent_moments(recent(store, since=since)),
                'hunt': current_hunt(),
                'highlights': highlights(current.get('game')), 'legendary_returns': returns,
                'types': type_view(current.get('game'), type_outcomes, type_powers,
                                   lambda: [TYPES[kind] for kind in REFERENCE_TYPES], SPECIES),
                'event_returns': step_events.status(store), 'mew_returns': mew_returns.status(store),
                'collection_records': {'catches': catches,
                                       'rates': catch_rates(store, catches, summary.get('play_clock')),
                                       'perfect_found': goals['perfect_found'],
                                       'perfect_count_is_minimum': goals['perfect_count_is_minimum'],
                                       'shiny': shinies,
                                       # Off means wild grass, cave and water DVs keep the cartridge's limits.
                                       'fair_wild_dvs': getattr(config, 'FAIR_WILD_DVS', False) is True},
                'marathon': collection.get('marathon', {}), 'tallies': tallies(store),
                'money_flow': money_flow(store), 'goal_time': goal_time(store)}

    @app.get('/trading', response_class=HTMLResponse)
    def trading_page():
        return page('adventure-trading.html' if base_path else 'trading.html')

    @lru_cache(maxsize=8)
    def reference(version):
        # Species reference data never changes while the adventure runs, so it is built,
        # and given a validator, once per version.
        body = reference_json(version)
        return body, '"' + hashlib.sha256(body).hexdigest()[:32] + '"'

    @app.get("/api/pokedex")
    def pokedex_reference(version: str | None = Query(None), if_none_match: str | None = Header(None)):
        if version is None and len(VERSIONS) == 1:
            # A Gen II adventure only ever has its own cartridge's Pokédex.
            version = DEFAULT_VERSION
        if version is None:
            collection = (emu.status().get("strategy") or {}).get("collection") or {}
            version = collection.get("version") or DEFAULT_VERSION
        if version not in VERSIONS:
            raise HTTPException(400, "Unknown game version")
        body, etag = reference(version)
        headers = {'ETag': etag, 'Cache-Control': 'private, no-cache'}
        if if_none_match and etag in (tag.strip().removeprefix('W/') for tag in if_none_match.split(',')):
            return Response(status_code=304, headers=headers)
        return Response(body, media_type="application/json", headers=headers)

    @app.get("/api/pokedex/status")
    def pokedex_route(view: Literal['pc', 'dex', 'party'] | None = Query(None), values: bool = Query(True)):
        # The popup never draws a boxed Pokémon and the Pokédex only who holds each species.
        payload = pokedex_status(plan=view not in ('pc', 'party'), records=view not in ('party', 'dex'))
        if view == 'party':
            # The Live page's popup draws one party member as the PC does, lock included, never the boxes.
            return fast_json({**{key: value for key, value in payload.items() if key not in ('plan', 'storage', 'daycare')},
                              'viewer_only': view_only()})
        if view == 'pc':
            # The PC draws party and boxes in full but never the collection plan. It hides the lock for watchers.
            return fast_json({**pc_values({key: value for key, value in payload.items() if key != 'plan'}, values),
                              'viewer_only': view_only()})
        if view == 'dex':
            # The Pokédex lists who holds each species, never their moves or stats.
            storage = payload.get('storage')
            if isinstance(storage, dict):
                storage = {**storage, 'pokemon': [pick(mon, HOLDER_FIELDS) for mon in storage.get('pokemon') or []]}
            return fast_json({**payload, 'party': [pick(mon, HOLDER_FIELDS) for mon in payload.get('party') or []],
                              'storage': storage, 'daycare': payload.get('daycare') and pick(payload['daycare'], HOLDER_FIELDS)})
        return fast_json(payload)

    def pc_values(payload, live=True):
        """Add each boxed Pokémon's PC value (pcvalue.annotate), the owner's pending requests and the
        Favor setting. The PC draws without them while the adventure is busy. The values wait on the
        game, so ?values=0 leaves them out for a page that draws the boxes first or never shows them."""
        from ..pcvalue import DEADLOCK  # pcvalue loads Red and Blue data, which a Gold-only Library lacks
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

    def pokedex_status(plan=True, records=True):
        status = emu.status()
        league_rewards = status.get('league_rewards', {}) if getattr(config, 'LEAGUE_REWARDS', False) else None
        if gen2:
            # The PC and Trading pages never draw the Pokédex plan, the costliest part to build.
            payload = gen2_live_status(status.get("game"), (status.get("strategy") or {}).get("collection"),
                                       league_rewards=league_rewards, plan=plan)
        else:
            payload = live_status(status.get("game"), (status.get("strategy") or {}).get("collection"),
                                  league_rewards=league_rewards, records=records)
        if gen2:
            from ..gen2.tracking import apply as achievements
            from ..gen2.league import apply as league_partners
            return preferences.apply(achievements(league_partners(payload, store, emu.data), store, emu.data), store.trade_preferences())
        from ..catches import status as catch_status
        payload['catches'] = catch_status(store)
        from ..league_partners import apply as league_partners
        payload = league_partners(payload, store)
        from ..milestones import apply as milestones
        return preferences.apply(milestones(payload, store), store.trade_preferences())

    @app.get('/api/trading')
    def trading_status():
        from . import trading
        participant = getattr(app.state, 'participant', None)
        if not gen2 and base_path and participant is not None:
            # The library's broker reads this inventory, so the page shows the same one.
            payload = participant.runtime.call(participant.inventory)
        else:
            payload = pokedex_status(plan=not gen2)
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
        instance = config.TRADING_INSTANCE or payload['version']
        try:
            result = trading.perspective(payload, trading.board(), instance)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            message = ('Trading is not connected to this game yet.' if not config.TRADING_URL else
                       'Trading is reconnecting. Offers and history will refresh when the coordinator is available.')
            result = trading.unavailable(payload, instance, message)
        return slim_offers({**result, 'viewer_only': view_only(),
                            'holding': bool(store.get('trade_hold'))})

    @app.post('/api/pc/release')
    def pc_release(choice: ReleaseRequest):
        """Ask for a boxed Pokémon to go first at the next PC visit, or cancel that request."""
        if view_only():
            raise HTTPException(403, 'This instance is view-only')
        if choice.cancel:
            # Every saved request that names this copy goes, such as one saved while it had a twin.
            payload = pokedex_status(plan=False)
            rows = [*(payload.get('party') or []), *((payload.get('storage') or {}).get('pokemon') or [])]
            spot = next((index for index, mon in enumerate(rows) if mon.get('trade_key') == choice.key
                         and (mon.get('box'), mon.get('position')) == (choice.box, choice.position)), None)
            roots = [preferences.base(mon.get('trade_key')) for mon in rows]
            for key in store.release_requests():
                if key == choice.key or spot in preferences.answering(key, roots, rows.__getitem__):
                    store.set_release_request(key, '')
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

    @app.get("/api/state")
    def state(storage: bool = Query(False), view: Literal['live'] | None = Query(None)):
        """Live state. `?storage=1` adds the boxed Pokémon list, which the live page never draws.
        `?view=live` trims the plan to the fields the live page draws."""
        status = emu.status()
        if not storage:
            status = without_stored_pokemon(status)
        if view == 'live':
            status = live_view(status)
        if not isinstance(status, dict):
            return status
        game = status.get('game')
        if isinstance(game, dict) and isinstance(game.get('party'), list):
            # A partner's popup draws from this record until the PC's own arrives, so it carries the same stats.
            status = {**status, 'game': {**game, 'party': live_party(game['party'])}}
        return {**status, 'viewer_only': view_only(), 'role': ROLE.get()}

    @app.get("/api/summary")
    def summary():
        """A small health and playback view for the supervisor, which polls every few seconds.

        ``collection`` holds the figures the Library and the adventure comparison show (statistics.comparison).
        """
        current = emu.status()
        status = status_summary(current)
        if not isinstance(status, dict):
            return status
        return {**status, 'collection': collection_figures(current), 'viewer_only': view_only(), 'boot': boot}

    def collection_figures(current):
        from ..state.tracking import PROGRESS_FIELDS, last_progress
        from ..statistics import comparison
        figures = comparison(current, gen2)
        if figures:
            with store.reading() as db:
                row = last_progress(db)
            figures['level100_species'] = row[PROGRESS_FIELDS.index('level100')] if row else None
        return figures

    @app.get("/healthz")
    def health():
        status = emu.health()
        if not status["ok"]:
            raise HTTPException(503, detail=status)
        return status

    @app.get("/api/events")
    def events(limit: int = Query(50, ge=1, le=500), all: int = 0, types: str | None = None, before: int | None = None,
               min_priority: int | None = None):
        rows = store.events(limit=min(limit, 500), notable_only=not all and not min_priority,
                            types=types.split(",") if types else None, before=before, min_priority=min_priority)
        return [species_art(row, journal_species) for row in rows]

    @app.get("/api/progress")
    def progress():
        return store.progress()

    @app.get("/api/events/{eid}")
    def event(eid: int):
        ev = store.event(eid)
        if not ev:
            raise HTTPException(404)
        return species_art(ev, journal_species)

    @app.get("/api/states")
    def states():
        if view_only():
            raise HTTPException(403, "This instance is view-only")
        return [p.name for p in sorted(store.states.glob("*.state"), key=lambda p: p.stat().st_mtime, reverse=True)]

    @app.get('/api/goals')
    def goals(q: str = ''):
        """The planner's own goal list, best first, and the next activity a manager set. ``q`` finds the
        goals named like it, beyond the best few the list shows."""
        if view_only():
            raise HTTPException(403, 'This instance is view-only')
        query = q.strip()[:40] or None
        try:
            return emu.call(lambda: emu.goals(query), timeout=10)
        except (RuntimeError, TimeoutError) as error:
            raise HTTPException(409, str(error)) from error

    @app.get('/api/catalogue')
    def goal_catalogue(q: str = '', limit: int = Query(CATALOGUE_LIMIT, ge=1, le=CATALOGUE_LIMIT)):
        """The goal catalogue: the kinds of goal a director can ask for, and the goals open now or
        waiting, each with why it waits. Anyone who can see the adventure reads it, as /api/state.
        ``q`` finds the goals named like it."""
        query = q.strip()[:40] or None
        try:
            return emu.call(lambda: emu.catalogue(query, limit), timeout=10)
        except (RuntimeError, TimeoutError) as error:
            raise HTTPException(409, str(error)) from error

    @app.post('/api/trade')
    def trade(c: Control, authorization: str = Header(default='')):
        if not config.TRADE_TOKEN or not hmac.compare_digest(authorization, 'Bearer ' + config.TRADE_TOKEN):
            raise HTTPException(403, 'Trading is disabled or the peer is not authorized')
        if c.action not in ('prepare', 'load', 'release', 'abort') or not isinstance(c.value, str) or not c.value.isdigit():
            raise HTTPException(400, 'Invalid trade command')
        try:
            return emu.trade(c.action, c.value)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    # The newest control lease generation the library sent with take_control, resume or pause.
    # A press from an older one is refused, and take_control drops any queued before it.
    lease_lock, lease_seen = threading.Lock(), [0]
    # Tells this run of the worker from the next, which has heard no control change yet.
    boot = secrets.token_hex(8)

    @app.post("/api/control")
    def control(c: Control, lease: str = Header(default='', alias=LEASE_HEADER)):
        if store.get("trade_hold") and c.action != "speed":
            raise HTTPException(409, "An exchange is holding this adventure")
        if not control_allowed(c.action):
            raise HTTPException(403, "This instance is view-only" if view_only() and ROLE.get() != 'player'
                                else "Your role on this adventure does not allow this")
        if not isinstance(lease, str) or not lease.isdigit():
            return run_control(c)
        with lease_lock:
            if int(lease) < lease_seen[0]:
                raise HTTPException(409, "Control changed hands. Look again and retry.")
            if c.action == "take_control" and int(lease) == lease_seen[0] and getattr(emu, "manual_mode", False) is True:
                # The library sent this grant again. Running it twice would drop the holder's presses.
                return {"ok": True, "applied": True, "boot": boot}
            reply = run_control(c, int(lease))
            if c.action in ("take_control", "resume", "pause") and reply["applied"]:
                lease_seen[0] = max(lease_seen[0], int(lease))
            return reply

    def fence(action, generation):
        """Checked on the game thread right before the control runs. A send of this generation
        that timed out may still run later, so the generation counts from then, and a second
        take_control of it does nothing. Returns '' for done already, a reason, or None to run."""
        def check():
            if generation < lease_seen[0]:
                return "Control changed hands"
            if action == "take_control" and generation == lease_seen[0] and emu.manual_mode is True:
                return ""
            lease_seen[0] = generation
            return None
        return check

    def held_back(action):
        """Why the game would drop this control now, as the emulator says, or None."""
        check = getattr(type(emu), "held_back", None)
        reason = check(emu, action) if check else None
        return reason if isinstance(reason, str) else None

    def run_control(c, generation=None):
        # Every answer says whether the game ran the control, so the library never takes a
        # dropped Take Control, Resume or Pause for one that worked.
        if c.action == "press":
            if c.value not in BUTTONS:
                raise HTTPException(400, "Unknown game button")
            reason = held_back("press")
            if reason:
                return {"ok": True, "applied": False, "reason": reason, "boot": boot}
            emu.press(str(c.value))
        elif c.action in ("pause", "resume", "take_control") and getattr(type(emu), "control", None):
            try:
                reason = (emu.control(c.action) if generation is None
                          else emu.control(c.action, gate=fence(c.action, generation)))
            except (TimeoutError, RuntimeError) as error:
                raise HTTPException(503, "The adventure is busy. It runs the control once it answers.") from error
            if isinstance(reason, str):
                return {"ok": True, "applied": False, "reason": reason, "boot": boot}
        elif c.action in ("pause", "resume", "take_control", "save"):
            emu.command(c.action)
        elif c.action in ("restart", "load_state"):
            if c.action == "load_state":
                if not isinstance(c.value, str) or not store.state_path(c.value):
                    raise HTTPException(400, "Save state does not exist")
                refusal = rewind_refusal(store, c.value)
                if refusal:
                    raise HTTPException(409, refusal)
            detail = {"action": "new_game"} if c.action == "restart" else {"action": "rewind", "state": str(c.value)}

            def gave_up():
                # Written once the game is kept and before it is replaced, so the frame is where the owner gave up on the run.
                stall_truth.write(store, "restart", source="owner", **detail)
            # A retry after a timeout queues behind the first. Passing the count seen now stops it from
            # replacing the game a second time once the first has run.
            seen = emu.replacements
            try:
                reason = emu.call(lambda: emu.replace_game(c.action, c.value, before=gave_up, since=seen), timeout=20)
            except (TimeoutError, RuntimeError) as error:
                raise HTTPException(503, "The adventure is busy. It runs the control once it answers.") from error
            if isinstance(reason, str):
                return {"ok": True, "applied": False, "reason": reason, "boot": boot}
        elif c.action == "speed":
            if base_path:
                raise HTTPException(409, "Set the pace for all adventures in Library Settings")
            try:
                value = float(c.value)
            except (TypeError, ValueError):
                raise HTTPException(400, "Speed requires a number")
            if not math.isfinite(value) or not (value == 0 or 0.1 <= value <= 16):
                raise HTTPException(400, "Speed must be 0 for unlimited, or between 0.1 and 16")
            emu.command("speed", value)
        elif c.action == "pin_goal":
            if not isinstance(c.value, str) or not c.value.strip():
                raise HTTPException(400, "Choose a goal from the list")
            key = c.value
            try:
                pin = emu.call(lambda: emu.pin_goal(key), timeout=10)
            except (ValueError, RuntimeError, TimeoutError) as error:
                raise HTTPException(409, str(error)) from error
            return {"ok": True, "pin": pin}
        elif c.action == "unpin_goal":
            emu.call(emu.unpin_goal, timeout=10)
        else:
            raise HTTPException(400, "unknown action")
        return {"ok": True, "applied": True, "boot": boot}

    @app.post('/api/export-save')
    def export_save():
        if view_only():
            raise HTTPException(403, 'This instance is view-only')
        if not export_lock.acquire(blocking=False):
            raise HTTPException(409, 'A save export is already being prepared.')
        name = re.sub(r'[^A-Za-z0-9_-]+', '-', adventure_name).strip('-')[:64] or 'pokesim'
        try:
            if gen2:
                from ..gen2.save import capture, clock_archive, export_with_clock
                def make(state):
                    return clock_archive(*export_with_clock(emu.rom, state, emu.data), name)
            else:
                from ..save_export import capture, export
                def make(state):
                    return export(emu.rom, state)
            if frozen:
                from ..save_export import export_stopped
                data = export_stopped(emu, make)
            else:
                data = make(emu.call(lambda: capture(emu), timeout=5))
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        except CAPABILITY_ERRORS as error:
            raise HTTPException(501, str(error)) from error
        except (TimeoutError, RuntimeError) as error:
            raise HTTPException(503, 'The adventure is busy. Try exporting again in a moment.') from error
        finally:
            export_lock.release()
        extension, media_type = ('zip', 'application/zip') if gen2 else ('sav', 'application/octet-stream')
        return Response(data, media_type=media_type, headers={
            'Cache-Control': 'no-store',
            'Content-Disposition': 'attachment' + chr(59) + f' filename="{name}.{extension}"',
        })

    @app.get('/api/audio')
    def audio(after: int = Query(-1, ge=-1)):
        from ..audio import MAX_SPEED, SAMPLE_RATE
        state, sequence, pcm, speed, dropped = emu.audio_packet(after)
        if speed > MAX_SPEED:
            # Too fast to hear. The page mutes and the wire stays quiet, and the cut frames
            # count as dropped so no audio goes missing without a trace.
            pcm = b''
            if after >= 0:
                dropped = max(dropped, sequence - after)
        return Response(pcm, media_type='application/octet-stream', headers={
            'Cache-Control': 'no-store', 'X-Audio-State': state,
            'X-Audio-Mode': 'manual' if getattr(emu, 'manual_mode', False) else 'watch',
            'X-Audio-Dropped': str(dropped),
            'X-Audio-Sequence': str(sequence), 'X-Audio-Rate': str(SAMPLE_RATE),
            'X-Audio-Speed': str(speed),
        })

    @app.get("/frame.jpg")
    def frame():
        # The library thumbnail polls this, so skip blank transition frames where the game keeps them.
        still = getattr(emu, 'still_frame', None)
        return Response(still() if callable(still) else emu.current_frame(), media_type="image/png",
                        headers={"Cache-Control": "no-store"})

    frame_bell = FrameBell(emu)

    @app.get("/stream")
    async def stream():
        boundary = "pokesimframe"

        def part(data):
            return (f"--{boundary}\r\nContent-Type: image/png\r\nContent-Length: {len(data)}\r\n\r\n").encode() + data + b"\r\n"

        async def gen():
            delay = 1.0 / max(1, config.STREAM_FPS)
            clock = asyncio.get_running_loop().time
            bell = frame_bell.join()
            try:
                # The first part is the frame a poll would get, so a paused Gold or Silver draws it fresh.
                data = await asyncio.to_thread(emu.current_frame)
                seq, sent = emu.frame_seq, clock()
                if data:
                    yield part(data)
                while True:
                    emu.watch()     # keep frames being produced for as long as this stream is open
                    # A paused game draws nothing new. Sending its frame again now and then keeps the
                    # library's proxy and any reverse proxy from closing a quiet stream.
                    if emu.frame_seq != seq or clock() - sent >= STREAM_KEEPALIVE_SECONDS:
                        seq, sent = emu.frame_seq, clock()
                        if emu.frame_image:
                            yield part(emu.frame_image)
                    bell.clear()
                    if emu.frame_seq == seq:
                        # A new frame goes out at once. The poll stays as the fallback and the keepalive.
                        try:
                            await asyncio.wait_for(bell.wait(), delay)
                        except TimeoutError:
                            pass
            finally:
                frame_bell.leave(bell)

        return StreamingResponse(gen(), media_type=f"multipart/x-mixed-replace; boundary={boundary}",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/events/{eid}", response_class=HTMLResponse)
    def event_page(eid: int):
        ev = store.event(eid)
        if not ev:
            raise HTTPException(404)
        can_rewind = bool(ev["state"]) and not view_only() and not any(
            store.get(key) for key, _, _ in REWIND_BARRIERS)
        return render_event(ev, can_rewind=can_rewind, base_path=base(), viewer=VIEWING.get(),
                            adventure_id=adventure_id, adventure_name=adventure_name)

    @app.get("/feed.xml")
    def feed(types: str | None = None, all: int = 0, limit: int = Query(50, ge=1, le=200), min_priority: int | None = None):
        evs = store.events(limit=min(limit, 200), notable_only=not all and not min_priority,
                           types=types.split(",") if types else None, min_priority=min_priority)
        # A watcher's links stay under their view link, which is all they can open.
        public_base = config.PUBLIC_URL.rstrip('/').removesuffix(base_path) + base()
        return Response(render_feed(evs, public_base, adventure_name or config.FEED_TITLE),
                        media_type="application/atom+xml")

    return app
