"""The levels that lost to each boss.

They live in the adventure's store, so the reload after a loss does not take them back. A fighter is a
party Pokémon that is no egg and knows a damaging move, and only fighters count toward readiness.
"""
from __future__ import annotations

from dataclasses import dataclass

KEY = 'boss_losses'
ACES = 'boss_aces'
# Goal keys that older saves kept losses under, by the key that names the same boss now.
RENAMED = {'train_brock': 'train_boulder'}

# The trainer classes that block the story until beaten, by generation.
BOSS_CLASSES = {
    1: frozenset({25, 42, 43,                         # the rival
                  34, 35, 36, 37, 38, 39, 40,         # Brock to Blaine
                  29,                                 # Giovanni, at the Rocket Hideout, Silph Co. and his gym
                  33, 44, 46, 47}),                   # Bruno, Lorelei, Agatha, Lance
    2: frozenset({9, 42,                              # the rival
                  1, 2, 3, 4, 5, 6, 7, 8,             # Falkner to Clair
                  17, 18, 19, 21, 26, 35, 46, 64,     # Brock, Misty, Lt. Surge, Erika, Janine, Sabrina, Blaine, Blue
                  11, 13, 14, 15, 16, 63,             # Will, Bruno, Karen, Koga, Lance, Red
                  51, 55}),                           # the Rocket executives
}


def boss_trainer(snapshot, generation):
    if getattr(snapshot, 'in_battle', 0) != 2:
        return None
    trainer = getattr(snapshot, 'trainer_class', None)
    return trainer if trainer in BOSS_CLASSES[generation] else None


@dataclass(frozen=True)
class Battle:
    """A battle under the snapshot's own field names. ``in_battle`` is 1 for wild and 2 for trainer."""
    in_battle: int
    trainer_class: int
    enemy_species: int
    enemy_level: int
    map: int


class LastBattle:
    """The battle that just ended.

    Gen II clears the battle mode before the party's hit points show the blackout, so the first snapshot
    with the whole party fainted reads no battle. Gen I keeps the mode until then."""

    def __init__(self):
        self.battle = None

    def observe(self, snapshot):
        """The battle a blackout lost, or None. It is given once, so a later blackout never reads it."""
        if getattr(snapshot, 'in_battle', 0):
            self.battle = Battle(snapshot.in_battle, snapshot.trainer_class, snapshot.enemy_species,
                                 snapshot.enemy_level, snapshot.map)
        if not getattr(snapshot, 'all_fainted', False):
            return None
        battle, self.battle = self.battle, None
        return battle


def fighter(mon, power):
    return not getattr(mon, 'egg', False) and any(power(move) for move in getattr(mon, 'moves', ()) if move)


def best_level(party, power):
    slot = ace_slot(party, power)
    return 0 if slot is None else party[slot].level


def ace_slot(party, power, able=lambda mon: True):
    """The party slot of the best fighter that is ``able``, the first at the top level, or None."""
    return max((i for i, mon in enumerate(party) if fighter(mon, power) and able(mon)),
               key=lambda i: (getattr(party[i], 'level', 0), -i), default=None)


def lead_slot(party, power, uses=1):
    """The slot of the best fighter with HP and at least ``uses`` attacks left, or None.

    It leads the training that waits on best_level, so the wait measures the one that gets the battles."""
    return ace_slot(party, power, lambda mon: mon.hp and sum(
        pp for move, pp in zip(mon.moves, mon.pp) if power(move)) >= uses)


class Losses:
    """The best fighter level that lost to each boss, by goal key."""

    def __init__(self, store=None):
        self.store = store
        self.memory = {}

    def _read(self, name):
        saved = (self.memory.get(name) if self.store is None else self.store.read(name)) or {}
        values = {}
        for key, value in saved.items():
            key = RENAMED.get(key, key)
            values[key] = max(value, values.get(key, value))
        return values

    def _write(self, name, values):
        if self.store is None:
            self.memory[name] = values
        else:
            self.store.set(name, values)

    def levels(self):
        return self._read(KEY)

    def aces(self):
        """The best foe level seen in a loss to each boss with no ace of its own in a table."""
        return self._read(ACES)

    def note(self, key, level, ace=None):
        aces = self.aces()
        if ace is not None and ace > aces.get(key, -1):
            aces[key] = ace
            self._write(ACES, aces)
        levels = self.levels()
        if level <= levels.get(key, -1):
            return
        levels[key] = level
        self._write(KEY, levels)
