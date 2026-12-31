"""Generation I stat formulas and battle power estimate, for sorting a collection.

The caller supplies the game tables:

* ``species``: internal species ID to a dict with ``stats`` (base HP, Attack,
  Defense, Speed, Special) and ``types``.
* ``moves``: move ID to a dict with ``name``, ``power``, ``type``, ``accuracy``
  (percent) and ``effect`` (the pokered effect constant).
* ``matchups``: ``(move type, defender type)`` to a damage factor, neutral when missing.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache, partial
from math import isqrt, sqrt

STAT_NAMES = ('HP', 'Attack', 'Defense', 'Speed', 'Special')
UTILITY = {'HEAL_EFFECT': 0.12, 'SLEEP_EFFECT': 0.08,
           'PARALYZE_EFFECT': 0.06, 'LEECH_SEED_EFFECT': 0.06}
HIGH_CRITICAL = ('RAZOR_LEAF', 'SLASH', 'CRABHAMMER', 'KARATE_CHOP')
# Types 20 and up are special in Generation I.
SPECIAL_TYPES_START = 20


@dataclass(frozen=True)
class Battler:
    species: int
    hp: int
    max_hp: int
    level: int
    nick: str = ''
    status: int = 0
    types: tuple[int, ...] = ()
    moves: tuple[int, ...] = ()
    pp: tuple[int, ...] = ()
    attack: int = 1
    defense: int = 1
    speed: int = 1
    special: int = 1


def stat_exp_bonus(stat_exp: int) -> int:
    """The cartridge's CalcStat rounds the square root up."""
    root = isqrt(stat_exp)
    return min(255, root + (root * root < stat_exp)) // 4


def calculated_stat(base: int, level: int, dv: int, stat_exp: int, *, hp: bool = False) -> int:
    """One stat as the cartridge computes it on withdrawal from a box."""
    value = ((base + dv) * 2 + stat_exp_bonus(stat_exp)) * level // 100
    return min(999, value + (level + 10 if hp else 5))


def _valid(mon, species):
    level, dvs, training = mon.get('level'), mon.get('dvs'), mon.get('stat_exp')
    return (bool(species) and type(level) is int and 1 <= level <= 100
            and isinstance(dvs, (list, tuple)) and len(dvs) == 5
            and isinstance(training, (list, tuple)) and len(training) == 5
            and not any(type(v) is not int or not 0 <= v <= 15 for v in dvs)
            and not any(type(v) is not int or not 0 <= v <= 65535 for v in training))


def calculated_stats(mon, species: dict) -> dict | None:
    """Stats by name for a mon dict with ``species``, ``level``, ``dvs`` and ``stat_exp``, or None."""
    data = species.get(mon.get('species'))
    if not _valid(mon, data):
        return None
    return {label: calculated_stat(base, mon['level'], dv, exp, hp=index == 0)
            for index, (label, base, dv, exp) in enumerate(zip(STAT_NAMES, data['stats'], mon['dvs'],
                                                                mon['stat_exp']))}


def stored_strength(mon, species: dict) -> dict:
    """Calculated stats, their total and a power figure, each None without individual data."""
    stats = calculated_stats(mon, species)
    if stats is None:
        return {'calculated_stats': None, 'stat_total': None, 'power': None}
    hp, attack, defense, speed, special = (stats[name] for name in STAT_NAMES)
    offense = (3 * max(attack, special) + min(attack, special)) / 4
    durability = 2 * defense * special / (defense + special)
    power = int(offense * sqrt(hp * durability) * (1 + speed / 500) / 50)
    return {'calculated_stats': stats, 'stat_total': sum(stats.values()), 'power': power}


def dv_rating(mon) -> dict:
    """Rate all five DVs, including derived HP, out of 75."""
    dvs = mon.get('dvs')
    if (not isinstance(dvs, (list, tuple)) or len(dvs) != 5
            or any(type(value) is not int or not 0 <= value <= 15 for value in dvs)):
        return {'dv_stars': None, 'dv_total': None, 'dv_percent': None}
    total = sum(dvs)
    stars = 4 if total == 75 else 3 if total >= 60 else 2 if total >= 38 else 1
    return {'dv_stars': stars, 'dv_total': total, 'dv_percent': round(total * 100 / 75, 1)}


def best_slot(score, moves, new_move, protected=()) -> int | None:
    """The slot of ``moves`` that ``new_move`` should replace, or None when ``score`` of the changed moves gains too
    little. Both generations use it."""
    def improved(slot):
        return score(tuple(new_move if i == slot else mid for i, mid in enumerate(moves)))
    slots = [i for i, mid in enumerate(moves) if mid not in protected]
    slot = max(slots, key=lambda i: (improved(i), moves[i] == 0, -score((moves[i],))), default=None)
    return slot if slot is not None and improved(slot) > score(moves) * 1.03 + 0.1 else None


class BattlePower:
    """Estimates from one set of game tables, cached per instance."""

    def __init__(self, species: dict, moves: dict, matchups: dict):
        self.species, self.moves, self.matchups = species, moves, matchups
        self.reference_types = tuple(sorted({typ for data in species.values() for typ in data['types']}))
        self._outcomes = lru_cache(maxsize=16384)(self._outcomes_uncached)
        self._power = lru_cache(maxsize=8192)(self._power_uncached)
        self._type_powers = lru_cache(maxsize=8192)(self._type_powers_uncached)

    def effectiveness(self, move_type, defender_types) -> float:
        factor = 1.0
        for typ in set(defender_types):
            factor *= self.matchups.get((move_type, typ), 1.0)
        return factor

    def damage(self, move_id, attacker, defender) -> float:
        """Expected damage of a hit that connects, before accuracy."""
        move = self.moves.get(move_id)
        if not move:
            return 0.0
        name, effect = move['name'], move['effect']
        # The cartridge lists Night Shade at power 0.
        if name in ('SEISMIC_TOSS', 'NIGHT_SHADE'):
            return float(attacker.level)
        if not move['power']:
            return 0.0
        factor = self.effectiveness(move['type'], defender.types)
        if not factor:
            return 0.0
        if name in ('SONICBOOM', 'DRAGON_RAGE'):
            return 20.0 if name == 'SONICBOOM' else 40.0
        if name == 'SUPER_FANG':
            return float(max(1, defender.hp // 2))
        if name == 'PSYWAVE':
            return max(1.0, attacker.level * 0.75)
        if effect == 'OHKO_EFFECT':
            return float(defender.hp) if attacker.speed >= defender.speed else 0.0
        # The cartridge gives Counter no effect and a power of 1.
        if effect == 'BIDE_EFFECT' or name == 'COUNTER':
            return 0.0
        physical = move['type'] < SPECIAL_TYPES_START
        attack = attacker.attack if physical else attacker.special
        defense = defender.defense if physical else defender.special
        if effect == 'EXPLODE_EFFECT':
            defense = max(1, defense // 2)
        raw = ((2 * attacker.level // 5 + 2) * move['power'] * max(1, attack) // max(1, defense)) // 50 + 2
        raw *= 1.5 if move['type'] in attacker.types else 1
        raw *= factor * 0.925
        # The critical rate comes from the species' base Speed.
        base_speed = self.species.get(attacker.species, {}).get('stats', [0, 0, 0, attacker.speed])[3]
        threshold = base_speed // 2
        if name in HIGH_CRITICAL:
            threshold *= 8
        critical_chance = min(255, threshold) / 256
        critical_multiplier = (4 * attacker.level // 5 + 2) / max(1, 2 * attacker.level // 5 + 2)
        raw *= 1 + critical_chance * (critical_multiplier - 1)
        if effect in ('ATTACK_TWICE_EFFECT', 'TWINEEDLE_EFFECT'):
            raw *= 2
        elif effect == 'TWO_TO_FIVE_ATTACKS_EFFECT':
            raw *= 3
        return raw

    def moveset_score(self, mon, moves=None) -> float:
        """Percent of HP per turn, averaged over one same-level opponent of each type.

        Opponents have 3L + 10 HP and 2L + 5 defenses. Utility effects add at most 20 percent.
        """
        moves = mon.moves if moves is None else moves
        outcomes = self._mon_outcomes(mon, moves)
        return sum(outcomes) / len(outcomes) * self._utility(moves)

    def _utility(self, moves):
        effects = {self.moves.get(mid, {}).get('effect') for mid in moves}
        return 1 + min(0.2, sum(UTILITY.get(effect, 0) for effect in effects))

    def _mon_outcomes(self, mon, moves):
        return self._outcomes(mon.species, mon.level, tuple(mon.types), mon.attack, mon.defense, mon.speed,
                              mon.special, mon.max_hp, tuple(dict.fromkeys(moves)))

    def _outcomes_uncached(self, species, level, types, attack, physical_defense, speed, special, max_hp, moves):
        mon = Battler(species, max_hp, max_hp, level, types=types, moves=moves,
                      attack=attack, defense=physical_defense, speed=speed, special=special)
        hp, defense = 3 * level + 10, 2 * level + 5
        outcomes = []
        for typ in self.reference_types:
            enemy = Battler(0, hp, hp, level, types=(typ, typ), defense=defense, special=defense, speed=defense)
            outcomes.append(max((self._hp_per_turn(mid, mon, enemy) for mid in moves), default=0) / hp * 100)
        return tuple(outcomes)

    def _hp_per_turn(self, mid, mon, enemy):
        move = self.moves.get(mid, {})
        effect = move.get('effect')
        if not move or effect in ('OHKO_EFFECT', 'BIDE_EFFECT'):
            return 0
        connected = self.damage(mid, mon, enemy)
        value = min(enemy.hp, connected) * min(255, move['accuracy'] * 255 // 100) / 256
        if effect in ('CHARGE_EFFECT', 'FLY_EFFECT') or move['name'] == 'DIG':
            value *= 0.5
        if effect == 'HYPER_BEAM_EFFECT' and connected < enemy.hp:
            value *= 0.5
        if effect == 'RECOIL_EFFECT':
            value *= 0.75
        if effect == 'EXPLODE_EFFECT':
            value *= 0.1
        return value

    def stored_strength(self, mon) -> dict:
        return stored_strength(mon, self.species)

    def battler(self, mon) -> Battler | None:
        """A full-health battler from a stored mon dict."""
        stats = calculated_stats(mon, self.species)
        if stats is None:
            return None
        return Battler(mon['species'], stats['HP'], stats['HP'], mon['level'],
                       types=tuple(self.species[mon['species']]['types']), moves=tuple(mon.get('moves', ())),
                       attack=stats['Attack'], defense=stats['Defense'],
                       speed=stats['Speed'], special=stats['Special'])

    def battle_power(self, mon) -> int | None:
        """None when the mon's moves or individual data are unusable."""
        key = self._key(mon)
        return None if key is None else self._power(*key)

    def type_outcomes(self, mon) -> tuple[float, ...] | None:
        """Percent of HP per turn against each of ``reference_types``, or None as ``battle_power``."""
        return None if self._key(mon) is None else self._mon_outcomes(self.battler(mon), mon['moves'])

    def type_powers(self, mon) -> tuple[int, ...] | None:
        """Battle power against only each of ``reference_types`` in turn, or None as ``battle_power``."""
        key = self._key(mon)
        return None if key is None else self._type_powers(*key)

    def _key(self, mon):
        moves = mon.get('moves')
        if (not isinstance(moves, (list, tuple)) or not 1 <= len(moves) <= 4
                or any(type(mid) is not int or mid != 0 and mid not in self.moves for mid in moves)
                or calculated_stats(mon, self.species) is None):
            return None
        return mon['species'], mon['level'], tuple(mon['dvs']), tuple(mon['stat_exp']), tuple(moves)

    def _keyed_battler(self, species, level, dvs, training, moves):
        return self.battler({'species': species, 'level': level, 'dvs': dvs, 'stat_exp': training, 'moves': moves})

    def _power_uncached(self, *key):
        mon = self._keyed_battler(*key)
        return self._rating(self.moveset_score(mon), mon)

    def _type_powers_uncached(self, *key):
        mon = self._keyed_battler(*key)
        utility = self._utility(mon.moves)
        return tuple(self._rating(outcome * utility, mon) for outcome in self._mon_outcomes(mon, mon.moves))

    @staticmethod
    def _rating(score, mon):
        durability = 2 * mon.defense * mon.special / (mon.defense + mon.special)
        return int(score * sqrt(mon.max_hp * durability) * (1 + mon.speed / 500) / 10)

    def best_replacement(self, mon, new_move, protected=()) -> int | None:
        """The move slot ``new_move`` should replace, or None without a meaningful gain."""
        if new_move not in self.moves or new_move in mon.moves:
            return None
        return best_slot(partial(self.moveset_score, mon), mon.moves, new_move, protected)
