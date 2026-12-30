"""Obtain prize partners with earned money and native Game Corner menus."""
from dataclasses import dataclass
import re

from pokecore.gen2.tables import prizes

from .menus import MAX_STEPS, SLOT_MAX_STEPS, choose
from .quests import room_for_gift
from .release import last_place


def missing(data, snapshot):
    return [row for row in prizes(data.game) if row[0] not in snapshot.owned]


def coins_short(data, snapshot):
    """The wallet that buys the coins for the next prize partner when the money is short of it, or 0."""
    choices = missing(data, snapshot)
    if not choices or data.items['COIN_CASE'] not in dict(snapshot.items):
        return 0
    coins = min(9950, (choices[0][1] + 49) // 50 * 50) - snapshot.coins
    wallet = coins * 20 + 5000
    return wallet if coins > 0 and snapshot.money < wallet else 0


def journey(policy, snapshot, Goal):
    choices = missing(policy.data, snapshot)
    if not choices:
        return None
    species, price, city = choices[0]
    policy.collection['prize'] = [species, price, city]
    if policy.data.items['COIN_CASE'] not in dict(snapshot.items):
        return policy.person(snapshot, 'collection_coin_case', 'Collect the Coin Case',
                             'GOLDENROD_UNDERGROUND', 'GoldenrodUndergroundCoinCase')
    if snapshot.coins < price:
        if snapshot.coins > 9949:
            return Goal('collection_slots', 'Finish earning coins for the prize partner',
                        'CELADON_GAME_CORNER', 11, 6, 'right')
        wallet = coins_short(policy.data, snapshot)
        if wallet:
            from .bank import savings
            from .collection import funding_closed
            from .quests import static_wanted
            # Mom's savings and a legendary waiting in its room go before a League run for coins.
            if not (savings(policy, snapshot, wallet) or funding_closed(policy, snapshot) or static_wanted(policy, snapshot)):
                policy.collection.setdefault('funding', snapshot.hall_of_fame_count + 1)
            return None
        return policy.person(snapshot, 'collection_coins', 'Buy coins for the prize partner',
                             'GOLDENROD_GAME_CORNER', 'GoldenrodGameCornerCoinVendorScript')
    if last_place(policy, snapshot):
        return None
    room = room_for_gift(policy, snapshot, Goal)
    if room:
        return room
    if city == 'CELADON':
        return Goal('collection_prize', 'Receive the Game Corner prize partner',
                    'CELADON_GAME_CORNER_PRIZE_ROOM', 4, 2, 'up')
    return policy.person(snapshot, 'collection_prize', 'Receive the Game Corner prize partner',
                         'GOLDENROD_GAME_CORNER', 'GoldenrodGameCornerPrizeMonVendorScript')


def arrive(policy, snapshot):
    key = policy.goal.key
    if key not in {'collection_coins', 'collection_prize', 'collection_slots'}:
        return None
    species, price, _ = policy.collection['prize']
    if key == 'collection_coins':
        policy.menu = Coins(price)
    elif key == 'collection_prize':
        policy.menu = Prize(species)
    else:
        policy.menu = Slots(price)
    return 'a'


# Steps without visible progress before a task ends with `failure` set, which hands it to the stuck path.
IDLE_STEPS = 120
SLOT_IDLE_STEPS = 240
SLOT_STEPS = SLOT_MAX_STEPS
VENDOR_STEPS = MAX_STEPS
COIN_CASE_FULL = 9999
SLOT_FLOOR = 9900


def watch(menu, key, idle_limit, limit):
    """Count one step. True means the task has stopped making progress and has been failed."""
    menu.steps += 1
    key = str(key)
    menu.idle = 0 if key != menu.mark else menu.idle + 1
    menu.mark = key
    if not menu.failure and (menu.idle > idle_limit or menu.steps > limit):
        reason = 'no change for %d steps' % menu.idle if menu.idle > idle_limit else 'over %d steps' % limit
        menu.failure = 'The %s task made no progress (%s)' % (type(menu).__name__, reason)
    return bool(menu.failure)


def text_box(snapshot):
    return ' '.join(' '.join(row.strip('┌┐└┘─│ ') for row in snapshot.tiles[12:]).split())


@dataclass
class Coins:
    target: int
    exiting: bool = False
    steps: int = 0
    idle: int = 0
    mark: str = ''
    failure: str = ''

    def step(self, snapshot, mem):
        if watch(self, (snapshot.coins, snapshot.money, snapshot.text), IDLE_STEPS, VENDOR_STEPS):
            return None
        self.exiting |= snapshot.coins >= self.target or snapshot.coins > 9949 or snapshot.money < 1000
        if self.exiting:
            return 'b' if '┌' in snapshot.tiles[12] or 'CANCEL' in snapshot.text else None
        if 'CANCEL' in snapshot.text and '1000' in snapshot.text:
            amount = 500 if self.target - snapshot.coins >= 500 and snapshot.coins <= 9499 and snapshot.money >= 10000 else 50
            rows = snapshot.tiles
            target = next((i for i, row in enumerate(rows) if re.search(rf'(?<!\d){amount}\s*:', row)), None)
            cursor = next((i for i, row in enumerate(rows) if '▶' in row), None)
            if target is not None and cursor is not None:
                return 'a' if target == cursor else 'down' if target > cursor else 'up'
        return 'a'


@dataclass
class Prize:
    species: int
    exiting: bool = False
    steps: int = 0
    idle: int = 0
    mark: str = ''
    failure: str = ''

    def step(self, snapshot, mem):
        if watch(self, (len(snapshot.owned), snapshot.text), IDLE_STEPS, VENDOR_STEPS):
            return None
        self.exiting |= self.species in snapshot.owned
        if self.exiting:
            return 'b' if '┌' in snapshot.tiles[12] or 'CANCEL' in snapshot.text else None
        if 'YES' in snapshot.text and 'NO' in snapshot.text:
            return choose(snapshot.tiles, 'YES', exact=True) or 'a'
        if 'CANCEL' in snapshot.text:
            return choose(snapshot.tiles, snapshot.data.species[self.species]['name'].upper()) or 'b'
        return 'a'


@dataclass
class Slots:
    """Play one slot machine until the prize budget is reached or the credits fall too low.

    Every machine runs the same states: bet menu (B backs out), "Start!" while the reels spin (each A stops one
    reel and B does nothing), a result box that needs A, then "Play again?" (B means NO).
    """
    target: int
    exiting: bool = False
    steps: int = 0
    idle: int = 0
    mark: str = ''
    failure: str = ''

    def step(self, snapshot, mem):
        box = text_box(snapshot)
        if watch(self, (snapshot.coins, box), SLOT_IDLE_STEPS, SLOT_STEPS):
            return None
        self.exiting |= snapshot.coins >= min(self.target, COIN_CASE_FULL) or snapshot.coins < SLOT_FLOOR
        question = 'YES' in snapshot.text and 'NO' in snapshot.text
        if question:
            if self.exiting:
                return choose(snapshot.tiles, 'NO', exact=True) or 'b'
            return choose(snapshot.tiles, 'YES', exact=True) or 'a'
        if not self.exiting:
            return 'a'
        if 'Bet how many' in box:
            return 'b'
        if 'Start!' in box:
            return 'a'
        if not (mem and mem.byte('wScriptRunning')) and '┌' not in snapshot.tiles[12]:
            return None
        return 'b'
