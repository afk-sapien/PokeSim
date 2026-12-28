"""The 151 front portraits, decoded from the owner's own ROM. No artwork is shipped or downloaded."""
from __future__ import annotations

from pokecore.sprites import MEW_DEX, MEW_INTERNAL, front_sprite, png, sprite_bank

__all__ = ['MEW_DEX', 'MEW_INTERNAL', 'extract', 'front_sprite', 'png', 'sprite_bank']


def extract(rom: bytes, species: dict) -> dict[int, bytes]:
    """Dex number -> PNG bytes."""
    from .yellow import is_yellow
    yellow = is_yellow(rom)
    by_dex = {entry['dex']: internal for internal, entry in species.items() if entry.get('dex')}
    out = {}
    for dex in range(1, 152):
        internal = by_dex.get(dex)
        if internal is None:
            continue
        pixels, _, _ = front_sprite(rom, dex, internal, yellow)
        out[dex] = png(pixels)
    return out
