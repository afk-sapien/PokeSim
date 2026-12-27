"""The adventure's live state, its journal entries, its saves and its goals."""
from __future__ import annotations

from typing import Literal
import zlib

from fastapi import HTTPException, Query
from fastapi.responses import HTMLResponse, Response

from .. import config
from ..planning.catalogue import LIMIT as CATALOGUE_LIMIT
from .event_page import render_event
from .feed import render_feed
from .journal_art import annotate as species_art
from .serving import ROLE, VIEWING, pick, view_only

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


def collection_figures(game, current):
    from ..state.tracking import PROGRESS_FIELDS, last_progress
    from ..statistics import comparison
    figures = comparison(current, game.gen2)
    if figures:
        with game.store.reading() as db:
            row = last_progress(db)
        figures['level100_species'] = row[PROGRESS_FIELDS.index('level100')] if row else None
    return figures


def party_reader(game):
    """What adds the stats a partner's popup draws, for this game's generation."""
    if not game.gen2:
        from .pokedex import live_party
        return live_party
    from functools import partial
    from ..gen2.web import live_party as gen2_party
    return partial(gen2_party, data=game.emu.data)


def install_state(app, game):
    emu = game.emu
    live_party = party_reader(game)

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
        return {**status, 'collection': collection_figures(game, current), 'viewer_only': view_only(), 'boot': game.boot}

    @app.get("/healthz")
    def health():
        status = emu.health()
        if not status["ok"]:
            raise HTTPException(503, detail=status)
        return status


def install_events(app, game):
    store, journal_species = game.store, game.journal_species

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


def install_goals(app, game):
    emu = game.emu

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


def install_journal(app, game):
    store, base, adventure_name = game.store, game.base, game.adventure_name

    @app.get("/events/{eid}", response_class=HTMLResponse)
    def event_page(eid: int):
        ev = store.event(eid)
        if not ev:
            raise HTTPException(404)
        can_rewind = bool(ev["state"]) and not view_only() and not any(
            store.get(key) for key, _, _ in REWIND_BARRIERS)
        return render_event(ev, can_rewind=can_rewind, base_path=base(), viewer=VIEWING.get(),
                            adventure_id=game.adventure_id, adventure_name=adventure_name)

    @app.get("/feed.xml")
    def feed(types: str | None = None, all: int = 0, limit: int = Query(50, ge=1, le=200), min_priority: int | None = None):
        evs = store.events(limit=min(limit, 200), notable_only=not all and not min_priority,
                           types=types.split(",") if types else None, min_priority=min_priority)
        # A watcher's links stay under their view link, which is all they can open.
        public_base = config.PUBLIC_URL.rstrip('/').removesuffix(game.base_path) + base()
        return Response(render_feed(evs, public_base, adventure_name or config.FEED_TITLE),
                        media_type="application/atom+xml")
