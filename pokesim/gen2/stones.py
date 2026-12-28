"""Where the evolution stone a person's request needs comes from."""
from __future__ import annotations

from . import store_stock
from .item_sources import PHONE_GIFTS, phones, pickups

NO_SOURCE = 'The one-time gifts are used up and “Extra store items” is off'
# Stones every game gives again and again (item_sources), with when the next one comes.
REPEATED = {'MOON_STONE': 'The Clefairy dance is on Monday night',
            'SUN_STONE': 'The Bug-Catching Contest is on Tuesday, Thursday and Saturday'}


def name_of(data, item):
    return next(name for name, number in data.items.items() if number == item)


def missing(policy, snapshot, item):
    """Why this cartridge can no longer get the stone, in plain words, or None when it can."""
    data = policy.data
    name = name_of(data, item)
    if (dict(snapshot.items).get(item) or store_stock.enabled() or name in REPEATED
            or data.game == 'crystal' and name in PHONE_GIFTS or store_stock.gift_left(policy, snapshot, name)):
        return None
    shown = store_stock.shown_for(data, name)
    if shown is not None and not snapshot.event(f'EVENT_GOT_{name}_FROM_BILLS_GRANDPA'):
        return f'Bill’s grandfather wants to see {data.species[shown]["name"]} first, and none is here'
    return NO_SOURCE


def fetch(policy, snapshot, mem, Goal, item):
    """(the next step to the stone, None), or (None, why it waits). A wait costs the request no time, so the bot's
    own work goes on until the day or the call comes."""
    from .contest import journey as contest
    from .quests import stones
    why = missing(policy, snapshot, item)
    if why:
        return None, why
    data = policy.data
    name, stone = name_of(data, item), data.item_names.get(item, 'stone')
    sources = [lambda: pickups(policy, snapshot, mem, Goal)]
    if store_stock.gift_left(policy, snapshot, name):
        sources.append(lambda: stones(policy, snapshot, Goal))
    sources += [lambda: store_stock.journey(policy, snapshot, Goal), lambda: phones(policy, snapshot, mem, Goal)]
    if name == 'SUN_STONE':
        sources.append(lambda: contest(policy, snapshot, Goal))
    for source in sources:
        goal = source()
        if goal is not None and not goal.waits:
            return goal, None
    if store_stock.enabled() and snapshot.money < store_stock.price(data, item):
        return None, f'Needs money for the {stone}'
    return None, REPEATED.get(name, f'No friend has called about the {stone} yet')
