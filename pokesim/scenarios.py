"""Stuck scenarios: saved moments the player once could not get out of, replayed as regression tests.

A scenario is a folder holding scenario.json and a checkpoint from shortly before a stall, optionally
edited into a harder situation. It passes when the player achieves something again within the budget
without going quiet for too long.

Checkpoints are private game data, so scenario folders live outside the checkout or under data/.
"""
from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field, fields
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import time
import warnings

from pokecore.gen1 import W_BATTLE_MON_HP, W_BATTLE_MON_PP, W_BATTLE_MON_STATUS, W_PLAYER_MON_NUMBER

from . import config
from .cartridges import rom_candidates
from .checkpoints import read_manifest
from .game_data import VARIANT_ENV, current_variant
from .invariants import BATTLE_RELOAD
from .planning.stance import HUNT
from .ram import (PARTY_STRUCT, W_BADGES, W_BAG_ITEMS, W_DEX_OWNED, W_DEX_SEEN, W_EVENT_FLAGS, W_IS_IN_BATTLE, W_MONEY,
                  W_NUM_BAG_ITEMS, W_PARTY_COUNT, W_PARTY_MONS)
from .runtime.battle_clock import ThrowClock, gen1_balls
from .runtime.headless import HeadlessRun
from .runtime.ledger import pokemon_key
from .runtime.reload import FRAMES_PER_SECOND
from .runtime.supervision import CANNOT_END, NEVER_ENDED, Supervisor, battle_key
from .stalls import (FRAMES_PER_GAME_MINUTE as MINUTE, GEN1_HELD_RISE, PROGRESS_EVENTS, StallWatch, collected, held,
                     quiet_sources, run_ended)
from .strategy_data import EVENTS, ITEMS
from .trade.partners import valid as valid_partner
from .yellow import YELLOW_SHA1

STATUS = {'healthy': 0, 'asleep': 3, 'poisoned': 8, 'burned': 16, 'frozen': 32, 'paralyzed': 64}
BAG_CAPACITY = 20


def _bcd(value, size):
    digits = f'{value:0{size * 2}d}'
    return [int(digits[i]) << 4 | int(digits[i + 1]) for i in range(0, size * 2, 2)]


def edit_party(mem, slot, status=None, hp=None, pp=None, moves=None, species=None):
    """hp below 1 is a share of full health, pp is one number or four, moves are up to four move numbers,
    each given its full PP. species is an internal species number. Its types and Pokédex entry follow, its
    stats and nickname stay."""
    base = W_PARTY_MONS + slot * PARTY_STRUCT
    # The active battler is a copy of its party slot, so an edit during battle goes to both.
    active = mem[W_IS_IN_BATTLE] in (1, 2) and mem[W_PLAYER_MON_NUMBER] == slot
    if species is not None:
        from .strategy_data import SPECIES
        # The species list after the party count names each partner too.
        mem[base] = mem[W_PARTY_COUNT + 1 + slot] = species
        mem[base + 5:base + 7] = bytes(SPECIES[species]['types'])
        dex = SPECIES[species]['dex']
        for pokedex in (W_DEX_OWNED, W_DEX_SEEN):
            mem[pokedex + (dex - 1) // 8] |= 1 << (dex - 1) % 8
    if moves is not None:
        from .strategy_data import MOVES
        known = (list(moves) + [0] * 4)[:4]
        mem[base + 8:base + 12] = bytes(known)
        mem[base + 29:base + 33] = bytes(MOVES[move]['pp'] if move else 0 for move in known)
    if status is not None:
        value = STATUS[status] if isinstance(status, str) else status
        mem[base + 4] = value
        if active:
            mem[W_BATTLE_MON_STATUS] = value
    if hp is not None:
        full = mem[base + 0x22] << 8 | mem[base + 0x23]
        value = min(full, max(1, round(full * hp)) if isinstance(hp, float) and hp < 1 else int(hp))
        mem[base + 1], mem[base + 2] = value >> 8, value & 0xFF
        if active:
            mem[W_BATTLE_MON_HP], mem[W_BATTLE_MON_HP + 1] = value >> 8, value & 0xFF
    if pp is not None:
        for index, value in enumerate([pp] * 4 if isinstance(pp, int) else pp):
            # The top two bits count PP Ups and stay as they are.
            if mem[base + 8 + index]:
                mem[base + 29 + index] = mem[base + 29 + index] & 0xC0 | min(value, 0x3F)
                if active:
                    mem[W_BATTLE_MON_PP + index] = mem[base + 29 + index]


def edit_bag(mem, changes):
    """``changes`` is {item name: quantity}. Zero removes the item."""
    count = min(mem[W_NUM_BAG_ITEMS], BAG_CAPACITY)
    bag = [(mem[W_BAG_ITEMS + i * 2], mem[W_BAG_ITEMS + i * 2 + 1]) for i in range(count)]
    for name, quantity in changes.items():
        item = ITEMS[name]
        bag = [entry for entry in bag if entry[0] != item]
        if quantity:
            bag.append((item, min(quantity, 99)))
    if len(bag) > BAG_CAPACITY:
        raise ValueError('The bag holds twenty kinds of item')
    mem[W_NUM_BAG_ITEMS] = len(bag)
    for index, (item, quantity) in enumerate(bag):
        mem[W_BAG_ITEMS + index * 2], mem[W_BAG_ITEMS + index * 2 + 1] = item, quantity
    mem[W_BAG_ITEMS + len(bag) * 2] = 0xFF


def edit_unowned(mem, species):
    """``species`` are Pokédex numbers."""
    for dex in species:
        mem[W_DEX_OWNED + (dex - 1) // 8] &= ~(1 << (dex - 1) % 8) & 0xFF


def edit_story(mem, badges=None, events=()):
    """Hold the first ``badges`` badges, and set story events by name."""
    if badges is not None:
        mem[W_BADGES] = (1 << min(badges, 8)) - 1
    for name in events:
        index = EVENTS[name]
        mem[W_EVENT_FLAGS + index // 8] |= 1 << index % 8


def apply_edits(mem, edits):
    if edits.get('unowned'):
        edit_unowned(mem, edits['unowned'])
    if edits.get('badges') is not None or edits.get('events'):
        edit_story(mem, edits.get('badges'), edits.get('events', ()))
    for change in edits.get('party', ()):
        slots = range(min(mem[W_PARTY_COUNT], 6)) if change['slot'] == 'all' else [change['slot']]
        for slot in slots:
            edit_party(mem, slot, change.get('status'), change.get('hp'), change.get('pp'), change.get('moves'),
                       change.get('species'))
    if edits.get('items'):
        edit_bag(mem, edits['items'])
    if edits.get('money') is not None:
        for index, byte in enumerate(_bcd(min(edits['money'], 999999), 3)):
            mem[W_MONEY + index] = byte


def returned_activities(rows):
    """The step_events.activities with the dojo gift and the fossil the rows name."""
    from .step_events import FOSSILS, activities
    dojo = rows.get('dojo', {}).get('dex', 106)
    item = rows.get('fossil', {}).get('item')
    fossil = next((name for name, (_, held) in FOSSILS.items() if held == item), 'helix')
    return {spec.key: spec for spec in activities(fossil, dojo) if spec.key in rows}


def gen1_returned_events(wanted):
    """step_events.available from a scenario's {activity: choice}. The dojo's choice is the Pokédex number
    of its gift, the fossil's is helix, dome or amber, and the rest take true."""
    from .step_events import FOSSILS, activities
    dojo, fossil = wanted.get('dojo'), wanted.get('fossil')
    specs = {spec.key: spec for spec in activities(fossil if fossil in FOSSILS else 'helix',
                                                   dojo if dojo in (106, 107) else 106)}
    wrong = sorted(key for key, value in wanted.items()
                   if key not in specs or key == 'dojo' and (type(value) is not int or value not in (106, 107))
                   or key == 'fossil' and value not in FOSSILS or key not in ('dojo', 'fossil') and value is not True)
    if wrong:
        raise ValueError(f'Unknown or malformed returned_events: {", ".join(wrong)}')
    return {key: {'dex': specs[key].dex, 'room': specs[key].room, 'item': specs[key].item} for key in wanted}


def gen1_demand(wanted):
    """Collection.set_demand's value from a scenario's {Pokédex number: count}."""
    demand = {}
    for key, count in wanted.items():
        if not str(key).isdigit() or not 1 <= int(key) <= 151 or type(count) is not int or count < 1:
            raise ValueError(f'Malformed peer_demand entry {key!r}: {count!r}')
        demand[int(key)] = count
    return demand


def held_dex(snapshot, dexes):
    """How many Pokémon with these Pokédex numbers a Gen I run holds."""
    from .strategy_data import SPECIES
    stored = snapshot.stored_pokemon
    boxed = [sid for _, sid, _, _ in stored] if stored else [sid for sid, _ in snapshot.boxed_pokemon]
    return sum(SPECIES.get(sid, {}).get('dex') in dexes for sid in [mon.species for mon in snapshot.party] + boxed)


GEN2_EDITS = ('party', 'money', 'unowned', 'clock', 'boxes', 'tower', 'returned', 'events', 'machines')
GEN2_PARTY = {'moves': 2, 'pp': 23, 'status': 32, 'hp': 34, 'max_hp': 36}
# A box is its count, a species list of 20 and a terminator, then the structs, trainer names and nicknames.
BOX_SPECIES, BOX_STRUCTS = 1, 22


def _gen2_write(memory, symbols, name, values, offset=0):
    """WRAM, VRAM and cartridge RAM take the symbol's bank."""
    bank, start = symbols[name]
    for index, value in enumerate(values):
        address = start + offset + index
        if 0x8000 <= address < 0xE000:
            memory[bank, address] = value
        else:
            memory[address] = value


def gen2_edit_party(run, slot, status=None, hp=None, pp=None):
    """As :func:`edit_party`."""
    from pokecore.gen2.ram import Memory
    from pokecore.gen2.state import PARTY_STRUCT as STRUCT
    memory, symbols = run.pb.memory, run.data.symbols
    mem = Memory(memory, run.data)
    base = slot * STRUCT
    at = lambda field, size=1: mem.read('wPartyMon1', size, base + GEN2_PARTY[field])  # noqa: E731
    write = lambda field, values, extra=0: _gen2_write(memory, symbols, 'wPartyMon1', values, base + GEN2_PARTY[field] + extra)  # noqa: E731
    active = mem.byte('wBattleMode') in (1, 2) and mem.byte('wCurBattleMon') == slot
    if status is not None:
        value = STATUS[status] if isinstance(status, str) else status
        write('status', [value])
        if active:
            _gen2_write(memory, symbols, 'wBattleMonStatus', [value])
    if hp is not None:
        full = int.from_bytes(at('max_hp', 2), 'big')
        value = min(full, max(1, round(full * hp)) if isinstance(hp, float) and hp < 1 else int(hp))
        write('hp', [value >> 8, value & 0xFF])
        if active:
            _gen2_write(memory, symbols, 'wBattleMonHP', [value >> 8, value & 0xFF])
    if pp is not None:
        moves = at('moves', 4)
        for index, value in enumerate([pp] * 4 if isinstance(pp, int) else pp):
            # The top two bits count PP Ups and stay as they are.
            if moves[index]:
                byte = at('pp', 4)[index] & 0xC0 | min(value, 0x3F)
                write('pp', [byte], index)
                if active:
                    _gen2_write(memory, symbols, 'wBattleMonPP', [byte], index)


def gen2_unown(run, species):
    """Clears the run's history too, or the player would not hunt them again."""
    from pokecore.gen2.ram import Memory
    caught = bytearray(Memory(run.pb.memory, run.data).read('wPokedexCaught', 32))
    for dex in species:
        caught[(dex - 1) // 8] &= ~(1 << (dex - 1) % 8) & 0xFF
    _gen2_write(run.pb.memory, run.data.symbols, 'wPokedexCaught', caught)
    if isinstance(run.history, dict):
        run.history['owned'] = [dex for dex in run.history.get('owned', ()) if dex not in set(species)]


def gen2_clock(run, hour, weekday=None):
    """Run the cartridge clock forward to the next ``hour`` o'clock, on ``weekday`` when one is named.
    Never back, which Gen II reads as a clock reset."""
    from pokecore.gen2.clock import clock_elapsed, follow_game_time
    from pokecore.gen2.state import WEEKDAYS, read_clock
    now = read_clock(run.pb.memory, run.game)
    hours = (hour - now['hours']) % 24
    days = 0 if weekday is None else (WEEKDAYS.index(weekday) - (now['day'] + (now['hours'] + hours) // 24)) % 7
    if not hours and not days:
        return
    seconds = (days * 24 + hours) * 3600 - now['minutes'] * 60 - now['seconds']
    run.clock = follow_game_time(run.pb, clock_elapsed(run.pb) + seconds)


def gen2_fill_boxes(run, box, slot):
    """Fill every free slot with copies of the Pokémon at ``box``, ``slot``, both from 0."""
    from pokecore.gen2.ram import Memory
    from pokecore.gen2.state import BOX_CAPACITY, BOX_COUNT, BOX_SIZE, BOX_STRUCT, NAME_LENGTH, box_symbol, read_box_counts
    memory, symbols = run.pb.memory, run.data.symbols
    mem = Memory(memory, run.data)
    counts, active = read_box_counts(memory, run.game)
    source = mem.read(box_symbol(box, active), BOX_SIZE)
    if slot >= counts[box]:
        raise ValueError(f'Box {box} has no Pokémon at slot {slot}')
    trainers, names = BOX_STRUCTS + BOX_STRUCT * BOX_CAPACITY, BOX_STRUCTS + (BOX_STRUCT + NAME_LENGTH) * BOX_CAPACITY
    parts = ((BOX_SPECIES, 1), (BOX_STRUCTS, BOX_STRUCT), (trainers, NAME_LENGTH), (names, NAME_LENGTH))
    for target in range(BOX_COUNT):
        name = box_symbol(target, active)
        for position in range(counts[target], BOX_CAPACITY):
            for start, size in parts:
                _gen2_write(memory, symbols, name, source[start + slot * size:start + (slot + 1) * size], start + position * size)
        _gen2_write(memory, symbols, name, [BOX_CAPACITY], 0)
        _gen2_write(memory, symbols, name, [0xFF], BOX_SPECIES + BOX_CAPACITY)


def gen2_tower(run, rested=False, first=False):
    """``rested`` forgets the Battle Tower's level cap rests, ``first`` its finished challenge."""
    from .gen2.standdown import monitor
    from .planning.monitor import STOOD_DOWN
    policy = run.policy
    if rested:
        tracker = monitor(policy)
        for key in [key for key in policy.monitor_tables.get(STOOD_DOWN) or {} if key.startswith('tower:')]:
            tracker.clear(key)
    if first:
        policy.completed.pop('tower', None)
        policy.collection.pop('tower_result', None)
        policy.collection.pop('tower_day', None)


def gen2_events(run, names):
    from pokecore.gen2.resets import write_flag
    for name in names:
        write_flag(run.pb.memory, run.data, name, True)


def gen2_machines(run, counts):
    """``counts`` is such as {"HM05": 1}. The pocket holds TM01 to TM50, then HM01 to HM07."""
    for name, count in counts.items():
        kind, number = name[:2], int(name[2:])
        if kind not in ('TM', 'HM') or not 1 <= number <= (50 if kind == 'TM' else 7):
            raise ValueError(f'{name} is not a Gen II TM or HM')
        _gen2_write(run.pb.memory, run.data.symbols, 'wTMsHMs', [count], number - 1 + (50 if kind == 'HM' else 0))


def check_gen2_edits(edits):
    unknown = sorted(set(edits) - set(GEN2_EDITS))
    if unknown:
        raise ValueError(f'Gen II scenarios cannot edit {", ".join(unknown)}')


def apply_gen2_edits(run, edits, reload=False):
    """A reload keeps the clock it reached, so the clock edit is not repeated."""
    check_gen2_edits(edits)
    from pokecore.gen2.ram import Memory
    for change in edits.get('party', ()):
        count = min(Memory(run.pb.memory, run.data).byte('wPartyCount'), 6)
        for slot in range(count) if change['slot'] == 'all' else [change['slot']]:
            gen2_edit_party(run, slot, change.get('status'), change.get('hp'), change.get('pp'))
    if edits.get('money') is not None:
        _gen2_write(run.pb.memory, run.data.symbols, 'wMoney', min(edits['money'], 999999).to_bytes(3, 'big'))
    if edits.get('unowned'):
        gen2_unown(run, edits['unowned'])
    if edits.get('clock') and not reload:
        gen2_clock(run, edits['clock']['hour'], edits['clock'].get('weekday'))
    if edits.get('boxes'):
        gen2_fill_boxes(run, *edits['boxes']['fill'])
    if edits.get('tower'):
        gen2_tower(run, edits['tower'].get('rested', False), edits['tower'].get('first', False))
    if edits.get('events'):
        gen2_events(run, edits['events'])
    if edits.get('machines'):
        gen2_machines(run, edits['machines'])
    open_returns(run, edits)


def open_returns(run, edits):
    """Open a claim for each legendary (returned) and Gen I walking event (returned_events) a scenario says
    came back.

    Each store observe reads the returns from the claims ledger, not from the save or the policy, so they
    must be opened there. A reload to the checkpoint goes back to before any catch, so it opens them again.
    """
    from . import legendary_returns, return_claims, step_events
    from .progress_events import frame
    from .state import claims as ledger, kv
    wanted = edits.get('returned_events') or {}
    if not wanted and not edits.get('returned'):
        return
    now = frame(run.store)
    with run.store.transaction() as db:
        for dex in edits.get('returned') or ():
            ledger.put(db, return_claims.SOURCE, str(int(dex)), ledger.OPEN, frame=now, species=int(dex))
        for key, row in gen1_returned_events(wanted).items():
            return_claims.mark(db, key, ledger.OPEN, now, row['dex'])
        if wanted:
            value = kv.get(db, step_events.KEY) or {'clocks': {}}
            total = (kv.get(db, legendary_returns.STEPS) or {}).get('total', 0)
            fossil, dojo = wanted.get('fossil', 'helix'), wanted.get('dojo', 106)
            for key in wanted:
                clock = value['clocks'].get(key) or step_events.new_clock(total, config.EVENT_RETURN_STEPS)
                value['clocks'][key] = {**clock, 'choice': fossil, 'dojo': dojo}
            kv.put(db, step_events.KEY, value)


@dataclass
class Scenario:
    folder: Path
    name: str
    checkpoint: Path
    description: str = ''
    edits: dict = field(default_factory=dict)
    budget_game_minutes: int = 240
    max_quiet_game_minutes: int = 90
    max_reloads: int = 2
    # An event type or mark that must happen, such as badge or champion. The marks are owned, learned,
    # flash, stand_down and repeat, in Gen II also timed_hunt, rung, legend, turn and experience, and in
    # Gen I also fly, event_return and demand. A colon and a detail name one, as in owned:61, legend:249,
    # event_return:dojo, demand:26, stand_down:tower:room or repeat:battle cannot end.
    until: str | None = None
    # Game minutes to keep playing after ``until``, in which ``then`` must happen if it is set.
    after_game_minutes: int = 0
    then: str | None = None
    fallback: Path | None = None      # an unedited save the second reload goes to, as the League entry save is
    seed: int = 7
    # Frames to idle once the save loads. The game's random numbers follow the frame and the divider timer,
    # so an idle plays the same save with other in-game luck.
    idle_frames: int = 0
    # Trainer ids of linked adventures whose Pokémon the run may release (trade/partners.py).
    trade_partners: list = field(default_factory=list)
    # Run attempts the battle stance must make. A run that meets fewer battles it cannot catch from owes
    # one for each.
    min_flees: int = 0
    # Goal changes the run may make in any 60 game minutes, since trading one goal for another and back
    # passes the quiet check. A healthy replay stays under 84. None leaves it unchecked.
    max_goal_switches_per_hour: int | None = 120
    # Game minutes a goal may hold in one stretch, by goal key. A goal not named here is unchecked.
    max_goal_game_minutes: dict = field(default_factory=dict)
    # Times the party may change order with the same members in it (PartyOrder). None leaves it unchecked.
    max_party_reorders: int | None = None

    @classmethod
    def load(cls, folder):
        folder = Path(folder)
        data = json.loads((folder / 'scenario.json').read_text(encoding='utf-8'))
        checkpoint = (folder / data.pop('checkpoint', 'start.state')).resolve()
        if data.get('fallback'):
            data['fallback'] = (folder / data['fallback']).resolve()
        # Every checkout shares the scenarios, so an older one must load a key a newer one added.
        known = {f.name for f in fields(cls)}
        for key in sorted(set(data) - known):
            warnings.warn(f'{folder.name}: scenario.json key {key!r} is not known here and is ignored', stacklevel=2)
            data.pop(key)
        return cls(folder=folder, name=data.pop('name', folder.name), checkpoint=checkpoint, **data)


def discover(root):
    root = Path(root)
    return [Scenario.load(path.parent) for path in sorted(root.glob('**/scenario.json'))] if root.is_dir() else []


def cartridge(checkpoint):
    """(generation, ROM SHA-1) from the checkpoint's manifest."""
    metadata = read_manifest(Path(checkpoint).with_suffix('.json'))
    return (2 if metadata.get('generation') == 2 else 1), metadata.get('rom_sha1')


_HASHES = {}


def find_rom(sha1, roms):
    for path in roms:
        path = Path(path)
        if not path.is_file():
            continue
        key = (path.resolve(), path.stat().st_mtime_ns)
        if key not in _HASHES:
            _HASHES[key] = hashlib.sha1(path.read_bytes()).hexdigest()
        if _HASHES[key] == sha1:
            return path
    return None


def gen2_data_root(environ=None):
    environ = os.environ if environ is None else environ
    if environ.get('GEN2_DATA_DIR'):
        return Path(environ['GEN2_DATA_DIR'])
    from .game_data import directory
    return directory()


class PlannerMarks:
    """Marks both generations share.

    A Pokédex entry counts once it holds on two snapshots in a row, as half-written RAM can show one for
    a frame. ``loop`` names a goal that stood down more than three times in a row.
    """

    def passed(self, reached):
        """Whether a goal run ended (stalls.run_ended), or the race passed a checkpoint that no race of the run passed
        before, since a reload passes some again. The first look, and the first after a reload, only sets the mark."""
        passed = reached is not None and self.checkpoint is not None and reached > self.raced
        self.checkpoint = reached
        if reached is not None:
            self.raced = max(self.raced, reached)
        return run_ended(self, self.run.policy) or passed

    def reset_marks(self):
        self.entries, self.unconfirmed = None, frozenset()
        self.stood = dict(self.stand_downs())
        self.streak, self.loop = (None, 0), None
        self.party_moves = None

    def stand_downs(self):
        """{goal key: retry time}."""
        raise NotImplementedError

    def move_name(self, move):
        """In upper case with underscores, as a scenario's ``learned:`` mark spells it."""
        raise NotImplementedError

    def learned_marks(self, snapshot):
        """A party whose members changed since the last look gives no mark, since new members bring their moves."""
        if snapshot is None or not snapshot.valid or not snapshot.started:
            return []
        party = [(mon.species, frozenset(move for move in getattr(mon, 'moves', ()) if move))
                 for mon in getattr(snapshot, 'party', ())]
        before, self.party_moves = self.party_moves, party
        if before is None or [species for species, _ in before] != [species for species, _ in party]:
            return []
        found = []
        for (species, had), (_, moves) in zip(before, party):
            for move in sorted(moves - had):
                name = self.move_name(move)
                found.append(('learned', name, f'Pokémon #{species} learned {name}'))
        return found

    def shared_marks(self, snapshot):
        found = []
        if snapshot is not None and getattr(snapshot, 'valid', True) and getattr(snapshot, 'started', True):
            owned = frozenset(snapshot.owned)
            if self.entries is None:
                self.entries = owned
            for dex in sorted(owned & self.unconfirmed - self.entries):
                found.append(('owned', str(dex), f'Pokédex entry {dex} gained'))
                self.entries |= {dex}
            self.unconfirmed = owned - self.entries
        stood = dict(self.stand_downs())
        for key in sorted(key for key, when in stood.items() if self.stood.get(key) != when):
            found.append(('stand_down', key, f'{key} stood down'))
            count = self.streak[1] + 1 if self.streak[0] == key else 1
            self.streak = (key, count)
            if count > 3 and self.loop is None:
                self.loop = f'{key} stood down {count} times in a row'
        self.stood = stood
        return found


def run_watch(run):
    """The stall watch of an offline run, which reads its quiet as a live worker's does (stalls.quiet_sources)."""
    exempt, settled = quiet_sources(lambda: getattr(run, 'store', None))
    watch = StallWatch(exempt=exempt, settled=settled)
    watch.progress(getattr(run, 'frame', 0), 0)
    return watch


class Gen1Watch(PlannerMarks):
    """Progress as the Gen I application counts it: any achievement (Supervisor.progressed). Unlike live, a
    lost boss fight keeps its credit. A journal entry alone restarts nothing.

    A Kanto Marathon checkpoint counts too, since the race runs longer than a scenario's quiet window and
    earns nothing else.
    """

    def __init__(self, run):
        self.run = run
        # The bests and the race's checkpoints stay across a reload, so a replay is not progress.
        self.supervisor, self.reasons = Supervisor(), []
        self.clock = run_watch(run)
        self.raced = 0
        self.reset()

    def reset(self):
        """After a reload."""
        self.supervisor.achievements.restored()
        self.previous, self.checkpoint = None, None
        self.throws = ThrowClock()
        self.counts, self.rising = None, {}
        # (map, whether it was dark) at the last look.
        self.dark = None
        self.flights_seen = getattr(self.run.policy, 'flights', 0)
        self.reset_marks()

    def race_checkpoint(self):
        """None outside a race."""
        project = getattr(getattr(self.run.policy, 'collection', None), 'project', None) or {}
        return project.get('checkpoint') if project.get('method') == 'marathon' else None

    def stand_downs(self):
        director = getattr(getattr(self.run.policy, 'collection', None), 'director', None)
        return director.monitor.stood_down() if director is not None else {}

    def marks(self, snapshot=None):
        """What the planner just did, as (kind, detail, title) rows."""
        return (self.store_marks(snapshot) + self.flash_marks(snapshot) + self.fly_marks() + self.learned_marks(snapshot)
                + self.shared_marks(snapshot))

    def move_name(self, move):
        from .strategy_data import MOVES
        return MOVES.get(move, {}).get('name', str(move))

    def fly_marks(self):
        flights, town = getattr(self.run.policy, 'flights', 0), getattr(self.run.policy, 'flown', None)
        # A reload starts the policy's count again, so any change to a nonzero count is a new flight.
        found = [('fly', town, f'Flew to {town}')] if flights and flights != self.flights_seen else []
        self.flights_seen = flights
        return found

    def flash_marks(self, snapshot):
        """``dark`` must turn off on the same map, since walking out of the cave clears it too."""
        if snapshot is None or not snapshot.valid or not snapshot.started:
            return []
        dark = (getattr(snapshot, 'map', None), getattr(snapshot, 'dark', False))
        found = ([('flash', snapshot.map_name, f'Lit {snapshot.map_name} with Flash')]
                 if self.dark == (dark[0], True) and not dark[1] else [])
        self.dark = dark
        return found

    def store_marks(self, snapshot):
        """The event_return and demand marks.

        An event counts as in step_events.observe, once a done flag is set and the run holds more than at
        the first look. The dojo counts only the gift the return offers. A count must hold on two looks in
        a row.
        """
        collection = getattr(self.run.policy, 'collection', None)
        rows = getattr(collection, 'returned_events', None) or {}
        demand = collection.demand() if hasattr(collection, 'demand') else {}
        if snapshot is None or not snapshot.valid or not snapshot.started or not rows and not demand:
            return []
        from .step_events import population, read
        counts, waiting = {}, set()
        for key, spec in returned_activities(rows).items():
            counts['event_return', key] = population(snapshot, spec) if spec.item else held_dex(snapshot, (spec.dex,))
            if not any(read(self.run.pb.memory, bit) for bit in spec.done):
                waiting.add(('event_return', key))
        for dex in demand:
            counts['demand', str(dex)] = held_dex(snapshot, (dex,))
        if self.counts is None:
            self.counts = {}
        for key, count in counts.items():
            self.counts.setdefault(key, count)
        rising = {key: count for key, count in counts.items() if count > self.counts[key] and key not in waiting}
        found = sorted(key for key, count in rising.items() if self.rising.get(key) == count)
        self.rising = rising
        for key in found:
            self.counts[key] = rising[key]
        return [(kind, detail, f'Completed the returned {detail} event' if kind == 'event_return'
                 else f'One more of Pokédex {detail} for another adventure') for kind, detail in found]

    def observe(self, snapshot):
        events, self.run.events = self.run.events, []
        memory = self.run.memory
        self.reasons = self.supervisor.progressed(snapshot, len(memory.seen_maps), memory.championships,
                                                  held(snapshot) if GEN1_HELD_RISE else None)
        earned = bool(self.reasons)
        if self.passed(self.race_checkpoint()):
            earned = True
        if earned:
            self.clock.progress(getattr(self.run, 'frame', 0), 0)
        self.previous = snapshot
        return [(event.type, event.title) for event in events if event.type in PROGRESS_EVENTS], earned

    def battle_clock(self, snapshot, since, frame):
        """The frame the hung-battle clock counts from, or None outside battle. A ball thrown restarts it."""
        self.throws.look(snapshot, frame, gen1_balls)
        return self.throws.since(since or frame) if snapshot.in_battle and snapshot.started else None

    def hopeless(self, snapshot):
        return self.run.policy.hopeless_battle(snapshot)

    def in_league(self, snapshot):
        return False


class Gen2Watch(PlannerMarks):
    """Progress as the Gen II runtime counts it: Supervisor.progressed, stalls.collected and a Johto Marathon
    checkpoint. Unlike live, a lost boss fight keeps its credit. A ``gained`` entry alone restarts nothing."""

    def __init__(self, run):
        self.run = run
        history = run.history
        self.maps, self.owned = set(history.get('maps', ())), set(history.get('owned', ()))
        self.badges, self.league = history.get('badges', 0), history.get('league', 0)
        # The bests and the race's checkpoints stay across a reload, so a replay is not progress.
        self.supervisor, self.reasons = Supervisor(), []
        self.clock = run_watch(run)
        self.raced = 0
        self.reset()

    def reset(self):
        """After a reload."""
        self.previous, self.opponents, self.checkpoint = None, set(), None
        self.throws = ThrowClock()
        policy = getattr(self.run, 'policy', None)
        collection = getattr(policy, 'collection', {})
        self.rung, self.timed = getattr(policy, 'ladder_rung', None), None
        self.collection = collection
        self.fought = None
        self.lit = None
        self.turn = None
        self.reset_marks()

    def stand_downs(self):
        policy = getattr(self.run, 'policy', None)
        return (getattr(policy, 'monitor_tables', None) or {}).get('stood_down') or {}

    def marks(self, snapshot=None):
        """What the planner just did, as (kind, detail, title) rows. These are not progress."""
        policy = self.run.policy
        found = self.legend_marks(snapshot) + self.flash_marks(snapshot) + self.turn_marks(snapshot)
        rung = getattr(policy, 'ladder_rung', None)
        if rung != self.rung and rung is not None:
            found.append(('rung', rung, f'The ladder picked {rung}'))
        self.rung = rung
        target = policy.collection.get('target') or {}
        timed = (target.get('species'), target.get('time')) if target.get('time') not in (None, 'any') else None
        if timed and timed != self.timed:
            name = self.run.data.species.get(timed[0], {}).get('name', timed[0])
            found.append(('timed_hunt', str(timed[0]), f'Hunting {name} in the {timed[1]}'))
        self.timed = timed
        return found + self.learned_marks(snapshot) + self.shared_marks(snapshot)

    def move_name(self, move):
        return self.run.data.moves.get(move, {}).get('constant', str(move))

    def legend_marks(self, snapshot):
        """The script sets a static legendary's fought flag as the battle starts. A returned one is already in
        the Pokédex, so no owned mark shows the trip."""
        if snapshot is None or not snapshot.valid or not snapshot.started:
            return []
        from .gen2.returns import STATICS
        events = self.run.data.events
        fought = {dex for dex, (_, (flag, _)) in STATICS.items() if flag in events and snapshot.event(flag)}
        found = [] if self.fought is None else [
            ('legend', str(dex), f'Met {self.run.data.species[dex]["name"]}') for dex in sorted(fought - self.fought)]
        self.fought = fought
        return found

    def turn_marks(self, snapshot):
        """A turn passes when the foe's HP, the party's HP, PP or status, or the bag changes in a battle, or it ends."""
        before = self.turn
        if snapshot is None or not snapshot.valid or not snapshot.started:
            self.turn = None
            return []
        turn = getattr(snapshot, 'in_battle', 0) and (
            snapshot.enemy_species, snapshot.enemy_hp, snapshot.items,
            tuple((mon.species, mon.hp, tuple(mon.pp), mon.status) for mon in snapshot.party)) or None
        self.turn = turn
        return [] if before is None or before == turn else [('turn', None, 'A battle turn passed')]

    def flash_marks(self, snapshot):
        """A PALETTE_DARK map whose snapshot turns ``flash`` on. One already lit at the first look is no mark."""
        if not getattr(self.run.data, 'maps', None) or snapshot is None or not snapshot.valid or not snapshot.started:
            return []
        from .gen2.flash import dark
        lit = dark(self.run.data, snapshot.map) and snapshot.flash
        found = [('flash', snapshot.map_name, f'Lit {snapshot.map_name} with Flash')] if lit and self.lit is False else []
        self.lit = lit
        return found

    def observe(self, snapshot):
        if not snapshot.valid or not snapshot.started:
            self.reasons = []
            return [], False
        data, gained, policy = self.run.data, [], getattr(self.run, 'policy', None)
        if snapshot.map not in self.maps:
            self.maps.add(snapshot.map)
            gained.append(('map', f'Arrived at {snapshot.map_name}'))
        for dex in sorted(snapshot.owned - self.owned):
            self.owned.add(dex)
            gained.append(('catch', f'{data.species[dex]["name"]} joined the Pokédex'))
        if snapshot.badges & ~self.badges:
            self.badges |= snapshot.badges
            gained.append(('badge', 'Earned a badge'))
        if snapshot.hall_of_fame_count > self.league:
            self.league = snapshot.hall_of_fame_count
            gained.append(('champion', f'Champion! League victory #{snapshot.hall_of_fame_count}'))
        previous = {pokemon_key(mon): mon for mon in (self.previous.party if self.previous else ())}
        for mon in snapshot.party:
            old = previous.get(pokemon_key(mon))
            if old and mon.level > old.level and not mon.egg:
                gained.append(('level', f'{mon.nick} grew to level {mon.level}'))
        gained += self.trainee_gain(policy, snapshot, previous)
        self.reasons = self.supervisor.progressed(snapshot, len(self.maps), self.league)
        earned = bool(self.reasons)
        from .gen2.postgame import tail
        if self.supervisor.achievements.credit(collected(self.previous, snapshot, lambda mon: tail(data, mon),
                                                         getattr(policy, 'demand', None) or {})):
            earned = True
        if policy is not None:
            from .gen2 import marathon
            if self.passed(marathon.checkpoint(policy)):
                earned = True
        if earned:
            self.clock.progress(getattr(self.run, 'frame', 0), 0)
        self.previous = snapshot
        return gained, earned

    @staticmethod
    def trainee_gain(policy, snapshot, previous):
        """The experience mark. Only the training project's trainee counts."""
        if not (getattr(policy, 'collection', None) or {}).get('training'):
            return []
        from .gen2.training import trainee_index
        slot = trainee_index(policy, snapshot)
        if slot is None:
            return []
        mon = snapshot.party[slot]
        old = previous.get(pokemon_key(mon))
        if old is None or mon.experience <= old.experience:
            return []
        return [('experience', f'{mon.nick} gained {mon.experience - old.experience} experience')]

    def battle_clock(self, snapshot, since, frame):
        """Restarts each time a new opposing Pokémon enters or a ball is thrown, as the runtime's clock does."""
        from .gen2.ledger import balls
        self.throws.look(snapshot, frame, balls)
        if not snapshot.in_battle or not snapshot.started:
            self.opponents = set()
            return None
        opponent = (snapshot.enemy_species, snapshot.enemy_level)
        if since is None or opponent not in self.opponents:
            since = frame
            self.opponents.add(opponent)
        return self.throws.since(since)

    def hopeless(self, snapshot):
        return self.run.policy.hopeless_battle(snapshot)

    def in_league(self, snapshot):
        return self.run.policy.in_league(snapshot)


def open_run(scenario, rom=None):
    """(run, watch). ``rom`` is a file or a list of files to choose from."""
    generation, sha1 = cartridge(scenario.checkpoint)
    roms = [rom] if isinstance(rom, (str, Path)) else list(rom or ()) or rom_candidates()
    path = find_rom(sha1, roms)
    if path is None:
        raise FileNotFoundError(f'No cartridge with SHA-1 {sha1} for {scenario.name}')
    partners = frozenset(value for value in scenario.trade_partners if valid_partner(value))
    if generation == 2:
        check_gen2_edits(scenario.edits)
    else:
        # Refuses a bad edit before the cartridge boots.
        gen1_returned_events(scenario.edits.get('returned_events') or {})
        demand = gen1_demand(scenario.edits.get('peer_demand') or {})
    run = HeadlessRun(path, scenario.checkpoint, scenario.seed, rng=random.Random(scenario.seed),
                      data_root=gen2_data_root() if generation == 2 else None)
    run.policy.trade_partners = lambda: partners
    if generation == 2:
        try:
            apply_gen2_edits(run, scenario.edits)
        except Exception:
            run.stop()
            raise
        return run, Gen2Watch(run)
    apply_edits(run.pb.memory, scenario.edits)
    open_returns(run, scenario.edits)
    if demand:
        run.policy.collection.set_demand(demand)
    return run, Gen1Watch(run)


HOUR = 60 * MINUTE


class GoalChurn:
    """Counts goal changes per game hour, and the most in any 60 game minutes."""

    def __init__(self, start):
        self.start, self.key, self.seen, self.since = start, None, False, start
        self.recent, self.hours, self.worst = deque(), Counter(), 0

    def look(self, policy, frame):
        """The changes in the last 60 game minutes. ``since`` is the frame the goal took over."""
        key = getattr(getattr(policy, 'goal', None), 'key', None)
        if key != self.key:
            if self.seen:
                self.recent.append(frame)
                self.hours[(frame - self.start) // HOUR] += 1
            self.key, self.seen, self.since = key, True, frame
        while self.recent and self.recent[0] <= frame - HOUR:
            self.recent.popleft()
        self.worst = max(self.worst, len(self.recent))
        return len(self.recent)

    def report(self, frame):
        hours = -(-(frame - self.start) // HOUR)
        return {'per_hour': [self.hours[hour] for hour in range(hours)], 'worst_hour': self.worst}


class PartyOrder:
    """Counts order changes with the same members, outside battle. A join, a leave or a level up is none."""

    def __init__(self):
        self.order, self.changes = None, 0

    def look(self, snapshot):
        if not snapshot.started or snapshot.in_battle:
            return self.changes
        order = tuple((mon.species, mon.level) for mon in snapshot.party)
        if self.order is not None and order != self.order and sorted(order) == sorted(self.order):
            self.changes += 1
        self.order = order
        return self.changes


def matches(wanted, kind, detail):
    """``wanted`` is a kind, or kind:detail."""
    if not wanted:
        return False
    name, _, value = wanted.partition(':')
    return kind == name and (not value or detail == value)


def wild_dex(generation, snapshot):
    if generation == 2:
        return snapshot.enemy_species
    from .strategy_data import SPECIES
    return SPECIES.get(snapshot.enemy_species, {}).get('dex')


def gen1_variant(scenario):
    """'red', 'yellow', or None for Gen II, which loads its data per run."""
    generation, sha1 = cartridge(scenario.checkpoint)
    return None if generation == 2 else 'yellow' if sha1 == YELLOW_SHA1 else 'red'


def play(scenario, rom=None, progress=None):
    """The Gen I policy reads its game data once at import, so a Yellow scenario in a Red process, or the
    reverse, replays in a fresh interpreter."""
    variant = gen1_variant(scenario)
    if variant is not None and variant != current_variant():
        return _play_elsewhere(scenario, rom, variant)
    run, watch = open_run(scenario, rom)
    read = run.read
    try:
        if scenario.idle_frames:
            run.tick(scenario.idle_frames)
        start = run.frame
        clock = watch.clock
        clock.progress(start, 0)
        budget = scenario.budget_game_minutes * MINUTE
        battle_frame = None
        worst, reloads, achieved, failure, reached = 0, 0, [], None, scenario.until is None
        end, reached_frame, followed, followed_frame = start + budget, None, scenario.then is None, None
        marks = getattr(watch, 'marks', None)
        # The wild battles min_flees asks the run to leave: met under a hunt goal, against anything but an
        # ``owned:`` target. A battle under any other goal, or already under way at the checkpoint, owes none.
        name, _, value = (scenario.until or '').partition(':')
        target = int(value) if name == 'owned' and value.isdigit() else None
        others, foe, hunted = 0, None, None
        churn, churn_limit = GoalChurn(start), scenario.max_goal_switches_per_hour
        party = PartyOrder()
        invariants = run.invariants
        while run.frame < end:
            snapshot = read()
            if snapshot.in_battle == 1:
                if hunted is None:
                    # run.policy.goal has no default, so a renamed one stops the replay.
                    hunted = getattr(run.policy.goal, 'kind', None) == HUNT
                foe = wild_dex(run.generation, snapshot)
            else:
                others += bool(hunted) and foe != target
                foe, hunted = None, None
            gained, _ = watch.observe(snapshot)
            if run.generation == 2 and snapshot.started and run.waiting(snapshot):
                clock.progress(run.frame, 0)
            for kind, title in gained:
                achieved.append({'minute': (run.frame - start) // MINUTE, 'type': kind, 'title': title})
                if progress:
                    progress(f'{scenario.name}: {achieved[-1]["minute"]}m {title}')
            seen = [(kind, None, title) for kind, title in gained] + (marks(snapshot) if marks else [])
            if reached and not followed and any(matches(scenario.then, kind, detail) for kind, detail, _ in seen):
                followed, followed_frame = True, run.frame - start
                if progress:
                    progress(f'{scenario.name}: {scenario.then} followed at frame {followed_frame}')
            if not reached and any(matches(scenario.until, kind, detail) for kind, detail, _ in seen):
                reached, reached_frame = True, run.frame - start
                if progress:
                    progress(f'{scenario.name}: reached {scenario.until} at frame {reached_frame}')
                if not scenario.after_game_minutes:
                    break
                end = run.frame + scenario.after_game_minutes * MINUTE
            if getattr(watch, 'loop', None):
                failure = f'a retry loop: {watch.loop}'
                break
            switches = churn.look(run.policy, run.frame)
            if churn_limit is not None and switches > churn_limit:
                failure = f'{switches} goal changes in 60 game minutes, more than {churn_limit}'
                break
            held = scenario.max_goal_game_minutes.get(churn.key)
            if held is not None and run.frame - churn.since >= held * MINUTE:
                failure = f'{churn.key} held for {held} game minutes in one stretch'
                break
            reorders = party.look(snapshot)
            if scenario.max_party_reorders is not None and reorders > scenario.max_party_reorders:
                failure = f'the party order changed {reorders} times, more than {scenario.max_party_reorders}'
                break
            if invariants.tripped:
                kind = next(iter(invariants.tripped))
                failure = f'{kind}: {invariants.tripped[kind]}'
                break
            battle_frame = watch.battle_clock(snapshot, battle_frame, run.frame)
            quiet = clock.counted(run.frame)
            worst = max(worst, quiet)
            if quiet >= scenario.max_quiet_game_minutes * MINUTE:
                failure = f'nothing achieved for {scenario.max_quiet_game_minutes} game minutes'
                break
            # As in both live guards, the timeout comes before the question whether the battle can end.
            timed_out = bool(battle_frame) and run.frame - battle_frame > config.BATTLE_TIMEOUT_SECONDS * FRAMES_PER_SECOND
            hopeless = battle_frame is not None and not timed_out and watch.hopeless(snapshot)
            if battle_frame and (timed_out or hopeless):
                # As the application does: reload a save from before the battle, then the League entry save, or
                # that one at once when a Gen II League battle cannot be won. A reload that would only bring
                # the same battle back is a hold (Supervisor.climb), so the replay ends with a repeat mark.
                why = CANNOT_END if hopeless else NEVER_ENDED
                fallback = scenario.fallback and (reloads >= 1 or hopeless and watch.in_league(snapshot))
                save = scenario.fallback if fallback else scenario.checkpoint
                rung = watch.supervisor.climb(why, lambda: False, battle=lambda: battle_key(snapshot), save=str(save))
                if rung.repeat:
                    if reached and matches(scenario.then, 'repeat', why):
                        followed, followed_frame = True, run.frame - start
                    elif not reached and matches(scenario.until, 'repeat', why):
                        reached, reached_frame = True, run.frame - start
                    else:
                        failure = f'{why} after a reload that brought the same battle back'
                    break
                reloads += 1
                if reloads > scenario.max_reloads:
                    failure = f'a battle could not end after {scenario.max_reloads} reloads'
                    break
                if fallback:
                    run.reload(scenario.fallback, why)
                    if run.generation == 2:
                        from .gen2.collection import call_off_league, league_restarted
                        if league_restarted(run.policy, snapshot):
                            call_off_league(run.policy)
                else:
                    run.reload(scenario.checkpoint, why)
                    if run.generation == 1:
                        apply_edits(run.pb.memory, scenario.edits)
                        open_returns(run, scenario.edits)
                    else:
                        apply_gen2_edits(run, scenario.edits, reload=True)
                watch.supervisor.loaded(rung)
                watch.reset()
                # The checkpoint's party order is no swap the run made.
                party.order = None
                invariants.quiet.climbed(run.frame, BATTLE_RELOAD)
                battle_frame = None
                continue
            run.step(snapshot)
        if failure is None and not reached:
            failure = f'no {scenario.until} within {scenario.budget_game_minutes} game minutes'
        elif failure is None and not followed:
            failure = f'no {scenario.then} within {scenario.after_game_minutes} game minutes after {scenario.until}'
        flees = dict(getattr(run.policy, 'flees', None) or {})
        owed = min(scenario.min_flees, others)
        if failure is None and flees.get('attempts', 0) < owed:
            failure = f'{flees.get("attempts", 0)} run attempts, fewer than {owed}, in {others} other wild battles'
        final = read()
        details = run.policy.details()
        return {'name': scenario.name, 'generation': run.generation, 'passed': failure is None, 'failure': failure,
                'game_minutes': (run.frame - start) // MINUTE, 'worst_quiet_minutes': worst // MINUTE,
                'goal_changes': churn.report(run.frame), 'party_reorders': party.changes,
                'invariants': invariants.report(),
                'reached_frame': reached_frame, 'followed_frame': followed_frame, 'reloads': reloads, 'policy_recoveries': run.policy.recoveries, 'achieved': achieved[-12:],
                'achievements': len(achieved), 'final_map': final.map_name, 'flees': flees,
                'final_party': [[mon.name, mon.level, mon.hp, mon.status] for mon in final.party],
                'objective': (details.get('objective') or {}).get('title'), 'reason': details.get('reason')}
    finally:
        run.stop()


class WorkerDied(RuntimeError):
    """A replay's process ended on a signal, such as a segfault or the out of memory killer."""


# A replay in its own interpreter takes under 2 minutes, and a stuck one would hold the pool's exit forever.
HANDOFF_SECONDS = 600


def _play_elsewhere(scenario, rom, variant):
    roms = [rom] if isinstance(rom, (str, Path)) else list(rom or ())
    command = [sys.executable, '-m', 'pokesim.scenarios', str(scenario.folder)]
    command += [part for path in roms for part in ('--rom', str(path))]
    try:
        done = subprocess.run(command, env={**os.environ, VARIANT_ENV: variant}, cwd=Path(__file__).resolve().parents[1],
                              capture_output=True, text=True, check=False, timeout=HANDOFF_SECONDS)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'{scenario.name} replay ran past its {HANDOFF_SECONDS} s limit and was ended') from None
    if done.returncode < 0:
        raise WorkerDied(f'{scenario.name} replay process died on signal {-done.returncode}: {done.stderr.strip()[-2000:]}')
    if done.returncode:
        raise RuntimeError(f'{scenario.name} failed to replay: {done.stderr.strip()[-2000:]}')
    return json.loads(done.stdout.strip().splitlines()[-1])


def replay_all(work, folders, jobs, retrying=None):
    """Run work(folder) for every scenario folder in a process pool, yielding (folder, result or exception).

    A pool worker that dies breaks the whole pool, and BrokenProcessPool names neither the scenario nor the
    cause. Every replay without an outcome runs once more in a fresh pool, after retrying(folders). One that
    dies again is yielded as WorkerDied.
    """
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool
    pending, last = list(folders), False
    while pending:
        died = []
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            for folder, outcome in _outcomes(pool, work, pending, jobs):
                if not isinstance(outcome, (BrokenProcessPool, WorkerDied)):
                    yield folder, outcome
                elif last:
                    yield folder, WorkerDied(f'{Path(folder).name}: the replay process died on both tries '
                                             f'({type(outcome).__name__}: {outcome})')
                else:
                    died.append(folder)
        if died and retrying is not None:
            retrying(died)
        pending, last = died, True


def _outcomes(pool, work, folders, jobs):
    """Yield (folder, result or exception) for each replay in pool as it ends.

    The pool is handed one replay per process, so each starts when it is handed over. A replay in the pool
    has no limit of its own, so after twice HANDOFF_SECONDS the pool's processes are ended. That replay
    yields TimeoutError and the others BrokenProcessPool.
    """
    from concurrent.futures import FIRST_COMPLETED, wait
    from concurrent.futures.process import BrokenProcessPool
    limit = 2 * HANDOFF_SECONDS
    left, running = list(folders), {}
    while left or running:
        try:
            while left and len(running) < jobs:
                running[pool.submit(work, left[0])] = left[0], time.monotonic()
                del left[0]
        except BrokenProcessPool as error:
            for folder in left:
                yield folder, error
            left = []
        if not running:
            return
        oldest = min(handed for _, handed in running.values())
        done, _ = wait(running, timeout=max(0, oldest + limit - time.monotonic()), return_when=FIRST_COMPLETED)
        now = time.monotonic()
        if not done and now - oldest >= limit:
            for process in list(pool._processes.values()):
                process.kill()
            for folder, handed in running.values():
                if now - handed >= limit:
                    yield folder, TimeoutError(f'{Path(folder).name}: still running {limit} s after it started, '
                                               f'so the pool was ended')
                else:
                    yield folder, BrokenProcessPool(f'{Path(folder).name} was cut short when a hung replay '
                                                    f'ended the pool')
            for folder in left:
                yield folder, BrokenProcessPool(f'{Path(folder).name} had not started when a hung replay ended the pool')
            return
        for future in done:
            folder, _ = running.pop(future)
            error = future.exception()
            yield folder, future.result() if error is None else error


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Replay one scenario and print its result as JSON')
    parser.add_argument('folder', type=Path)
    parser.add_argument('--rom', type=Path, action='append')
    arguments = parser.parse_args()
    print(json.dumps(play(Scenario.load(arguments.folder), arguments.rom)))
