from . import gen1 as core_gen1
from .regions import region
from .gen1 import (
    W_TILEMAP,
    W_ENEMY_MON,
    W_ENEMY_LEVEL,
    W_IS_IN_BATTLE,
    W_CUR_OPPONENT,
    W_BATTLE_TYPE,
    W_PLAYER_NAME,
    W_DEX_OWNED,
    W_DEX_SEEN,
    W_MONEY,
    W_RIVAL_NAME,
    W_BADGES,
    W_CUR_MAP,
    W_Y,
    W_X,
    W_CURRENT_BOX,
    W_BOX_COUNT,
    W_NUM_BAG_ITEMS,
    BOX_CAPACITY,
    BOX_MONS_OFFSET,
    W_TOGGLE_OBJECT_FLAGS,
    W_EVENT_FLAGS,
    W_STATUS_FLAGS1,
    W_PLAYTIME_H,
    TILE_BOX_TL,
    decode_text,
    bcd,
    flag_bits
)


def wild_shiny(mem):
    """Whether an uncaught wild Pokémon is shiny by its own DVs, even after Transform."""
    # wCapturedMonSpecies is set before the capture dialogue. wBattleResult becomes 2 when
    # that flag is cleared for battle exit.
    if mem[0xd057] != 1 or mem[0xd11c] or mem[0xcf0b] == 2:
        return False
    # wTransformedEnemyMonOriginalDVs while wEnemyBattleStatus3 has TRANSFORMED.
    address = 0xcceb if mem[0xd069] & 8 else 0xcff1
    return mem[address] & 0x2f == 0x2a and mem[address + 1] == 0xaa


def _boxed_pokemon(raw):
    """(species, level) of each Pokémon in the active box."""
    return tuple((raw[start], raw[start + 3])
                 for start in range(BOX_MONS_OFFSET, BOX_MONS_OFFSET + min(raw[0], BOX_CAPACITY) * 33, 33))


def _dex(raw):
    # The game never registers a species without marking it seen. Oak's lab leaves other values
    # here for a couple of seconds, which would read as owning four starters.
    seen = frozenset(flag_bits(raw[:19]))
    return seen, frozenset(flag_bits(raw[19:])) & seen


def read_fields(memory, move_data=None, *, party=True):
    """Return snapshot fields from memory that supports memory[addr] and memory[a:b].

    Call it on the emulator's own thread between steps.
    """
    mem = memory

    def kept(name, start, size, decode=bytes):
        raw = bytes(mem[start:start + size])
        return region(f'gen1 {name}', raw, None, lambda: decode(raw))

    in_battle = mem[W_IS_IN_BATTLE]
    dex_raw = bytes(mem[W_DEX_SEEN:W_DEX_SEEN + 19]) + bytes(mem[W_DEX_OWNED:W_DEX_OWNED + 19])
    seen_dex, owned_dex = region('gen1 dex', dex_raw, None, lambda: _dex(dex_raw))
    fields = dict(
        enemy_shiny=wild_shiny(mem),
        map=mem[W_CUR_MAP], x=mem[W_X], y=mem[W_Y],
        badges=mem[W_BADGES],
        saffron_open=bool(mem[W_STATUS_FLAGS1] & 64),
        owned=owned_dex,
        seen=seen_dex,
        money=bcd(bytes(mem[W_MONEY:W_MONEY + 3])),
        items=kept('bag', W_NUM_BAG_ITEMS, 41, lambda raw: core_gen1.bag_items(raw, 20)),
        in_battle=in_battle,
        battle_type=mem[W_BATTLE_TYPE],
        enemy_species=mem[W_ENEMY_MON] if in_battle else 0,
        enemy_level=mem[W_ENEMY_LEVEL] if in_battle else 0,
        opponent=mem[W_CUR_OPPONENT],
        player_name=kept('player name', W_PLAYER_NAME, 11, decode_text),
        rival_name=kept('rival name', W_RIVAL_NAME, 11, decode_text),
        playtime=(mem[W_PLAYTIME_H], mem[W_PLAYTIME_H + 2], mem[W_PLAYTIME_H + 3]),
        textbox=mem[W_TILEMAP + 12 * 20] == TILE_BOX_TL,
        start_menu=mem[W_TILEMAP + 10] == TILE_BOX_TL and not in_battle,
        boxed_pokemon=kept('active box', W_BOX_COUNT, BOX_MONS_OFFSET + BOX_CAPACITY * 33, _boxed_pokemon),
        active_box=mem[W_CURRENT_BOX] & 0x7F,
        hall_of_fame_count=mem[0xD5A2],
        coins=bcd(bytes(mem[0xD5A4:0xD5A6])),
        hidden_objects=kept('hidden objects', W_TOGGLE_OBJECT_FLAGS, 32),
        event_flags=kept('event flags', W_EVENT_FLAGS, 0x140),
    )
    if party:
        fields['party'] = core_gen1.read_party(mem, move_data=move_data)
    return fields
