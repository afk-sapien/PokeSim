"""Pokémon Yellow on the Red and Blue engine.

Yellow's memory is Red's layout except for one byte, so PokeSim keeps only Red addresses and
``pokecore.yellow`` translates them. ``raw_memory`` on a Yellow emulator keeps the untranslated
addresses, for the CPU stack and the Yellow-only Pikachu fields.
"""
from pokecore.yellow import (
    HRAM,
    PIKACHU_HAPPINESS,
    YELLOW_NAME,
    YELLOW_SHA1,
    YellowEmulator,
    YellowMemory,
    address,
    is_yellow,
)
from pokecore.yellow import open_emulator as _core_open_emulator

__all__ = [
    'HRAM', 'PIKACHU_HAPPINESS', 'YELLOW_NAME', 'YELLOW_SHA1', 'YellowEmulator', 'YellowMemory',
    'address', 'is_yellow', 'open_emulator',
]


def open_emulator(rom, default=None, yellow=None, *, snapshot=False, **kwargs):
    """``yellow`` names the variant of a patched ROM, whose checksum no longer identifies it.

    ``snapshot`` serves memory reads between steps from a per-step copy (pokecore.memory_snapshot).
    """
    if yellow is None:
        return _core_open_emulator(rom, default, snapshot=snapshot, **kwargs)
    if yellow:
        if snapshot:
            from pokecore.yellow import snapshot_yellow_emulator
            return snapshot_yellow_emulator()(rom, **kwargs)
        return YellowEmulator(rom, **kwargs)
    if default is None:
        from pokecore.emulator import Emulator as default
    if snapshot:
        from pokecore.memory_snapshot import snapshot_emulator
        default = snapshot_emulator(default)
    return default(rom, **kwargs)
