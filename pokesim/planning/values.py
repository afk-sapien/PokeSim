"""What each kind of progress is worth to the arbiter. A new Pokédex entry is one unit.

Money is worth only what it funds.
"""
import time

from .arbiter import Tier
from .cost import FRAMES_PER_CATCH

NEW_ENTRY = 1.0
# A species' first level 100 credit.
LEVEL_100 = 0.5
# A better copy, per unit of the expected drop in the species' best DV tail.
QUALITY = 0.5
# Filler such as a rematch the purse does not need, a marathon, exploring or a shiny search.
SMALL = 0.05
# Self-destructing and one-hit knockout moves, as each generation names their effects.
NO_PP_UP = frozenset({'EXPLODE_EFFECT', 'OHKO_EFFECT', 'EFFECT_SELFDESTRUCT', 'EFFECT_OHKO'})
# Wall clock. Tests set their own.
clock = time.time
DAY = 86400


def days_since(at, now=None):
    """Whole days since wall-clock time ``at``, 0 when it is None or the clock was set back past it."""
    if at is None:
        return 0
    return max(0, int(((clock() if now is None else now) - at) // DAY))


def delivered_return(held, odds, days):
    """(tier, value) of a trip to a walking return that waits delivered in the cartridge. ``held`` says the
    run has a copy. The value grows each week, so the return is not left behind training forever."""
    if not held:
        return Tier.PROGRESS, NEW_ENTRY
    return Tier.UPGRADE, quality_catch(odds) + SMALL * days / 7


def quality_catch(odds):
    """What the next catch is worth to a species whose best copy has DV tail ``odds``.

    A wild copy's own tail is uniform from 0 to 1, so it beats the best copy with chance ``odds`` and
    then lowers the tail by ``odds / 2`` on average: an expected drop of ``odds ** 2 / 2``.
    """
    return QUALITY * odds * odds / 2


def passing_catch(odds, chance):
    """What a catch that passes is worth when a met copy passes only with ``chance``, at most ``odds``.

    A wild copy's own tail is uniform, so one that passes sits at ``chance / 2`` on average.
    """
    return QUALITY * (odds - chance / 2)


# Log lines. The goal rows keep no project, so only the log holds each pick's pass chance and F.
FLOOR_LINE = ('A floor refused a hunt the price ranked first: {floor}, {species}, chance {p:.3g}, F {F:.3g}, '
              'value {v:.3g}, frames {f:.0f}')
PICK_LINE = 'A hunt was picked: {kind}, {species}, {method}, chance {p:.3g}, F {F:.3g}'


def full_chance(chance, tries):
    """The chance that a hunt meeting ``tries`` targets, each passing with ``chance``, meets one that passes."""
    if chance <= 0 or tries <= 0:
        return 0.0
    return 1 - (1 - min(chance, 1.0)) ** tries


def pass_chance(p, room, per_target):
    """The full_chance of a hunt with ``room`` frames and ``per_target`` frames for each target met."""
    if room <= 0 or per_target <= 0:
        return 0.0
    return full_chance(p, room / per_target)


def hunt_catch(odds, chance, tries):
    """What a hunt that meets ``tries`` targets is worth: the passing catch times the chance one turns up."""
    return max(0.0, passing_catch(odds, chance)) * full_chance(chance, tries)


def hunt_frames(per_target, chance, tries):
    """Expected frames of a hunt once there. It meets full_chance over ``chance`` targets on average before
    one passes or its ``tries`` run out."""
    if chance <= 0:
        return per_target * max(0, tries) + FRAMES_PER_CATCH
    return per_target * full_chance(chance, tries) / min(chance, 1.0) + FRAMES_PER_CATCH


def rematch(short, gain=SMALL):
    """``short`` says the purse is below what it needs. ``gain`` is what the experience is worth."""
    return NEW_ENTRY if short else gain


def move_gain(before, after):
    """A move taught to a partner, from its battle power at level 100 without and with the move."""
    return LEVEL_100 * max(0, after - before) / max(1, before)


def pp_up_slot(mon, moves):
    """The slot of the strong, low-PP move a PP Up helps most, or None. ``moves`` is the game's move table."""
    options = []
    for slot, mid in enumerate(mon.moves):
        move = moves.get(mid, {})
        base = move.get('pp', 0)
        maximum = mon.max_pp[slot] if slot < len(mon.max_pp) else 0
        if (mon.level >= 60 and mon.hp > 0 and not mon.status and 0 < base <= 20
                and move.get('power', 0) >= 60 and move.get('effect') not in NO_PP_UP
                and base <= maximum < base + 3 * (base // 5)):
            options.append((move['power'], -base, -slot))
    return -max(options)[2] if options else None


def level_step(level, target):
    """A training step, as its share of the climb to the level 100 credit."""
    return LEVEL_100 * max(0, target - level) / max(1, 100 - level)
