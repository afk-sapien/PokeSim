"""What each kind of progress is worth to the arbiter, in one unit for both generations.

The lead approved these weights (planner design S3, Decided). A new Pokédex entry is one unit and a
legendary counts as one entry. Money has no worth of its own. It is worth what it funds, so a rematch
is worth its prize only while the purse is short, and otherwise only the experience it pays. A shiny
search is filler and gets no extra worth.
"""
import time

from .arbiter import Tier
from .cost import FRAMES_PER_CATCH

NEW_ENTRY = 1.0
# A species' first level 100 credit.
LEVEL_100 = 0.5
# A species' first perfect copy.
PERFECT = 0.5
# A better copy, per unit of the expected drop in the species' best DV tail.
QUALITY = 0.5
# Filler such as a rematch the purse does not need, a marathon, exploring or a shiny search.
SMALL = 0.05
# The wall clock a waiting return's age is read from (days_since). Tests set their own.
clock = time.time
DAY = 86400


def days_since(at, now=None):
    """Whole days from wall-clock time ``at`` to ``now``, the clock's time unless given. None, a claim
    with no delivery date, is 0 days, and so is a clock set back past ``at``."""
    if at is None:
        return 0
    return max(0, int(((clock() if now is None else now) - at) // DAY))


def delivered_return(held, odds, days):
    """The tier and value of a trip to a walking return that waits delivered in the cartridge, for
    both generations.

    With no copy ``held`` in the party, the boxes or the Day Care, the catch is the species' copy:
    a new entry. Otherwise the battle keeps it only for a better roll, one better-DV catch against the
    best copy's tail ``odds``. A return the run leaves waiting gains SMALL for each week of the
    ``days`` since its delivery, so it is fetched in the end and not left behind training forever.
    """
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
    """What a catch that passes is worth to a species whose best copy has DV tail ``odds`` when a met copy
    passes only with ``chance``, at most ``odds``, as a Gen I copy must be pcvalue.RARITY_STEP times rarer.

    A wild copy's own tail is uniform, so one that passes sits at ``chance / 2`` on average and lowers the
    tail by ``odds - chance / 2``.
    """
    return QUALITY * (odds - chance / 2)


# The lines a hunt's price writes in both generations: one when a floor refuses a hunt the price ranked
# above the decision's pick, and one when a hunt is picked, so the pass chance and F of each pick can be
# read from the log. The goal rows keep no project, so the log is where they are kept. The pick line names
# the hunt's encounter method, such as grass or good rod, as its end line does (progress_events.END_LINE).
FLOOR_LINE = ('A floor refused a hunt the price ranked first: {floor}, {species}, chance {p:.3g}, F {F:.3g}, '
              'value {v:.3g}, frames {f:.0f}')
PICK_LINE = 'A hunt was picked: {kind}, {species}, {method}, chance {p:.3g}, F {F:.3g}'


def full_chance(chance, tries):
    """The chance that a hunt meeting ``tries`` targets, each passing with ``chance``, meets one that passes."""
    if chance <= 0 or tries <= 0:
        return 0.0
    return 1 - (1 - min(chance, 1.0)) ** tries


def pass_chance(p, room, per_target):
    """The chance that a hunt with ``room`` frames to meet targets, ``per_target`` frames each, meets
    one that passes, when each passes with chance ``p`` (full_chance)."""
    if room <= 0 or per_target <= 0:
        return 0.0
    return full_chance(p, room / per_target)


def hunt_catch(odds, chance, tries):
    """What a hunt is worth when a met copy passes with ``chance`` and it meets ``tries`` targets before
    its bound ends: the passing catch for a best copy with DV tail ``odds``, times the chance F that a
    copy that passes turns up at all (full_chance). A hunt that meets one target in a hundred that
    passes and has room for 17 finds one with F 0.16, so it is worth a sixth of its catch."""
    return max(0.0, passing_catch(odds, chance)) * full_chance(chance, tries)


def hunt_frames(per_target, chance, tries):
    """What a hunt takes once there: the targets met, ``per_target`` frames each, until one passes with
    ``chance`` or the ``tries`` its bound holds run out, F over ``chance`` targets on average, and a
    catch. With no chance to price, it is the ``tries`` it may meet and a catch."""
    if chance <= 0:
        return per_target * max(0, tries) + FRAMES_PER_CATCH
    return per_target * full_chance(chance, tries) / min(chance, 1.0) + FRAMES_PER_CATCH


def rematch(short, gain=SMALL):
    """A rematch while ``short``, the purse below what it needs, is worth what the prize funds: one unit.
    At the cap the prize funds nothing, so it is worth ``gain``, what its experience buys the party."""
    return NEW_ENTRY if short else gain


def move_gain(before, after):
    """A move taught to a partner, as its share of a level 100 credit: the battle power it adds over
    ``before``, the partner's battle power at level 100 without it."""
    return LEVEL_100 * max(0, after - before) / max(1, before)


def level_step(level, target):
    """A training step from ``level`` to ``target``, as its share of the climb to the level 100 credit."""
    return LEVEL_100 * max(0, target - level) / max(1, 100 - level)
