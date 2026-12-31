"""The keys (``name``) of the newest Pokémon linked adventures traded to this one, newest last.

One is traded on only as a present (trade/presents.py) and released only as the PC's last resort (pcvalue.last_resort),
so a game keeps what a friend sent. The list is written in the transaction that makes the exchange final. A Pokémon
that drops off it follows the PC's ordinary rules.
"""
from ..state import kv
from .preferences import FRIEND, TWIN, alike, identity, setting_covers, tag

KEY = 'trade_friends'
LIMIT = 10


def name(mon):
    """The key that tells ``mon`` from a twin with another nickname, also when it arrives with no twin."""
    root = identity(mon)
    return root and f'{root}{TWIN}{tag(mon)}'


def read(db):
    try:
        keys = kv.get(db, KEY, [])
    except ValueError:
        return ()
    return tuple(key for key in keys if isinstance(key, str)) if isinstance(keys, list) else ()


def add(db, key, sent=None):
    """Mark the arrival ``key`` that came for ``sent``, inside the caller's transaction. Safe to repeat."""
    if key:
        kv.put(db, KEY, [*(kept for kept in read(db) if kept != key and not alike(kept, sent)), key][-LIMIT:])


def marked(preferences, keys):
    """``preferences`` with a mark on each of ``keys`` the owner has no setting of their own for. Its ``place`` counts
    from 1 for the oldest."""
    return {**{key: {'state': FRIEND, 'place': place} for place, key in enumerate(keys, 1)
               if not setting_covers(preferences, key)}, **preferences}
