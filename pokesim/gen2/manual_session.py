"""Party checks for a Gen II Cable Club session.

Manual sessions are gone since 0.5.0, and so is the worker that ran them. The session record
code in gen2/trading.py and its tests still use these checks.
"""
from __future__ import annotations

from collections import Counter

from ..interactions.cable import checked


def fingerprint(row):
    """What a trade never changes: moves, ID, experience, DVs, PP, Pokérus, caught data and the original trainer."""
    raw = bytes(row['struct'])
    return raw[2:27].hex() + raw[28:32].hex() + bytes(row['trainer']).hex()


def verify_parties(before, after, trades, evolve=None):
    """Check that two parties only exchanged Pokémon with each other.

    ``before`` and ``after`` are pairs of party lists (left, right) of rows with ``struct``,
    ``nickname`` and ``trainer`` bytes. ``trades`` is the number of completed cartridge saves
    after a trade on each side. Returns per-side evidence or raises CableError.
    """
    checked(len(before) == len(after) == len(trades) == 2, 'A cable session has exactly two sides')
    checked(trades[0] == trades[1], 'The two cartridges saved a different number of trades')
    for index in (0, 1):
        checked(len(after[index]) == len(before[index]), 'A trade changed the party size')
    counts = [[Counter(fingerprint(row) for row in rows) for rows in pair] for pair in (before, after)]
    total_before = counts[0][0] + counts[0][1]
    total_after = counts[1][0] + counts[1][1]
    checked(total_before == total_after, 'The two adventures did not keep the same Pokémon between them')
    lost = [counts[0][i] - counts[1][i] for i in (0, 1)]
    gained = [counts[1][i] - counts[0][i] for i in (0, 1)]
    checked(lost[0] == gained[1] and lost[1] == gained[0], 'The Pokémon each side lost did not reach the other side')
    for index in (0, 1):
        checked(sum(lost[index].values()) <= trades[index], 'A side lost more Pokémon than it traded')
        checked(sum(gained[index].values()) == sum(lost[index].values()), 'A side gained a different number of Pokémon than it lost')
    checked(trades[0] > 0 or not any(lost), 'Pokémon moved without a saved trade')
    originals = [{fingerprint(row): row for row in rows} for rows in before]
    evidence = []
    for index in (0, 1):
        peer = 1 - index
        received = []
        for row in after[index]:
            key = fingerprint(row)
            if key not in gained[index]:
                continue
            source = originals[peer][key]
            species = evolve(bytes(source['struct'])) if evolve else source['struct'][0]
            checked(row['struct'][0] in {source['struct'][0], species}, 'A trade produced an unexpected species')
            received.append({'species': row['struct'][0], 'incoming_species': source['struct'][0]})
        sent = [row['struct'][0] for row in before[index] if fingerprint(row) in lost[index]]
        evidence.append({'trades': trades[index], 'sent_species': sent, 'received': received,
                         'received_species': received[0]['species'] if received else None,
                         'incoming_species': received[0]['incoming_species'] if received else None,
                         'conserved': True, 'party_preserved': True})
    return evidence


def verify_progress(before, after):
    """Check that a session changed nothing but the party. Takes two read_snapshot results."""
    checked(after.event_flags == before.event_flags, 'The session changed story events')
    checked(after.stored == before.stored and after.active_box == before.active_box, 'The session changed boxed Pokémon')
    checked((after.badges, after.money, after.items) == (before.badges, before.money, before.items),
            'The session changed adventure progress')
