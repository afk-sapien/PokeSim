"""The places Gold, Silver and Crystal visit for the sight of them after Red (planning/sights.py)."""
from __future__ import annotations

from dataclasses import replace
import math

from pokecore.gen2.state import clock_hour

from ..planning import sights, values
from ..planning.arbiter import Tier
from ..planning.sights import Sight, Stop
from . import buena, gamecorner, kurt
from .explore import roomy
from .item_sources import CALLERS as PEOPLE, can_register
from .menus import Radio, choose, pick_party

KEY = 'collection_sight'
# The PC of the nearest Pokémon Center.
CENTER = 'CENTER'
# How often a person who was gone or walked off is looked for again.
TRIES = 2
# The friendship of the first team member that the woman with the Sandstorm TM asks for.
HAPPY = 150


def _scene(key, title, told, place, who, shows, **needs):
    return Sight(key, title, told, (Stop(place, who),), shows=shows, **needs)


def _gift(key, who, gift, place, person, flag, **needs):
    """Someone who gives ``gift`` away once."""
    return _scene(key, f'Visiting {who}', f'{who[0].upper()}{who[1:]} gave away {gift}', place, person, 'RECEIVED',
                  flag=f'EVENT_{flag}', **needs)


def _sibling(day, where, gift, place, person, flag):
    """One of seven siblings, who each stand at their place on one day of the week."""
    return _gift(f'sibling_{day}', f'one of seven siblings {where}', gift, place, person, flag, room=True,
                 weekdays=frozenset({day}))


# The trainers whose calls tell of a swarm, by the key of the visit that asks for their number.
CALLERS = {f'number_{row.name.lower()}': row for row in PEOPLE if row.swarm}

ROWS = (
    _scene('diploma', 'Fetching the diploma for a finished Pokédex', 'Received the diploma for a finished Pokédex!',
           'CELADON_MANSION_3F', 'GameFreakGameDesignerScript', 'CERTIFIES', owned=249, milestone=True, first=True),
    _scene('oak', 'Showing Professor Oak the finished Pokédex', 'Professor Oak rated the finished Pokédex',
           'OAKS_LAB', 'Oak', 'OWNED', owned=249, first=True),
    _scene('hall_of_fame', 'Looking at the winning teams of the Hall of Fame', 'Looked back at the Hall of Fame teams',
           CENTER, None, 'FAMER', pages=5),
    # Kurt takes no order before his free Lure Ball is fetched.
    _gift('lure_ball', 'the Ball maker in Azalea Town', 'a Lure Ball', 'KURTS_HOUSE', 'Kurt1', 'KURT_GAVE_YOU_LURE_BALL'),
    Sight('level_ball', 'Fetching a Level Ball from Kurt in Azalea Town', 'Kurt in Azalea Town made a Level Ball',
          kurt.STOPS, shows='JUST FINISHED'),
    Sight('apricorn', 'Bringing Kurt in Azalea Town a Red Apricorn', 'Kurt is making a Level Ball', kurt.STOPS,
          shows='TAKE A'),
    *(_scene(key, f'Asking {row.name} for a phone number', f'{row.name} will call about swarms', row.route, row.script,
             'REGISTERED') for key, row in CALLERS.items()),
    _sibling(0, 'on Route 37', 'a Magnet', 'ROUTE_37', 'SunnyScript', 'GOT_MAGNET_FROM_SUNNY'),
    _sibling(1, 'on Route 40', 'a Sharp Beak', 'ROUTE_40', 'MonicaScript', 'GOT_SHARP_BEAK_FROM_MONICA'),
    _sibling(2, 'on Route 29', 'a Pink Bow', 'ROUTE_29', 'TuscanyScript', 'GOT_PINK_BOW_FROM_TUSCANY'),
    _sibling(3, 'at the Lake of Rage', 'a Blackbelt', 'LAKE_OF_RAGE', 'WesleyScript', 'GOT_BLACKBELT_FROM_WESLEY'),
    _sibling(4, 'on Route 36', 'a Hard Stone', 'ROUTE_36', 'ArthurScript', 'GOT_HARD_STONE_FROM_ARTHUR'),
    _sibling(5, 'on Route 32', 'a Poison Barb', 'ROUTE_32', 'FriedaScript', 'GOT_POISON_BARB_FROM_FRIEDA'),
    _sibling(6, 'in Blackthorn City', 'a Spell Tag', 'BLACKTHORN_CITY', 'SantosScript', 'GOT_SPELL_TAG_FROM_SANTOS'),
    _scene('older_barber', 'Getting a haircut in the Goldenrod Underground',
           'The older barber in the Goldenrod Underground gave a haircut', 'GOLDENROD_UNDERGROUND',
           'OlderHaircutBrotherScript', 'ALL DONE', flag='wDailyFlags2.2', money=500, weekdays=frozenset({2, 4, 6})),
    _scene('tea', "Visiting the Gym Leader's sister in Pallet Town at tea time",
           "The Gym Leader's sister in Pallet Town groomed a team member", 'BLUES_HOUSE', 'DaisyScript', 'ALL DONE',
           flag='wDailyFlags2.4', hours=frozenset({15})),
    _scene('lucky_number', 'Checking the lucky number at the Radio Tower', 'Checked the lucky number at the Radio Tower',
           'RADIO_TOWER_1F', 'RadioTower1FLuckyNumberManScript', 'MATCH', room=True, rest=7),
    _scene('trainer_house', 'Visiting the Trainer House in Viridian City',
           'Battled the trainer of the day in the Trainer House', 'TRAINER_HOUSE_B1F', (7, 3), 'OPPONENT TODAY',
           flag='wDailyFlags1.7'),
    # No call reaches the den, so the first text is always the rival's.
    _scene('rival', "Looking in on the rival's training in the Dragon's Den", "Met the rival training in the Dragon's Den",
           'DRAGONS_DEN_B1F', 'DragonsDenB1FRivalScript', '', weekdays=frozenset({2, 4})),
    _scene('happiness', 'Asking in Goldenrod City how happy a team member is',
           'A teacher in Goldenrod City told how happy a team member is', 'GOLDENROD_HAPPINESS_RATER',
           'GoldenrodHappinessRaterTeacherScript', 'LET ME SEE'),
    _gift('coins', 'a lucky gambler in the Celadon Game Corner', '18 coins', 'CELADON_GAME_CORNER',
          'CeladonGameCornerFisherScript', 'GOT_COINS_FROM_GAMBLER_AT_CELADON', hours=frozenset({*range(4), *range(10, 24)})),
    _scene('younger_barber', 'Getting a cheap haircut in the Goldenrod Underground',
           'The younger barber in the Goldenrod Underground gave a haircut', 'GOLDENROD_UNDERGROUND',
           'YoungerHaircutBrotherScript', 'ALL DONE', flag='wDailyFlags2.2', money=300, weekdays=frozenset({0, 3, 5})),
    _gift('dream_eater', 'a sleepy man in Viridian City', 'TM42, Dream Eater', 'VIRIDIAN_CITY',
          'ViridianCityDreamEaterFisher', 'GOT_TM42_DREAM_EATER'),
    _gift('curse', 'a man on a roof in Celadon City at night', 'TM03, Curse', 'CELADON_MANSION_ROOF_HOUSE',
          'CeladonMansionRoofHousePharmacistScript', 'GOT_TM03_CURSE', hours=frozenset({*range(4), *range(18, 24)})),
    _gift('steel_wing', 'a celebrity on Route 28', 'TM47, Steel Wing', 'ROUTE_28_STEEL_WING_HOUSE', 'Celebrity',
          'GOT_TM47_STEEL_WING'),
    _gift('sandstorm', 'a woman on Route 27', 'TM37, Sandstorm', 'ROUTE_27_SANDSTORM_HOUSE', 'SandstormHouseWoman',
          'GOT_TM37_SANDSTORM'),
    _gift('psychic', 'Mr. Psychic in Saffron City', 'TM29, Psychic', 'MR_PSYCHICS_HOUSE', 'MrPsychic',
          'GOT_TM29_PSYCHIC'),
    _gift('sunny_day', 'a trainer in the Radio Tower', 'TM11, Sunny Day', 'RADIO_TOWER_3F',
          'RadioTower3FCooltrainerFScript', 'GOT_SUNNY_DAY_FROM_RADIO_TOWER'),
    _gift('sweet_scent', 'a teacher at the gate of Ilex Forest', 'TM12, Sweet Scent', 'ROUTE_34_ILEX_FOREST_GATE',
          'Route34IlexForestGateTeacherScript', 'GOT_TM12_SWEET_SCENT'),
    _gift('hidden_power', 'a man at the Lake of Rage', 'TM10, Hidden Power', 'LAKE_OF_RAGE_HIDDEN_POWER_HOUSE',
          'HiddenPowerGuy', 'GOT_TM10_HIDDEN_POWER'),
    _gift('sludge_bomb', 'a guard on Route 43', 'TM36, Sludge Bomb', 'ROUTE_43_GATE',
          'OfficerScript_GuardWithSludgeBomb', 'GOT_TM36_SLUDGE_BOMB'),
    _gift('roar', 'a man on Route 32', 'TM05, Roar', 'ROUTE_32', 'Route32RoarTMGuyScript', 'GOT_TM05_ROAR'),
    _gift('itemfinder', 'a man in Ecruteak City', 'the Itemfinder', 'ECRUTEAK_ITEMFINDER_HOUSE', 'EcruteakItemfinderGuy',
          'GOT_ITEMFINDER'),
    _gift('rare_candy', 'the chairman of the Pokémon Fan Club', 'a Rare Candy', 'POKEMON_FAN_CLUB',
          'PokemonFanClubChairmanScript', 'LISTENED_TO_FAN_CLUB_PRESIDENT', room=True),
    _gift('nugget', 'a man on Route 2', 'a Nugget', 'ROUTE_2_NUGGET_HOUSE', 'Route2NuggetHouseFisherScript',
          'GOT_NUGGET_FROM_GUY', room=True),
    _gift('hp_up', 'a man in Vermilion City', 'an HP Up', 'VERMILION_CITY', 'VermilionGymBadgeGuy',
          'GOT_HP_UP_FROM_VERMILION_GUY', room=True),
    _gift('cleanse_tag', 'an old woman on Route 5', 'a Cleanse Tag', 'ROUTE_5_CLEANSE_TAG_HOUSE',
          'Route5CleanseTagHouseGrannyScript', 'GOT_CLEANSE_TAG', room=True),
    _gift('pink_bow', 'a radio host in Goldenrod City', 'a Pink Bow', 'RADIO_TOWER_4F', 'RadioTower4FDJMaryScript',
          'GOT_PINK_BOW_FROM_MARY', room=True),
    _gift('charcoal', 'the charcoal maker in Azalea Town', 'Charcoal', 'CHARCOAL_KILN', 'CharcoalKilnApprentice',
          'GOT_CHARCOAL_IN_CHARCOAL_KILN', room=True),
    _gift('quick_claw', 'a teacher in the National Park', 'a Quick Claw', 'NATIONAL_PARK', 'NationalParkTeacher1Script',
          'GOT_QUICK_CLAW', room=True),
    _gift('miracle_seed', 'a trainer on Route 32', 'a Miracle Seed', 'ROUTE_32', 'Route32CooltrainerMScript',
          'GOT_MIRACLE_SEED_IN_ROUTE_32', room=True),
    _gift('blackglasses', 'a man in the Dark Cave', 'Blackglasses', 'DARK_CAVE_BLACKTHORN_ENTRANCE',
          'DarkCaveBlackthornEntrancePharmacistScript', 'GOT_BLACKGLASSES_IN_DARK_CAVE', room=True),
    _gift('mystic_water', 'a man in Cherrygrove City', 'Mystic Water', 'CHERRYGROVE_CITY', 'MysticWaterGuy',
          'GOT_MYSTIC_WATER_IN_CHERRYGROVE', room=True),
    _gift('berry', 'a man on Route 30', 'a Berry', 'ROUTE_30_BERRY_HOUSE', 'Route30BerryHousePokefanMScript',
          'GOT_BERRY_FROM_ROUTE_30_HOUSE', room=True),
    Sight('slots', 'Playing the slot machines in Goldenrod City', 'Won a spin at the slot machines in Goldenrod City',
          (Stop('GOLDENROD_GAME_CORNER', 'GoldenrodGameCornerCoinVendorScript'),
           Stop('GOLDENROD_GAME_CORNER', (11, 8, 'right')), Stop('GOLDENROD_GAME_CORNER', (11, 9, 'right'))),
          lost='Lost every spin at the slot machines in Goldenrod City'),
    # Half a day of rest, so the next evening is never missed by minutes.
    Sight(buena.WORD, 'Telling Buena the password of her radio show', 'Told Buena the password on the radio show',
          (buena.BUENA,), shows='YIPPEE', flag='wSwarmFlags.0', rest=.5),
    Sight(buena.PRIZE, 'Fetching a prize from Buena at the Radio Tower', 'Got a Rare Candy from Buena',
          (buena.COUNTER,), shows='HERE YOU GO', rest=.5),
)
BY_KEY = {row.key: row for row in ROWS}
# The visits to Kurt, whose stops depend on what he has done.
KURT = ('level_ball', 'apricorn')


def flagged(snapshot, mem, row):
    """Whether the flag of ``row`` is set, an event or a bit the cartridge clears each day, as in wDailyFlags1.7."""
    name, _, bit = (row.flag or '').partition('.')
    return bool(name) and bool(mem.byte(name) >> int(bit) & 1 if bit else snapshot.event(name))


def ready(snapshot, mem, row):
    """Whether the game gives what ``row`` needs now, but for the way there."""
    from .collection import weekday
    if row.key in sights.OWN and not buena.waits(row.key, mem, starts=True):
        return False
    first = next((mon for mon in snapshot.party if not mon.egg), None)
    return (first is not None and len(snapshot.owned) >= row.owned and snapshot.money >= row.money
            and (not row.room or roomy(snapshot)) and (not row.weekdays or weekday(mem) in row.weekdays)
            and (not row.hours or clock_hour(mem.memory, mem.data.game) in row.hours) and not flagged(snapshot, mem, row)
            and (row.key != 'sandstorm' or first.friendship >= HAPPY)
            and (row.key not in CALLERS or can_register(CALLERS[row.key], snapshot, mem))
            and (row.key not in KURT or (row.key == 'level_ball') == snapshot.event(kurt.ORDERED)
                 and kurt.stop(mem.data, snapshot, mem) is not None))


def _playable(policy, snapshot):
    """Whether the slot machines can be played with the coins held or with money that no job and no kit for Red waits
    for. While a prize partner is missing the coins are saved for it."""
    from .collection import money_short
    from .red import affordable
    if gamecorner.missing(policy.data, snapshot) or policy.data.items['COIN_CASE'] not in dict(snapshot.items):
        return False
    if snapshot.coins >= sights.COINS or snapshot.money < sights.RICH:
        return snapshot.coins >= sights.COINS
    left = replace(snapshot, money=snapshot.money - sights.COINS_PRICE)
    return not money_short(policy, left)[0] and affordable(policy, left)


def offer(rungs, mem, Goal, rested=True):
    """Offer the visit under way, or the next one when nothing else waits, since it is only for the fun of it. No page
    lists one. Without ``rested`` a place comes before its rest is over."""
    from .collection import ERRAND_FRAMES
    policy, snapshot = rungs.policy, rungs.snapshot
    rows = sights.due(ROWS, _kept(policy), policy.clock if rested else math.inf)
    if policy.collection.get('sight'):
        rows = None
    elif rungs.active() or _busy(policy, snapshot) or not rows:
        return
    if not rungs.survey:
        rungs.offer('sight', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES,
                    lambda: _start(policy, snapshot, mem, Goal, rows) if rows else _go_on(policy, snapshot, mem, Goal))


def go_on(rungs, mem, Goal):
    """Offer the visit under way alone when other short work was looked for within the last minute. True when it did."""
    from .turns import LOOK
    looked = rungs.policy.turns.looked
    if (not rungs.policy.collection.get('sight') or rungs.survey or rungs.request is not None or rungs.active()
            or looked is None or not 0 <= rungs.policy.clock - looked < LOOK):
        return False
    offer(rungs, mem, Goal)
    return True


def alone(rungs):
    """Whether a visit is all that is on offer, so other short work is looked for once a minute as in a turn."""
    return not rungs.stopped and all(row.source == 'sight' for row in rungs.offers)


def _kept(policy):
    return policy.collection.get('sights') or {}


def _go_on(policy, snapshot, mem, Goal):
    """The walk to the place under way, or None once the visit is over."""
    state, run = policy.collection, policy.collection['sight']
    row = BY_KEY.get(run['sight'])
    if (run['sight'] in KURT and kurt.stop(policy.data, snapshot, mem) is None
            or run['sight'] in sights.OWN and not buena.waits(run['sight'], mem)):
        run['stop'] = len(row.stops)
    over = row is None or sights.finished(row, run, policy.clock, flagged(snapshot, mem, row))
    if not over and (not row.lost or run['stop'] or _playable(policy, snapshot)):
        return _goal(policy, snapshot, mem, row, run, Goal)
    if row is not None and over is True:
        state['sights'] = sights.note(state['sights'], row, policy.clock, counted=True)
    state['sight'] = None
    # The counter for her prizes stands beside Buena.
    return _start(policy, snapshot, mem, Goal, [BY_KEY[buena.PRIZE]]) if over is True and run['sight'] == buena.WORD else None


def _busy(policy, snapshot):
    """Whether what runs now leaves no time for a visit."""
    from .marathon import race
    state = policy.collection
    return ('red' not in policy.completed or policy.in_league(snapshot) or race(policy) is not None
            or bool(state.get('contest') or state.get('tower')))


def _start(policy, snapshot, mem, Goal, rows):
    """The walk to the first place of ``rows`` that is open and has a way there, or None."""
    state, kept = policy.collection, _kept(policy)
    latest = BY_KEY.get(max((key for key in kept if key not in sights.OWN), key=lambda key: kept[key][0], default=None))
    for row in rows:
        # Two people of one place never come in a row.
        if latest is not None and row.stops[0].map == latest.stops[0].map or not ready(snapshot, mem, row):
            continue
        if row.lost and not _playable(policy, snapshot):
            continue
        run = sights.offer(row, policy.clock)
        goal = _goal(policy, snapshot, mem, row, run, Goal)
        way = policy.reachable_path(snapshot, policy.data.map_ids[goal.map_name], (goal.x, goal.y))
        if way is not None and not policy.no_route_waiting(goal):
            state['sight'], state['sights'] = run, sights.note(kept, row, policy.clock)
            return goal
    return None


def _goal(policy, snapshot, mem, row, run, Goal):
    stop = (kurt.stop(policy.data, snapshot, mem) if row.key in KURT
            else sights.stop_of(row, run, getattr(snapshot, 'coins', 0)))
    if row.key == buena.WORD:
        run['radio'] = buena.unheard(snapshot, mem)
    if stop.map == CENTER:
        return replace(policy.storage_goal(snapshot), key=KEY, label=row.title)
    if isinstance(stop.who, tuple):
        return Goal(KEY, row.title, stop.map, *stop.who)
    return policy.person(snapshot, KEY, row.title, stop.map, stop.who)


def arrive(policy, snapshot):
    """Talk to the person the goal stands at, or let the tile start its scene."""
    if policy.goal.key != KEY:
        return None
    run = policy.collection['sight']
    row = BY_KEY[run['sight']]
    if row.lost and not run['stop']:
        policy.menu = gamecorner.Coins(snapshot.coins + 50)
        return 'a'
    if run.get('radio'):
        policy.menu = Radio(knob=buena.STATION, bit=buena.HEARD)
        return 'wait'
    run['opened'] = True
    return 'a' if policy.goal.face else 'wait'


def control(policy, snapshot, mem):
    """The press the scene under way waits for, 'wait', or None on the way there and in a battle."""
    run = policy.collection.get('sight')
    row = BY_KEY.get(run['sight']) if run else None
    if row is None or snapshot.in_battle or policy.menu is not None or policy.clock - run['since'] >= sights.LIMIT:
        return None
    text, box = snapshot.text.upper(), '┌' in snapshot.tiles[12]
    if not run.get('opened'):
        # A tile starts its scene in the step onto it, before the bot arrives.
        stop = row.stops[0]
        if not ((box or snapshot.script_running) and (snapshot.x, snapshot.y) == stop.who
                and snapshot.map == policy.data.map_ids[stop.map]):
            return None
        run['opened'] = True
    policy.mode = row.title
    if button := _choice(snapshot, mem, row, text):
        return button
    if not box and not (row.shows and row.shows in text):
        if snapshot.script_running:
            return 'wait'
        text = None
    return _look(policy, snapshot, row, run, text)


def _choice(snapshot, mem, row, text):
    """The press in a list that is read from memory: the team, or what Buena asks. None elsewhere."""
    if 'CHOOSE A' in text and 'CANCEL' in text:
        return pick_party(mem, next(slot for slot, mon in enumerate(snapshot.party) if not mon.egg))
    return buena.press(row.key, snapshot, mem) if row.key in sights.OWN else None


def _look(policy, snapshot, row, run, text):
    from .collection import plan_events
    press = sights.follow(row, run, policy.clock, text, getattr(snapshot, 'coins', 0))
    if run['stop'] and not row.lost and 'seen' not in run and run.get('tries', 0) < TRIES:
        # Nobody answered, or only the phone did.
        run['stop'], run['tries'] = 0, run.get('tries', 0) + 1
    if press in ('picture', 'lost'):
        # Each prize of Buena is shown, not only the first.
        plan_events(policy).append(sights.entry(row, {} if row.key == buena.PRIZE else _kept(policy), press == 'lost'))
    if press in ('picture', 'lost', 'wait'):
        return 'wait'
    if press == 'a' or row.lost:
        return gamecorner.answer(snapshot.tiles, press)
    if text and 'WHOSE PC' in text and 'seen' not in run:
        # The list is drawn row by row, and B would close it.
        return choose(snapshot.tiles, 'HALL OF FAME') or 'wait'
    # Crystal asks how many of the fruit chosen in Kurt's list, and one is what it offers.
    if text and '▷RED APRICORN' in text:
        return 'a'
    # A on the last page would open the talk again.
    return choose(snapshot.tiles, 'YES', exact=True) or choose(snapshot.tiles, 'RED APRICORN') or 'b'
