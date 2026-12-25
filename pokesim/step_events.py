"""Repeat native gifts and exchanges through durable walking opportunities.

Each activity's return is an ``event`` row in the claims ledger (return_claims). The kv value
keeps each activity's walking clock, its fossil and dojo choice, the count at the venue, and the
guards that keep a spent room closed.
"""
from dataclasses import dataclass
from functools import lru_cache
from pokecore.gen1 import W_COMPLETED_IN_GAME_TRADE_FLAGS
from pokecore.resets import Flag, update_flags

from . import config, return_claims
from .events import Event
from .state import claims as ledger, kv
from .store import kept
from .game_data import current_variant
from .legendary_returns import STEPS
from .ram import W_EVENT_FLAGS, W_TOGGLE_OBJECT_FLAGS
from .strategy_data import DATA, EVENTS, ITEMS, MAPS, SPECIES, WORLD, event_set

KEY = 'step-events-v1'
TRADE_FLAGS = W_COMPLETED_IN_GAME_TRADE_FLAGS
FOSSILS = {'helix': (138, 'HELIX_FOSSIL'), 'dome': (140, 'DOME_FOSSIL'), 'amber': (142, 'OLD_AMBER')}
# In-game trades for species with no other source, as indexes into TradeMons.
TRADES = ((1, 122, 'ROUTE_2_TRADE_HOUSE'), (4, 83, 'VERMILION_TRADE_HOUSE'),
          (5, 108, 'ROUTE_18_GATE_2F'), (6, 124, 'CERULEAN_TRADE_HOUSE'))
if current_variant() == 'yellow':
    # Yellow trades Mr. Mime only. Its other trades offer species found in the wild.
    TRADES = ((1, 122, 'ROUTE_2_TRADE_HOUSE'),)


def snorlax():
    """The Route 12 Snorlax's beaten flag and object bit.

    The route script hides Snorlax as the battle starts and sets the beaten flag once it ends. A
    blackout skips the flag, so either bit alone means the encounter was spent.
    """
    return flag('EVENT_BEAT_ROUTE12_SNORLAX'), toggle('ROUTE_12', named('ROUTE_12', 'SNORLAX'))


def named(room, label):
    """The index of the room object whose text names it, since Yellow adds objects before some."""
    objects = WORLD[MAPS[room]]['objects']
    return next(i for i, row in enumerate(objects) if label in row[4])


def flag(name):
    return W_EVENT_FLAGS, EVENTS[name]


def toggle(room, obj):
    return W_TOGGLE_OBJECT_FLAGS, DATA['toggle_objects'].index([MAPS[room], obj])


def read(memory, bit):
    base, index = bit
    return bool(memory[base + index // 8] & (1 << (index % 8)))


def write(memory, bit, value):
    return bool(update_flags(memory, ((Flag(*bit), bool(value)),)))


def trade_flags(memory):
    """The bytes that hold which in-game trades are done."""
    return tuple(memory[TRADE_FLAGS + byte] for byte in sorted({index // 8 for index, _, _ in TRADES}))


@dataclass(frozen=True)
class Activity:
    key: str
    name: str
    room: int
    dex: int
    bits: tuple
    done: tuple
    item: str | None = None
    # A wild encounter is judged after leaving its room, once the room script has finished.
    encounter: bool = False


@lru_cache(maxsize=6)
def activities(choice='helix', dojo=106):
    rows = [Activity('eevee', 'Eevee gift', MAPS['CELADON_MANSION_ROOF_HOUSE'], 133,
                     (toggle('CELADON_MANSION_ROOF_HOUSE', 1),),
                     (toggle('CELADON_MANSION_ROOF_HOUSE', 1),)),
            Activity('dojo', 'Dojo rematch', MAPS['FIGHTING_DOJO'], dojo,
                     tuple(flag(n) for n in ('EVENT_BEAT_KARATE_MASTER', 'EVENT_DEFEATED_FIGHTING_DOJO',
                                             'EVENT_GOT_HITMONLEE', 'EVENT_GOT_HITMONCHAN'))
                     + (toggle('FIGHTING_DOJO', 5), toggle('FIGHTING_DOJO', 6)),
                     (flag('EVENT_GOT_HITMONLEE'), flag('EVENT_GOT_HITMONCHAN'))),
            Activity('snorlax', 'Snorlax', MAPS['ROUTE_12'], 143, snorlax(), snorlax(), encounter=True)]
    dex, item = FOSSILS[choice]
    if choice == 'amber':
        bits = (flag('EVENT_GOT_OLD_AMBER'), toggle('MUSEUM_1F', 4))
        rows.append(Activity('fossil', 'Fossil expedition', MAPS['MUSEUM_1F'], dex, bits, bits[:1], item))
    else:
        bits = (flag('EVENT_GOT_HELIX_FOSSIL'), flag('EVENT_GOT_DOME_FOSSIL'),
                toggle('MT_MOON_B2F', named('MT_MOON_B2F', 'DOME_FOSSIL')),
                toggle('MT_MOON_B2F', named('MT_MOON_B2F', 'HELIX_FOSSIL')))
        rows.append(Activity('fossil', 'Fossil expedition', MAPS['MT_MOON_B2F'], dex, bits, bits[:2], item))
    rows.extend(Activity(f'trade_{index}', f'{SPECIES[next(s for s in SPECIES if SPECIES[s]["dex"] == dex)]["name"].title()} exchange',
                         MAPS[room], dex, ((TRADE_FLAGS, index),), ((TRADE_FLAGS, index),))
                for index, dex, room in TRADES)
    return tuple(rows)


def choices(snapshot):
    """Prefer missing families, then the weakest known natural potential."""
    from dataclasses import asdict
    mons = [asdict(mon) for mon in snapshot.party if not mon.pending] + snapshot.storage_entries()
    def rank(dexes):
        owned = sum(dex in snapshot.owned for dex in dexes)
        qualities = [sum(mon.get('dvs', ())) for mon in mons if SPECIES[mon['species']]['dex'] in dexes]
        complete = owned == len(dexes)
        return complete, (0 if complete else owned), max(qualities, default=0)
    fossil = getattr(config, 'FOSSIL_PREFERENCE', 'auto')
    if fossil == 'auto':
        fossil = min(FOSSILS, key=lambda key: rank({'helix': (138, 139), 'dome': (140, 141), 'amber': (142,)}[key]))
    dojo = getattr(config, 'DOJO_PREFERENCE', 'auto')
    return fossil, (min((106, 107), key=lambda dex: rank((dex,))) if dojo == 'auto'
                    else 106 if dojo == 'hitmonlee' else 107)


def new_clock(total, every, fossil='helix', dojo=106):
    """An activity's first walking clock at ``total`` steps walked, with the fossil and dojo gift it offers."""
    return {'next_at': total + every, 'interval': every, 'cycle': 0, 'choice': fossil, 'dojo': dojo}


def eligible(default, row, snapshot, memory):
    """Whether this game has reached the activity, so its clock counts. ``row`` is its claim, if it has one.
    A restart clears the claims and keeps the clocks, so a new game's activity waits for its story."""
    if row is not None:
        return True
    if default.key == 'fossil':
        return bool(snapshot.owned & {138, 139, 140, 141, 142})
    return any(read(memory, bit) for bit in default.done)


def observe(store, snapshot, memory, keeps=None):
    """Open, close and journal each activity's walking return, and say whether the cartridge changed.

    ``keeps(dex)`` says whether the PC would keep one more copy, rated with no DVs as the battle rates
    one with its own (collection.improves). A returning encounter it would release is skipped until the
    next walking milestone and journaled once, as Gen II skips one (gen2/returns.py). Snorlax's DVs are
    rolled in the battle, which catches only a copy the PC keeps. Blue and Yellow walked to Route 12
    for every return, knocked out the copy they met and found Snorlax back the moment they left.
    """
    walking = store.read(STEPS) or {}
    if not snapshot.valid or not snapshot.started or not walking.get('available'):
        return [], False
    from .policies.collection import champion
    if not champion(snapshot):
        return [], False
    from .progress_events import frame
    every = getattr(config, 'EVENT_RETURN_STEPS', 100000)
    total = walking.get('total', 0)
    # Every reader shares saved, so the clocks below are copies.
    saved = store.read(KEY) or {'clocks': {}}
    clocks = {key: dict(clock) for key, clock in saved['clocks'].items()}
    value = {**saved, 'clocks': clocks}
    fossil, dojo = 'helix', 106
    events, changed, now = [], False, frame(store)
    safe = not snapshot.in_battle and not snapshot.textbox and not snapshot.start_menu
    with store.transaction() as db:
        found, writes = return_claims.kept_events(store), db.total_changes
        for default in activities(fossil, dojo):
            clock, row = clocks.get(default.key), found.get(default.key)
            state = row['state'] if row else None
            if not eligible(default, row, snapshot, memory):
                continue
            if clock is None:
                clock = clocks[default.key] = new_clock(total, every, fossil, dojo)
            spec = next(a for a in activities(clock['choice'], clock['dojo']) if a.key == default.key)
            if clock['interval'] != every:
                clock.update(interval=every, next_at=total + every)
            if state == ledger.OPEN and safe and snapshot.map not in (default.room, spec.room):
                # A reload went back to before the visit opened, so it opens again with no second notice.
                for bit in spec.bits:
                    changed |= write(memory, bit, False)
                return_claims.mark(db, spec.key, ledger.DELIVERED, now, spec.dex)
                state = ledger.DELIVERED
            if (state == ledger.DELIVERED and safe and snapshot.map == spec.room
                    and not any(read(memory, bit) for bit in spec.done)):
                # PC preparation may release a spare before the visit. Compare the
                # acquisition with inventory at the venue, not at the walking milestone.
                clock['baseline'] = population(snapshot, spec)
            if (state == ledger.DELIVERED and safe and any(read(memory, bit) for bit in spec.done)
                    and not (spec.encounter and snapshot.map == spec.room)):
                acquired = population(snapshot, spec) > clock.get('baseline', 0)
                if not acquired:
                    if snapshot.map != spec.room and skipped(db, spec, state, events, keeps, now):
                        # The battle met a copy the PC would release, so the encounter stays spent.
                        clock['next_at'] = total + every
                        hold_closed(value, spec, memory)
                    elif snapshot.map != spec.room:
                        for bit in spec.bits:
                            changed |= write(memory, bit, False)
                    continue
                clock['next_at'] = total + every
                return_claims.mark(db, spec.key, ledger.CONSUMED, now, spec.dex)
                state = ledger.CONSUMED
                hold_closed(value, spec, memory)
                events.append(Event('event_return', f'Caught the returning {spec.name}' if spec.encounter
                                    else f'Completed {spec.name.lower()}',
                                    'The next opportunity starts after more walking.', priority=3))
            if (every and state not in (ledger.OPEN, ledger.DELIVERED) and total >= clock['next_at']
                    and safe and snapshot.map not in (default.room, spec.room)):
                # Finish any fossil already in the bag or lab before offering another.
                if default.key == 'fossil' and (any(dict(snapshot.items).get(ITEMS[item]) for _, item in FOSSILS.values())
                        or event_set(snapshot.event_flags, 'EVENT_GAVE_FOSSIL_TO_LAB')):
                    continue
                fossil, dojo = choices(snapshot)
                spec = next(a for a in activities(fossil, dojo) if a.key == default.key)
                if snapshot.map == spec.room:
                    continue
                if skipped(db, spec, state, events, keeps, now):
                    clock['next_at'] = total + every
                    continue
                clock.update(choice=fossil, dojo=dojo, cycle=clock['cycle'] + 1, baseline=population(snapshot, spec))
                return_claims.mark(db, spec.key, ledger.DELIVERED, now, spec.dex)
                for bit in spec.bits:
                    changed |= write(memory, bit, False)
                events.append(Event('event_return', f'{spec.name} has returned!' if spec.encounter
                                    else f'{spec.name} available',
                                    'A walking milestone unlocked another visit.', priority=3))
        if safe:
            if db.total_changes != writes:
                # A claim was marked above, so read the claims as they stand now.
                found = return_claims.events(db)
            opened = {key for key, row in found.items() if row['state'] in (ledger.OPEN, ledger.DELIVERED)}
            opened_bits = {bit for key, clock in clocks.items() if key in opened
                           for activity in activities(clock['choice'], clock['dojo']) if activity.key == key
                           for bit in activity.bits}
            for name, guard in value.get('guards', {}).items():
                # Every guard is set with a claim, and a restart clears the claims but not the guards.
                # So a guard holds only an activity this game has claimed, never the last game's.
                if snapshot.map != guard['room'] and name.split(':')[0] in found:
                    for bit, closed in zip(guard['bits'], guard['closed']):
                        if tuple(bit) not in opened_bits:
                            changed |= write(memory, bit, closed)
        if value != saved:
            kv.put(db, KEY, value)
    return events, changed


def skipped(db, spec, state, events, keeps, now):
    """Whether a returning encounter is declined because the PC would release it, journaled once per run of skips."""
    if keeps is None or not spec.encounter or keeps(spec.dex):
        return False
    if state != ledger.DECLINED:
        return_claims.mark(db, spec.key, ledger.DECLINED, now, spec.dex, return_claims.SKIPPED)
        events.append(Event('event_skip', f'Skipped the returning {spec.name}',
                            'The PC would release it as a spare, so it waits for the next walking milestone.',
                            priority=1))
    return True


def hold_closed(value, spec, memory):
    """Keep the activity's bits as they are now while it is closed, so an older checkpoint cannot reopen it."""
    value['guards'] = {**value.get('guards', {}), f'{spec.key}:{spec.room}': {
        'room': spec.room, 'bits': spec.bits, 'closed': [int(read(memory, bit)) for bit in spec.bits]}}


def population(snapshot, spec):
    dexes = (106, 107) if spec.key == 'dojo' else (spec.dex,)
    count = sum(SPECIES[p.species]['dex'] in dexes for p in snapshot.party if not p.pending)
    count += sum(SPECIES[sid]['dex'] in dexes for box, sid, level, nick in snapshot.stored_pokemon)
    if spec.item:
        count += dict(snapshot.items).get(ITEMS[spec.item], 0)
        count += bool(event_set(snapshot.event_flags, 'EVENT_GAVE_FOSSIL_TO_LAB'))
    return count


@kept
def available(store):
    """The activities whose flags wait cleared in the cartridge, with the Pokémon, room and item each
    gives and when its claim was delivered."""
    if not getattr(config, 'EVENT_RETURN_STEPS', 100000):
        return {}
    clocks = (store.read(KEY) or {}).get('clocks', {})
    rows = {}
    for key, row in return_claims.delivered(store).items():
        if (clock := clocks.get(key)) is not None:
            spec = next(a for a in activities(clock['choice'], clock['dojo']) if a.key == key)
            rows[key] = {'dex': spec.dex, 'room': spec.room, 'item': spec.item, 'delivered_at': row['delivered_at']}
    return rows


def next_return(store, snapshot, memory):
    """The return whose walking clock ends first, as its name and the steps left, or None when no clock runs.
    A clock that ended waits for a visit or a League win, not for steps. One the last game left brings
    this game nothing until it is eligible."""
    from . import legendary_returns, mew_returns
    walking = store.read(STEPS) or {}
    if not walking.get('available'):
        return None
    clocks = []
    if getattr(config, 'EVENT_RETURN_STEPS', 100000):
        found = return_claims.kept_events(store)
        for key, clock in (store.read(KEY) or {}).get('clocks', {}).items():
            spec = next(a for a in activities(clock['choice'], clock['dojo']) if a.key == key)
            if eligible(spec, found.get(key), snapshot, memory):
                clocks.append((clock['next_at'], spec.name))
    if (legendary_returns.interval() and (legends := store.read(legendary_returns.KEY))
            and legendary_returns.eligible(snapshot, return_claims.kept_rows(store))):
        clocks.append((legends['next_at'], 'legendary return'))
    mew = store.read(mew_returns.KEY) if mew_returns.status(store)['enabled'] else None
    if mew and mew_returns.eligible(store, snapshot) and mew['next_at'] is not None and mew['armed_after_win'] is None:
        clocks.append((mew['next_at'], 'Mew return'))
    total = walking.get('total', 0)
    at, name = min((clock for clock in clocks if clock[0] > total), default=(None, None))
    return None if at is None else {'name': name, 'steps': at - total}


def status(store):
    total = (store.get(STEPS) or {}).get('total', 0)
    enabled = bool(getattr(config, 'EVENT_RETURN_STEPS', 100000))
    ready = return_claims.delivered(store)
    return {'enabled': enabled, 'interval': getattr(config, 'EVENT_RETURN_STEPS', 100000), 'activities': [
        {'key': key, 'ready': enabled and key in ready, 'remaining': max(0, clock['next_at'] - total)}
        for key, clock in (store.get(KEY) or {}).get('clocks', {}).items()]}
