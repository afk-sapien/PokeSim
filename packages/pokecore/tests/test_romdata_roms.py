"""ROM-read game data on real cartridges.

Collected only when POKESIM_CORE_ROMS (red.gb, blue.gb, yellow.gb) or POKESIM_CORE_GEN2_ROMS
(gold.gbc, silver.gbc, crystal.gbc) names a folder of ROMs. The digests cover every table
``romdata.load`` reads. Each table was checked entry by entry against the pret disassemblies
(trainer parties, wild encounters, evolutions, learnsets, base stats, TM and HM lists), and
the rod tables were checked against pret's map lists and fish data.
"""
import hashlib
import os
from pathlib import Path
import random

import pytest

from pokecore import randomizer, romdata
from pokecore.cartridges import read_header
from pokecore.rom import rom_offset

DIGESTS = {
    'red': '62e5344633c2de37c481106caaa715f6deb854f3d2905febaf48daa35bccfe7b',
    'blue': '272c7cba18a414d5df4d2fea2a702b9d362d36157405348c50830ba680de8999',
    'yellow': 'f393b7fe9c65e518cc9da22a1a6302a4535cb9f7ef77c756de662fbcb6f2ba1b',
    'gold': '87eaa1fe75ddc9dd9102f8a22ffc03894de50c4e96461db909a6ede5b46124ee',
    'silver': 'dac555b0992bf8ed4375e0ab439e19bd2429a56a2f3806b8355f8f3dbc974f6e',
    'crystal': '64256aa6c301ed10300b7811899229f92679050c7f22efab294049eaa4f6a66a',
}
# rod tables, maps with a fish group
FISHING = {'red': (35, 0), 'blue': (35, 0), 'yellow': (33, 0), 'gold': (39, 366), 'silver': (39, 366),
           'crystal': (39, 383)}
PALLET_TOWN = 0
OLIVINE_POKECENTER_1F = 1 * 256 + 1
# species, encounter tables, trainers, starters
COUNTS = {
    'red': (151, 58, 391, [176, 177, 153]),
    'blue': (151, 58, 391, [176, 177, 153]),
    'yellow': (151, 63, 396, [84]),
    'gold': (251, 158, 495, [152, 155, 158]),
    'silver': (251, 158, 495, [152, 155, 158]),
    'crystal': (251, 155, 541, [152, 155, 158]),
}
FILES = {'red': 'red.gb', 'blue': 'blue.gb', 'yellow': 'yellow.gb', 'gold': 'gold.gbc', 'silver': 'silver.gbc',
         'crystal': 'crystal.gbc'}


def _rom(version):
    variable = 'POKESIM_CORE_ROMS' if version in ('red', 'blue', 'yellow') else 'POKESIM_CORE_GEN2_ROMS'
    directory = os.environ.get(variable)
    if not directory:
        pytest.skip(f'set {variable} to a folder of cartridges to run')
    path = Path(directory) / FILES[version]
    if not path.exists():
        pytest.skip(f'{FILES[version]} is not in {variable}')
    return path.read_bytes()


@pytest.mark.parametrize('version', sorted(DIGESTS))
def test_tables_match_the_checked_reading(version):
    rom = _rom(version)
    data = romdata.load(rom)
    assert data.version == version
    assert hashlib.sha256(data.canonical()).hexdigest() == DIGESTS[version]
    assert (len(data.species), len(data.encounters), len(data.trainers), data.starters) == COUNTS[version]
    assert (len(data.fishing), len(data.fish_groups)) == FISHING[version]


@pytest.mark.parametrize('version', ('gold', 'silver', 'crystal'))
def test_the_list_after_the_often_fleeing_species_is_the_roaming_beasts(version):
    """The game tests three lists in a row. The one of species that always flee holds only the beasts that
    roam, so Crystal's leaves out Suicune."""
    rom = _rom(version)
    data = romdata.load(rom)
    assert len(data.often_flees) == 8 and set(data.often_flees) <= set(data.species)
    start = data.layout.often_flees + len(data.often_flees) + 1
    always = list(rom[start:rom.index(0xFF, start)])
    assert sorted(data.species[species]['name'] for species in always) == (
        ['ENTEI', 'RAIKOU'] if version == 'crystal' else ['ENTEI', 'RAIKOU', 'SUICUNE'])


def _hooks(data, rod, map_id):
    found = data.fishing_slots(rod, map_id)
    return found['bite'], [(data.species[slot['species']]['name'], slot['level'], round(slot['probability'] * 256))
                           for slot in found['slots']]


@pytest.mark.parametrize('version', sorted(DIGESTS))
def test_fishing_matches_pret(version):
    data = romdata.load(_rom(version))
    if data.generation == 1:
        assert _hooks(data, 'old_rod', PALLET_TOWN) == (1.0, [('MAGIKARP', 5, 256)])
        assert _hooks(data, 'good_rod', PALLET_TOWN) == (1 / 3, [('GOLDEEN', 10, 128), ('POLIWAG', 10, 128)])
        expected = ((0.5, [('STARYU', 10, 102), ('TENTACOOL', 10, 76), ('STARYU', 5, 51), ('TENTACOOL', 20, 27)])
                    if version == 'yellow' else (1 / 3, [('TENTACOOL', 15, 128), ('POLIWAG', 15, 128)]))
        assert _hooks(data, 'super_rod', PALLET_TOWN) == expected
        return
    # FISHGROUP_SHORE
    assert data.fish_groups[OLIVINE_POKECENTER_1F] == 1
    assert _hooks(data, 'old_rod', OLIVINE_POKECENTER_1F) == (
        0.5, [('MAGIKARP', 10, 180), ('MAGIKARP', 10, 38), ('KRABBY', 10, 38)])
    assert _hooks(data, 'super_rod', OLIVINE_POKECENTER_1F) == (
        0.5, [('KRABBY', 40, 103), ('CORSOLA', 40, 76), ('KRABBY', 40, 52), ('KINGLER', 40, 25)])


@pytest.mark.parametrize('version', sorted(DIGESTS))
def test_no_overrides_and_explicit_version_are_byte_identical(version):
    rom = _rom(version)
    data = romdata.load(rom)
    assert data.with_overrides({}).canonical() == data.canonical()
    assert romdata.load(rom, version=version).canonical() == data.canonical()


@pytest.mark.parametrize('version', sorted(DIGESTS))
def test_every_starter_site_agrees(version):
    rom = _rom(version)
    data = romdata.load(rom)
    for species, sites in zip(data.starters, data.starter_sites()):
        assert {rom[site] for site in sites} == {species}


@pytest.mark.parametrize('version', sorted(DIGESTS))
def test_a_modified_cartridge_reads_with_an_explicit_version(version):
    rom = bytearray(_rom(version))
    data = romdata.load(rom)
    first = data.starter_sites()[0][0]
    replacement = next(species for species in data.species if species != data.starters[0])
    rom[first] = replacement
    with pytest.raises(ValueError, match='Unknown ROM'):
        romdata.load(rom)
    modified = romdata.load(rom, version=version)
    assert modified.starters[0] == replacement
    assert modified.with_overrides({'starters': data.starters}).canonical() == data.canonical()


@pytest.mark.parametrize('version', sorted(DIGESTS))
def test_patch_without_overrides_is_byte_identical(version):
    rom = _rom(version)
    assert romdata.patch_rom(rom) == rom


@pytest.mark.parametrize('version', sorted(DIGESTS))
def test_patched_cartridge_reads_back_as_the_effective_data(version):
    rom = _rom(version)
    data = romdata.load(rom)
    species = sorted(data.species)
    shuffled = species[:]
    random.Random(version).shuffle(shuffled)
    first = next(key for key, trainer in data.trainers.items() if len(trainer['party']) > 1)
    party = [dict(mon, species=shuffled[0]) for mon in data.trainers[first]['party']]
    overrides = {'species_map': dict(zip(species, shuffled)), 'starters': shuffled[-len(data.starters):],
                 'trainers': {first: {'party': party}}}
    patched = romdata.patch_rom(rom, overrides)
    header = read_header(patched)
    assert header.header_checksum_ok and header.global_checksum_ok
    assert romdata.load(patched, version=version).canonical() == romdata.effective_data(rom, overrides).canonical()
    assert romdata.patch_rom(patched, version=version) == patched


# Route 22's rival battle picks the rival's party with pret's Route22GetRivalTrainerNoByStarterScript,
# which scans a (starter, trainer number) table for wRivalStarter with no end check. Its two tables
# and the trainer numbers they hold for the three starters.
ROUTE_22_SCAN = rom_offset(0x14, 0x4ED6)
ROUTE_22_TABLES = {rom_offset(0x14, 0x4FAF): (4, 5, 6), rom_offset(0x14, 0x50D9): (10, 11, 12)}


def _route_22_trainer(rom, table, rival_starter):
    """The trainer number Route 22's scan picks for ``rival_starter``, or None if the scan leaves the table."""
    for entry in range(0, 6, 2):
        if rom[table + entry] == rival_starter:
            return rom[table + entry + 1]
    return None


@pytest.mark.parametrize('version', ['blue', 'red'])
def test_route_22_finds_every_randomized_starter(version):
    rom = _rom(version)
    # ld a, [wRivalStarter] / ld b, a / ld a, [hli] / cp b / jr z / inc hl
    assert rom[ROUTE_22_SCAN:ROUTE_22_SCAN + 9] == bytes.fromhex('FA15D7472AB8280323')
    data = romdata.load(rom)
    clean = {table: [_route_22_trainer(rom, table, species) for species in data.starters] for table in ROUTE_22_TABLES}
    starters = random.Random(version).sample([species for species in sorted(data.species)
                                              if species not in data.starters], len(data.starters))
    patched = romdata.patch_rom(rom, {'starters': starters})
    for table, trainers in clean.items():
        assert sorted(trainers) == list(ROUTE_22_TABLES[table])
        assert [_route_22_trainer(patched, table, species) for species in starters] == trainers


@pytest.mark.parametrize('version', sorted(DIGESTS))
def test_every_hm_gate_names_real_tables(version):
    data = romdata.load(_rom(version))
    gates = randomizer.hm_gates(version)
    assert gates and not randomizer.missing_hm_learners(data)
    missing = {key for _, keys in gates for key in keys if key not in data.encounters}
    # Only Yellow has the Gen I water tables outside Routes 19 to 21.
    expected = {'water:17', 'water:23', 'water:24', 'water:161', 'water:162'} if version in ('red', 'blue') else set()
    assert missing == expected


@pytest.mark.parametrize('version', sorted(DIGESTS))
def test_randomized_cartridge_patches_and_reads_back(version):
    rom = _rom(version)
    data = romdata.load(rom)
    overrides = randomizer.randomize(data, 2024, randomizer.Options(trainers=True))
    assert overrides == randomizer.randomize(data, 2024, randomizer.Options(trainers=True))
    effective = data.with_overrides(overrides)
    assert not randomizer.missing_hm_learners(effective)
    patched = romdata.patch_rom(rom, overrides)
    assert romdata.load(patched, version=version).canonical() == effective.canonical()


@pytest.mark.parametrize('version', sorted(DIGESTS))
def test_shuffled_trainer_moves_are_learnable(version):
    data = romdata.load(_rom(version))
    for seed in (12345, 2024):
        effective = data.with_overrides(randomizer.randomize(data, seed, randomizer.Options(trainers=True)))
        parties = [mon for trainer in effective.trainers.values() for mon in trainer['party']]
        with_moves = [mon for mon in parties if 'moves' in mon]
        assert bool(with_moves) == (data.generation == 2)
        for mon in with_moves:
            known = {move for level, move in data.learnsets[mon['species']] if level <= mon['level']}
            assert len(mon['moves']) == 4 and set(mon['moves']) - {0} <= known, (version, seed, mon)
