"""The levels that lost to each boss, kept for both generations.

A loss to a gym leader, an Elite Four member, the Champion or another boss goal raises the level the
team's best fighter trains to before that boss (the loss bar, planning/readiness.py). From the third
loss in a row to a gym leader of Red, Blue and Yellow each one starts a training wait instead
(planning/waits.py). A loss is a black out in the boss's room, a battle there that cannot end, or a
stall reload during a battle there. A boss is named by its trainer class too (BOSS_CLASSES), since
the rival, Giovanni and the Rocket executives fight on ordinary maps: a loss to one counts against
the goal under way, capped over the foe's level. The levels live in the adventure's store, so the
reload that follows does not take them back.

A fighter is a party Pokémon that is no egg and knows a damaging move. Only fighters count toward a
readiness bar or gate. A Gold run took a Lv 12 Chikorita and five Pokémon at Lv 3 to 5 back to
Falkner for hours: each loss ended on a Metapod that knows only Harden, the battle could not end,
and the reload went straight back in.
"""
from __future__ import annotations

from dataclasses import dataclass

KEY = 'boss_losses'
ACES = 'boss_aces'
WAITS = 'boss_waits'
# Goal keys an older version kept losses under, by the key that names the same boss now. Red, Blue
# and Yellow trained for Brock under 'train_brock' before every gym trained under 'train_' and its key.
RENAMED = {'train_brock': 'train_boulder'}

# The trainer classes that block the story until beaten, by generation: every rival battle, the gym
# leaders, the Elite Four, the Champion, Red, and the story's villains.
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
    """The trainer class of the boss ``snapshot`` is battling, or None outside a boss battle."""
    if getattr(snapshot, 'in_battle', 0) != 2:
        return None
    trainer = getattr(snapshot, 'trainer_class', None)
    return trainer if trainer in BOSS_CLASSES[generation] else None


@dataclass(frozen=True)
class Battle:
    """The fields of a battle that a blackout is read against, named as the snapshot names them: the kind
    (1 wild, 2 trainer), the trainer class, the foe and its level, and the map."""
    in_battle: int
    trainer_class: int
    enemy_species: int
    enemy_level: int
    map: int


class LastBattle:
    """The battle that just ended, for a blackout that reads after the battle mode has cleared.

    Gold, Silver and Crystal clear the battle mode before the party's hit points show the blackout and
    keep the rest, so the first snapshot with the whole party fainted reads no battle. Red, Blue and
    Yellow keep the mode until then. The loss note (league.note_loss) and the journal's blackout row
    both read the lost battle from here. Each feeds its own copy the snapshots it sees: the policy at
    every decision, the journal at every observation."""

    def __init__(self):
        self.battle = None

    def observe(self, snapshot):
        """Keep the battle ``snapshot`` is in. Once the whole party has fainted, return the battle it lost and
        forget it, so a later blackout never reads it. A new battle replaces it."""
        if getattr(snapshot, 'in_battle', 0):
            self.battle = Battle(snapshot.in_battle, snapshot.trainer_class, snapshot.enemy_species,
                                 snapshot.enemy_level, snapshot.map)
        if not getattr(snapshot, 'all_fainted', False):
            return None
        battle, self.battle = self.battle, None
        return battle


def fighter(mon, power):
    """Whether a party Pokémon fights: no egg, and ``power(move)`` is nonzero for one of its moves."""
    return not getattr(mon, 'egg', False) and any(power(move) for move in getattr(mon, 'moves', ()) if move)


def best_level(party, power):
    """The best fighter's level, or 0 when no Pokémon in ``party`` can deal damage."""
    slot = ace_slot(party, power)
    return 0 if slot is None else party[slot].level


def ace_slot(party, power, able=lambda mon: True):
    """The party slot of the best fighter that is ``able``, the first at the top level, or None when there is none.

    Both generations teach a field move to another member when one can learn it. A Gen II League ace
    once carried Cut and Strength in two of its four slots into the Elite Four."""
    return max((i for i, mon in enumerate(party) if fighter(mon, power) and able(mon)),
               key=lambda i: (getattr(party[i], 'level', 0), -i), default=None)


def lead_slot(party, power, uses=1):
    """The slot of the best fighter that can fight, or None when none can.

    It leads the training that waits on best_level, so the wait measures the one that gets the battles.
    One with no HP or fewer than ``uses`` attacks left steps back for the best that can fight."""
    return ace_slot(party, power, lambda mon: can_fight(mon, power, uses))


def can_fight(mon, power, uses=1):
    """Whether ``mon`` has HP and at least ``uses`` attacks left."""
    return bool(mon.hp) and sum(pp for move, pp in zip(mon.moves, mon.pp) if power(move)) >= uses


class Losses:
    """The best fighter level that lost to each boss and the training wait before it (planning/waits.py), by
    goal key, kept in ``store`` when one is given."""

    def __init__(self, store=None):
        self.store = store
        self.memory = {}

    def _saved(self, name):
        return (self.memory.get(name) if self.store is None else self.store.get(name)) or {}

    def _read(self, name):
        values = {}
        for key, value in self._saved(name).items():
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

    def waits(self):
        """For each gym leader that won: the losses in a row, and in a wait who trains and the level it started at."""
        return dict(self._saved(WAITS))

    def keep_wait(self, key, record):
        waits = self.waits()
        kept = {**waits.get(key, {}), **record}
        if waits.get(key) != kept:
            self._write(WAITS, {**waits, key: kept})

    def won(self, key):
        """Forget the losses in a row to ``key`` and the wait before it."""
        self._write(WAITS, {other: record for other, record in self.waits().items() if other != key})

    def battle_over(self):
        """The team stands outside a battle with HP, so the next loss is a new one."""
        waits = self.waits()
        if any('counted' in record for record in waits.values()):
            self._write(WAITS, {key: {name: value for name, value in record.items() if name != 'counted'}
                                for key, record in waits.items()})

    def note(self, key, level, ace=None, in_a_row=False):
        """Remember a loss to ``key`` by a team whose best fighter had ``level``. With ``in_a_row`` it also counts
        toward the waits (planning/waits.py) and ends the one before it.

        Every decision of a blackout notes its loss, and so does the guard that gives up on a battle, before
        each reload or hold. The levels only rise, and the count takes one per battle: a counted loss is
        marked in the store until the battle is over (battle_over)."""
        if in_a_row:
            waits = self.waits()
            record = waits.get(key, {})
            if not record.get('counted'):
                self._write(WAITS, {**waits, key: {'losses': record.get('losses', 0) + 1, 'counted': True}})
        aces = self.aces()
        if ace is not None and ace > aces.get(key, -1):
            aces[key] = ace
            self._write(ACES, aces)
        levels = self.levels()
        if level <= levels.get(key, -1):
            return
        levels[key] = level
        self._write(KEY, levels)
