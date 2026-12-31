"""The places Red, Blue and Yellow visit for the sight of them after the Champion (planning/sights.py)."""
from __future__ import annotations

from pokecore.gen1 import TILE_BOX_TL, W_FACING, W_WALK_BIKE_SURF_STATE, sprite_tile

from ..planning import sights
from ..planning.sights import Sight, Stop
from ..ram import W_TILEMAP
from ..strategy_data import ITEMS, MAPS, WORLD, event_set
from .gates import DRINKS
from .menus import MenuDecision, select, tap
from .navigation import DIRS, FACING
from .progression import BAG_SLOTS, YELLOW, Goal, approaches_to, followed
from .team import stays_in_party

# Stops with no person of their own: the PC of any Pokémon Center, and the Pikachu that follows the player.
CENTER, PIKACHU = 'CENTER', 'PIKACHU'
PIKACHU_SPRITE, TILE_BOX_BR = 15, 0x7E
# The boxes a fossil in the museum and the face of Pikachu show in, as (left, top, right, bottom) tiles.
PICTURES = ((6, 4, 14, 13), (6, 5, 12, 11))
WAKE = Stop(PIKACHU)

# "Are you in a hurry?" in Red and Blue, "Do you want me to show you again?" in Yellow.
SHOW_ME = 0 if YELLOW else 1


def _drink(item, name, number, move):
    """The girl on the roof of the Celadon store gives a TM for each kind of drink from the machine beside her."""
    return Sight(item.lower(), 'Bringing a drink to a thirsty girl in Celadon City',
                 f'A thirsty girl in Celadon City gave away TM{number}, {move}, for a {name}',
                 (Stop('CELADON_MART_ROOF', 'VENDING_MACHINE1', DRINKS.index(item), buys=item),
                  Stop('CELADON_MART_ROOF', 'LITTLE_GIRL'), Stop(CENTER, stores=200 + number)),
                 shows='RECEIVED', money=350, room=True, flag=f'EVENT_GOT_TM{number}')


ROWS = (
    Sight('diploma', 'Fetching the diploma for a finished Pokédex', 'Received the diploma for a finished Pokédex!',
          (Stop('CELADON_MANSION_3F', 'GAME_DESIGNER'),), shows='DIPLOMA', owned=150, milestone=True, first=True),
    Sight('oak', 'Showing Professor Oak the finished Pokédex', 'Professor Oak rated the finished Pokédex',
          (Stop('OAKS_LAB', 'OAK1'),), shows='CONGRATULATIONS', owned=150, first=True),
    Sight('hall_of_fame', 'Looking at the winning teams of the Hall of Fame', 'Looked back at the Hall of Fame teams',
          (Stop(CENTER, answer=3),), shows='HALL OF FAME', pages=11),
    Sight('old_man', 'Watching the old man in Viridian City catch a Pokémon',
          'The old man in Viridian City showed how to catch a Pokémon', (Stop('VIRIDIAN_CITY', 'OLD_MAN', SHOW_ME),),
          shows='OLD MAN USED'),
    Sight('mother', 'Visiting mother in Pallet Town', 'Rested at home with mother in Pallet Town',
          (Stop('REDS_HOUSE_1F', 'MOM'),)),
    Sight('museum', 'Visiting the museum in Pewter City', 'Visited the museum in Pewter City',
          (Stop('MUSEUM_2F', 'SPACE_SHUTTLE_SIGN'), Stop('MUSEUM_2F', 'MOON_STONE_SIGN'),
           Stop('MUSEUM_1F', (2, 4, 'up'))), money=50),
    Sight('zoo', 'Visiting the zoo in Fuchsia City', 'Visited the zoo in Fuchsia City',
          (Stop('FUCHSIA_CITY', 'CHANSEY_SIGN'), Stop('FUCHSIA_CITY', 'KANGASKHAN_SIGN'),
           Stop('FUCHSIA_CITY', 'LAPRAS_SIGN')), shows='HT'),
    Sight('psychic', 'Visiting Mr. Psychic in Saffron City', 'Mr. Psychic in Saffron City gave away TM29, Psychic',
          (Stop('MR_PSYCHICS_HOUSE', 'MR_PSYCHIC'),), shows='RECEIVED', room=True, flag='EVENT_GOT_TM29'),
    Sight('softboiled', 'Visiting an old man in Celadon City',
          'An old man in Celadon City gave away TM41, Softboiled', (Stop('CELADON_CITY', 'GRAMPS3'),), shows='RECEIVED',
          room=True, flag='EVENT_GOT_TM41'),
    Sight('swift', 'Visiting the girl in the gate on Route 12', 'A girl on Route 12 gave away TM39, Swift',
          (Stop('ROUTE_12_GATE_2F', 'BRUNETTE_GIRL'),), shows='RECEIVED', room=True, flag='EVENT_GOT_TM39'),
    Sight('counter', 'Visiting the game shop in Celadon City', 'A clerk in Celadon City gave away TM18, Counter',
          (Stop('CELADON_MART_3F', (16, 3, 'down')),), shows='RECEIVED', room=True, flag='EVENT_GOT_TM18'),
    Sight('itemfinder', "Visiting Professor Oak's aide on Route 11",
          "Professor Oak's aide on Route 11 gave away the Itemfinder", (Stop('ROUTE_11_GATE_2F', 'AIDE'),),
          shows='THERE ARE ITEMS ON', owned=30, room=True, flag='EVENT_GOT_ITEMFINDER'),
    _drink('FRESH_WATER', 'Fresh Water', 13, 'Ice Beam'),
    _drink('SODA_POP', 'Soda Pop', 48, 'Rock Slide'),
    _drink('LEMONADE', 'Lemonade', 49, 'Tri Attack'),
    Sight('slots', 'Playing the slot machines in Celadon City', 'Won a spin at the slot machines in Celadon City',
          (Stop('GAME_CORNER', (5, 8, 'up')), Stop('GAME_CORNER', (14, 15, 'left')), Stop('GAME_CORNER', (14, 14, 'left'))),
          lost='Lost every spin at the slot machines in Celadon City'),
)
if YELLOW:
    ROWS += (
        Sight('pikachu', 'Talking to Pikachu', 'Spent a moment with Pikachu', (WAKE,)),
        Sight('fan_club', 'Visiting the Pokémon Fan Club in Vermilion City',
              'Took Pikachu to the Pokémon Fan Club in Vermilion City',
              (Stop('POKEMON_FAN_CLUB', 'CLEFAIRY_FAN'), WAKE)),
        Sight('jigglypuff', "Listening to Jigglypuff's song in Pewter City",
              "Jigglypuff's song in Pewter City sent Pikachu to sleep",
              (Stop('PEWTER_POKECENTER', 'JIGGLYPUFF'), WAKE), shows='JIGGLYPUFF'),
    )
BY_KEY = {row.key: row for row in ROWS}


def ready(s, row):
    """Whether the game gives what ``row`` needs. A place with no way to it is left out by the search for one, and a
    paid entry of the Safari Zone is played to its end first."""
    return (len(s.owned) >= row.owned and s.money >= row.money and not (row.room and len(s.items) >= BAG_SLOTS)
            and not event_set(s.event_flags, 'EVENT_IN_SAFARI_ZONE')
            and not (row.flag and event_set(s.event_flags, row.flag))
            and (WAKE not in row.stops or any(mon.hp and stays_in_party(s, mon) for mon in s.party))
            and (not row.lost or playable(s)))


def playable(s):
    """Whether the slot machines can be played with the coins held or with money nothing else waits for. While Porygon
    is missing the coins are saved for it."""
    from .ledger import funds_needed
    return (137 in s.owned and ITEMS['COIN_CASE'] in dict(s.items)
            and (s.coins >= sights.COINS or s.money >= max(sights.RICH, sights.COINS_PRICE + funds_needed(s))))


def stop_of(s, row, run):
    """The stop ``run`` is at. A machine is passed by while the bag holds what it sells."""
    stop = sights.stop_of(row, run, s.coins)
    if stop.buys and not run.get('opened') and dict(s.items).get(ITEMS[stop.buys]):
        run['stop'] += 1
        return row.stops[run['stop']]
    return stop


def carries(run):
    """Whether the visit ``run`` is on its way with a gift for the PC, which no shop trip may sell and nobody learns."""
    return bool(run and run['method'] == 'sight' and run['stop'] and BY_KEY[run['sight']].stops[-1].stores)


def goal(s, row, stop, centers):
    """The goal at ``stop``."""
    where = {'key': 'collect_sight', 'title': row.title, 'reason': 'Take a break between two jobs'}
    if stop.map == PIKACHU:
        return Goal(targets=((s.map, s.x, s.y),), **where)
    where['interact'] = True
    if row.lost and stop == row.stops[0]:
        # The goal that buys the coins for a prize.
        where['key'] = 'collect_coins'
    if stop.map == CENTER:
        return Goal(targets=centers, facing='up', **where)
    m = MAPS[stop.map]
    if isinstance(stop.who, tuple):
        approaches = ((m, *stop.who),)
    else:
        signs = ([x, y, None, 'STAY', name] for x, y, name in WORLD[m]['backgrounds'])
        found = next(obj for obj in (*WORLD[m]['objects'], *signs) if obj[4].endswith(f'_{stop.who}'))
        approaches = approaches_to(m, found, found[:2])
    return Goal(targets=tuple(spot[:3] for spot in approaches), facing=approaches[0][3], approaches=approaches, **where)


def act(policy, s, scr, kind, mem):
    """The actions of the visit under way at its stop, or None on the way there."""
    run = policy.collection.project
    row = BY_KEY[run['sight']]
    stop = row.stops[run['stop']]
    text = scr.text.upper()
    if kind == 'overworld' and not s.in_battle and not unmarked(row, text, mem):
        text = None
    if run.get('opened') or text is not None and at_stop(policy, s):
        run['opened'], policy.progress_frame = True, s.frame
        if stop.stores and kind == 'pc_root' and dict(s.items).get(stop.stores) and not run.get('stored'):
            run['stored'] = True
            return policy._menu_decision(MenuDecision(tap('b'), 'Store the TM', request=('deposit_item', stop.stores)), s)
        return look(policy, row, stop, text, scr, kind, s.coins, dict(s.items))
    return beside_pikachu(policy, s, mem) if text is None and stop.map == PIKACHU else None


def at_stop(policy, s):
    """Whether what opened is the scene of the stop, and not a wild battle or a person on the way."""
    return not s.in_battle and (s.map, s.x, s.y) in followed(policy.goal, policy.nav).targets


def look(policy, row, stop, text, scr, kind, coins=0, items=()):
    """The press the scene of ``stop`` waits for."""
    policy.reason = 'Take a moment to look around'
    press = sights.follow(row, policy.collection.project, policy.clock, text, coins)
    if press in ('picture', 'lost'):
        policy.collection.activity_events.append(sights.entry(row, policy.collection.sights, press == 'lost'))
    if press in ('picture', 'lost', 'wait'):
        return tap(None, 0, 12)
    if stop.stores and kind == 'pc_root':
        return tap('b', 6, 24)
    if press == 'answer' and kind in ('yes_no', 'pc_root', 'vending'):
        return select(scr, stop.answer)
    if press == 'answer' and kind == 'list' and row.stops[0].buys:
        # The girl lists the drinks in the bag, in the order of the machine. Its own may be used up on the way to her.
        held = [drink for drink in DRINKS if items.get(ITEMS[drink])]
        return select(scr, held.index(row.stops[0].buys), scroll=True) if row.stops[0].buys in held else tap('b', 6, 24)
    # B is NO, and the cursor of a slot machine starts on YES.
    return tap('b' if press in ('b', 'no') else 'a', 6, 24)


def unmarked(row, text, mem):
    """Whether something shows with no text box that marks it: the Hall of Fame, or the box with a fossil or the face
    of Pikachu, known by its corners."""
    corners = [(mem[W_TILEMAP + top * 20 + left], mem[W_TILEMAP + bottom * 20 + right])
               for left, top, right, bottom in PICTURES]
    return bool(row.shows) and row.shows in text or (TILE_BOX_TL, TILE_BOX_BR) in corners


def beside_pikachu(policy, s, mem):
    """Get off the Bicycle, which hides Pikachu, walk up to it, turn and talk."""
    if mem[W_WALK_BIKE_SURF_STATE] == 1:
        return policy._use_item(s, ITEMS['BICYCLE'], purpose='Get off the Bicycle to talk to Pikachu')
    pos, (x, y) = (s.map, s.x, s.y), sprite_tile(mem, PIKACHU_SPRITE)
    beside = {(s.map, x - dx, y - dy): name for name, (dx, dy) in DIRS.items()}
    if pos in beside:
        return tap('a') if mem[W_FACING] == FACING[beside[pos]] else tap(beside[pos], 4, 12)
    direction = policy.nav.route(pos, tuple(beside), s.frame)
    # It stands under the player after a door, until a step.
    return policy._move(s, mem, direction) if direction else policy._wander(s, pos)
