"""Shop interaction state, independent of the strategic policy's PC and battle state."""
from dataclasses import dataclass, replace
from functools import cache
from typing import ClassVar

from ..planning.errand import Errand
from .battle import BALLS, CURES, HEALING, shopping_item
from .progression import LEAGUE_TRAINERS, Goal
from .collection import legendary_project
from . import kinds
from .menus import MenuDecision, tap
from ..planning.ledger import MONEY
from ..strategy_data import DATA, ITEMS, MAPS, PRICES, WORLD
from .ledger import (CASH_RESERVE, SAFARI_FEE, cash_reserve, first_sale, funds_needed,  # noqa: F401  (re-exported)
                     spare_funds, supplies)

# Most units bought or sold in one request, so a long restock still checks the plan between trades.
TRADE_LIMIT = 20
# Balls kept in stock so a shiny or rare find is catchable on any route; none can be bought in battle.
BALL_RESERVE = 10
# Balls a repeat hunt needs to start, as HUNT_BALLS in policies/collection.py.
HUNT_START_BALLS = 5
# Ultra Balls a legendary trip sets out with before it walks to a Mart, as ULTRA_STOCK in gen2/quests.py.
# Each new project shopped for the full kit of 20 (battle.shopping_item), so a Red run that caught Mewtwo
# walked out of Cerulean Cave to Cinnabar to buy 1 for Articuno while it held 19. A miss reopens the
# encounter (ledger.legendary_retreat).
LEGENDARY_TRIP_ULTRAS = 10
SAFARI_GOALS = ('surf', 'teeth')
# The story's hunts for a partner that can learn a field move (progression.teaching_goal).
PARTNER_HUNTS = frozenset(('catch_cut', 'catch_surf', 'catch_strength'))
SAFARI_INTERIOR = {m for m, w in WORLD.items() if w['name'].startswith('SafariZone') and w['name'] != 'SafariZoneGate'}
# Bag entries the Safari Zone prizes need, HM03 and the Gold Teeth.
SAFARI_PRIZE_SLOTS = 2
# Caves and Team Rocket buildings, where a restock walks out of the goal and back in.
DUNGEONS = {m for m, w in WORLD.items() if 'Pokecenter' not in w['name'] and w['name'].startswith((
    'MtMoon', 'RockTunnel', 'DiglettsCave', 'SeafoamIslands', 'CeruleanCave', 'VictoryRoad', 'PowerPlant',
    'PokemonTower', 'PokemonMansion', 'RocketHideout', 'SilphCo', 'SSAnne', 'ViridianForest'))}
# Bag entries a dungeon's story items need, the Lift Key and the Silph Scope in the Rocket Hideout.
DUNGEON_KEY_SLOTS = 2
VICTORY_ROAD = frozenset(MAPS[f'VICTORY_ROAD_{floor}F'] for floor in (1, 2, 3))
# The goals that walk into the League's rooms, the trip the Indigo Plateau lobby's League kit is for.
LEAGUE_TRIP = frozenset((*(key for key, _ in LEAGUE_TRAINERS), 'league_entrance'))
RESTORES = frozenset(HEALING)
BALL_KINDS = frozenset(BALLS)
SPARE_CURES = frozenset(CURES) - RESTORES
# The kinds a first restore or ball takes the entry of in a bag with no room, cheapest first. A restore
# outranks a cure, and a ball a cure or a Revive. A ball takes no restore, since a bag with none
# restocks for one.
OUTRANKS = {RESTORES: SPARE_CURES, BALL_KINDS: SPARE_CURES | {ITEMS['REVIVE']}}


def hunting(project):
    """True for a repeat catch outside the Safari Zone, which brings its own balls."""
    return bool(project and project.get('repeat') and kinds.rules(project['method']).own_balls)


def no_ball_for_partner(snapshot, goal):
    """Whether ``goal`` hunts a field-move partner with no ball the battle throws at one (battle.BALLS)."""
    return goal.key in PARTNER_HUNTS and not holds(snapshot, BALL_KINDS)


def mart_clerks():
    """The counter square of every mart."""
    return tuple((map_id, 2, clerk[1]) for map_id, world in WORLD.items() if world['name'] in DATA['marts']
                 for clerk in world['objects'] if clerk[2] == 'SPRITE_CLERK' and clerk[0] == 0)


def unfunded(snapshot, balls):
    """True when the purse cannot buy Poké Balls up to BALL_RESERVE above the cash reserve, so a mart
    trip would come back short. A Yellow hunt in the Pokémon Mansion spent its money on balls, then
    walked to Viridian and back for one or two at a time."""
    return snapshot.money - cash_reserve(snapshot) < (BALL_RESERVE - balls) * PRICES[ITEMS['POKE_BALL']]


def fits(snapshot, entries):
    """Whether ``entries`` new kinds leave the bag room for a story item: an entry free, or a full bag the
    ledger could still sell an entry from."""
    size = len(snapshot.items) + entries
    if size != 20:
        return size < 20
    after = replace(snapshot, items=snapshot.items + ((ITEMS['FULL_HEAL'], 1),) * entries)
    return first_sale(after, 'items', 'sale') is not None


def holds(snapshot, supply):
    return any(qty and item in supply for item, qty in snapshot.items)


def supply_sale(snapshot, supply):
    """The bag index of the entry a bag with none of ``supply`` and no room sells so a first one fits, or
    None: the cheapest kind it outranks (OUTRANKS)."""
    spare = [(PRICES.get(item, 0), index) for index, (item, qty) in enumerate(snapshot.items)
             if qty and item in OUTRANKS[supply]]
    if not spare or holds(snapshot, supply) or fits(snapshot, 1):
        return None
    index = min(spare)[1]
    after = replace(snapshot, items=snapshot.items[:index] + snapshot.items[index + 1:])
    return index if fits(after, 1) else None


def supply_room(snapshot, supply):
    """Whether a bag with none of ``supply``, the restores or the balls, takes a first one past the 18
    entries a new kind needs.

    A restock for 0 medicine goes on until it buys a restore. A Red run left Viridian, which sells none,
    with 19 entries, and only the Indigo Plateau lobby, whose limit is 20, could sell it one. The run
    walked Victory Road to the lobby. A Red Clefairy hunt threw its last ball in Mt. Moon with 19
    entries, and the lobby was its only counter too. The first one fills the bag while the ledger could
    still sell an entry for a story item, or after the kind it outranks is sold for it (supply_sale)."""
    return not holds(snapshot, supply) and (fits(snapshot, 1) or supply_sale(snapshot, supply) is not None)


def cure_room(snapshot):
    """Whether a bag with no cure takes one past the 18 entries a new kind needs.

    With no cure a status sends the party to a Pokémon Center (ledger.battle_room). A Yellow run reached
    Route 15 with 19 entries and no cure, and walked to Fuchsia four times for poison. The cure may fill
    the bag only while the ledger could still sell an entry for a story item. A restore and a ball
    outrank a cure, so a bag without them keeps an entry for each."""
    if len(snapshot.items) >= 20 or holds(snapshot, SPARE_CURES):
        return False
    return fits(snapshot, 1 + supply_room(snapshot, RESTORES) + supply_room(snapshot, BALL_KINDS))


def plateau_side(snapshot):
    """Whether the run stands north of Victory Road's southern entrance: in the road, on the Indigo
    Plateau, or on the strip of Route 23 between them. No restock crosses the road to shop. A Red run
    at Viridian with no medicine walked the road to the lobby for 30 minutes."""
    if snapshot.map in VICTORY_ROAD or snapshot.map == MAPS['INDIGO_PLATEAU']:
        return True
    return snapshot.map == MAPS['ROUTE_23'] and (snapshot.x, snapshot.y) in plateau_strip()


@cache
def plateau_strip():
    """The Route 23 squares a walk from Victory Road's 2F exit reaches without a warp."""
    world = WORLD[MAPS['ROUTE_23']]
    passable = set(world['passable'])
    start = next((x, y) for x, y, target, _ in world['warps'] if target == MAPS['VICTORY_ROAD_2F'])
    seen, frontier = {start}, [start]
    while frontier:
        x, y = frontier.pop()
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if ((nx, ny) not in seen and 0 <= nx < world['width'] and 0 <= ny < world['height']
                    and world['tiles'][ny][nx] in passable):
                seen.add((nx, ny))
                frontier.append((nx, ny))
    return frozenset(seen)


def entry_fee(snapshot, goal_key):
    """Cash the current objective needs at a gate before it can make any progress."""
    return SAFARI_FEE if goal_key in SAFARI_GOALS and snapshot.map not in SAFARI_INTERIOR else 0


@dataclass
class SupplyPlan:
    goal: Goal
    prepared: bool = False
    abandon: str | None = None


@dataclass
class ShoppingController(Errand):
    """The shop errand of Red, Blue and Yellow (planning/errand.py). ``plan`` is its offer, which weighs the
    goal it would cut into, and ``step`` its act at the counter. A reload starts with no visit under way."""
    key: ClassVar[str] = 'shop'
    selling: bool = False
    restocking: bool = False
    fund_target: int = 0
    # The money is for a partner hunt's balls, so only spares are sold for it.
    fund_balls: bool = False
    # The counter square a restock trip under way walks to, kept while each plan offers that trip.
    shop: tuple | None = None
    # The goal the last plan served is a walk into the League's rooms. The counter sees only the restock,
    # so it reads this to keep the League kit's money from balls.
    league_trip: bool = False

    def leave_menu(self):
        self.selling = False

    @staticmethod
    def item_for(snapshot, stock, goal_key, project, shop=None, league_trip=None):
        """The next item to buy from ``stock`` at ``shop``, the current map by default. A shop is judged
        as its counter judges it, so a plan made outside the Indigo Plateau lobby buys the League kit
        there. Judged as an ordinary mart, the lobby drew a run from the plateau to a counter that sold
        it nothing the cash reserve allowed. ``league_trip``, whether ``goal_key`` walks into the League
        by default, keeps the kit's money from balls at the lobby."""
        shop = snapshot.map if shop is None else shop
        if goal_key == 'collect_stone' and project and shop == MAPS['CELADON_MART_4F']:
            item = ITEMS[project['evolution']['requirement']]
            return (item if item in stock and not dict(snapshot.items).get(item) and snapshot.money >= kinds.STONE_PURSE
                    and len(snapshot.items) < 20 else None)
        return shopping_item(snapshot.items, stock, snapshot.money,
                             shop == MAPS['INDIGO_PLATEAU_LOBBY'], collecting=True,
                             legendary=legendary_project(project), reserve=cash_reserve(snapshot),
                             hunt_reserve=funds_needed(snapshot) if hunting(project) else None,
                             cure_room=cure_room(snapshot), restore_room=supply_room(snapshot, RESTORES),
                             ball_room=supply_room(snapshot, BALL_KINDS),
                             league_trip=goal_key in LEAGUE_TRIP if league_trip is None else league_trip)

    @staticmethod
    def fund_index(snapshot, spares=False):
        """Bag slot the resource ledger sells first for cash, or None. With ``spares`` it sells no supplies."""
        return first_sale(snapshot, MONEY, 'fund', supplies(snapshot) if spares else frozenset())

    def raising_funds(self, snapshot):
        return bool(self.fund_target) and snapshot.money < self.fund_target

    def _sale_choice(self, snapshot):
        if self.raising_funds(snapshot):
            return self.fund_index(snapshot, self.fund_balls)
        return self.sale_index(snapshot) if len(snapshot.items) > 15 else None

    @staticmethod
    def sale_index(snapshot):
        """Bag slot the resource ledger sells first to free an entry for story items, or None."""
        return first_sale(snapshot, 'items', 'sale')

    def plan(self, snapshot, goal, project, *, requested_goal, healing, in_league, has_pokedex, completed_champion=False,
             reach=None):
        """``reach`` returns the nearest of the shop squares it is given that a walk reaches, or None.
        Without it every shop counts as reached."""
        held, self.shop = self.shop, None
        self.league_trip = requested_goal in LEAGUE_TRIP
        fee = entry_fee(snapshot, goal.key)
        self.fund_target = fee + CASH_RESERVE if fee and snapshot.money < fee else 0
        self.fund_balls = False
        price = cash_reserve(snapshot) + PRICES[ITEMS['POKE_BALL']]
        if (not fee and no_ball_for_partner(snapshot, goal) and snapshot.money < price <= snapshot.money + spare_funds(snapshot)
                and not healing and not in_league and has_pokedex):
            clerks = tuple(clerk for clerk in mart_clerks() if ITEMS['POKE_BALL'] in DATA['marts'][WORLD[clerk[0]]['name']])
            self.shop = held if held in clerks else reach(clerks) if reach is not None else None
            if self.shop is not None or reach is None:
                self.fund_target, self.fund_balls = price, True
                return SupplyPlan(Goal('restock', 'Raise money for Poké Balls',
                                       'Sell spare valuables at a shop because the hunt for a field-move partner has no ball',
                                       (self.shop,) if self.shop is not None else clerks, 'left', True))
        if self.fund_target and not healing and not in_league and has_pokedex and self.fund_index(snapshot) is not None:
            clerks = mart_clerks()
            if clerks:
                return SupplyPlan(Goal('restock', 'Raise the Safari Zone entry fee',
                                       'Sell spare valuables at a shop because the Safari Zone turns away anyone short of the fee',
                                       clerks, 'left', True))
        ball_reserve = BALL_RESERVE
        balls = sum(qty for item, qty in snapshot.items if item in BALLS)
        medicine = sum(qty for item, qty in snapshot.items if item in HEALING)
        # Inside the Safari Zone a crowded bag waits until the prizes have no room. A Yellow pickup there
        # filled the bag, and each sale meant walking out to Fuchsia, paying the fee and walking back in.
        # In a dungeon the pickups leave room for its story items, so a restock waits for a full bag or
        # an empty ball bag. In Red's Rocket Hideout a pickup crowded the bag during lift_rocket, and the
        # restock walked out to the Lavender Mart and back.
        dungeon = snapshot.map in DUNGEONS
        crowded = 20 - SAFARI_PRIZE_SLOTS if snapshot.map in SAFARI_INTERIOR else 19 if dungeon else 17
        bag_full = len(snapshot.items) > crowded and self.sale_index(snapshot) is not None
        # A trip under way when the route enters a dungeon goes on.
        low = 1 if dungeon and not hunting(project) else ball_reserve
        if balls < low or (medicine == 0 and (snapshot.map in (2, 56)
                or WORLD.get(snapshot.map, {}).get('name', '').endswith('Gym'))) or bag_full:
            self.restocking = True
        elif balls >= ball_reserve and medicine and not bag_full:
            self.restocking = False
        if snapshot.map == MAPS['INDIGO_PLATEAU_LOBBY']:
            # The League kit is for a walk into the League's rooms, so a PC or heal visit leaves it alone.
            # A Red run after the League stopped at the lobby PC to deposit, bought the kit first and gave
            # it the bag's last free entry, and the Fishing Gurus then had no room for their rods.
            # A walk in stocks whatever the counter sells, the kit boss.kit sizes for the purse. The kit
            # stops at five restores and two Revives, so a check for 10 and 5 held on every walk in.
            kit = requested_goal in LEAGUE_TRIP and self.item_for(
                snapshot, DATA['marts'][WORLD[snapshot.map]['name']], requested_goal, project) is not None
            # A full bag still needs the clerk to sell from it. Without it, a trip planned outside for the
            # full bag ended at the lobby door, which saw nothing to buy and sent the player back out.
            self.restocking = bag_full or balls < ball_reserve or kit
        if self.restocking and hunting(project) and balls < ball_reserve and not bag_full and unfunded(snapshot, balls):
            # A trip the purse cannot fund is not started. The hunt goes on with the balls in hand and
            # ends below the five it needed to start, so a rematch can refill the purse.
            self.restocking = False
            if balls < HUNT_START_BALLS:
                return SupplyPlan(goal, abandon='The purse cannot buy the balls this hunt needs')
            return SupplyPlan(goal)
        legendary = legendary_project(project)
        if legendary and not dict(snapshot.items).get(ITEMS['MASTER_BALL']):
            ultras = dict(snapshot.items).get(ITEMS['ULTRA_BALL'], 0)
            self.restocking = ultras < (5 if project.get('supplies_prepared') else LEGENDARY_TRIP_ULTRAS) or bag_full
        if not (self.restocking and not healing and not in_league and goal.key != 'party_box' and has_pokedex):
            return SupplyPlan(goal)
        # A trip with the balls at the reserve and nothing to sell is for medicine, so a mart counts only
        # with a restore the bag takes. A Blue run after the League stood in Pewter City with 14 Ultra
        # Balls, no medicine and no room for a restore, and walked to Cinnabar Mart for one Ultra Ball.
        medicine_only = medicine == 0 and balls >= ball_reserve and not bag_full and not legendary
        targets = []
        for map_id, world in WORLD.items():
            if snapshot.map == MAPS['INDIGO_PLATEAU_LOBBY'] and map_id != snapshot.map:
                continue
            if map_id == MAPS['INDIGO_PLATEAU_LOBBY'] and map_id != snapshot.map and not (
                    snapshot.badges == 255 and plateau_side(snapshot)):
                # Route 23 turns back anyone without every badge, so this shop cannot be a plan yet, and
                # from south of Victory Road the walk would cross the road to shop.
                continue
            stock = DATA['marts'].get(world['name'], [])
            if map_id != snapshot.map and not legendary:
                stock = [item for item in stock if item in BALLS or item in HEALING or item == ITEMS['REVIVE']]
            if medicine_only:
                stock = [item for item in stock if item in HEALING]
            if bag_full or self.item_for(snapshot, stock, requested_goal, project, map_id) is not None:
                clerk = next((obj for obj in world['objects'] if obj[2] == 'SPRITE_CLERK'), None)
                if clerk and clerk[0] == 0:
                    targets.append((map_id, 2, clerk[1]))
        if held is not None and held not in targets:
            # The trip ends at the shop it picked once that counter has nothing left for the bag. A Red
            # run came into Viridian Mart with a full bag, sold a TM there and, since Viridian sells no
            # restore, walked on to Pewter for one.
            targets = []
        if targets and reach is not None:
            # The trip picks its shop when it starts, from those a walk reaches, and keeps it. North of
            # Victory Road with its boulders off their switches, a restock chose the southern marts and
            # wandered the road for 50 minutes.
            self.shop = held if held in targets else reach(tuple(targets))
            targets = [self.shop] if self.shop is not None else []
        if targets:
            return SupplyPlan(Goal('restock', 'Restock supplies',
                                   'Buy useful balls and medicine with a cash reserve', tuple(targets), 'left', True))
        self.restocking = False
        if legendary and dict(snapshot.items).get(ITEMS['ULTRA_BALL'], 0) < 5 and not dict(snapshot.items).get(ITEMS['MASTER_BALL']):
            return SupplyPlan(Goal('collect_plan', 'Plan another expedition',
                                   'Earn supplies before another legendary attempt'), True,
                              'Need money or bag space for legendary capture supplies')
        if (project and not legendary and not balls and held is None
                and (kinds.rules(project['method']).own_balls or project['method'] == 'static')):
            # A hunt with no ball, or a walk to a Pokémon that stands in the world, goes on only as a trip to
            # buy some, and no shop in reach sells one it can pay for. A trip that just ended here looks for
            # another shop first.
            return SupplyPlan(goal, abandon='No shop in reach sells the balls this hunt needs')
        return SupplyPlan(goal, bool(legendary))

    def step(self, snapshot, goal_key, project):
        """Request at the mart menu: sell surplus, buy the next supply, or leave."""
        stock = DATA['marts'].get(WORLD.get(snapshot.map, {}).get('name'), [])
        self.selling = ((self.selling and len(snapshot.items) > 15) or len(snapshot.items) >= 18
                        or self.raising_funds(snapshot))
        index = self._sale_choice(snapshot) if self.selling else None
        if index is not None:
            item = snapshot.items[index][0]
            return MenuDecision(tap('b'), ('Sell spare valuables to buy Poké Balls' if self.fund_balls else
                                           'Sell spare valuables to cover the Safari Zone entry fee')
                                if self.raising_funds(snapshot) else
                                'Sell surplus items, or a limited TM only when the bag is full, to make room for story items',
                                request=('sell', item, self._sale_quantity(snapshot, item)))
        item = self.item_for(snapshot, stock, goal_key, project, league_trip=self.league_trip)
        for supply in (BALL_KINDS, RESTORES):
            index = supply_sale(snapshot, supply)
            if index is not None and item in supply:
                spare, qty = snapshot.items[index]
                return MenuDecision(tap('b'), 'Sell a cure or a Revive to make room for a first ball or restore, '
                                    'which outranks it', request=('sell', spare, min(qty, TRADE_LIMIT)))
        self.selling = False
        prepared = item is None and legendary_project(project) and ITEMS['ULTRA_BALL'] in stock
        request = ('buy', item, self._buy_quantity(snapshot, stock, goal_key, project, item)) if item else None
        return MenuDecision(tap('b'), 'Restock balls and medicine while keeping a cash reserve', bool(prepared),
                            request)

    def _buy_quantity(self, snapshot, stock, goal_key, project, item):
        """Units the one-at-a-time rule would buy in a row, replayed on a simulated bag and purse."""
        price = PRICES.get(item, 0)
        count = dict(snapshot.items).get(item, 0)
        quantity = 1
        while quantity < min(TRADE_LIMIT, 99 - count) and price:
            items = tuple((i, q + quantity if i == item else q) for i, q in snapshot.items)
            if item not in dict(snapshot.items):
                items += ((item, quantity),)
            after = replace(snapshot, items=items, money=snapshot.money - price * quantity)
            if self.item_for(after, stock, goal_key, project, league_trip=self.league_trip) != item:
                break
            quantity += 1
        return quantity

    def _sale_quantity(self, snapshot, item):
        """Units of ``item`` the one-at-a-time rule would sell in a row."""
        price = PRICES.get(item, 0) // 2
        quantity = 1
        while quantity < TRADE_LIMIT:
            items = tuple((i, q - quantity if i == item else q) for i, q in snapshot.items)
            items = tuple(row for row in items if row[1])
            if len(items) < len(snapshot.items):
                break
            after = replace(snapshot, items=items, money=snapshot.money + price * quantity)
            index = self._sale_choice(after) if self.raising_funds(after) or len(after.items) > 15 else None
            if index is None or after.items[index][0] != item:
                break
            quantity += 1
        return quantity
