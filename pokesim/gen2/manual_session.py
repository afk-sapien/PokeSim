"""Party checks for a Gen II Cable Club session.

Manual sessions are gone since 0.5.0, and so is the worker that ran them. The session record
code in gen2/trading.py and its tests still use these checks.
"""
from __future__ import annotations

from ..interactions.cable import checked


def fingerprint(row):
    """What a trade never changes: moves, ID, experience, DVs, PP, Pokérus, caught data and the original trainer."""
    raw = bytes(row['struct'])
    return raw[2:27].hex() + raw[28:32].hex() + bytes(row['trainer']).hex()


def verify_progress(before, after):
    """Check that a session changed nothing but the party. Takes two read_snapshot results."""
    checked(after.event_flags == before.event_flags, 'The session changed story events')
    checked(after.stored == before.stored and after.active_box == before.active_box, 'The session changed boxed Pokémon')
    checked((after.badges, after.money, after.items) == (before.badges, before.money, before.items),
            'The session changed adventure progress')
