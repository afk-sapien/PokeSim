"""The adventure seed and the random streams drawn from it, so a replay makes the same choices.

The same labels always draw the same numbers, so a stream needs no saved state.
docs/design/replayable-bugs.md section 4.1.
"""
import hashlib
import random
import secrets

from . import config

KEY = 'adventure-seed-v1'
# The most frames a reload idles, to move the game's random numbers along.
RELOAD_IDLE = 180


def adventure_seed(store):
    """This run's seed, created once. A restart clears it, so each new game gets its own choices."""
    if config.SEED is not None:
        return config.SEED
    value = store.get(KEY)
    if not isinstance(value, int) or isinstance(value, bool):
        value = secrets.randbits(64)
        store.set(KEY, value)
    return value


def stream(seed, *labels):
    text = '\n'.join(str(part) for part in (seed, *labels))
    return random.Random(int.from_bytes(hashlib.sha256(text.encode()).digest(), 'big'))


def reload_idle(seed, clock_frames):
    """PlayClock frames never rewind, so two reloads of one save differ."""
    return 1 + stream(seed, 'reload', clock_frames).randrange(RELOAD_IDLE)


def gift_seed(seed, kind, championships):
    return f'{stream(seed, "gift", kind, championships).getrandbits(128):032x}'
