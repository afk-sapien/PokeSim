"""Bank-aware, read-only observation for Generation II cartridges.

Ported from PokeSim's pokesim/gen2/ram.py. Field shapes, values and reprs match it, except that
PokeSim's egg view (an egg shown with no species) is opt-in here through ``to_dict(egg_view=True)``.
``data`` is any object shaped like :class:`pokecore.gen2.tables.GameTables`.
"""
from __future__ import annotations

import re
from codecs import charmap_decode
from dataclasses import dataclass, field
from math import isqrt
from operator import itemgetter

from ..dvs import shiny_bytes
from ..formulas import experience_at, experience_progress  # noqa: F401  (re-exported)
from ..regions import clear_region_cache, region as _region  # noqa: F401  (re-exported)
from .screens import ScreenText, mask_hud

BADGES = ('Zephyr', 'Hive', 'Plain', 'Fog', 'Mineral', 'Storm', 'Glacier', 'Rising',
          'Boulder', 'Cascade', 'Thunder', 'Rainbow', 'Soul', 'Marsh', 'Volcano', 'Earth')
STAT_NAMES = ('HP', 'Attack', 'Defense', 'Speed', 'Special Attack', 'Special Defense')


def dex_flags(raw: bytes) -> tuple[int, ...]:
    """Pokédex numbers 1 to 251 whose bit is set in a 32-byte seen or caught array."""
    return tuple(dex for dex in range(1, 252) if raw[(dex - 1) // 8] & (1 << ((dex - 1) % 8)))


class Memory:
    def __init__(self, memory, data):
        self.memory = memory
        self.data = data
        self.window = getattr(memory, 'snapshot_window', None)

    def raw(self, bank, address, size):
        if size == 0:
            return b''
        if 0x8000 <= address < 0xE000:
            if self.window is not None and (cached := self.window(bank, address, size)) is not None:
                return cached
            return bytes(self.memory[bank, address:address + size])
        return bytes(self.memory[address:address + size])

    def read(self, name, size=1, offset=0):
        bank, address = self.data.symbols[name]
        return self.raw(bank, address + offset, size)

    def byte(self, name, offset=0):
        return self.read(name, offset=offset)[0]

    def word(self, name):
        return int.from_bytes(self.read(name, 2), 'big')

    def text(self, name, length=11):
        return self.data.text(self.read(name, length))

    def tiles(self):
        return tile_rows(self.read('wTilemap', 360), self.data)


_BOXES = tuple(f'sBox{box}' for box in range(1, 15))
# Every field a decode reads, with its size in bytes.
_FIELDS = {
    'wPartyCount': 1, 'wPartySpecies': 6, 'wPartyMons': 288, 'wPartyMonNicknames': 66,
    'wCurBox': 1, **dict.fromkeys(('sBox', *_BOXES), 1102),
    'wNumItems': 41, 'wNumBalls': 25, 'wNumKeyItems': 27, 'wTMsHMs': 57, 'wMoney': 3, 'wCoins': 2,
    'wMapGroup': 1, 'wMapNumber': 1, 'wMapWidth': 1, 'wMapMusic': 1, 'wXCoord': 1, 'wYCoord': 1,
    'wEventFlags': 256, 'wObjectStructs': 13 * 40, 'wMapObjects': 17 * 16, 'wPlayerName': 11, 'wRivalName': 11,
    'wPokedexSeen': 32, 'wPokedexCaught': 32, 'wJohtoBadges': 1, 'wKantoBadges': 1, 'wHallOfFameCount': 1,
    'wDayCareMan': 1, 'wDayCareLady': 1, 'wBreedMon1': 32, 'wBreedMon1Nickname': 11,
    'wBreedMon2': 32, 'wBreedMon2Nickname': 11, 'wRoamMon1': 7, 'wRoamMon2': 7, 'wRoamMon3': 7,
    'wBattleMode': 1, 'wBattleType': 1, 'wTrainerClass': 1, 'wEnemyMonSpecies': 1, 'wEnemyMonLevel': 1,
    'wEnemyMonHP': 2, 'wEnemyMonMaxHP': 2, 'wEnemyMonDVs': 2, 'wEnemySubStatus5': 1, 'wEnemyBackupDVs': 2,
    'wTempWildMonSpecies': 1, 'wTilemap': 360, 'wGameTimeHours': 2, 'wGameTimeMinutes': 1, 'wGameTimeSeconds': 1,
    'wStepCount': 1, 'wHappinessStepCount': 1, 'wStatusFlags': 1, 'wStatusFlags2': 1, 'wBikeFlags': 1,
    'wScriptRunning': 1, 'wFarfetchdPosition': 1,
}


def _layout(symbols):
    """The bank blocks that hold the fields, each with its fields' names and what cuts them from its bytes.

    A symbol table may lack a field. One that crosses its block is a block of its own.
    """
    blocks = {}
    for name, size in _FIELDS.items():
        if name in symbols:
            bank, address = symbols[name]
            length = 0x1000 if address >= 0xC000 else 0x2000
            start = address & -length
            if address + size > start + length:
                start, length = address, size
            blocks.setdefault((bank, start, length), {})[name] = slice(address - start, address - start + size)
    # The empty slice at the end keeps the cut of a lone field a row of one.
    return tuple((block, tuple(places), itemgetter(*places.values(), slice(0))) for block, places in blocks.items())


def _fields(memory, data):
    """The bytes of every field by name, cut from one copy of each bank block."""
    mem = Memory(memory, data)
    fields = {}
    for block, names, cut in _region('layout', None, data, lambda: _layout(data.symbols)):
        raw = mem.window(*block) if mem.window is not None else None
        fields.update(zip(names, cut(raw) if raw is not None else [mem.read(name, _FIELDS[name]) for name in names]))
    return fields


def _glyphs(charmap):
    """The character of each of the 256 tiles, a space for one that is not one character."""
    return ''.join(value if len(value := charmap.get(tile, ' ')) == 1 else ' ' for tile in range(256))


def tile_rows(raw, data):
    """The 20x18 tilemap as text rows, with tiles that are not one character shown as spaces."""
    text = charmap_decode(raw, 'strict', _region('glyphs', None, data, lambda: _glyphs(data.charmap)))[0]
    return tuple(text[row:row + 20] for row in range(0, 360, 20))


def individual(raw):
    attack, defense = raw[21] >> 4, raw[21] & 15
    speed, special = raw[22] >> 4, raw[22] & 15
    hp = (attack & 1) * 8 + (defense & 1) * 4 + (speed & 1) * 2 + (special & 1)
    dvs = (hp, attack, defense, speed, special)
    training = tuple(int.from_bytes(raw[index:index + 2], 'big') for index in range(11, 21, 2))
    return dvs, training


def calculated_stats(base, level, dvs, training):
    result = []
    for index, stat in enumerate(base):
        source = min(index, 4)
        root = isqrt(training[source])
        bonus = min(255, root + (root * root < training[source])) // 4
        value = ((stat + dvs[source]) * 2 + bonus) * level // 100
        result.append(min(999, value + (level + 10 if index == 0 else 5)))
    return tuple(result)


@dataclass(frozen=True)
class Mon:
    species: int
    nick: str
    level: int
    hp: int
    max_hp: int
    status: int
    held_item: int
    moves: tuple[int, ...]
    pp: tuple[int, ...]
    max_pp: tuple[int, ...]
    stats: tuple[int, ...]
    experience: int
    dvs: tuple[int, ...]
    stat_exp: tuple[int, ...]
    trainer_id: int
    friendship: int
    egg: bool = False
    box: int | None = None
    position: int | None = None
    data: object = field(default=None, repr=False, compare=False)
    pokerus: int = 0
    caught: int = 0
    # The nickname as stored. A traded name can hold control codes, such as <CONT> (0x55), that ``nick`` drops.
    nick_bytes: bytes = field(default=b'', repr=False)

    @property
    def name(self):
        return self.data.species.get(self.species, {}).get('name', 'Joining the team')

    @property
    def pending(self):
        return self.species == 0

    @property
    def gender(self):
        ratio = self.data.species.get(self.species, {}).get('gender_ratio', 255)
        if ratio == 255:
            return 'Genderless'
        if ratio == 0:
            return 'Male'
        return 'Female' if ratio == 254 or self.dvs[1] * 16 + self.dvs[3] <= ratio else 'Male'

    @property
    def shiny(self):
        return self.dvs[2:] == (10, 10, 10) and bool(self.dvs[1] & 2)

    @property
    def dex(self):
        """The national Pokédex number, which Gold, Silver and Crystal store as the species."""
        return self.species

    def to_dict(self, egg_view=False):
        """The view of this Pokémon. ``egg_view`` hides the species of an unhatched egg, as the game does."""
        species = self.data.species.get(self.species, {})
        details = []
        for index, move in enumerate(self.moves):
            if move:
                entry = self.data.moves.get(move, {})
                details.append({'id': move, 'name': entry.get('name', f'Move {move}'),
                                'type': self.data.type_names.get(entry.get('type'), 'Normal'),
                                'pp': self.pp[index], 'max_pp': self.max_pp[index],
                                'power': entry.get('power'), 'accuracy': entry.get('accuracy')})
        condition = ('Egg' if self.egg else 'Fainted' if self.hp == 0 else 'Asleep' if self.status & 7 else
                     next((name for flag, name in ((8, 'Poisoned'), (16, 'Burned'), (32, 'Frozen'), (64, 'Paralyzed'))
                           if self.status & flag), 'Healthy'))
        result = {'species': self.species, 'dex': self.species, 'name': self.name, 'nick': self.nick,
                  'level': self.level, 'hp': self.hp, 'max_hp': self.max_hp, 'status': self.status,
                  'pending': self.pending, 'types': species.get('types', []),
                  'type_names': list(dict.fromkeys(self.data.type_names.get(t, 'Normal') for t in species.get('types', []))),
                  'moves': self.moves, 'pp': self.pp, 'max_pp': self.max_pp, 'move_details': details,
                  'stats': dict(zip(STAT_NAMES[1:], self.stats[1:])), 'calculated_stats': dict(zip(STAT_NAMES, self.stats)),
                  'stat_total': sum(self.stats), 'power': sum(self.stats), 'dvs': self.dvs, 'stat_exp': self.stat_exp,
                  'trainer_id': self.trainer_id, 'held_item': self.held_item,
                  'held_item_name': self.data.item_names.get(self.held_item) if self.held_item else None,
                  'friendship': self.friendship, 'egg': self.egg, 'shiny': self.shiny, 'gender': self.gender,
                  'status_label': condition, 'experience': experience_progress(self.experience, self.level, species.get('growth')),
                  'box': self.box + 1 if self.box is not None else None,
                  'position': self.position + 1 if self.position is not None else None}
        strain, days = self.pokerus >> 4, self.pokerus & 15
        result['pokerus'] = 'infected' if strain and days else 'cured' if strain else None
        if getattr(self.data, 'game', None) == 'crystal' and self.caught:
            result['caught'] = caught_details(self.caught, self.data)
        if self.egg:
            # Until it hatches, the friendship byte counts egg cycles; each takes 256 steps.
            result['egg_cycles'] = self.friendship
            if egg_view:
                # The cartridge keeps the species inside an unhatched egg, but nothing in the game shows it.
                # The view gets an egg with no Pokédex number, portrait or types. The species stays for identity checks.
                result.update(dex=None, name='Egg', types=[], type_names=[])
        return result


TIMES_OF_DAY = {1: 'Morning', 2: 'Day', 3: 'Night'}


def landmark_name(data, landmark):
    """A landmark takes the name of its town or route map, else its first map without the floor."""
    names = getattr(data, '_landmark_names', None)
    if names is None:
        names = {}
        maps = [entry for entry in getattr(data, 'maps', {}).values() if 'landmark' in entry]
        for entry in sorted(maps, key=lambda entry: entry.get('environment') not in ('TOWN', 'ROUTE')):
            names.setdefault(entry['landmark'], entry['name'])
        suffix = re.compile(r' (B?\d+F|Outside|Violet Entrance|Entrance|Room \d+|Roof|Pokémon Center|[NS][EW])$',
                            re.IGNORECASE)
        for key, value in names.items():
            while suffix.search(value):
                value = suffix.sub('', value)
            names[key] = value
        try:
            data._landmark_names = names
        except AttributeError:
            pass
    return names.get(landmark)


def caught_details(word, data):
    """Crystal's caught data: time and level in the high byte, OT gender and landmark in the low."""
    high, low = word >> 8, word & 255
    landmark = low & 127
    place = ('Event' if landmark == 0x7F else 'Gift' if landmark == 0x7E
             else None if landmark == 0 else landmark_name(data, landmark))
    return {'level': (high & 63) or None, 'time': TIMES_OF_DAY.get(high >> 6), 'location': place}


def max_pp(base, pp_ups):
    """Maximum PP of a move with ``base`` PP after ``pp_ups`` PP Ups.

    Each PP Up adds a fifth of the base, at most 7, as pokecrystal's ComputeMaxPP does,
    so a 40 PP move reaches 47, 54 and 61.
    """
    return base + min(7, base // 5) * pp_ups


def decode_mon(raw, name, data, *, egg=False, box=None, position=None):
    dvs, training = individual(raw)
    species, level = raw[0], raw[31]
    if not 1 <= species <= 251 or not 1 <= level <= 100:
        return None
    moves = tuple(raw[2:6])
    maximum = tuple(max_pp(data.moves.get(move, {}).get('pp', 0), raw[23 + i] >> 6) for i, move in enumerate(moves))
    if len(raw) == 48:
        stats = tuple(int.from_bytes(raw[i:i + 2], 'big') for i in (36, 38, 40, 42, 44, 46))
        hp, status = int.from_bytes(raw[34:36], 'big'), raw[32]
    else:
        stats = calculated_stats(data.species[species]['stats'], level, dvs, training)
        hp, status = stats[0], 0
    return Mon(species, data.text(name), level, hp, stats[0], status, raw[1], moves,
               tuple(value & 63 for value in raw[23:27]), maximum, stats,
               int.from_bytes(raw[8:11], 'big'), dvs, training, int.from_bytes(raw[6:8], 'big'),
               raw[27], egg, box, position, data, raw[28], int.from_bytes(raw[29:31], 'big'), bytes(name))


@dataclass(frozen=True)
class Snapshot:
    frame: int
    map: int
    x: int
    y: int
    player_name: str
    rival_name: str
    party: tuple[Mon, ...]
    stored: tuple[Mon, ...]
    box_counts: tuple[int, ...]
    active_box: int
    owned: frozenset[int]
    seen: frozenset[int]
    badges: int
    items: tuple[tuple[int, int], ...]
    pockets: dict
    money: int
    coins: int
    in_battle: int
    enemy_species: int
    enemy_level: int
    enemy_hp: int
    enemy_max_hp: int
    trainer_class: int
    battle_type: int
    playtime: tuple[int, int, int]
    hall_of_fame_count: int
    event_flags: bytes
    tiles: tuple[str, ...]
    objects: tuple[tuple[int, int, int], ...]
    valid: bool
    data: object = field(repr=False, compare=False)
    generation: int = 2
    daycare: tuple[Mon | None, Mon | None] = (None, None)
    egg_ready: bool = False
    breeding_compatible: bool = False
    roamers: tuple[dict, ...] = ()
    step_count: int = 0
    happiness_cycle: int = 0
    enemy_shiny: bool | None = False
    # World facts the policy reads each tick. They stay out of equality, so two snapshots of the
    # same game state still compare equal while the music or a script flag changes. bug_contest is
    # wStatusFlags2 bit 2, script_running is wScriptRunning, wild_pending is the species a script
    # set up in wTempWildMonSpecies, strength is wBikeFlags bit 0, flash is wStatusFlags bit 2 (Flash
    # lights a dark cave, and it stays lit on the next cave floor), and map_width is 0 while a map
    # has not loaded. farfetchd_position is Crystal's Ilex Forest Farfetch'd, None in Gold and Silver.
    bug_contest: bool = field(default=False, compare=False)
    script_running: bool = field(default=False, compare=False)
    wild_pending: int = field(default=0, compare=False)
    map_music: int = field(default=0, compare=False)
    farfetchd_position: int | None = field(default=None, compare=False)
    strength: bool = field(default=False, compare=False)
    flash: bool = field(default=False, compare=False)
    map_width: int | None = field(default=None, compare=False)

    @property
    def started(self):
        return self.valid and self.map in self.data.maps

    @property
    def map_name(self):
        return self.data.maps.get(self.map, {}).get('name', 'Starting adventure')

    @property
    def badge_list(self):
        return [badge for i, badge in enumerate(BADGES) if self.badges & 1 << i]

    @property
    def playtime_seconds(self):
        return self.playtime[0] * 3600 + self.playtime[1] * 60 + self.playtime[2]

    @property
    def can_catch(self):
        return len(self.party) < 6 or self.box_counts[self.active_box] < 20

    @property
    def all_fainted(self):
        return bool(self.party) and not any(mon.hp and not mon.egg for mon in self.party)

    @property
    def text(self):
        return ScreenText('\n'.join(self.tiles))

    def event(self, name):
        index = self.data.events[name]
        return bool(self.event_flags[index // 8] & (1 << (index % 8)))

    def to_dict(self, egg_view=False):
        """The view of the game state. ``egg_view`` is passed to every Pokémon's ``to_dict``."""
        return {'generation': 2, 'version': self.data.game, 'dex_total': 251, 'badge_total': 16,
                'frame': self.frame, 'map': self.map, 'map_group': self.map >> 8, 'map_number': self.map & 255,
                'map_name': self.map_name, 'x': self.x, 'y': self.y, 'player_name': self.player_name,
                'rival_name': self.rival_name, 'badges': self.badge_list, 'party': [mon.to_dict(egg_view) for mon in self.party],
                'owned': len(self.owned), 'seen': len(self.seen), 'dex_owned': sorted(self.owned), 'dex_seen': sorted(self.seen),
                'items': [{'id': item, 'qty': count, 'name': self.data.item_names.get(item, f'Item {item}')}
                          for item, count in self.items], 'money': self.money, 'coins': self.coins,
                'in_battle': self.in_battle,
                'enemy': self.data.species.get(self.enemy_species, {}).get('name') if self.in_battle else None,
                'enemy_level': self.enemy_level, 'enemy_shiny': self.enemy_shiny,
                'opponent': self.trainer_class if self.in_battle == 2 else None,
                'playtime': '%d:%02d:%02d' % self.playtime, 'playtime_seconds': self.playtime_seconds,
                'hall_of_fame_count': self.hall_of_fame_count,
                'daycare': {'parents': [mon.to_dict(egg_view) if mon else None for mon in self.daycare],
                            'egg_ready': self.egg_ready, 'compatible': self.breeding_compatible},
                'roamers': [dict(row) for row in self.roamers],
                'storage': {'active_box': self.active_box + 1, 'count': len(self.stored), 'capacity': 20,
                            'box_counts': self.box_counts, 'can_catch': self.can_catch,
                            'pokemon': [mon.to_dict(egg_view) for mon in self.stored]}}


def _party(raw, data):
    count, species, mons, names = raw[0], raw[1:7], raw[7:295], raw[295:361]
    party = []
    for slot in range(min(count, 6)):
        mon = decode_mon(mons[slot * 48:slot * 48 + 48], names[slot * 11:slot * 11 + 11], data,
                         egg=species[slot] == 0xFD)
        if mon:
            party.append(mon)
    return tuple(party)


def _box(raw, box, data):
    count = min(raw[0], 20)
    stored = []
    for slot in range(count):
        mon = decode_mon(raw[22 + slot * 32:54 + slot * 32], raw[882 + slot * 11:893 + slot * 11], data,
                         box=box, position=slot, egg=raw[1 + slot] == 0xFD)
        if mon:
            stored.append(mon)
    return count, tuple(stored)


def _storage(raws, data, region):
    """Every box's count, and all stored Pokémon in one row. An unchanged box keeps its Pokémon."""
    boxes = [region(f'box{box}', raw, data, lambda: _box(raw, box, data)) for box, raw in enumerate(raws)]
    counts = tuple(count for count, _ in boxes)
    return region('box counts', counts, data, lambda: counts), tuple(mon for _, mons in boxes for mon in mons)


def _bag(raws, data):
    """The (name, entries) rows of the four pockets, and all their entries in one row."""
    items, balls, key, machines = raws
    pockets = [(name, tuple((raw[i], raw[i + 1]) for i in range(1, 1 + 2 * min(raw[0], capacity), 2) if raw[i] != 0xFF))
               for name, raw, capacity in (('items', items, 20), ('balls', balls, 12))]
    pockets += [('key', tuple((item, 1) for item in key[1:1 + min(key[0], 26)] if item != 0xFF)),
                ('machines', _machines(machines, data))]
    return tuple(pockets), tuple(row for _, rows in pockets for row in rows)


def _objects(mid, shown, placed, event_flags, data):
    """The (index, x, y) of each object on screen, then of each boulder off screen that is still there.

    ``shown`` and ``placed`` hold one string per byte read of an object, with a place for each object.
    """
    offset = data.game != 'crystal'
    objects = [(index - offset, x - 4, y - 4) for sprite, index, flags, x, y in zip(*shown) if sprite and not flags & 1]
    for index, obj in enumerate(data.maps.get(mid, {}).get('objects', []), 1):
        if obj['sprite'] != 'SPRITE_BOULDER':
            continue
        event = data.events.get(obj['event'])
        if event is not None and event_flags[event // 8] & (1 << (event % 8)):
            continue
        sprite, y, x = (column[index + offset] for column in placed)
        if sprite and index not in {item[0] for item in objects}:
            objects.append((index, x - 4, y - 4))
    return tuple(objects)


def _roamers(raws):
    return tuple({'species': raw[0], 'level': raw[1], 'map': raw[2] * 256 + raw[3], 'hp': raw[4]}
                 for raw in raws if raw[0] in (243, 244, 245))


def _machines(raw, data):
    items = [data.items.get(f'TM{i:02d}') for i in range(1, 51)] + [data.items.get(f'HM{i:02d}') for i in range(1, 8)]
    return tuple((item, qty) for item, qty in zip(items, raw) if item and qty)


def _daycare(raw, data):
    return tuple(decode_mon(raw[2 + i * 43:34 + i * 43], raw[34 + i * 43:45 + i * 43], data) if raw[i] & 1 else None
                 for i in (0, 1))


def _dex(raw):
    seen = frozenset(dex_flags(raw[:32]))
    return seen, frozenset(dex_flags(raw[32:])) & seen


def _screen(raw, battle, data):
    rows = tile_rows(raw, data)
    return mask_hud(rows) if battle else rows


def _enemy_shiny(fields, battle):
    """Whether a wild opponent is shiny, or None when the symbol table cannot tell."""
    if battle != 1:
        return False
    # A wild Ditto that Transformed shows its target's DVs. Its own are kept in the backup.
    # A custom symbol table without the Transform symbols falls back to the shown DVs.
    if 'wEnemyBackupDVs' in fields and fields.get('wEnemySubStatus5', b'\0')[0] & 8:
        return shiny_bytes(fields['wEnemyBackupDVs'])
    shown = fields.get('wEnemyMonDVs')
    return None if shown is None else shiny_bytes(shown)


def read_snapshot(memory, data, frame=0, *, cache=True):
    """Decode the observable game state. ``cache`` reuses decoded regions whose bytes are unchanged.

    Snapshot emulator memory (memory_snapshot) also keeps the decoded snapshot until the machine
    next changes, so asking again for the same frame and tables decodes once. Any tick, load or
    write decodes again. The snapshot is frozen, so sharing it is safe.
    """
    memo = getattr(memory, 'snapshot_memo', None) if cache else None
    if memo is None:
        return _decode_snapshot(memory, data, frame, cache)
    return memo(('gen2 snapshot', frame, data), lambda: _decode_snapshot(memory, data, frame, cache))


def _decode_snapshot(memory, data, frame, cache):
    raw = _fields(memory, data)
    region = _region if cache else (lambda name, key, data, build: build())
    number = int.from_bytes
    count = raw['wPartyCount'][0]
    party_raw = raw['wPartyCount'] + raw['wPartySpecies'] + raw['wPartyMons'] + raw['wPartyMonNicknames']
    party = region('party', party_raw, data, lambda: _party(party_raw, data))
    active_box = raw['wCurBox'][0] & 0x7F
    valid = count <= 6 and active_box < 14 and len(party) == count
    active_box = min(active_box, 13)
    boxes_raw = tuple([raw['sBox' if box == active_box else name] for box, name in enumerate(_BOXES)])
    box_counts, stored = region('storage', boxes_raw, data, lambda: _storage(boxes_raw, data, region))
    bag_raw = raw['wNumItems'], raw['wNumBalls'], raw['wNumKeyItems'], raw['wTMsHMs']
    bag, items = region('bag', bag_raw, data, lambda: _bag(bag_raw, data))
    mid = raw['wMapGroup'][0] * 256 + raw['wMapNumber'][0]
    event_flags = region('events', raw['wEventFlags'], data, lambda: raw['wEventFlags'])
    # Only the bytes the rows come from. An object's other bytes move with every step in place.
    structs, placed = raw['wObjectStructs'], raw['wMapObjects']
    objects_raw = (mid, (structs[40::40], structs[41::40], structs[44::40], structs[56::40], structs[57::40]),
                   (placed[1::16], placed[2::16], placed[3::16]), event_flags)
    objects = region('objects', objects_raw, data, lambda: _objects(*objects_raw, data))
    names_raw = raw['wPlayerName'], raw['wRivalName']
    player_name, rival_name = region('names', names_raw, data, lambda: tuple(map(data.text, names_raw)))
    dex_raw = raw['wPokedexSeen'] + raw['wPokedexCaught']
    seen, owned = region('dex', dex_raw, data, lambda: _dex(dex_raw))
    daycare_raw = (raw['wDayCareMan'] + raw['wDayCareLady'] + raw['wBreedMon1'] + raw['wBreedMon1Nickname']
                   + raw['wBreedMon2'] + raw['wBreedMon2Nickname'])
    daycare = region('daycare', daycare_raw, data, lambda: _daycare(daycare_raw, data))
    roamers_raw = raw['wRoamMon1'], raw['wRoamMon2'], raw['wRoamMon3']
    roamers = region('roamers', roamers_raw, data, lambda: _roamers(roamers_raw))
    battle, tilemap = raw['wBattleMode'][0], raw['wTilemap']
    screen_tiles = region('screen', (battle, tilemap), data, lambda: _screen(tilemap, battle, data))
    return Snapshot(frame, mid, raw['wXCoord'][0], raw['wYCoord'][0],
                    player_name, rival_name, party, stored, box_counts, active_box,
                    owned, seen, raw['wJohtoBadges'][0] | (raw['wKantoBadges'][0] << 8), items, dict(bag),
                    number(raw['wMoney'], 'big'), number(raw['wCoins'], 'big'),
                    battle, raw['wEnemyMonSpecies'][0], raw['wEnemyMonLevel'][0],
                    number(raw['wEnemyMonHP'], 'big'), number(raw['wEnemyMonMaxHP'], 'big'),
                    raw['wTrainerClass'][0], raw['wBattleType'][0],
                    (number(raw['wGameTimeHours'], 'big'), raw['wGameTimeMinutes'][0], raw['wGameTimeSeconds'][0]),
                    raw['wHallOfFameCount'][0], event_flags, screen_tiles, objects, valid, data,
                    daycare=daycare, egg_ready=bool(raw['wDayCareMan'][0] & 64),
                    breeding_compatible=bool(raw['wDayCareMan'][0] & 32), roamers=roamers,
                    step_count=raw['wStepCount'][0], happiness_cycle=raw['wHappinessStepCount'][0],
                    enemy_shiny=_enemy_shiny(raw, battle), bug_contest=bool(raw['wStatusFlags2'][0] & 4),
                    script_running=bool(raw['wScriptRunning'][0]), wild_pending=raw['wTempWildMonSpecies'][0],
                    map_music=raw['wMapMusic'][0],
                    farfetchd_position=(raw['wFarfetchdPosition'][0] if 'wFarfetchdPosition' in raw else None),
                    strength=bool(raw['wBikeFlags'][0] & 1), flash=bool(raw['wStatusFlags'][0] & 4),
                    map_width=raw['wMapWidth'][0])
