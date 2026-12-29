"""The request queue of an adventure: what is in it, what a person can ask for, and their edits."""
from __future__ import annotations

import secrets
import threading
import time
from typing import Any, Literal

from fastapi import HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..planning import jobs
from ..planning import queue as record
from ..runtime.requests import queue_of
from ..trade import preferences
from .serving import view_only

GONE = 'This Pokémon left the collection. Refresh and try again.'
IN_TRADE = 'This Pokémon is held for a trade. Wait until the trade is over.'
RELEASING = 'Set for release. Cancel the release first.'
RATINGS = {2:'2★ DVs or better', 3: '3★ DVs or better', 4: 'perfect DVs'}
# The phases before a trade is held. After them trade_hold names it.
PREPARING = {'travelling', 'storage', 'rendezvous'}
# A pace is read over at least this long and at most this long.
PACE_SECONDS = 4, 120


class Edit(BaseModel):
    """``version`` is the queue the person saw. An add names a ``kind`` and its ``target``."""
    op: Literal['add', 'move', 'cancel', 'skip']
    version: Any = None
    id: Any = None
    place: Any = None
    kind: Any = None
    target: Any = None
    hours: Any = None
    encounters: Any = None


class JobEdit(BaseModel):
    """``id`` names a row of the bot's own jobs."""
    op: Literal['skip', 'up']
    id: str


def requests_of(emu):
    return queue_of(getattr(emu, 'policy', None))


def view_of(game):
    """The queue as the pages draw it, or None when the policy takes no requests. It is in memory, so a poll
    reads no store."""
    requests = requests_of(game.emu)
    return None if requests is None else {**requests.view(), 'editable': not view_only() and not game.frozen}


def with_queue(status, game):
    """The live state with the queue in its plan."""
    view = view_of(game)
    if view is None or not isinstance(status, dict) or not isinstance(status.get('strategy'), dict):
        return status
    return {**status, 'strategy': {**status['strategy'], 'queue': view}}


def held(game):
    """Every Pokémon of the party and the boxes, with its trade key."""
    emu = game.emu
    status = emu.status()
    parts = status.get('game'), (status.get('strategy') or {}).get('collection')
    if game.gen2:
        from ..gen2.web import live_status
        payload = live_status(*parts, plan=False, data=emu.data)
    else:
        from .pokedex import live_status
        payload = live_status(*parts)
    payload = preferences.apply(payload, {})
    return [*payload['party'], *((payload.get('storage') or {}).get('pokemon') or [])]


def named(game, key, box=None, position=None):
    """The held Pokémon ``key`` names. Copies the game cannot tell apart are picked by their place."""
    rows = [mon for mon in held(game) if mon.get('trade_key') and preferences.answers(mon, key)]
    here = [mon for mon in rows if (mon.get('box') or None) == (box or None)
            and (mon.get('position') or mon.get('slot')) == position]
    if not rows:
        raise ValueError(GONE)
    return (here or rows)[0]


def asked_for(game, key, box, position):
    """Whether a request in the queue asks for the held Pokémon ``key`` names."""
    requests = requests_of(game.emu)
    return bool(requests is not None and requests.keys and requests.protects(named(game, key, box, position)))


def trading(store, mon):
    """Whether a trade under way in this adventure holds ``mon``."""
    from ..state.ledgers import INTERACTIONS
    preparation, hold = store.get('interaction_preparation') or {}, store.get('trade_hold') or {}
    keys = [preparation.get('trade_key') if preparation.get('phase') in PREPARING else None,
            (store.get(INTERACTIONS + hold['id']) or {}).get('selected_key') if hold.get('id') else None]
    return any(preferences.answers(mon, preferences.tagged(key)) for key in keys if key)


def subject(game, kind, target):
    """(what ``request_options`` asks about, the held Pokémon or None)."""
    if kind == record.HUNT:
        species = target.get('species')
        if type(species) is not int or not 1 <= species <= (251 if game.gen2 else 151):
            raise ValueError('Choose a Pokémon to hunt')
        return {'species': species}, None
    key = target.get('key')
    if not isinstance(key, str) or not 1 <= len(key) <= 256:
        raise ValueError('Choose a Pokémon')
    mon = named(game, key, target.get('box'), target.get('position'))
    return {'key': mon['trade_key'], 'box': mon.get('box') or None, 'position': mon.get('position') or mon.get('slot')}, mon


def options(game, kind, target):
    """What can be asked, with the id of the request for it that is already in the queue. Runs on the game
    thread."""
    emu = game.emu
    asked, mon = subject(game, kind, target)
    twin = preferences.blocked(mon) if mon else ''
    found = ({'offered': True, 'why': twin, 'name': mon['name']} if twin
             else emu.policy.request_options(emu.snapshot, kind, asked))
    queued = next((row.id for row in requests_of(emu) if row.kind == kind
                   and (row.target['species'] == asked['species'] if mon is None
                        else preferences.answers(mon, row.target['key']))), None)
    return {**found, 'queued': queued}


def need(why):
    if why:
        raise ValueError(why)


def success_of(target):
    """(what counts, the least rating, the name the options give it)."""
    success, rating = target.get('success', record.ANY), target.get('rating')
    if success not in (record.ANY, record.SHINY, record.DVS):
        raise ValueError('Choose any catch, a shiny or a DV rating')
    if success != record.DVS:
        return success, None, success
    if type(rating) is not int or rating not in RATINGS:
        raise ValueError('Choose a DV rating of 2, 3 or 4 stars')
    return success, rating, f'dvs{rating}'


def hunt(found, asked, target):
    success, rating, wanted = success_of(target)
    need((found.get('success') or {}).get(wanted))
    key, place = target.get('place'), None
    if key is not None:
        place = next((row for row in found['places'] if row['key'] == key), None)
        if place is None:
            raise ValueError('Choose a place from the list')
        need(place.get('why') or (place.get('blocked') or {}).get(wanted))
    name = found['name']
    article = 'an' if name[:1] in 'AEIOU' and success != record.SHINY else 'a'
    label = (f'Hunt {article} {"shiny " if success == record.SHINY else ""}{name}'
             + (f' with {RATINGS[rating]}' if rating else '') + (f' ({place["label"]})' if place else ''))
    return label, {'species': asked['species'], 'success': success, 'rating': rating, 'place': key,
                   'method': record.WILD}


def train(found, asked, target):
    level, evolve = target.get('level'), target.get('evolve', True)
    if type(level) is not int or level not in found['levels']:
        raise ValueError('Choose a level from the list')
    if type(evolve) is not bool:
        raise ValueError('Choose whether it may evolve')
    evolve = evolve or not found['evolves']
    return (f'Train {found["name"]} to level {level}' + ('' if evolve else ' without evolving'),
            {'key': preferences.tagged(asked['key']), 'level': level, 'evolve': evolve})


def evolve(found, asked, target):
    choice = next((row for row in found['choices'] if row['into'] == target.get('into')), None)
    if choice is None:
        raise ValueError('Choose an evolution from the list')
    need(choice.get('why'))
    return (f'Evolve {found["name"]} into {choice["name"]}',
            {'key': preferences.tagged(asked['key']), 'into': choice['into'], 'item': choice['item']})


BUILD = {record.HUNT: hunt, record.TRAIN: train, record.EVOLVE: evolve}


def limits(edit):
    """The hours and encounters asked for. Bad ones are refused before the game is asked."""
    low, high = record.HOURS
    hours, encounters = edit.hours, edit.encounters
    if edit.kind != record.HUNT:
        if encounters is not None:
            raise HTTPException(400, 'Only a hunt can stop after a number of encounters')
        # It takes the time it takes, so no one chooses. A marathon has an end of its own.
        return {'hours': None if edit.kind == record.MARATHON else record.HELD_HOURS, 'encounters': None}
    if hours is not None and (type(hours) is not int or not low <= hours <= high):
        raise HTTPException(400, f'Choose from {low} to {high} game hours, or none')
    if encounters is not None and (type(encounters) is not int or not 1 <= encounters <= 10 ** 6):
        raise HTTPException(400, 'Choose from 1 to 1,000,000 encounters, or none')
    return {'hours': hours, 'encounters': encounters}


def added(game, edit, bounds):
    """The change that adds what ``edit`` asks for, checked against what the bot offers now."""
    if edit.kind == record.MARATHON:
        return adding(edit, jobs.marathon().title, {}, bounds)
    asked, mon = subject(game, edit.kind, edit.target)
    need(preferences.blocked(mon) if mon else '')
    if mon is not None and trading(game.store, mon):
        raise ValueError(IN_TRADE)
    if mon is not None and any(preferences.answers(mon, key) for key in game.store.release_requests()):
        raise ValueError(RELEASING)
    found = game.emu.policy.request_options(game.emu.snapshot, edit.kind, asked)
    if not found['offered']:
        raise ValueError(found.get('why') or 'The bot cannot do this for this Pokémon')
    need(found.get('why'))
    label, target = BUILD[edit.kind](found, asked, edit.target)
    return adding(edit, label, target, bounds, mon['level'] if mon else None)


def adding(edit, label, target, bounds, level=None):
    return {'op': 'add', 'version': edit.version,
            'request': {'id': secrets.token_hex(4), 'kind': edit.kind, 'target': target, 'label': label, **bounds,
                        'level': level}}


def change_of(game, edit):
    """A function for the game thread that gives the change to log and apply. What needs no game is refused
    here."""
    if type(edit.version) is not int:
        raise HTTPException(400, 'Send the version of the queue you saw')
    if edit.op == 'add':
        if not isinstance(edit.kind, str) or edit.kind not in {*BUILD, record.MARATHON} or not isinstance(edit.target, dict):
            raise HTTPException(400, 'Choose what to ask for')
        bounds = limits(edit)
        return lambda: added(game, edit, bounds)
    if not isinstance(edit.id, str) or edit.op == 'move' and type(edit.place) is not int:
        raise HTTPException(400, 'Choose a request in the queue')
    change = {'op': edit.op, 'version': edit.version, 'id': edit.id}
    return lambda: {**change, 'place': edit.place} if edit.op == 'move' else change


class Pace:
    """The measured speed, in game seconds per second, from the frames between two looks at it."""

    def __init__(self, emu, clock=time.monotonic):
        self.emu, self.clock, self.seen, self.speed = emu, clock, None, None
        self.lock = threading.Lock()

    def read(self):
        """None when the speed is not known. Until two looks are far enough apart, the speed set counts."""
        now, frames = self.clock(), getattr(self.emu, 'executed_frames', None)
        least, most = PACE_SECONDS
        with self.lock:
            if type(frames) is int:
                before, passed = (self.seen[0], now - self.seen[1]) if self.seen else (frames, most + 1)
                if passed > most or frames < before:
                    self.seen, self.speed = (frames, now), None
                elif passed >= least:
                    self.seen, self.speed = (frames, now), (frames - before) / passed / 60
            return self.speed or getattr(self.emu, 'speed', None) or None


def ask(game, function):
    """``function`` on the game thread. A refusal answers 409 with its reason."""
    try:
        # A stopped adventure has no game thread, and nothing else reads it.
        return function() if game.frozen else game.emu.call(function, timeout=10)
    except record.Stale:
        raise
    except (ValueError, RuntimeError, TimeoutError) as error:
        busy = 'The game is busy. Try again in a moment.'
        raise HTTPException(409, busy if isinstance(error, TimeoutError) else str(error) or busy) from error


def install(app, game):
    emu, pace = game.emu, Pace(game.emu)

    def view():
        found = view_of(game)
        if found is None:
            raise HTTPException(409, 'This adventure takes no requests')
        # A look at the pace on each poll, so the form has it when it opens.
        pace.read()
        return found

    @app.get('/api/queue')
    def queue():
        """The requests in order, each with its state and why it waits, and the ones that ended last."""
        return view()

    def own_jobs():
        found = getattr(emu.policy, 'jobs', None)
        if found is None or emu.snapshot is None or not emu.snapshot.valid:
            raise HTTPException(409, 'Not available now')
        return found

    @app.get('/api/queue/jobs')
    def bot_jobs():
        """The story while it goes first, and else the bot's own jobs in order."""
        return own_jobs().view(emu.policy, emu.snapshot)

    @app.post('/api/queue/jobs')
    def steer(edit: JobEdit):
        """Skip one of the bot's own jobs or move it up. Answers with the new list."""
        if view_only():
            raise HTTPException(403, 'Your role on this adventure does not allow this')
        found = own_jobs()
        ask(game, lambda: emu.edit_requests(found.change(emu.policy, emu.snapshot, edit.op, edit.id)))
        return found.view(emu.policy, emu.snapshot)

    @app.get('/api/queue/options')
    def queue_options(kind: Literal['hunt', 'train', 'evolve'], species: int | None = None,
                      key: str | None = Query(None, max_length=256), box: int | None = None,
                      position: int | None = None):
        """What a person can ask for this species or this Pokémon, and why not."""
        view()
        target = {'species': species, 'key': key, 'box': box, 'position': position}
        return {**ask(game, lambda: options(game, kind, target)), 'speed': pace.read()}

    @app.post('/api/queue')
    def edit_queue(edit: Edit):
        """Add, move or cancel a request. An edit of an older queue answers 409 with the queue of now."""
        if view_only():
            raise HTTPException(403, 'Your role on this adventure does not allow this')
        view()
        change = change_of(game, edit)
        try:
            ask(game, lambda: emu.edit_requests(change()))
        except record.Stale as error:
            return JSONResponse({'detail': str(error), 'queue': view()}, status_code=409)
        return view()
