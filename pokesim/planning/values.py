"""What each kind of progress is worth to the arbiter. A new Pokédex entry is one unit.

Money is worth only what it funds.
"""
from .cost import FRAMES_PER_CATCH

NEW_ENTRY = 1.0
# A species' first level 100 credit.
LEVEL_100 = 0.5
# A better copy, per unit of the expected drop in the species' best DV tail.
QUALITY = 0.5
# A species' first shiny.
SHINY = 0.5
# Filler such as a marathon, exploring or a Gen II shiny session.
SMALL = 0.05
# Self-destructing and one-hit knockout moves, as each generation names their effects.
NO_PP_UP = frozenset({'EXPLODE_EFFECT', 'OHKO_EFFECT', 'EFFECT_SELFDESTRUCT', 'EFFECT_OHKO'})


def passing_catch(odds, chance):
    """What a catch that passes is worth when a met copy passes only with ``chance``, at most ``odds``.

    A wild copy's own tail is uniform, so one that passes sits at ``chance / 2`` on average.
    """
    return QUALITY * (odds - chance / 2)


# Log lines. The goal rows keep no project, so only the log holds each pick's pass chance and F.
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
