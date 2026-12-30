"""How rare a copy's DVs are for its family, in both generations, from tables the caller supplies.

A copy is scored as its family's final form at Lv 100 with full stat experience, on the branch its DVs
suit best. The score sums the five stats, with Attack weighted by attack_weight. Level, stat experience
and moves known are left out, since any copy can gain them later.

Rarity is the chance a uniformly random set of the four stored DVs, with HP derived from them, scores at
least as well, counted exactly over all 65536 sets.
"""
from bisect import bisect_left
from functools import lru_cache

import numpy

COMBOS = 65536
# Type ids below this are physical in both generations. Fire and above are special.
PHYSICAL_BELOW = 20
# Same-type attack bonus.
STAB = 1.5
DOMINANCE = 1.25
# The effect names of Gen I and Gen II. These moves faint the user, so they never count.
SELF_KO = frozenset({'EXPLODE_EFFECT', 'EFFECT_SELFDESTRUCT'})
# At Lv 100 with 65535 stat experience a stat is 2 * (base + DV) + 68, and HP adds 105 more.
STAT_BONUS, HP_BONUS = 68, 105


class RatingUnavailable(RuntimeError):
    """The move pools cannot be built, so no copy may be rated or released."""


def physical(move_type):
    return move_type < PHYSICAL_BELOW


def best_attacks(types, moves):
    """((physical value, move), (special value, move)), each value power times accuracy with the same-type
    bonus. A side without an attack is (0, None)."""
    best = {True: (0, None), False: (0, None)}
    for move in moves:
        power, accuracy, kind = move[:3]
        if power > 1:
            value = power * accuracy / 100 * (STAB if kind in types else 1)
            side = physical(kind)
            if value > best[side][0]:
                best[side] = (value, move)
    return best[True], best[False]


def attack_weight(types, moves):
    """1, 0 or 0.5 as physical attacks dominate, special ones do, or neither.

    ``moves`` holds (power, accuracy, type) of the damaging moves, without SELF_KO ones. A form with no
    damaging move is judged by its own types."""
    (strong, _), (special, _) = best_attacks(types, moves)
    if not strong and not special:
        strong = sum(map(physical, types))
        special = len(types) - strong
    if strong >= DOMINANCE * special:
        return 1
    return 0 if special >= DOMINANCE * strong else 0.5


def form(stats, types, moves):
    """(constant, attack weight). ``stats`` are the HP, Attack, Defense, Speed and Special base stats.
    A copy's score is the constant plus twice the weighted DVs."""
    weight = attack_weight(types, moves)
    weights = (1, weight, 1, 1, 1)
    constant = sum(2 * w * base + STAT_BONUS * w for w, base in zip(weights, stats)) + HP_BONUS
    return (int(round(constant)), weight)


def score(forms, dvs):
    """``dvs`` are HP, Attack, Defense, Speed and Special. HP is derived again from the other four."""
    attack, defense, speed, special = dvs[1:5]
    hp = (attack & 1) << 3 | (defense & 1) << 2 | (speed & 1) << 1 | special & 1
    rest = hp + defense + speed + special
    return max(int(constant + 2 * (rest + weight * attack)) for constant, weight in forms)


def shape(forms):
    """Constants shifted to start at 0, so families of one shape share one cached table."""
    low = min(constant for constant, _ in forms)
    return tuple(sorted((constant - low, weight) for constant, weight in forms))


@lru_cache(maxsize=1)
def _combos():
    values = numpy.arange(COMBOS)
    attack, defense, speed, special = values >> 12 & 15, values >> 8 & 15, values >> 4 & 15, values & 15
    hp = (attack & 1) << 3 | (defense & 1) << 2 | (speed & 1) << 1 | special & 1
    return hp + defense + speed + special, attack


@lru_cache(maxsize=512)
def _sorted_scores(key):
    rest, attack = _combos()
    best = numpy.max([constant + 2 * (rest + weight * attack) for constant, weight in key], axis=0)
    return numpy.sort(best.astype(numpy.int64)).tolist()


def tail(forms, dvs):
    """The chance a random copy of the family scores at least as well as one with ``dvs``."""
    key = shape(forms)
    low = min(constant for constant, _ in forms)
    scores = _sorted_scores(key)
    return (COMBOS - bisect_left(scores, score(forms, dvs) - low)) / COMBOS


def _at_least(key):
    """(the score of each of the 65536 sets, how many sets score at least as well)."""
    rest, attack = _combos()
    best = numpy.max([constant + 2 * (rest + weight * attack) for constant, weight in key], axis=0).astype(numpy.int64)
    return best, COMBOS - numpy.searchsorted(numpy.sort(best), best)


@lru_cache(maxsize=512)
def _chance_within(key, letter, shares):
    values = numpy.arange(COMBOS)
    letters = letter((values >> 8, values & 255))
    limits = numpy.full(letters.max() + 1, -1.0)
    for name, share in shares:
        limits[name] = share * COMBOS
    met = limits[letters] >= 0
    return float((_at_least(key)[1][met] <= limits[letters][met]).mean()) if met.any() else 0.0


@lru_cache(maxsize=512)
def _roll_within(key, share):
    best, at_least = _at_least(key)
    values = numpy.arange(COMBOS)
    shiny = (values >> 12 & 2 > 0) & (values >> 8 & 15 == 10) & (values >> 4 & 15 == 10) & (values & 15 == 10)
    plain = numpy.flatnonzero(~shiny)
    within = plain[at_least[plain] <= share * COMBOS]
    value = int(within[numpy.argmax(at_least[within])] if within.size else plain[numpy.argmax(best[plain])])
    attack, defense, speed, special = value >> 12 & 15, value >> 8 & 15, value >> 4 & 15, value & 15
    return ((attack & 1) << 3 | (defense & 1) << 2 | (speed & 1) << 1 | special & 1, attack, defense, speed, special)


def roll_within(forms, share):
    """The DVs of the commonest copy whose ``tail`` is at most ``share``, or of the best copy when none is
    that rare. Gen II's shiny DVs are left out, since a shiny is kept whatever its rarity."""
    return _roll_within(shape(forms), share)


# The family shape for a copy without species data: every stat counts and every base is equal.
GENERIC = ((0, 1),)


def valid(dvs):
    return (isinstance(dvs, (list, tuple)) and len(dvs) == 5
            and all(type(value) is int and 0 <= value <= 15 for value in dvs))


def generic(dex, dvs):
    return tail(GENERIC, dvs) if valid(dvs) else None


class Families:
    """Final forms per species from one game's tables.

    ``species`` maps a key to (stats, types, move ids, next keys), ``moves`` a move id to (power,
    accuracy, type), and ``machines`` a key to the TM and HM move ids the bot teaches it."""

    def __init__(self, species, moves, machines=None):
        self.species, self.moves, self.machines = species, moves, machines or {}
        self.parent = {}
        for key, (_, _, _, after) in species.items():
            for child in after:
                self.parent.setdefault(child, key)
        self._forms = {}

    @classmethod
    def known(cls, forms):
        """Final forms worked out elsewhere, such as in another adventure's trade inventory (trade/worth.py).
        A key they leave out is rated by the DV total."""
        families = cls({}, {})
        families._forms = {key: tuple(tuple(row) for row in rows) for key, rows in forms.items()}
        return families

    def path_ids(self, path):
        return sorted({move for key in path for move in self.species[key][2]} | set(self.machines.get(path[-1], ())))

    def path_moves(self, path):
        return [self.moves[move] for move in self.path_ids(path) if move in self.moves]

    def finals(self, key, path):
        after = [child for child in self.species[key][3] if child in self.species and child not in path]
        if not after:
            return [path]
        return [final for child in after for final in self.finals(child, path + [child])]

    def forms(self, key):
        """The final forms reachable from ``key``, with the moves learned since the family's first stage,
        or None for an unknown species."""
        if key in self._forms:
            return self._forms[key]
        if key not in self.species:
            return None
        root, chain = key, [key]
        while root in self.parent and self.parent[root] not in chain:
            root = self.parent[root]
            chain.insert(0, root)
        rows = []
        for path in self.finals(key, chain):
            stats, types = self.species[path[-1]][:2]
            rows.append(form(stats, tuple(types), self.path_moves(path)))
        self._forms[key] = tuple(rows)
        return self._forms[key]

    def score(self, key, dvs):
        forms = self.forms(key)
        return score(forms, dvs) if forms and valid(dvs) else None

    def tail(self, key, dvs):
        forms = self.forms(key)
        return tail(forms, dvs) if forms and valid(dvs) else None

    def rarity(self, key, dvs):
        value = self.tail(key, dvs)
        return generic(key, dvs) if value is None else value

    def roll_within(self, key, share):
        return roll_within(self.forms(key) or GENERIC, share)

    def chance_within(self, key, letter, shares):
        """The chance that a copy is at most as common as ``shares``, {letter: rarity}, asks of its own letter, with
        ``letter`` the function that reads it from the two DV bytes. Only the letters of ``shares`` are met."""
        return _chance_within(shape(self.forms(key) or GENERIC), letter, tuple(sorted(shares.items())))
