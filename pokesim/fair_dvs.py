"""Fair wild DVs for Red, Blue and Yellow, an optional adventure setting that is off by default.

The cartridge draws wild DVs from two back-to-back Random calls right after the encounter
check passes. That check only passes in a narrow range, so the two bytes are correlated and a
wild grass, cave or water encounter can never be shiny or perfect. With the setting on, the
shiny tracker's hook at LoadEnemyMonData.storeDVs replaces both stored bytes before CalcStats
reads them.

The bytes are an HMAC of the whole WRAM at that moment, keyed by a per-adventure secret kept
outside checkpoints, as League rewards keep their seed. Every distinct encounter gets uniform
random DVs, and the same saved moment always gives the same Pokémon, as it does on the cartridge.
"""
import hashlib
import hmac
import secrets

from pokecore.gen1 import (W_BATTLE_TYPE, W_ENEMY_BATTLE_STATUS3, W_ENEMY_DVS, W_IS_IN_BATTLE,
                           W_LINK_STATE, WRAM_END, WRAM_START)

from . import config
from .state import kv

KEY = 'fair-wild-dvs-v1'
# Red addresses. A Yellow emulator translates them through its memory view.
WILD, OLD_MAN, TRANSFORMED = 1, 1, 8


def enabled():
    return getattr(config, 'FAIR_WILD_DVS', False) is True


def secret(store):
    """Return this adventure's key, creating it once."""
    with store.transaction() as db:
        value = kv.get(db, KEY, {})
        if not value.get('seed'):
            value['seed'] = secrets.token_hex(32)
            kv.put(db, KEY, value)
    return bytes.fromhex(value['seed'])


def verified(rom_sha1):
    """Refuse fair wild DVs in a run with no adventure store, such as a headless batch, on a cartridge
    whose storeDVs is not verified. The run's shiny tracker rerolls with its key (adapter.Gen1Adapter),
    and a live adventure's key, the hex seed under ``KEY`` in its store, replays its encounters exactly."""
    from .catches import TRACKED
    if rom_sha1 not in TRACKED:
        raise ValueError('Fair wild DVs is only for verified Red, Blue and Yellow cartridges')


def wild(mem):
    """Whether storeDVs was reached on the random wild path.

    Trainer Pokémon have fixed DVs, Transform restores the original DVs through the same
    instruction, cable battles load the partner's party, and the old man's Weedle is a tutorial.
    """
    return (mem[W_IS_IN_BATTLE] == WILD and mem[W_BATTLE_TYPE] != OLD_MAN
            and not mem[W_ENEMY_BATTLE_STATUS3] & TRANSFORMED and not mem[W_LINK_STATE])


def reroll(mem, key):
    """Replace the wild DVs just stored. Returns the new bytes, or None when left alone."""
    if not wild(mem):
        return None
    dvs = hmac.new(key, bytes(mem[WRAM_START:WRAM_END]), hashlib.sha256).digest()[:2]
    mem[W_ENEMY_DVS] = dvs[0]
    mem[W_ENEMY_DVS + 1] = dvs[1]
    return dvs
