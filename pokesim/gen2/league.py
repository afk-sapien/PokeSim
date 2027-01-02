"""Durable individual League records for Gen II partners and exchanges."""
from collections import Counter
import hashlib
import json
import re
import uuid

from ..league_partners import telling, wins
from ..state import kv
from ..trade.preferences import signature as identity
from .tracking import ancestors, data_cache
from .views import mon_view

KEY = 'gen2-league-partners-v1'


def read(db):
    return kv.get(db, KEY) or {'origin': uuid.uuid4().hex, 'victories': [], 'partners': {}}


def won(db):
    return wins(kv.text(db, KEY))


def save(db, value):
    kv.put(db, KEY, value)


def family(data, species):
    families = data_cache(data, '_league_families')
    if species not in families:
        root = min(ancestors(data, species))
        families[species] = root, frozenset(row['name'].upper() for sid, row in data.species.items()
                                            if root in ancestors(data, sid))
    return families[species]


def signature(data, mon):
    root, names = family(data, mon['species'])
    name = mon.get('nick', '').upper()
    return identity(mon) + ':' + str(root), '' if name in names else name


def resolve(data, value, mons):
    signatures = [signature(data, mon) for mon in mons]
    counts = Counter(signatures)
    families = Counter(sig for sig, _ in signatures)
    keys = []
    for sig, name in signatures:
        matches = [(key, row) for key, row in value['partners'].items() if row['signature'] == sig]
        exact = [(key, row) for key, row in matches if name in row['names']]
        selected = exact if exact else matches if len(matches) == 1 and families[sig] == 1 else []
        if len(selected) == 1:
            key, row = selected[0]
            if name not in row['names']:
                row['names'].append(name)
        else:
            key = hashlib.sha256(json.dumps([sig, name]).encode()).hexdigest()[:24]
            row = value['partners'].setdefault(key, {'signature': sig, 'names': [name], 'counts': {}, 'ambiguous': False})
        row['ambiguous'] |= counts[sig, name] > 1 or len(exact) > 1
        keys.append(key)
    return keys


def record(store, data, snapshot):
    with store.transaction() as db:
        value = read(db)
        token = str(snapshot.hall_of_fame_count)
        if token in value['victories']:
            return
        if not value['victories'] and snapshot.hall_of_fame_count > 1:
            value['incomplete'] = True
        mons = [mon_view(mon, egg_view=True) for mon in snapshot.party + snapshot.stored if not mon.egg]
        keys = resolve(data, value, mons)
        for key in set(keys[:sum(not mon.egg for mon in snapshot.party)]):
            row = value['partners'][key]
            if not row['ambiguous']:
                row['counts'][value['origin']] = row['counts'].get(value['origin'], 0) + 1
        # All of them stay, since a save takes the count back and any number can come again.
        value['victories'].append(token)
        value['partners'] = telling(value['partners'])
        save(db, value)


def apply(payload, store, data):
    party = [dict(mon) for mon in payload.get('party', [])]
    storage = payload.get('storage')
    boxed = [dict(mon) for mon in (storage or {}).get('pokemon', [])]
    with store.reading() as db:
        value = read(db)
    mons = [mon for mon in party + boxed if not mon.get('egg')]
    keys = resolve(data, value, mons)
    for mon, key in zip(mons, keys):
        row = value['partners'][key]
        mon['elite_four_wins'] = None if row['ambiguous'] else sum(row['counts'].values())
        mon['elite_four_wins_incomplete'] = bool(value.get('incomplete') or row.get('incomplete'))
    return {**payload, 'party': party, 'storage': {**storage, 'pokemon': boxed} if storage else None}


def export(store, data, mon, snapshot=None):
    """``snapshot`` as in league_partners.export."""
    with store.transaction() as db:
        value = read(db)
        if snapshot is not None:
            held = (*snapshot.party, *snapshot.stored, *filter(None, snapshot.daycare))
            resolve(data, value, [mon_view(one, egg_view=True) for one in held if not one.egg])
        key = resolve(data, value, [mon])[0]
        save(db, value)
        return {**value['partners'][key], 'key': identity(mon), 'individual': key,
                'version': 'gen2-1', 'incomplete': bool(value.get('incomplete'))}


def validate(incoming, data=None, mon=None):
    if incoming is None:
        return None
    if (not isinstance(incoming, dict) or incoming.get('version') != 'gen2-1'
            or not isinstance(incoming.get('key'), str) or not re.fullmatch('[a-f0-9]{24}', incoming['key'])
            or not isinstance(incoming.get('individual'), str) or not re.fullmatch('[a-f0-9]{24}', incoming['individual'])
            or not isinstance(incoming.get('signature'), str)
            or not re.fullmatch(incoming['key'] + ':[0-9]{1,3}', incoming['signature'])
            or type(incoming.get('ambiguous')) is not bool or type(incoming.get('incomplete')) is not bool
            or not isinstance(incoming.get('names'), list) or not 1 <= len(incoming['names']) <= 1000
            or any(not isinstance(name, str) or len(name) > 20 for name in incoming['names'])
            or not isinstance(incoming.get('counts'), dict) or len(incoming['counts']) > 10000
            or any(not isinstance(origin, str) or not re.fullmatch('[a-f0-9]{32}', origin)
                   or type(count) is not int or not 0 <= count <= 10**9 for origin, count in incoming['counts'].items())):
        raise ValueError('Invalid incoming Gen II League record')
    if mon is not None:
        sig, name = signature(data, mon)
        if sig != incoming['signature'] or name not in incoming['names']:
            raise ValueError('The League record belongs to a different Gen II partner')
    return incoming


def merge(db, incoming):
    if validate(incoming) is None:
        return
    value = read(db)
    matches = [key for key, row in value['partners'].items() if row['signature'] == incoming['signature']
               and set(row['names']) & set(incoming['names'])]
    if len(matches) > 1:
        raise ValueError('Conflicting Gen II League identities')
    key = matches[0] if matches else incoming['individual']
    row = value['partners'].setdefault(key, {'signature': incoming['signature'], 'names': [], 'counts': {}, 'ambiguous': False})
    if row['signature'] != incoming['signature']:
        raise ValueError('Conflicting Gen II League identity')
    row['names'] = sorted(set(row['names']) | set(incoming['names']))
    for origin, count in incoming['counts'].items():
        row['counts'][origin] = max(row['counts'].get(origin, 0), count)
    row['ambiguous'] |= incoming['ambiguous']
    row['incomplete'] = row.get('incomplete', False) or incoming['incomplete']
    save(db, value)
