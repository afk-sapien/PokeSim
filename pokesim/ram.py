"""Pokemon Red WRAM addresses and a typed snapshot reader.

Addresses are from the pret/pokered disassembly (wram.asm), cross-checked
against the community RAM map and verified in-emulator (see tests/).
"""
from __future__ import annotations

import logging

from pokecore.gen1 import (
    W_TILEMAP as W_TILEMAP,
    W_ENEMY_SPECIES2 as W_ENEMY_SPECIES2,
    W_ENEMY_MON as W_ENEMY_MON,
    W_ENEMY_LEVEL as W_ENEMY_LEVEL,
    W_TRAINER_CLASS as W_TRAINER_CLASS,
    W_IS_IN_BATTLE as W_IS_IN_BATTLE,
    W_CUR_OPPONENT as W_CUR_OPPONENT,
    W_BATTLE_TYPE as W_BATTLE_TYPE,
    W_PLAYER_NAME as W_PLAYER_NAME,
    W_PLAYER_ID as W_PLAYER_ID,
    W_PARTY_COUNT as W_PARTY_COUNT,
    W_PARTY_SPECIES as W_PARTY_SPECIES,
    W_PARTY_MONS as W_PARTY_MONS,
    W_PARTY_NICKS as W_PARTY_NICKS,
    W_DEX_OWNED as W_DEX_OWNED,
    W_DEX_SEEN as W_DEX_SEEN,
    W_NUM_BAG_ITEMS as W_NUM_BAG_ITEMS,
    W_BAG_ITEMS as W_BAG_ITEMS,
    W_MONEY as W_MONEY,
    W_RIVAL_NAME as W_RIVAL_NAME,
    W_BADGES as W_BADGES,
    W_CUR_MAP as W_CUR_MAP,
    W_Y as W_Y,
    W_X as W_X,
    W_CURRENT_BOX as W_CURRENT_BOX,
    W_BOX_COUNT as W_BOX_COUNT,
    BOX_CAPACITY as BOX_CAPACITY,
    BOX_COUNT as BOX_COUNT,
    BOX_DATA_SIZE as BOX_DATA_SIZE,
    S_BOXES as S_BOXES,
    W_TOGGLE_OBJECT_FLAGS as W_TOGGLE_OBJECT_FLAGS,
    W_EVENT_FLAGS as W_EVENT_FLAGS,
    W_STATUS_FLAGS1 as W_STATUS_FLAGS1,
    W_PLAYTIME_H as W_PLAYTIME_H,
    PARTY_STRUCT as PARTY_STRUCT,
    TILE_BOX_TL as TILE_BOX_TL,
    decode_text as decode_text,
    bcd as bcd,
    flag_bits as flag_bits,
    individual_data as individual_data,
)

from .display_names import place_name
from .game_data import load
from dataclasses import dataclass, fields, replace
from functools import cache
from pokecore.formulas import day_care_fee, level_at
from pokecore.storage import (box_banks, decode_box, read_box_counts as read_box_counts, read_box_records,
                              read_daycare, work_ram)
from pokecore.gen1 import (BIT_TRANSFORMED, W_DAY_CARE_IN_USE, W_DAY_CARE_MON, W_ENEMY_BATTLE_STATUS3,
                           W_MAP_PAL_OFFSET, W_TOWN_VISITED, read_party)
from pokecore.identity import GEN1_DEX
from pokecore.regions import region
from pokecore import repairs

# Yellow's opening scene, where Oak catches Pikachu before the player has a party.
BATTLE_TYPE_PIKACHU = 4
W_ENEMY_STATUS3, TRANSFORMED = W_ENEMY_BATTLE_STATUS3, 1 << BIT_TRANSFORMED

TABLES = load("tables.json")
MAP_NAMES = {int(k): place_name(v) for k, v in TABLES["maps"].items()}   # display spelling
SPECIES_NAMES = {int(k): v for k, v in TABLES["species"].items()}
DEX_NAMES = {int(k): v for k, v in TABLES["dex"].items()}
ITEM_NAMES = {int(k): v for k, v in TABLES["items"].items()}
TRAINER_NAMES = {int(k): v for k, v in TABLES["trainers"].items()}
MOVES = {int(k): v for k, v in TABLES.get("moves", {}).items()}   # id -> {name, power, type, effect}
BADGES = TABLES["badges"]
LEADERS = TABLES["leaders"]
KEY_ITEM_IDS = set(TABLES["key_item_ids"])
NOTABLE_TRAINERS = set(TABLES["notable_trainers"])
HALL_OF_FAME_MAP = TABLES["hall_of_fame_map"]


@dataclass(frozen=True)
class PartyMon:
    species: int
    hp: int
    max_hp: int
    level: int
    nick: str
    status: int = 0
    types: tuple[int, ...] = ()
    moves: tuple[int, ...] = ()
    pp: tuple[int, ...] = ()
    attack: int = 1
    defense: int = 1
    speed: int = 1
    special: int = 1
    experience: int = 0
    max_pp: tuple[int, ...] = ()
    dvs: tuple[int, ...] = ()
    stat_exp: tuple[int, ...] = ()
    trainer_id: int | None = None

    @property
    def pending(self) -> bool:
        """A counted slot whose 44-byte struct the cartridge has not filled in yet.

        AddPartyMon raises wPartyCount and writes wPartySpecies before the nickname
        screen, but only copies the struct at wPartyMons afterwards, so a Pokémon
        being named reads as species 0 for as long as the naming screen is up.
        """
        return self.species == 0

    @property
    def dex(self) -> int | None:
        """The national Pokédex number of ``species``, which is the cartridge's own index."""
        return GEN1_DEX.get(self.species)

    @property
    def name(self) -> str:
        if self.pending:
            return "Joining the team"
        return SPECIES_NAMES.get(self.species, f"#{self.species}")


@dataclass(frozen=True)
class StoredMon:
    box: int
    position: int
    species: int
    level: int
    nick: str
    moves: tuple[int, ...]
    experience: int
    dvs: tuple[int, ...]
    stat_exp: tuple[int, ...]
    trainer_id: int | None = None
    # Gen I box records keep current HP, status and PP. Maximum HP is not stored
    # and is recalculated from the stats when the Pokémon is withdrawn.
    hp: int | None = None
    status: int = 0
    pp: tuple[int, ...] = ()
    max_pp: tuple[int, ...] = ()
    # The two type bytes the box record itself stores. The Time Capsule compares them
    # with the species' types and cancels the trade when they differ.
    types: tuple[int, ...] = ()

    @property
    def dex(self) -> int | None:
        """The national Pokédex number of ``species``, as PartyMon.dex."""
        return GEN1_DEX.get(self.species)

    @property
    def name(self) -> str:
        return SPECIES_NAMES.get(self.species, f"#{self.species}")


_STORED_FIELDS = tuple(field.name for field in fields(StoredMon))


@dataclass(frozen=True)
class Snapshot:
    frame: int
    map: int
    x: int
    y: int
    badges: int
    party: tuple[PartyMon, ...]
    owned: frozenset[int]
    seen: frozenset[int]
    money: int
    items: tuple[tuple[int, int], ...]
    in_battle: int
    battle_type: int
    enemy_species: int
    enemy_level: int
    opponent: int
    player_name: str
    rival_name: str
    playtime: tuple[int, int, int]   # h, m, s
    textbox: bool
    start_menu: bool
    event_flags: bytes = b""
    saffron_open: bool = False
    hidden_objects: bytes = b""
    boxed_pokemon: tuple[tuple[int, int], ...] = ()
    hall_of_fame_count: int = 0
    coins: int = 0
    active_box: int = 0
    stored_pokemon: tuple[tuple[int, int, int, str], ...] = ()
    box_counts: tuple[int, ...] = ()
    stored_details: tuple[StoredMon, ...] = ()
    # (box, position) of stored Pokémon the PC list cannot reach without the stack pointer. See pc_list.
    unlisted: tuple[tuple[int, int], ...] = ()
    enemy_shiny: bool = False
    # Yellow only. Melanie gives Bulbasaur once Pikachu is happy enough.
    pikachu_happiness: int = 0
    # The player's trainer ID, which marks the Pokémon this player caught.
    player_id: int | None = None
    # A dark map not yet lit with Flash, from the map palette offset. Only Rock Tunnel is dark.
    dark: bool = False
    # The towns and cities entered so far, one bit per map ID (wTownVisitedFlag).
    towns_visited: int = 0
    # The Pokémon the Day Care holds, at the level its experience has reached, and what taking it back costs.
    # It is no box's Pokémon, so it is never offered for a trade or a release.
    daycare: StoredMon | None = None
    daycare_fee: int = 0

    def storage_entries(self):
        """Expose individual data while preserving legacy compact storage snapshots."""
        if self.stored_details and self.stored_pokemon == tuple(
                (mon.box, mon.species, mon.level, mon.nick) for mon in self.stored_details):
            # All StoredMon fields are immutable. Only the outer rows need copies.
            return [{name: getattr(mon, name) for name in _STORED_FIELDS} for mon in self.stored_details]
        positions, out = {}, []
        for box, species, level, nick in self.stored_pokemon:
            position = positions.get(box, 0)
            positions[box] = position + 1
            row = {'box': box, 'position': position, 'species': species, 'level': level, 'nick': nick}
            out.append(row)
        return out

    @property
    def box_full(self) -> bool:
        return len(self.boxed_pokemon) >= BOX_CAPACITY

    @property
    def can_catch(self) -> bool:
        return len(self.party) < 6 or not self.box_full

    @property
    def next_free_box(self) -> int | None:
        """The box other than the active one with the most free slots, the first of a tie, or None."""
        free = [(BOX_CAPACITY - count, -i) for i, count in enumerate(self.box_counts)
                if i != self.active_box and 0 <= count < BOX_CAPACITY]
        return -max(free)[1] if free else None

    @property
    def switch_box(self) -> int | None:
        """The box to switch to before the active box runs out, or None.

        With six in the party a catch goes to the active box only, whatever room the other boxes have, so
        a shiny met once that box is full is run from (can_catch). Once the active box is down to its last
        slot the run switches to next_free_box, and only when it has two free slots or more, so the next
        catch does not send it straight back to a PC (gen2/release.switch_box).
        """
        if len(self.party) < 6 or BOX_CAPACITY - len(self.boxed_pokemon) > 1:
            return None
        box = self.next_free_box
        return box if box is not None and BOX_CAPACITY - self.box_counts[box] >= 2 else None

    @property
    def started(self) -> bool:
        """True once the player has control (past the intro / naming screens)."""
        # Not keyed on the player name: some names decode to nothing (empty names are possible in hacks).
        return self.map != 0 or self.playtime_seconds > 0 or len(self.party) > 0

    @property
    def valid(self) -> bool:
        """Sanity check that WRAM still looks like a running game (a glitched/crashed game fills it with junk)."""
        h, m, sec = self.playtime
        if self.map not in MAP_NAMES or self.in_battle not in (0, 1, 2, 0xFF) or m > 59 or sec > 59:
            return False
        if any(p.species not in SPECIES_NAMES or p.level > 100 or p.hp > p.max_hp for p in self.party):
            return False
        if self.in_battle in (1, 2) and not self.party and self.started and self.battle_type != BATTLE_TYPE_PIKACHU:
            return False        # a battle with no Pokémon is a softlock
        return True

    @property
    def hp_overflow_only(self) -> bool:
        """A bounded HP mismatch that a nurse can repair, with no other invalid fields."""
        if (not any(p.hp > p.max_hp for p in self.party)
                or any(not 0 < p.max_hp <= 999 or not 0 <= p.hp <= 999 for p in self.party)):
            return False
        checked = tuple(replace(p, hp=min(p.hp, p.max_hp)) for p in self.party)
        return replace(self, party=checked).valid

    @property
    def map_name(self) -> str:
        return MAP_NAMES.get(self.map, f"Map {self.map}")

    @property
    def badge_list(self) -> list[str]:
        return [BADGES[i] for i in range(8) if self.badges & (1 << i)]

    @property
    def trainer_class(self) -> int | None:
        return self.opponent - 200 if self.in_battle == 2 and self.opponent >= 200 else None

    @property
    def playtime_seconds(self) -> int:
        h, m, s = self.playtime
        return h * 3600 + m * 60 + s

    @property
    def all_fainted(self) -> bool:
        # A Pokémon still on the naming screen reads as an empty struct, so counting it
        # would report a blackout for a team that has not fought anything yet.
        decoded = [p for p in self.party if not p.pending]
        return bool(decoded) and all(p.hp == 0 for p in decoded)

    def to_dict(self) -> dict:
        from .pokemon import party_details
        return {
            "frame": self.frame, "map": self.map, "map_name": self.map_name, "x": self.x, "y": self.y,
            "badges": self.badge_list,
            "party": [{"species": p.species, "name": p.name, "nick": p.nick, "level": p.level,
                       "hp": p.hp, "max_hp": p.max_hp, "status": p.status, "pending": p.pending,
                       "types": p.types, "moves": p.moves, "pp": p.pp, "max_pp": p.max_pp,
                       **party_details(p)} for p in self.party],
            "hall_of_fame_count": self.hall_of_fame_count, "coins": self.coins,
            "owned": len(self.owned), "seen": len(self.seen), "money": self.money,
            "dex_owned": sorted(self.owned), "dex_seen": sorted(self.seen),
            "items": [{"id": i, "name": ITEM_NAMES.get(i, f"#{i}"), "qty": q} for i, q in self.items],
            "in_battle": self.in_battle, "enemy": SPECIES_NAMES.get(self.enemy_species) if self.in_battle else None,
            "enemy_shiny": self.enemy_shiny if self.in_battle == 1 else False,
            "enemy_level": self.enemy_level if self.in_battle else None,
            "opponent": TRAINER_NAMES.get(self.trainer_class) if self.trainer_class is not None else None,
            "player_name": self.player_name, "rival_name": self.rival_name,
            "playtime": "%d:%02d:%02d" % self.playtime, "playtime_seconds": self.playtime_seconds,
            "textbox": self.textbox, "start_menu": self.start_menu,
            "saffron_open": self.saffron_open,
            "storage": {"active_box": self.active_box + 1,
                        "count": len(self.boxed_pokemon), "capacity": BOX_CAPACITY,
                        "box_counts": self.box_counts, "can_catch": self.can_catch,
                        "pokemon": [{**mon, "box": mon['box'] + 1, "position": mon['position'] + 1,
                                     "name": SPECIES_NAMES.get(mon['species'], "Unknown")}
                                    for mon in self.storage_entries()]},
            "daycare": self.daycare and {
                **{name: getattr(self.daycare, name) for name in _STORED_FIELDS if name not in ('box', 'position')},
                "name": self.daycare.name, "fee": self.daycare_fee},
        }


def repair_party_nicknames(mem):
    """Run pokecore's party nickname repair, and return the party slots changed.

    A damaged nickname makes every action through the party menu fail. Live, a traded
    Butterfree's name lost its terminator to 0x55 and kept a Yellow run from healing or
    using Surf for hours.
    """
    try:
        mem[W_PARTY_COUNT]
    except TypeError:
        # Only a stand-in without real memory, as in unit tests, cannot be read by address.
        return []
    return repairs.repair_party_nicknames(mem)


def end_damaged_nicknames(mem, party, last_party):
    """Repair the party nicknames when the party has changed, and say whether one was damaged.

    A save can hold a damaged nickname, and in play a stored nickname's terminator has risen to a
    text command and come into the party on a withdraw. The decoded party is the same object while
    its bytes stay the same, so ``party`` is checked unless it is ``last_party``, the party read
    before it. After a repair the caller reads its snapshot again.
    """
    if party is last_party:
        return False
    repaired = repair_party_nicknames(mem)
    if repaired:
        logging.getLogger('pokesim.emu').warning(
            'Ended the damaged nicknames of party slots %s at their first text command', repaired)
    return bool(repaired)


def start_wild_battle(mem, snap, last):
    """At the first read of a wild battle, point the enemy's party slot back at the first slot.

    A Pokémon sent to a box leaves its level in that byte, and in a wild battle the enemy's
    Metronome or Mirror Move then adds 1 to a byte of the current box (pokecore.repairs). ``last``
    is the snapshot read before ``snap``. No snapshot field reads the byte, so nothing is read again.
    """
    if snap.in_battle != 1 or last is not None and last.in_battle == 1:
        return
    try:
        stale = repairs.reset_wild_enemy_party_pos(mem)
    except TypeError:
        # Only a stand-in without real memory, as in unit tests, cannot be read by address.
        return
    if stale is not None:
        logging.getLogger('pokesim.emu').info(
            'Set the wild enemy party slot from %d, a box level, to 0 before the first move', stale)


def read_stored_pokemon(mem):
    return _read_storage(mem)[1]


def _decode_box(box, structs, names):
    """The valid Pokémon of one box's raw records."""
    from .strategy_data import MOVES as MOVE_DATA
    return tuple(StoredMon(box, mon.position, mon.species, mon.level, mon.nick,
                           mon.moves, mon.experience, mon.dvs, mon.stat_exp, mon.trainer_id,
                           hp=mon.hp, status=mon.status, pp=mon.pp, types=tuple(mon.types),
                           max_pp=_max_pp(mon.moves, structs[mon.position * 33 + 29:mon.position * 33 + 33], MOVE_DATA))
                 for mon in decode_box(structs, names)
                 if mon.species in SPECIES_NAMES and 1 <= mon.level <= 100)


def _max_pp(moves, raw_pp, move_data):
    """Maximum PP with PP Ups (top two bits of each PP byte), as the party decoder computes it."""
    out = []
    for move, value in zip(moves, raw_pp):
        base = move_data.get(move, {}).get('pp', 0)
        out.append(base + min(7, base // 5) * (value >> 6))
    return tuple(out)


def read_stored_details(mem, *, counts=None):
    return _read_storage(mem, counts)[0]


def _decode_storage_box(box, structs, names, yellow):
    """One box's stored Pokémon, their (box, species, level, nick) rows, and its unlisted slots."""
    from .pc_list import gen1_unlisted
    mons = _decode_box(box, structs, names)
    return (mons, tuple((mon.box, mon.species, mon.level, mon.nick) for mon in mons),
            tuple((box, position) for position in gen1_unlisted(names, len(structs) // 33, yellow)))


class _ReadBoxes:
    """Work RAM and the box banks as read once, for a decode that must not read the machine again."""

    def __init__(self, wram, banks):
        self.wram, self.banks = wram, banks

    def __getitem__(self, key):
        if not isinstance(key, tuple):
            return self.wram[key]
        if self.banks is None:
            raise TypeError('This memory has no cartridge RAM banks')
        bank, key = key
        raw = self.banks[bank - 2]
        return raw[key.start - S_BOXES:key.stop - S_BOXES] if isinstance(key, slice) else raw[key - S_BOXES]


def _read_storage(mem, counts=None, yellow=None):
    """Stored Pokémon, their (box, species, level, nick) rows, and the (box, position) pairs the PC
    list cannot reach without the stack pointer.

    Each box is decoded again only when its bytes change (pokecore.regions), so an unchanged box
    hands back the same objects. See pc_list for which nicknames stop the list. With the stack
    pointer every slot is reachable, so callers apply these through pc_list.guarded.
    """
    from .strategy_data import MOVES as MOVE_DATA
    from .yellow import YellowMemory
    if yellow is None:
        yellow = isinstance(mem, YellowMemory)
    stored, rows, unlisted = [], [], []
    for record in read_box_records(mem, counts):
        mons, box_rows, box_unlisted = region(
            f'gen1 box{record.box}', (yellow, record.structs, record.names), MOVE_DATA,
            lambda: _decode_storage_box(record.box, record.structs, record.names, yellow))
        stored.extend(mons)
        rows.extend(box_rows)
        unlisted.extend(box_unlisted)
    return tuple(stored), tuple(rows), tuple(unlisted)


def _storage(mem, yellow):
    """The box counts, then what _read_storage gives. A count, row or unlisted slot that comes out the same
    stays the same object."""
    counts = read_box_counts(mem)
    stored, rows, unlisted = _read_storage(mem, counts, yellow)
    return (region('gen1 counts', counts, None, lambda: counts), stored,
            region('gen1 rows', rows, None, lambda: rows), region('gen1 unlisted', unlisted, None, lambda: unlisted))


def read_day_care(mem):
    """(the Pokémon the Day Care holds, the fee to take it back), or (None, 0) when it holds none.

    pokecore's read_daycare gives the level it was left at. The level here is the one its experience has
    reached, as the cartridge works it out when it hands the Pokémon back. It is worked out again only when
    the Day Care's bytes change (pokecore.regions).
    """
    from .strategy_data import MOVES as MOVE_DATA
    raw = bytes(mem[W_DAY_CARE_IN_USE:W_DAY_CARE_MON + 33])
    return region('gen1 day care', raw, MOVE_DATA, lambda: _day_care(mem, raw[-4:], MOVE_DATA))


def _day_care(mem, raw_pp, move_data):
    from .strategy_data import SPECIES
    mon = read_daycare(mem)
    growth = mon and 1 <= mon.level <= 100 and SPECIES.get(mon.species, {}).get('growth')
    if not growth:
        return None, 0
    return (StoredMon(None, 0, mon.species, level_at(mon.experience, growth), mon.nick, mon.moves, mon.experience,
                      mon.dvs, mon.stat_exp, mon.trainer_id, hp=mon.hp, status=mon.status, pp=mon.pp,
                      max_pp=_max_pp(mon.moves, raw_pp, move_data), types=tuple(mon.types)),
            day_care_fee(mon.level, mon.experience, growth))


# A torn party read waits for the last whole party read this long, the window in which the
# observation baseline also stays across a PC transfer. A withdraw's torn window is at most 47 frames.
WHOLE_PARTY_FRAMES = 120


def _checked_party(mem, move_data, raw):
    """The party, whether each counted slot's species is the one the species list gives, and
    whether each slot's level is the one its experience reaches.

    The cartridge writes a party slot in steps. A withdraw from the PC or the Day Care (pret's
    _MoveMon) copies the 33 bytes the box keeps, then works the level out of the experience one
    level at a time, about half a frame a level, before it writes the level byte and the stats. A
    deposit shifts the species list before the structs, and a catch or a gift lists its species
    before the nickname screen and writes the struct after it. A slot with species 0 is a Pokémon
    on the nickname screen in a slot never used before (PartyMon.pending), whole as it is.

    In a slot used before, the screen shows the last occupant's struct for as long as it is up. So a
    last slot whose species is not the listed one is given as pending too. An evolution writes the
    struct before the "learned MOVE!" texts and the species list after them (pret's
    Evolution_PartyMonLoop), so a slot holding an evolution of the listed species stays as it is.
    """
    from .strategy_data import SPECIES
    party = tuple(PartyMon(**mon) for mon in read_party(mem, move_data))
    species = raw[W_PARTY_SPECIES - W_PARTY_COUNT:][:len(party)]
    unlisted = [slot for slot, mon in enumerate(party) if not mon.pending and mon.species != species[slot]]
    levelled = all(mon.level == level_at(mon.experience, growth) for mon in party
                   if not mon.pending and (growth := SPECIES.get(mon.species, {}).get('growth')))
    if unlisted == [len(party) - 1] and party[-1].species not in _evolutions(species[-1]):
        party = (*party[:-1], PartyMon(species=0, hp=0, max_hp=0, level=0, nick=''))
    return party, not unlisted, levelled


@cache
def _evolutions(species):
    return [row['species'] for row in load('collection.json')['evolutions'].get(str(species), ())]


def _read_party(mem, wram, move_data, frame, in_battle):
    """The party, decoded and checked again only when its bytes change (pokecore.regions).

    A party the cartridge is still writing (_checked_party) is not used. The last whole party read
    in the last WHOLE_PARTY_FRAMES stands in for it, and the machine counts the read in
    ``torn_party_reads``. With no whole party that recent, as after a load, the read is used as it
    is. In a battle the level is not checked: the cartridge adds the experience before the "gained
    EXP. Points!" text and raises the level after it, and that level is the one the game has.
    """
    raw = wram[W_PARTY_COUNT:W_PARTY_NICKS + 6 * 11]
    party, listed, levelled = region('gen1 party', raw, move_data, lambda: _checked_party(wram, move_data, raw))
    whole = listed and (levelled or in_battle in (1, 2))
    last = getattr(mem, 'whole_party', None)
    try:
        if whole:
            mem.whole_party = (frame, party)
            return party
        mem.torn_party_reads = getattr(mem, 'torn_party_reads', 0) + 1
    except AttributeError:      # a plain bytearray keeps nothing
        return party
    if last is not None and 0 <= frame - last[0] <= WHOLE_PARTY_FRAMES:
        return last[1]
    return party


def read_snapshot(mem, frame: int) -> Snapshot:
    """Decode through Core while retaining application-specific storage filtering.

    Snapshot emulator memory (pokecore.memory_snapshot) keeps the decoded snapshot until the
    machine next changes, so asking again for the same frame between two steps decodes once.
    Any tick, load or write decodes again. The snapshot is frozen, so sharing it is safe.
    """
    memo = getattr(mem, 'snapshot_memo', None)
    if memo is None:
        return _decode_snapshot(mem, frame)
    return memo(('gen1 snapshot', frame), lambda: _decode_snapshot(mem, frame))


def _decode_snapshot(mem, frame: int) -> Snapshot:
    from .strategy_data import MOVES as MOVE_DATA
    from pokecore.snapshot import read_fields
    from .yellow import PIKACHU_HAPPINESS, YellowMemory
    wram = work_ram(mem)
    decoded = read_fields(wram, party=False)
    decoded['party'] = _read_party(mem, wram, MOVE_DATA, frame, decoded['in_battle'])
    yellow = isinstance(mem, YellowMemory)
    banks = box_banks(mem)
    boxes_raw = (yellow, wram[W_CURRENT_BOX], wram[W_BOX_COUNT:W_BOX_COUNT + BOX_DATA_SIZE], banks)
    box_counts, stored, rows, unlisted = region('gen1 storage', boxes_raw, MOVE_DATA,
                                                lambda: _storage(_ReadBoxes(wram, banks), yellow))
    if yellow:
        decoded['pikachu_happiness'] = mem.raw[PIKACHU_HAPPINESS]
    decoded['player_id'] = wram[W_PLAYER_ID] << 8 | wram[W_PLAYER_ID + 1]
    decoded['dark'] = bool(wram[W_MAP_PAL_OFFSET])
    decoded['towns_visited'] = wram[W_TOWN_VISITED] | wram[W_TOWN_VISITED + 1] << 8
    decoded['daycare'], decoded['daycare_fee'] = read_day_care(wram)
    if decoded['in_battle'] and wram[W_ENEMY_STATUS3] & TRANSFORMED:
        # A transformed Ditto reads as the player's species, and species2 keeps the one that was met.
        decoded['enemy_species'] = wram[W_ENEMY_SPECIES2]
    return Snapshot(frame=frame, **decoded, box_counts=box_counts,
                    stored_pokemon=rows, stored_details=stored, unlisted=unlisted)
