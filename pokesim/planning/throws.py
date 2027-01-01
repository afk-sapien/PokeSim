"""The chance one ball catches a wild Pokémon, by each generation's own formula."""

# A catch whose next throw is under this chance weakens its target first.
THROW_BAR = 0.1
# A Pokémon the running search is for stays from this chance of all the balls it may get.
SEARCH_BAR = 0.5
# The balls an ordinary catch keeps, by generation, for a species met only once.
LAST_BALLS = {1: 0, 2: 3}
# Sleep and freeze in the status byte, the same bits in both generations.
SLEEP_OR_FREEZE = 0b100111
# Gen II catch rate multipliers. The other Apricorn balls have conditions, so they count as a Poké Ball.
GEN2_BALLS = {'ULTRA BALL': 2, 'GREAT BALL': 1.5, 'PARK BALL': 1.5}
# What Gen I draws a ball's first random number below, and the HP divisor of its second.
GEN1_BALLS = {'POKE_BALL': (256, 12), 'GREAT_BALL': (201, 8), 'ULTRA_BALL': (151, 12), 'SAFARI_BALL': (151, 12)}


def spare_throw(generation, balls, once=False, restock=lambda: False):
    """Whether a catch may throw one of ``balls``. A species met only ``once`` may throw the last one.
    ``restock()`` says money past the reservations can buy more."""
    return (once and balls > 0) or balls > LAST_BALLS[generation] or restock()


def after_refusal(blocks, clock, began, seen, once):
    """Frames to wait at the battle menu when the game refused every ball for a wanted wild foe, or None to leave it.
    Never an attack, since the foe does nothing while the menu is open.

    ``blocks`` holds the clock each ball's refusal ends at, and ``seen`` those of this battle, which began at
    ``began``. A second one leaves an ordinary foe, but never one met only ``once``. The battle timeout bounds the wait."""
    from ..runtime.supervision import REFUSED_SHORTCUT
    # A block set before this battle began is no refusal of this foe.
    seen.update(until for until in blocks if until - REFUSED_SHORTCUT.frames >= began)
    return None if len(seen) >= 2 and not once else min(600, min(blocks) - clock)


def search_stays(missing, thrown, together):
    """Whether a search throws at the Pokémon it is for though one ball is under THROW_BAR and nobody can weaken it.
    ``together()`` is the chance of all the balls it may get. The ones ``thrown`` were judged before the first."""
    return missing or thrown > 0 or together() >= SEARCH_BAR


def spare_words(generation):
    last = LAST_BALLS[generation]
    return f'more than {last} Poké Balls or the money to buy more' if last else 'a Poké Ball'


def wild_moves(learnset, level, first=()):
    """The moves a wild Pokémon knows at ``level``. Both generations forget the oldest past four."""
    moves = [move for move in first if move]
    for learned, move in learnset:
        if learned <= level and move not in moves:
            moves.append(move)
    return moves[-4:]


def wild_foe(stats, level, hp_index=0):
    """(HP, stats with the best DVs, stats with the worst DVs) of a wild Pokémon at ``level``.

    The best serve for its HP and defences and the worst for its attacks, both in the party's favour, so
    a hunt is skipped only when no wild copy could be weakened."""
    hp = (stats[hp_index] + 15) * 2 * level // 100 + level + 10
    return hp, [(base + 15) * 2 * level // 100 + 5 for base in stats], [base * 2 * level // 100 + 5 for base in stats]


def gen1_throw(rate, ball, hp, max_hp, status):
    """The chance one ball catches in Gen I.

    A first random number under the ball's range catches at once below the status bonus, 25 for sleep
    or freeze and 12 for any other status, and otherwise must be at most the catch rate past that
    bonus. A second, from 0 to 255, must then be at most 255 max HP over the ball's divisor, divided
    by a quarter of the HP left.
    """
    span, divisor = GEN1_BALLS[ball]
    bonus = 25 if status & SLEEP_OR_FREEZE else 12 if status else 0
    shake = max_hp * 255 // divisor // max(1, hp // 4)
    second = 1 if shake >= 255 else (shake + 1) / 256
    return (min(bonus, span) + max(0, min(span - bonus, rate + 1)) * second) / span


def gen2_throw(rate, multiplier, hp, max_hp, status):
    """The chance one ball catches in Gen II.

    The catch rate times the ball's multiplier is scaled by (3 max HP - 2 HP) / 3 max HP in the
    cartridge's byte arithmetic, which quarters both past 255, and sleep or freeze add 10. A bug in
    the cartridge leaves paralysis, burn and poison worth nothing. A ball catches when a random byte
    is at most the result.
    """
    value = min(255, int(rate * multiplier))
    three, two = 3 * max_hp, 2 * hp
    if three > 255:
        three, two = (three >> 2) & 255, max(1, (two >> 2) & 255)
    if three:
        value = max(1, value * (three - two) // three)
    if status & SLEEP_OR_FREEZE:
        value = min(255, value + 10)
    return (value + 1) / 256
