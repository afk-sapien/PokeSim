"""Repeatable sources of evolution stones once the cartridge's one-time stones are spent.

* Crystal only: the PHONE_GIFTS trainers find a stone once their number is registered. Only their own
  incoming call sets the daily "has a stone" flag (half the calls before the first gift, 1 in 11
  after). It clears at midnight, and talking to them while it is set hands the stone over. Gold and
  Silver have no repeatable Leaf, Fire, Water or Thunder Stone.
* Every game: the Clefairy dance in Mt. Moon Square on Monday night uncovers a rock with a hidden
  Moon Stone under it, once per day.
* Every game: first prize in the Bug-Catching Contest is a Sun Stone (contest.py).
"""
from dataclasses import replace
from typing import NamedTuple

from ..planning.decide import NO_CALL
from ..planning.rotation import TURN
from .facts import facts
from .ledger import make_room
from .requests import reads, stones, unasked
from .standdown import exhausted, forget, stand_down, standing_down

ALL, CRYSTAL, GS = ('gold', 'silver', 'crystal'), ('crystal',), ('gold', 'silver')


class Caller(NamedTuple):
    """A trainer whose calls are of use. The contact id follows constants/phone_constants.asm."""
    name: str
    contact: int
    route: str
    script: str
    beaten: str
    games: tuple = ALL
    # The stone given, and the ENGINE_*_HAS_* and ENGINE_*_READY_FOR_REMATCH positions in wDailyPhoneItemFlags and
    # wDailyRematchFlags.
    item: str | None = None
    item_bit: int = 0
    rematch_bit: int = 0
    # The species that swarms after a call, the map, and the name of the swarm when it is one for the rods.
    swarm: int | None = None
    place: str | None = None
    fish: str | None = None


CALLERS = (
    Caller('Gina', 21, 'ROUTE_34', 'TrainerPicnickerGina1', 'EVENT_BEAT_PICNICKER_GINA', CRYSTAL, 'LEAF_STONE', 3, 12),
    Caller('Alan', 24, 'ROUTE_36', 'TrainerSchoolboyAlan1', 'EVENT_BEAT_SCHOOLBOY_ALAN', CRYSTAL, 'FIRE_STONE', 4, 14),
    Caller('Dana', 26, 'ROUTE_38', 'TrainerLassDana1', 'EVENT_BEAT_LASS_DANA', CRYSTAL, 'THUNDERSTONE', 5, 15),
    Caller('Tully', 29, 'ROUTE_42', 'TrainerFisherTully', 'EVENT_BEAT_FISHER_TULLY', CRYSTAL, 'WATER_STONE', 7, 17),
    Caller('Ralph', 17, 'ROUTE_32', 'TrainerFisherRalph1', 'EVENT_BEAT_FISHER_RALPH',
           swarm=211, place='ROUTE_32', fish='qwilfish'),
    Caller('Arnie', 23, 'ROUTE_35', 'TrainerBugCatcherArnie', 'EVENT_BEAT_BUG_CATCHER_ARNIE', swarm=193, place='ROUTE_35'),
    Caller('Anthony', 19, 'ROUTE_33', 'TrainerHikerAnthony', 'EVENT_BEAT_HIKER_ANTHONY',
           swarm=206, place='DARK_CAVE_VIOLET_ENTRANCE'),
    Caller('Chad', 27, 'ROUTE_38', 'TrainerSchoolboyChad1', 'EVENT_BEAT_SCHOOLBOY_CHAD', GS, swarm=209, place='ROUTE_38'),
    Caller('Parry', 35, 'ROUTE_45', 'TrainerHikerParry', 'EVENT_BEAT_HIKER_PARRY', GS,
           swarm=183, place='MOUNT_MORTAR_1F_OUTSIDE'),
    Caller('Wilton', 33, 'ROUTE_44', 'TrainerFisherWilton1', 'EVENT_BEAT_FISHER_WILTON', GS,
           swarm=223, place='ROUTE_44', fish='remoraid'),
)
PHONE_GIFTS = {row.item: row for row in CALLERS if row.item}
PHONE_SLOTS = 10
# Frames spent on one step before it stands down.
LIMIT = 2 * TURN
# Frames away from a step after which its count starts over, and the most between two decisions on it that count.
AWAY, STEP = 24 * 60 * 3600, 3600
# A wait decision is 24 frames, so 27000 is about three game hours. Any registered trainer may make the call that
# comes every 20 to 30 game minutes.
WAIT_DECISIONS = 27000
# The most decisions between two looks at a wait that count.
GAP = 2000
MONDAY, NIGHT = 1, 2
SQUARE_ROCK = 3


def phone_key(item):
    return f'phone:{item}'


def wait_key(item):
    return f'phone_wait:{item}'


def item_needs(policy, snapshot):
    """Evolution items the bag is short of, as {item id: missing count}. An item counts by the same rule
    training.projects uses to spend one, and each evolution a person asked for needs one more."""
    from .collection import peer_store_slots
    demand = getattr(policy, 'demand', None) or {}
    inputs = (getattr(snapshot, 'party', ()), getattr(snapshot, 'stored', ()), getattr(snapshot, 'items', ()),
              getattr(snapshot, 'owned', ()), tuple(sorted(demand.items())),
              tuple(peer_store_slots(policy, snapshot, trainee=False)) if getattr(snapshot, 'party', ()) else (),
              reads(policy))
    return dict(facts(policy).answer('item needs', inputs, lambda: _item_needs(policy, snapshot, demand)))


def _item_needs(policy, snapshot, demand):
    from .collection import prerequisites
    from .training import requested
    data = policy.data
    party, stored = tuple(getattr(snapshot, 'party', ())), tuple(getattr(snapshot, 'stored', ()))
    items, owned = tuple(getattr(snapshot, 'items', ())), frozenset(getattr(snapshot, 'owned', ()))
    needed = prerequisites(policy, snapshot) if party or stored else set()
    targets = {}
    for mon in unasked(policy, party + stored):
        if mon.egg:
            continue
        for evo in data.species[mon.species]['evolutions']:
            if evo['method'] != 'item':
                continue
            species = evo['species']
            if (species in owned and species not in needed
                    and not requested(policy, snapshot, demand, species, source=mon)):
                continue
            item = data.items.get(evo['requirements'][0])
            if item is not None:
                targets.setdefault(item, set()).add(species)
    short = stones(policy)
    short.update({item: len(wanted) for item, wanted in targets.items()})
    for item, count in items:
        short[item] -= count
    # The unary plus keeps the counts above zero.
    return dict(+short)


def _bit(mem, symbol, bit):
    return bool(mem.byte(symbol, bit // 8) & (1 << (bit % 8)))


def _contacts(mem):
    return [contact for contact in mem.read('wPhoneList', PHONE_SLOTS) if contact]


def _registered(mem, contact):
    return contact in _contacts(mem)


def can_register(caller, snapshot, mem):
    """Whether ``caller`` was beaten and can be asked for a number, with a place left for each stone giver."""
    game, held = mem.data.game, _contacts(mem)
    kept = sum(game in row.games and row.contact not in held for row in PHONE_GIFTS.values())
    return (game in caller.games and caller.contact not in held and snapshot.event(caller.beaten)
            and len(held) + kept < PHONE_SLOTS)


def limited(policy, key, limit=LIMIT):
    """Whether ``key`` has been the goal for ``limit`` frames, with less than AWAY between two turns of it. The monitor
    keeps the count, so a reload does not start it over."""
    asked = policy.collection.get('limited') or {}
    away = policy.clock - asked.get(key, policy.clock)
    policy.collection['limited'] = {**{name: at for name, at in asked.items() if policy.clock - at <= AWAY}, key: policy.clock}
    if away > AWAY:
        forget(policy, key)
    return exhausted(policy, key, limit, away if 0 < away <= STEP else 0)


def _waited(policy, item):
    """Count the decisions since the wait for ``item``'s call last ran, and say when it spent WAIT_DECISIONS.

    Time other work took counts too, since calls ring anywhere with service. A gap longer than GAP counts
    one decision.
    """
    marks = policy.collection.get('phone_waits') or {}
    gap = policy.decisions - marks.get(item, policy.decisions - 1)
    marks = policy.collection['phone_waits'] = {**marks, item: policy.decisions}
    if not exhausted(policy, wait_key(item), WAIT_DECISIONS, gap if 0 < gap <= GAP else 1):
        return False
    del marks[item]
    return True


def pickups(policy, snapshot, mem, Goal):
    """Time-limited collection: a stone a phone trainer holds today, or the Monday night Moon Stone."""
    data = policy.data
    needs = item_needs(policy, snapshot)
    if data.game == 'crystal':
        for name, caller in PHONE_GIFTS.items():
            item, trainer = data.items[name], caller.name
            key = phone_key(name)
            if (item not in needs or standing_down(policy, key) or not _registered(mem, caller.contact)
                    or not (_bit(mem, 'wDailyPhoneItemFlags', caller.item_bit)
                            or _bit(mem, 'wDailyRematchFlags', caller.rematch_bit))):
                continue
            if limited(policy, 'pickup:' + name):
                stand_down(policy, key)
                continue
            # The trainer keeps the stone for another day while the Items pocket is full.
            goal = make_room(policy, snapshot, item, key)
            if goal is False:
                continue
            if goal:
                return goal
            # A rematch the trainer asked for comes before the gift in the trainer's own script.
            label = (f'Collect the {data.item_names.get(item, name)} from {trainer}'
                     if _bit(mem, 'wDailyPhoneItemFlags', caller.item_bit)
                     else f'Answer {trainer}’s rematch so the stone can follow')
            return policy.person(snapshot, 'collection_phone_gift', label, caller.route, caller.script)
    return moon_square(policy, snapshot, mem, needs, Goal)


def moon_square(policy, snapshot, mem, needs, Goal):
    data = policy.data
    item = data.items.get('MOON_STONE')
    key = 'moon_square'
    square = data.map_ids.get('MOUNT_MOON_SQUARE')
    if item not in needs or square is None or standing_down(policy, key):
        return None
    danced = mem.byte('wDailyFlags2') & 1
    if snapshot.map == square and danced and not snapshot.event('EVENT_MOUNT_MOON_SQUARE_HIDDEN_MOON_STONE'):
        # Leaving the square hides the stone again.
        if limited(policy, key):
            stand_down(policy, key)
            return None
        goal = make_room(policy, snapshot, item, key)
        if goal is not None:
            return goal or None
        rock = any(index == SQUARE_ROCK for index, _, _ in snapshot.objects)
        if rock:
            return Goal('collection_square_rock', 'Smash the rock the Clefairy danced around', 'MOUNT_MOON_SQUARE', 7, 8, 'up')
        return Goal('collection_square_stone', 'Pick up the Moon Stone under the rock', 'MOUNT_MOON_SQUARE', 7, 8, 'up')
    if danced or mem.byte('wCurDay') % 7 != MONDAY or mem.byte('wTimeOfDay') != NIGHT:
        return None
    from .quests import rock_smash_task
    if rock_smash_task(policy, snapshot) is None or policy.nav.route(snapshot.map, square) is None:
        return None
    if limited(policy, key):
        stand_down(policy, key)
        return None
    # Room comes first, since leaving the square to make it hides the stone again.
    goal = make_room(policy, snapshot, item, key)
    if goal is not None:
        return goal or None
    return Goal('collection_square', 'Watch the Clefairy dance in Mt. Moon on Monday night', 'MOUNT_MOON_SQUARE', 7, 11)


def phones(policy, snapshot, mem, Goal):
    """Register a stone trainer's number, then wait somewhere with phone service for the call."""
    data = policy.data
    if data.game != 'crystal':
        return None
    needs = item_needs(policy, snapshot)
    for name, caller in PHONE_GIFTS.items():
        item, key, trainer = data.items[name], phone_key(name), caller.name
        if item not in needs:
            forget(policy, wait_key(name))
            continue
        if standing_down(policy, key):
            continue
        stone = data.item_names.get(item, name)
        if not _registered(mem, caller.contact):
            if len(_contacts(mem)) >= PHONE_SLOTS:
                stand_down(policy, key)
                continue
            if limited(policy, 'register:' + name):
                stand_down(policy, key)
                continue
            verb = 'Get' if snapshot.event(caller.beaten) else 'Beat'
            return policy.person(snapshot, 'collection_phone_register',
                                 f'{verb} {trainer}’s number for a {stone}', caller.route, caller.script)
        if _waited(policy, name):
            stand_down(policy, key, failure=NO_CALL.kind)
            continue
        # Calls ring on any idle overworld step, standing still too, but never on the caller's own map, on a
        # doorway, or on a map without service such as a cave or a Pokémon Center's upper floor. Its ground
        # floor has service.
        spot = policy.storage_goal(snapshot)
        return replace(spot, key='collection_phone_wait', label=f'Wait by the phone for {trainer} to find a {stone}',
                       waits=True)
    return None


def arrive(policy, snapshot):
    key = policy.goal.key
    if key == 'collection_phone_wait':
        return 'wait'
    if key == 'collection_square':
        # The dance runs by itself on the trigger tile. Off Monday night nothing happens there.
        return 'wait'
    if key == 'collection_square_rock':
        from .quests import rock_smash_task
        task = rock_smash_task(policy, snapshot)
        if task is None:
            stand_down(policy, 'moon_square')
            return 'b'
        policy.menu = task
        return 'wait'
    return None


def answer(policy, snapshot):
    """The YES answer to a stone trainer asking to swap numbers, or None for any other prompt."""
    goal = policy.goal
    if goal is None or goal.key != 'collection_phone_register' or 'YES' not in snapshot.text or 'NO' not in snapshot.text:
        return None
    from .menus import choose
    return choose(snapshot.tiles, 'YES', exact=True)
