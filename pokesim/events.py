"""Turn consecutive RAM snapshots into game events."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import json
from .game_data import load
from .ground_items import ground_item
from .strategy_data import DATA as STRATEGY_DATA, SPECIES, WORLD
from typing import Callable

from .progress_events import mon_identity
from .runtime.ledger import pokemon_key
from .ram import (BADGES, DEX_NAMES, HALL_OF_FAME_MAP, ITEM_NAMES, KEY_ITEM_IDS, LEADERS, NOTABLE_TRAINERS,
                  SPECIES_NAMES, TRAINER_NAMES, Snapshot)

EVOLUTION_PAIRS = {(int(parent), row['species'])
                   for parent, rows in load('collection.json')['evolutions'].items()
                   for row in rows}

SPECIES_DEX = {sid: row['dex'] for sid, row in SPECIES.items()}

MONEY_MILESTONES = (10_000, 50_000, 100_000, 250_000, 500_000, 999_999)
PLAYTIME_MILESTONE_HOURS = 10

# Priority scale (same as ntfy's): 5 urgent, 4 high, 3 normal, 2 low, 1 minimal.
# Events at NOTABLE_PRIORITY or above are "notable": they go to the feed by default and are
# pushed to ntfy (subject to NTFY_MIN_PRIORITY). MINIMAL ones only show on the timeline.
URGENT, HIGH, NORMAL, LOW, MINIMAL = 5, 4, 3, 2, 1
NOTABLE_PRIORITY = LOW
LEGENDARY_DEX = {144, 145, 146, 150, 151}       # the birds, Mewtwo, Mew
ELITE_FOUR = {33, 44, 46, 47}                    # Bruno, Lorelei, Agatha, Lance (trainer classes)


@dataclass
class Event:
    type: str
    title: str
    body: str = ""
    priority: int = NORMAL      # 1..5, see above
    tags: str = ""              # ntfy emoji tags
    notable: bool = None        # derived from priority unless set explicitly
    # If set, the event is only emitted when this still holds on the *next* snapshot. Guards against
    # half-written RAM during cutscenes (e.g. a party struct with species set but HP not yet filled in).
    still: Callable[[Snapshot], bool] | None = None
    # The Pokédex number of the Pokémon a receive or release is about, for its progress row.
    species: int | None = None
    # The progress_events kind this entry also writes, such as ``dex`` or ``badge``, or empty.
    progress: str = ''
    # For an ``item`` row, whether the item was needed: True for a key item, False for a pickup.
    needed: bool | None = None
    # For a level gain's row, the Pokémon's identity (progress_events.mon_identity) and its new level.
    identity: str | None = None
    score: int | None = None
    # Run inside the transaction that writes the entry, for state that must be kept with it or not at all.
    on_write: Callable[[], None] | None = None
    # A Marathon row's mark (policies.marathon.place), which marathon.written turns into an on_write.
    race: list | None = None
    # JSON text for the entry's detail column, such as an evolution's species pair (Store.MILESTONE_KIND), or None.
    detail: str | None = None

    def __post_init__(self):
        if self.notable is None:
            self.notable = self.priority >= NOTABLE_PRIORITY


def release_title(name):
    """The journal title of a release in both generations. The loop guard and the live soak read it back."""
    return f"Said goodbye to a spare {name}"


def evolution_detail(before, after):
    """The detail of an evolution entry in both generations: the Pokédex numbers of the species before and after.
    The screenshot and save caps count every evolution of one pair as one kind (Store.MILESTONE_KIND)."""
    return json.dumps({'kind': 'evolve', 'species': [before, after]})


@dataclass
class RunMemory:
    """Persisted per-run state the detector needs across restarts."""
    seen_maps: set[int] = field(default_factory=set)
    money_milestones: set[int] = field(default_factory=set)
    playtime_milestones: set[int] = field(default_factory=set)

    championships: int = 0
    party_arrivals: list = field(default_factory=list)

    def to_dict(self):
        return {"seen_maps": sorted(self.seen_maps), "money_milestones": sorted(self.money_milestones),
                "playtime_milestones": sorted(self.playtime_milestones), "championships": self.championships,
                "party_arrivals": [list(row) for row in self.party_arrivals]}

    @classmethod
    def from_dict(cls, d):
        return cls(set(d.get("seen_maps", [])), set(d.get("money_milestones", [])),
                   set(d.get("playtime_milestones", [])), int(d.get("championships", 0)),
                   [list(row) for row in d.get("party_arrivals", [])][-12:])


def league_wins(snapshot, memory):
    """The League wins of a Red, Blue or Yellow run: the run's own count or the cartridge's Hall of Fame
    count, whichever is higher. The cartridge stops counting at 255 (pokered hall_of_fame.asm), and the
    run's count has no cap. A save from before the run counted carries a lower count, or none, so the
    cartridge's is the floor."""
    return max(getattr(snapshot, 'hall_of_fame_count', 0) or 0, memory.championships)


def _mon_label(p) -> str:
    return p.nick if p.nick and p.nick.upper() != p.name.upper() else p.name


def _earlier_copies(prev, cur):
    """(copy in ``prev``, Pokémon) for each party Pokémon of ``cur`` that ``prev`` held exactly once, paired
    by runtime.ledger.pokemon_key, which stays with a Pokémon through a reorder or a trip to the PC. A reorder then
    pairs each Pokémon with itself, and one taken out of the PC is compared with its box copy, whose level
    byte the box record kept. A Pokémon whose DVs were not read is left unpaired.

    The previous read's boxes are searched only when the party holds a Pokémon its previous party did not,
    so a read with the same party looks at the two parties alone. A Pokémon the previous read never held,
    such as one received in a trade, has no copy and gains nothing here."""
    keys = [pokemon_key(mon) for mon in cur.party]
    pool = prev.party
    held = [pokemon_key(mon) for mon in pool]
    if not set(keys) <= set(held):
        pool = pool + prev.stored_details
        held += [pokemon_key(mon) for mon in prev.stored_details]
    copies = {}
    for key, mon in zip(held, pool):
        copies[key] = None if key in copies else mon
    if len(set(keys)) < len(keys):
        keys = [key if keys.count(key) == 1 else None for key in keys]
    return [(copies[key], mon) for key, mon in zip(keys, cur.party)
            if key is not None and mon.dvs and copies.get(key) is not None]


def _parts(snapshot):
    """Every part of a snapshot whose change can make an event in ``diff``."""
    return (snapshot.map, snapshot.in_battle, snapshot.badges, snapshot.money, snapshot.playtime[0], snapshot.party,
            snapshot.owned, snapshot.seen, snapshot.items, snapshot.hidden_objects, snapshot.stored_pokemon,
            snapshot.daycare, snapshot.rival_name)


def diff(prev: Snapshot | None, cur: Snapshot, mem: RunMemory) -> list[Event]:
    """Compare two snapshots. Mutates `mem`. Safe to call with prev=None (only records state)."""
    events: list[Event] = []
    if not cur.started or not cur.valid:
        return events                       # title screen / intro / glitched: nothing to report
    if prev is None or not prev.started or not prev.valid:
        mem.seen_maps.add(cur.map)
        return events
    if _parts(prev) == _parts(cur) and cur.map in mem.seen_maps and not mem.party_arrivals:
        return events

    new_owned = cur.owned - prev.owned
    # Recognize actual evolution pairs and exclude party swaps.
    evolved_species: set[int] = set()
    removed = Counter(p.species for p in prev.party) - Counter(p.species for p in cur.party)
    added = Counter(p.species for p in cur.party) - Counter(p.species for p in prev.party)
    if len(prev.party) == len(cur.party):
        for a, b in zip(prev.party, cur.party):
            if ((a.species, b.species) in EVOLUTION_PAIRS and removed[a.species] and added[b.species]
                    and (a.nick == b.nick or a.nick.upper() == a.name.upper() and b.nick.upper() == b.name.upper())):
                removed[a.species] -= 1
                added[b.species] -= 1
                evolved_species.add(b.species)
                dex = SPECIES_DEX.get(b.species)
                events.append(Event("evolve", f"{_mon_label(a)} evolved into {b.name}!",
                                    f"Level {b.level}, on {cur.map_name}.", priority=HIGH, tags="sparkles",
                                    still=lambda s, sp=b.species: any(p.species == sp for p in s.party),
                                    progress='dex' if dex in new_owned else '', species=dex,
                                    detail=evolution_detail(SPECIES_DEX.get(a.species), dex)))

    # --- pokedex owned / catches ---
    for dex in sorted(new_owned):
        name = DEX_NAMES.get(dex, f"#{dex}")
        if any(SPECIES_NAMES.get(s) == name for s in evolved_species):
            continue
        if cur.in_battle == 1 or prev.in_battle == 1 or len(cur.party) > len(prev.party):
            lvl = cur.enemy_level or prev.enemy_level
            legendary = dex in LEGENDARY_DEX
            events.append(Event("catch", f"Caught {name}!" if not legendary else f"Caught the legendary {name}!",
                                f"A level {lvl} {name} on {cur.map_name}. Pokédex: {len(cur.owned)} owned.",
                                priority=URGENT if legendary else HIGH, tags="tada",
                                still=lambda s, d=dex: d in s.owned, progress='dex', species=dex))
        else:
            events.append(Event("obtain", f"Got {name}!",
                                f"New Pokédex entry on {cur.map_name}. {len(cur.owned)} owned.", priority=HIGH,
                                tags="gift", still=lambda s, d=dex: d in s.owned, progress='dex', species=dex))
    for dex in sorted(cur.seen - prev.seen - new_owned):
        events.append(Event("seen", f"Saw {DEX_NAMES.get(dex, f'#{dex}')} for the first time", priority=MINIMAL,
                            still=lambda s, d=dex: d in s.seen))

    # --- badges ---
    gained = cur.badges & ~prev.badges
    for i in range(8):
        if gained & (1 << i):
            events.append(Event("badge", f"Beat {LEADERS[i]}! Got the {BADGES[i]} Badge",
                                f"{bin(cur.badges).count('1')}/8 badges after {cur.playtime[0]}h of play.",
                                priority=URGENT, tags="trophy", progress='badge'))

    # --- levels / faints ---
    for a, b in _earlier_copies(prev, cur):
        if a.species == b.species and b.level > a.level:
            dex = SPECIES_DEX.get(b.species)
            events.append(Event("level", f"{_mon_label(b)} grew to level {b.level}",
                                priority=HIGH if b.level in (50, 100) else NORMAL if b.level % 10 == 0 else MINIMAL,
                                tags="arrow_up", species=dex, identity=mon_identity(b.trainer_id, b.dvs, dex),
                                score=b.level))
        if a.species == b.species and (a.hp or 0) > 0 and b.hp == 0 and not cur.all_fainted:
            events.append(Event("faint", f"{_mon_label(b)} fainted", priority=MINIMAL,
                                still=lambda s, i=len(events): True))
    # --- the Day Care ---
    # Each level its Pokémon walks is shown, but it is no progress, since walking earns it whatever the project
    # is. Its return is the level row a trained copy writes. The cartridge empties the Day Care before the
    # Pokémon reaches the party, so the read that sees it empty writes the row, and the party copy that
    # arrives after has no earlier copy to gain on.
    a, b = prev.daycare, cur.daycare
    if a is not None and b is None:
        dex = SPECIES_DEX.get(a.species)
        events.append(Event("level", f"{_mon_label(a)} came back from the Day Care at level {a.level}",
                            priority=HIGH if a.level in (50, 100) else NORMAL if a.level % 10 == 0 else MINIMAL,
                            tags="arrow_up", species=dex, identity=mon_identity(a.trainer_id, a.dvs, dex),
                            score=a.level, still=lambda s: s.daycare is None))
    elif a is not None and (a.trainer_id, a.dvs, a.species) == (b.trainer_id, b.dvs, b.species) and b.level > a.level:
        events.append(Event("day_care", f"{_mon_label(b)} grew to level {b.level} at the Day Care",
                            priority=NORMAL if b.level % 10 == 0 else MINIMAL, tags="arrow_up",
                            species=SPECIES_DEX.get(b.species)))
    if cur.all_fainted and not prev.all_fainted:
        events.append(Event("blackout", "Blacked out!",
                            f"The whole party fainted on {cur.map_name}" +
                            (f" fighting a {SPECIES_NAMES.get(cur.enemy_species, '?')}." if cur.in_battle == 1 else "."),
                            priority=LOW, tags="skull", still=lambda s: s.all_fainted))

    # --- storage releases ---
    # PC withdrawal writes can span observations in either order. Remember recent
    # party arrivals until their matching box entries disappear, including across saves.
    mem.party_arrivals = [row for row in mem.party_arrivals if 0 <= cur.frame - row[0] <= 600]
    departures = (Counter((p.species, p.nick) for p in prev.party)
                  - Counter((p.species, p.nick) for p in cur.party))
    for arrival in mem.party_arrivals:
        key = (arrival[1], arrival[2])
        returned = min(arrival[3], departures[key])
        arrival[3] -= returned
        departures[key] -= returned
    arrivals = (Counter((p.species, p.nick) for p in cur.party)
                - Counter((p.species, p.nick) for p in prev.party))
    mem.party_arrivals.extend([cur.frame, species, nick, count]
                             for (species, nick), count in arrivals.items())
    mem.party_arrivals = mem.party_arrivals[-12:]
    shrink = len(prev.stored_pokemon) - len(cur.stored_pokemon)
    if prev.stored_pokemon and 0 < shrink <= 2:
        gone = (Counter((species, nick) for box, species, level, nick in prev.stored_pokemon)
                - Counter((species, nick) for box, species, level, nick in cur.stored_pokemon))
        for (species, nick), count in sorted(gone.items()):
            for arrival in mem.party_arrivals:
                if arrival[1:3] == [species, nick]:
                    withdrawn = min(count, arrival[3])
                    count -= withdrawn
                    arrival[3] -= withdrawn
            name = SPECIES_NAMES.get(species, f"#{species}")
            # If the box clears first, confirm this individual's combined count on
            # the next observation. Changes to unrelated partners cannot confirm it.
            population = sum(p.species == species and p.nick == nick for p in cur.party)
            population += sum(row[1] == species and row[3] == nick for row in cur.stored_pokemon)
            for _ in range(count):
                events.append(Event("release", release_title(name),
                                    f"Storage was nearly full, so a duplicate {name} was let go on {cur.map_name}.",
                                    priority=MINIMAL, tags="wave", species=SPECIES_DEX.get(species),
                                    still=lambda s, sp=species, label=nick, n=population:
                                        sum(p.species == sp and p.nick == label for p in s.party)
                                        + sum(row[1] == sp and row[3] == label for row in s.stored_pokemon) <= n))
    mem.party_arrivals = [row for row in mem.party_arrivals if row[3]]

    # --- trainer battles ---
    if prev.in_battle == 2 and cur.in_battle == 0 and not cur.all_fainted and prev.trainer_class is not None:
        tc = prev.trainer_class
        name = TRAINER_NAMES.get(tc, f"trainer #{tc}")
        if name.startswith("Rival"):
            name = f"rival {cur.rival_name}" if cur.rival_name else "the rival"
        prio = URGENT if tc in ELITE_FOUR else HIGH if tc in NOTABLE_TRAINERS else MINIMAL
        events.append(Event("trainer", f"Defeated {name}", f"On {cur.map_name}.", priority=prio, tags="crossed_swords"))

    # Count every completed League journey, independently of the cartridge's capped counter.
    if cur.map == HALL_OF_FAME_MAP and prev.map != HALL_OF_FAME_MAP:
        mem.championships += 1
        events.append(Event("champion", f"Champion! League victory #{mem.championships}",
                            f"Party: {', '.join(f'{_mon_label(p)} L{p.level}' for p in cur.party)}.",
                            priority=URGENT, tags="crown", progress='league'))

    # --- new areas ---
    if cur.map not in mem.seen_maps:
        mem.seen_maps.add(cur.map)
        if cur.map != HALL_OF_FAME_MAP:
            events.append(Event("map", f"Entered {cur.map_name}", f"Area #{len(mem.seen_maps)} discovered.",
                                priority=LOW, tags="world_map", progress='area'))

    # --- key items ---
    prev_items = {i for i, _ in prev.items}
    for i, _ in cur.items:
        if i in KEY_ITEM_IDS and i not in prev_items:
            events.append(Event("item", f"Got the {ITEM_NAMES.get(i, f'item #{i}')}", f"On {cur.map_name}.",
                                priority=HIGH, tags="key", progress='item', needed=True))

    # Ordinary ground pickups are useful journal milestones too. Object flags
    # distinguish them from shopping, PC withdrawals, and failed bag-full prompts.
    if (prev.map == cur.map and prev.hidden_objects != cur.hidden_objects
            and len(prev.hidden_objects) == len(cur.hidden_objects)):
        for offset, (map_id, index) in enumerate(STRATEGY_DATA['toggle_objects']):
            byte, bit = offset // 8, 1 << (offset % 8)
            if (map_id != cur.map or map_id not in WORLD or index >= len(WORLD[map_id]['objects'])
                    or byte >= len(cur.hidden_objects)
                    or prev.hidden_objects[byte] & bit or not cur.hidden_objects[byte] & bit):
                continue
            item = ground_item(WORLD[map_id]['objects'][index])
            if item and item['item'] not in KEY_ITEM_IDS:
                events.append(Event('item', 'Picked up ' + item['name'], f'On {cur.map_name}.',
                                    priority=MINIMAL, progress='item', needed=False,
                                    still=lambda s, byte=byte, bit=bit: byte < len(s.hidden_objects) and bool(s.hidden_objects[byte] & bit)))

    # --- money ---
    for m in MONEY_MILESTONES:
        if cur.money >= m > prev.money and m not in mem.money_milestones:
            mem.money_milestones.add(m)
            events.append(Event("money", f"Wallet passed ${m:,}", priority=NORMAL if m >= 100_000 else MINIMAL,
                                tags="moneybag"))

    # --- names ---
    if cur.rival_name and not prev.rival_name:
        events.append(Event("name", f"The rival is named {cur.rival_name}", tags="speech_balloon"))

    # --- play time ---
    h = cur.playtime[0]
    if h and h % PLAYTIME_MILESTONE_HOURS == 0 and h not in mem.playtime_milestones and prev.playtime[0] != h:
        mem.playtime_milestones.add(h)
        events.append(Event("playtime", f"{h} hours of play time",
                            f"{len(cur.owned)} owned, {bin(cur.badges).count('1')} badges, on {cur.map_name}.",
                            priority=LOW, tags="hourglass"))
    return events
