"""Trainer ids of the linked PokeSim adventures this one trades with.

A release lets go only of the player's own Pokémon and of copies from a linked adventure, which can trade
the line again. A Pokémon with any other original trainer is never released.

The list only grows, from completed exchanges and from the trainer ids the coordinator passes with its
collection requests.
"""
from ..state import kv

KEY = 'trade_partners'
# Keeps a bad request from growing the row without end.
LIMIT = 4096


def valid(value):
    return type(value) is int and 0 <= value <= 0xFFFF


def read(db):
    try:
        ids = kv.get(db, KEY, [])
    except ValueError:
        return frozenset()
    return frozenset(value for value in ids if valid(value)) if isinstance(ids, list) else frozenset()


def add(db, ids):
    """Merge ``ids`` into the stored list, inside the caller's transaction. Returns the merged set."""
    known = read(db)
    merged = known | {value for value in ids if valid(value)}
    if merged != known and len(merged) <= LIMIT:
        kv.put(db, KEY, sorted(merged))
        return frozenset(merged)
    return known


def received(struct, generation=1):
    """The original trainer id of a Pokémon that arrived, from its struct, or None."""
    # Gen I box_struct keeps it at +12 (trade/boxes.py), Gen II at +6 (pret wram.asm box_struct).
    offset = 6 if generation == 2 else 12
    try:
        raw = bytes.fromhex(struct) if isinstance(struct, str) else bytes(struct)
    except (TypeError, ValueError):
        return None
    return int.from_bytes(raw[offset:offset + 2], 'big') if len(raw) >= offset + 2 else None


def owners(player, partners):
    """The original trainers whose Pokémon a release may let go, or None when the player is unknown."""
    return None if player is None else frozenset(partners) | {player}
