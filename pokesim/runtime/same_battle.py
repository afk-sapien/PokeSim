"""The battle a run is still in after a reload or a hold, so the battle's start survives them, in all six games.

Each reload or hold restarts the stuck clocks (Emulator._reset_watch in each generation), and it cleared the
battle's start with them. A reload that landed inside the same battle then started it afresh, so the next reload
counted back from the landing, its autosaves taken part way through the battle passed the autosave hold, and in
a Gold run held 39 hours in one wild battle every save from before it rotated out. The start is kept now for a
reload or hold that lands in the same battle, so the autosave hold and the reload's lookback count from the
battle's real start. A hold restarts only the clock the timeout counts, as a ball thrown does
(runtime/battle_clock.py), so it still waits a full timeout.

After SAME_BATTLE_RELOADS reloads landed in the same battle, the next reload goes to the newest save from before
it, kept autosaves and the save kept from before a stall alike. A save older than the furthest the ordinary
reload goes back (``reach``) is never loaded, since it would throw away more play than any reload does. The run
then stays in the battle, whose backstop (runtime/battle_still.py) keeps cycling its inputs, and asks the owner
for help once, naming the battle.

Each autosave keeps the battle the run is in, its start and its reload count in the store (``KEY``), so a
worker restart that loads a save from inside that battle goes on with them as a reload does.
"""
from __future__ import annotations

import logging

from .. import config
from . import capture
from .emulator import DAMAGED, readable_metadata
from .reload import FRAMES_PER_SECOND, settled
from .supervision import battle_key

log = logging.getLogger(__name__)

# Reloads that landed back in the same battle before the next one goes to a save from before it.
SAME_BATTLE_RELOADS = 2
# The store key the battle is kept under for a worker restart (kept, restore).
KEY = 'same-battle-v1'


def reach():
    """The furthest back an ordinary stall reload goes, in frames: the oldest kept autosave, which
    reload.reload_target falls back to (runtime/reload.py:39), is KEEP_AUTOSAVES autosaves of
    AUTOSAVE_SECONDS each back (config.py:40-41)."""
    return config.KEEP_AUTOSAVES * config.AUTOSAVE_SECONDS * FRAMES_PER_SECOND


def of(emulator):
    """The emulator's SameBattle, made on first use."""
    same = getattr(emulator, 'same_battle', None)
    if same is None:
        same = emulator.same_battle = SameBattle()
    return same


def kept(emulator):
    """The battle the run is in, its start, its opponents and the reloads that landed back in it, as plain
    data for the store, or None outside a battle."""
    snapshot, start = getattr(emulator, 'snapshot', None), getattr(emulator, 'battle_frame', None)
    key = battle_key(snapshot) if snapshot is not None and start is not None else None
    if key is None:
        return None
    same = of(emulator)
    opponents = getattr(emulator, 'battle_opponents', None) or ()
    return {'key': key, 'start': start, 'opponents': sorted(list(opponent) for opponent in opponents),
            'landed': same.landed if same.key == key else 0}


def restore(emulator, saved):
    """After a worker restart, go on with the battle ``saved`` (kept) holds. The first read lands in it only
    when the loaded save is in that battle and not from before its start (SameBattle.land), and a restart
    is no reload, so it adds none to the count. Anything else kept starts afresh."""
    same = of(emulator)
    same.reset()
    try:
        key, start, landed = list(saved['key']), saved['start'], saved['landed']
        opponents = {tuple(opponent) for opponent in saved['opponents']}
    except (TypeError, KeyError):
        return same
    if isinstance(start, int) and isinstance(landed, int):
        same.key, same.start, same.opponents, same.landed = key, start, opponents, landed
    return same


def help_reason(kind, place, old):
    """The owner's help request for a battle no reload may leave: plain words, no counts."""
    why = ('The last save from before the battle is too old to go back to' if old else
           'There is no save from before the battle to go back to')
    return (f'The run is stuck in a {kind} battle at {place} that it cannot finish. {why}, so the run keeps trying '
            f'to leave the battle by itself.')


class SameBattle:
    """The battle the stuck clocks last restarted in, and how many reloads landed back in it."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.key = self.start = self.opponents = self.timed = self.refused = None
        self.landed, self.reloading, self.pending = 0, False, False

    def clear(self):
        """Forget the battle, as at every read outside one, where there is nothing to forget."""
        if self.key is not None:
            self.reset()

    def loading(self):
        """The next restart of the stuck clocks follows a reload that loaded."""
        self.reloading = True

    def leave(self, snapshot, start, opponents, frame):
        """The stuck clocks restart at ``frame`` in ``snapshot``'s battle, started at ``start`` against
        ``opponents``. A reload rewinds the frames, so only a hold sets the clock its timeout counts."""
        reloading, self.reloading = self.reloading, False
        key = battle_key(snapshot) if snapshot is not None and start is not None else None
        if key is None:
            self.clear()
            return
        if key != self.key:
            self.landed, self.refused = 0, None
        self.key, self.start, self.opponents = key, start, set(opponents or ())
        self.timed, self.pending = (None, True) if reloading else (frame, False)

    def land(self, snapshot, frame):
        """The start and opponents of the battle the clocks restarted in, when ``snapshot`` at ``frame`` is
        the first read since and still in it, else None. A read from before its start is another battle,
        or a reload that went back before the latest opponent, and starts afresh as before."""
        if self.key is None or battle_key(snapshot) != self.key or frame < self.start:
            self.clear()
            return None
        if self.pending:
            self.landed += 1
            self.pending = False
        return self.start, set(self.opponents)

    def timed_from(self, frame):
        """The frame the hung-battle timeout counts from: ``frame``, or the latest hold in this battle."""
        return frame if self.timed is None or frame is None else max(frame, self.timed)

    def spent(self, snapshot):
        """Whether SAME_BATTLE_RELOADS reloads landed back in ``snapshot``'s battle."""
        return self.key is not None and battle_key(snapshot) == self.key and self.landed >= SAME_BATTLE_RELOADS

    def save_before(self, emulator):
        """The newest settled save from before the battle that a reload may load, or None with the owner's
        help reason and the detail for the log, when there is none or it is older than ``reach``."""
        store = emulator.store
        paths = list(store.autosaves())
        kept = capture.before(store)
        if kept is not None:
            paths.append(kept)
        best = None
        for path in paths:
            metadata = readable_metadata(emulator, path)
            if metadata is DAMAGED or not metadata or emulator._behind_barrier(metadata) or not settled(metadata):
                continue
            frame = metadata.get('frame')
            if isinstance(frame, int) and frame < self.start and (best is None or frame > best[1]):
                best = (path, frame)
        if best is not None and emulator.frame - best[1] <= reach():
            return best[0], None
        place = getattr(emulator.snapshot, 'map_name', '') or 'an unnamed place'
        kind = 'trainer' if self.key[1] == 2 else 'wild'
        detail = (f'{self.landed} reloads landed back in it, ' +
                  ('no settled save from before it' if best is None else
                   f'the newest settled save from before it is {emulator.frame - best[1]} frames old') +
                  f', reach {reach()} frames, none loaded')
        return None, (help_reason(kind, place, best is not None), detail)

    def refuse(self, refused):
        """Keep the help reason of ``refused`` (reason, detail) for the status's help request, the same until
        the battle ends, and log it once with its detail."""
        if self.refused is None:
            reason, detail = refused
            log.error('%s (%s)', reason, detail)
            self.refused = reason
