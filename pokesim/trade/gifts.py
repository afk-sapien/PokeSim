"""The boxed Pokémon a custom PokeSim gift adds to a Red, Blue or Yellow PC."""
import hashlib

from . import boxes
from ..strategy_data import MOVES, SPECIES

EVENT_KEY = 'pokesim-mew-v1'
MEW = 21


def gift_slot(seed, species=MEW, *, random_name=False):
    """Build a level-five Pokémon with ordinary DVs, no training, and event provenance."""
    digest = hashlib.sha256(seed.encode()).digest()
    attack, defense = digest[0] >> 4, digest[0] & 15
    speed, special = digest[1] >> 4, digest[1] & 15
    hp_dv = ((attack & 1) << 3) | ((defense & 1) << 2) | ((speed & 1) << 1) | (special & 1)
    base = SPECIES[species]
    level = 5
    struct = bytearray(boxes.BOX_STRUCT)
    struct[0] = species
    hp = ((base['stats'][0] + hp_dv) * 2 * level) // 100 + level + 10
    struct[1:3] = hp.to_bytes(2, 'big')
    struct[3] = level
    struct[5:7] = bytes(base['types'])
    struct[7] = base['catch_rate']
    moves = list(dict.fromkeys(base['initial_moves'] + [move for at, move in base['learnset'] if at <= level]))[-4:]
    struct[8:8 + len(moves)] = bytes(moves)
    struct[12:14] = digest[2:4]
    experience = {'MEDIUM_SLOW': 6 * level ** 3 // 5 - 15 * level ** 2 + 100 * level - 140,
                  'MEDIUM_FAST': level ** 3, 'SLOW': 5 * level ** 3 // 4,
                  'FAST': 4 * level ** 3 // 5}[base['growth']]
    struct[14:17] = experience.to_bytes(3, 'big')
    struct[27:29] = digest[:2]
    struct[29:29 + len(moves)] = bytes(MOVES[move]['pp'] for move in moves)
    nickname = base['name']
    from ..nicknames import configured_pool, special_name
    # With nicknames off or an empty pool, the reward keeps its species name.
    pool = configured_pool() if random_name else ()
    if pool:
        # Keep naming independent of the draw and stable across delivery retries.
        name_hash = hashlib.sha256(f'nickname:{seed}'.encode()).digest()
        nickname = pool[int.from_bytes(name_hash, 'big') % len(pool)]
        nickname = special_name(digest[:2], nickname) or nickname
    return boxes.Slot(0, 0, bytes(struct), boxes.encode_text(nickname), boxes.encode_text('POKESIM'))
