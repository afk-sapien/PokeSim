"""Verified cartridges and generation-specific settings."""
import logging
import os
from pathlib import Path

from pokecore.cartridges import (SLOT_GENERATIONS, by_version as by_version, identify as identify,
                                 unpack as unpack, validate_starter as validate_starter)

log = logging.getLogger(__name__)

# Where a replay tool looks for cartridges when it is given none. This module must read no game tables,
# so a tool can list them before use_adventure installs a patched cartridge's settings.
ROM_VARIABLES = ('ROM_PATH', 'BLUE_ROM_PATH', 'YELLOW_ROM_PATH')
CARTRIDGE_DIRECTORY = 'GEN2_CARTRIDGE_DIR'


def rom_candidates(environ=None):
    environ = os.environ if environ is None else environ
    paths = [Path(environ[name]) for name in ROM_VARIABLES if environ.get(name)]
    if environ.get(CARTRIDGE_DIRECTORY):
        folder = Path(environ[CARTRIDGE_DIRECTORY])
        paths += sorted(path for path in folder.glob('*') if path.suffix.lower() in ('.gb', '.gbc'))
    return paths


# Records without rom_sha256 already warned about.
_UNVERIFIED = set()


def check_bytes(metadata, booted):
    """Refuse a record played on other cartridge bytes than ``booted``, the sha256 of the bytes this run booted.

    A patched adventure patches its clean ROM in memory, so the clean ROM's SHA-1 cannot tell the two apart.
    Older records have no ``rom_sha256``. They load with one warning."""
    recorded = metadata.get('rom_sha256')
    if not recorded:
        key = (metadata.get('rom_sha1'), metadata.get('sha256'), metadata.get('frame'))
        if key not in _UNVERIFIED:
            _UNVERIFIED.add(key)
            log.info('a checkpoint at frame %s has no rom_sha256, so the cartridge bytes it was played on are '
                     'unverified', metadata.get('frame'))
        return
    if recorded != booted:
        raise ValueError(f'This checkpoint was played on cartridge bytes with sha256 {recorded}, and this run '
                         f'booted bytes with sha256 {booted}. A patched adventure plays only on its patched '
                         'cartridge: give a replay tool the adventure\'s settings with --adventure and its '
                         'adventure.json or fixture.json')


def validate_generation_settings(settings, version):
    if settings.get('fair_wild_dvs') and SLOT_GENERATIONS.get(version) != 1:
        raise ValueError('Fair wild DVs is only for Red, Blue and Yellow')
    if settings.get('policy', 'strategic') != 'strategic' and SLOT_GENERATIONS.get(version) != 1:
        raise ValueError('Gold, Silver and Crystal play with the strategic policy only')
    if settings.get('randomizer'):
        from .randomized import validate
        validate(settings['randomizer'], version)
