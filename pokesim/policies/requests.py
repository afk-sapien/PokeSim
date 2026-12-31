"""What a request of the queue (planning/queue.py) means in Red, Blue and Yellow.

``offer`` gives the project a request needs now, and ``options`` what a person can ask of a Pokémon.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from pokecore.dvs import dv_probabilities, is_shiny

from ..planning import cost, values
from ..planning.arbiter import Candidate, Tier
from ..planning.conditions import Can, Item, Requirements, feasible
from ..planning.ledger import MONEY, Need
from ..planning.queue import ANY, DVS, EVOLVE, HOUR, HOURS, HUNT, MARATHON, SHINY, STUCK, TRAIN
from ..pokemon import dv_rating
from ..ram import DEX_NAMES
from ..strategy_data import ITEMS, WORLD
from ..trade.preferences import TWIN, answers, assign, base, tagged
from . import collection as c
from . import kinds, marathon
from .progression import GRASS_TILES

# In the key of a request's project, before the request's id.
MARK = ':request:'
# The goal a request asks for already holds.
DONE = object()
PERFECT = 4
RATINGS = 2, 3, PERFECT
# The lowest DVs of each rating.
RATED = {2: (0, 8, 8, 10, 12), 3: (6, 14, 15, 13, 12), PERFECT: (15,) * 5}
# Attack takes 8 of its 16 values and the other three stored DVs take one each.
SHINY_CHANCE = 8 / 65536
CHANCES = {ANY: 1.0, SHINY: SHINY_CHANCE,
           **{f'{DVS}{stars}': dv_probabilities(dvs)['at_least_probability'] for stars, dvs in RATED.items()}}
UNFAIR = dict.fromkeys((SHINY, f'{DVS}{PERFECT}'), 'Fair wild DVs is off, so no wild Pokémon here is shiny or perfect')
# Frames to use a stone from the bag, and to buy one once at the counter.
STONE_FRAMES = 3000
# Frames before a request that waits is weighed again.
LOOK_AGAIN = 3600

# Why a request waits. The pages show each right after "Waiting:".
FULL_PC = 'The PC is full'
NO_WAY = 'No way there from here'
NOT_NOW = 'It cannot start right now'
GONE = 'It is not in the party or the PC'
TWINS = 'Another Pokémon held looks the same to the game'
IN_DAY_CARE = 'It is at the Day Care'


def success(target):
    return f'{DVS}{target["rating"]}' if target['success'] == DVS else target['success']


def matches(target, dvs):
    """Whether a wild copy with ``dvs`` is what the hunt ``target`` asks for."""
    if target['success'] == SHINY:
        return is_shiny({'dvs': tuple(dvs)})
    if target['success'] == DVS:
        return (dv_rating({'dvs': tuple(dvs)})['dv_stars'] or 0) >= target['rating']
    return True


def called(sid):
    return DEX_NAMES.get(c.dex(sid)) or c.name(sid)


def sentence(failure):
    return failure.detail[:1].upper() + failure.detail[1:]


def place_key(source):
    way = source['rod'].lower() if source['method'] == 'fish' else source['method']
    return f'{way}:{source["map"]}'


def place_label(source):
    if source['method'] == 'fish':
        way = source['rod'].replace('_', ' ').title()
    elif source['method'] == 'surf':
        way = 'surfing'
    else:
        tileset = WORLD[source['map']]['tileset']
        way = 'grass' if GRASS_TILES.get(tileset) is not None else 'cave' if tileset == 'CAVERN' else 'inside'
    return f'{c.place(source["map"])}, {way}'


@dataclass(frozen=True)
class Place:
    source: dict
    # Why it cannot be hunted now, and why it never gives a success, by success.
    why: str | None
    blocked: dict
    # Tiles to walk there, and frames from one wild copy of the species to the next, None when not known.
    travel: int | None
    each: float | None
    fair: bool

    @property
    def key(self):
        return place_key(self.source)

    def frames(self, wanted=ANY):
        """The mean frames to the first success, or None when its odds or the way there are not known."""
        if self.each is None or self.travel is None or wanted != ANY and not self.fair:
            return None
        return self.travel * cost.FRAMES_PER_TILE + self.each / CHANCES[wanted] + cost.FRAMES_PER_CATCH

    def to_dict(self):
        return {'key': self.key, 'label': place_label(self.source), 'why': self.why,
                'frames': {wanted: None if wanted in self.blocked else self.frames(wanted) for wanted in CHANCES},
                'blocked': dict(self.blocked)}


def unfair(fair, method):
    """Why ``method`` gives no copy of some successes. A walked battle draws its DVs right after the encounter
    check, which leaves them correlated. Every rod ends in RodResponse, which plays the fishing animation for
    over 100 frames before the battle, and each frame draws new random bytes."""
    return {} if fair or method == 'fish' else UNFAIR


class Places:
    """The places one snapshot offers, with one route search shared by all."""

    def __init__(self, collection, snapshot, nav):
        self.collection, self.snapshot = collection, snapshot
        self.world = c.CollectionWorld(snapshot, nav)
        self.distance = nav.distance_lookup((snapshot.map, snapshot.x, snapshot.y), snapshot.frame)

    def why(self, source, level, travel):
        s, method = self.snapshot, source['method']
        if not self.collection.available(s, source):
            return 'Not open yet'
        wants = (Can('surf'),) if method == 'surf' else (Item(ITEMS[source['rod']]),) if method == 'fish' else ()
        from .ledger import ledger
        books = ledger()
        books.snapshot(s, kinds=(MONEY,))
        found = feasible(Requirements(wants, c.SAFARI_ENTRY if method == 'safari' else Need()), self.world, books,
                         key='collection')
        if not found:
            return sentence(c.needs(found))
        if method == 'grass' and level > max((mon.level for mon in s.party), default=0) + 3:
            return sentence(c.TOO_STRONG)
        return NO_WAY if travel is None else self.no_balls(method)

    def no_balls(self, method):
        from .shopping import BALL_KINDS, HUNT_START_BALLS, unfunded
        if not kinds.rules(method).own_balls:
            return None
        balls = sum(count for item, count in self.snapshot.items if item in BALL_KINDS)
        return 'Needs money for Poké Balls' if balls < HUNT_START_BALLS and unfunded(self.snapshot, balls) else None

    def of(self, number, wanted=ANY):
        """Every place a wild ``number`` is found by a method the bot hunts with, quickest to ``wanted`` first."""
        rows = {}
        for sid, sources in self.collection.sources().items():
            if c.dex(sid) == number:
                for source in sources:
                    if source['method'] in c.REPEATABLE:
                        rows.setdefault(place_key(source), []).append(dict(source, species=sid))
        wild, fair = self.collection.wild, self.collection.fair_dvs()
        found = []
        for sources in rows.values():
            source = min(sources, key=lambda row: row.get('level', 100))
            travel = self.distance([target[:3] for target in c.tiles(source)])
            found.append(Place(source, self.why(source, source.get('level', 100), travel),
                               unfair(fair, source['method']), travel,
                               None if wild is None else c.per_target(source, wild), fair))

        def order(place):
            frames = place.frames(wanted) or place.frames()
            return frames is None, frames or 0, place.key
        return sorted(found, key=order)


def stuck(collection, key):
    """Why the project ``key`` waits after it got stuck, or None."""
    return STUCK if collection.director.waiting(key, collection.clock) else None


def project(request, method, **fields):
    """The project of ``request`` with ``fields``, under a key of its own."""
    # Only the queue ends a request for its time, so a hunt with no limit just needs a long one here.
    found = {'method': method, 'request': request.id, 'limit': (request.hours or HOURS[1]) * HOUR, **fields}
    return {**found, 'key': kinds.rules(method).key(found) + MARK + request.id}


def candidate(collection, wanted, travel):
    """The arbiter's candidate for the request's project ``wanted``. Its lane ranks it, not its value."""
    frames = (c.training_frames(wanted) if wanted['method'] == 'train' else c.kind_frames(wanted, collection.wild))
    return Candidate(wanted['key'], Tier.FILLER, values.SMALL, frames + (travel or 0) * cost.FRAMES_PER_TILE,
                     goal=c.project_kind(wanted))


def offer(collection, snapshot, nav, request):
    """(project, travel in tiles) of ``request`` now, or the reason it waits, or DONE."""
    return OFFERS[request.kind](collection, snapshot, nav, request)


def hunt(collection, s, nav, request):
    target = request.target
    if c.full(c.catch_room(s), lambda: collection.pc_rated(s), target['success'] == SHINY or target['species'] not in s.owned):
        return FULL_PC
    places = Places(collection, s, nav).of(target['species'], success(target))
    if target.get('place'):
        places = [place for place in places if place.key == target['place']]
    never = later = None
    for place in places:
        blocked = place.blocked.get(success(target))
        source = place.source
        aim = {ANY: 'catch', SHINY: 'shiny', DVS: 'better'}[target['success']]
        found = project(request, repeat=True, initial_count=c.held_count(s, source['species']), catch_goal=1,
                        aim=aim, shiny=target['success'] == SHINY, **source)
        why = blocked or place.why or stuck(collection, found['key'])
        if why is None:
            return {**found, 'expected_frames': c.pick_frames(found, place.travel, collection.wild)}, place.travel
        never, later = never or blocked, later or (None if blocked else why)
    return later or never or ('No longer found there' if target.get('place') else 'No longer found in the wild')


def rows(s):
    return [*(dict(asdict(mon), box=None, party_index=i) for i, mon in enumerate(s.party)), *s.storage_entries()]


def find(s, key):
    """(the one held Pokémon ``key`` names, None), or (None, why there is none)."""
    found = [mon for mon in rows(s) if answers(mon, key)]
    if len(found) == 1:
        return found[0], None
    if found:
        return None, TWINS
    inside = getattr(s, 'daycare', None)
    return None, IN_DAY_CARE if inside is not None and answers(asdict(inside), key) else GONE


def named(mon, key):
    """The fields that name ``mon`` in a project (Collection.partner_matches)."""
    return {'trainee_key': base(key), 'trainee_nick': mon.get('nick', ''), 'scoped_partner': True, 'box': mon.get('box'),
            'parent': mon['species'], 'perfect_partner': c.is_perfect(mon), **({'twin': key} if TWIN in key else {})}


def held(s, key):
    """``find``, less a boxed Pokémon that nothing in the party can make room for."""
    mon, why = find(s, key)
    if mon is not None and mon.get('box') is not None and not c.partner_exchange_possible(s):
        return None, 'No one in the party can make room for it'
    return mon, why


def train(collection, s, nav, request):
    key, goal = request.target['key'], request.target['level']
    mon, why = held(s, key)
    if mon is None:
        found, _ = find(s, key)
        return DONE if found and found['level'] >= goal else why
    level = mon['level']
    if level >= goal:
        return DONE
    family = c.training_family(mon['species'])
    found = project(request, 'train', family=family, initial_level=level,
                    target_level=min(goal, level - level % 10 + 10),
                    mastery_needed=collection.credit_short(family, s), **named(mon, key))
    distance = nav.distance_lookup((s.map, s.x, s.y), s.frame)
    travel = distance(c.CENTERS if mon.get('box') is not None else c.training_targets(collection.version, level))
    return stuck(collection, found['key']) or (NO_WAY if travel is None else (found, travel))


def stone_why(collection, s, stone):
    """Why the stone named ``stone`` cannot be had now, or None."""
    from ..champion_shop import PRICES
    from ..tm_shop import PURCHASE_BAG_LIMIT, RESERVE
    if dict(s.items).get(ITEMS[stone]):
        return None
    name = stone.replace('_', ' ').title()
    if stone == 'MOON_STONE':
        # Only the counter for the Champion sells it, and only on a cartridge whose TMs could be read.
        if not c.champion(s) or not collection.tm_moves:
            return f'No {name} in the bag and no shop sells one yet'
        price, room = PRICES[ITEMS[stone]] + RESERVE, len(s.items) < PURCHASE_BAG_LIMIT
    else:
        price, room = kinds.STONE_PURSE, s.money < kinds.STONE_PURSE or kinds.stone_sold(s)
    if s.money < price:
        return f'Needs ₽{price:,} for a {name}'
    return None if room else f'No room in the bag for a {name}'


def stones(species):
    """The stone evolutions of ``species`` that the game allows."""
    if c.dex(species) in c.REFUSES_EVOLUTION:
        return []
    return [evo for evo in c.EVOS.get(species, ()) if evo['method'] == 'item']


def counter(stone):
    """Where ``stone`` is sold, as a map square."""
    from ..tm_shop import COUNTER
    return COUNTER if stone == 'MOON_STONE' else (c.MAPS['CELADON_MART_4F'], 5, 5)


def evolve(collection, s, nav, request):
    key, into = request.target['key'], request.target['into']
    found, _ = find(s, key)
    if found and c.dex(found['species']) == into:
        return DONE
    mon, why = held(s, key)
    if mon is None:
        return why
    evo = next((row for row in stones(mon['species']) if c.dex(row['species']) == into), None)
    if evo is None:
        return f'It cannot evolve into {DEX_NAMES.get(into, into)}'
    wanted = project(request, 'evolve', species=evo['species'], evolution=evo, family=[mon['species'], evo['species']],
                     upgrade_evolution=True, **named(mon, key))
    why = stone_why(collection, s, evo['requirement']) or stuck(collection, wanted['key'])
    if why:
        return why
    distance = nav.distance_lookup((s.map, s.x, s.y), s.frame)
    need = [] if dict(s.items).get(ITEMS[evo['requirement']]) else [(counter(evo['requirement']),)]
    need += [c.CENTERS] if mon.get('box') is not None else []
    walks = [distance(targets) for targets in need]
    return NO_WAY if None in walks else (wanted, sum(walks))


def race(collection, s, nav, request):
    why = marathon.closed(s, nav)
    if why:
        return why
    found = project(request, **marathon.candidate())
    travel = nav.distance_lookup((s.map, s.x, s.y), s.frame)((marathon.target(found),))
    return stuck(collection, found['key']) or (NO_WAY if travel is None else (found, travel))


OFFERS = {HUNT: hunt, TRAIN: train, EVOLVE: evolve, MARATHON: race}


def keeps_form(asked, mon):
    """Whether the queue ``asked`` trains ``mon`` with Don't evolve."""
    return any(request.kind == TRAIN and not request.target['evolve'] and answers(mon, request.target['key'])
               for request in asked or ())


def copies(s, species, dvs):
    """The held Pokémon of ``species`` with ``dvs``, or None while the PC cannot be read in full."""
    found = rows(s)
    if any(mon.get('dvs') is None for mon in found):
        return None
    return [mon for mon in found if mon['species'] == species and tuple(mon['dvs']) == tuple(dvs)]


def trade_key(s, mon):
    """The trade key of the held ``mon`` without its stamp."""
    listed = rows(s)
    assign(listed)
    place = mon.get('party_index'), mon.get('box'), mon.get('position')
    return next(tagged(row['trade_key']) for row in listed
                if (row.get('party_index'), row.get('box'), row.get('position')) == place)


def options(collection, snapshot, nav, kind, target):
    """``StrategicPolicy.request_options``."""
    return OPTIONS[kind](collection, snapshot, nav, target)


def hunt_options(collection, s, nav, target):
    places = Places(collection, s, nav).of(target['species'])

    def never(wanted):
        whys = [place.blocked.get(wanted) for place in places]
        return whys[0] if whys and all(whys) else None
    return {'offered': bool(places), 'why': None if places else 'Not met in the wild by a method the bot hunts with',
            'name': DEX_NAMES.get(target['species'], ''), 'places': [place.to_dict() for place in places],
            'success': {wanted: never(wanted) for wanted in CHANCES if wanted != ANY}}


def told_apart(s, target, empty):
    """(the held Pokémon, None), or (None, the whole answer when none or several answer to the key)."""
    mon, why = find(s, tagged(target['key']))
    if mon is not None:
        return mon, None
    first = next((row for row in rows(s) if answers(row, tagged(target['key']))), None)
    return None, {'offered': first is not None, 'why': why, 'name': called(first['species']) if first else '', **empty}


def train_options(collection, s, nav, target):
    mon, none = told_apart(s, target, {'level': 0, 'levels': [], 'evolves': False, 'frames': {}})
    if none:
        return none
    level, sid = mon['level'], mon['species']
    levels = list(range(level - level % 10 + 10, 101, 10))
    return {'offered': bool(levels), 'why': None if levels else 'Already at level 100', 'name': called(sid),
            'level': level, 'levels': levels,
            'evolves': c.dex(sid) not in c.REFUSES_EVOLUTION and any(evo['method'] == 'level' for evo in c.EVOS.get(sid, ())),
            'frames': {str(goal): c.training_frames({'parent': sid, 'initial_level': level, 'target_level': goal})
                       for goal in levels}}


def evolve_options(collection, s, nav, target):
    mon, none = told_apart(s, target, {'trade': [], 'choices': []})
    if none:
        return none
    sid, distance = mon['species'], nav.distance_lookup((s.map, s.x, s.y), s.frame)
    choices = []
    for evo in stones(sid):
        stone, why = evo['requirement'], stone_why(collection, s, evo['requirement'])
        walk = 0 if dict(s.items).get(ITEMS[stone]) else distance((counter(stone),))
        why = why or (NO_WAY if walk is None else None)
        choices.append({'into': c.dex(evo['species']), 'name': called(evo['species']), 'item': ITEMS[stone],
                        'item_name': stone.replace('_', ' ').title(), 'why': why,
                        'frames': None if walk is None else STONE_FRAMES + walk * cost.FRAMES_PER_TILE})
    trade = [called(evo['species']) for evo in c.EVOS.get(sid, ()) if evo['method'] == 'trade']
    refused = c.dex(sid) in c.REFUSES_EVOLUTION
    return {'offered': bool(choices or trade),
            'why': 'Pikachu refuses to evolve in Yellow' if refused else None if choices or trade else 'No stone works on it',
            'name': called(sid), 'trade': trade, 'choices': choices}


OPTIONS = {HUNT: hunt_options, TRAIN: train_options, EVOLVE: evolve_options}


def moon_stone_plan(snapshot, wanted):
    """The purchase (champion_shop.choose) of the Moon Stone the project ``wanted`` of a request needs, or None."""
    from .. import champion_shop
    evo = (wanted or {}).get('evolution') or {}
    if not (wanted or {}).get('request') or evo.get('requirement') != 'MOON_STONE' or not snapshot.party:
        return None
    plan = {'item': ITEMS['MOON_STONE'], 'target': 0, 'signature': champion_shop.signature(snapshot.party[0]),
            'quantity': 1, 'supply': True, 'asked': True}
    return plan if champion_shop.valid_plan(snapshot, plan, ()) else None
