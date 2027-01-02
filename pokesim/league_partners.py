"""Durable Hall of Fame participation with evolution-aware individual records."""
from collections import Counter, defaultdict
from dataclasses import asdict
from functools import lru_cache
import hashlib
import json
import re
import uuid

from .state import kv
from .trade.preferences import signature as identity
from .ram import HALL_OF_FAME_MAP
from .milestones import ancestors
from .strategy_data import SPECIES

KEY = 'league-partners-v2'
LEGACY_KEY = 'league-partners-v1'
# The newest win numbers kept.
VICTORIES = 100


def _read(db, key):
    return kv.get(db, key)


def read(db):
    legacy = _read(db, LEGACY_KEY) or {}
    return _read(db, KEY) or {
        'origin': legacy.get('origin', uuid.uuid4().hex), 'victories': [], 'partners': {}}


def save(db, value):
    kv.put(db, KEY, value)


@lru_cache(maxsize=None)
def family(species):
    return min(sid for sid in ancestors(species) if ancestors(sid) == {sid})


def signature(mon):
    old = identity(mon)
    species = mon.get('species')
    if not old or species not in SPECIES:
        return None
    return f'{old}:{family(species)}'


@lru_cache(maxsize=None)
def default_names(root):
    return {row['name'].upper() for sid, row in SPECIES.items() if family(sid) == root}


def nickname(mon):
    name = mon.get('nick', '').upper()
    # The cartridge updates an unnicknamed partner's name when it evolves.
    defaults = default_names(family(mon['species']))
    return '' if name in defaults else name


def resolve(value, mons, *, allow_rename=True):
    """One record key or None per mon. Exact twins stay unresolved: box position and level identify nobody."""
    groups = defaultdict(list)
    result = [None] * len(mons)
    for i, mon in enumerate(mons):
        sig = signature(mon)
        if sig:
            groups[sig].append(i)
    by_sig = defaultdict(list)
    for key, entry in value['partners'].items():
        by_sig[entry['signature']].append(key)
    for sig, indices in groups.items():
        entries = {key: value['partners'][key] for key in by_sig[sig]}
        names = Counter(nickname(mons[i]) for i in indices)
        used = set()
        pending = []
        for i in indices:
            name = nickname(mons[i])
            matches = [key for key, entry in entries.items() if name in entry['names']]
            if names[name] > 1 or len(matches) > 1:
                if not matches:
                    key = hashlib.sha256(json.dumps([sig, name]).encode()).hexdigest()[:24]
                    value['partners'][key] = {'signature': sig, 'names': [name],
                                              'counts': {}, 'ambiguous': True}
                for key in matches:
                    entries[key]['ambiguous'] = True
                continue
            if matches:
                result[i] = matches[0]
                if matches[0] in used:
                    entries[matches[0]]['ambiguous'] = True
                used.add(matches[0])
            else:
                pending.append(i)
        remaining = set(entries) - used
        for i in pending:
            name = nickname(mons[i])
            if allow_rename and len(pending) == 1 and len(remaining) == 1 and len(indices) == len(entries):
                key = next(iter(remaining))
                entries[key]['names'].append(name)
            else:
                key = hashlib.sha256(json.dumps([sig, name]).encode()).hexdigest()[:24]
                value['partners'].setdefault(key, {'signature': sig, 'names': [name],
                                                  'counts': {}, 'ambiguous': False})
            result[i] = key
    return result


def telling(partners, known=()):
    """``partners`` without the rows ``resolve`` can make again: no win, no doubt, no other row with their signature and
    no legacy key in ``known``."""
    same = Counter(entry['signature'] for entry in partners.values())
    return {key: entry for key, entry in partners.items()
            if entry['counts'] or entry['ambiguous'] or entry.get('incomplete') or same[entry['signature']] > 1
            or entry['signature'].split(':')[0] in known}


def counted(value, token):
    """Whether the win was recorded. Once older ones may be gone, any number below the lowest kept was."""
    if token in value['victories']:
        return True
    trimmed = value.get('history_recovered') and len(value['victories']) >= VICTORIES
    numbers = [int(old[7:]) for old in value['victories'] if old.startswith('league:')] if trimmed else ()
    return token.startswith('league:') and int(token[7:]) < min(numbers, default=0)


def record(db, snapshot, title, event_id, *, allow_rename=True):
    """Must run in the event transaction. Replayed victory ordinals count once."""
    if not snapshot.valid or snapshot.map != HALL_OF_FAME_MAP:
        return False
    match = re.fullmatch(r'Champion! League victory #(\d+)', title)
    token = 'league:' + match[1] if match else f'event:{event_id}'
    value, legacy = read(db), _read(db, LEGACY_KEY) or {}
    if counted(value, token):
        return False
    party = [asdict(mon) for mon in snapshot.party]
    keys = resolve(value, party + snapshot.storage_entries(), allow_rename=allow_rename)
    if not allow_rename:
        for key in set(keys) - {None}:
            entry = value['partners'][key]
            entry['first_event'] = min(event_id, entry.get('first_event', event_id))
    shared = prefixes(value)
    for key in set(keys[:len(party)]) - {None}:
        entry = value['partners'][key]
        if allow_rename:
            entry['counts'], entry['incomplete'] = totals(value, entry, legacy, shared)
        if not entry['ambiguous']:
            origin = value['origin']
            entry['counts'][origin] = entry['counts'].get(origin, 0) + 1
    value['victories'].append(token)
    if value.get('history_recovered'):
        value['victories'] = value['victories'][-VICTORIES:]
        value['partners'] = telling(value['partners'], legacy.get('partners', ()))
    save(db, value)
    return token not in legacy.get('victories', ())


def export(store, key, mon=None, snapshot=None):
    """``snapshot`` is the game a trade leaves from. Every Pokémon it holds gets its row back before another arrives,
    or one without a win would pass for the newcomer renamed and take its wins (telling)."""
    with store.transaction() as db:
        value = read(db)
        if snapshot is not None:
            daycare = [asdict(snapshot.daycare)] if snapshot.daycare else []
            resolve(value, [*map(asdict, snapshot.party), *snapshot.storage_entries(), *daycare])
        if mon is not None:
            resolved = resolve(value, [mon])[0]
        else:
            matches = [k for k, entry in value['partners'].items()
                       if entry['signature'].split(':')[0] == key]
            resolved = matches[0] if len(matches) == 1 else None
        entry = value['partners'].get(resolved)
        if entry is not None:
            save(db, value)
            counts, incomplete = totals(value, entry, _read(db, LEGACY_KEY) or {})
            return {'key': key, 'version': 2, 'individual': resolved, **entry,
                    'counts': counts, 'incomplete': incomplete}
        return {'key': key, 'counts': {}, 'ambiguous': False}


def validate(incoming, key, mon=None):
    if incoming is None:
        return None
    if not isinstance(incoming, dict):
        raise ValueError('Invalid incoming Elite Four record')
    counts = incoming.get('counts')
    if (not isinstance(key, str) or not re.fullmatch('[0-9a-f]{24}', key)
            or incoming.get('key') != key or not isinstance(counts, dict)
            or len(counts) > 10000 or type(incoming.get('ambiguous')) is not bool
            or type(incoming.get('incomplete', False)) is not bool
            or any(not isinstance(origin, str) or not re.fullmatch('[0-9a-f]{32}', origin)
                   or type(count) is not int or not 0 <= count <= 10**9
                   for origin, count in counts.items())):
        raise ValueError('Invalid incoming Elite Four record')
    if incoming.get('version') == 2:
        sig = incoming.get('signature')
        names = incoming.get('names')
        individual = incoming.get('individual')
        if (not isinstance(sig, str) or not re.fullmatch(key + r':[0-9]{1,3}', sig)
                or not isinstance(individual, str) or not re.fullmatch('[0-9a-f]{24}', individual)
                or not isinstance(names, list) or not 1 <= len(names) <= 1000
                or any(not isinstance(name, str) or len(name) > 20 for name in names)
                or (mon is not None and (sig != signature(mon) or nickname(mon) not in names))):
            raise ValueError('Invalid incoming Elite Four identity')
    elif 'version' in incoming:
        raise ValueError('Unsupported incoming Elite Four record')
    return incoming


def merge(db, incoming):
    """Takes the maximum of each count, so retries and return trades keep wins without doubling them."""
    if incoming is None:
        return
    validate(incoming, incoming.get('key'))
    if incoming.get('version') != 2:
        # A trade committed before the upgrade can still finish. Its signature is too ambiguous for an individual.
        legacy = _read(db, LEGACY_KEY) or {'origin': uuid.uuid4().hex, 'victories': [], 'partners': {}}
        entry = legacy['partners'].setdefault(incoming['key'], {'counts': {}, 'ambiguous': False})
        _merge_counts(entry, incoming)
        kv.put(db, LEGACY_KEY, legacy)
        return
    value = read(db)
    matches = [key for key, entry in value['partners'].items()
               if entry['signature'] == incoming['signature'] and set(entry['names']) & set(incoming['names'])]
    if len(matches) > 1:
        raise ValueError('Conflicting incoming Elite Four identities')
    key = matches[0] if matches else incoming['individual']
    entry = value['partners'].setdefault(key, {'signature': incoming['signature'],
                                             'names': [], 'counts': {}, 'ambiguous': False})
    if entry['signature'] != incoming['signature']:
        raise ValueError('Conflicting incoming Elite Four identity')
    entry['names'] = sorted(set(entry['names']) | set(incoming['names']))
    _merge_counts(entry, incoming)
    save(db, value)


def _merge_counts(entry, incoming):
    for origin, count in incoming['counts'].items():
        entry['counts'][origin] = max(entry['counts'].get(origin, 0), count)
    entry['ambiguous'] = entry['ambiguous'] or incoming['ambiguous']
    entry['incomplete'] = entry.get('incomplete', False) or incoming.get('incomplete', False)


def prefixes(value):
    """Records per legacy key, the DV part of a signature."""
    return Counter(entry['signature'].split(':')[0] for entry in value['partners'].values())


def totals(value, entry, legacy, shared=None):
    counts = dict(entry.get('counts', {}))
    old_key = entry.get('signature', '').split(':')[0]
    old = legacy.get('partners', {}).get(old_key, {})
    shared = prefixes(value) if shared is None else shared
    incomplete = bool(entry.get('incomplete'))
    for origin, count in old.get('counts', {}).items():
        if origin == value['origin'] and value.get('history_complete'):
            continue
        if shared[old_key] == 1 and not old.get('ambiguous'):
            counts[origin] = max(counts.get(origin, 0), count)
        elif count > counts.get(origin, 0):
            incomplete = True
    if old.get('ambiguous') and not value.get('history_complete'):
        incomplete = True
    return counts, incomplete


@lru_cache(maxsize=4)
def wins(raw, older=None):
    """(signature, Elite Four wins) of each Pokémon with any, from the JSON text of the records of either generation.
    Twins share a signature, so their row says nothing."""
    value, legacy = json.loads(raw or '{"partners": {}}'), json.loads(older or '{}')
    shared, found = prefixes(value), Counter()
    for entry in value['partners'].values():
        if not entry['ambiguous']:
            found[entry['signature']] = max(found[entry['signature']], sum(totals(value, entry, legacy, shared)[0].values()))
    return frozenset(found.items())


def won(db):
    return wins(kv.text(db, KEY), kv.text(db, LEGACY_KEY))


def champion(won, mons, sign):
    """The one of ``mons`` with the most ``wins``, of several the furthest trained, or None. ``sign`` gives its signature."""
    won = dict(won)
    best = max(mons, key=lambda mon: (won.get(sign(mon), 0), mon.experience), default=None) if any(won.values()) else None
    return best if best is not None and won.get(sign(best)) else None


def apply(payload, store):
    with store.reading() as db:
        value = read(db)
        legacy = _read(db, LEGACY_KEY) or {}
    party = [dict(mon) for mon in payload.get('party', ())]
    storage = payload.get('storage')
    boxed = [dict(mon) for mon in (storage or {}).get('pokemon', ())]
    keys = resolve(value, party + boxed)
    shared = prefixes(value)
    for mon, key in zip(party + boxed, keys):
        entry = value['partners'].get(key, {})
        counts, incomplete = totals(value, entry, legacy, shared)
        known = bool(key and not entry.get('ambiguous'))
        mon['elite_four_wins'] = sum(counts.values()) if known else None
        mon['elite_four_wins_incomplete'] = incomplete
    return {**payload, 'party': party,
            'storage': {**storage, 'pokemon': boxed} if storage else None}
