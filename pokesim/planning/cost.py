"""What a goal is expected to cost.

The encounter odds come from the adventure's own cartridge, with a randomized run's overrides applied,
never from a committed table.
"""
import logging
from pathlib import Path

log = logging.getLogger(__name__)

# Expected costs in decisions. A battle includes the walking that finds it.
DECISIONS_PER_BATTLE = 75
DECISIONS_PER_MAP = 150
# Frames for one walking step, one Gen II wild battle, and one cast of a rod with the wait for a bite.
FRAMES_PER_TILE = 16
FRAMES_PER_BATTLE = 1500
FRAMES_PER_CAST = 240
# One Gen I wild battle, by how it was met. Surf was not measured and takes the grass figure.
GEN1_BATTLE_FRAMES = {'grass': 748, 'surf': 748, 'fish': 1921, 'safari': 632}
# Frames from one wild battle of a Gen II hunt to the next, for progress_events.GoalWatch.healthy. The figures
# lean slow: a pace set too fast stands down a hunt at work. Only the good rod and Surf were measured.
# A bad Headbutt tree gives a battle on one Headbutt in ten (treemons.asm), at about 600 frames each.
GEN2_ROD_PACE = 3100
GEN2_SURF_PACE = 1700
GEN2_PACE = {'grass': FRAMES_PER_BATTLE, 'surf': GEN2_SURF_PACE, 'rock smash': FRAMES_PER_BATTLE,
             'old rod': GEN2_ROD_PACE, 'good rod': GEN2_ROD_PACE, 'super rod': GEN2_ROD_PACE,
             'headbutt': 10 * 600 + FRAMES_PER_BATTLE}
# What each catch costs on top of meeting the Pokémon: the throws, the box and the heal and restock trips.
FRAMES_PER_CATCH = 30000
# Gen I picks one of ten wild slots with these chances out of 256, in grass and in water alike.
GEN1_SLOTS = (51, 51, 39, 25, 25, 25, 13, 13, 11, 3)
# Percent chances. Gen II grass has seven slots for each time of day and water has three.
GEN2_GRASS = (30, 30, 20, 10, 5, 4, 1)
GEN2_WATER = (60, 30, 10)
GEN2_TIMES = {'morn': 'morning', 'day': 'day', 'nite': 'night'}
# With no readable cartridge tables, the percent of encounters that meet the target and the steps between them.
UNPRICED_CHANCE = 10
UNPRICED_STEPS = 10


def search_expected(chance, maps=0, odds=1.0, needed=1.0, per_map=DECISIONS_PER_MAP, per_battle=DECISIONS_PER_BATTLE):
    """The cost, in the unit of ``per_map`` and ``per_battle``, to meet ``needed`` Pokémon found in ``chance``
    percent of battles, of which the share ``odds`` hold what the search is for."""
    battles = needed / (min(100, max(1, chance)) / 100 * odds)
    return maps * per_map + battles * per_battle


def slot_chance(slots, species, chances):
    """The percent of encounters that meet ``species``, from (level, species) slots."""
    total = sum(chances)
    return 100 * sum(chance for (_, name), chance in zip(slots, chances) if name == species) / total


_WARNED = set()


def game_data(rom_path, version):
    """Core's tables for the cartridge, with a randomized run's overrides applied.

    None when the file is missing, is another version, or is no Pokémon game core recognises, such as the
    demo ROM. A recognised game whose tables fail to read raises, since its plan would be wrong.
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
        if str(rom_path) not in _WARNED:
            _WARNED.add(str(rom_path))
            log.warning('%s is not a Pokémon game core recognises (header title %r: %s), so catch costs are unpriced',
                        rom_path, error.title, error)
        return None


class WildOdds:
    """Gen I encounter odds from core's tables."""

    def __init__(self, data):
        self.data = data

    def encounter(self, method, map_id, species):
        """(percent of encounters that meet ``species``, steps between encounters), or (0, None) with no table.
        ``method`` is 'grass', 'safari' or 'surf'."""
        table = self.data.encounters.get(f'{"water" if method == "surf" else "grass"}:{map_id}')
        if not table or not table.get('rate'):
            return 0, None
        return slot_chance(table['slots'], species, GEN1_SLOTS), 256 / table['rate']

    def battle_experience(self, map_id):
        """The experience one wild battle in the grass pays a lone winner, at the table's top level.
        Gen I pays base experience times level over 7."""
        table = self.data.encounters.get(f'grass:{map_id}')
        if not table or not table.get('rate'):
            return None
        top = max(level for level, _ in table['slots'])
        base = sum(chance * self.data.species[species]['base_exp']
                   for (_, species), chance in zip(table['slots'], GEN1_SLOTS)) / sum(GEN1_SLOTS)
        return base * top / 7

    def cast(self, rod, map_id, species):
        """(percent of casts that hook ``species``, share of casts from 0 to 1 that hook anything)."""
        found = self.data.fishing_slots(rod.lower(), map_id)
        if not found:
            return 0, 0
        share = sum(slot['probability'] for slot in found['slots'] if slot['species'] == species)
        return 100 * found['bite'] * share, found['bite']


def wild_odds(rom_path, version):
    data = game_data(rom_path, version)
    return WildOdds(data) if data is not None and data.generation == 1 else None


def catch_frames(odds, method, map_id, species, needed=1, rod=None):
    """Frames to catch ``needed`` of ``species`` once on ``map_id``. ``odds`` is a WildOdds, or None for the
    unpriced estimate. A rod pays one cast per try and a battle for each bite, whatever bites."""
    battle = GEN1_BATTLE_FRAMES[method]
    if method == 'fish':
        chance, bite = odds.cast(rod, map_id, species) if odds is not None else (UNPRICED_CHANCE, 1)
        search = search_expected(chance, needed=needed, per_battle=FRAMES_PER_CAST + bite * battle)
    else:
        chance = odds.encounter(method, map_id, species)[0] if odds is not None else UNPRICED_CHANCE
        search = search_expected(chance, needed=needed, per_battle=encounter_frames(odds, method, map_id))
    return search + needed * FRAMES_PER_CATCH


def encounter_frames(odds, method, map_id, rod=None):
    """Frames from one wild battle of any species to the next, or None when nothing bites there."""
    battle = GEN1_BATTLE_FRAMES[method]
    if method == 'fish':
        bite = odds.cast(rod, map_id, None)[1] if odds is not None else 1
        return FRAMES_PER_CAST / bite + battle if bite else None
    steps = odds.encounter(method, map_id, None)[1] if odds is not None else UNPRICED_STEPS
    return battle + (steps or UNPRICED_STEPS) * FRAMES_PER_TILE


def _row(mid, species, level, method, time, chance):
    return {'map': mid, 'species': species, 'level': level, 'method': method, 'time': time, 'chance': chance}


def _table_rows(table):
    if table['kind'].endswith('grass'):
        return [_row(table['map'], species, level, 'grass', GEN2_TIMES[time], chance)
                for time, slots in table['slots'].items() for (level, species), chance in zip(slots, GEN2_GRASS)]
    return [_row(table['map'], species, level, 'surf', 'any', chance)
            for (level, species), chance in zip(table['slots'], GEN2_WATER)]


def gen2_rows(data, rows):
    """``rows`` with every grass and surf row read from ``data``, but for the swarms (gen2_swarms)."""
    return [row for table in data.encounters.values() if not table['kind'].startswith('swarm') for row in _table_rows(table)
            ] + [row for row in rows if row['method'] not in ('grass', 'surf')]


def gen2_swarms(data):
    """The encounter rows of each swarm, by the map it is on or the fish the rods find (pokecore.gen2.state.read_swarms).
    They replace the rows of the same map and method."""
    from pokecore.romdata import RODS, SWARMS
    found = {}
    for table in data.encounters.values():
        if table['kind'].startswith('swarm'):
            found.setdefault(table['map'], []).extend(_table_rows(table))
    for fish, (group, _) in SWARMS.items():
        for mid, rod in ((mid, rod) for mid, own in data.fish_groups.items() if own == group for rod in RODS):
            casts = [data.fishing_slots(rod, mid, time=time, swarm=fish) for time in GEN2_TIMES]
            for slots in zip(*(cast['slots'] for cast in casts if cast)):
                times = ['any'] if all(slot == slots[0] for slot in slots) else GEN2_TIMES.values()
                found.setdefault(fish, []).extend(
                    _row(mid, slot['species'], slot['level'], rod.replace('_', ' '), time, round(100 * slot['probability']))
                    for time, slot in zip(times, slots))
    return found


def gen2_cartridge_rows(rom_path, version, rows):
    data = game_data(rom_path, version)
    return rows if data is None or data.generation != 2 else gen2_rows(data, rows)
