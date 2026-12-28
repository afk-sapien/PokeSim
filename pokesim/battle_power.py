"""Core's Generation I Battle Power on the prepared game data, with the damage the battle policy expects."""
from pokecore.gen1_battle_power import BattlePower

from .ram import PartyMon
from .strategy_data import MATCHUPS, MOVES, SPECIES


class _BattlePower(BattlePower):
    def damage(self, move_id, attacker, defender):
        from .policies.battle import damage
        return damage(move_id, attacker, defender)

    def battler(self, mon):
        core = super().battler(mon)
        return None if core is None else PartyMon(**vars(core))


_POWER = _BattlePower(SPECIES, MOVES, MATCHUPS)
REFERENCE_TYPES = _POWER.reference_types
moveset_score = _POWER.moveset_score
battler = _POWER.battler
battle_power = _POWER.battle_power
type_outcomes = _POWER.type_outcomes
type_powers = _POWER.type_powers
best_replacement = _POWER.best_replacement
