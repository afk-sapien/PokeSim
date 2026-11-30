"""Game formulas shared by Red, Blue, Yellow, Gold, Silver and Crystal.

The experience curves are the same in both generations. ``growth`` is the curve's name
without the GROWTH_ prefix: 'FAST', 'MEDIUM_FAST', 'MEDIUM_SLOW' or 'SLOW'. Any other
value, including None, reads as MEDIUM_FAST, the cube curve.
"""
from bisect import bisect_right
from functools import cache


def experience_at(level, growth):
    """The total experience a Pokémon has on reaching ``level``, clamped to 1 to 100."""
    n = max(1, min(100, level))
    if growth == 'FAST':
        return 4 * n ** 3 // 5
    if growth == 'SLOW':
        return 5 * n ** 3 // 4
    if growth == 'MEDIUM_SLOW':
        return max(0, 6 * n ** 3 // 5 - 15 * n ** 2 + 100 * n - 140)
    return n ** 3


def experience_progress(total, level, growth):
    """Progress through ``level``: its start and the next level's, what remains and a percent."""
    start = experience_at(level, growth)
    end = experience_at(min(100, level + 1), growth)
    return {'total': total, 'level_start': start, 'next_level': end,
            'remaining': max(0, end - total), 'max_level': level >= 100,
            'percent': 100 if level >= 100 else round(max(0, min(100, (total - start) * 100 / max(1, end - start))), 1)}


@cache
def _curve(growth):
    return tuple(experience_at(level, growth) for level in range(1, 101))


def level_at(experience, growth):
    """The highest level from 1 to 100 that ``experience`` reaches, as the cartridge works it out."""
    return max(1, bisect_right(_curve(growth), experience))


def day_care_fee(start_level, experience, growth):
    """What the Day Care asks to return a Pokémon left at ``start_level`` that now has ``experience``.

    100, plus 100 for each level its experience has reached past ``start_level``, counted up to
    level 100. Both generations charge it.
    """
    reached = max(level for level in range(start_level, 101) if experience_at(level, growth) <= experience)
    return (reached - start_level + 1) * 100
