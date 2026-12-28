"""Party checks for the session records of gen2/trading.py."""
from __future__ import annotations

from ..interactions.cable import checked


def fingerprint(row):
    """What a trade never changes: moves, ID, experience, DVs, PP, Pokérus, caught data and the original trainer."""
    raw = bytes(row['struct'])
    return raw[2:27].hex() + raw[28:32].hex() + bytes(row['trainer']).hex()


def verify_progress(before, after):
    checked(after.event_flags == before.event_flags, 'The session changed story events')
    checked(after.stored == before.stored and after.active_box == before.active_box, 'The session changed boxed Pokémon')
    checked((after.badges, after.money, after.items) == (before.badges, before.money, before.items),
            'The session changed adventure progress')
