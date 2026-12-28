"""The resource ledger's view of a Red, Blue or Yellow snapshot.

The bag holds 20 distinct entries, the boxes 20 Pokémon each and the party six. Key items are never sold,
and finite TMs never sell for money, only for room in a full bag.
"""
import math

from ..planning import boss
from ..planning.ledger import BOX, HP, MONEY, PARTY, PP, Ledger, Need, Resources, Shortfall, Unit
from ..planning.stance import budget_spent
from ..strategy_data import ITEMS, MOVES, PRICES, SPECIES
from ..tm_shop import PRICES as REPLACEMENT_PRICES
from .battle import BALLS
from .team import storage_headroom

BAG_SLOTS = 20
PARTY_SIZE = 6
# A bag this crowded also sells the battle items and spare repels no plan uses.
CROWDED = 18
# One sale tier is worth this much more per money freed than the tier before it.
TIER = 10 ** 6

# TMs any mart sells again, so one in the bag can always go.
RENEWABLE_TMS = frozenset(200 + number for number in (1, 2, 5, 7, 9, 15, 17, 23, 32, 33, 37, 50))
# Battle items no plan uses, kept only until the bag or the wallet needs the room.
BATTLE_ITEMS = frozenset(ITEMS[name] for name in ('X_ACCURACY', 'GUARD_SPEC', 'DIRE_HIT', 'X_ATTACK', 'X_DEFEND',
                                                  'X_SPEED', 'X_SPECIAL'))
UNUSED = BATTLE_ITEMS | {ITEMS['NUGGET']}
# Sold before supplies when money runs out.
LUXURIES = frozenset(ITEMS[name] for name in ('HP_UP', 'PROTEIN', 'IRON', 'CARBOS', 'CALCIUM', 'PP_UP', 'RARE_CANDY'))
REPELS = tuple(ITEMS[name] for name in ('MAX_REPEL', 'SUPER_REPEL', 'REPEL'))

# Red and Blue refuse Safari Zone entry below this amount, and the story needs its prizes, so a purse under
# it blocks the story for good.
SAFARI_FEE = 500
CASH_RESERVE = 300

# The Gen I heal line (battle_room): shares of the party's total HP and PP, and fewest attack uses.
HEAL_LINE = 0.55
PP_LINE = 0.15
PP_FLOOR = 3
LEAD_PP = 2


def tier(item):
    return 0 if item in UNUSED or 201 <= item <= 250 else 1 if item in LUXURIES else 3 if item in BALLS else 2


def fund_units(snapshot):
    rows = []
    for index, (item, count) in enumerate(snapshot.items):
        price = PRICES.get(item, 0)
        if not count or price <= 0 or 201 <= item <= 250 and item not in RENEWABLE_TMS:
            continue
        amount = max(price // 2 * count, 1)
        rows.append(Unit(('item', index), MONEY, tier(item) * TIER * amount, 'sell', amount, detail=index,
                         order=(-price, index)))
    return tuple(rows)


def room_units(snapshot):
    """Bag entries that sell to free an entry, surplus first in bag order, then a finite TM in a full bag."""
    crowded = len(snapshot.items) >= CROWDED
    # The best repel in the bag is used first, so weaker ones are spare.
    counts = dict(snapshot.items)
    spare = set([item for item in REPELS if counts.get(item)][1:]) if crowded else set()
    rows = []
    for index, (item, count) in enumerate(snapshot.items):
        if not count:
            continue
        if item == ITEMS['NUGGET'] or item in RENEWABLE_TMS or crowded and (item in BATTLE_ITEMS or item in spare):
            value = 0
        elif len(snapshot.items) >= BAG_SLOTS and item in REPLACEMENT_PRICES:
            value = TIER + REPLACEMENT_PRICES[item] * count
        else:
            continue
        rows.append(Unit(('entry', index), 'items', value, 'sell', detail=index, order=(index,)))
    return tuple(rows)


def money_needs(snapshot):
    """The cash reserve, and the Safari fee from the fourth badge until both Safari prizes are collected."""
    counts = dict(snapshot.items)
    knows = {move for mon in snapshot.party for move in mon.moves}
    surf = counts.get(ITEMS['HM03']) or 57 in knows
    strength = counts.get(ITEMS['HM04']) or 70 in knows or counts.get(ITEMS['GOLD_TEETH'])
    needs = {'cash': Need(money=CASH_RESERVE)}
    if snapshot.badges & 8 and not (surf and strength):
        needs['safari'] = Need(money=SAFARI_FEE)
    return needs


def cash_reserve(snapshot):
    return sum(need.money for need in money_needs(snapshot).values())


def read(snapshot, kinds=None):
    """Free room for ``kinds``, every kind when None, and the units that free it."""
    wanted = (lambda kind: True) if kinds is None else kinds.__contains__
    free = {}
    found = ()
    if wanted('items'):
        free['items'] = BAG_SLOTS - len(snapshot.items)
        found += room_units(snapshot)
    if wanted(BOX):
        free[BOX] = storage_headroom(snapshot)
    if wanted(PARTY):
        free[PARTY] = PARTY_SIZE - len(snapshot.party)
    if wanted(MONEY):
        found += fund_units(snapshot)
    return Resources(free, snapshot.money if wanted(MONEY) else 0, found)


def ledger():
    return Ledger(read)


def battle_room(party):
    """The HP and PP the party can spend above the Gen I heal line. Either at zero means a heal is due.

    HP is none while any Pokémon has fainted or has a status. One still being named (PartyMon.pending) has
    not fainted. The party's PP floor is never more than its total PP, so a heal always clears it.
    """
    def power(move):
        return MOVES.get(move, {}).get('power', 0)
    if not party:
        return {HP: 1, PP: 1}
    hp = 0 if any(mon.hp == 0 and not mon.pending or mon.status for mon in party) else max(
        0, sum(mon.hp for mon in party) - math.ceil(sum(mon.max_hp for mon in party) * HEAL_LINE) + 1)
    available = sum(uses for mon in party if mon.hp for move, uses in zip(mon.moves, mon.pp) if power(move))
    maximum = sum(MOVES.get(move, {}).get('pp', 0) for mon in party if mon.hp for move in mon.moves if power(move))
    room = available - math.ceil(min(maximum, max(PP_FLOOR, maximum * PP_LINE))) + 1
    lead = party[0]
    if any(power(move) for move in lead.moves):
        room = min(room, sum(uses for move, uses in zip(lead.moves, lead.pp) if power(move)) - LEAD_PP + 1)
    return {HP: hp, PP: max(0, room)}


# Seismic Toss, Night Shade and Psywave are named by move, since all fixed damage shares one effect in Gen I,
# and Sonic Boom and Dragon Rage deal a set amount.
EFFECTS = boss.Effects(
    hits={'TWO_TO_FIVE_ATTACKS_EFFECT': 3, 'ATTACK_TWICE_EFFECT': 2, 'TWINEEDLE_EFFECT': 2},
    self_ko=frozenset({'EXPLODE_EFFECT'}),
    level=frozenset({'SEISMIC_TOSS', 'NIGHT_SHADE', 'PSYWAVE'}),
    fixed={'SONICBOOM': 20, 'DRAGON_RAGE': 40})


def attack_strength(mon, move):
    """How hard ``move`` hits for ``mon`` against no foe in particular."""
    return boss.attack_strength(MOVES.get(move, {}), SPECIES.get(mon.species, {}).get('types', ()), mon.level, EFFECTS)


def fighters(party):
    """The party as the boss check reads it (planning/boss.py)."""
    return tuple(boss.fighter(mon.hp, mon.max_hp, [attack_strength(mon, move) for move in mon.moves], mon.pp,
                              getattr(mon, 'max_pp', ()) or [MOVES.get(move, {}).get('pp', 0) for move in mon.moves])
                 for mon in party)


# Each item's kind and the HP or PP it restores, 0 for all of it. A Revive's 1 stands for half.
MEDICINE = {ITEMS[name]: entry for name, entry in (
    ('POTION', (boss.RESTORE, 20)), ('SUPER_POTION', (boss.RESTORE, 50)), ('HYPER_POTION', (boss.RESTORE, 200)),
    ('FRESH_WATER', (boss.RESTORE, 50)), ('SODA_POP', (boss.RESTORE, 60)), ('LEMONADE', (boss.RESTORE, 80)),
    ('MAX_POTION', (boss.RESTORE, 0)), ('FULL_RESTORE', (boss.RESTORE, 0)), ('REVIVE', (boss.REVIVE, 1)),
    ('MAX_REVIVE', (boss.REVIVE, 0)), ('ETHER', (boss.ETHER, 10)), ('MAX_ETHER', (boss.ETHER, 0)),
    ('ELIXER', (boss.ELIXIR, 10)), ('MAX_ELIXER', (boss.ELIXIR, 0)))}


def league_treatment(party, items):
    """The next item to use between League rooms as (party slot, item, move slot or None), or None."""
    members = [boss.Member(mon.level, mon.hp, mon.max_hp, tuple(attack_strength(mon, move) for move in mon.moves),
                           tuple(mon.pp), tuple(getattr(mon, 'max_pp', ()) or
                                                (MOVES.get(move, {}).get('pp', 0) for move in mon.moves)))
               for mon in party]
    bag = tuple(boss.Medicine(item, *MEDICINE[item]) for item, count in items if count and item in MEDICINE)
    found = boss.treatment(members, bag)
    if found is None:
        return None
    slot, medicine, move = found
    return slot, medicine.item, move


def battle_ledger():
    """A ledger of the party's HP and PP alone."""
    return Ledger(lambda party, kinds: Resources(battle_room(party)))


# Balls thrown at one legendary in one battle before the expedition retreats to try again.
LEGENDARY_THROWS = 50


def catch_spent(snapshot, attempts, limit):
    balls = any(item in BALLS and count > 0 for item, count in snapshot.items)
    master = any(item == ITEMS['MASTER_BALL'] and count for item, count in snapshot.items)
    return not snapshot.can_catch or not balls and not master or attempts >= limit


def legendary_retreat(snapshot, attempts, wanted):
    """Whether to run from a ``wanted`` wild legendary because the catch supplies are spent. The miss reopens
    the encounter later (legendary.py). A shiny is left to the battle stance."""
    wild = snapshot.in_battle == 1 and snapshot.battle_type == 0
    return wild and not snapshot.enemy_shiny and wanted and catch_spent(snapshot, attempts, LEGENDARY_THROWS)


def walk_spent(party, goal='walk'):
    books = battle_ledger()
    return budget_spent(books, goal, books.snapshot(party))


def first_sale(snapshot, kind, goal):
    """The bag index the ledger sells first to free ``kind``, or None when nothing can go."""
    books = ledger()
    books.snapshot(snapshot, kinds=(kind,))
    plan = books.make_room(Shortfall(goal, {kind: 1}))
    return plan[0].detail if plan else None


def funds_needed(snapshot):
    """Money that keeps the cash reserve and still buys a full ball reserve of Ultra Balls."""
    from .shopping import BALL_RESERVE
    return cash_reserve(snapshot) + BALL_RESERVE * PRICES[ITEMS['ULTRA_BALL']]


def funds_short(snapshot):
    return snapshot.money < funds_needed(snapshot)
