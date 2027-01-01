"""Persistent postgame expeditions using version and time specific encounters."""
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from functools import cache, partial
import logging
import operator

from ..planning import values
from ..planning import arbiter, decide, throws
from ..planning.arbiter import Candidate, Tier
from ..planning.cost import FRAMES_PER_BATTLE, FRAMES_PER_TILE, GEN2_PACE
from ..planning.jobs import BREED, CATCH, MARATHON, distinct
from ..planning.ledger import FIELD_MOVES
from ..planning.rotation import TURN
from ..planning.sights import DAY
from ..planning.stance import HUNT
from ..progress_events import READ_FRAMES
from .menus import ChangeBox, FieldMove, Storage, Teach, Use
from .navigation import DIRS
from pokecore.gen2.ram import Memory
from pokecore.identity import family
from ..planning.monitor import SPENT, STOOD_DOWN
from .standdown import (exhausted, forget, forget_hunt, hold_key, hunt_count, hunt_key, rung_key,
                        search_expected, setup_key, spend, stand_down, standing_down, train_key)
from .standdown import monitor as standdown_monitor
from . import bank, kinds, requests
from .facts import facts

log = logging.getLogger(__name__)

NO_SPARE_BALL = decide.Failure(decide.NEEDS, 'needs ' + throws.spare_words(2))
OTHER_TURN = decide.Failure(decide.NOT_NOW, 'other work has its turn')
CATCH_REFUSED = decide.Failure(decide.NOT_NOW, 'the PC would keep almost no copy it catches')
# The monitor table of refused hunts: {hunt key: [stand-down time, release.pc_digest it was refused on]}.
REFUSED_HUNTS = 'refused_hunts'


def weekday(mem):
    """The cartridge clock's day of the week, counted from Sunday."""
    return mem.byte('wCurDay') % 7


def time_of_day(mem):
    return ('morning', 'day', 'night')[min(2, mem.byte('wTimeOfDay'))]


def matching_time(value, current):
    return value in {'any', 'rare trees'} or current in value.split('/')


def clock_wait(policy, snapshot, mem, current_time):
    """What wanted work waits for on the cartridge clock, as in "Lapras waits for Friday", or None. The clock follows
    game time, about 5.2 million frames a day."""
    from .contest import waiting_for_day
    wait = waiting_for_day(policy, snapshot, mem)
    if wait:
        return wait
    if wanted(policy, snapshot, LAPRAS) and weekday(mem) != FRIDAY:
        return 'Lapras waits for Friday'
    # Kept as unique pairs, since walking every table row on each decision is slow.
    pairs = facts(policy).answer('encounter times', (policy.data.encounters,), lambda: frozenset(
        (row['time'], row['species']) for row in policy.data.encounters))
    later = {}
    for when, species in pairs:
        if wanted(policy, snapshot, species) and not matching_time(when, current_time):
            later.setdefault(when, set()).add(species)
    if later:
        time = min(later, key=lambda name: (-len(later[name]), name))
        names = sorted(policy.data.species[species]['name'] for species in later[time])
        who = names[0] + (f' and {len(names) - 1} more' if len(names) > 1 else '')
        return f'{who} {"wait" if len(names) > 1 else "waits"} for {time.replace("/", " or ")}'
    return None


# Half an in-game day, in frames.
CLOCK_FRAMES = 2600000


def waiting(policy, snapshot, mem, current_time):
    """The clock wait as the arbiter's passive candidate, or None. It is worth nothing while a catch has nowhere to
    go, and then it is not named."""
    wait = clock_wait(policy, snapshot, mem, current_time)
    if not wait:
        return None
    from .ledger import catch_room
    value = values.NEW_ENTRY if catch_room(policy, snapshot, 'clock_wait') else 0.0
    return Candidate('clock_wait', Tier.PROGRESS, value, CLOCK_FRAMES, passive=True, goal=wait)


def named_wait(policy, snapshot, mem, current_time):
    return wait_name(waiting(policy, snapshot, mem, current_time))


def wait_name(candidate):
    return candidate.goal if candidate is not None and candidate.value > 0 else None


def named_on_ladder(policy):
    """The clock wait the last collection decision named, or None. A patrol that names none waits for a trade or a
    return that no clock brings."""
    return next((wait_name(offer) for offer in getattr(policy, 'ladder_offers', None) or ()
                 if offer.key == 'clock_wait'), None)


def waiting_label(snapshot, wait):
    doing = 'Walk the eggs to hatching' if any(mon.egg for mon in snapshot.party) else 'Walk the grass'
    if wait:
        return f'{doing} while {wait}'
    return f'{doing} until a trade or a return brings new collection work'


def tree_score(x, y, trainer_id):
    # Facing tile coordinates include the four tile map border in cartridge RAM.
    x, y = x + 4, y + 4
    return ((x * y + x + y) // 5 - trainer_id) % 10


def encounter_points(policy, snapshot, mid, method, *, rare=False):
    """The tiles of ``mid`` where ``method`` meets wild Pokémon, as (x, y, face)."""
    entry = policy.data.maps[mid]
    grid = policy.nav.collision(snapshot, policy.memory) if mid == snapshot.map else policy.nav.regions.live.get(mid, entry['collision'])
    cleared = frozenset(policy.nav.regions.cleared_rocks.get(mid, ()))
    trainer = Memory(policy.memory, policy.data).word('wPlayerID') if method == 'headbutt' else 0
    return list(facts(policy).answer(('encounter points', mid, method, rare), (grid, cleared, trainer),
                                     lambda: _encounter_points(policy, mid, method, rare, grid, cleared, trainer)))


def _encounter_points(policy, mid, method, rare, grid, cleared, trainer):
    entry = policy.data.maps[mid]
    width, height = entry['width'], entry['height']
    points = []
    warps = {(warp['x'], warp['y']) for warp in entry['warps']}
    rocks = {(obj['x'], obj['y']) for index, obj in enumerate(entry['objects'], 1)
             if obj['sprite'] == 'SPRITE_ROCK' and index not in cleared}
    for y in range(height):
        for x in range(width):
            tile = grid[y * width + x]
            if (x, y) in warps:
                continue
            if method in {'grass', 'surf'}:
                good = tile in (0x10, 0x14, 0x18, 0x1C) if method == 'grass' else tile in (0x21, 0x29)
                # The cartridge treats every floor tile of a cave or dungeon as an encounter tile.
                good |= method == 'grass' and entry['environment'] in {'CAVE', 'DUNGEON'} and tile == 0
                if good:
                    points.append((x, y, None))
            elif method.endswith('rod') and policy.nav.passable(tile):
                for face, (dx, dy) in DIRS.items():
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < width and 0 <= ny < height and grid[ny * width + nx] in (0x21, 0x29):
                        points.append((x, y, face))
            elif method in {'headbutt', 'rock smash'} and policy.nav.passable(tile):
                for face, (dx, dy) in DIRS.items():
                    nx, ny = x + dx, y + dy
                    if not (0 <= nx < width and 0 <= ny < height):
                        continue
                    if method == 'rock smash':
                        good = (nx, ny) in rocks
                    else:
                        good = grid[ny * width + nx] in (0x15, 0x1D) and (tree_score(nx, ny, trainer) == 0) == rare
                    if good:
                        points.append((x, y, face))
    return points


UNOWN = 201
# Letters each solved Ruins of Alph puzzle unlocks, in wUnlockedUnowns bit order (pret data/wild/unlocked_unowns.asm).
UNOWN_SETS = (range(1, 12), range(12, 19), range(19, 24), range(24, 27))
LAPRAS, FRIDAY = 131, 5


def unown_letters(policy):
    """The Unown letters the solved puzzles let appear."""
    unlocked = Memory(policy.memory, policy.data).byte('wUnlockedUnowns')
    return {letter for bit, group in enumerate(UNOWN_SETS) if unlocked >> bit & 1 for letter in group}


def unown_missing(policy, snapshot):
    """Unown letters the solved puzzles let appear but the Unown Pokédex still lacks."""
    if getattr(policy, 'memory', None) is None or 'wUnownDex' not in policy.data.symbols:
        return set()
    return unown_letters(policy) - set(Memory(policy.memory, policy.data).read('wUnownDex', 26))


def held_counts(policy, snapshot):
    return facts(policy).answer('held counts', (snapshot.party, snapshot.stored), lambda: Counter(
        mon.species for mon in snapshot.party + snapshot.stored if not mon.egg))


# {species: (item, evolution)} of wild partners whose rare held item evolves them over the cable. A cartridge has one
# fixed King's Rock and Dragon Scale. Magnemite's Metal Coat is left out, as it would have to move to Onix or Scyther.
ITEM_CARRIERS = {61: ('KINGS_ROCK', 186), 79: ('KINGS_ROCK', 199), 117: ('DRAGON_SCALE', 230)}
# The rare held item is the second one in the ROM's base data, 2% of encounters.
CARRIER_ITEM_ODDS = 0.02


def item_hunts(policy, snapshot):
    """Carrier species to catch for their held trade item, as {species: item}.

    A carrier is wanted while its evolution is missing here, or a peer asks for it and no copy is here to send, and
    neither the bag nor a held carrier has the item.
    """
    demand = getattr(policy, 'demand', None) or {}
    party, stored = getattr(snapshot, 'party', ()), getattr(snapshot, 'stored', ())
    items, owned = getattr(snapshot, 'items', ()), getattr(snapshot, 'owned', ())
    inputs = (party, stored, items, owned, tuple(sorted(demand.items())))
    return dict(facts(policy).answer('item hunts', inputs, lambda: _item_hunts(policy, party, stored, items, owned, demand)))


def _item_hunts(policy, party, stored, items, owned, demand):
    mons = [mon for mon in [*party, *stored] if not mon.egg]
    data, bag = getattr(policy, 'data', None), dict(items)
    held = Counter(mon.species for mon in mons)
    carried = {(mon.species, getattr(mon, 'held_item', 0)) for mon in mons}
    result = {}
    for species, (name, target) in ITEM_CARRIERS.items():
        item = getattr(data, 'items', {}).get(name)
        if item is None or bag.get(item) or (species, item) in carried:
            continue
        if target not in owned or demand.get(target) and not held[target]:
            result[species] = item
    return result


HUNT_GOALS = {'collection_hunt', 'collection_fish', 'collection_field'}


def target_expected(policy, snapshot, target, maps=0):
    """Decisions a hunt target is expected to take, from its encounter rate and the maps on the way."""
    odds = CARRIER_ITEM_ODDS if target['species'] in item_hunts(policy, snapshot) else 1.0
    return search_expected(target['chance'], maps, odds)


def catching(snapshot, species):
    return getattr(snapshot, 'in_battle', 0) == 1 and getattr(snapshot, 'enemy_species', None) == species


def travelling(snapshot, row):
    """Whether a wild battle is on away from the map a hunt searches."""
    here = getattr(snapshot, 'map', None)
    return getattr(snapshot, 'in_battle', 0) == 1 and here is not None and here != row.get('map', here)


def observe_search(policy, snapshot):
    """Count each decision the running hunt spends searching, and stand its species down once the budget runs out.

    The battle with the species itself is the catch, not the search, so it costs nothing, and neither does a battle
    on the way to the hunt's map. A carrier's battles count, since most hold no item. A read that spends also charges
    the PlayClock frames since the last read, at most READ_FRAMES (policy.charged, for invariants.spare).
    """
    previous, policy.search_clock = getattr(policy, 'search_clock', None), policy.clock
    frames = 0 if previous is None else max(0, min(READ_FRAMES, policy.clock - previous))
    policy.charged = None
    goal = getattr(policy, 'goal', None)
    if goal is not None and goal.key == 'collection_train' and requests.training(policy) is not None:
        rules, project = kinds.running(policy.collection)
        charge(policy, frames, rules.goal_key(project)[0], FRAMES_PER_BATTLE, project)
        return
    if goal is None or goal.key not in HUNT_GOALS:
        return
    from .ledger import empty_hunt
    if noted_empty(policy, snapshot, goal) and empty_hunt(policy, snapshot, goal):
        # The step stopped the hunt before it searched.
        return
    from .postgame import running_search
    row, activity = running_search(policy)
    if not row:
        return
    if activity is None:
        # The Pokédex hunt's target.
        key = hunt_key(row['species'])
        if row.get('capped'):
            # Stood down only once, since each new stand-down time counts toward goal_flap.
            if not standing_down(policy, key):
                standdown_monitor(policy).stand_down(key, policy.clock, progressed=True)
            return
        if 'expected' not in row:
            row['expected'] = target_expected(policy, snapshot, row)
        if travelling(snapshot, row) or (catching(snapshot, row['species'])
                                         and row['species'] not in item_hunts(policy, snapshot)):
            return
        spend(policy, key, row['expected'], count=hunt_count(row['species'], row))
        charge(policy, frames, key, pace(row), row)
        return
    if not travelling(snapshot, row):
        charge_search(policy, snapshot, frames, row, activity)


def charge_search(policy, snapshot, frames, row, activity):
    """``observe_search`` for a postgame search or a person's hunt on the map of its ``row``."""
    if activity.get('request') is not None:
        charge(policy, frames, hunt_key(activity['species']), pace(row), activity)
    elif activity['kind'] == 'quality' and not catching(snapshot, activity['species']):
        caught = activity.get('caught', 0)
        events = ('catch',) if caught > activity.get('counted', 0) else ()
        activity['counted'] = caught
        expected = activity.get('expected') or search_expected(row.get('chance', 10))
        spend(policy, hunt_key(activity['species']), expected, events, progressed=caught > 0,
              count=hunt_count(activity['species'], row))
        charge(policy, frames, 'quality', pace(row), activity)
    elif activity['kind'] == 'shiny':
        # Any wild battle on its map is progress, so a shiny search stands down only when the map gives none.
        from ..planning.progress import encounters
        met = activity.get('encounters', 0)
        events = encounters(activity.get('counted', 0), met)
        activity['counted'] = met
        spend(policy, f'shiny:{activity["row"]["map"]}', search_expected(100, activity.get('maps', 0)), events,
              progressed=met > 0)
        charge(policy, frames, 'shiny', pace(row), activity)


def charge(policy, frames, key, pace, record):
    """Charge ``frames`` of a search read to the goal ``key``, for invariants.spare. The key must be the one the goal
    watch holds (standdown.goal_key)."""
    if frames:
        policy.charged = (frames, key, pace, record)


def pace(row):
    """The frames a search of ``row`` expects from one wild battle to the next. A shiny session's row has no method."""
    return GEN2_PACE.get(row.get('method'), FRAMES_PER_BATTLE)


PEER_STORE = 'peer_store'
# PC visits a peer-store trip may take before it stands down.
PEER_STORE_OPS = 8


def peer_store_slots(policy, snapshot, *, trainee=True):
    """Party slots holding a Pokémon to box so a peer can be offered it, best choice first.

    Gen II offers only boxed Pokémon. A trained, shiny or perfect partner stays, since it would not be offered.
    With ``trainee`` False the trainee counts as it would once a hunt is picked over its training.
    """
    from ..milestones import is_perfect
    from ..shiny import is_shiny
    from .breeding import hatch_spares
    demand = getattr(policy, 'demand', None) or {}
    if not demand and not any(not mon.egg and mon.species in trade_targets(policy.data) for mon in snapshot.party[1:]):
        return []
    result = []
    for slot in hatch_spares(policy, snapshot, trainee=trainee):
        mon = snapshot.party[slot]
        record = {'dvs': list(mon.dvs)}
        if ((demand.get(mon.species) or mon.species in trade_targets(policy.data)) and not requests.queued(policy, mon)
                and sum(mon.stat_exp) < 20000 and not is_shiny(record) and not is_perfect(record)):
            result.append(slot)
    return result


_TRADE_TARGETS = {}


def trade_targets(data):
    """Species that only evolve over the cable. The cache entry holds the data, so its id is not reused."""
    key = id(data)
    if key not in _TRADE_TARGETS:
        _TRADE_TARGETS[key] = (data, frozenset(int(evo['species']) for row in data.species.values()
                                               for evo in row.get('evolutions', ()) if evo['method'] == 'trade'))
    return _TRADE_TARGETS[key][1]


def peer_store(policy, snapshot, Goal):
    if (standing_down(policy, PEER_STORE) or not any(count < 20 for count in snapshot.box_counts)
            or len(snapshot.party) < 2 or not peer_store_slots(policy, snapshot)):
        policy.collection.pop('peer_store_ops', None)
        return None
    mon = snapshot.party[peer_store_slots(policy, snapshot)[0]]
    goal = policy.storage_goal(snapshot)
    return replace(goal, key='collection_peer_store', label=f'Store {mon.name} where a peer trade can reach it')


def peer_store_arrive(policy, snapshot):
    state = policy.collection
    state['peer_store_ops'] = state.get('peer_store_ops', 0) + 1
    slots = peer_store_slots(policy, snapshot)
    if not slots or len(snapshot.party) < 2 or state['peer_store_ops'] > PEER_STORE_OPS:
        if slots:
            stand_down(policy, PEER_STORE)
        state.pop('peer_store_ops', None)
        return 'b'
    if snapshot.box_counts[snapshot.active_box] >= 20:
        from .release import free_box
        box = free_box(snapshot)
        if box is None:
            stand_down(policy, PEER_STORE)
            return 'b'
        policy.menu = ChangeBox(box)
        return 'a'
    policy.menu = Storage('DEPOSIT', slots[0], len(snapshot.party))
    return 'a'


def wanted(policy, snapshot, species):
    return own_wanted(policy, snapshot, species) or peer_wanted(policy, snapshot, species)


def own_wanted(policy, snapshot, species):
    return (own_rule(policy, snapshot, species)
            or species in policy.collection.get('prerequisites', ()) and not held_counts(policy, snapshot)[species])


def present(snapshot):
    """Counter of each species in the party, the boxes and the Day Care, as an egg too."""
    daycare = (mon for mon in getattr(snapshot, 'daycare', None) or () if mon)
    return Counter(mon.species for mon in (*snapshot.party, *snapshot.stored, *daycare))


def none_held(policy, snapshot):
    """The species of ``lost`` to fetch again. Empty at the PC's last place, which is for a swap."""
    from .release import last_place
    return {} if last_place(policy, snapshot) else lost(policy, snapshot)


def lost(policy, snapshot):
    """{species: whether a later stage of it is held} of the wild ones in the Pokédex a finished game holds no copy of,
    not at the Day Care or as an egg either. Training evolves the only copy, and then any new one will do."""
    from .release import evolutions
    if 'red' not in getattr(policy, 'completed', ()):
        return {}

    def find():
        here, leads = present(snapshot).keys(), evolutions(policy.data)

        def later(species):
            return any(stage in here or later(stage) for stage in leads.get(species, ()))
        return {species: later(species) for species in encounter_species(policy) & set(snapshot.owned) - here}
    return facts(policy).answer('none held', (snapshot.party, snapshot.stored, tuple(getattr(snapshot, 'daycare', None) or ()),
                                              snapshot.owned), find)


def note_filled(policy, snapshot):
    """Between two turns, keep the clock at which a species of ``lost`` came back (filled_lately), and the turn and the
    clock from which an egg waits (egg_waits): the first look, and then the next one back that no egg brought."""
    if 'red' not in getattr(policy, 'completed', ()):
        return
    state, here = policy.collection, held_counts(policy, snapshot).keys()
    empty = set(state.get('empty', ()))
    filled = {species: since for species, since in state.get('filled', {}).items() if filled_lately(policy, int(species))}
    state['filled'] = filled | {str(species): policy.clock for species in empty & here}
    if 'egg_waits' not in state or empty & here - set(state.get('laid', ())) and not egg_waits(policy):
        state['egg_waits'] = [policy.turns.rotation.turns, policy.clock]
    state['empty'] = sorted(empty - here | lost(policy, snapshot).keys())
    state['laid'] = sorted({mon.species for mon in (*snapshot.party, *snapshot.stored) if mon.egg})


def egg_waits(policy):
    """Whether breeding had no turn since the last one back that no egg brought, for a day at most."""
    turn, since = policy.collection.get('egg_waits') or (0, None)
    return since is not None and policy.clock - since < DAY and not policy.turns.rotation.came_after(BREED, turn)


def eggs_turn(policy, snapshot):
    """Whether the next hole belongs to an egg, so a wild one leaves it breeding.EGG_PLACES. The wild ones take each
    place that opens, and with no egg there is no young one to trade. Those places may never come together, so an egg
    waits a day at most."""
    from .breeding import BREED_KEY, EGG_PLACES, next_pair, places
    if not egg_waits(policy) or places(snapshot) > EGG_PLACES or standing_down(policy, BREED_KEY):
        return False
    return places(snapshot) < EGG_PLACES or next_pair(policy, snapshot) is not None


def fetchable(policy, snapshot):
    """The species of none_held a wild one may fill now."""
    return {} if eggs_turn(policy, snapshot) else none_held(policy, snapshot)


def filled_lately(policy, species):
    """Whether the first copy of ``species`` came back in the last two game days. A first plain one is the easiest to
    beat, so a hunt for a better copy or a shiny would go straight for the same species again."""
    since = policy.collection.get('filled', {}).get(str(species))
    return since is not None and policy.clock - since < 2 * DAY


def fetched(policy, snapshot, species):
    """0, or for a ``species`` hunted only because none is held, which waits for every wish, 1, or 2 when a later stage is."""
    later = fetchable(policy, snapshot).get(species)
    return 0 if later is None or wanted(policy, snapshot, species) else 1 + later


def sought(policy, snapshot, species):
    return wanted(policy, snapshot, species) or species in fetchable(policy, snapshot)


def own_rule(policy, snapshot, species):
    """Whether a copy of ``species`` is wanted for a reason its DVs cannot change."""
    return (species not in snapshot.owned or species in getattr(policy, 'partners', ())
            or species == UNOWN and bool(unown_missing(policy, snapshot))
            or species in ITEM_CARRIERS and species in item_hunts(policy, snapshot))


def hunt_refused(policy, snapshot, species, keeps=None):
    """Whether the battle would keep under release.REFUSED_BELOW of the copies of ``species`` a hunt meets. The hunt's
    opening, price, block and drop must all read this. ``keeps`` is a hunt scan's release.hunt_keeps."""
    from .release import REFUSED_BELOW, keeps_share
    return not own_rule(policy, snapshot, species) and not (
        keeps(species, REFUSED_BELOW) if keeps else keeps_share(policy, snapshot, species))


def stand_down_refused(policy, snapshot, species):
    """Stand a refused hunt down and keep the PC it was refused on, both in the monitor tables, which a stall reload
    keeps."""
    from .release import pc_digest
    key = hunt_key(species)
    stand_down(policy, key)
    tracker = standdown_monitor(policy)
    tracker.rows(REFUSED_HUNTS)[key] = [tracker.since(key), pc_digest(policy, snapshot)]


def lift_refusals(policy, snapshot):
    """Forget each refused hunt's stand-down once the PC it was refused on changes and the battle would keep its
    catch. A row whose key stood down again for another reason, or whose wait ran out, is dropped."""
    rows = policy.monitor_tables.get(REFUSED_HUNTS)
    if not rows:
        return
    from .release import pc_digest
    tracker, digest = standdown_monitor(policy), None
    for key, (since, refused_on) in list(rows.items()):
        if tracker.since(key) == since and tracker.standing_down(key, policy.clock):
            digest = digest or pc_digest(policy, snapshot)
            if digest == refused_on:
                continue
            if hunt_refused(policy, snapshot, int(key.partition(':')[2])):
                rows[key] = [since, digest]
                continue
            tracker.clear(key)
        del rows[key]


def peer_wanted(policy, snapshot, species, short=None):
    """Whether a linked adventure misses ``species`` and the PC keeps one more copy of it whatever its rank. ``short``
    gives copies_short's answer, for a caller that asks about many species."""
    if not policy.demand.get(species):
        return False
    return (short() if short else copies_short(policy, snapshot))(species) > 0


def copies_short(policy, snapshot):
    """How many more copies of a species the PC keeps whatever their rank (pcvalue.Rating.short). Kept under its own
    key, since the rating's key reads the store and is slow to build on every ask."""
    from .release import release_rated
    demand = policy.demand
    inputs = (snapshot.party, snapshot.stored, getattr(snapshot, 'owned', ()), tuple(sorted(demand.items())))
    rated = lambda: policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)  # noqa: E731
    return facts(policy).answer('copies short', inputs, lambda: rated().short)


def hunt_wanted(policy, snapshot, only=None):
    """``wanted`` for the Pokédex hunt, as a function of the species, for the species in ``only`` when given. A copy only
    linked adventures ask for is hunted only while the battle would keep even the worst one (release.hunt_keeps), or with
    full boxes each catch releases another kept copy, whose own hunt opens next."""
    from .release import hunt_keeps
    keeps, empty = hunt_keeps(policy, snapshot), fetchable(policy, snapshot)

    @cache
    def short():
        return copies_short(policy, snapshot)

    @cache
    def hunted(species):
        if only is not None and species not in only:
            return False
        return ((species in empty or own_wanted(policy, snapshot, species)) and not hunt_refused(policy, snapshot, species, keeps)
                or peer_wanted(policy, snapshot, species, short) and keeps(species))
    return hunted


def throw_signature(snapshot):
    """What can change a throw's odds."""
    party = sorted((mon.species, tuple(sorted(move for move in mon.moves if move))) for mon in snapshot.party if not mon.egg)
    return repr((party, sorted(item for item, count in snapshot.pockets['balls'] if count)))


def defer(policy, snapshot, species):
    """Leave ``species`` uncaught until the party or the ball pocket changes (planning.throws)."""
    policy.collection.setdefault('deferred', {})[str(species)] = throw_signature(snapshot)


def deferred(policy, snapshot, species):
    return policy.collection.get('deferred', {}).get(str(species)) == throw_signature(snapshot)


def lapras(policy, snapshot, mem, Goal):
    """Meet the Union Cave Lapras, which surfaces on Fridays until the day's battle sets its flag."""
    if (not wanted(policy, snapshot, LAPRAS) or weekday(mem) != FRIDAY
            or mem.byte('wDailyFlags2') & 2 or not snapshot.badges & 8
            or not snapshot.event('EVENT_GOT_HM03_SURF') or not snapshot.can_catch):
        policy.collection.pop('lapras', None)
        return None
    # Give up for the day if the meeting never happens.
    started = policy.collection.setdefault('lapras', policy.decisions)
    if policy.decisions - started > 3000:
        return None
    if not any(57 in mon.moves or 57 in policy.data.species[mon.species]['machines']
               for mon in snapshot.party if not mon.egg):
        return None
    data = policy.data
    mid = data.map_ids['UNION_CAVE_B2F']
    entry = data.maps[mid]
    index, obj = next((i, obj) for i, obj in enumerate(entry['objects'], 1) if obj['script'] == 'UnionCaveLapras')
    # Objects are briefly missing right after a warp, so fall back to the spawn point.
    x, y = next(((x, y) for i, x, y in snapshot.objects if i == index), (obj['x'], obj['y'])) \
        if snapshot.map == mid else (obj['x'], obj['y'])
    grid = policy.nav.collision(snapshot, policy.memory) if snapshot.map == mid else entry['collision']
    choices = []
    for face, (dx, dy) in DIRS.items():
        px, py = x - dx, y - dy
        if not (0 <= px < entry['width'] and 0 <= py < entry['height']):
            continue
        if not policy.nav.passable(grid[py * entry['width'] + px], surf=True):
            continue
        if snapshot.map == mid:
            # Lapras swims around, so only a water tile reachable right now beside it will do.
            path = policy.nav.local(snapshot, [(px, py)], policy.memory, surf=True)
            if path is None:
                continue
            choices.append((len(path), px, py, face))
        else:
            # From afar, head for the side facing the western shore the player surfs out from.
            choices.append((px, px, py, face))
    if not choices:
        return Goal('collection_lapras', 'Find the Friday Lapras in Union Cave', 'UNION_CAVE_B2F', 4, 31,
                    species=LAPRAS)
    _, px, py, face = min(choices)
    return Goal('collection_lapras', 'Catch the Friday Lapras in Union Cave', 'UNION_CAVE_B2F', px, py, face,
                species=LAPRAS)


def prerequisites(policy, snapshot):
    """The breeding and evolution partners that missing entries need and nothing held provides."""
    from .breeding import in_care
    inputs = (snapshot.owned, snapshot.party, snapshot.stored, in_care(snapshot))
    return facts(policy).answer('prerequisites', inputs, lambda: frozenset(_prerequisites(policy.data, snapshot)))


def _prerequisites(data, snapshot):
    mons = snapshot.party + snapshot.stored + tuple(mon for mon in getattr(snapshot, 'daycare', ()) if mon)
    held = {mon.species for mon in mons}
    needed = set()
    for source, row in data.species.items():
        for evolution in row['evolutions']:
            if (evolution['species'] not in snapshot.owned
                    and not any(mon.species == source and (evolution['method'] in {'item', 'trade'} or mon.level < 100)
                                for mon in mons)):
                needed.add(source)
    babies = {172: {25, 26}, 173: {35, 36}, 174: {39, 40}, 236: {106, 107, 237},
              238: {124}, 239: {125}, 240: {126}}
    for baby, parents in babies.items():
        if baby not in snapshot.owned and not parents & held:
            needed.update(parents)
    if 132 not in held:
        # Ditto is the Day Care partner for gifts and statics with no wild source and for genderless families.
        needed.add(132)
    return needed


def league_run(policy, snapshot):
    """A postgame League run as (boss, fighters), as the oracle reads them (planning/league.run)."""
    from ..planning import league
    from ..planning.readiness import Boss
    from .readiness import BOSS_TABLE, league_lineup
    moves = policy.data.moves
    boss = policy.league_boss(snapshot) if hasattr(policy, 'league_boss') else Boss('league', league=True)
    power = lambda move: moves.get(move, {}).get('power')
    attack_pp = lambda move: moves.get(move, {}).get('pp', 0) if power(move) else 0
    return league.run(BOSS_TABLE, boss, snapshot.party, getattr(policy, 'move_power', power), attack_pp,
                      league_lineup(policy.data), getattr(policy, 'collection', {}).get('league_lost'))


def league_verdict(policy, snapshot):
    """None when the team may choose a postgame League run, or the oracle's Train verdict."""
    from ..planning.readiness import judge
    boss, fighters = league_run(policy, snapshot)
    return judge(boss, fighters, getattr(policy, 'losses', None))


def league_key(identity):
    """The stand-down that keeps a trainee out of League runs after a run it was in failed. The monitor keeps it, so
    the reload to the League entry save does not rewind it."""
    return 'league:' + train_key(identity)


def league_trainees(policy, snapshot):
    """The training project's trainee as [(mon, identity)] while it is below the lowest level of the League's lineup,
    else []. A boxed trainee counts too."""
    from .training import find
    project = getattr(policy, 'collection', {}).get('training') or {}
    want = project.get('identity')
    if want is None:
        return []
    low = league_run(policy, snapshot)[0].low or 0
    mon = find(snapshot.party + snapshot.stored, want, project.get('species'))
    return [(mon, want)] if mon is not None and mon.level < low else []


def trainee_out(policy, snapshot):
    return any(standing_down(policy, league_key(want)) for _, want in league_trainees(policy, snapshot))


def league_closed(policy, snapshot):
    """Whether the team is not ready for a League run after the Champion."""
    return league_verdict(policy, snapshot) is not None or trainee_out(policy, snapshot)


def funding_closed(policy, snapshot):
    """Whether a League run for prize money may not start, or go on from outside the League. The work needs the money,
    so the oracle stops one only after a run lost (``league_lost``)."""
    if policy.collection.get('league_lost') is not None and league_closed(policy, snapshot):
        return True
    return trainee_out(policy, snapshot)


def league_restarted(policy, snapshot):
    """Stand down the trainee the run under way took in. ``snapshot`` is the game before the reload. True when one
    stood down."""
    trainees = league_trainees(policy, snapshot)
    for _, want in trainees:
        stand_down(policy, league_key(want))
    return bool(trainees)


def lose_league(policy, snapshot):
    state = policy.collection
    for key in ('funding', 'league_entered'):
        state.pop(key, None)
    state['league_lost'] = league_run(policy, snapshot)[1].depth
    league_restarted(policy, snapshot)


def league_funding(policy, snapshot, Goal):
    """The next step of an Elite Four run for prize money."""
    if not policy.in_league(snapshot):
        if snapshot.event('EVENT_WILLS_ROOM_ENTRANCE_CLOSED'):
            return Goal('funds_arrive', 'Return to the League reception', 'INDIGO_PLATEAU_POKECENTER_1F', 17, 10)
        return policy.person(snapshot, 'funds_will', 'Challenge the League again', 'WILLS_ROOM',
                             'WillScript_Battle')
    for trainer, room in [('WILL', 'WILLS'), ('KOGA', 'KOGAS'), ('BRUNO', 'BRUNOS'), ('KAREN', 'KARENS')]:
        if not snapshot.event(f'EVENT_BEAT_ELITE_4_{trainer}'):
            return policy.person(snapshot, 'funds_' + trainer.lower(), 'Continue the League expedition',
                                 room + '_ROOM', trainer.title() + 'Script_Battle')
    if not snapshot.event('EVENT_BEAT_CHAMPION_LANCE'):
        return policy.person(snapshot, 'funds_lance', 'Challenge Champion Lance again', 'LANCES_ROOM', 'LancesRoomLanceScript')
    return Goal('funds_champion', 'Record another League victory', 'HALL_OF_FAME', 4, 7)


def call_off_league(policy):
    """Treat the postgame League run under way as lost. The entry save was taken before the run went in, so marking it
    entered makes the next step read a blackout."""
    if not league_run_under_way(policy):
        return False
    policy.collection['league_entered'] = True
    return True


def league_run_under_way(policy):
    return policy.collection.get('funding') is not None


# Frames of one map crossed, about thirty steps.
MAP_FRAMES = 30 * FRAMES_PER_TILE
# Frames a rung's work takes once its walk is over. An errand is a talk, a gift, a pickup or a purchase.
ERRAND_FRAMES = 3000
LEGEND_FRAMES = 6000
# A Ruins of Alph puzzle, a Celebi shrine visit, a Day Care pairing or a Game Corner prize.
ACTIVITY_FRAMES = 12000
CONTEST_FRAMES = 30000
# About thirty battles in five rooms.
LEAGUE_FRAMES = 30 * FRAMES_PER_BATTLE
# Seven battles, the trip to Olivine and the team swap.
TOWER_FRAMES = 60000
# A map the route search cannot reach counts as this many maps away.
FAR_MAPS = 50
# Setup steps (Goal.trip) a trip may start before its setups stand down. A healthy trip takes three at most.
SETUP_LIMIT = 6
# Goals that accrue on any walk, which the arbiter never picks. The Day Care counts the steps of any walk, and a phone
# call comes on any with service.
PASSIVE = frozenset(('collection_hatch', 'collection_phone_wait'))
# The short visits, which go before a person's request too. Each is worth its trip whatever it brings.
VISITS = frozenset(('pickups', 'gifts', 'lapras', 'npc_trades', 'returned', 'breed'))
_MISSING = object()


def _slots(policy):
    """The state a rung's build may write."""
    slots = {('collection', key): value for key, value in policy.collection.items()}
    slots.update({('monitor', key): value for key, value in policy.monitor_tables.items()})
    slots['menu'] = getattr(policy, 'menu', None)
    slots['completed'] = getattr(policy, 'completed', None)
    return slots


def _save(policy):
    slots = _slots(policy)
    # A menu task can hold the emulator, so it is kept by reference. A rung replaces it, never edits it.
    menu = slots.pop('menu')
    return {**deepcopy(slots), 'menu': menu}


def _differs(slot, now, before):
    if slot == 'menu':
        return now is not before
    return now != before


class _Entries(dict):
    """The entries a build set, or removed with _MISSING, in a monitor table or the milestones. They land one by one,
    so what another rung wrote there since stays."""


def _entries(now, before):
    return _Entries({key: now.get(key, _MISSING) for key in now.keys() | before.keys()
                     if now.get(key, _MISSING) != before.get(key, _MISSING)})


def _land(table, entries):
    for key, value in entries.items():
        if value is _MISSING:
            table.pop(key, None)
        else:
            table[key] = value


def _set(policy, slot, value):
    """Set ``slot`` to ``value``, the object itself, or remove it for _MISSING."""
    if slot == 'menu':
        policy.menu = None if value is _MISSING else value
    elif isinstance(value, _Entries):
        _land(policy.completed if slot == 'completed' else policy.monitor_tables.setdefault(slot[1], {}), value)
    elif isinstance(slot, tuple):
        table = policy.collection if slot[0] == 'collection' else policy.monitor_tables
        if value is _MISSING:
            table.pop(slot[1], None)
        else:
            table[slot[1]] = value
    elif slot == 'completed' and isinstance(policy.completed, dict) and isinstance(value, dict):
        # The milestones dict is shared with the emulator, so it keeps its identity.
        policy.completed.clear()
        policy.completed.update(value)
    elif hasattr(policy, slot):
        setattr(policy, slot, value)


def _restore(policy, saved):
    now = _slots(policy)
    for slot in set(now) | set(saved):
        value = saved.get(slot, _MISSING)
        if _differs(slot, now.get(slot, _MISSING), value):
            _set(policy, slot, value)


def draft(policy, build):
    """Run ``build`` and take its writes back. Returns what ``build`` gave and its writes, each slot's new
    value or _MISSING for a slot it removed, which ``write`` lands.

    A build must replace a collection value it changes, never edit it in place (tests/conftest.py checks this), since
    only a one-level copy is kept. Monitor tables and the milestones may be edited in place. A build that raises puts
    nothing back.
    """
    collection, menu, completed = dict(policy.collection), getattr(policy, 'menu', None), getattr(policy, 'completed', None)
    tables = {key: dict(table) if isinstance(table, dict) else table for key, table in policy.monitor_tables.items()}
    completed = dict(completed) if isinstance(completed, dict) else completed
    result = build()
    writes, undo = {}, {}
    for kind, now, before, same in (('collection', policy.collection, collection, operator.is_),
                                    ('monitor', policy.monitor_tables, tables, operator.eq)):
        for key in now.keys() | before.keys():
            if not same(value := now.get(key, _MISSING), old := before.get(key, _MISSING)):
                # The monitor makes a table when it is first read, so a new table counts as entries too.
                table = kind == 'monitor' and isinstance(value, dict) and (old is _MISSING or isinstance(old, dict))
                writes[kind, key] = _entries(value, {} if old is _MISSING else old) if table else value
                undo[kind, key] = old
    if getattr(policy, 'menu', None) is not menu:
        writes['menu'], undo['menu'] = policy.menu, menu
    if (value := getattr(policy, 'completed', None)) != completed:
        both = isinstance(value, dict) and isinstance(completed, dict)
        writes['completed'], undo['completed'] = _entries(value, completed) if both else value, completed
    write(policy, undo)
    return result, writes


def write(policy, writes):
    for slot, value in writes.items():
        _set(policy, slot, value)


def stand_downs(writes):
    """The part of a draft's ``writes`` that is about keys whose stand-down the build changed."""
    changed = writes.get(('monitor', STOOD_DOWN))
    if not isinstance(changed, _Entries):
        return {}
    found = {}
    for slot, value in writes.items():
        if isinstance(slot, tuple) and isinstance(value, _Entries):
            entries = _Entries({key: entry for key, entry in value.items() if key in changed})
            if entries:
                found[slot] = entries
    return found


class Rungs:
    """The rungs of one collection decision, each offered to the decide pipeline as its own source.

    Each build runs in a draft, and its writes land only when its goal is picked. The writes of a rung that offers
    nothing or a passive goal land at once, and so does any stand-down.
    """

    def __init__(self, policy, snapshot):
        self.policy, self.snapshot = policy, snapshot
        self.offers = []
        # Every rung's candidate, the passive and the colliding ones too.
        self.candidates, self.passive = [], []
        self.stopped = False
        # The turns.Work of each turn on offer by candidate key, and whether the pick starts one.
        self.works, self.coming, self.starts = {}, (), False
        # The candidate key of the request on offer (requests.offer), which only upkeep and visits go before.
        self.request = None
        # A survey asks every rung, for the goal catalogue, and changes nothing.
        self.survey = getattr(policy, 'ladder_survey', False)
        self.asked, self.labels = set(), {}
        self.restocks = {}
        # In a survey, the goals left out for now, each (key, title, Failure).
        self.skipped = []

    def best(self):
        ranked = arbiter.rank([offered.candidate for offered in self.offers], self.request)
        return ranked[0] if ranked else None

    def active(self):
        """Whether the decision is made already, by an offer or by the League run a rung asked for."""
        return bool(self.offers) or self.stopped

    def decision(self):
        return decide.decide(self.offers, self.request)

    def travel(self, goal):
        """Frames of the walk to ``goal``'s map, and for a setup step from there on to its trip's (Goal.trip)."""
        trip = getattr(goal, 'trip', None)
        frames = self.walk(self.snapshot, goal)
        if trip is None:
            return frames
        start = self.policy.data.map_ids.get(goal.map_name)
        return frames + self.walk(self.snapshot if start in (None, self.snapshot.map) else replace(self.snapshot, map=start), trip)

    def walk(self, snapshot, goal):
        mid = self.policy.data.map_ids.get(goal.map_name)
        walk = getattr(getattr(self.policy, 'nav', None), 'walk', None)
        if mid is None or walk is None or mid == snapshot.map:
            return 0
        path = walk(snapshot, mid)
        return MAP_FRAMES * (len(path) if path is not None else FAR_MAPS)

    def unarmed(self, name, goal):
        """The Failure of a goal that goes out to catch with no ball it may throw and no trip to buy some, or None. The
        shop reads the phase and the goal, so both are set while it is asked."""
        from .ledger import empty_hunt
        from .quests import reserved_ultras
        policy, snapshot = self.policy, self.snapshot
        if not empty_hunt(policy, snapshot, goal):
            return None
        if noted_empty(policy, snapshot, goal):
            return NO_SPARE_BALL
        asked = name, goal.key, reserved_ultras(policy, snapshot)
        if asked not in self.restocks:
            phase, running = policy.collection.get('phase', _MISSING), policy.goal
            policy.collection['phase'], policy.goal = name, goal
            try:
                self.restocks[asked] = policy.shop.restocks(policy, snapshot)
            finally:
                policy.goal = running
                _set(policy, ('collection', 'phase'), phase)
        return None if self.restocks[asked] else NO_SPARE_BALL

    def ask(self, key, name, build):
        """Offer the goal of the request ``key`` and return None, or return why it cannot run now, in plain words.
        ``build`` gives (goal, why) and ``name`` is the rung its work is like."""
        policy = self.policy

        def built():
            goal, why = build()
            return goal, why or goal is not None and self.unarmed(name, goal) or None
        (goal, why), writes = draft(policy, built)
        write(policy, stand_downs(writes))
        if why is not None:
            return requests.words(why)
        if policy.no_route_waiting(goal):
            return requests.NO_WAY
        if goal.trip is not None and standing_down(policy, setup_key(key)):
            return requests.STUCK
        from .pipeline import offer
        candidate = Candidate(key, Tier.PROGRESS, values.NEW_ENTRY, self.travel(goal), goal='request')
        self.offers.append(offer('rung', goal, candidate, source='request', commit=partial(write, policy, writes)))
        self.candidates.append(candidate)
        self.labels[key] = goal.label
        self.request = key
        return None

    def _waited(self, name, took, passive):
        """The place of a short visit among the others. A turn and a passive goal have none."""
        turns = getattr(self.policy, 'turns', None)
        return turns.waited(name, self.policy.clock) if turns and not (took or passive) else 0

    def offer(self, name, tier, value, work, build, blocked=None, key=None, turn=None):
        """Ask rung ``name`` of tier ``tier``. ``build`` gives its goal or None, and ``blocked`` maps the goal to the
        Failure that keeps it from starting, or None. A rung whose tier cannot beat the best offer so far is not asked.
        ``turn`` maps the goal of a long turn to its turns.Work, or to None when it is another turn than asked for.
        ``key`` names a candidate its goal does not."""
        if self.stopped or self.request is not None and tier != Tier.UPKEEP:
            return
        best = self.best()
        if best is not None and arbiter.ahead(best, tier) and not self.survey:
            return
        if self.policy.monitor_tables.get(STOOD_DOWN) and standing_down(self.policy, rung_key(name)):
            # The watchdog gave up on this rung after its reloads did not help (emulator.py).
            if self.survey:
                kind = standdown_monitor(self.policy).failure(rung_key(name), self.policy.clock)
                self.skipped.append((name, RUNGS.get(name, name).capitalize(), decide.FAILURES.get(kind, decide.STOOD_DOWN)))
            return
        self.asked.add(name)

        def built():
            # A turn's work and a block read what the build wrote, so they run in the draft.
            goal = build()
            took = None if goal is None or turn is None else turn(goal)
            if goal is None:
                return None, None, None
            if turn is not None and took is None:
                return goal, None, OTHER_TURN
            return goal, took, (None if blocked is None else blocked(goal)) or self.unarmed(name, goal)
        (goal, took, failure), writes = draft(self.policy, built)
        # A stand-down must land even when the goal is not picked, or the next decision stands it down again.
        write(self.policy, stand_downs(writes))
        trip = getattr(goal, 'trip', None)
        failure = failure or self._stuck(name, goal, trip)
        if failure is not None:
            if self.survey:
                self.skipped.append((f'{name}:{(trip or goal).key}', goal.label, failure))
            return
        if goal is None:
            # A rung that offers nothing but asks for League prize money ends the rungs. The run starts now.
            funding = self.policy.collection.get('funding')
            write(self.policy, writes)
            self.stopped = funding is None and self.policy.collection.get('funding') is not None
            return
        # The walk that hatches eggs is what a breeding turn is for.
        passive = took is None and goal.key in PASSIVE
        candidate = Candidate(f'{name}:{key or (trip or goal).key}', tier, value, work + self.travel(goal),
                              passive=passive, goal=name, place=self._waited(name, took, passive))
        self.candidates.append(candidate)
        self.labels[candidate.key] = goal.label
        if candidate.passive:
            write(self.policy, writes)
            self.passive.append((name, goal))
            return
        from .pipeline import offer
        offered = offer('rung', goal, candidate, source=name, commit=partial(write, self.policy, writes))
        if took is not None:
            # Turns share goal keys, and settle leaves one of them.
            self.works[candidate.key] = replace(took, item=(took.item, offered))
            self.offers.append(offered)
        else:
            self._put(offered)

    def _stuck(self, name, goal, trip):
        """The Failure of a goal whose walk or whose trip's setup failed too often, or None."""
        waiting = getattr(self.policy, 'no_route_waiting', None)
        if goal is not None and waiting is not None and waiting(goal):
            return decide.NO_ROUTE
        if trip is not None and standing_down(self.policy, setup_key(f'{name}:{trip.key}')):
            # The trip's setups started SETUP_LIMIT times with no trip (count_setup).
            return decide.STOOD_DOWN
        return None

    def _put(self, offered):
        """Of two rungs that offer one goal only the better offer stays."""
        earlier = next((other for other in self.offers if other.key == offered.key), None)
        if earlier is not None:
            if arbiter.rank([earlier.candidate, offered.candidate], self.request)[0] is earlier.candidate:
                return
            self.offers.remove(earlier)
        self.offers.append(offered)

    def settle(self, works):
        """Leave the first of the turns ``works`` on offer, and give the candidates of the others their places."""
        offered = [work.item[1] for work in works]
        places = {row.candidate.key: place for place, row in enumerate(offered)}
        self.offers = [row for row in self.offers if row.candidate.key not in self.works] + offered[:1]
        self.candidates = [replace(row, place=places[row.key]) if row.key in places else row for row in self.candidates]
        self.coming, self.starts = distinct(work.item[0] for work in works), bool(works)

    def take(self, pick):
        """Start the work of ``pick`` and return its goal."""
        policy = self.policy
        # The step reads what the pick wrote right after this, so it lands now and the ballot's offers carry no commit.
        pick.commit()
        work = self.works.get(pick.candidate.key)
        if work is not None and self.starts:
            policy.turns.begin(pick.source, work, self.coming)
        elif work is not None:
            policy.turns.job = work.item[0]
        count_setup(policy, pick)
        policy.ladder_rung, policy.ladder_pick = pick.source, pick.candidate.key
        policy.ladder_record = policy.collection['phase'] = pick.source
        goal = pick.goal
        if pick.source == 'request':
            policy.collection['phase'] = requests.taken(policy, pick.candidate.key)
        policy.collection_offers = [replace(offered, goal=goal, commit=None) if offered is pick
                                    else replace(offered, commit=None) for offered in self.offers]
        policy.collection_asked, policy.collection_goal = self.request, goal
        return goal


def box_switch(policy, snapshot):
    """The box the postgame collection switches to before the active box runs out, or None."""
    if 'red' not in getattr(policy, 'completed', {}) or policy.in_league(snapshot):
        return None
    from .release import switch_box
    return switch_box(snapshot)


def holds(policy, snapshot, mem, Goal):
    """The goal no rung may cut into: a started contest, Tower challenge or League run, which leaving would lose, or a
    box switch every catch waits for."""
    state = policy.collection
    from .contest import journey as contest
    if state.get('contest'):
        goal = contest(policy, snapshot, Goal)
        if goal:
            return goal
    from .tower import journey as tower
    if state.get('tower'):
        goal = tower(policy, snapshot, Goal)
        if goal:
            return goal
    if ((not snapshot.can_catch or box_switch(policy, snapshot) is not None) and not policy.in_league(snapshot)
            and not league_run_under_way(policy)):
        if any(count < 20 for count in snapshot.box_counts):
            goal = replace(policy.storage_goal(snapshot), key='collection_box', label='Make room for new catches', lead='keep')
            if not policy.no_route_waiting(goal):
                return goal
    return funding_run(policy, snapshot, Goal)


def funding_run(policy, snapshot, Goal):
    """The next step of the League run for prize money. Once it is over, lost or closed it is None and ``funding`` is
    gone."""
    state = policy.collection
    funding = state.get('funding')
    if funding is None:
        return None
    if snapshot.hall_of_fame_count >= funding:
        state.pop('funding', None)
        state.pop('league_entered', None)
        state.pop('league_lost', None)
    elif not policy.in_league(snapshot) and state.get('league_entered'):
        # The team blacked out, or the run was called off (call_off_league).
        lose_league(policy, snapshot)
    elif not policy.in_league(snapshot) and funding_closed(policy, snapshot):
        state.pop('funding', None)
    else:
        if policy.in_league(snapshot):
            state['league_entered'] = True
        return league_funding(policy, snapshot, Goal)
    return None


def count_setup(policy, pick):
    """Count a setup step the pick starts against its trip (Goal.trip), and stand the trip's setups down once
    SETUP_LIMIT started with no trip. A trip that starts clears every setup count.

    Two setups that undo each other flip the party with no trip started. A party swap resets the stuck clocks, so no
    other guard sees it.
    """
    state, key = policy.collection, pick.candidate.key
    if getattr(pick.goal, 'trip', None) is None:
        state.pop('setup', None)
        if standdown_monitor(policy).spent(setup_key(key)):
            counted = standdown_monitor(policy).rows(SPENT)
            for name in [name for name in counted if name.startswith(setup_key(''))]:
                forget(policy, name)
        return
    step = [pick.goal.key, key]
    if state.get('setup') == step:
        return
    state['setup'] = step
    if exhausted(policy, setup_key(key), SETUP_LIMIT):
        stand_down(policy, setup_key(key))


def held(policy, snapshot, mem, Goal):
    """The goal holds() gives, unless it was set aside after it stalled (emulator._park)."""
    goal = holds(policy, snapshot, mem, Goal)
    if goal and policy.monitor_tables.get(STOOD_DOWN) and standing_down(policy, hold_key(goal.key)):
        return None
    return goal


def money_short(policy, snapshot):
    """(the wallet wanted work needs when the money is short of it or 0, the Day Care pair that alone waits for it)."""
    from .breeding import BREED_KEY, next_pair
    from .ledger import BREEDING_FUNDS, funding_short
    from .quests import static_wanted, ultra_shortfall
    from .store_stock import shortfall as store_shortfall
    wallet = (funding_short(policy, snapshot)
              or snapshot.can_catch and static_wanted(policy, snapshot) and ultra_shortfall(policy, snapshot)
              or store_shortfall(policy, snapshot))
    # A Day Care pair waits for its money. None starts before Red is beaten.
    if (wallet or 'red' not in policy.completed or snapshot.money >= BREEDING_FUNDS or policy.collection.get('breeding')
            or getattr(snapshot, 'daycare', None) is None or standing_down(policy, BREED_KEY)
            or (pair := next_pair(policy, snapshot)) is None):
        return wallet or 0, None
    return BREEDING_FUNDS, pair


def start_funding(policy, snapshot, Goal):
    """Start a League run for prize money when the purse is short of what wanted work needs and Mom is not asked for it
    (bank.asked), or None."""
    from .. import config
    state, (wallet, pair) = policy.collection, money_short(policy, snapshot)
    starter_gifts = getattr(config, 'LEAGUE_REWARDS', False) and not {152, 155, 158} <= snapshot.owned
    if not starter_gifts and (not wallet or bank.asked(policy, snapshot, wallet)) or funding_closed(policy, snapshot):
        return None
    state['funding'] = snapshot.hall_of_fame_count + 1
    # What the run pays for, as the Queue page names it (jobs.now).
    state['funding_pair'] = pair and [state['funding'], pair[0]]
    return league_funding(policy, snapshot, Goal)


def _alone(policy, goal, source, tier, value, frames):
    from .pipeline import offer
    policy.collection_offers, policy.collection_asked, policy.collection_goal = [], None, goal
    if goal is not None:
        candidate = Candidate(f'{source}:{goal.key}', tier, value, frames, goal=source)
        policy.collection_offers = [offer('rung', goal, candidate, source=source)]
    return goal


def offer_savings(rungs, Goal):
    """Offer the visit to Mom while the money is short, or to close the one under way."""
    from .gamecorner import coins_short
    policy, snapshot = rungs.policy, rungs.snapshot
    wallet = money_short(policy, snapshot)[0] or coins_short(policy.data, snapshot)
    if policy.collection.get('mom') or bank.asked(policy, snapshot, wallet):
        rungs.offer(bank.RUNG, Tier.UPKEEP, values.NEW_ENTRY, ERRAND_FRAMES,
                    lambda: bank.journey(policy, snapshot, Goal, wallet))


def short_work(rungs, mem, Goal, eggs):
    """Offer what goes before a turn: the enablers, the visits and the errands of a later catch."""
    from .breeding import hatching, journey as breed, lodge
    from .celebi import journey as celebi
    from .champion_shop import journey as champion_shop
    from .gamecorner import journey as prizes
    from .item_sources import phones, pickups
    from .npc_trades import journey as npc_trades
    from .quests import gifts, legends, stones, trade_items
    from .returns import ROAMERS
    from .ruins import journey as ruins
    from .sights import offer as sight
    from .store_stock import journey as store
    policy, snapshot, UPKEEP = rungs.policy, rungs.snapshot, Tier.UPKEEP

    def offer(name, work, build, tier=Tier.PROGRESS):
        rungs.offer(name, UPKEEP if name in VISITS else tier, values.NEW_ENTRY, work, build)

    def lesson(name, flag, map_name, script, label, key=None):
        offer(name, ERRAND_FRAMES, lambda: None if snapshot.event(flag) else policy.person(
            snapshot, key or flag.lower(), label, map_name, script), UPKEEP)
    lesson('super_rod', 'EVENT_GOT_SUPER_ROD', 'ROUTE_12_SUPER_ROD_HOUSE', 'Route12SuperRodHouseFishingGuruScript',
           'Get the Super Rod for the Pokédex expedition', 'super_rod')
    lesson('headbutt_tutor', 'EVENT_GOT_TM02_HEADBUTT', 'ILEX_FOREST', 'IlexForestHeadbuttGuyScript',
           'Learn about Headbutt encounters')
    lesson('rock_smash_tutor', 'EVENT_GOT_TM08_ROCK_SMASH', 'ROUTE_36', 'Route36RockSmashGuyScript',
           'Learn about Rock Smash encounters')
    offer_savings(rungs, Goal)
    offer('funding', LEAGUE_FRAMES, lambda: start_funding(policy, snapshot, Goal), UPKEEP)
    offer('pickups', ERRAND_FRAMES, lambda: pickups(policy, snapshot, mem, Goal))
    offer('gifts', ERRAND_FRAMES, lambda: gifts(policy, snapshot, Goal))
    offer('npc_trades', 2 * ERRAND_FRAMES, lambda: npc_trades(policy, snapshot, mem, Goal))
    offer('ruins', ACTIVITY_FRAMES, lambda: ruins(policy, snapshot, Goal))
    offer('trade_items', ERRAND_FRAMES, lambda: trade_items(policy, snapshot, Goal))
    offer('celebi', ACTIVITY_FRAMES, lambda: celebi(policy, snapshot, Goal))
    # Between two breeding turns a pair at the Day Care is visited until its egg is out.
    offer('breed', ACTIVITY_FRAMES,
          lambda: breed(policy, snapshot, Goal) if policy.collection.get('breeding') or eggs else None)
    for dex in sorted(policy.returned & set(snapshot.owned) & RETURNED_LEGENDS - ROAMERS.keys()):
        offer('returned', LEGEND_FRAMES, lambda dex=dex: legends(policy, snapshot, Goal, returned={dex}))
    offer('prizes', ACTIVITY_FRAMES, lambda: prizes(policy, snapshot, Goal))
    offer('stones', ERRAND_FRAMES, lambda: stones(policy, snapshot, Goal))
    offer('phones', ERRAND_FRAMES, lambda: phones(policy, snapshot, mem, Goal))
    offer('store', ERRAND_FRAMES, lambda: store(policy, snapshot, Goal))
    offer('champion_shop', ERRAND_FRAMES, lambda: champion_shop(policy, snapshot, Goal))
    # The eggs go before a lodger, or their PC visit needs a box change first.
    offer('hatching', ERRAND_FRAMES, lambda: hatching(policy, snapshot, Goal)
          or (None if policy.collection.get('breeding') or eggs else lodge(policy, snapshot, Goal)))
    offer('peer_store', ERRAND_FRAMES, lambda: peer_store(policy, snapshot, Goal))
    sight(rungs, mem, Goal)


def passing(rungs, mem, Goal, current_time):
    """Offer the missing species that are there only at this hour or on this weekday, and before the others one that swarms
    today. They go before all other work."""
    from .contest import journey as contest, targets
    from .swarms import missing
    policy, snapshot = rungs.policy, rungs.snapshot
    rungs.offer('lapras', Tier.UPKEEP, values.NEW_ENTRY, LEGEND_FRAMES, lambda: lapras(policy, snapshot, mem, Goal))
    if rungs.survey:
        return
    for now in filter(None, (missing(policy, snapshot), fleeting(policy, snapshot, current_time))):
        if any(offered.goal == 'hunt' for offered in rungs.candidates):
            break
        rungs.offer('hunt', Tier.UPKEEP, values.NEW_ENTRY, 0,
                    lambda now=now: pokedex_hunt(policy, snapshot, Goal, current_time, only=now),
                    blocked=lambda goal: hunt_blocked(policy, snapshot),
                    turn=lambda goal: policy.turns.work(policy, snapshot, CATCH, 'hunt', goal))
    if targets(policy, snapshot):
        rungs.offer('contest', Tier.UPKEEP, values.NEW_ENTRY, CONTEST_FRAMES, lambda: contest(policy, snapshot, Goal))


def before_turns(rungs, mem, Goal, current_time, eggs):
    """Offer what goes before a turn. With a request on offer only the visits do."""
    from .sights import alone, go_on
    turns, asked = rungs.policy.turns, rungs.request is not None
    if go_on(rungs, mem, Goal) or not (rungs.survey or asked or not rungs.active() and turns.looks(rungs.policy.clock)):
        return
    if not asked:
        passing(rungs, mem, Goal, current_time)
    if rungs.survey or not (rungs.policy.requests.last_level if asked else rungs.active()):
        short_work(rungs, mem, Goal, eggs)
    turns.looked = None if rungs.active() and not alone(rungs) else rungs.policy.clock


def fun(rungs, Goal):
    """Offer what is played for fun between two turns, at most once a game day each, and Red once a week."""
    from . import red
    from .contest import journey as contest
    from .tower import journey as tower
    policy, snapshot = rungs.policy, rungs.snapshot
    rungs.offer('red', Tier.PROGRESS, values.NEW_ENTRY, red.FRAMES, lambda: red.journey(policy, snapshot, Goal))
    rungs.offer('contest', Tier.PROGRESS, values.NEW_ENTRY, CONTEST_FRAMES, lambda: contest(policy, snapshot, Goal))
    rungs.offer('tower', Tier.PROGRESS, values.SMALL, TOWER_FRAMES, lambda: tower(policy, snapshot, Goal))


def turn_builds(policy, snapshot, mem, Goal, current_time):
    """What builds the goal of each rung that takes turns, but for the postgame's."""
    from .breeding import journey as breed
    from .explore import journey as explore
    from .quests import legends
    from .returns import ROAMERS
    from .training import journey as training
    # The chase of a returned beast is long work, so it takes turns with the catches.
    beasts = frozenset(policy.returned & set(snapshot.owned) & ROAMERS.keys())
    # Training asks for no hatching trip, since that is a visit of its own.
    return {'hunt': lambda: pokedex_hunt(policy, snapshot, Goal, current_time),
            'legends': lambda: legends(policy, snapshot, Goal, returned=beasts),
            'training': lambda: training(policy, snapshot, mem, Goal, hatch=False, spare=True),
            'breed': lambda: breed(policy, snapshot, Goal),
            'explore': lambda: explore(policy, snapshot, mem, Goal)}


def ask_turn(rungs, mem, Goal, current_time, builds, kind, rung, start):
    """Offer a turn of ``kind``. Without ``start`` only the turn under way may go on."""
    from . import postgame
    policy, snapshot, activity = rungs.policy, rungs.snapshot, postgame.ACTIVITY.get(kind)

    def work(goal):
        work = policy.turns.work(policy, snapshot, kind, rung, goal)
        return work if start or policy.turns.goes_on(work) else None
    build = builds.get(rung) or (lambda: postgame.journey(policy, snapshot, mem, Goal, current_time, activity, start))
    rungs.offer(rung, Tier.UPGRADE, values.NEW_ENTRY, TURN, build, key=activity, turn=work,
                blocked=(lambda goal: hunt_blocked(policy, snapshot)) if rung == 'hunt' else None)


def journey(policy, snapshot, mem, Goal):
    """The collection's next goal: an activity under way, or else the decide pipeline's pick of the rungs.

    Enablers and visits are upkeep, what a later catch needs is progress, and the turns (turns.py) come after both.
    Nothing cuts into a marathon. ``phase`` names what this decision runs: the picked rung, 'held',
    'funding', 'hatching' or 'waiting'. Only the exits here and ``idle`` may write it, since a rung that offers nothing still
    lands what it wrote.
    """
    state = policy.collection
    # Tells the story part that this decision's goal came from the collection (StoryPart.story_site).
    policy.collection_decision = getattr(policy, 'decisions', None)
    policy.collection_offers, policy.collection_asked, policy.collection_goal = [], None, None
    from .breeding import note_egg
    from .npc_trades import requests as trade_requests
    from .training import note_item
    note_egg(state, snapshot)
    note_item(policy, snapshot)
    state['prerequisites'] = sorted(prerequisites(policy, snapshot) | trade_requests(policy, snapshot, getattr(mem, 'memory', None)))
    goal = held(policy, snapshot, mem, Goal)
    policy.ladder_hold = goal or None
    if goal:
        policy.ladder_rung, policy.ladder_offers, policy.ladder_pick = None, [], None
        policy.ladder_record = None
        state['phase'] = 'held'
        requests.behind(policy, goal)
        return goal
    current_time = time_of_day(mem) if hasattr(mem, 'byte') else 'day'
    rungs = Rungs(policy, snapshot)
    if not rungs.survey:
        policy.turns.tick(policy)
    new = values.NEW_ENTRY
    from .quests import flash_gift
    from .turns import take
    eggs = any(getattr(mon, 'egg', False) for mon in snapshot.party)
    ask = partial(ask_turn, rungs, mem, Goal, current_time, turn_builds(policy, snapshot, mem, Goal, current_time))
    policy.turns.leave(policy, snapshot)
    before_all(rungs, mem, Goal, ask, partial(before_turns, rungs, mem, Goal, current_time, eggs))
    if rungs.request is None and (rungs.survey or not rungs.active()):
        take(rungs, ask, partial(fun, rungs, Goal))
    if not rungs.survey:
        policy.turns.seen(rungs.asked, {row.goal for row in rungs.candidates if not row.passive and row.key not in rungs.works})
    wait = waiting(policy, snapshot, mem, current_time) if hasattr(mem, 'byte') else None
    policy.ladder_offers = rungs.candidates + ([wait] if wait is not None else [])
    policy.ladder_decision = getattr(policy, 'decisions', None)
    policy.ladder_labels = rungs.labels
    if rungs.survey:
        policy.ladder_skipped = rungs.skipped
    if state.get('funding') is not None and not policy.in_league(snapshot) and funding_closed(policy, snapshot):
        state.pop('funding', None)
    if state.get('funding') is not None:
        # A rung just asked for League prize money. Start that run now, or this decision picks a goal the next one
        # walks away from.
        policy.ladder_rung, policy.ladder_pick = 'funding', None
        policy.ladder_record = 'funding'
        state['phase'] = 'funding'
        goal = league_funding(policy, snapshot, Goal)
        frames = LEAGUE_FRAMES + (rungs.travel(goal) if goal is not None else 0)
        return _alone(policy, goal, 'funding', Tier.UPKEEP, new, frames)
    pick = rungs.decision().pick
    if pick is not None and 'gifts:gift_hm05' not in rungs.labels:
        # A pick that ends in a dark cave goes for Flash first.
        rungs.offer('gifts', Tier.UPKEEP, new, ERRAND_FRAMES, lambda: flash_gift(policy, snapshot, pick.goal))
        policy.ladder_offers = rungs.candidates + ([wait] if wait is not None else [])
        pick = rungs.decision().pick
    return idle(policy, snapshot, Goal, rungs, wait, eggs, partial(pastime, rungs, mem, Goal, ask)) if pick is None else rungs.take(pick)


def pastime(rungs, mem, Goal, ask):
    """Offer what runs when no work and no trade is left, so the game never walks about to wait: a visit and a race in
    turn before their rest is over, and a League run when it trains a member (planning/league.trains)."""
    from ..planning.league import TRAINED, trains
    from ..planning.sights import latest
    from ..policies.marathon import INTERVAL
    from .marathon import records
    from .sights import offer as sight
    policy, snapshot = rungs.policy, rungs.snapshot
    if 'champion' not in policy.completed:
        return

    def league():
        monitor = standdown_monitor(policy)
        if league_closed(policy, snapshot) or not trains(snapshot.party, policy.move_power, monitor, policy.clock):
            return None
        monitor.rows(TRAINED)['last'] = policy.clock
        policy.collection.update(funding=snapshot.hall_of_fame_count + 1, funding_pair=None)
        return league_funding(policy, snapshot, Goal)

    def race():
        policy.collection['marathon'] = {**records(policy), 'next': 0}
        ask(MARATHON, 'postgame', True)
        rungs.settle([*rungs.works.values()])
    rungs.offer('funding', Tier.PROGRESS, values.NEW_ENTRY, LEAGUE_FRAMES, league)
    fun = [race, partial(sight, rungs, mem, Goal, rested=False)]
    for offer in fun if latest(policy.collection.get('sights') or {}) >= records(policy)['next'] - INTERVAL else reversed(fun):
        if not rungs.active():
            offer()


def before_all(rungs, mem, Goal, ask, visits):
    """The bot's own marathon under way, or else the requests, and the visits, which a marathon has none of."""
    from .marathon import race
    racing = race(rungs.policy)
    if racing is not None and racing.get('request') is None:
        ask(MARATHON, 'postgame', True)
    else:
        requests.offer(rungs, mem, Goal)
    if racing is None or rungs.request is None:
        visits()


def idle(policy, snapshot, Goal, rungs, wait, eggs, play):
    """The goal while no work can start: the walk that hatches eggs, what ``play`` offers, another passive one or a
    walk."""
    if not (rungs.survey or eggs or any(goal.key == 'collection_hatch' for _, goal in rungs.passive)):
        play()
        policy.ladder_offers = rungs.candidates + ([wait] if wait is not None else [])
        pick = rungs.decision().pick
        if pick is not None:
            return rungs.take(pick)
    policy.ladder_rung = policy.ladder_pick = policy.ladder_record = None
    if rungs.passive:
        name, passive = rungs.passive[0]
        policy.collection['phase'] = name
        return _alone(policy, passive, name, Tier.FILLER, 0.0, ERRAND_FRAMES)
    # Carried eggs hatch on this walk, so only a walk without them is idle.
    policy.collection['phase'] = 'hatching' if eggs else 'waiting'
    goal = patrol(policy, snapshot, Goal, waiting_label(snapshot, wait_name(wait)))
    return _alone(policy, goal, 'collection', Tier.FILLER, 0.0, ERRAND_FRAMES)


def plan_events(policy):
    """Journal rows of the plan that the emulator has not written yet."""
    if not hasattr(policy, 'plan_events'):
        policy.plan_events = []
    return policy.plan_events


@contextmanager
def undone(policy):
    """Undo everything the block writes on ``policy`` and its errands, for a question asked outside a decision."""
    saved = _save(policy)
    rng = policy.rng.getstate() if hasattr(policy, 'rng') else None
    parts = (getattr(policy, name, None) for name in ('heal', 'shop', 'visit_team', 'turns'))
    owners = [vars(owner) for owner in (policy, *parts) if owner is not None]
    # Plain containers are edited in place, so their entries are kept as well as the attribute.
    kept = [(attributes, dict(attributes), [(value, value.copy()) for value in attributes.values()
                                            if type(value) in (dict, list, set)]) for attributes in owners]
    try:
        yield
    finally:
        for attributes, before, containers in kept:
            # Never emptied first, since a page may read the policy from another thread.
            attributes.update(before)
            for name in attributes.keys() - before.keys():
                del attributes[name]
            for value, entries in containers:
                if value != entries:
                    value.clear()
                    (value.extend if type(value) is list else value.update)(entries)
        _restore(policy, saved)
        if rng is not None:
            policy.rng.setstate(rng)


def survey(policy, snapshot, mem, Goal):
    """Every rung's candidate now, best first, its labels by key, the goal that holds the ladder or None, and the
    goals left out for now, each (key, title, Failure). Everything is undone."""
    with undone(policy):
        policy.ladder_survey = True
        policy.ladder_skipped = []
        journey(policy, snapshot, mem, Goal)
        offers = arbiter.rank(getattr(policy, 'ladder_offers', None) or [])
        labels = dict(getattr(policy, 'ladder_labels', None) or {})
        hold = getattr(policy, 'ladder_hold', None)
        skipped = list(policy.ladder_skipped)
    return offers, labels, hold, skipped


# Plain words for each collection rung, shown in the goal catalogue.
RUNGS = {
    'super_rod': 'get the Super Rod',
    'headbutt_tutor': 'learn about Headbutt encounters',
    'rock_smash_tutor': 'learn about Rock Smash encounters',
    'mom': 'pick up savings from Mom',
    'funding': 'run the League for prize money',
    'returned': 'meet a returned legendary at its home',
    'pickups': 'pick up a stone that is offered only today',
    'ruins': 'solve the Ruins of Alph picture boards',
    'lapras': 'meet the Union Cave Lapras on a Friday',
    'gifts': 'receive a Pokémon someone gives away',
    'trade_items': 'get an item a trade evolution needs',
    'npc_trades': 'trade with a person for their Pokémon',
    'tower': 'take the Battle Tower challenge',
    'celebi': 'meet Celebi at the Ilex Forest shrine',
    'contest': 'earn a Sun Stone in the Bug-Catching Contest',
    'red': 'challenge Red again on Mt. Silver',
    'breed': 'breed a missing Pokémon at the Day Care',
    'explore': 'battle trainers never beaten and pick berries',
    'sight': 'visit a place or a person for the fun of it',
    'prizes': 'exchange Game Corner coins for a Pokémon',
    'stones': 'get an evolution stone',
    'phones': 'collect a stone a phone contact holds',
    'store': 'buy extra Goldenrod Dept. Store stock',
    'champion_shop': 'buy limited TMs and Champion supplies',
    'hatching': 'hatch the eggs the party carries, or fetch a Pokémon from the Day Care',
    'peer_store': 'box a Pokémon a peer adventure can take',
    'training': 'raise a collected partner',
    'legends': 'meet a legendary Pokémon',
    'hunt': 'find a wild Pokémon for the Pokédex',
    'postgame': 'keep playing once the Pokédex work runs out',
}
GOAL_PARAM = ('goal', 'key', 'the goal the rung offers')


def catalogue(policy, snapshot, mem, Goal):
    """The collection goals for the goal catalogue (planning/catalogue.py), best first, then the ones left out with
    why, and why the list is empty."""
    from ..planning import catalogue as listing
    if 'red' not in policy.completed:
        return [], 'Finish the story first'
    offers, labels, hold, skipped = survey(policy, snapshot, mem, Goal)
    rows = []
    for offer in offers:
        if offer.passive:
            continue
        rung, _, goal = offer.key.partition(':')
        rows.append(listing.goal(offer.key, rung, {'goal': goal}, labels.get(offer.key, offer.key), offer.tier,
                                 cost=offer.expected_frames, worth=offer.value))
    listed = {row['key'] for row in rows}
    for key, title, failure in skipped:
        if key not in listed:
            rung, _, goal = key.partition(':')
            rows.append(listing.goal(key, rung, {'goal': goal or None}, title, failure=failure))
            listed.add(key)
    if rows:
        return rows, None
    if hold is not None:
        return [], f'{hold.label} finishes first'
    return [], 'Nothing to do until the game changes'


def hunt_repeats(policy, snapshot, species):
    """Whether a hunt for ``species`` only looks for a better copy of one held."""
    return (species in snapshot.owned and not policy.demand.get(species) and species not in none_held(policy, snapshot)
            and species not in policy.collection.get('prerequisites', ()) and species not in item_hunts(policy, snapshot))


def hunt_blocked(policy, snapshot):
    """Why the Pokédex hunt cannot start, or None. Rungs.unarmed asks about the balls."""
    target = policy.collection.get('target')
    if target and hunt_refused(policy, snapshot, target['species']):
        return CATCH_REFUSED
    return None


# The hunts the step stopped with no ball and no buy trip: {goal key: [clock, *_refusal]}. It is no stand-down, so the
# hunt's backoff and count stay as they are.
EMPTY_HUNTS = 'empty_hunts'
EMPTY_HUNT_FRAMES = 3600


def _refusal(policy, snapshot):
    from .errands import BUY_KEY
    return [snapshot.map, snapshot.money, standing_down(policy, BUY_KEY)]


def note_empty(policy, snapshot, goal):
    standdown_monitor(policy).rows(EMPTY_HUNTS)[goal.key] = [policy.clock, *_refusal(policy, snapshot)]


def noted_empty(policy, snapshot, goal):
    """Whether ``goal`` is still set aside by note_empty."""
    row = policy.monitor_tables.get(EMPTY_HUNTS, {}).get(goal.key)
    return (row is not None and policy.clock - row[0] < EMPTY_HUNT_FRAMES
            and list(row[1:]) == _refusal(policy, snapshot))


RETURNED_LEGENDS = frozenset({243, 244, 245, 249, 250, 251})


def encounter_species(policy):
    data = policy.data
    return facts(policy).answer('encounter species', (data.encounters,),
                                lambda: frozenset(row['species'] for row in data.encounters))


def fleeting(policy, snapshot, current_time):
    """The missing species that the wild has only at some hours, and has now."""
    data = policy.data

    def hours():
        times = {}
        for row in data.encounters:
            times.setdefault(row['species'], set()).update(row['time'].split('/'))
        return {species: found for species, found in times.items() if not found & {'any', 'rare trees'} and len(found) < 3}
    timed = facts(policy).answer('encounter hours', (data.encounters,), hours)
    return frozenset(species for species, found in timed.items() if current_time in found and species not in snapshot.owned)


def pokedex_hunt(policy, snapshot, Goal, current_time, only=None):
    """Walk the Pokédex hunt target, choosing one first when there is none, or None with nothing to hunt. ``only``
    names the species to choose from."""
    from .presents import closed
    from .swarms import left
    data, state = policy.data, policy.collection
    target = state.get('target')
    no_room = partial(closed, policy, snapshot)
    hunted = hunt_wanted(policy, snapshot, only)
    lift_refusals(policy, snapshot)
    leaves = {}

    def hopeless(species, level):
        # A catch the battle would only run from.
        if level is None:
            return False
        if (species, level) not in leaves:
            leaves[species, level] = policy.leaves_wild(snapshot, species, level)
        return leaves[species, level]

    if (target and (not hunted(target['species']) or not matching_time(target['time'], current_time)
                   or no_room(target['species']) or standing_down(policy, hunt_key(target['species']))
                   or deferred(policy, snapshot, target['species']) or hopeless(target['species'], target.get('level')))):
        key = hunt_key(target['species'])
        if not sought(policy, snapshot, target['species']):
            # Caught, or its item found: the search is done, so what it spent at each site goes too.
            forget_hunt(policy, target['species'])
        elif hunt_refused(policy, snapshot, target['species']) and not standing_down(policy, key):
            stand_down_refused(policy, snapshot, target['species'])
        state['target'] = target = None
    if target is None:
        # Asked per species first, since walking the whole encounter table on every decision is slow.
        live = {dex for dex in encounter_species(policy) if hunted(dex) and not no_room(dex)}
        if not live:
            return None
        groups = {}
        items = dict(snapshot.items)
        for row in left(policy, CATCH, data.encounters):
            if (row['species'] not in live or not matching_time(row['time'], current_time)
                    or standing_down(policy, hunt_key(row['species'])) or not usable(policy, snapshot, row, items)
                    or deferred(policy, snapshot, row['species']) or hopeless(row['species'], row.get('level'))):
                continue
            method = row['method']
            key = (row['map'], method, row['species'], row['time'] == 'rare trees')
            groups.setdefault(key, {**row, 'chance': 0})['chance'] += row['chance']
        routes, points = {}, {}
        choices = []
        distances = {}
        for mid, _, _, _ in groups:
            if mid not in distances:
                route = policy.nav.walk(snapshot, mid)
                distances[mid] = len(route) if route is not None else 9999
        carriers, rotation = item_hunts(policy, snapshot), policy.turns.rotation

        @cache
        def order(species):
            # The species that waited longest for a turn goes first, then one without a later stage, then one that serves others.
            rank = fetched(policy, snapshot, species)
            return (rotation.wait(CATCH, family(species), not rank), rank, not bool(
                policy.demand.get(species) or species in state['prerequisites'] or species in carriers))
        ranked = sorted(groups.items(), key=lambda pair: (order(pair[0][2]),
                                                          distances[pair[0][0]] + 50 / max(1, pair[1]['chance'])))
        for (mid, method, species, rare), row in ranked:
            if choices and len(choices) >= 12:
                break
            key = (mid, method, rare)
            if key not in points:
                points[key] = encounter_points(policy, snapshot, mid, method, rare=rare)
                routes[key] = policy.nav.regions.route(snapshot, mid, [point[:2] for point in points[key]], cut=True, surf=True)
            route = routes[key]
            if route is None or not points[key]:
                continue
            choices.append((order(species), species in snapshot.owned,
                            len(route) + 50 / max(1, row['chance']), species, mid, method, row))
        if choices:
            target = dict(min(choices, key=lambda row: row[:-1])[-1], started=policy.decisions)
            target['expected'] = target_expected(policy, snapshot, target, distances.get(target['map'], 0) % 9999)
            state['target'] = kinds.target(target)
        else:
            return None
    return hunt(policy, snapshot, Goal)


HUNT_METHODS = {'grass', 'surf', 'old rod', 'good rod', 'super rod', 'headbutt', 'rock smash'}
# Each field hunt method's (move, menu label). Its machine is TM_ and the label.
FIELD_HUNTS = {'headbutt': (29, 'HEADBUTT'), 'rock smash': (249, 'ROCK SMASH')}


def usable(policy, snapshot, row, items):
    """Whether the party can search an encounter row now."""
    data, method = policy.data, row['method']
    if method not in HUNT_METHODS:
        return False
    if method in FIELD_HUNTS:
        move, label = FIELD_HUNTS[method]
        machine = data.items['TM_' + label.replace(' ', '_')]
        return any(move in mon.moves or machine in items and move in data.species[mon.species]['machines']
                   and not all(known in FIELD_MOVES for known in mon.moves)
                   for mon in snapshot.party if not mon.egg)
    return not method.endswith('rod') or data.items[method.upper().replace(' ', '_')] in items


def active_target(policy):
    """The encounter row being searched: a running postgame search, the Pokédex hunt's target, or else a
    suspended postgame search."""
    from .postgame import running_search, searching
    return running_search(policy)[0] or searching(policy)


def method_cast(policy, method):
    """The menu task a hunt ``method`` starts each encounter with, as (Use, rod) or (FieldMove, label). None for grass
    and Surf, which walk into their encounters."""
    if method.endswith('rod'):
        return Use, policy.data.items[method.upper().replace(' ', '_')]
    if method in FIELD_HUNTS:
        return FieldMove, FIELD_HUNTS[method][1]
    return None


def hunt_casts(policy, menu):
    """Whether ``menu`` is the running hunt's own cast (method_cast). The hunt's budget bounds those, so the invariants
    leave them out."""
    goal = getattr(policy, 'goal', None)
    if menu is None or getattr(goal, 'key', None) not in HUNT_GOALS:
        return False
    row = active_target(policy)
    cast = method_cast(policy, row['method']) if row else None
    if cast is None or row.get('species') != goal.species:
        return False
    kind, value = cast
    return isinstance(menu, kind) and (menu.item if kind is Use else menu.label) == value


PATROL_MAP, PATROL_HOME = 'ROUTE_29', (12, 8)


def patrol(policy, snapshot, Goal, label):
    """Walk between the Route 29 grass tiles when nothing else is useful. A clock wait can last millions of frames, and
    standing still that long looks like a frozen run."""
    data = policy.data
    mid = data.map_ids[PATROL_MAP]
    if snapshot.map != mid:
        return Goal('collection_idle', label, PATROL_MAP, *PATROL_HOME)
    here = (snapshot.x, snapshot.y)
    points = sorted((point[:2] for point in encounter_points(policy, snapshot, mid, 'grass') if point[:2] != here),
                    key=lambda point: (abs(point[0] - here[0]) + abs(point[1] - here[1]),
                                       policy.nav.visits.get((mid, *point), 0)))
    candidates = []
    for x, y in points[:24]:
        path = policy.nav.local(snapshot, [(x, y)], policy.memory)
        if path:
            candidates.append((policy.nav.visits.get((mid, x, y), 0), len(path), x, y))
            if len(candidates) >= 4:
                break
    if not candidates:
        return Goal('collection_idle', label, PATROL_MAP, *PATROL_HOME)
    _, _, x, y = min(candidates)
    return Goal('collection_idle', label, PATROL_MAP, x, y)


def joined(regions, snapshot, mid, points):
    """The ``points`` of ``mid`` in the region the route to them ends in, in their order.

    A cave's floor outside its walls counts as an encounter tile too. All points stay while the player is between
    tiles, as in a ledge jump.
    """
    if regions.between(snapshot, True, True):
        return points
    route = regions.route(snapshot, mid, [point[:2] for point in points], cut=True, surf=True)
    if route is None:
        return []
    # An empty route means the player is already in a region that has the tiles.
    wanted = {route[-1][1][1]} if route else regions.memberships(snapshot.map, (snapshot.x, snapshot.y), True, True,
                                                                 arrive=True)
    return [point for point in points if wanted & regions.memberships(mid, point[:2], True, True)]


def hunt(policy, snapshot, Goal, target=None, label=None, end=None):
    """Walk an encounter row. ``target`` is a postgame search or a person's request, which ``label`` names, instead
    of the Pokédex hunt target. One that cannot go on calls ``end``, by default abandon, and gives None."""
    data, state = policy.data, policy.collection
    postgame = target is not None
    target = target or state['target']
    mid, method = target['map'], target['method']

    def replan():
        if postgame:
            return unavailable(policy, snapshot, Goal, end)
        stand_down(policy, hunt_key(target['species']))
        state['target'] = None
        return Goal('collection_wait', 'Replan the Pokédex expedition', data.maps[snapshot.map]['constant'], snapshot.x,
                    snapshot.y, waits=True)

    points = encounter_points(policy, snapshot, mid, method, rare=target['time'] == 'rare trees')
    if not points:
        return replan()
    if mid == snapshot.map:
        candidates = []
        ordered = sorted(points, key=lambda point: (abs(point[0] - snapshot.x) + abs(point[1] - snapshot.y),
                         policy.nav.visits.get((mid, point[0], point[1]), 0)))
        for x, y, face in ordered:
            if (x, y) == (snapshot.x, snapshot.y) and method in {'grass', 'surf'}:
                continue
            path = policy.nav.local(snapshot, [(x, y)], policy.memory, surf=True)
            # nav.local steps off a door on any side, but the regions do not.
            if path is not None and joined(policy.nav.regions, snapshot, mid, [(x, y, face)]):
                visits = policy.nav.visits.get((mid, x, y), 0)
                candidates.append((len(path), visits, x, y, face))
                if len(candidates) >= 4:
                    break
        if candidates:
            _, _, x, y, face = min(candidates, key=lambda row: row[:4])
    if mid != snapshot.map or not candidates:
        point = next(iter(joined(policy.nav.regions, snapshot, mid, points)), None)
        if point is None:
            return replan()
        x, y, face = point
    if label is None:
        name = data.species[target['species']]['name']
        item = item_hunts(policy, snapshot).get(target['species'])
        if item and target['species'] in snapshot.owned:
            name += ' holding ' + data.item_names.get(item, 'its item')
        label = f'Search for {name}'
    key = 'collection_fish' if method.endswith('rod') else 'collection_field' if method in {'headbutt', 'rock smash'} else 'collection_hunt'
    if postgame:
        forget(policy, LOADING)
    # The HUNT kind makes the battle stance run from what it does not catch.
    return Goal(key, f'{label} in {data.maps[mid]["name"]}', data.maps[mid]['constant'], x, y, face, kind=HUNT,
                species=target['species'])


# Steps a postgame outing waits for its encounter map to finish loading before it is abandoned.
LOADING, LOADING_STEPS = 'outing:loading', 21


def unavailable(policy, snapshot, Goal, end):
    if exhausted(policy, LOADING, LOADING_STEPS):
        return (end or abandon)(policy)
    return Goal('collection_wait', 'Wait for the encounter map to finish loading',
                policy.data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y, waits=True)


def abandon(policy):
    from .postgame import drop
    drop(policy)
    return None


def give_up(policy):
    """Drop the hunt target after the game refused its rod or field move."""
    if requests.end_place(policy):
        return 'wait'
    state = policy.collection
    target = state.get('target')
    if target:
        stand_down(policy, hunt_key(target['species']))
    else:
        from .postgame import drop
        drop(policy)
    state['target'] = None
    return 'wait'


def arrive(policy, snapshot):
    key = policy.goal.key
    from . import (breeding, champion_shop, gamecorner, item_sources, npc_trades, quests, sights, store_stock, teams,
                   training)
    for place in (gamecorner, bank, teams, breeding, quests, npc_trades, item_sources, store_stock, champion_shop,
                  training, sights):
        result = place.arrive(policy, snapshot)
        if result is not None:
            return result
    if key == 'collection_peer_store':
        return peer_store_arrive(policy, snapshot)
    if key == 'collection_release':
        from .ledger import release_step
        return release_step(policy, snapshot)
    if key == 'collection_box':
        # The roomiest box, so one more catch does not fill it again.
        from .release import roomiest_box
        box = roomiest_box(snapshot)
        if box is not None:
            policy.menu = ChangeBox(box)
            return 'a'
    if key == 'collection_fish':
        row = active_target(policy)
        rod = Use(method_cast(policy, row['method'])[1] if row else None)
        if not policy.allowed(rod, snapshot):
            return give_up(policy)
        policy.menu = rod
        return 'wait'
    if key == 'collection_field':
        move, label = FIELD_HUNTS.get(active_target(policy)['method'], FIELD_HUNTS['rock smash'])
        slot = next((i for i, mon in enumerate(snapshot.party) if not mon.egg and move in mon.moves), None)
        if slot is None:
            slot = next((i for i, mon in enumerate(snapshot.party) if not mon.egg
                         and move in policy.data.species[mon.species]['machines']
                         and not all(known in FIELD_MOVES for known in mon.moves)), None)
            task = Teach(move, slot) if slot is not None else None
        else:
            task = FieldMove(slot, label)
        if task is None or not policy.allowed(task, snapshot):
            return give_up(policy)
        policy.menu = task
        return 'wait'
    if key in {'collection_wait', 'collection_idle', 'collection_hunt', 'collection_roam_hunt', 'collection_roam_lead',
               'collection_static_lead', 'collection_marathon'}:
        return 'wait'
    return None
