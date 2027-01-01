"""Limited TMs and Champion supplies at the Goldenrod Dept. Store: TMs on 5F, supplies on 4F.

It opens to every Champion, whatever the "Extra store items" setting. Only the one planned item is added
to the clerk's BUY list, through the StoreStock hooks, so the purchase runs the cartridge's own menus.

PP Up is priced but not planned: Core does not recognise the Gen II "raise PP of which move" list.
"""
from ..planning.ledger import FIELD_MOVES
from ..planning.values import pp_up_slot
from ..trade.preferences import KEEP
from .marathon import racing
from .requests import queued
from .standdown import stand_down, standing_down

KEY = 'gen2-champion-shop-v1'
PLAN = 'champion_shop'
# Steps between two purchases of a capped offer.
INTERVAL = 1_000_000
# Money kept for ordinary supplies.
RESERVE = 20000
MIN_LEVEL = 50
# Cartridge marts (Goldenrod 5F and Celadon 3F) and Game Corner prizes sell these again and again.
RENEWABLE = frozenset({2, 8, 10, 11, 17, 18, 33, 37, 41, 48, 14, 15, 25, 29, 32, 38})
LIMITED_NUMBERS = tuple(number for number in range(1, 51) if number not in RENEWABLE)
PREMIUM = frozenset({1, 6, 7, 26, 27, 30, 36})
STANDARD = frozenset({3, 16, 19, 22, 23, 24, 28, 35, 42, 44, 47})
# Price of one offer. A capped offer holds several items: the clerk charges price // quantity each.
SUPPLIES = {'PP_UP': 25000, 'RARE_CANDY': 25000, 'MASTER_BALL': 100000, 'ELIXER': 5000,
            'MAX_ELIXER': 10000, 'LEFTOVERS': 25000, 'LUCKY_EGG': 25000}
OFFERS = {'MASTER_BALL': 1, 'RARE_CANDY': 5}
NAMES = {'PP_UP': 'PP Up', 'RARE_CANDY': 'Rare Candy', 'MASTER_BALL': 'Master Ball', 'ELIXER': 'Elixir',
         'MAX_ELIXER': 'Max Elixir', 'LEFTOVERS': 'Leftovers', 'LUCKY_EGG': 'Lucky Egg'}
HELD = ('LEFTOVERS', 'LUCKY_EGG')
# Not bought during training, whose walk heals at the Center for nothing (valid_plan).
PP_MEDICINE = ('MAX_ELIXER', 'ELIXER')
ORDER = ('MASTER_BALL', 'RARE_CANDY', 'LEFTOVERS', 'LUCKY_EGG', 'MAX_ELIXER', 'ELIXER')
TM_MARTS = tuple(f'MART_GOLDENROD_5F_{index}' for index in range(1, 5))
SUPPLY_MART = 'MART_GOLDENROD_4F'
# Pocket slots, leaving one for story items and pickups.
POCKET_ROOM = {'ITEM': 19, 'BALL': 11}
CHECK_DECISIONS = 2000
PLAN_DECISIONS = 8000
PLAN_TRIES = 3


def champion(snapshot):
    return bool(getattr(snapshot, 'hall_of_fame_count', 0))


def limited_tms(data):
    """{TM item id: move id} for the one-time TMs."""
    cached = getattr(data, '_champion_tms', None)
    if cached is None:
        moves = {move['constant']: mid for mid, move in data.moves.items()}
        names = {item: name for name, item in data.items.items() if name.startswith('TM_')}
        cached = {}
        for number in LIMITED_NUMBERS:
            item = data.items[f'TM{number:02d}']
            cached[item] = moves[names[item][3:]]
        try:
            data._champion_tms = cached
        except AttributeError:
            pass
    return cached


def ground_balls(data):
    """Each ball on the ground that holds a one-time TM, as (map constant, object script, event flag, item).

    The flag names the move, as EVENT_ROUTE_27_TM_SOLARBEAM does. The Bug-Catching Contest's copy of the
    National Park repeats the park's own ball under the same flag."""
    cached = getattr(data, '_ground_tms', None)
    if cached is None:
        items = {move: item for item, move in limited_tms(data).items()}
        moves = {move['constant']: mid for mid, move in data.moves.items()}
        cached = []
        for entry in data.maps.values():
            if entry['constant'].endswith('_BUG_CONTEST'):
                continue
            for obj in entry['objects']:
                move = moves.get(obj['event'].partition('_TM_')[2])
                if obj['kind'] == 'OBJECTTYPE_ITEMBALL' and move in items:
                    cached.append((entry['constant'], obj['script'], obj['event'], items[move]))
        cached = tuple(cached)
        try:
            data._ground_tms = cached
        except AttributeError:
            pass
    return cached


def on_ground(snapshot, place):
    """Whether the ball at ``place`` (map constant, object script, event flag) is still there."""
    return not snapshot.event(place[2])


def tm_number(data, item):
    return next(number for number in range(1, 51) if data.items[f'TM{number:02d}'] == item)


def tm_price(data, item):
    number = tm_number(data, item)
    return 50000 if number in PREMIUM else 25000 if number in STANDARD else 10000


def supply_name(data, item):
    return next((name for name in SUPPLIES if data.items.get(name) == item), None)


def offer_price(data, item):
    """What one planned purchase costs in total, or None for an item outside the catalogue."""
    name = supply_name(data, item)
    if name:
        return SUPPLIES[name]
    return tm_price(data, item) if item in limited_tms(data) else None


def quantity(data, item):
    return OFFERS.get(supply_name(data, item), 1)


def unit_price(data, item):
    total = offer_price(data, item)
    return None if total is None else total // quantity(data, item)


def label(data, item):
    name = supply_name(data, item)
    if name:
        return NAMES[name]
    move = data.moves[limited_tms(data)[item]]['name']
    return f'TM{tm_number(data, item):02d} {move}'


def observe(store, snapshot, walking):
    """Start the walking countdowns the first time the run is seen as Champion."""
    if (snapshot.valid and snapshot.started and champion(snapshot)
            and walking.get('available') and store.read(KEY) is None):
        store.set(KEY, {name: {'next_at': walking['total'] + INTERVAL, 'purchased': 0} for name in OFFERS})


def status(store, data, walking=None):
    """The Champion shop panel on the item statistics page."""
    from .steps import STEPS
    value = store.read(KEY) or {}
    walking = walking or store.read(STEPS) or {}
    total = walking.get('total', 0)
    return {'started': bool(value), 'available': bool(walking.get('available')), 'interval': INTERVAL,
            'counter': 'Goldenrod Dept. Store: one-time TMs on 5F, supplies on 4F',
            'offers': [{'item': data.items[name], 'name': NAMES[name], 'quantity': count, 'price': SUPPLIES[name],
                        'remaining': max(0, value.get(name, {}).get('next_at', total + INTERVAL) - total),
                        'purchased': value.get(name, {}).get('purchased', 0)}
                       for name, count in OFFERS.items()]}


def ready(store, data, walking=None):
    """Item ids of capped offers that can be bought now."""
    value = status(store, data, walking)
    if not value or not value['started'] or not value['available']:
        return set()
    return {row['item'] for row in value['offers'] if not row['remaining']}


def consume(store, data, item, walking):
    """Restart a capped offer's countdown after its purchase. False for an uncapped item."""
    name = supply_name(data, item)
    value = store.get(KEY)
    if name not in OFFERS or not value or name not in value:
        return False
    value[name].update(next_at=walking['total'] + INTERVAL, purchased=value[name]['purchased'] + 1)
    store.set(KEY, value)
    return True


def catalogue(data, plan, offers):
    """{mart constant: {item: unit price}} the clerks add for the current plan."""
    if not plan or plan.get('bought') or plan.get('ground'):
        return {}
    item = plan['item']
    if supply_name(data, item) in OFFERS and item not in offers:
        return {}
    price = unit_price(data, item)
    if price is None:
        return {}
    marts = TM_MARTS if item in limited_tms(data) else (SUPPLY_MART,)
    return {mart: {item: price} for mart in marts}


def signature(mon):
    return [mon.species, mon.trainer_id, list(mon.dvs), mon.nick]


def moves_power(data, mon, moves, level=None):
    from pokecore.gen2.battle_power import battle_power
    return battle_power({'species': mon.species, 'level': level or mon.level, 'dvs': mon.dvs,
                         'stat_exp': (65535,) * 5 if level else mon.stat_exp, 'moves': list(moves),
                         'friendship': mon.friendship}, data)


def upgrade(data, mon, item):
    """{'gain': Battle Power added at level 100, 'replace': move or None}, or None for no real gain."""
    move = limited_tms(data).get(item)
    if (move is None or mon.egg or mon.level < MIN_LEVEL or mon.hp <= 0 or mon.status
            or move in mon.moves or move not in data.species[mon.species]['machines']):
        return None
    # Save the one copy when this partner will learn the same move by level.
    if any(level > mon.level and learned == move for level, learned in data.species[mon.species]['learnset']):
        return None
    current = moves_power(data, mon, mon.moves)
    before = moves_power(data, mon, mon.moves, 100)
    if current is None or before is None:
        return None
    best = None
    for slot, old in enumerate(list(mon.moves) + [0] * (4 - len(mon.moves))):
        if old in FIELD_MOVES:
            continue
        changed = [move if index == slot else known for index, known in
                   enumerate(list(mon.moves) + [0] * (4 - len(mon.moves)))]
        changed = [known for known in changed if known]
        after = moves_power(data, mon, changed, 100)
        now = moves_power(data, mon, changed)
        if after is None or now is None or now <= current:
            continue
        if best is None or after > best[0]:
            best = (after, old)
    if best is None or best[0] - before <= max(1, before * 0.08):
        return None
    return {'gain': best[0] - before, 'replace': best[1] or None}


def best_tm(data, snapshot, *, owned):
    """Plan the largest level 100 Battle Power gain from a limited TM, bought or already owned."""
    if not champion(snapshot):
        return None
    bag = dict(snapshot.items)
    return _best(data, snapshot, [item for item in sorted(limited_tms(data)) if bool(bag.get(item)) == owned
                                  and (owned or snapshot.money >= tm_price(data, item) + RESERVE)])


def ground_tm(data, snapshot):
    """Plan the largest gain from a one-time TM still on the ground, which is free."""
    if not champion(snapshot):
        return None
    bag = dict(snapshot.items)
    places = {item: (place, script, event) for place, script, event, item in ground_balls(data)
              if not bag.get(item) and not snapshot.event(event)}
    plan = _best(data, snapshot, sorted(places))
    return plan and {**plan, 'ground': places[plan['item']]}


def _best(data, snapshot, items):
    options = []
    for item in items:
        for index, mon in enumerate(snapshot.party):
            change = upgrade(data, mon, item)
            if change is not None:
                options.append((change['gain'], -tm_price(data, item), -index, -item, change['replace']))
    if not options:
        return None
    _, _, index, item, replace = max(options)
    mon = snapshot.party[-index]
    return {'item': -item, 'target': -index, 'signature': signature(mon), 'replace': replace, 'quantity': 1}


def owned_anywhere(data, snapshot, item):
    return (dict(snapshot.items).get(item, 0) > 0
            or any(getattr(mon, 'held_item', 0) == item for mon in (*snapshot.party, *snapshot.stored)))


def queued_slots(policy, snapshot):
    """The party slots of the Pokémon in the request queue, which no Rare Candy goes to."""
    return frozenset(slot for slot, mon in enumerate(snapshot.party) if queued(policy, mon))


def candy_slots(snapshot, kept):
    """The party slots a Rare Candy may go to, whatever their HP."""
    return [slot for slot, mon in enumerate(snapshot.party) if 30 <= mon.level < 100 and slot not in kept]


def recipient(data, snapshot, name, kept=()):
    """The party slot a supply is for, or None when no partner needs it. ``kept`` slots get no Rare Candy."""
    party = [(index, mon) for index, mon in enumerate(snapshot.party) if not mon.egg]
    if name == 'PP_UP':
        candidates = [index for index, mon in party if pp_up_slot(mon, data.moves) is not None]
    elif name == 'RARE_CANDY':
        open_slots = candy_slots(snapshot, kept)
        candidates = [index for index, mon in party if index in open_slots and mon.hp > 0]
    elif name in HELD:
        if owned_anywhere(data, snapshot, data.items[name]):
            return None
        candidates = [index for index, mon in party if not mon.held_item and mon.level >= MIN_LEVEL
                      and (name == 'LEFTOVERS' or mon.level < 100)]
        if name == 'LUCKY_EGG':
            # The egg helps a partner still growing most, so the lowest level gets it.
            return min(candidates, key=lambda index: snapshot.party[index].level) if candidates else None
    else:
        candidates = [index for index, mon in party if mon.level >= 35 and mon.hp > 0]
    return max(candidates, key=lambda index: snapshot.party[index].level) if candidates else None


def room(data, snapshot, item):
    if item in limited_tms(data):
        return True
    pocket = data.item_attributes[item]['pocket']
    return len(snapshot.pockets.get('balls' if pocket == 'BALL' else 'items', ())) < POCKET_ROOM.get(pocket, 19)


def wants_item_entry(data, snapshot, plan):
    """Whether a held plan still needs a new items-pocket entry."""
    if not plan or plan.get('bought'):
        return False
    item = plan['item']
    return (item not in limited_tms(data) and data.item_attributes.get(item, {}).get('pocket') == 'ITEM'
            and not dict(snapshot.items).get(item))


def best_supply(data, snapshot, offers, *, training=False, kept=()):
    if not champion(snapshot):
        return None
    for name in ORDER:
        item = data.items[name]
        target = recipient(data, snapshot, name, kept)
        if target is None:
            continue
        plan = {'item': item, 'target': target, 'signature': signature(snapshot.party[target]),
                'replace': None, 'quantity': OFFERS.get(name, 1), 'supply': True}
        if valid_plan(data, snapshot, plan, offers, training=training, kept=kept):
            return plan
    return None


def valid_plan(data, snapshot, plan, offers, *, training=False, kept=()):
    """Whether a purchase plan still makes sense before the item is bought."""
    item, target = plan['item'], plan['target']
    price = offer_price(data, item)
    if (price is None or not champion(snapshot) or not 0 <= target < len(snapshot.party)
            or signature(snapshot.party[target]) != plan['signature']):
        return False
    mon = snapshot.party[target]
    name = supply_name(data, item)
    if name is None:
        if upgrade(data, mon, item) is None:
            return False
    elif name in OFFERS and item not in offers:
        return False
    elif name == 'PP_UP' and pp_up_slot(mon, data.moves) is None:
        return False
    elif name == 'RARE_CANDY' and target not in candy_slots(snapshot, kept):
        return False
    elif name in PP_MEDICINE and training:
        return False
    elif recipient(data, snapshot, name, kept) is None:
        return False
    paid = on_ground(snapshot, plan['ground']) if plan.get('ground') else snapshot.money >= price + RESERVE
    return (not dict(snapshot.items).get(item) and room(data, snapshot, item)
            and paid and plan.get('quantity') == quantity(data, item))


def choose(data, snapshot, offers, *, training=False, kept=()):
    return (ground_tm(data, snapshot) or best_tm(data, snapshot, owned=False)
            or best_supply(data, snapshot, offers, training=training, kept=kept))


def plan_key(item):
    return f'champion_shop:{item}'


def _shop(data, mart):
    for entry in data.maps.values():
        for shop in entry['shops']:
            if shop['mart'] == mart:
                return entry, shop
    return None, None


def journey(policy, snapshot, Goal):
    state = policy.collection
    if not champion(snapshot):
        state.pop(PLAN, None)
        return None
    data = policy.data
    offers = getattr(policy, 'shop_offers', None) or set()
    training, kept = bool(state.get('training')), queued_slots(policy, snapshot)
    plan = state.get(PLAN)
    if plan and not plan.get('bought') and standing_down(policy, plan_key(plan['item'])):
        # A load can bring back a plan that stood down after its save. The retry tables outlive the load
        # (supervision.Tables.adopt).
        state.pop(PLAN, None)
        plan = None
    if plan and not plan.get('bought'):
        if dict(snapshot.items).get(plan['item'], 0) > plan.get('initial', 0):
            plan = state[PLAN] = {**plan, 'bought': True}
        elif (policy.decisions - plan['started'] > PLAN_DECISIONS
              or not valid_plan(data, snapshot, plan, offers, training=training, kept=kept)):
            if policy.decisions - plan['started'] > PLAN_DECISIONS:
                stand_down(policy, plan_key(plan['item']))
            state.pop(PLAN, None)
            state['champion_check'] = policy.decisions + CHECK_DECISIONS
            plan = None
    if plan and plan.get('bought'):
        return None
    if plan is None:
        from .training import handing_over
        # A purchase could fill the bag entry that the Take of the trainee's item needs.
        if policy.decisions < state.get('champion_check', 0) or handing_over(policy, snapshot):
            return None
        state['champion_check'] = policy.decisions + CHECK_DECISIONS
        plan = choose(data, snapshot, offers, training=training, kept=kept)
        if plan is None or standing_down(policy, plan_key(plan['item'])):
            return None
        if plan.get('ground') and racing(policy):
            return None
        plan.update(started=policy.decisions, tries=0, initial=dict(snapshot.items).get(plan['item'], 0))
        state[PLAN] = plan
    if plan.get('ground'):
        # The walk's own press at a reached person goal picks the ball up.
        place, script, _ = plan['ground']
        return policy.person(snapshot, 'collection_fetch_tm', f'Collect {label(data, plan["item"])}', place, script)
    marts = TM_MARTS if plan['item'] in limited_tms(data) else (SUPPLY_MART,)
    for mart in marts:
        entry, shop = _shop(data, mart)
        if entry is not None and policy.clerk_present(snapshot, entry, shop):
            count = plan['quantity']
            name = label(data, plan['item'])
            text = f'Buy {f"{count} × " if count > 1 else ""}{name} at the department store'
            return policy.person(snapshot, 'collection_champion_shop', text, entry['constant'], shop['script'])
    return None


def arrive(policy, snapshot):
    if policy.goal.key != 'collection_champion_shop':
        return None
    plan = policy.collection.get(PLAN)
    if not plan or plan.get('bought'):
        return 'b'
    plan['tries'] += 1
    if plan['tries'] > PLAN_TRIES:
        stand_down(policy, plan_key(plan['item']))
        policy.collection.pop(PLAN, None)
        return 'b'
    from .menus import Buy
    policy.menu = Buy(plan['item'], plan['quantity'], dict(snapshot.items).get(plan['item'], 0))
    return 'wait'


def use(policy, snapshot):
    """The menu task that puts a bought or owned item to use, or None."""
    if not champion(snapshot) or snapshot.in_battle:
        return None
    from .menus import Give, Teach, UseOn
    data, state = policy.data, policy.collection
    bag = dict(snapshot.items)
    # Battle Power is costly, so nothing is recomputed while the bag and team stay the same.
    key = (tuple(snapshot.items), state.get(PLAN, {}).get('bought'),
           tuple((mon.species, mon.level, tuple(mon.moves), mon.held_item, mon.hp > 0, mon.status, mon.egg)
                 for mon in snapshot.party), queued_slots(policy, snapshot))
    if getattr(policy, '_champion_idle', None) == key:
        return None
    task = _use(policy, snapshot, data, state, bag, Give, Teach, UseOn)
    policy._champion_idle = None if task is not None else key
    return task


def _use(policy, snapshot, data, state, bag, Give, Teach, UseOn):
    owned = best_tm(data, snapshot, owned=True)
    if owned:
        return Teach(limited_tms(data)[owned['item']], owned['target'], replace_move=owned['replace'])
    plan = state.get(PLAN)
    if plan and plan.get('bought') and not bag.get(plan['item']):
        state.pop(PLAN, None)
        plan = None
    candy = data.items['RARE_CANDY']
    if bag.get(candy) and plan and plan.get('bought') and plan['item'] == candy:
        kept = queued_slots(policy, snapshot)
        target = next((index for index in candy_slots(snapshot, kept)
                       if signature(snapshot.party[index]) == plan['signature'] and snapshot.party[index].hp > 0), None)
        if target is None:
            target = recipient(data, snapshot, 'RARE_CANDY', kept)
        if target is not None:
            return UseOn(candy, target, bag[candy])
        state.pop(PLAN, None)
    if plan and plan.get('bought'):
        name = supply_name(data, plan['item'])
        if name in HELD:
            slot = next((index for index, mon in enumerate(snapshot.party)
                         if signature(mon) == plan['signature'] and not mon.held_item), None)
            if slot is None:
                slot = recipient_for_held(data, snapshot, name)
            task = Give(plan['item'], slot) if slot is not None else None
            if task is None or policy.allowed(task, snapshot):
                # A Give the game refused recently keeps the plan for later.
                state.pop(PLAN, None)
            return task
        if name is not None and name != 'RARE_CANDY':
            state.pop(PLAN, None)
    return _found_candy(policy, snapshot, candy, bag.get(candy, 0), UseOn)


def _found_candy(policy, snapshot, candy, held, UseOn):
    """The task that gives a Rare Candy the game did not buy to the Pokémon in training, or None. The journal tells of
    it once the bag holds one less. One a person locked gets none."""
    from .collection import plan_events
    from .release import holds
    from .training import trainee_index
    state, slot = policy.collection, trainee_index(policy, snapshot)
    given = state.pop('candy', None)
    if given and held < given[1]:
        giver = ' from Buena' if (state.get('sights') or {}).get('buena_prize', (0, 0))[1] else ''
        plan_events(policy).append({'type': 'item', 'title': f'Gave {given[0]} a Rare Candy{giver}', 'priority': 1})
    preferences = policy.trade_preferences() if hasattr(policy, 'trade_preferences') else {}
    locked = {key for key, value in preferences.items() if (value or {}).get('state') == KEEP}
    if (not held or slot not in candy_slots(snapshot, queued_slots(policy, snapshot)) or not snapshot.party[slot].hp
            or holds(locked, snapshot.party[slot])):
        return None
    state['candy'] = [policy.data.species[snapshot.party[slot].species]['name'], held]
    return UseOn(candy, slot, held)


def recipient_for_held(data, snapshot, name):
    party = [(index, mon) for index, mon in enumerate(snapshot.party) if not mon.egg and not mon.held_item]
    if not party:
        return None
    pick = min if name == 'LUCKY_EGG' else max
    return pick(party, key=lambda pair: pair[1].level)[0]


def elixir(data, snapshot, mon):
    """The Max Elixir or Elixir that restores a partner whose attacking move ran out of PP, or None."""
    if mon.egg or mon.hp <= 0 or not any(move and not pp and data.moves.get(move, {}).get('power')
                                         for move, pp in zip(mon.moves, mon.pp)):
        return None
    bag = dict(snapshot.items)
    return next((data.items[name] for name in PP_MEDICINE if bag.get(data.items[name])), None)
