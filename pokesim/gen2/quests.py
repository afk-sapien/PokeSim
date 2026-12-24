"""Postgame gifts and legendary encounters driven by cartridge quest flags."""
from dataclasses import replace

from .flash import dark
from .ledger import make_room
from .menus import ChangeBox, FieldMove, ShowPartner, Storage, Teach
from .release import STONE_SHOW_CLAIM, claim, unclaim
from .standdown import exhausted, setup_key, stand_down, standing_down
from . import kinds
from .field_keep import fetched
from ..planning.decide import NO_GIFT
from ..planning.ledger import FIELD_MOVES
from ..planning.stance import HUNT


# The Burned Tower rock stands down for a while when no party member can smash it.
RELEASE_ROCK_KEY = 'release_rock'
# Crystal's Wise Trio, whose test opens the Tin Tower to Suicune.
SAGES = ('GAKU', 'MASA', 'KOJI')
# Tries at a gift before it stands down. The policy reads a text box before it walks, so a try is one
# press of A at the gift's spot. A giver who is there answers the first press and gives the gift. A
# giver who is not there never answers, and one who turns the run away, as for a full Items pocket,
# costs a try each time.
GIFT_PRESSES = 24
# The goals of a trip to a static legendary.
LEGEND_TRIPS = frozenset({'legend_suicune', 'legend_lugia', 'legend_ho_oh'})


def beasts_wait(data, snapshot):
    """Whether Gold's and Silver's beasts still wait behind the Burned Tower rock, which Rock Smash clears."""
    return data.game != 'crystal' and not snapshot.event('EVENT_RELEASED_THE_BEASTS')


def asked_machines(data, snapshot):
    """The machines a quest still asks for, which no sale takes: the Battle Tower's, Rock Smash while the
    beasts wait, and a field hunt's while a species it finds is missing."""
    from .collection import FIELD_HUNTS
    from .tower import MACHINES, TOXIC
    names = [name for _, name in (*MACHINES, TOXIC)] + ['TM08'] * beasts_wait(data, snapshot)
    hunted = {row['method'] for row in data.encounters if row['species'] not in snapshot.owned}
    names += ['TM_' + label.replace(' ', '_') for method, (_, label) in FIELD_HUNTS.items() if method in hunted]
    return {data.items[name] for name in names if name in data.items}


def rock_smash_task(policy, snapshot):
    """Using Rock Smash, or teaching it from TM08 in the bag, or None when no party member can."""
    slot = next((i for i, mon in enumerate(snapshot.party) if 249 in mon.moves and not mon.egg), None)
    if slot is not None:
        return FieldMove(slot, 'ROCK SMASH')
    if policy.data.items['TM_ROCK_SMASH'] not in dict(snapshot.items):
        return None
    slot = next((i for i, mon in enumerate(snapshot.party) if not mon.egg
                 and 249 in policy.data.species[mon.species]['machines']
                 and not all(move in FIELD_MOVES for move in mon.moves)), None)
    return Teach(249, slot) if slot is not None else None


def no_room(snapshot):
    """The party and every box are full, so a gift has nowhere to go until a release frees a slot.

    Depositing a partner needs a box slot too. Without this a run whose boxes held only Pokémon it may
    not release walked to a PC for room, found none and turned it off, for days.
    """
    from .release import headroom
    return len(snapshot.party) >= 6 and headroom(snapshot) == 0


def room_for_gift(policy, snapshot, Goal):
    if len(snapshot.party) < 6:
        return None
    goal = policy.storage_goal(snapshot)
    return replace(goal, key='collection_gift_room', label='Make room for a new partner')


# The goals besides the gift_ ones that take a gift at their spot. A full Items pocket turns each of
# these away and leaves its flag unset. The trade items share one key, so each gift counts by its map too.
ITEM_GIFTS = frozenset({'collection_trade_item', 'collection_stone', 'collection_stone_show'})


def gift_goal(key):
    return key.startswith('gift_') or key in ITEM_GIFTS


def gift_key(key, map_name):
    return f'gift:{key}:{map_name}'


def pressed(policy, key, map_name):
    """Count a try at the gift ``key`` on ``map_name``, and set the gift aside once ``GIFT_PRESSES`` tries
    did not get it.

    A giver who is not where the run talks from never answers, so without this the gift was chosen
    again after every recovery, for hours.
    """
    name = gift_key(key, map_name)
    if exhausted(policy, name, GIFT_PRESSES):
        stand_down(policy, name, failure=NO_GIFT.kind)


def answering(policy, key, map_name):
    """Whether the gift ``key`` on ``map_name`` is not set aside after too many tries."""
    return not standing_down(policy, gift_key(key, map_name))


def open_gift(policy, snapshot, key, flag, map_name):
    """Whether the gift ``key`` is still to get and is not set aside."""
    return not snapshot.event(flag) and answering(policy, key, map_name)


def item_gift(policy, snapshot, key, item, label, map_name, script):
    """The talk for the gift ``key``, which gives ``item``, once the bag takes it: before it the walk that frees
    room, and None when nothing can go, with the gift stood down for a full bag (ledger.make_room)."""
    goal = make_room(policy, snapshot, item, gift_key(key, map_name))
    if goal is None:
        return policy.person(snapshot, key, label, map_name, script)
    return goal or None


def master_ball(policy, snapshot):
    return item_gift(policy, snapshot, 'gift_master_ball', policy.data.items['MASTER_BALL'], 'Receive Elm’s Master Ball',
                     'ELMS_LAB', 'ProfElmScript')


def flash_gift(policy, snapshot, picked=None):
    """The talk with Elder Li for HM05 on a dark trip, once the Zephyr Badge lets Flash light a cave, or None.

    The story takes Flash only while the road is still in Violet City (policy/story.py), so a game that passed
    Violet before that step existed walked every dark cave dark. It is fetched only for a dark trip: standing in
    an unlit dark cave, or with ``picked``, the goal this decision picks, ending in one. The gifts rung has no
    pick yet, so the collection asks again once it has one. A walk to Li under way goes on outside the cave and
    after a heal or a shop visit on the way. Anywhere else it waits, so training and other work are never cut
    into for it. An HM needs no bag or party room."""
    if not (open_gift(policy, snapshot, 'gift_hm05', 'EVENT_GOT_HM05_FLASH', 'SPROUT_TOWER_3F') and snapshot.badges & 1):
        return None
    data = policy.data
    if not (dark(data, snapshot.map) and not snapshot.flash or getattr(policy, 'ladder_pick', None) == 'gifts:gift_hm05'
            or getattr(getattr(policy, 'goal', None), 'key', None) == 'gift_hm05'
            or picked is not None and dark(data, data.map_ids.get(picked.map_name))):
        return None
    return policy.person(snapshot, 'gift_hm05', 'Receive Flash from Elder Li', 'SPROUT_TOWER_3F', 'SageLiScript')


def gifts(policy, snapshot, Goal):
    data = policy.data
    if open_gift(policy, snapshot, 'gift_master_ball', 'EVENT_GOT_MASTER_BALL_FROM_ELM', 'ELMS_LAB'):
        goal = master_ball(policy, snapshot)
        if goal:
            return goal
    goal = flash_gift(policy, snapshot)
    if goal:
        return goal
    if no_room(snapshot):
        return None
    if open_gift(policy, snapshot, 'gift_eevee', 'EVENT_GOT_EEVEE', 'BILLS_FAMILYS_HOUSE'):
        if snapshot.event('EVENT_MET_BILL'):
            return Goal('meet_bill', 'Meet Bill in Ecruteak', 'ECRUTEAK_POKECENTER_1F', 4, 5)
        return room_for_gift(policy, snapshot, Goal) or policy.person(snapshot, 'gift_eevee', 'Receive Eevee from Bill',
            'BILLS_FAMILYS_HOUSE', 'BillScript')
    if data.game == 'crystal' and open_gift(policy, snapshot, 'gift_odd_egg', 'EVENT_GOT_ODD_EGG', 'DAY_CARE'):
        if snapshot.egg_ready:
            # While a bred egg waits, the Day Care man stands outside on Route 34 and his spot inside is
            # empty. A Crystal run pressed A at that spot for hours. Taking the egg brings him back in.
            return room_for_gift(policy, snapshot, Goal) or policy.person(snapshot, 'collection_breed_egg',
                'Receive the Day Care egg before the Odd Egg', 'ROUTE_34', 'DayCareManScript_Outside')
        return room_for_gift(policy, snapshot, Goal) or policy.person(snapshot, 'gift_odd_egg', 'Receive the Day Care’s Odd Egg',
            'DAY_CARE', 'DayCareManScript_Inside')
    if data.game == 'crystal' and open_gift(policy, snapshot, 'gift_dratini', 'EVENT_GOT_DRATINI', 'DRAGON_SHRINE'):
        return room_for_gift(policy, snapshot, Goal) or policy.person(snapshot, 'gift_dratini', 'Receive the Dragon Master’s Dratini',
            'DRAGON_SHRINE', 'DragonShrineElder1Script')
    if open_gift(policy, snapshot, 'gift_tyrogue', 'EVENT_GOT_TYROGUE_FROM_KIYO', 'MOUNT_MORTAR_B1F'):
        return room_for_gift(policy, snapshot, Goal) or policy.person(snapshot, 'gift_tyrogue', 'Meet Kiyo in Mt. Mortar',
            'MOUNT_MORTAR_B1F', 'MountMortarB1FKiyoScript')
    return None


def legends(policy, snapshot, Goal, returned=frozenset()):
    """The next step toward a legendary missing from the Pokédex, or toward one of ``returned``, the
    walking returns this trip goes for again (collection.return_price says what such a trip is worth)."""
    from .celebi import journey
    celebi = journey(policy, snapshot, Goal, returned)
    if celebi:
        return celebi
    owned = snapshot.owned - returned
    if {243, 244, 245, 249, 250} <= owned:
        policy.collection.pop('roam_started', None)
        return None
    # The quest owns the lead on every step it returns, so the sleeper static_lead picked keeps the lead
    # through steps such as making box room that do not ask for it again. A goal another journey owns,
    # a roaming beast's or a training walk's, keeps its owner.
    return own(static_quest(policy, snapshot, Goal, owned, returned), 'static')


def own(goal, lead):
    """``goal``, and the trip it prepares, owned by ``lead`` unless it names an owner already (Goal.lead)."""
    if goal is None or goal.lead is not None:
        return goal
    return replace(goal, lead=lead, trip=own(goal.trip, lead))


def static_gate(policy, snapshot, owned, past_rock=False):
    """The step static_quest takes before Lugia's and Ho-Oh's trips, by its goal key, or None once it has passed
    every one: room for a catch, Elm's Master Ball, the beasts released in Gold and Silver, the wing from Pewter
    and Crystal's Suicune. 'no_rock_smash' is the Burned Tower rock with no one who can smash it, which the quest
    stands down and goes past.

    ``past_rock`` passes that rock as the quest does. Its stand-down is a write of the legends rung's build, which
    lands only when the rung's writes do (collection.draft), so a reader outside the quest (static_due) would see
    the rock where the quest goes on to its trip."""
    data = policy.data
    if not snapshot.can_catch:
        return 'collection_box'
    if open_gift(policy, snapshot, 'gift_master_ball', 'EVENT_GOT_MASTER_BALL_FROM_ELM', 'ELMS_LAB'):
        return 'gift_master_ball'
    if beasts_wait(data, snapshot) and not standing_down(policy, RELEASE_ROCK_KEY):
        tower = data.map_ids['BURNED_TOWER_1F']
        if snapshot.map == data.map_ids['BURNED_TOWER_B1F'] or 3 in policy.nav.regions.cleared_rocks.get(tower, set()):
            return 'release_beasts'
        if not snapshot.event('EVENT_GOT_TM08_ROCK_SMASH'):
            return 'rock_smash'
        if rock_smash_task(policy, snapshot):
            return 'collection_release_rock'
        if not past_rock:
            return 'no_rock_smash'
    wing = 'RAINBOW_WING' if data.game == 'silver' else 'SILVER_WING'
    if data.items[wing] not in dict(snapshot.items):
        return 'pewter_wing'
    if data.game == 'crystal' and not snapshot.event('EVENT_FOUGHT_SUICUNE'):
        if not snapshot.event('EVENT_KOJI_ALLOWS_YOU_PASSAGE_TO_TIN_TOWER'):
            if (snapshot.map == data.map_ids['ECRUTEAK_TIN_TOWER_ENTRANCE']
                    and snapshot.x < 10 and snapshot.y >= 6
                    and not snapshot.event('EVENT_TEMPORARY_UNTIL_MAP_RELOAD_1')):
                return 'clear_bell'
            for trainer in SAGES:
                if not snapshot.event(f'EVENT_BEAT_SAGE_{trainer}'):
                    return 'sage_' + trainer.lower()
        # A walking return clears the fought flag of an owned Suicune, which only its own trip goes back for.
        if 245 not in owned:
            return 'legend_suicune'
    return None


# The people static_quest talks to on its way (static_gate): label, map and script.
GATE_PEOPLE = {
    'rock_smash': ('Prepare to explore the Burned Tower', 'ROUTE_36', 'Route36RockSmashGuyScript'),
    'pewter_wing': ('Hear the old man’s story in Pewter', 'PEWTER_CITY', 'PewterCityGrampsScript'),
    'clear_bell': ('Show the Clear Bell to the tower’s guardian', 'ECRUTEAK_TIN_TOWER_ENTRANCE',
                   'EcruteakTinTowerEntranceSageScript'),
    **{'sage_' + trainer.lower(): ('Pass the Wise Trio’s test', 'WISE_TRIOS_ROOM', 'TrainerSage' + trainer.title())
       for trainer in SAGES},
}


def static_quest(policy, snapshot, Goal, owned, returned):
    """legends() past Celebi: the next step toward Lugia, Ho-Oh, Crystal's Suicune or a roaming beast missing
    from ``owned``."""
    data = policy.data
    gate = static_gate(policy, snapshot, owned)
    if gate == 'collection_box':
        if policy.no_room(snapshot):
            return None
        goal = policy.storage_goal(snapshot)
        return replace(goal, key='collection_box', label='Make room for the legendary encounter')
    if gate == 'gift_master_ball':
        goal = master_ball(policy, snapshot)
        if goal:
            return goal
        # A full bag stood the gift down (ledger.make_room), so the quest goes on past it.
        gate = static_gate(policy, snapshot, owned)
    if gate == 'no_rock_smash':
        # No one knows Rock Smash and TM08 is used up or no one can learn it, so the rock would be
        # waited at forever. The beasts wait while the other legends go on.
        stand_down(policy, RELEASE_ROCK_KEY)
        gate = static_gate(policy, snapshot, owned)
    if gate in GATE_PEOPLE:
        return policy.person(snapshot, gate, *GATE_PEOPLE[gate])
    if gate == 'collection_release_rock':
        return Goal('collection_release_rock', 'Clear the Burned Tower passage', 'BURNED_TOWER_1F', 4, 4, 'up')
    if gate == 'release_beasts':
        return Goal('release_beasts', 'Awaken the legendary beasts in the Burned Tower', 'BURNED_TOWER_B1F', 9, 5)
    if gate == 'legend_suicune':
        trip = Goal('legend_suicune', 'Meet Suicune at the Tin Tower', 'TIN_TOWER_1F', 9, 12, kind=HUNT, species=245)
        return static_lead(policy, snapshot, 245, Goal, trip) or trip
    items = dict(snapshot.items)
    due = static_due(policy, snapshot, owned)
    if 249 in due:
        goal = static_trip(policy, snapshot, 249, Goal, hunt(policy.person(
            snapshot, 'legend_lugia', 'Seek Lugia in the Whirl Islands', 'WHIRL_ISLAND_LUGIA_CHAMBER', 'Lugia'), 249))
        if goal:
            return goal
    if (data.game == 'crystal' and 250 not in snapshot.owned and data.items['RAINBOW_WING'] not in items
            and holds_the_beasts(policy, snapshot)):
        return policy.person(snapshot, 'rainbow_wing', 'Return to the Tin Tower with the three beasts',
                             'TIN_TOWER_1F', 'TinTower1FSage5Script')
    if 250 in due:
        goal = static_trip(policy, snapshot, 250, Goal, hunt(policy.person(
            snapshot, 'legend_ho_oh', 'Seek Ho-Oh above the Tin Tower', 'TIN_TOWER_ROOF', 'TinTowerHoOh'), 250))
        if goal:
            return goal
    return roamers(policy, snapshot, Goal, returned)


def static_trip(policy, snapshot, species, Goal, trip):
    """The first step of ``trip`` to static legendary ``species``: the walk to buy the balls it waits for
    (ball_buy) while ball_ready holds it back, then its sleeper's lead (static_lead) or the trip itself. None
    when no ball it could use can be bought, so the quest goes on past it."""
    if not ball_ready(policy, snapshot):
        return ball_buy(policy, snapshot, trip)
    return static_lead(policy, snapshot, species, Goal, trip) or trip


# The walk to the clerk that starts a static legendary trip short of balls (ball_buy).
BALL_BUY = 'collection_static_balls'


def trip_balls(policy, snapshot):
    """The balls that end a static legendary trip's wait (ball_ready), by preference: Ultra Balls when the money
    covers the stock (ultra_shortfall), else the best ball the money buys. The shop's own row holds back the same
    money (ledger.buy_reserve). Empty when no such ball can be bought."""
    from .ledger import ball_names, buy_reserve, fits, price
    data = policy.data
    spend = snapshot.money - buy_reserve(policy, snapshot, 'balls')
    names = ball_names(snapshot) if ultra_shortfall(policy, snapshot) else ('ULTRA_BALL',)
    return [data.items[name] for name in names
            if price(data, name) <= spend and fits(data, snapshot, data.items[name])]


def ball_buy(policy, snapshot, trip):
    """``trip``'s first step while it waits for balls: the walk to the nearest clerk in this region who sells one
    it can use (trip_balls). The step carries the trip, so the rung offers it under the trip's key at the trip's
    price, with the walk to the shop and on to the trip (collection.Rungs.offer). Its pick names the trip's phase,
    which opens the shop's rows for the meeting (ledger.supplies), so the shop errand buys the balls in its place,
    on the way or at the clerk (planning/decide.serve). None when no clerk can be reached, or while ball
    purchases stand down (errands.BUY_KEY), since the clerk would then sell nothing."""
    from .errands import BUY_KEY
    from .standdown import standing_down
    if standing_down(policy, BUY_KEY):
        return None
    data = policy.data
    for item in trip_balls(policy, snapshot):
        shops = []
        for mid, entry in data.maps.items():
            if entry['region'] != policy.travel_region(snapshot):
                continue
            for shop in entry['shops']:
                if item in shop['items'] and policy.clerk_present(snapshot, entry, shop):
                    route = policy.nav.walk(snapshot, mid)
                    if route is not None:
                        shops.append((len(route), mid, entry['constant'], shop['script']))
        if shops:
            _, _, name, script = min(shops)
            return replace(policy.person(snapshot, BALL_BUY, 'Buy balls for the legendary trip', name, script), trip=trip)
    return None


def static_due(policy, snapshot, owned):
    """Lugia and Ho-Oh, by Pokédex number, whose trips static_quest offers (static_trip): none before the quest has
    passed every step before them (static_gate), then each one missing from ``owned`` and not yet fought, with the
    Rainbow Wing in the bag for Ho-Oh. A rock no one can smash is passed as the quest passes it (static_gate's
    ``past_rock``)."""
    if static_gate(policy, snapshot, owned, past_rock=True) is not None:
        return set()
    due = set()
    if 249 not in owned and not snapshot.event('EVENT_FOUGHT_LUGIA'):
        due.add(249)
    if (250 not in owned and policy.data.items['RAINBOW_WING'] in dict(snapshot.items)
            and not snapshot.event('EVENT_FOUGHT_HO_OH')):
        due.add(250)
    return due


def roams(data, species):
    """Whether ``species`` is a roaming beast: Raikou, Entei, and Suicune outside Crystal."""
    return species in {243, 244} or species == 245 and data.game != 'crystal'


TRIP_KEYS = {249: 'legend_lugia', 250: 'legend_ho_oh'}


def trip_waits(policy, rung, dex):
    """Whether rung ``rung`` passes over its trip to ``dex`` now, as collection.Rungs.offer does: the watchdog
    stood the rung down (emulator._give_up), the trip's setups stood down (collection.count_setup), or the walk to
    it found no route lately (policy.no_route). No hold or lead stand-down ever names a legendary trip."""
    from .standdown import rung_key
    trip = TRIP_KEYS[dex]
    if standing_down(policy, rung_key(rung)) or standing_down(policy, setup_key(f'{rung}:{trip}')):
        return True
    # A policy with no walks has no failed routes, as offer's no_route_waiting reads it.
    if getattr(policy, 'unreachable', None) is None:
        return False
    routes = policy.unreachable()
    return any(row['goal'] == trip and routes.waiting(trip, row['map'], row['targets'], policy.clock)
               for row in routes.attempts())


def trip_due(policy, snapshot):
    """Whether a Lugia or Ho-Oh trip worth a new entry is due (static_due) and its rung can offer it (trip_waits):
    a legendary missing from the Pokédex, or a delivered return (policy.returned) its rung prices as one
    (collection.return_price). Each asks the quest with its own Pokédex (collection.journey): the legends rung
    with every owned entry, a returned rung without its return. Before Red is beaten the ladder does not run, so
    no trip is due. The Ultra Balls ordinary catches leave (reserved_ultras) read this answer, so neither a trip
    the ladder passes over nor a return worth only a better roll keeps its stock from the hunts."""
    from ..planning.arbiter import Tier
    from .collection import return_price
    from .kanto import red_beaten
    if not red_beaten(policy, snapshot):
        return False
    owned = set(snapshot.owned)
    rungs = [('legends', set())] + [('returned', {dex}) for dex in policy.returned
                                    if return_price(policy, snapshot, dex)[0] == Tier.PROGRESS]
    return any(not trip_waits(policy, rung, dex)
               for rung, returned in rungs for dex in static_due(policy, snapshot, owned - returned))


def holds_the_beasts(policy, snapshot):
    """Whether the party or a PC box holds Raikou, Entei and Suicune with the player's trainer ID.

    Crystal's Tin Tower sage only stands there to give the Rainbow Wing then (pret BeastsCheck), so a
    beast in the Pokédex that was traded away, or that came in a trade, does not count.
    """
    from pokecore.gen2.state import trainer_id
    player = trainer_id(policy.memory, policy.data.game)
    return {243, 244, 245} <= {mon.species for mon in snapshot.party + snapshot.stored if mon.trainer_id == player}


def hunt(goal, species):
    """A trip to static legendary ``species`` as a hunt, which runs from every other wild battle on the way.

    As a story goal it fought each one with the sleeper lead, so the lead's strong attacks ran out
    on Route 41 or in the Whirl Islands and the trip turned back to a Pokémon Center before it met
    the legendary, again and again. Gen I's legendary expeditions are hunts for the same reason.
    """
    return None if goal is None else replace(goal, kind=HUNT, species=species)


# Where a roaming beast may go next from each route (pret data/wild/roammon_maps.asm, the same in all three games).
ROAM_MAPS = {
    29: (30, 46), 30: (29, 31), 31: (30, 32, 36), 32: (36, 31, 33), 33: (32, 34), 34: (33, 35),
    35: (34, 36), 36: (35, 31, 32, 37), 37: (36, 38, 42), 38: (37, 39, 42), 39: (38,),
    42: (43, 44, 37, 38), 43: (42, 44), 44: (42, 43, 45), 45: (44, 46), 46: (45, 29),
}


def roam_neighbours(data, mid):
    """Maps a roamer standing on mid can move to when the player next crosses a map connection."""
    name = data.maps.get(mid, {}).get('constant', '')
    if not name.startswith('ROUTE_') or not name[6:].isdigit() or int(name[6:]) not in ROAM_MAPS:
        return ()
    return tuple(data.map_ids[f'ROUTE_{route}'] for route in ROAM_MAPS[int(name[6:])])


def roamer_speed(policy, species, level):
    """The roaming beast's Speed, from its stored DVs once it has been met, else the highest possible.

    Roamers carry no stat experience, and the cartridge keeps their DVs in the roam struct after the
    first encounter, so the Speed stat is exact from then on.
    """
    from pokecore.gen2.ram import Memory
    dv = 15
    if policy.memory is not None and 'wRoamMon1' in policy.data.symbols:
        mem = Memory(policy.memory, policy.data)
        for index in (1, 2, 3):
            raw = mem.read(f'wRoamMon{index}', 7)
            if raw[0] == species and (raw[5] or raw[6]):
                dv = raw[6] >> 4
    return (policy.data.species[species]['stats'][3] + dv) * 2 * level // 100 + 5


def sleep_move(data, mon, species):
    """The most accurate sleep move this Pokémon can still use on the given species, as (accuracy, move)."""
    moves = [(data.moves[move]['accuracy'], move) for move, pp in zip(mon.moves, mon.pp)
             if pp and data.moves.get(move, {}).get('effect') == 'EFFECT_SLEEP'
             and all(data.matchups.get((data.moves[move]['type'], kind), 1) for kind in data.species[species]['types'])]
    return max(moves, default=None)


def roam_lead(policy, snapshot, wanted):
    """Pick the Pokémon that should lead against the roaming beasts, and the level it needs.

    A roaming beast flees on its first turn before the player can act, unless the player's Pokémon
    moves first. A faster lead that puts it to sleep stops the flight (TryEnemyFlee keeps a sleeping
    or frozen opponent in battle), and sleep is also the only status that raises the catch chance in
    Gen II. Mean Look or Spider Web on the same lead keeps the beast from leaving after it wakes. Only
    sleep counts on the roamer: switching in a sleeper resets Mean Look and gives the beast its turn.
    """
    from pokecore.gen2.ram import calculated_stats, experience_at
    data = policy.data
    need = max(roamer_speed(policy, roamer['species'], roamer['level']) for roamer in wanted)
    options = []
    for mon in snapshot.party + snapshot.stored:
        if mon.egg or mon.species not in data.species:
            continue
        sleep = [sleep_move(data, mon, roamer['species']) for roamer in wanted]
        if None in sleep:
            continue
        base = data.species[mon.species]['stats']
        level = mon.level
        while level <= 100 and calculated_stats(base, level, mon.dvs, mon.stat_exp)[3] <= need:
            level += 1
        if level > 100:
            continue
        cost = max(0, experience_at(level, data.species[mon.species]['growth']) - mon.experience)
        trap = any(pp and data.moves.get(move, {}).get('effect') == 'EFFECT_MEAN_LOOK' for move, pp in zip(mon.moves, mon.pp))
        options.append(((cost, not trap, -min(sleep)[0], mon.box is not None, mon.level), mon, level))
    if not options:
        return None
    _, mon, level = min(options, key=lambda row: row[0])
    return mon, level


def prepare_lead(policy, snapshot, wanted, Goal, trip=lambda: None):
    """Train, withdraw and lead with the roamer sleeper. None once it leads the party.

    The withdrawal and the lead swap are setups of the search, which ``trip`` builds, and carry it
    (policy/state.py Goal.trip). Training is not a setup, since the levels it gains stay.
    """
    from .menus import Lead
    from pokecore.gen2.ram import Memory
    from .teams import assemble, key
    from .training import begin, identity, journey as train
    state, data = policy.collection, policy.data
    choice = roam_lead(policy, snapshot, wanted)
    if choice is None:
        state.pop('roam_lead', None)
        return None
    mon, level = choice
    if mon.level < level:
        state.pop('roam_lead', None)
        state['roam_started'] = policy.decisions  # Training time does not count against the search.
        if policy.memory is None:
            return None
        if not state.get('training'):
            begin(policy, kinds.project({'identity': identity(mon), 'target': mon.species, 'item': None,
                                         'species': mon.species, 'terminal': True, 'level_goal': level}), snapshot)
        return train(policy, snapshot, Memory(policy.memory, data), Goal)
    state['roam_lead'] = identity(mon)
    if mon.box is not None:
        # Carried eggs stay in the team when they can, since an egg only hatches in the party. Only a
        # member that keeps a field move outranks one (put_away_rank). The keep reads the party alone: the
        # deposit runs before the withdrawal, and a field move only the sleeper brings would be missing
        # between them, so the HM loop would fetch its user back.
        from .breeding import put_away_rank
        team, owned = list(snapshot.party), fetched(snapshot)
        if len(team) >= 6:
            team.remove(min(team[1:], key=lambda row: (put_away_rank(policy, snapshot, team, row, owned), row.egg,
                                                       row.held_item == data.items['EXP_SHARE'], row.level)))
        # The setups own the lead as the search does (Goal.lead), and the training above names its own owner.
        return own(assemble(policy, snapshot, [key(row) for row in team] + [key(mon)], Goal,
                            f'Bring {mon.name} to lead against the roaming beasts', trip()), 'roam')
    slot = snapshot.party.index(mon)
    if slot:
        lead = Lead(slot, (mon.trainer_id, mon.dvs))
        if not policy.allowed(lead, snapshot):
            return None  # A refused reorder is retried later, and the hunt goes on meanwhile.
        if policy.menu is None:
            policy.menu = lead
        return Goal('collection_roam_lead', f'Lead with {mon.name} to put the roaming beasts to sleep',
                    data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y, trip=trip(), lead='roam')
    return None


ULTRA_STOCK = 10


def ultra_shortfall(policy, snapshot):
    """Fewer than ten Ultra Balls and too little money to buy them before a static legendary trip.

    Asleep, a catch rate of 3 gives about 13/256 per Ultra Ball against about 11/256 per Poké Ball,
    so the trip waits for a League run to pay for a full stock instead of spending the encounter.
    """
    from .ledger import held_money, price
    ultras = dict(snapshot.pockets['balls']).get(policy.data.items['ULTRA_BALL'], 0)
    return (ultras < ULTRA_STOCK
            and snapshot.money < price(policy.data, 'ULTRA_BALL') * ULTRA_STOCK + held_money(policy.data, snapshot))


def static_wanted(policy, snapshot):
    """Lugia, Ho-Oh or Crystal's Suicune is missing from the Pokédex and waiting in its room.

    A walking return of an owned one does not count. Its trip is worth only a better roll, so it stocks
    balls while it is the work (ledger.supplies) and never starts a League run for Ultra Ball money."""
    owned = snapshot.owned
    statics = [(249, 'LUGIA'), (250, 'HO_OH')] + ([(245, 'SUICUNE')] if policy.data.game == 'crystal' else [])
    return any(dex not in owned and not snapshot.event('EVENT_FOUGHT_' + flag) for dex, flag in statics)


def ball_ready(policy, snapshot):
    """A ball other than the Master Ball is in the pack, or the Master Ball is and no roaming beast still needs
    it, and the Ultra Ball stock is full or cannot be afforded yet.

    Without a ball, a static legendary battle could only knock it out, so the trip starts with their buy
    (static_trip).
    """
    master = policy.data.items['MASTER_BALL']
    regular = any(item != master and count for item, count in snapshot.pockets['balls'])
    held = any(item == master and count for item, count in snapshot.pockets['balls'])
    return (regular or held and not beasts_roaming(policy, snapshot)) and not (
        regular and ULTRA_STOCK > dict(snapshot.pockets['balls']).get(policy.data.items['ULTRA_BALL'], 0)
        and not ultra_shortfall(policy, snapshot))


def reserved_ultras(policy, snapshot):
    """The Ultra Balls an ordinary catch leaves in the pack: up to the ULTRA_STOCK a due Lugia or Ho-Oh trip worth
    a new entry waits for (trip_due, ball_ready), none while no such trip is due.

    A Silver hunt for Shellder and Seel copies threw all 20 Ultra Balls first while 40 Poké Balls stayed in the
    pack, and the Lugia trip it then waited for came 30 minutes later, after a League run. A shiny, a one-time
    encounter, a roaming beast and a contest catch keep every ball (ledger.keeps_every_ball)."""
    ultras = dict(snapshot.pockets['balls']).get(policy.data.items['ULTRA_BALL'], 0)
    return min(ultras, ULTRA_STOCK) if ultras and trip_due(policy, snapshot) else 0


def beasts_roaming(policy, snapshot):
    """A roaming beast is still wanted. Those flee, so they are the hardest catch and keep the Master Ball."""
    owned = snapshot.owned - policy.returned
    return any(row['species'] not in owned and row['map'] in policy.data.maps for row in snapshot.roamers)


def static_legend(data, species):
    """Lugia, Ho-Oh and Crystal's Tin Tower Suicune: catch rate 3, met once at a fixed spot."""
    return species in {249, 250} or species == 245 and data.game == 'crystal'


def static_level(data, species):
    """The level a static legendary is met at: the version mascot at 40, the other one at 70, Crystal's at 60."""
    if data.game == 'crystal':
        return 40 if species == 245 else 60
    return 40 if species == {'gold': 250, 'silver': 249}.get(data.game) else 70


SAFEGUARD_TURNS = 5


def sleep_odds(accuracy, hits, guard_share, faster, tries=8):
    """Chance a sleep move with this ``accuracy`` lands before the sleeper takes ``hits`` hits.

    The sleeper tries once a turn, at most ``tries`` times, and a ``faster`` one moves first each turn.
    The legendary picks Safeguard on ``guard_share`` of its turns. That turn deals no damage, and sleep
    cannot land for five turns, the one it was cast in included. Safeguard fails while it is up. Every
    other turn is a hit. With no Safeguard this is one try a turn until the sleeper faints.
    """
    landed, states = 0.0, {(hits, 0, tries): 1.0}
    # A legendary that picks Safeguard each time it ends could hold a slower sleeper off forever, so the
    # turns stop at a count the rest of the chance is too small to matter by.
    for _ in range(64):
        after = {}
        for (left, guard, ready), share in states.items():
            if faster and not guard:
                landed, share, ready = landed + share * accuracy, share * (1 - accuracy), ready - 1
            for chance, left_after, guard_after in ((guard_share, left, guard or SAFEGUARD_TURNS),
                                                     (1 - guard_share, left - 1, guard)):
                part, ready_after = share * chance, ready
                if not part or not left_after:
                    continue
                if not faster and not guard_after:
                    landed, part, ready_after = landed + part * accuracy, part * (1 - accuracy), ready - 1
                state = (left_after, max(0, guard_after - 1), ready_after)
                after[state] = after.get(state, 0) + part
        states = {state: share for state, share in after.items() if state[2] > 0}
        if not states:
            break
    return landed


def sleep_chance(policy, mon, species, level):
    """Chance this Pokémon puts the legendary to sleep before it faints, from the legendary's strongest hit.

    A wild Pokémon picks its move at random, so Lugia and Ho-Oh, which know Safeguard, cast it on about
    one turn in four (sleep_odds). Those turns cost the sleeper its tries but deal no damage.
    """
    from types import SimpleNamespace
    from pokecore.gen2.ram import calculated_stats
    data = policy.data
    sleep = sleep_move(data, mon, species)
    if sleep is None:
        return 0
    learned = [move for at, move in data.species[species]['learnset'] if at <= level]
    moves = list(dict.fromkeys(reversed(learned)))[:4]
    stats = calculated_stats(data.species[species]['stats'], level, (15,) * 5, (0,) * 5)
    enemy = SimpleNamespace(species=species, level=level, stats=stats)
    target = SimpleNamespace(enemy_species=mon.species, enemy_level=mon.level, enemy_hp=mon.stats[0],
                             enemy_defense=mon.stats[2], enemy_special_defense=mon.stats[5])
    hit = max((policy.move_score(move, enemy, target) for move in moves), default=0)
    turns = -(-mon.stats[0] // max(1, int(hit))) if hit else 8
    guarded = sum(data.moves.get(move, {}).get('effect') == 'EFFECT_SAFEGUARD' for move in moves)
    # A slower sleeper takes the first hit before it can move.
    return sleep_odds(sleep[0] / 100, turns, guarded / len(moves) if moves else 0, mon.stats[3] > stats[3])


def static_lead(policy, snapshot, species, Goal, trip=None):
    """Withdraw and lead with the Pokémon most likely to put a static legendary to sleep.

    Sleep adds 10 to the catch chance in Gen II, where a catch rate of 3 otherwise gives 3 in 256 per
    Ultra Ball, so the lead that lands it before fainting matters more than how hard it hits. None once
    that Pokémon leads, or when no Pokémon knows a sleep move the legendary is not immune to. Each step
    is a setup of ``trip``, the trip to the legendary, and carries it (policy/state.py Goal.trip).
    """
    from .menus import Lead
    from .teams import assemble, key
    data = policy.data
    level = static_level(data, species)
    options = [(sleep_chance(policy, mon, species, level), mon.box is None, mon.level, mon)
               for mon in snapshot.party + snapshot.stored if not mon.egg and mon.species in data.species]
    options = [row for row in options if row[0] > 0]
    if not options:
        return None
    mon = max(options, key=lambda row: row[:3])[3]
    # False Swipe chips a sleeping legendary to 1 HP with no risk, so a Pokémon that knows it comes too.
    swipers = [row for row in snapshot.party + snapshot.stored if not row.egg and row is not mon
               and any(pp and data.moves.get(move, {}).get('effect') == 'EFFECT_FALSE_SWIPE' for move, pp in zip(row.moves, row.pp))]
    swiper = None if any(row.box is None for row in swipers) else max(swipers, key=lambda row: row.level, default=None)
    joining = [row for row in (mon, swiper) if row is not None and row.box is not None]
    if joining:
        # Carried eggs stay in the team when they can, since an egg only hatches in the party. Only a
        # member that keeps a field move outranks one (put_away_rank). The ranking is read again after each
        # removal, from the team that would leave. It reads the party alone: the deposits run before the
        # withdrawals, and a field move only a joining member brings would be missing between them, so the
        # HM loop would fetch its user back.
        from .breeding import put_away_rank
        team, owned = list(snapshot.party), fetched(snapshot)
        while len(team) + len(joining) > 6:
            team.remove(min((row for row in team[1:] if row is not mon), key=lambda row: (
                put_away_rank(policy, snapshot, team, row, owned), row.egg,
                row.held_item == data.items['EXP_SHARE'], row.level)))
        return assemble(policy, snapshot, [key(row) for row in team + joining], Goal,
                        f'Bring {mon.name} to put {data.species[species]["name"]} to sleep', trip)
    slot = snapshot.party.index(mon)
    if slot:
        lead = Lead(slot, (mon.trainer_id, mon.dvs))
        if not policy.allowed(lead, snapshot):
            return None  # A refused reorder is retried later, and the legendary is met meanwhile.
        if policy.menu is None:
            policy.menu = lead
        return Goal('collection_static_lead', f'Lead with {mon.name} to put {data.species[species]["name"]} to sleep',
                    data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y, trip=trip)
    return None


def roamers(policy, snapshot, Goal, returned=frozenset()):
    """Track the roaming beasts missing from the Pokédex, and those of ``returned``, with the cartridge's
    own movement rule.

    Each time the player crosses a map connection, every roamer steps to a random neighbour of its
    route that is not the map the player left before the current one (wRoamMons_LastMap). Walking
    into a neighbour of a roamer's route that is not that excluded map gives the roamer a fair
    chance to step into the same map, and then its grass is searched.
    """
    state, data = policy.collection, policy.data
    owned = snapshot.owned - returned
    if policy.decisions < state.get('roam_after', 0):
        return None
    state.pop('roam_destination', None)
    wanted = [row for row in snapshot.roamers
              if row['species'] and row['species'] not in owned and row['map'] in data.maps]
    if not wanted:
        # The search's clock runs only while a beast roams, so one that comes back gets its whole window.
        state.pop('roam_lead', None)
        state.pop('roam_started', None)
        return None
    started = state.setdefault('roam_started', policy.decisions)
    if policy.decisions - started > 12000:
        state['roam_after'] = policy.decisions + 18000
        state.pop('roam_started', None)
        state.pop('roam_lead', None)
        return None
    # The search owns the lead (Goal.lead), and so do its setups, which carry it.
    def search():
        return own(roam_search(policy, snapshot, wanted, Goal), 'roam')
    return prepare_lead(policy, snapshot, wanted, Goal, search) or search()


def roam_search(policy, snapshot, wanted, Goal):
    """The search for the ``wanted`` roaming beasts: their grass when one shares the player's map, else the
    nearest neighbour of a roaming route they may step into next."""
    from .collection import encounter_points
    from pokecore.gen2.ram import Memory
    data = policy.data
    for roamer in wanted:
        mid, species = roamer['map'], roamer['species']
        if mid != snapshot.map:
            continue
        points = sorted(encounter_points(policy, snapshot, mid, 'grass'),
                        key=lambda p: (abs(p[0] - snapshot.x) + abs(p[1] - snapshot.y),
                                       policy.nav.visits.get((mid, *p[:2]), 0)))
        point = next((p for p in points[:24] if p[:2] != (snapshot.x, snapshot.y)
                      and policy.nav.local(snapshot, [p[:2]], policy.memory, surf=True)), None)
        if point is not None:
            return Goal('collection_roam_hunt', f'Track {data.species[species]["name"]} through Johto',
                        data.maps[mid]['constant'], *point[:2], species=species)
    excluded = {snapshot.map}
    if policy.memory is not None and 'wRoamMons_LastMapGroup' in data.symbols:
        mem = Memory(policy.memory, data)
        excluded.add(mem.byte('wRoamMons_LastMapGroup') * 256 + mem.byte('wRoamMons_LastMapNumber'))
    candidates = {mid: roamer['species'] for roamer in wanted
                  for mid in roam_neighbours(data, roamer['map']) if mid not in excluded}
    if not candidates:
        # Every neighbour is excluded right now: any other roaming route still moves the beasts.
        candidates = {data.map_ids[f'ROUTE_{route}']: wanted[0]['species'] for route in ROAM_MAPS
                      if data.map_ids[f'ROUTE_{route}'] not in excluded}
    choices = []
    for mid, species in candidates.items():
        route = policy.nav.walk(snapshot, mid)
        if route is None:
            continue
        width, height = data.maps[mid]['width'], data.maps[mid]['height']
        # The grass nearest the map's edge, where the beasts move on. Only a patch the map regions join is walked.
        points = sorted(encounter_points(policy, snapshot, mid, 'grass'),
                        key=lambda p: min(p[0], width - 1 - p[0], p[1], height - 1 - p[1]))
        point = next((p for p in points[:12] if policy.nav.regions.route(
            snapshot, mid, [p[:2]], cut=bool(snapshot.badges & 2), surf=bool(snapshot.badges & 8)) is not None), None)
        if point is not None:
            choices.append((len(route), mid, species, point))
    if not choices:
        return None
    _, mid, species, (x, y, _) = min(choices, key=lambda row: row[:2])
    return Goal('collection_roam_shift', f'Head where {data.species[species]["name"]} may roam next',
                data.maps[mid]['constant'], x, y, species=species)


def arrive(policy, snapshot):
    if policy.goal.key == 'collection_release_rock':
        task = rock_smash_task(policy, snapshot)
        if task is None or not policy.allowed(task, snapshot):
            stand_down(policy, RELEASE_ROCK_KEY)
            return 'b'
        policy.menu = task
        return 'wait'
    if policy.goal.key == 'collection_stone_show':
        species, flag = policy.collection['stone_show']
        slot = next((i for i, mon in enumerate(snapshot.party) if mon.species == species and not mon.egg), None)
        if slot is None:
            return 'b'
        pressed(policy, policy.goal.key, policy.goal.map_name)
        policy.menu = ShowPartner(slot, flag)
        return 'a'
    if policy.goal.key == 'collection_stone_pc':
        species, _ = policy.collection['stone_show']
        if len(snapshot.party) < 6:
            mon = next((mon for mon in snapshot.stored if mon.species == species and not mon.egg), None)
            if mon:
                task = ChangeBox(mon.box) if mon.box != snapshot.active_box else Storage('WITHDRAW', mon.position, len(snapshot.party))
                if not policy.allowed(task, snapshot):
                    # A nickname in that box can stop the PC list, or the game refused the task, so
                    # Bill's grandfather waits.
                    stand_down(policy, gift_key('collection_stone_show', 'BILLS_HOUSE'))
                    return 'b'
                claim(policy.collection, STONE_SHOW_CLAIM, mon)
                policy.menu = task
            return 'a'
    elif policy.goal.key != 'collection_gift_room':
        return None
    if snapshot.box_counts[snapshot.active_box] >= 20:
        box = next((index for index, count in enumerate(snapshot.box_counts) if count < 20), None)
        if box is None:
            # No box has room, so there is nothing to deposit into. The gift rungs wait for a release.
            return 'b'
        task = ChangeBox(box)
    else:
        if len(snapshot.party) < 2:
            return 'b'
        from .breeding import put_away_rank
        party, owned = snapshot.party, fetched(snapshot)
        slot = min(range(1, len(party)), key=lambda i: (
            put_away_rank(policy, snapshot, party, party[i], owned), party[i].egg,
            party[i].held_item == policy.data.items['EXP_SHARE'], party[i].level))
        task = Storage('DEPOSIT', slot, len(snapshot.party))
    if not policy.allowed(task, snapshot):
        return 'b'  # The game refused this task recently, so the visit waits to try it again.
    policy.menu = task
    return 'a'


def stones(policy, snapshot, Goal):
    if not snapshot.event('EVENT_TOHJO_FALLS_MOON_STONE') and answering(policy, 'collection_stone', 'TOHJO_FALLS'):
        goal = item_gift(policy, snapshot, 'collection_stone', policy.data.items['MOON_STONE'],
                         'Collect the Moon Stone in Tohjo Falls', 'TOHJO_FALLS', 'TohjoFallsMoonStone')
        if goal:
            return goal
    goal = stone_show(policy, snapshot, Goal) if answering(policy, 'collection_stone_show', 'BILLS_HOUSE') else None
    if goal is None:
        # No show is under way, so a copy withdrawn for one may go back.
        unclaim(policy.collection, STONE_SHOW_CLAIM)
    return goal


def stone_show(policy, snapshot, Goal):
    """The next step of showing Bill's grandfather the Pokémon for a stone, or None when every stone is got
    or the next one asks for a species not held."""
    requirements = [(108, 'EVERSTONE'), (43, 'LEAF_STONE'), (120, 'WATER_STONE'),
                    (37 if policy.data.game == 'silver' else 58, 'FIRE_STONE'), (172, 'THUNDERSTONE')]
    for species, item in requirements:
        flag = 'EVENT_GOT_' + item + '_FROM_BILLS_GRANDPA'
        if snapshot.event(flag):
            continue
        mon = next((mon for mon in snapshot.party + snapshot.stored if mon.species == species and not mon.egg), None)
        if mon is None:
            return None
        if policy.collection.get('stone_show') != [species, flag]:
            unclaim(policy.collection, STONE_SHOW_CLAIM)
        policy.collection['stone_show'] = [species, flag]
        if mon.box is not None:
            goal = policy.storage_goal(snapshot)
            return replace(goal, key='collection_stone_pc', label='Bring a Pokémon to show Bill’s grandfather')
        if (snapshot.map == policy.data.map_ids['BILLS_HOUSE']
                and snapshot.event('EVENT_TEMPORARY_UNTIL_MAP_RELOAD_1')):
            return Goal('stone_visit_again', 'Give Bill’s grandfather time for another visit', 'ROUTE_25', 47, 5)
        return item_gift(policy, snapshot, 'collection_stone_show', policy.data.items[item],
                         'Show a Pokémon to Bill’s grandfather', 'BILLS_HOUSE', 'BillsGrandpa')
    return None


def well_boulder(policy, snapshot, Goal, leaving):
    """The push that opens the way on Slowpoke Well B1F to ``leaving``, the ladder down at (7, 11) or the
    exit at (17, 15), or None when that way is open or the player is not on B1F.

    The boulder goes back to its place on every visit, and the map regions do not know it is there."""
    well = policy.data.map_ids['SLOWPOKE_WELL_B1F']
    if snapshot.map != well:
        return None
    stones = policy.nav.objects.setdefault(well, {})
    stones.update({index: (x, y) for index, x, y in snapshot.objects})
    index = next(i for i, obj in enumerate(policy.data.maps[well]['objects'], 1) if obj['sprite'] == 'SPRITE_BOULDER')
    x, y = stones.get(index, (3, 2))
    out = tuple(leaving) == (17, 15)
    if (x < 6 if out else x > 2) and policy.nav.local(snapshot, [tuple(leaving)], policy.memory, surf=True) is None:
        if out:
            return Goal('push_well_exit', 'Reopen the exit from Slowpoke Well', 'SLOWPOKE_WELL_B1F', x - 1, y, 'right')
        return Goal('push_well_passage', 'Open the lower passage in Slowpoke Well', 'SLOWPOKE_WELL_B1F', x + 1, y, 'left')
    return None


def trade_items(policy, snapshot, Goal):
    leaving = (17, 15) if snapshot.event('EVENT_GOT_KINGS_ROCK_IN_SLOWPOKE_WELL') else (7, 11)
    push = well_boulder(policy, snapshot, Goal, leaving)
    if push is not None:
        return push
    for event, item, area, script, label in [
        ('EVENT_GOT_UP_GRADE', 'UP_GRADE', 'SILPH_CO_1F', 'SilphCoOfficerScript', 'Receive the Up-Grade at Silph Co.'),
        ('EVENT_GOT_KINGS_ROCK_IN_SLOWPOKE_WELL', 'KINGS_ROCK', 'SLOWPOKE_WELL_B2F', 'SlowpokeWellB2FGymGuideScript',
         'Receive the King’s Rock in Slowpoke Well'),
        ('EVENT_MOUNT_MORTAR_2F_INSIDE_DRAGON_SCALE', 'DRAGON_SCALE', 'MOUNT_MORTAR_2F_INSIDE',
         'MountMortar2FInsideDragonScale', 'Collect the Dragon Scale in Mt. Mortar'),
    ]:
        if not snapshot.event(event) and answering(policy, 'collection_trade_item', area):
            goal = item_gift(policy, snapshot, 'collection_trade_item', policy.data.items[item], label, area, script)
            if goal:
                return goal
    return None
