"""What a goal is expected to cost, for both generations.

A search costs the walk to its map and then the encounters it takes to meet what it wants, each
counted with the walking that finds it. The cost is what the arbiter divides a goal's value by, and
three times it is the budget the progress monitor gives the goal.

The encounter odds come from core's tables read from the adventure's own cartridge, with a randomized
run's overrides applied, never from a committed table. Each host loads them once per adventure.
"""
import logging
from functools import cached_property, lru_cache
from pathlib import Path

log = logging.getLogger(__name__)

# What a search is expected to cost, in decisions. A wild battle takes about 75 with the walking that
# finds it, and crossing one map on the way takes about 150.
DECISIONS_PER_BATTLE = 75
DECISIONS_PER_MAP = 150
# Estimates in frames: one walking step and one cast of a rod with the wait for a bite in both
# generations, and one Gen II wild battle with its catch attempt or its escape.
FRAMES_PER_TILE = 16
FRAMES_PER_BATTLE = 1500
FRAMES_PER_CAST = 240
# One Gen I wild battle with its catch attempt or its escape, by how it was met, measured on postgame
# hunts that ended at their target or their budget: a hooked battle runs longest and a park battle, one
# ball or bait at a time, shortest. No surf hunt was measured, so surf takes grass.
GEN1_BATTLE_FRAMES = {'grass': 748, 'surf': 748, 'fish': 1921, 'safari': 632}
# A Gen II hunt's pace: the frames from one wild battle on its map to the next, by how it meets its foes, for the
# goal watch's gap test (progress_events.GoalWatch.healthy). Each figure is the gap between wild battles inside a
# running hunt in local deep-save replays, taken toward the slow side: a pace set too fast stands down a hunt at
# work, and one set too slow is still bounded by the hunt's price. All are on the not-proven list until the
# hosted hunt line, which names the method, gives a real count per method.
# - rods: q3 of n 3 good rod gaps in Gold (q1 1,972, median 3,052, q3 3,103); the old and super rods take it.
# - grass: not measured (n 2 in Gold, 865 and 1,207), so it keeps FRAMES_PER_BATTLE.
# - Surf: n 66 gaps in Gold with only Surf hunts allowed (q1 1,236, median 1,629, q3 2,430), the median rounded
#   up. The first battle after a Surf hunt starts comes later (n 18: q1 2,292, median 2,826, q3 4,993), as the
#   walk to the water is in it.
# - Rock Smash: not measured yet, FRAMES_PER_BATTLE.
# - Headbutt: not measured (the same replay with only Headbutt hunts allowed offered none, n 0); a bad tree
#   (score 5 to 9 in the trainer's tree table, treemons.asm) gives a battle on one Headbutt in ten, at about 600
#   frames a Headbutt from the field move menu, plus the battle.
GEN2_ROD_PACE = 3100
GEN2_SURF_PACE = 1700
GEN2_PACE = {'grass': FRAMES_PER_BATTLE, 'surf': GEN2_SURF_PACE, 'rock smash': FRAMES_PER_BATTLE,
             'old rod': GEN2_ROD_PACE, 'good rod': GEN2_ROD_PACE, 'super rod': GEN2_ROD_PACE,
             'headbutt': 10 * 600 + FRAMES_PER_BATTLE}
# What each catch costs on top of meeting the Pokémon: the throws, the box and the heal and restock
# trips the catches bring. Measured on three Red and three Yellow postgame saves, quality hunts took
# 30000 to 60000 frames per catch beyond the encounters themselves.
FRAMES_PER_CATCH = 30000
# Gen I picks one of ten wild slots with these chances out of 256, in grass and in water alike.
GEN1_SLOTS = (51, 51, 39, 25, 25, 25, 13, 13, 11, 3)
# Gen II grass has seven slots for each time of day and water has three.
GEN2_GRASS = (30, 30, 20, 10, 5, 4, 1)
GEN2_WATER = (60, 30, 10)
GEN2_TIMES = {'morn': 'morning', 'day': 'day', 'nite': 'night'}
# A search the cartridge's tables cannot price, such as one under a unit test with no cartridge or on an
# unverified dump, meets its target in this percent of encounters, with this many steps between them.
UNPRICED_CHANCE = 10
UNPRICED_STEPS = 10
# Gen I's Champion trainer class, the rival's last appearance. The Elite Four's are events.ELITE_FOUR.
CHAMPION_CLASS = 43


def search_expected(chance, maps=0, odds=1.0, needed=1.0, per_map=DECISIONS_PER_MAP, per_battle=DECISIONS_PER_BATTLE):
    """What a search is expected to take: the maps on the way, then the wild battles it takes to meet
    ``needed`` Pokémon found in ``chance`` percent of them, of which ``odds`` hold what the search is for.

    The cost is in decisions unless ``per_map`` and ``per_battle`` are given in another unit, such as frames.
    """
    battles = needed / (min(100, max(1, chance)) / 100 * odds)
    return maps * per_map + battles * per_battle


def slot_chance(slots, species, chances):
    """The percent of encounters that meet ``species``, from (level, species) slots and each slot's
    share of ``chances``, such as ``GEN1_SLOTS``."""
    total = sum(chances)
    return 100 * sum(chance for (_, name), chance in zip(slots, chances) if name == species) / total


_WARNED = set()


def game_data(rom_path, version):
    """Core's tables for the cartridge at ``rom_path``, with a randomized run's overrides applied.

    None when the file is missing, is a known cartridge of another version, or is not a Pokémon game
    core recognises, such as the demo ROM. The planner then uses unpriced costs, with one warning per
    cartridge. A recognised Pokémon game whose tables fail to read raises, since its plan would be wrong.
    """
    from pokecore import cartridges, romdata
    from .. import randomized
    try:
        run = randomized.current(rom_path)
        if run is not None and run.version == version:
            return run.effective
        raw = Path(rom_path).read_bytes()
    except OSError:
        return None
    cartridge = cartridges.identify(raw)
    if cartridge is not None and cartridge.version != version:
        return None
    try:
        return romdata.load_cached(raw, version)
    except romdata.UnsupportedCartridge as error:
        # Core refuses a cartridge whose header names no Pokémon game before reading it. Any other read
        # error is a Pokémon game's and raises.
        if str(rom_path) not in _WARNED:
            _WARNED.add(str(rom_path))
            log.warning('%s is not a Pokémon game core recognises (header title %r: %s), so catch costs are unpriced',
                        rom_path, error.title, error)
        return None


@lru_cache(maxsize=8)
def gym_leaders(rom_path, variant):
    """(party, [member, slot, move] rows) of each Gen I gym leader by badge bit, from the cartridge at
    ``rom_path``: who the leader brings and the moves the game writes over their level-up moves.

    ``variant`` is the game data loaded, which Blue shares with Red, so a known cartridge names its own version.
    Empty when they do not read. The leaders then fight with their level-up moves alone, which the log
    says once, and a restart tries again."""
    from pokecore import cartridges, romdata
    from .. import randomized
    try:
        raw = Path(rom_path).read_bytes()
        known = randomized.current(rom_path) or cartridges.identify(raw)
        version = known.version if known else variant
        data = game_data(rom_path, version)
        if data is None:
            raise ValueError(f'it holds no {version} game core recognises')
        rows = romdata.leader_moves(raw, version)
        return {bit: (data.trainers[key]['party'], rows[key])
                for bit, key in zip((1, 2, 4, 8, 16, 32, 64, 128), romdata.LEADERS) if key in rows}
    except (OSError, ValueError, LookupError) as error:
        log.warning('The gym leaders of %s did not read (%s), so they are judged by their level-up moves alone',
                    rom_path, error)
        return {}


class WildOdds:
    """Gen I encounter odds from core's tables: what a step in grass or water and a cast of a rod meet."""

    def __init__(self, data):
        self.data = data

    def encounter(self, method, map_id, species):
        """The percent of encounters on ``map_id`` that meet ``species``, and the steps between encounters.
        ``method`` is 'grass', 'safari' or 'surf'. A map with no such table gives (0, None)."""
        table = self.data.encounters.get(f'{"water" if method == "surf" else "grass"}:{map_id}')
        if not table or not table.get('rate'):
            return 0, None
        return slot_chance(table['slots'], species, GEN1_SLOTS), 256 / table['rate']

    def battle_experience(self, map_id):
        """The experience one wild battle in ``map_id``'s grass pays a lone winner, at the table's top level
        and its slots' average base experience, or None for a map with no grass table. Gen I pays base
        experience times level over 7."""
        table = self.data.encounters.get(f'grass:{map_id}')
        if not table or not table.get('rate'):
            return None
        top = max(level for level, _ in table['slots'])
        base = sum(chance * self.data.species[species]['base_exp']
                   for (_, species), chance in zip(table['slots'], GEN1_SLOTS)) / sum(GEN1_SLOTS)
        return base * top / 7

    @cached_property
    def league_experience(self):
        """The experience one League run pays in all: the Elite Four's Pokémon and the mean of the
        Champion's three parties, at base experience times level over 7, and half again for a trainer's
        Pokémon. None when the cartridge's trainer table lacks a League party. Read once, as the
        cartridge's trainer table never changes."""
        from ..events import ELITE_FOUR

        def paid(party):
            return sum(self.data.species[mon['species']]['base_exp'] * mon['level'] / 7 for mon in party) * 1.5
        trainers = self.data.trainers.values()
        elite = [paid(trainer['party']) for trainer in trainers if trainer['class'] in ELITE_FOUR]
        champion = [paid(trainer['party']) for trainer in trainers if trainer['class'] == CHAMPION_CLASS]
        if len(elite) != len(ELITE_FOUR) or not champion:
            return None
        return sum(elite) + sum(champion) / len(champion)

    def cast(self, rod, map_id, species):
        """The percent of casts of ``rod``, such as 'SUPER_ROD', that hook ``species`` on ``map_id``, and
        the share of casts that hook anything."""
        found = self.data.fishing_slots(rod.lower(), map_id)
        if not found:
            return 0, 0
        share = sum(slot['probability'] for slot in found['slots'] if slot['species'] == species)
        return 100 * found['bite'] * share, found['bite']


def wild_odds(rom_path, version):
    """The Gen I odds for an adventure's cartridge, or None when it cannot be read."""
    data = game_data(rom_path, version)
    return WildOdds(data) if data is not None and data.generation == 1 else None


def catch_frames(odds, method, map_id, species, needed=1, rod=None):
    """Frames to meet ``needed`` of ``species`` on ``map_id`` once there, from ``odds`` (a WildOdds) or
    the unpriced estimate when ``odds`` is None.

    A step search pays one battle of its method and the steps that find it per encounter. A rod pays one
    cast per try and a hooked battle for each bite, whatever bites. Each catch adds ``FRAMES_PER_CATCH``.
    """
    battle = GEN1_BATTLE_FRAMES[method]
    if method == 'fish':
        chance, bite = odds.cast(rod, map_id, species) if odds is not None else (UNPRICED_CHANCE, 1)
        search = search_expected(chance, needed=needed, per_battle=FRAMES_PER_CAST + bite * battle)
    else:
        chance = odds.encounter(method, map_id, species)[0] if odds is not None else UNPRICED_CHANCE
        search = search_expected(chance, needed=needed, per_battle=encounter_frames(odds, method, map_id))
    return search + needed * FRAMES_PER_CATCH


def encounter_frames(odds, method, map_id, rod=None):
    """Frames from one wild battle of any species on ``map_id`` to the next once there, the hunt's pace for
    the goal watch's gap test (progress_events.GoalWatch.healthy), from ``odds`` (a WildOdds) or the unpriced
    estimate when ``odds`` is None. A step search pays one battle of its method and the steps that find the
    next. A rod pays a hooked battle and the casts until the next bite. None when nothing bites there.
    """
    battle = GEN1_BATTLE_FRAMES[method]
    if method == 'fish':
        bite = odds.cast(rod, map_id, None)[1] if odds is not None else 1
        return FRAMES_PER_CAST / bite + battle if bite else None
    steps = odds.encounter(method, map_id, None)[1] if odds is not None else UNPRICED_STEPS
    return battle + (steps or UNPRICED_STEPS) * FRAMES_PER_TILE


def gen2_rows(data, rows):
    """Gen II encounter rows with every grass and surf row read from core's tables in ``data``.

    Other methods, such as rods, trees and Rock Smash, keep their rows and follow the cartridge's. Swarms
    replace a route's table for a day, and the planner never counted on them. On a clean cartridge the
    rows are the ones the game data bundle holds, in the same order.
    """
    result = []
    for table in data.encounters.values():
        if table['kind'].startswith('swarm'):
            continue
        if table['kind'].endswith('grass'):
            for time, slots in table['slots'].items():
                for (level, species), chance in zip(slots, GEN2_GRASS):
                    result.append({'map': table['map'], 'species': species, 'level': level, 'method': 'grass',
                                   'time': GEN2_TIMES[time], 'chance': chance})
        else:
            for (level, species), chance in zip(table['slots'], GEN2_WATER):
                result.append({'map': table['map'], 'species': species, 'level': level, 'method': 'surf',
                               'time': 'any', 'chance': chance})
    return result + [row for row in rows if row['method'] not in ('grass', 'surf')]


def gen2_cartridge_rows(rom_path, version, rows):
    """``rows`` with grass and surf read from the cartridge at ``rom_path``, shuffled when the run is
    randomized. A cartridge core cannot read keeps the bundle's rows."""
    data = game_data(rom_path, version)
    return rows if data is None or data.generation != 2 else gen2_rows(data, rows)
