"""What a person can ask of a Generation II adventure (``policy.request_options``). It changes nothing in the run."""
from __future__ import annotations

from pokecore.gen2.ram import experience_at

from ..planning.cost import FRAMES_PER_BATTLE
from ..planning.queue import EVOLVE, HUNT, TRAIN
from ..trade.preferences import answers, assign, blocked as unclear
from . import places, stones, store_stock
from .collection import CONTEST_FRAMES, ERRAND_FRAMES
from .training import site

GONE = 'That Pokémon is not in the party or the PC'
BY_TRADE = 'It evolves only by trade'
LEVELS = range(10, 101, 10)
# Walks, healing and switching take as long again as the battles of a training.
TRAINING_SHARE = 2


def options(policy, snapshot, mem, kind, target):
    if kind == HUNT:
        return hunt(policy, snapshot, target['species'])
    if kind not in (TRAIN, EVOLVE):
        raise ValueError('Choose what to ask for')
    mon, why = subject(snapshot, target)
    return (train if kind == TRAIN else evolve)(policy, snapshot, mon, why)


def hunt(policy, snapshot, species):
    blocked = places.blocked(policy, species)
    rows = []
    for place in places.places(policy, species):
        frames = {key: None if key in blocked else round(places.frames(policy, snapshot, place, key)) for key in places.ODDS}
        rows.append({'key': place.key, 'label': places.label(policy.data, place),
                     'why': blocked.get('any') or places.closed(policy, snapshot, place),
                     'frames': frames, 'blocked': dict(blocked)})
    rows.sort(key=lambda row: (row['why'] is not None, row['frames']['any'] or 0, row['key']))
    return {'offered': bool(rows), 'why': None if rows else places.NOT_WILD,
            'name': policy.data.species[species]['name'], 'places': rows,
            'success': {key: blocked.get(key) for key in places.ODDS if key != 'any'}}


def subject(snapshot, target):
    """(the held Pokémon ``target`` names, why it cannot be told from another or None). ``box`` and ``position`` count
    from 1 as the pages list them, and a party Pokémon has no box."""
    mons = [*snapshot.party, *snapshot.stored]
    rows = [mon.to_dict(egg_view=True) for mon in mons]
    assign(rows)
    found = [(mon, row) for mon, row in zip(mons, rows) if answers(row, target['key'])]
    if not found:
        raise ValueError(GONE)
    spot = target.get('box'), target.get('position')
    mon, row = next(((mon, row) for mon, row in found if mon.box is not None and (mon.box + 1, mon.position + 1) == spot),
                    found[0])
    return mon, unclear(row) or None


def train(policy, snapshot, mon, why):
    data = policy.data
    levels = [] if mon.egg else [level for level in LEVELS if level > mon.level]
    reward = _battle_reward(policy, snapshot, mon) if levels else None

    def frames(level):
        needed = experience_at(level, data.species[mon.species]['growth']) - mon.experience
        return None if reward is None else round(needed / reward * FRAMES_PER_BATTLE * TRAINING_SHARE)
    evolves = any(evo['method'] in {'level', 'happiness', 'stat'} for evo in data.species[mon.species]['evolutions'])
    return {'offered': bool(levels), 'why': why, 'name': data.species[mon.species]['name'], 'level': mon.level,
            'levels': levels, 'evolves': evolves, 'frames': {str(level): frames(level) for level in levels}}


def _battle_reward(policy, snapshot, mon):
    """The experience ``mon`` gets from one wild battle where it would train, or None with no such place. An Exp.
    Share holder gets half, and a Pokémon that leads and is switched out gets as much."""
    data = policy.data
    place = site(policy, snapshot, {}, mon)
    if place is None:
        return None
    rows = [row for row in data.encounters if row['map'] == data.map_ids[place] and row['method'] == 'grass']
    paid = sum(row['chance'] * data.species[row['species']]['base_exp'] * row['level'] / 7 for row in rows)
    return paid / sum(row['chance'] for row in rows) / 2


def evolve(policy, snapshot, mon, why):
    data = policy.data
    evolutions = [] if mon.egg else data.species[mon.species]['evolutions']
    trades = [data.species[evo['species']]['name'] for evo in evolutions if evo['method'] == 'trade']
    choices = []
    for evo in evolutions:
        if evo['method'] == 'item':
            item = data.items[evo['requirements'][0]]
            short = stones.missing(policy, snapshot, item)
            choices.append({'into': evo['species'], 'name': data.species[evo['species']]['name'], 'item': item,
                            'item_name': data.item_names.get(item, ''), 'why': short,
                            'frames': None if short else _stone_frames(snapshot, evo['requirements'][0], item)})
    return {'offered': bool(choices or trades), 'why': why or (None if choices else BY_TRADE if trades else None),
            'name': data.species[mon.species]['name'], 'trade': trades, 'choices': choices}


def _stone_frames(snapshot, name, item):
    """The frames of the errands. The wait for a day or a call costs a request no time."""
    if dict(snapshot.items).get(item):
        return ERRAND_FRAMES
    return ERRAND_FRAMES + (CONTEST_FRAMES if name == 'SUN_STONE' and not store_stock.enabled() else ERRAND_FRAMES)
