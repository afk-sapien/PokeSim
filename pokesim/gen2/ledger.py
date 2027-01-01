"""The resource ledger's view of a Gold, Silver or Crystal snapshot: bag, box, party and money."""
from collections import Counter, defaultdict
from dataclasses import replace
import math

from pokecore.gen2.battle_power import NO_DIRECT_DAMAGE

from ..planning import boss, medicine, throws
from ..planning.decide import BAG_FULL
from ..planning.ledger import BOX, HP, MONEY, PARTY, PP, PRICELESS, Ledger, Need, Resources, Shortfall, Unit
from ..planning.stance import HUNT
from ..runtime.ledger import pokemon_key
from . import champion_shop
from .champion_shop import SUPPLIES
from .menus import ChangeBox, Release
from .release import free_box, headroom
from .standdown import stand_down, standing_down

# A Pokémon under this share of its HP sends the run to a Pokémon Center.
HEAL_LINE = 0.6
# Levels a lead may stand behind the party's strongest before that one goes in front.
LEAD_LAG = 5
# How the move table names the attacks the boss check weighs apart (planning/boss.py).
EFFECTS = boss.Effects(
    hits={'EFFECT_MULTI_HIT': 3, 'EFFECT_DOUBLE_HIT': 2, 'EFFECT_POISON_MULTI_HIT': 2},
    # Explosion shares Selfdestruct's effect.
    self_ko=frozenset({'EFFECT_SELFDESTRUCT'}),
    level=frozenset({'EFFECT_LEVEL_DAMAGE', 'EFFECT_PSYWAVE'}),
    fixed={'EFFECT_STATIC_DAMAGE': 0})
# Distinct entries each Gen 2 pocket holds.
POCKET_SLOTS = {'items': 20, 'balls': 12}
PARTY_SIZE = 6
STACK = 99
# Items each plan uses from the bag. wanted_items adds the evolution items.
WANTS = {
    'training': ('EXP_SHARE', 'EVERSTONE', 'HP_UP', 'PROTEIN', 'IRON', 'CARBOS', 'CALCIUM'),
    'battle': ('FULL_RESTORE', 'MAX_POTION', 'HYPER_POTION', 'SUPER_POTION', 'POTION', 'MAX_REVIVE', 'REVIVE',
               'FULL_HEAL', 'ANTIDOTE', 'AWAKENING', 'PARLYZ_HEAL', 'BURN_HEAL', 'ICE_HEAL'),
    'champion shop': tuple(SUPPLIES),
    'battle tower': ('PRZCUREBERRY', 'LEFTOVERS'),
    # Kurt looks for it in the bag only.
    'level balls': ('RED_APRICORN',),
}
# Of no use to any plan, so a visit to the PC stores them (training.arrive).
UNUSED = ('GOLD_LEAF', 'DRAGON_FANG', 'POLKADOT_BOW', 'X_ACCURACY')
# Sold for money when the wallet runs dry, so they leave the bag last.
VALUABLES = ('NUGGET', 'PEARL', 'BIG_PEARL', 'STARDUST', 'STAR_PIECE')
# Added to a valuable's worth so every ordinary entry goes before any valuable.
VALUABLE = 10 ** 7


def pocket(data, item):
    return 'balls' if data.item_attributes[item]['pocket'] == 'BALL' else 'items'


def needs(data, snapshot, item):
    name = pocket(data, item)
    count = dict(snapshot.pockets.get(name, ())).get(item, 0)
    if count and count < STACK:
        return Need()
    return Need(pocket_slots={name: 1})


def wanted_items(data):
    wanted = {data.items[name] for names in WANTS.values() for name in names if name in data.items}
    wanted |= {data.items[req] for entry in data.species.values() for evo in entry['evolutions']
               if evo['method'] in ('item', 'trade') for req in evo['requirements'] if req in data.items}
    return wanted


def kept_item(data, snapshot, mon, trade=False):
    """The item ``mon`` holds that must stay in the save, or None when it may leave with ``mon``.

    Every way a Pokémon leaves the save must ask this first, or the last copy of a wanted item is lost with it. A
    Cable Club trade (``trade``) may spend the item ``mon`` evolves by.
    """
    item = mon.held_item
    if not item or item not in wanted_items(data):
        return None
    if trade and any(evolution['method'] == 'trade' and data.items.get(requirement) == item
                     for evolution in data.species.get(mon.species, {}).get('evolutions', ())
                     for requirement in evolution['requirements']):
        return None
    if dict(snapshot.pockets.get(pocket(data, item), ())).get(item):
        return None
    # Counted rather than matched, as ``mon`` can be a record from an earlier snapshot.
    holders = sum(row.held_item == item for row in snapshot.party + snapshot.stored)
    return item if holders <= 1 else None


def units(data, snapshot):
    wanted = wanted_items(data)
    valuables = {data.items[name] for name in VALUABLES if name in data.items}
    rows = []
    for item, count in snapshot.pockets.get('items', ()):
        attributes = data.item_attributes.get(item, {})
        if item in wanted or attributes.get('pocket') != 'ITEM':
            value = PRICELESS
        else:
            value = attributes['price'] * count + (VALUABLE if item in valuables else 0)
        rows.append(Unit(('item', item), 'items', value, 'deposit', detail=item, order=(item,)))
    return tuple(rows)


def read(data, snapshot, kinds=None, boxes=None):
    """Free room of every kind, and the units that free ``kinds``, every kind when None. ``boxes`` lists the box units
    for a snapshot."""
    wanted = (lambda kind: True) if kinds is None else kinds.__contains__
    free = {name: size - len(snapshot.pockets.get(name, ())) for name, size in POCKET_SLOTS.items()}
    free[BOX] = headroom(snapshot)
    free[PARTY] = PARTY_SIZE - len(snapshot.party)
    found = units(data, snapshot) if wanted('items') else ()
    if boxes is not None and wanted(BOX):
        found += tuple(boxes(snapshot))
    return Resources(free, snapshot.money, found)


def ledger(data, boxes=None):
    return Ledger(lambda snapshot, kinds: read(data, snapshot, kinds, boxes))


def attack_strength(data, mon, move):
    """How hard ``move`` hits for ``mon`` against no foe in particular, or 0 for a move with no power."""
    return boss.attack_strength(data.moves.get(move, {}), data.species.get(mon.species, {}).get('types', ()),
                                mon.level, EFFECTS)


def strong_pp(data, mon):
    """Uses left of the attacks within boss.STRONG_SHARE of ``mon``'s strongest, or None with no attack."""
    strengths = [0 if data.moves.get(move, {}).get('effect') in NO_DIRECT_DAMAGE else attack_strength(data, mon, move)
                 for move in mon.moves]
    return boss.strong_uses(strengths, mon.pp) if any(strengths) else None


def fighter(data, mon):
    """``mon`` as the boss check reads it (planning/boss.py)."""
    return boss.fighter(mon.hp, mon.max_hp, [attack_strength(data, mon, move) for move in mon.moves], mon.pp,
                        getattr(mon, 'max_pp', ()) or [data.moves.get(move, {}).get('pp', 0) for move in mon.moves])


def fighters(data, snapshot):
    return tuple(fighter(data, mon) for mon in snapshot.party if not mon.egg)


def fight_room(data, mon):
    """How much of its walk ``mon`` has left before it needs a Pokémon Center, from 0 to 1: the lesser of its HP share
    above the heal line and its share of strong PP."""
    if mon.egg or mon.status:
        return 0
    line = math.ceil(mon.max_hp * HEAL_LINE)
    row = fighter(data, mon)
    if not row.strong_max:
        return 0
    return min(max(0, mon.hp - line + 1) / max(1, mon.max_hp - line + 1), row.strong_pp / row.strong_max)


def league_bag(data, snapshot):
    inventory = dict(snapshot.items)
    return tuple(boss.Medicine(data.items[name], kind, amount) for name, (kind, amount) in MEDICINE.items()
                 if name in data.items and inventory.get(data.items[name]))


def league_treatment(data, snapshot):
    """The next item to use between League rooms as (party slot, item, move slot or None), or None."""
    slots = [slot for slot, mon in enumerate(snapshot.party) if not mon.egg]
    members = [boss.Member(mon.level, mon.hp, mon.max_hp, tuple(attack_strength(data, mon, move) for move in mon.moves),
                           tuple(mon.pp), tuple(getattr(mon, 'max_pp', ()) or
                                                (data.moves.get(move, {}).get('pp', 0) for move in mon.moves)))
               for mon in (snapshot.party[slot] for slot in slots)]
    found = boss.treatment(members, league_bag(data, snapshot))
    if found is None:
        return None
    index, chosen, move = found
    return slots[index], chosen.item, move


def battle_room(data, snapshot):
    """The HP and PP the party can spend before a Pokémon Center is due.

    HP is the fewest points any member has above the heal line, 0 with a status. PP is the most strong uses any
    member near the top level (LEAD_LAG) has, so a low partner never keeps a spent team walking. The others count
    only when none of those has an attack. With no attack at all PP is 1. Either at zero means a heal is due.
    """
    return members_room(data, [mon for mon in snapshot.party if not mon.egg])


def members_room(data, mons):
    hp = min((0 if mon.status else max(0, mon.hp - math.ceil(mon.max_hp * HEAL_LINE) + 1) for mon in mons), default=0)
    attackers = [(mon.level, left) for mon in mons if (left := strong_pp(data, mon)) is not None]
    top = max((mon.level for mon in mons), default=0)
    fit = [left for level, left in attackers if level + LEAD_LAG >= top]
    return {HP: hp, PP: max(fit or [left for _, left in attackers], default=1)}


def battle_ledger(data):
    """A ledger of the party's HP and PP alone."""
    return Ledger(lambda snapshot, kinds: Resources(battle_room(data, snapshot)))


def walk_spent(data, snapshot, goal='walk'):
    from ..planning.stance import budget_spent
    books = battle_ledger(data)
    return budget_spent(books, goal, books.snapshot(snapshot))


# The field cures by the status bits each clears.
CURES = (('ANTIDOTE', 8), ('AWAKENING', 7), ('PARLYZ_HEAL', 64), ('BURN_HEAL', 16), ('ICE_HEAL', 32),
         ('FULL_HEAL', 255))
# The cures the shop adds by preference, and how many.
CURE_NAMES, CURE_STOCK = ('ANTIDOTE', 'FULL_HEAL'), 2


def medicines(data, items):
    """The restores and cures in the bag ``items``."""
    restores = {name: amount or medicine.ALL_HP for name, (kind, amount) in MEDICINE.items() if kind == boss.RESTORE}
    cures = dict(CURES, FULL_RESTORE=255)
    return (medicine.Medicine(price(data, name), data.items[name], restores.get(name, 0), cures.get(name, 0))
            for name in restores | cures if items.get(data.items[name], 0) > 0)


def cured(data, snapshot):
    """``snapshot`` once the field cures in the bag clear what they can. The heal check reads this view, so a status
    the run can cure where it stands sends it to no Pokémon Center."""
    if not any(getattr(mon, 'status', 0) for mon in snapshot.party):
        return snapshot
    stock = dict(snapshot.items)
    party = []
    for mon in snapshot.party:
        cure = None if mon.egg else medicine.cheapest_cure(medicines(data, stock), mon)
        if cure is not None:
            stock[cure] -= 1
            mon = replace(mon, status=0)
        party.append(mon)
    return replace(snapshot, party=tuple(party))


def cure_wanted(policy, snapshot):
    """Whether the shop adds field cures. Only a map whose clerk is there and sells one counts, so no trip is made for
    cures alone. A held Champion shop plan keeps the bag entry its item needs."""
    data = policy.data
    entries = len(snapshot.pockets.get('items', ()))
    if entries >= POCKET_SLOTS['items']:
        return False
    if (entries + 1 >= champion_shop.POCKET_ROOM['ITEM']
            and champion_shop.wants_item_entry(data, snapshot, policy.collection.get(champion_shop.PLAN))):
        return False
    inventory = dict(snapshot.items)
    if any(inventory.get(data.items[name], 0) for name, _ in CURES):
        return False
    sold = {data.items[name] for name in CURE_NAMES}
    entry = data.maps.get(snapshot.map, {})
    return any(sold.intersection(shop['items']) and policy.clerk_present(snapshot, entry, shop)
               for shop in entry.get('shops', ()))


# Added to a boxed spare's PC score (pcvalue.py).
PLAIN, HELD = 1, 10
# A box change saves the game and takes about as long as a release.
BOX_CHANGE = 10


def moved(snapshot, mon):
    return 0 if mon.box == snapshot.active_box else BOX_CHANGE


def member(mon):
    return [mon.species, mon.trainer_id, list(mon.dvs)]


def box_units(policy, snapshot, allowed=lambda mon: True):
    """Boxed Pokémon that could go to free a slot, worth least first.

    An owner's release request goes first, then the order of pcvalue.turns. A released Pokémon's item is lost with it,
    so its price counts too. Taking the item off first needs a free party slot and a bag entry, and is the only way for
    an item some plan wants, unless the party is full and another copy stays.
    """
    from ..planning.ledger import box_wanted, stock_wanted
    from ..pcvalue import deadlocked, queue, releases, requested, turns
    from .release import release_rated
    from .standdown import standing_down
    data = policy.data
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    # Read for the journal's notice (pcvalue.full_notice).
    policy.pc_deadlock = deadlocked(rated, headroom(snapshot))
    # A kept copy and the trade stock join the visit only at the last place.
    visit = {row.entry.slot: index for index, row in
             enumerate(releases(rated, max(box_wanted(headroom(snapshot), True), len(requested(rated)), 1),
                                snapshot.active_box, kept=stock_wanted(headroom(snapshot))))}
    wanted = wanted_items(data)
    bag = dict(snapshot.pockets.get('items', ()))
    party_full = len(snapshot.party) >= PARTY_SIZE
    holders = Counter(row.held_item for row in snapshot.party + snapshot.stored if row.held_item)
    turn, groups = turns(rated), defaultdict(list)
    for rank, row in enumerate(queue(rated)):
        mon = row.entry.record
        if not allowed(mon):
            continue
        key = ('mon', mon.box, mon.position)
        rows = groups[turn(row)]
        worth = 0 if row.entry.requested else visit.get(row.entry.slot, len(visit) + row.score)
        base = PLAIN + worth + moved(snapshot, mon)
        if not mon.held_item:
            rows.append(Unit(key, BOX, base, 'release', detail=mon, order=(0, rank)))
            continue
        price = data.item_attributes.get(mon.held_item, {}).get('price', 0)
        lost = price // 2 if bag.get(mon.held_item) else price
        if mon.held_item not in wanted:
            rows.append(Unit(key, BOX, HELD + base + lost, 'release', detail=mon, order=(1, rank)))
        elif party_full and (bag.get(mon.held_item) or holders[mon.held_item] > 1):
            # A full party cannot withdraw the holder to take its item off. Another copy of the item stays, so no
            # plan loses it. Without this the refill releases copies kept for trade instead.
            rows.append(Unit(key, BOX, HELD + base + lost, 'release', detail=mon, order=(1, rank)))
        if standing_down(policy, unequip_key(mon)):
            continue
        need = needs(data, snapshot, mon.held_item)
        rows.append(Unit(key, BOX, HELD + base, 'unequip', needs=Need(pocket_slots=need.pocket_slots, party_slots=1),
                         detail=mon, order=(1, rank)))
    # A box change or a held item's price must not put a later turn first, so each moves past the dearest one before it.
    found, dearest = [], 0
    for _, units in sorted((turn, units) for turn, units in groups.items() if units):
        rise = max(dearest + 1 - min(unit.value for unit in units), 0)
        found += [replace(unit, value=unit.value + rise) for unit in units]
        dearest = max(unit.value for unit in found)
    return found


UNEQUIP = 'unequip:'


def unequip_key(mon):
    return UNEQUIP + str(member(mon))


def unequip_step(policy, snapshot):
    """The next PC step for a spare whose item comes off before it goes, or None when none is under way.

    The spare is withdrawn, its item taken, and it goes back to its box and is released from there. A refused step
    stands the spare down, and one already withdrawn goes back to the box with its item.
    """
    from .menus import Storage, Take
    from .standdown import stand_down
    state = policy.collection
    wanted = state.get('unequip')
    if not wanted:
        return None
    mon = next((row for row in snapshot.party + snapshot.stored if member(row) == wanted), None)
    returning = state.get('unequip_return')
    if mon is None or returning and mon.box is not None:
        # Released, or put back after a refused step.
        state.pop('unequip', None)
        state.pop('unequip_return', None)
        return None
    if returning:
        task = Storage('DEPOSIT', snapshot.party.index(mon), len(snapshot.party))
    elif mon.box is not None and mon.box != snapshot.active_box:
        task = ChangeBox(mon.box)
    elif mon.box is not None and mon.held_item:
        if len(snapshot.party) >= PARTY_SIZE:
            state.pop('unequip', None)
            return None
        task = Storage('WITHDRAW', mon.position, len(snapshot.party))
        if hasattr(policy, 'visit_team'):
            # It joins the party only to give up its item, so it is no team member.
            policy.visit_team.errand((mon.species, tuple(mon.dvs)))
    elif mon.box is None and mon.held_item:
        task = Take(snapshot.party.index(mon), pokemon_key(mon))
    elif mon.box is None:
        task = Storage('DEPOSIT', snapshot.party.index(mon), len(snapshot.party))
    else:
        task = Release(mon.box, mon.position, wanted)
    if not policy.allowed(task, snapshot):
        stand_down(policy, unequip_key(mon))
        if mon.box is None and not returning:
            state['unequip_return'] = True
            return unequip_step(policy, snapshot)
        state.pop('unequip', None)
        state.pop('unequip_return', None)
        return None
    policy.menu = task
    return 'a'


def release_task(snapshot, mon):
    """The PC menu that lets the boxed ``mon`` go, or first opens its box."""
    return Release(mon.box, mon.position, member(mon)) if mon.box == snapshot.active_box else ChangeBox(mon.box)


def free_slot_task(policy, snapshot):
    """The PC menu that opens a box with a free slot, or with every box full lets a spare go. None without a spare."""
    box = free_box(snapshot)
    if box is not None:
        return ChangeBox(box)
    spare = policy.release_target(snapshot)
    return None if spare is None else release_task(snapshot, spare)


def release_step(policy, snapshot):
    """The next PC step of a release visit, or 'wait' when it has nothing more to do. A spare whose item is coming off
    finishes first, even past the refill mark."""
    from ..planning.ledger import box_wanted
    from .release import pending, refill_takes
    step = unequip_step(policy, snapshot)
    if step is not None:
        return step
    if not box_wanted(headroom(snapshot), True) and not pending(policy, snapshot):
        return 'wait'
    unit = policy.storage_target(snapshot)
    if unit is None or not refill_takes(policy, snapshot, unit.detail.box, unit.detail.position):
        return 'wait'
    mon = unit.detail
    if unit.action == 'unequip':
        policy.collection['unequip'] = member(mon)
        return unequip_step(policy, snapshot) or 'wait'
    policy.menu = release_task(snapshot, mon)
    return 'a'


def storage_unit(policy, snapshot, direct=False):
    """The boxed spare to let go for one more box slot, or None. ``direct`` keeps to spares that can go straight from
    the box."""
    allowed = lambda mon: policy.allowed(Release(mon.box, mon.position), snapshot)  # noqa: E731
    books = ledger(policy.data, boxes=lambda view: box_units(policy, view, allowed))
    resources = books.snapshot(snapshot, kinds=(BOX,))
    if direct:
        resources = Resources(resources.free, resources.money,
                              tuple(unit for unit in resources.units if unit.action == 'release'))
    plan = books.make_room(Shortfall('storage', {BOX: 1}), resources)
    return plan[-1] if plan else None


def room(data, snapshot, goal, item, entry=False, refused=frozenset()):
    """The bag entries to put away before ``item`` fits: [] when it fits, None when nothing can go.

    A full stack of ``item`` makes room by itself, by one copy to the PC, since Core's shortcuts refuse a 100th copy
    even with a free entry (fits). ``entry`` asks for a free entry whatever the bag holds of ``item``. ``refused``
    holds the units the PC refused to store lately."""
    full = not entry and quantity(snapshot, item) >= STACK
    if full and ('item', item) not in refused:
        return [unit for unit in units(data, snapshot) if unit.detail == item and unit.value != PRICELESS][:1] or None
    need = Need(pocket_slots={pocket(data, item): 1}) if entry or full else needs(data, snapshot, item)
    books = ledger(data)
    books.snapshot(snapshot, kinds=tuple(need.pocket_slots))
    answer = books.reserve(goal, need)
    if answer.ok:
        return []
    return books.make_room(answer, keep={('item', item), *refused}) or None


def refused_stores(policy, snapshot, item):
    """The bag units whose store the PC refused lately, as when it already holds 99 of the item."""
    from .menus import PutAway, StoreOne
    allowed = getattr(policy, 'allowed', lambda task, snapshot: True)
    held = quantity(snapshot, item)
    return frozenset(('item', entry) for entry, count in snapshot.pockets.get('items', ())
                     if not allowed(StoreOne(entry, held) if entry == item else PutAway(entry, count), snapshot))


def quantity(snapshot, item):
    """Copies of ``item`` in the bag over all its entries, as Core's shortcuts count them."""
    return sum(count for entry, count in snapshot.items if entry == item)


def fits(data, snapshot, item, leaving=None):
    """Whether the bag takes one more ``item``, by the rule of Core's check_room, which refuses a 100th copy even with
    a free entry. ``leaving`` is an item a give takes out of the bag before ``item`` comes back."""
    held = quantity(snapshot, item)
    if held >= STACK:
        return False
    freed = (leaving is not None and not held and quantity(snapshot, leaving) == 1
             and pocket(data, leaving) == pocket(data, item))
    return all(len(snapshot.pockets.get(name, ())) - freed + count <= POCKET_SLOTS[name]
               for name, count in needs(data, snapshot, item).pocket_slots.items())


def receives(data, snapshot, item):
    """Whether a giver's script puts one more ``item`` in the bag (PutItemInPocket). Unlike fits, a free entry takes a
    copy past a full stack."""
    name = pocket(data, item)
    entries = snapshot.pockets.get(name, ())
    return any(entry == item and count < STACK for entry, count in entries) or len(entries) < POCKET_SLOTS[name]


def catch_need(snapshot):
    return Need() if len(snapshot.party) < PARTY_SIZE else Need(box_slots=1)


def catch_room(policy, snapshot, goal):
    from ..planning.conditions import Requirements, feasible
    need = catch_need(snapshot)
    if not need.amounts():
        return True
    books = ledger(policy.data)
    books.snapshot(snapshot, kinds=(BOX,))
    return bool(feasible(Requirements(need=need), None, books, key=goal)
                or policy.storage_target(snapshot) is not None)


def tidy_goal(policy, snapshot, Goal, item, entry=False, asker=None):
    """The walk to the PC that makes room for ``item``, or None. ``asker`` is the stand-down key of a gift or prize
    that waits on it, and None for training's own tidy, which may put a refused spare in the bin."""
    data = policy.data
    refused = frozenset() if asker is None else refused_stores(policy, snapshot, item)
    plan = room(data, snapshot, 'collection_tidy', item, entry, refused)
    if not plan:
        return None
    spare = plan[0].detail
    policy.collection['tidy_item'] = spare
    # One copy of ``item``'s own full stack goes, any other spare entry whole.
    policy.collection['tidy_one'] = spare == item
    if asker is None:
        policy.collection.pop('tidy_for', None)
    else:
        policy.collection['tidy_for'] = asker
    goal = policy.storage_goal(snapshot)
    return replace(goal, key='collection_tidy', label=f'Store {data.item_names.get(spare, "a spare item")} in the PC to make room')


def make_room(policy, snapshot, item, asker, fit=None, entry=False):
    """The step before a reward, gift or pickup of ``item``: None when the bag takes it, else the walk that puts a
    spare entry away first, or False when nothing can go, with ``asker`` stood down for a full bag.

    A giver turns a full pocket away and keeps the item. ``fit`` is the giver's own rule when it is not the script's
    (tower.prize_fits), with ``entry`` set when only a free entry meets it."""
    if receives(policy.data, snapshot, item) if fit is None else fit:
        return None
    if standing_down(policy, asker):
        return False
    goal = tidy_goal(policy, snapshot, None, item, entry=entry, asker=asker)
    if goal is None:
        stand_down(policy, asker, failure=BAG_FULL.kind)
        return False
    return goal


# Money the shop leaves alone. The margin covers Day Care fees that grow on the walk back.
CASH_RESERVE = 400
DAYCARE_MARGIN = 1000
# Money a Day Care pairing needs before it starts.
BREEDING_FUNDS = 3000
# Balls a hunt needs to start, the Master Ball aside. The shop must restock below this same count, or a hunt that
# cannot start finds nothing to buy.
HUNT_BALLS = 5
BALL_REFILL, BALL_STOCK_REFILL = 20, 40
BALL_STOCK = 20
# Once Red is beaten the shop refills below EARLY_BALLS. The trip buys at least EARLY_LEAST, so it ends above the floor.
EARLY_BALLS = EARLY_LEAST = 10
# The shop's ball rows (supplies), which leave the breeding funds alone (buy_reserve).
BALL_ROWS = ('balls', 'ultras', 'early_balls')
POTIONS = ('FULL_RESTORE', 'MAX_POTION', 'HYPER_POTION')
POTION_LOW, POTION_FULL = 8, 12
REVIVE_LOW, REVIVE_FULL = 3, 5
# Each item's kind (planning/boss.py) and the HP or PP it restores, 0 for all of it. A Revive's 1 stands for half.
MEDICINE = {'POTION': (boss.RESTORE, 20), 'SUPER_POTION': (boss.RESTORE, 50), 'HYPER_POTION': (boss.RESTORE, 200),
            'MAX_POTION': (boss.RESTORE, 0), 'FULL_RESTORE': (boss.RESTORE, 0), 'REVIVE': (boss.REVIVE, 1),
            'MAX_REVIVE': (boss.REVIVE, 0), 'ETHER': (boss.ETHER, 10), 'MAX_ETHER': (boss.ETHER, 0),
            'ELIXER': (boss.ELIXIR, 10), 'MAX_ELIXER': (boss.ELIXIR, 0)}
LEAGUE_GOALS = frozenset({'league_will', 'league_koga', 'league_bruno', 'league_karen', 'league_lance'})
# Species met only once: Sudowoodo, Snorlax and the legendaries. They always get a throw.
ONE_CHANCE = frozenset({143, 185, 243, 244, 245, 249, 250, 251})
# One sale tier is worth this much more per money freed than the tier before it.
TIER = 10 ** 7


def price(data, name):
    return data.item_attributes[data.items[name]]['price']


def balls(snapshot):
    """Every ball in the pocket, the Master Ball too, so the battle clock sees each throw."""
    return sum(count for _, count in snapshot.pockets['balls'])


def keeps_every_ball(policy, snapshot, species):
    """Whether a catch of ``species`` may also throw the Ultra Balls a due Lugia or Ho-Oh trip waits for. The battle's
    ball list and the ball floor must both ask this."""
    from .policy.battle import BattlePart
    from .quests import roams
    return (species in ONE_CHANCE or roams(policy.data, species) or bool(getattr(snapshot, 'bug_contest', False))
            or BattlePart.wild_shiny(snapshot))


def hunt_balls(policy, snapshot, every=False):
    """The balls an ordinary catch throws: all but the Master Ball and, unless ``every``, the Ultra Balls a due Lugia
    or Ho-Oh trip waits for."""
    from .quests import reserved_ultras
    master = policy.data.items['MASTER_BALL']
    balls = sum(count for item, count in snapshot.pockets['balls'] if item != master)
    return balls if every else balls - reserved_ultras(policy, snapshot)


def master_target(policy, snapshot, species):
    """Whether legendary ``species`` gets the Master Ball. A static one leaves it to a roaming beast still wanted."""
    from .quests import beasts_roaming, static_legend
    return species in {243, 244, 245, 249, 250, 251} and not (
        static_legend(policy.data, species) and beasts_roaming(policy, snapshot))


def no_ball(policy, snapshot, species):
    """Whether the bag holds no ball a hunt for ``species`` may throw. None is a shiny session, which has no floor."""
    if species is not None and holds_master(policy, snapshot) and master_target(policy, snapshot, species):
        return False
    return (hunt_balls(policy, snapshot, keeps_every_ball(policy, snapshot, species)) < 1
            or species is not None and not spare_throw(policy, snapshot, species))


def holds_master(policy, snapshot):
    return bool(dict(snapshot.pockets['balls']).get(policy.data.items['MASTER_BALL']))


def empty_hunt(policy, snapshot, goal):
    """Whether ``goal`` goes out to catch, or prepares a trip that does, with no ball it may throw."""
    from .quests import BALL_BUY
    trip = getattr(goal, 'trip', None) or goal
    species = getattr(trip, 'species', None)
    if getattr(goal, 'key', None) == BALL_BUY or species is None and getattr(trip, 'kind', None) is not HUNT:
        return False
    return no_ball(policy, snapshot, species)


def money_needs(data, snapshot):
    from pokecore.gen2.breeding import retrieval_cost
    fees = retrieval_cost(data, snapshot)
    needs = {}
    if fees:
        needs['daycare'] = Need(money=fees + DAYCARE_MARGIN - CASH_RESERVE)
    needs['cash'] = Need(money=CASH_RESERVE)
    return needs


def held_money(data, snapshot, goal=None):
    """Money the reservations hold from ``goal``. Balls to catch with come before the cash reserve."""
    needs = money_needs(data, snapshot)
    if goal == 'balls':
        needs.pop('cash')
    return sum(need.money for need in needs.values())


def buy_reserve(policy, snapshot, key):
    """Money the shop's ``key`` row (supplies) leaves in the purse. Balls also leave the breeding funds a waiting Day
    Care pairing needs."""
    reserve = held_money(policy.data, snapshot, key)
    if key in BALL_ROWS and snapshot.money >= BREEDING_FUNDS and pairing_waits(policy, snapshot):
        return max(reserve, BREEDING_FUNDS)
    return reserve


def pairing_waits(policy, snapshot):
    """Whether a Day Care pairing could start with the money. None starts before Red is beaten."""
    from . import breeding, standdown
    return ('red' in policy.completed and not policy.collection.get('breeding')
            and getattr(snapshot, 'daycare', None) is not None
            and not standdown.standing_down(policy, breeding.BREED_KEY) and bool(breeding.pairings(policy, snapshot)))


def money_books(data, snapshot, goal=None, sales=True):
    """Books for money alone, with the standing reservations held, and the bag's sales when ``sales``."""
    books = Ledger(lambda view, kinds: Resources({}, view.money, fund_units(data, view) if sales else ()))
    books.snapshot(snapshot)
    books.reservations['held'] = Need(money=held_money(data, snapshot, goal))
    return books


def fund_units(data, snapshot):
    """Bag entries that sell for money: valuables first, then TMs no quest asks for, cheapest to buy again."""
    from .champion_shop import RENEWABLE, tm_price
    from .quests import asked_machines
    valuables = [data.items[name] for name in VALUABLES if name in data.items]
    machines = {data.items[f'TM{number:02d}']: number for number in range(1, 51) if f'TM{number:02d}' in data.items}
    asked = asked_machines(data, snapshot)
    rows = []
    for item, count in snapshot.items:
        sale = data.item_attributes.get(item, {}).get('price', 0) // 2 * count
        if sale <= 0:
            continue
        if item in valuables:
            value, order = 0, (valuables.index(item),)
        elif item in machines and item not in asked:
            tier = 1 if machines[item] in RENEWABLE else 2
            value, order = (tier * TIER + tm_price(data, item)) * sale, (item,)
        else:
            continue
        rows.append(Unit(('sell', item), MONEY, value, 'sell', sale, detail=(item, count), order=order))
    return tuple(rows)


def ball_sale(data, snapshot):
    """(item, count) to sell when the ball pocket is empty and money cannot buy one Poké Ball, else None."""
    books = money_books(data, snapshot, 'balls')
    answer = books.reserve('balls', Need(money=price(data, 'POKE_BALL')))
    if answer.ok:
        return None
    plan = books.make_room(answer)
    return plan[0].detail if plan else None


def ball_names(snapshot):
    return ('ULTRA_BALL', 'GREAT_BALL', 'POKE_BALL') if snapshot.badges & 64 else ('POKE_BALL', 'GREAT_BALL', 'ULTRA_BALL')


def supplies(policy, snapshot):
    """What the shop restocks, most needed first: (goal, item names by preference, units)."""
    from .quests import ULTRA_STOCK, static_wanted
    data = policy.data
    collection = policy.collection
    goal = getattr(policy.goal, 'key', None)
    unique = goal in {'sudowoodo', 'snorlax', 'collection_lapras'}
    # The phase is the ladder rung this decision picked.
    meeting = collection.get('phase') in {'legends', 'returned'}
    stocking = meeting or unique
    # Legendaries have catch rates of 3, so an affordable Ultra Ball beats a nearer shop's Great Ball.
    legendary = snapshot.can_catch and bool(snapshot.badges & 64) and (unique
        or meeting
        and not {243, 244, 245, 249, 250} <= set(snapshot.owned) - policy.returned
        or static_wanted(policy, snapshot))
    rows = []
    ultras = dict(snapshot.pockets['balls']).get(data.items['ULTRA_BALL'], 0)
    # Unless a legendary is the work now, a trip starts only below the floor the legendary trip waits for
    # (quests.ball_ready), or a nearly full stock keeps sending the run back to a shop.
    if (legendary and ultras < (BALL_STOCK if stocking else ULTRA_STOCK)
            and snapshot.money - held_money(data, snapshot) >= price(data, 'ULTRA_BALL') * min(5, BALL_STOCK - ultras)):
        rows.append(('ultras', ('ULTRA_BALL',), BALL_STOCK - ultras))
    # Any ball beats none when no Ultra Ball counter can be reached.
    if hunt_balls(policy, snapshot, every=stocking) < (BALL_STOCK if stocking else HUNT_BALLS) and snapshot.can_catch:
        rows.append(('balls', ball_names(snapshot), BALL_STOCK_REFILL if stocking else BALL_REFILL))
    if snapshot.badges & 64 and 'red' not in policy.completed and (not snapshot.hall_of_fame_count
                                                                   or snapshot.badges == 65535):
        inventory = dict(snapshot.items)
        count = sum(inventory.get(data.items[name], 0) for name in POTIONS)
        if goal in LEAGUE_GOALS or snapshot.badges & 0xFF == 0xFF and not snapshot.hall_of_fame_count:
            # The kit keeps money for a second League run, between tries too.
            kit = boss_kit(data, snapshot)
            if snapshot.hall_of_fame_count:
                return rows + kit
            # Before the first Hall of Fame a legendary waits for the League, so the kit ranks ahead of Ultra Balls.
            return [row for row in rows if row[0] != 'ultras'] + kit + [row for row in rows if row[0] == 'ultras']
        if count < POTION_LOW:
            rows.append(('potions', POTIONS, POTION_FULL - count))
        revives = inventory.get(data.items['REVIVE'], 0)
        if revives < REVIVE_LOW:
            rows.append(('revives', ('REVIVE',), REVIVE_FULL - revives))
    elif goal == 'red':
        rows += boss_kit(data, snapshot)
    if cure_wanted(policy, snapshot):
        rows.append(('cures', CURE_NAMES, CURE_STOCK))
    if not stocking and not (legendary and ultras < ULTRA_STOCK) and early_refill(policy, snapshot):
        rows.append(('early_balls', ball_names(snapshot), BALL_REFILL))
    return rows


def kit_state(data, snapshot):
    """What the rules of the League kit (boss.kit, boss.kit_floor) read: the restores and Revives held and their prices."""
    held = dict(snapshot.items)
    return (sum(held.get(data.items[name], 0) for name in POTIONS),
            sum(held.get(data.items[name], 0) for name in ('REVIVE', 'MAX_REVIVE')),
            price(data, 'HYPER_POTION'), price(data, 'REVIVE'))


def boss_kit(data, snapshot):
    """The shop's rows for the League kit, which a later battle with Red takes too (red.py)."""
    count, revives, *prices = kit_state(data, snapshot)
    restores, extra = boss.kit(count, revives, snapshot.money - held_money(data, snapshot), *prices)
    return [row for row in (('potions', ('HYPER_POTION',), restores), ('revives', ('REVIVE',), extra)) if row[2]]


def early_refill(policy, snapshot):
    """Whether the bag may be refilled before the hunts run short, once Red is beaten. A hunt on the map it searches is
    not interrupted, but a ball trip already chosen is not dropped when it crosses that map."""
    if 'red' not in policy.completed or not snapshot.can_catch:
        return False
    if not HUNT_BALLS <= hunt_balls(policy, snapshot) < EARLY_BALLS:
        return False
    goal, data = policy.goal, policy.data
    if goal is None or goal.kind is not HUNT and goal.species is None or data.map_ids.get(goal.map_name) != snapshot.map:
        return True
    chosen = policy.shop.location
    return chosen is not None and chosen[2] in {data.items[name] for name in ball_names(snapshot)}


def spare_throw(policy, snapshot, species):
    """Whether a catch may throw a ball, by the rule in planning/throws.py. An ordinary one keeps the last few balls
    while money cannot buy the floor back."""
    data = policy.data
    if holds_master(policy, snapshot) and master_target(policy, snapshot, species):
        return True
    def restock():
        books = money_books(data, snapshot, sales=False)
        return books.reserve('throw', Need(money=price(data, 'POKE_BALL') * HUNT_BALLS)).ok
    every = keeps_every_ball(policy, snapshot, species)
    return throws.spare_throw(2, hunt_balls(policy, snapshot, every), species in ONE_CHANCE, restock)


def funding_short(policy, snapshot):
    """The wallet that pays the Day Care or the balls a hunt needs when the money is short of it, or None."""
    data = policy.data
    if 'daycare' in money_needs(data, snapshot) and snapshot.money < (wallet := held_money(data, snapshot)):
        return wallet
    # The Ultra Balls a due legendary trip keeps count here, or a League run would come before the trip.
    if hunt_balls(policy, snapshot, every=True) >= HUNT_BALLS:
        return None
    wallet = held_money(data, snapshot, 'balls') + price(data, ball_names(snapshot)[0]) * HUNT_BALLS
    return wallet if snapshot.money < wallet else None


def red_short(policy, snapshot):
    """The wallet that restocks the potions before Red when they run low and the money is short of it, or 0."""
    data = policy.data
    inventory = dict(snapshot.items)
    count = sum(inventory.get(data.items[name], 0) for name in POTIONS)
    wallet = held_money(data, snapshot) + price(data, POTIONS[-1]) * (POTION_FULL - count)
    return wallet if count < POTION_LOW and snapshot.money < wallet else 0
