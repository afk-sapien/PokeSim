"""What every route of an adventure's own server shares: the game it serves and who is asking."""
from __future__ import annotations

import contextvars
import json
import re
import secrets

from fastapi.responses import Response

from .. import config
from .journal_art import species_index
from .pages import GEN2_CONTEXT, render_game_page

# Set for each request that arrived through a /view/ link.
VIEWING = contextvars.ContextVar('pokesim_viewing', default=False)
# The adventure role the library named for this request. Without accounts everyone is the owner.
ROLE = contextvars.ContextVar('pokesim_role', default='owner')


def view_only():
    """True when this request may not change the adventure itself: a view link, a player, or VIEWER_ONLY."""
    return config.VIEWER_ONLY or VIEWING.get() or ROLE.get() in {'viewer', 'player'}


def pick(mon, fields):
    return {key: mon[key] for key in fields if key in mon} if isinstance(mon, dict) else mon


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


class Game:
    """The adventure a server shows: its emulator, its store and the addresses its pages use."""

    def __init__(self, emu, store, base_path, adventure_id, adventure_name):
        self.emu, self.store = emu, store
        self.gen2 = getattr(emu, 'generation', 1) == 2
        self.frozen = getattr(emu, 'frozen', False) is True
        self.journal_species = self.species()
        if base_path and not re.fullmatch(r'/games/[A-Za-z0-9_-]+', base_path):
            raise ValueError('Invalid adventure base path')
        self.base_path, self.view_path = base_path, base_path.replace('/games/', '/view/', 1)
        self.adventure_id, self.adventure_name = adventure_id, adventure_name
        # Tells this run of the worker from the next, which has heard no control change yet.
        self.boot = secrets.token_hex(8)

    def species(self):
        try:
            if self.gen2:
                return species_index({dex: row.get('name') for dex, row in self.emu.data.species.items()})
            from ..ram import DEX_NAMES
            return species_index(DEX_NAMES)
        except Exception:
            return {}

    def base(self):
        return self.view_path if VIEWING.get() else self.base_path

    def page(self, name: str, **context):
        return render_game_page(name, base_path=self.base(), adventure_id=self.adventure_id, viewer=VIEWING.get(),
                                adventure_name=self.adventure_name, **(GEN2_CONTEXT if self.gen2 else {}), **context)
