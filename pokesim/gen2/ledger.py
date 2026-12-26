"""The resource ledger's view of a Gold, Silver or Crystal snapshot.

Each pocket holds a fixed number of distinct entries, the boxes 20 Pokémon each and the party six.
An items-pocket entry no plan wants can be put in the PC to free its entry, worth its sale price for
the whole stack. Valuables are sold when money runs out, so they go last. An item a plan wants is
never offered.

Money is held back as reservations: Day Care fees with a margin for the walk back, and a cash reserve.
The shop restocks what ``supplies`` lists, keeping balls to catch with before the cash reserve, and a
run sells valuables and spare TMs only when it has no ball and no money for one.
"""
from collections import Counter
from dataclasses import replace
import math

from pokecore.gen2.battle_power import NO_DIRECT_DAMAGE

from ..planning import boss, throws
from ..planning.decide import BAG_FULL
from ..planning.ledger import BOX, HP, MONEY, PARTY, PP, PRICELESS, Ledger, Need, Resources, Shortfall, Unit
from ..planning.stance import HUNT
from ..runtime.ledger import pokemon_key
from . import champion_shop
from .champion_shop import SUPPLIES
from .menus import Release
from .release import headroom
from .standdown import stand_down, standing_down

# A Pokémon under this share of its HP sends the run to a Pokémon Center.
HEAL_LINE = 0.6
# Levels a lead may stand behind the party's strongest before the level reorder puts that one in front
# (training.level_lead_slot).
LEAD_LAG = 5
# How the Gold, Silver and Crystal move table names the attacks the boss check weighs apart
# (planning/boss.py): hits per use as the battle scores them, the self-KO moves, and level and set damage.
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
# Items each plan uses from the bag. Evolution items are added from the species data.
WANTS = {
    'training': ('EXP_SHARE', 'EVERSTONE'),
    'battle': ('FULL_RESTORE', 'MAX_POTION', 'HYPER_POTION', 'SUPER_POTION', 'POTION', 'MAX_REVIVE', 'REVIVE',
               'FULL_HEAL', 'ANTIDOTE', 'AWAKENING', 'PARLYZ_HEAL', 'BURN_HEAL', 'ICE_HEAL'),
    'champion shop': tuple(SUPPLIES),
    'battle tower': ('PRZCUREBERRY', 'LEFTOVERS'),
}
# Sold for money when the wallet runs dry, so they leave the bag last.
VALUABLES = ('NUGGET', 'PEARL', 'BIG_PEARL', 'STARDUST', 'STAR_PIECE')
# Added to a valuable's worth so every ordinary entry goes before any valuable.
VALUABLE = 10 ** 7


def pocket(data, item):
    return 'balls' if data.item_attributes[item]['pocket'] == 'BALL' else 'items'


def needs(data, snapshot, item):
    """What the bag needs before it can take one more ``item``: nothing when it stacks, else one entry."""
    name = pocket(data, item)
    count = dict(snapshot.pockets.get(name, ())).get(item, 0)
    if count and count < STACK:
        return Need()
    return Need(pocket_slots={name: 1})


def wanted_items(data):
    """Items some plan uses from the bag, with every evolution item the species data names."""
    wanted = {data.items[name] for names in WANTS.values() for name in names if name in data.items}
    wanted |= {data.items[req] for entry in data.species.values() for evo in entry['evolutions']
               if evo['method'] in ('item', 'trade') for req in evo['requirements'] if req in data.items}
    return wanted


def kept_item(data, snapshot, mon, trade=False, group=()):
    """The item ``mon`` holds that must stay in the save, or None when it may leave with ``mon``.

    It is an item some plan wants (wanted_items) with no other copy in the bag or on another Pokémon, the
    rule box_units releases a holder by. A Cable Club trade (``trade``) spends the item the species of
    ``mon`` evolves by on the other side, so that one may go. ``group`` lists every Pokémon that may leave
    with ``mon``, the whole party in a Cable Club session, so a copy on one of them does not stay. Every way
    a Pokémon leaves the save asks this first: a release (release.may_release), an automatic offer
    (trading.offers) and the walk to the Cable Club or the Time Capsule (preparation.Preparation.advance).
    An NPC trade takes the item off first, whatever it is (npc_trades.arrive).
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
    # ``mon`` itself is one of the holders, and a record the PC rating kept from an earlier step is the same
    # Pokémon as its copy in this snapshot, so the holders are counted rather than matched.
    holders = sum(row.held_item == item for row in snapshot.party + snapshot.stored)
    leaving = sum(row.held_item == item for row in group) if group else 1
    return item if holders <= leaving else None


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
    """Free room of every kind, and the units that free ``kinds``, every kind when None.

    ``boxes`` lists the box units for a snapshot, since ranking boxed Pokémon needs the policy's plans.
    """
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
    """How hard ``move`` hits for ``mon`` against no foe in particular, or 0 for a move with no power.

    Power with the same type bonus and hit count the battle scores, the level for Seismic Toss and
    Night Shade, and a tenth for a move that knocks out its user. The rule is shared with Red, Blue and
    Yellow in planning/boss.py.
    """
    return boss.attack_strength(data.moves.get(move, {}), data.species.get(mon.species, {}).get('types', ()),
                                mon.level, EFFECTS)


def strong_pp(data, mon):
    """Uses left of the attacks ``mon`` fights with on a walk: those within boss.STRONG_SHARE of its
    strongest, or None with no attack. A move the battle scores zero (NO_DIRECT_DAMAGE), like Counter, is none."""
    strengths = [0 if data.moves.get(move, {}).get('effect') in NO_DIRECT_DAMAGE else attack_strength(data, mon, move)
                 for move in mon.moves]
    return boss.strong_uses(strengths, mon.pp) if any(strengths) else None


def fighter(data, mon):
    """``mon`` as the boss check reads it (planning/boss.py). A state with no maximum PP read counts each
    move's base PP."""
    return boss.fighter(mon.hp, mon.max_hp, [attack_strength(data, mon, move) for move in mon.moves], mon.pp,
                        getattr(mon, 'max_pp', ()) or [data.moves.get(move, {}).get('pp', 0) for move in mon.moves])


def fighters(data, snapshot):
    """The party as the boss check reads it, eggs left out."""
    return tuple(fighter(data, mon) for mon in snapshot.party if not mon.egg)


def fight_room(data, mon):
    """How much of its walk ``mon`` has left before it needs a Pokémon Center, from 0 to 1.

    It is the lesser of its HP share above the heal line and its share of strong PP left (boss.fighter),
    the two things battle_room reads for the whole party. An egg, a status or no attack leaves none.
    """
    if mon.egg or mon.status:
        return 0
    line = math.ceil(mon.max_hp * HEAL_LINE)
    row = fighter(data, mon)
    if not row.strong_max:
        return 0
    return min(max(0, mon.hp - line + 1) / max(1, mon.max_hp - line + 1), row.strong_pp / row.strong_max)


def league_bag(data, snapshot):
    """The bag's medicine for the League rooms (MEDICINE)."""
    inventory = dict(snapshot.items)
    return tuple(boss.Medicine(data.items[name], kind, amount) for name, (kind, amount) in MEDICINE.items()
                 if name in data.items and inventory.get(data.items[name]))


def league_treatment(data, snapshot):
    """The next item to use between League rooms as (party slot, item, move slot or None), or None
    (boss.treatment)."""
    slots = [slot for slot, mon in enumerate(snapshot.party) if not mon.egg]
    members = [boss.Member(mon.level, mon.hp, mon.max_hp, tuple(attack_strength(data, mon, move) for move in mon.moves),
                           tuple(mon.pp), tuple(getattr(mon, 'max_pp', ()) or
                                                (data.moves.get(move, {}).get('pp', 0) for move in mon.moves)))
               for mon in (snapshot.party[slot] for slot in slots)]
    found = boss.treatment(members, league_bag(data, snapshot))
    if found is None:
        return None
    index, medicine, move = found
    return slots[index], medicine.item, move


def battle_room(data, snapshot):
    """The HP and PP the party can spend before a Pokémon Center is due.

    HP is the fewest points any Pokémon has left above the heal line, and none for one with a status.
    PP is the most uses left of the attacks a member fights with, so a spare weak attack does not hide
    spent strong ones. Only members the level reorder leaves in front count (LEAD_LAG), so a low partner
    or a field-move carrier never keeps a spent team walking. The other members count only when none of
    those has an attack, or a team led by a Ditto would never heal its PP. The fewest of any member once decided:
    a Crystal lead whose one strong attack has 5 uses turned the party back from Mt. Mortar about 590 times,
    while two more members of its level held 45 and 30. A party with no attack at all is never sent to heal
    for PP, so its PP room is one. Either at zero means the heal walk is due.
    """
    return members_room(data, [mon for mon in snapshot.party if not mon.egg])


def members_room(data, mons):
    """battle_room for the Pokémon ``mons`` alone."""
    hp = min((0 if mon.status else max(0, mon.hp - math.ceil(mon.max_hp * HEAL_LINE) + 1) for mon in mons), default=0)
    attackers = [(mon.level, left) for mon in mons if (left := strong_pp(data, mon)) is not None]
    top = max((mon.level for mon in mons), default=0)
    fit = [left for level, left in attackers if level + LEAD_LAG >= top]
    return {HP: hp, PP: max(fit or [left for _, left in attackers], default=1)}


def battle_ledger(data):
    """A ledger of the party's HP and PP alone, which the battle stance and the heal walk read."""
    return Ledger(lambda snapshot, kinds: Resources(battle_room(data, snapshot)))


def walk_spent(data, snapshot, goal='walk'):
    """Whether the party has spent the HP and PP a walk needs, which also sends it to heal."""
    from ..planning.stance import budget_spent
    books = battle_ledger(data)
    return budget_spent(books, goal, books.snapshot(snapshot))


# The field cures by the status bits each clears. A Pokémon holds one status at a time, so the one cure
# for it comes before a Full Heal, which costs more.
CURES = (('ANTIDOTE', 8), ('AWAKENING', 7), ('PARLYZ_HEAL', 64), ('BURN_HEAL', 16), ('ICE_HEAL', 32),
         ('FULL_HEAL', 255))
# The cures the shop adds by preference, and how many (cure_wanted).
CURE_NAMES, CURE_STOCK = ('ANTIDOTE', 'FULL_HEAL'), 2


def field_cure(data, items, mon):
    """The cure in ``items`` to use on ``mon`` outside battle, or None. A Full Restore is kept for the HP
    it restores, so only the League spends one on a status (policy.remedy)."""
    if mon.egg or not mon.hp or not mon.status:
        return None
    return next((name for name, bits in CURES if mon.status & bits and items.get(data.items[name], 0) > 0), None)


def cured(data, snapshot):
    """``snapshot`` once the field cures in the bag clear what they can, one cure a Pokémon.

    Any status leaves the walk no HP budget (battle_room), so the heal check reads this view: a status
    the run can cure where it stands (policy.field_cure) no longer sends it to a Pokémon Center.
    """
    if not any(getattr(mon, 'status', 0) for mon in snapshot.party):
        return snapshot
    stock = dict(snapshot.items)
    party = []
    for mon in snapshot.party:
        name = field_cure(data, stock, mon)
        if name is not None:
            stock[data.items[name]] -= 1
            mon = replace(mon, status=0)
        party.append(mon)
    return replace(snapshot, party=tuple(party))


def cure_wanted(policy, snapshot):
    """Whether the shop adds field cures: the bag holds none and has a free items entry, and the player
    stands in a map whose clerk is there and sells one, so no trip is made for cures alone.

    The clerk must be on the map. The Mahogany Mart counter that sells Antidotes stays empty until the
    hideout below it is cleared, and a Silver run walking through to the hideout set off for Ecruteak.

    A held Champion shop plan keeps the entry its item needs (champion_shop.room). A Champion with 18
    entries walking to buy a Max Elixir bought an Antidote at a mart on the way, the Elixir no longer
    fit, and the plan and its walk were dropped.
    """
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


# Worth of a boxed spare: its PC score (pcvalue.py) plus this, and more for one holding an item. An
# item held by a released spare is lost with it, so its price counts too, halved when the bag holds
# more of it. A copy a plan needs comes after every spare, so KEPT is above any score.
PLAIN, HELD, KEPT = 1, 10, 5000
# A spare in another box costs a box change first, which saves the game and takes about as long as a
# release. So a spare in the open box goes before a near equal one elsewhere.
BOX_CHANGE = 10


def moved(snapshot, mon):
    return 0 if mon.box == snapshot.active_box else BOX_CHANGE


def member(mon):
    return [mon.species, mon.trainer_id, list(mon.dvs)]


def box_units(policy, snapshot, allowed=lambda mon: True):
    """Boxed Pokémon that could go to free a slot, worth least first.

    Each is worth its PC score (pcvalue.py): an owner's release request goes first, then spares, then
    copies a plan needs. The ones a refill needs are ranked for one PC visit (pcvalue.releases), open
    box first, since every box change saves the game. A spare holding an item no plan wants may go with its item, worth the item's
    price as well. Any held spare may also have its item taken off first, which keeps the item but
    needs a free party slot and a bag entry, so it is chosen only when both are free. A spare holding
    an item some plan wants goes only that way, unless the party is full so the holder cannot be
    withdrawn. It then goes with its item while the bag or another Pokémon keeps a copy, as Red, Blue
    and Yellow let any spare duplicate go. A shiny spare goes after every plain spare, whatever the
    plain spares hold.
    """
    from ..planning.ledger import box_wanted
    from ..pcvalue import deadlocked, queue, releases, requested
    from .release import release_rated
    from .standdown import standing_down
    data = policy.data
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    # The journal says once when the PC is full and nothing in it may go (pcvalue.full_notice).
    policy.pc_deadlock = deadlocked(rated, headroom(snapshot))
    # A kept copy joins the visit only for what the reserve lacks after the spares (pcvalue.refill_takes).
    visit = {row.entry.slot: index for index, row in
             enumerate(releases(rated, max(box_wanted(headroom(snapshot), True), len(requested(rated)), 1),
                                snapshot.active_box, kept=box_wanted(headroom(snapshot), False)))}
    wanted = wanted_items(data)
    bag = dict(snapshot.pockets.get('items', ()))
    party_full = len(snapshot.party) >= PARTY_SIZE
    holders = Counter(row.held_item for row in snapshot.party + snapshot.stored if row.held_item)
    rows, plain, shinies = [], set(), set()
    for rank, row in enumerate(queue(rated)):
        mon = row.entry.record
        if not allowed(mon):
            continue
        key = ('mon', mon.box, mon.position)
        if row.entry.requested:
            worth = 0
        elif row.entry.slot in visit:
            worth = visit[row.entry.slot]
        else:
            worth = len(visit) + row.score + (KEPT if row.status == 'kept' else 0)
        base = PLAIN + worth + moved(snapshot, mon)
        if row.status == 'spare' and not row.entry.requested:
            (shinies if any(label == 'Shiny' for label, _ in row.parts) else plain).add(key)
        if not mon.held_item:
            rows.append(Unit(key, BOX, base, 'release', detail=mon, order=(0, rank)))
            continue
        price = data.item_attributes.get(mon.held_item, {}).get('price', 0)
        lost = price // 2 if bag.get(mon.held_item) else price
        if mon.held_item not in wanted:
            rows.append(Unit(key, BOX, HELD + base + lost, 'release', detail=mon, order=(1, rank)))
        elif party_full and (bag.get(mon.held_item) or holders[mon.held_item] > 1):
            # A full party cannot withdraw the holder to take its item off, so the spare goes with it.
            # Another copy of the item stays in the bag or on another Pokémon, so no plan loses it. When
            # this waited for every box to fill as well, a team of six never took the item off, and each
            # refill released copies kept for trade instead, which the Pokédex hunt caught again. A Gold
            # run released ten such commons in two visits, past spare Snorlax holding Leftovers, and
            # caught each again within twenty minutes.
            rows.append(Unit(key, BOX, HELD + base + lost, 'release', detail=mon, order=(1, rank)))
        if standing_down(policy, unequip_key(mon)):
            continue
        need = needs(data, snapshot, mon.held_item)
        rows.append(Unit(key, BOX, HELD + base, 'unequip', needs=Need(pocket_slots=need.pocket_slots, party_slots=1),
                         detail=mon, order=(1, rank)))
    # A shiny goes only once every plain spare is gone (pcvalue.WEIGHTS). A held item adds its price to
    # a plain spare, which put a shiny with no item ahead of it, so the shiny spares move past the
    # dearest plain spare and keep their own order.
    dearest = max((unit.value for unit in rows if unit.key in plain), default=None)
    cheapest = min((unit.value for unit in rows if unit.key in shinies), default=None)
    if dearest is None or cheapest is None or cheapest > dearest:
        return rows
    return [replace(unit, value=unit.value + dearest - cheapest + 1) if unit.key in shinies else unit for unit in rows]


UNEQUIP = 'unequip:'


def unequip_key(mon):
    return UNEQUIP + str(member(mon))


def unequip_step(policy, snapshot):
    """The next PC step for a spare whose item comes off before it goes, or None when none is under way.

    The spare is withdrawn, its item taken into the bag, and it goes back to the box it left, which
    has the slot it freed. Then it is released from there. A step the game refuses stands the spare
    down for a while, so another unit goes first. A spare already withdrawn goes back to the box with
    its item, so it does not stay in the party.
    """
    from .menus import ChangeBox, Storage, Take
    from .standdown import stand_down
    state = policy.collection
    wanted = state.get('unequip')
    if not wanted:
        return None
    mon = next((row for row in snapshot.party + snapshot.stored if member(row) == wanted), None)
    returning = state.get('unequip_return')
    if mon is None or returning and mon.box is not None:
        # Released, so the slot is free, or put back after a refused step.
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
            # It joins the party only to give up its item, so the visit does not make it a team member.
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


def release_step(policy, snapshot):
    """The next PC step of a release visit, or 'wait' when it has nothing more to do.

    A spare whose item is coming off finishes first. After that the visit ends at the refill mark,
    so it does not start another spare. Starting one each time an unequip ended kept a Crystal visit
    releasing for 250,000 frames, to 34 free slots. Past the reserve it also ends once only kept
    copies are left (release.refill_takes).
    """
    from ..planning.ledger import box_wanted
    from .menus import ChangeBox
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
    policy.menu = (ChangeBox(mon.box) if mon.box != snapshot.active_box
                   else Release(mon.box, mon.position, member(mon)))
    return 'a'


def storage_unit(policy, snapshot, direct=False):
    """The boxed spare to let go for one more box slot, or None.

    ``direct`` keeps to spares that can go straight from the box, for callers that release at once.
    """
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

    No free entry takes a 100th copy (fits), so a full stack of ``item`` makes room, unless a plan uses it or it
    is outside the items pocket, which nothing puts away. It gives one copy to the PC and never goes in the bin
    (training.arrive), so a stack a plan spends later keeps 98. ``entry`` asks for a free entry whatever the bag
    holds of ``item``, for a giver whose own rule is not the bag's (tower.prize_fits). A free entry never comes
    from ``item``'s own stack, which is what the room is for. ``refused`` holds the units the PC refused to store
    lately (refused_stores), which no plan picks. A full stack of ``item`` the PC refused asks for a free entry
    instead, which a gift's copy past 99 takes (receives)."""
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
    """The bag units whose store the PC refused lately, as when it already holds 99 of the item. The policy blocks
    a refused task for a while (policy.menus), and these are the units whose store is blocked now: a spare entry
    put away whole (PutAway), or one copy of ``item``'s own full stack (StoreOne)."""
    from .menus import PutAway, StoreOne
    allowed = getattr(policy, 'allowed', lambda task, snapshot: True)
    held = quantity(snapshot, item)
    return frozenset(('item', entry) for entry, count in snapshot.pockets.get('items', ())
                     if not allowed(StoreOne(entry, held) if entry == item else PutAway(entry, count), snapshot))


def quantity(snapshot, item):
    """Copies of ``item`` in the bag over all its entries, as Core's shortcuts count them."""
    return sum(count for entry, count in snapshot.items if entry == item)


def fits(data, snapshot, item, leaving=None):
    """Whether the bag takes one more ``item`` as it stands: a stack below 99 or a free pocket entry.

    ``leaving`` is an item a give takes out of the bag before ``item`` comes back (training.share_room). Its last
    copy frees its entry in the same pocket for an ``item`` the bag holds none of. A full stack of ``item``, over
    all its entries, never fits, whatever the pocket has free, since Core's check_room refuses a 100th copy before
    it looks for an entry. This is check_room's rule."""
    held = quantity(snapshot, item)
    if held >= STACK:
        return False
    freed = (leaving is not None and not held and quantity(snapshot, leaving) == 1
             and pocket(data, leaving) == pocket(data, item))
    return all(len(snapshot.pockets.get(name, ())) - freed + count <= POCKET_SLOTS[name]
               for name, count in needs(data, snapshot, item).pocket_slots.items())


def receives(data, snapshot, item):
    """Whether a giver's script puts one more ``item`` in the bag: a stack of it below 99 or a free entry in its
    pocket (PutItemInPocket). A free entry takes a copy past a full stack, unlike fits, which keeps Core's
    check_room for the shortcuts."""
    name = pocket(data, item)
    entries = snapshot.pockets.get(name, ())
    return any(entry == item and count < STACK for entry, count in entries) or len(entries) < POCKET_SLOTS[name]


def catch_need(snapshot):
    """The room one catch takes: none while the party has a free slot, a box slot after that."""
    return Need() if len(snapshot.party) < PARTY_SIZE else Need(box_slots=1)


def catch_room(policy, snapshot, goal):
    """Whether a catch made for ``goal`` has somewhere to go: a free party or box slot, or a boxed spare
    the ledger can let go for one."""
    from ..planning.conditions import Requirements, feasible
    need = catch_need(snapshot)
    if not need.amounts():
        return True
    books = ledger(policy.data)
    books.snapshot(snapshot, kinds=(BOX,))
    return bool(feasible(Requirements(need=need), None, books, key=goal)
                or policy.storage_target(snapshot) is not None)


def tidy_goal(policy, snapshot, Goal, item, entry=False, asker=None):
    """Walk to the PC to put a spare entry away when the bag has no entry for ``item``, or one copy of ``item``
    when it holds 99 (room), or None. ``asker`` is the stand-down key of a gift or prize that waits on the
    tidy (make_room), and None for training's own. A gift's tidy only stores (training.tidy_tasks), so it skips
    a unit whose store the PC refused lately (refused_stores) and picks another. Training's own tidy puts a
    refused spare in the bin instead."""
    data = policy.data
    refused = frozenset() if asker is None else refused_stores(policy, snapshot, item)
    plan = room(data, snapshot, 'collection_tidy', item, entry, refused)
    if not plan:
        return None
    spare = plan[0].detail
    policy.collection['tidy_item'] = spare
    # The entry room named sets the amount: one copy of ``item``'s own full stack, else a spare entry whole, even
    # one of 99 (training.arrive).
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

    A giver turns a full pocket away and keeps the item, so talking on only repeats the refusal. The Battle
    Tower's receptionist answers every talk with the owed prize while it does not fit, and offers no new
    challenge. ``fit`` is the giver's own rule when it is not the script's (tower.prize_fits), with ``entry`` set
    when only a free entry meets it. A spare the PC refused (training.gift_tidy) is skipped while its store is
    blocked, so the gift stands down only when no spare stores. While ``asker`` stands down no tidy starts,
    whichever caller asks, so the walk does not go to the PC again."""
    if receives(policy.data, snapshot, item) if fit is None else fit:
        return None
    if standing_down(policy, asker):
        return False
    goal = tidy_goal(policy, snapshot, None, item, entry=entry, asker=asker)
    if goal is None:
        stand_down(policy, asker, failure=BAG_FULL.kind)
        return False
    return goal


# Money the shop leaves alone. With Day Care fees owed, the fees and a margin for the walk back stay.
CASH_RESERVE = 400
DAYCARE_MARGIN = 1000
# Money a Day Care pairing needs before it starts.
BREEDING_FUNDS = 3000
# Balls a hunt needs on hand to start, the Master Ball aside. Below the same count the shop restocks first of all, to
# a full stock for a legendary or a one-time encounter. With the floor at four and the Master Ball
# counted, a Silver Champion holding it and four other balls had a hunt that could not start and a shop
# with nothing to buy.
HUNT_BALLS = 5
BALL_REFILL, BALL_STOCK_REFILL = 20, 40
BALL_STOCK = 20
# Once Red is beaten the shop refills early below EARLY_BALLS (early_refill), as three shinies emptied bags of 5, 7
# and 9 balls. Such a trip buys at least EARLY_LEAST, so it always ends above the floor and never leads to the next one.
EARLY_BALLS = EARLY_LEAST = 10
# The shop's ball rows (supplies), which the breeding funds hold money from (buy_reserve).
BALL_ROWS = ('balls', 'ultras', 'early_balls')
POTIONS = ('FULL_RESTORE', 'MAX_POTION', 'HYPER_POTION')
POTION_LOW, POTION_FULL = 8, 12
REVIVE_LOW, REVIVE_FULL = 3, 5
# The bag between League rooms as planning/boss.py reads it: each item's kind and the HP or PP it
# restores, 0 for all of it. A Revive's 1 stands for half, which comes before a Max Revive.
MEDICINE = {'POTION': (boss.RESTORE, 20), 'SUPER_POTION': (boss.RESTORE, 50), 'HYPER_POTION': (boss.RESTORE, 200),
            'MAX_POTION': (boss.RESTORE, 0), 'FULL_RESTORE': (boss.RESTORE, 0), 'REVIVE': (boss.REVIVE, 1),
            'MAX_REVIVE': (boss.REVIVE, 0), 'ETHER': (boss.ETHER, 10), 'MAX_ETHER': (boss.ETHER, 0),
            'ELIXER': (boss.ELIXIR, 10), 'MAX_ELIXER': (boss.ELIXIR, 0)}
# The goals of the League rooms, which buy the League kit (boss.kit) before the first.
LEAGUE_GOALS = frozenset({'league_will', 'league_koga', 'league_bruno', 'league_karen', 'league_lance'})
# An ordinary catch keeps the last few balls while money cannot buy the floor back (planning/throws.py).
# Species met only once, such as Sudowoodo, Snorlax and the legendaries, always get a throw. Gyarados is
# not one: a run fishes or meets wild ones again, and the red one at the Lake of Rage is shiny and starts
# from a map script, which the battle already throws at whatever the ball count.
ONE_CHANCE = frozenset({143, 185, 243, 244, 245, 249, 250, 251})
# One sale tier is worth this much more per money freed than the tier before it.
TIER = 10 ** 7


def price(data, name):
    return data.item_attributes[data.items[name]]['price']


def balls(snapshot):
    """Every ball in the pocket, so the battle clock sees each throw, the Master Ball's too."""
    return sum(count for _, count in snapshot.pockets['balls'])


def keeps_every_ball(policy, snapshot, species):
    """Whether a catch of ``species`` may throw every ball, the Ultra Balls a due Lugia or Ho-Oh trip waits for
    (quests.reserved_ultras) too: a shiny, a one-time encounter (ONE_CHANCE), a roaming beast and a contest catch.
    The battle's ball list (battle.ball_labels) and the ball floor (spare_throw) ask this one predicate, so they
    never disagree on a pack of only those Ultra Balls."""
    from .policy.battle import BattlePart
    from .quests import roams
    return (species in ONE_CHANCE or roams(policy.data, species) or bool(getattr(snapshot, 'bug_contest', False))
            or BattlePart.wild_shiny(snapshot))


def hunt_balls(policy, snapshot, every=False):
    """The balls an ordinary catch throws: the pocket without the Master Ball and without the Ultra Balls a due
    Lugia or Ho-Oh trip waits for (quests.reserved_ultras), which the battle leaves too (battle.ball_labels). A
    catch that keeps ``every`` ball (keeps_every_ball) counts those Ultra Balls. The hunt's start and end, the
    shop's floor, the spare throw and the League's ball money all count with this one."""
    from .quests import reserved_ultras
    master = policy.data.items['MASTER_BALL']
    balls = sum(count for item, count in snapshot.pockets['balls'] if item != master)
    return balls if every else balls - reserved_ultras(policy, snapshot)


def master_target(policy, snapshot, species):
    """Whether the battle gives the Master Ball to a catch of legendary ``species``. A static one waits for its
    own room, so it leaves the ball to a roaming beast still wanted."""
    from .quests import beasts_roaming, static_legend
    return species in {243, 244, 245, 249, 250, 251} and not (
        static_legend(policy.data, species) and beasts_roaming(policy, snapshot))


def no_ball(policy, snapshot, species):
    """Whether the bag holds no ball a hunt for ``species`` may throw, the spare throw floor counted too. None
    is a shiny session, whose catch has no floor. Such a hunt goes on only as a trip to buy balls
    (errands.Shop.restocks)."""
    if species is not None and holds_master(policy, snapshot) and master_target(policy, snapshot, species):
        return False
    return (hunt_balls(policy, snapshot, keeps_every_ball(policy, snapshot, species)) < 1
            or species is not None and not spare_throw(policy, snapshot, species))


def holds_master(policy, snapshot):
    return bool(dict(snapshot.pockets['balls']).get(policy.data.items['MASTER_BALL']))


def empty_hunt(policy, snapshot, goal):
    """Whether ``goal`` goes out to catch, or prepares a trip that does, with no ball it may throw. The walk to
    buy a trip's balls is what such a trip needs, so it is none."""
    from .quests import BALL_BUY
    trip = getattr(goal, 'trip', None) or goal
    species = getattr(trip, 'species', None)
    if getattr(goal, 'key', None) == BALL_BUY or species is None and getattr(trip, 'kind', None) is not HUNT:
        return False
    return no_ball(policy, snapshot, species)


def ball_affordable(data, snapshot):
    """Whether the shop's ball errand can buy a ball: a Poké Ball, the cheapest it looks for, costs no
    more than the money past what the reservations hold, as ball_sale counts it."""
    return price(data, 'POKE_BALL') <= snapshot.money - held_money(data, snapshot, 'balls')


def money_needs(data, snapshot):
    """The standing money reservations: Day Care fees with their margin, and the cash reserve."""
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
    """Money the shop's ``key`` row (supplies) leaves in the purse: the reservations (held_money), and for balls
    the breeding funds while the purse holds them, no breeding project runs and a Day Care pairing waits on that
    money to start (breeding.journey). A Gen II run bought 20 Ultra Balls down to 1,799 money with a pairing
    waiting, then left on a League run for the 3,000 it needed."""
    reserve = held_money(policy.data, snapshot, key)
    if key in BALL_ROWS and snapshot.money >= BREEDING_FUNDS and pairing_waits(policy, snapshot):
        return max(reserve, BREEDING_FUNDS)
    return reserve


def pairing_waits(policy, snapshot):
    """Whether a Day Care pairing waits on the breeding funds to start (breeding.journey): no breeding project
    runs, a pairing is worth breeding and it is not standing down."""
    from . import breeding, standdown
    return (not policy.collection.get('breeding') and getattr(snapshot, 'daycare', None) is not None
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
    unique = policy.goal is not None and policy.goal.key in {'sudowoodo', 'snorlax', 'collection_lapras'}
    # The collection's phase is the ladder rung this decision picked (collection.journey).
    meeting = collection.get('phase') in {'legends', 'returned'}
    stocking = meeting or unique
    # Roaming beasts and the other legendaries have catch rates of 3, so every throw counts: while one
    # is still wanted, an affordable Ultra Ball beats a nearer shop's Great Ball.
    legendary = snapshot.can_catch and bool(snapshot.badges & 64) and (unique
        or meeting
        and not {243, 244, 245, 249, 250} <= set(snapshot.owned) - policy.returned
        or static_wanted(policy, snapshot))
    rows = []
    ultras = dict(snapshot.pockets['balls']).get(data.items['ULTRA_BALL'], 0)
    # The stock is filled to BALL_STOCK, but a trip only starts below the floor the legendary trip
    # itself waits for (quests.ball_ready), unless a legendary is the work now. A Crystal run with 17
    # Ultra Balls and a static legendary still to catch left Route 10 for Saffron Mart over prize money
    # for three more, and so never walked Rock Tunnel to the Power Plant.
    if (legendary and ultras < (BALL_STOCK if stocking else ULTRA_STOCK)
            and snapshot.money - held_money(data, snapshot) >= price(data, 'ULTRA_BALL') * min(5, BALL_STOCK - ultras)):
        rows.append(('ultras', ('ULTRA_BALL',), BALL_STOCK - ultras))
    # Any ball still beats none when no Ultra Ball counter can be reached. A stock for a legendary meeting counts
    # every ball, as the meeting throws them all.
    if hunt_balls(policy, snapshot, every=stocking) < (BALL_STOCK if stocking else HUNT_BALLS) and snapshot.can_catch:
        rows.append(('balls', ball_names(snapshot), BALL_STOCK_REFILL if stocking else BALL_REFILL))
    if snapshot.badges & 64 and 'red' not in policy.completed and (not snapshot.hall_of_fame_count
                                                                   or snapshot.badges == 65535):
        inventory = dict(snapshot.items)
        count = sum(inventory.get(data.items[name], 0) for name in POTIONS)
        if (policy.goal is not None and policy.goal.key in LEAGUE_GOALS
                or snapshot.badges & 0xFF == 0xFF and not snapshot.hall_of_fame_count):
            # Before the League the kit is sized for its rooms with money kept for a second run. That
            # holds between tries too: a Gold run back from a loss to Lance under a training goal
            # filled the bag with Full Restores, kept 1133 money and reached Lance with nothing left.
            revives = sum(inventory.get(data.items[name], 0) for name in ('REVIVE', 'MAX_REVIVE'))
            restores, extra = boss.kit(count, revives, snapshot.money - held_money(data, snapshot),
                                       price(data, 'HYPER_POTION'), price(data, 'REVIVE'))
            kit = [row for row in (('potions', ('HYPER_POTION',), restores), ('revives', ('REVIVE',), extra)) if row[2]]
            if snapshot.hall_of_fame_count:
                return rows + kit
            # Before the first Hall of Fame the kit ranks ahead of the Ultra Ball row, behind the ball floor:
            # a legendary waits for the League, which is the story's next step.
            return [row for row in rows if row[0] != 'ultras'] + kit + [row for row in rows if row[0] == 'ultras']
        if count < POTION_LOW:
            rows.append(('potions', POTIONS, POTION_FULL - count))
        revives = inventory.get(data.items['REVIVE'], 0)
        if revives < REVIVE_LOW:
            rows.append(('revives', ('REVIVE',), REVIVE_FULL - revives))
    if cure_wanted(policy, snapshot):
        rows.append(('cures', CURE_NAMES, CURE_STOCK))
    if not stocking and not (legendary and ultras < ULTRA_STOCK) and early_refill(policy, snapshot):
        rows.append(('early_balls', ball_names(snapshot), BALL_REFILL))
    return rows


def early_refill(policy, snapshot):
    """Whether the bag may be refilled before the hunts run short: it holds enough to hunt with but fewer than
    EARLY_BALLS, Red is beaten, and no hunt is under way. In the story the same trip was mostly more shopping: a new
    game left for a shop right after its first five balls. A hunt is under way on the map it searches, so one still
    on its way there refills first, and a ball trip already chosen is not dropped when it crosses that map."""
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
    """Whether an ordinary catch may throw a ball, by the rule in planning/throws.py: a one-time
    encounter with a ball in the bag, more than the last few balls, or money past the reservations to
    buy the floor back. A legendary the Master Ball goes to may always throw that one."""
    data = policy.data
    if holds_master(policy, snapshot) and master_target(policy, snapshot, species):
        return True
    def restock():
        books = money_books(data, snapshot, sales=False)
        return books.reserve('throw', Need(money=price(data, 'POKE_BALL') * HUNT_BALLS)).ok
    every = keeps_every_ball(policy, snapshot, species)
    return throws.spare_throw(2, hunt_balls(policy, snapshot, every), species in ONE_CHANCE, restock)


def funding_short(policy, snapshot):
    """The money need a League run pays for, or None: the Day Care fees with their margin, or a ball
    floor in the shop's best ball."""
    data = policy.data
    needs = money_needs(data, snapshot)
    if 'daycare' in needs and snapshot.money < held_money(data, snapshot):
        return 'daycare'
    # The Ultra Balls a due legendary trip keeps count here: a League run for hunt balls would come before the
    # trip that spends them. A trip is due only while its rung can offer it (quests.trip_due), so the trip goes
    # and its leftovers are hunt balls again, or it is passed over and they are hunt balls now.
    if hunt_balls(policy, snapshot, every=True) >= HUNT_BALLS:
        return None
    best = ball_names(snapshot)[0]
    return 'balls' if snapshot.money < held_money(data, snapshot, 'balls') + price(data, best) * HUNT_BALLS else None


def red_short(policy, snapshot):
    """Whether the potions run low before Red and the money past the reservations cannot restock them."""
    data = policy.data
    inventory = dict(snapshot.items)
    count = sum(inventory.get(data.items[name], 0) for name in POTIONS)
    return (count < POTION_LOW
            and snapshot.money < held_money(data, snapshot) + price(data, POTIONS[-1]) * (POTION_FULL - count))
