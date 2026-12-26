"""Persistent postgame expeditions using version and time specific encounters."""
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from functools import cache, partial
import logging
import operator

from ..planning import values
from ..planning import arbiter, decide, pin, throws
from ..planning.arbiter import Candidate, Tier
from ..planning.cost import FRAMES_PER_BATTLE, FRAMES_PER_TILE, GEN2_PACE
from ..planning.ledger import FIELD_MOVES
from ..planning.stance import HUNT
from ..progress_events import READ_FRAMES
from .menus import ChangeBox, FieldMove, Storage, Teach, Use
from .navigation import DIRS
from pokecore.gen2.ram import Memory
from ..planning.monitor import SPENT, STOOD_DOWN
from .standdown import (DECISION_FRAMES, exhausted, forget, forget_hunt, hold_key, hunt_count, hunt_key, rung_key,
                        search_expected, setup_key, spend, stand_down, standing_down, train_key)
from .standdown import bound as standdown_bound
from .standdown import monitor as standdown_monitor
from . import kinds
from .facts import facts

log = logging.getLogger(__name__)

# Why a catch goal waits when the battle would keep its last balls (planning/throws.py).
NO_SPARE_BALL = decide.Failure(decide.NEEDS, 'needs ' + throws.spare_words(2))
# Why the Pokédex hunt waits when its battle would refuse nearly every copy it meets (hunt_refused).
CATCH_REFUSED = decide.Failure(decide.NOT_NOW, 'the PC would keep almost no copy it catches')
# The monitor table of refused hunts (stand_down_refused): each hunt key's stand-down time and the
# release.pc_digest of the PC it was refused on.
REFUSED_HUNTS = 'refused_hunts'


def weekday(mem):
    """The cartridge clock's day of the week, counted from Sunday."""
    return mem.byte('wCurDay') % 7


def time_of_day(mem):
    return ('morning', 'day', 'night')[min(2, mem.byte('wTimeOfDay'))]


def matching_time(value, current):
    return value in {'any', 'rare trees'} or current in value.split('/')


def clock_wait(policy, snapshot, mem, current_time):
    """What wanted work waits for on the cartridge clock, as in "Lapras waits for Friday", or None.

    The clock follows game time, so a weekday or time of day that is not here yet comes as fast as the
    run plays: one in-game day is about 5.2 million frames, 24 hours at 1x and well under an hour at Max.
    """
    from .contest import waiting_for_day
    wait = waiting_for_day(policy, snapshot, mem)
    if wait:
        return wait
    if wanted(policy, snapshot, LAPRAS) and weekday(mem) != FRIDAY:
        return 'Lapras waits for Friday'
    # Each (time, species) pair once, kept in the facts since the tables never change. The tables repeat a
    # pair about ten times, and on a deep Silver save walking every row took 8% of the run.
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


# Frames a clock wait is expected to last: half an in-game day, about 2.6 million frames.
CLOCK_FRAMES = 2600000


def waiting(policy, snapshot, mem, current_time):
    """The clock wait as the arbiter's passive candidate, or None when nothing waits on the clock.

    A wait accrues on any walk, so the arbiter never picks it and it holds nothing back. It is worth the
    catch it ends in. With every box full and nothing to release that catch has nowhere to go, so the
    wait is worth nothing then and is not named.
    """
    wait = clock_wait(policy, snapshot, mem, current_time)
    if not wait:
        return None
    from .ledger import catch_room
    value = values.NEW_ENTRY if catch_room(policy, snapshot, 'clock_wait') else 0.0
    return Candidate('clock_wait', Tier.PROGRESS, value, CLOCK_FRAMES, passive=True, goal=wait)


def named_wait(policy, snapshot, mem, current_time):
    """The clock wait worth naming in a label, or None."""
    return wait_name(waiting(policy, snapshot, mem, current_time))


def wait_name(candidate):
    """What the clock wait ``waiting`` gave waits for, or None when there is none or it is worth nothing."""
    return candidate.goal if candidate is not None and candidate.value > 0 else None


def named_on_ladder(policy):
    """The clock wait the last collection decision named (wait_name), or None. The emulator watches a named wait
    again after a game week (stalls.WAIT_FRAMES). A patrol that names none, as a finished adventure's, waits for a
    trade or a return that no clock brings."""
    return next((wait_name(offer) for offer in getattr(policy, 'ladder_offers', None) or ()
                 if offer.key == 'clock_wait'), None)


def waiting_label(snapshot, wait):
    """Say what the idle walk does and what it waits for, given the named clock wait or None."""
    doing = 'Walk the eggs to hatching' if any(mon.egg for mon in snapshot.party) else 'Walk the grass'
    if wait:
        return f'{doing} while {wait}'
    return f'{doing} until a trade or a return brings new collection work'


def while_waiting(policy, snapshot, mem, goal):
    """Name the clock wait in the label of the work that runs while it accrues, such as breeding,
    hatching and training. The wait itself is passive and never changes which goal runs."""
    if goal is None or mem is None or not hasattr(mem, 'byte'):
        return goal
    return labelled(goal, named_wait(policy, snapshot, mem, time_of_day(mem)))


def labelled(goal, wait):
    """``goal`` with the named clock wait in its label, or ``goal`` itself when nothing is named. Only the
    label changes, so a training goal keeps its kind and still fights its wild battles (planning/stance.py).

    A label names one wait, the current one. The give keeps the goal it started with for its last frames
    (training.giving), and that goal named its wait on an earlier decision, so the wait it named is replaced,
    never kept or named twice, and dropped once nothing is named.
    """
    if goal is None:
        return goal
    base = goal.label.split(' while ', 1)[0]
    label = f'{base} while {wait}' if wait else base
    return goal if label == goal.label else replace(goal, label=label)


def tree_score(x, y, trainer_id):
    # Facing tile coordinates include the four tile map border in cartridge RAM.
    x, y = x + 4, y + 4
    return ((x * y + x + y) // 5 - trainer_id) % 10


def encounter_points(policy, snapshot, mid, method, *, rare=False):
    """The tiles of ``mid`` where ``method`` meets wild Pokémon, as (x, y, face), kept in the policy's facts
    while the map's tiles, its smashed rocks and the trainer id hold. The tiles are a new list at each
    ask and the rocks a frozen copy, so nothing in the key is edited in place."""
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


def unown_letter(dvs):
    """Letter number, 1 for A to 26 for Z, from the two DV bytes (pret GetUnownLetter)."""
    first, second = dvs[0], dvs[1]
    value = ((first & 0x60) << 1) | ((first & 0x06) << 3) | ((second & 0x60) >> 3) | ((second & 0x06) >> 1)
    return value // 10 + 1


def unown_missing(policy, snapshot):
    """Unown letters the solved puzzles let appear but the Unown Pokédex still lacks."""
    if getattr(policy, 'memory', None) is None or 'wUnownDex' not in policy.data.symbols:
        return set()
    mem = Memory(policy.memory, policy.data)
    unlocked = mem.byte('wUnlockedUnowns')
    letters = {letter for bit, group in enumerate(UNOWN_SETS) if unlocked >> bit & 1 for letter in group}
    return letters - set(mem.read('wUnownDex', 26))


def held_counts(policy, snapshot):
    """Copies of each species in the party and every box, eggs aside.

    Planning asks for every encounter row on each step, so the count is kept in the facts until the
    party or a box changes.
    """
    return facts(policy).answer('held counts', (snapshot.party, snapshot.stored), lambda: Counter(
        mon.species for mon in snapshot.party + snapshot.stored if not mon.egg))


# Wild partners whose rare held item (the second item in the ROM's base data, 2% of encounters)
# is the one that evolves them over the cable. A cartridge has a single fixed King's Rock and
# Dragon Scale, so once those are spent a wild carrier is the only way left to Politoed,
# Slowking or Kingdra. Magnemite's Metal Coat is left out: it would have to move to Onix or Scyther.
ITEM_CARRIERS = {61: ('KINGS_ROCK', 186), 79: ('KINGS_ROCK', 199), 117: ('DRAGON_SCALE', 230)}
# A carrier hunt is expected to meet 1 / (chance * CARRIER_ITEM_ODDS) wild battles before one holds the
# item, so its search budget comes from that. Silver spent about a third of its frames on carrier hunts.
CARRIER_ITEM_ODDS = 0.02


def item_hunts(policy, snapshot):
    """Carrier species to catch for their held trade item, as {species: item}.

    A carrier is wanted while its evolution is missing here, or a peer asks for it and no copy
    is here to send, and neither the bag nor a stored partner already holds the item.

    The hunt asks this for each carrier it weighs, so the answer is kept in the policy's facts while the
    party, the boxes, the bag, the Pokédex and the demand hold. The regions are frozen and the demand
    goes in as a sorted copy, so nothing in the key is edited in place.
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
    """Decisions a hunt target is expected to take, from its encounter rate and the maps on the way.
    A carrier is searched for its held item, so only one battle in fifty with it counts."""
    odds = CARRIER_ITEM_ODDS if target['species'] in item_hunts(policy, snapshot) else 1.0
    return search_expected(target['chance'], maps, odds)


def catching(snapshot, species):
    """Whether a wild battle with ``species`` is on."""
    return getattr(snapshot, 'in_battle', 0) == 1 and getattr(snapshot, 'enemy_species', None) == species


def travelling(snapshot, row):
    """Whether a wild battle is on away from the map a hunt searches."""
    here = getattr(snapshot, 'map', None)
    return getattr(snapshot, 'in_battle', 0) == 1 and here is not None and here != row.get('map', here)


def observe_search(policy, snapshot):
    """Count each decision a hunt spends searching against its species at its site (standdown.hunt_count), the
    site its budget is priced for, across target restarts there.

    The search counted is the running one (postgame.running_search): a postgame search whose goal holds
    the plan, else the Pokédex hunt's target. A target kept while training, storage or another errand
    runs first costs nothing. A better-DV hunt
    makes progress with each new copy it catches. The species stands down once its budget runs out.
    The battle with the species itself is the catch, not the search, so it costs nothing either: a
    strong Pokémon at full health can take a dozen balls, more than the whole search was expected to
    take. A carrier's battles are still counted, since most of them hold no item and are the search.
    A wild battle on the way to the hunt's map costs nothing too. A Gold hunt fishing for Goldeen in
    Silver Cave Room 2 went back through Room 1 after each trip to the PC, and its cave battles there
    spent the whole budget, so the hunt stood down with its species biting at 70%.

    A read that spends also charges the PlayClock frames since the last read, at most READ_FRAMES, to the
    running goal's key with its pace (pace) and its record (policy.charged), as Red,
    Blue and Yellow's Collection.charged does, for invariants.spare. A target spare marked capped stands
    down as one out of budget does. A capped postgame search is done (kinds.Activity.done).
    """
    previous, policy.search_clock = getattr(policy, 'search_clock', None), policy.clock
    frames = 0 if previous is None else max(0, min(READ_FRAMES, policy.clock - previous))
    policy.charged = None
    goal = getattr(policy, 'goal', None)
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
            # A healthy hunt waits the base time, as one that made progress does. It stands down once: each
            # step its goal still runs reads it again, and each new stand-down time counts toward goal_flap.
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
    if travelling(snapshot, row):
        return
    if activity['kind'] == 'quality' and not catching(snapshot, activity['species']):
        caught = activity.get('caught', 0)
        events = ('catch',) if caught > activity.get('counted', 0) else ()
        activity['counted'] = caught
        expected = activity.get('expected') or search_expected(row.get('chance', 10))
        spend(policy, hunt_key(activity['species']), expected, events, progressed=caught > 0,
              count=hunt_count(activity['species'], row))
        charge(policy, frames, 'quality', pace(row), activity)
    elif activity['kind'] == 'shiny':
        # A shiny search is for any wild battle on its map, so each one met is its progress. It stands
        # down only when its map stops giving battles, as when its grass cannot be reached.
        from ..planning.progress import encounters
        met = activity.get('encounters', 0)
        events = encounters(activity.get('counted', 0), met)
        activity['counted'] = met
        spend(policy, f'shiny:{activity["row"]["map"]}', search_expected(100, activity.get('maps', 0)), events,
              progressed=met > 0)
        charge(policy, frames, 'shiny', pace(row), activity)


def charge(policy, frames, key, pace, record):
    """Charge ``frames`` of a search read to the goal ``key``, whose ``pace`` is the frames from one wild
    battle on its map to the next, for invariants.spare. The key is the one the goal watch holds
    (standdown.goal_key)."""
    if frames:
        policy.charged = (frames, key, pace, record)


def pace(row):
    """The frames a search of the encounter ``row`` expects from one wild battle on its map to the next, for
    the goal watch's gap test (progress_events.GoalWatch.healthy): its method's figure in cost.GEN2_PACE, the
    one owner, where each figure's count and source are kept. A row with no method, such as a shiny session's
    walk, takes FRAMES_PER_BATTLE."""
    return GEN2_PACE.get(row.get('method'), FRAMES_PER_BATTLE)


PEER_STORE = 'peer_store'
# PC visits a peer-store trip may take before it stands down.
PEER_STORE_OPS = 8


def peer_store_slots(policy, snapshot, *, trainee=True):
    """Party slots holding a Pokémon to box so a peer can be offered it, best choice first.

    Gen II offers only boxed Pokémon, so a stone evolution made for a peer, or a trade-evolved or
    peer-requested arrival, can sit in the party for good and never reach the peer. The lead, the
    trainee, the Exp. Share holder, plan partners and a member that keeps a field move stay (see
    hatch_spares). A trained, shiny or perfect partner stays too, since it would not be offered.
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
        if ((demand.get(mon.species) or mon.species in trade_targets(policy.data))
                and sum(mon.stat_exp) < 20000 and not is_shiny(record) and not is_perfect(record)):
            result.append(slot)
    return result


_TRADE_TARGETS = {}


def trade_targets(data):
    """Species that only evolve over the cable. The cache keys on the data itself, not its game name,
    so a second load of the same game reads its own species. The entry holds the data, so its id is not
    reused while cached."""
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
        box = next((i for i, count in enumerate(snapshot.box_counts) if count < 20), None)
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
    """Whether this adventure wants a copy of ``species`` for itself: a missing entry, a plan's
    missing prerequisite, a missing Unown letter or a carrier of a trade item."""
    return (own_rule(policy, snapshot, species)
            or species in policy.collection.get('prerequisites', ()) and not held_counts(policy, snapshot)[species])


def own_rule(policy, snapshot, species):
    """Whether a copy of ``species`` is wanted for a reason its DVs cannot change: a missing entry, a
    missing Unown letter or a carrier of a trade item. Only a carrier species asks item_hunts, which scans
    the party and every box."""
    return (species not in snapshot.owned
            or species == UNOWN and bool(unown_missing(policy, snapshot))
            or species in ITEM_CARRIERS and species in item_hunts(policy, snapshot))


def hunt_refused(policy, snapshot, species, keeps=None):
    """Whether the battle would refuse nearly every copy of ``species`` a hunt meets: no rule of its own
    keeps one, and the battle's catch rule keeps under release.REFUSED_BELOW of the wild copies
    (release.keeps_share). Whether the Pokédex hunt opens (hunt_wanted), its price, its block and its drop
    all read this, so none of them goes for a catch the battle would refuse. ``keeps`` is a hunt scan's
    release.hunt_keeps."""
    from .release import REFUSED_BELOW, keeps_share
    return not own_rule(policy, snapshot, species) and not (
        keeps(species, REFUSED_BELOW) if keeps else keeps_share(policy, snapshot, species))


def stand_down_refused(policy, snapshot, species):
    """Stand a refused hunt down (hunt_refused) and keep the PC it was refused on, both in the monitor
    tables, which a stall reload keeps. A target the reload brings back is dropped again."""
    from .release import pc_digest
    key = hunt_key(species)
    stand_down(policy, key)
    tracker = standdown_monitor(policy)
    tracker.rows(REFUSED_HUNTS)[key] = [tracker.since(key), pc_digest(policy, snapshot)]


def lift_refusals(policy, snapshot):
    """Forget each refused hunt's stand-down once the PC it was refused on changes and the battle would keep
    its catch (hunt_refused). A change that leaves the copy refused, such as a trainee's new level, keeps
    the wait and is asked about once. Lifted then, a target whose drop had not landed was refused and stood
    down again in the same decision. A row whose key stood down again for another reason, or whose wait ran
    out, is dropped and lifts nothing."""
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
    """Whether a linked adventure misses ``species`` and the PC keeps one more copy of it whatever its
    rank (copies_short), so the battle keeps every copy the hunt meets. ``short`` gives copies_short's
    answer, for a caller that asks about each species of one snapshot (hunt_wanted)."""
    if not policy.demand.get(species):
        return False
    return (short() if short else copies_short(policy, snapshot))(species) > 0


def copies_short(policy, snapshot):
    """How many more copies of a species the PC keeps whatever their rank (pcvalue.Rating.short).

    It reads only the copies held, the Pokédex and the demand, so it is kept in the facts while those
    hold, keyed as item_hunts keys its answer. The rating's own key also reads the trade settings, the
    League marks, the owner's requests and the Favor setting from the store. On a deep Gold save the
    Pokédex hunt and the contest ask for about 54 species in each decision that weighs a hunt, and
    building that key on each ask took 13 of 47 seconds of decisions."""
    from .release import release_rated
    demand = policy.demand
    inputs = (snapshot.party, snapshot.stored, getattr(snapshot, 'owned', ()), tuple(sorted(demand.items())))
    rated = lambda: policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)  # noqa: E731
    return facts(policy).answer('copies short', inputs, lambda: rated().short)


def hunt_wanted(policy, snapshot):
    """``wanted`` for the Pokédex hunt, as a function of the species. A copy only linked adventures ask
    for is hunted while the battle would keep the worst copy the hunt may meet (release.keeps_worst_copy).
    Once copies kept for trade filled the boxes, each such catch released another kept copy, and that
    copy's own hunt opened next. A Crystal run caught and released Slowpoke, Weedle and Goldeen twice
    each that way in under an hour. A copy the adventure wants for itself is hunted unless the battle
    would refuse nearly every one (hunt_refused). The PC is rated only when such a copy comes up. Each
    species is answered once, though the encounter table lists most of them on many rows, and one
    release.hunt_keeps serves them all. A refused copy is noted for the floor check (floored)."""
    from .release import hunt_keeps
    keeps = hunt_keeps(policy, snapshot)

    @cache
    def short():
        return copies_short(policy, snapshot)

    @cache
    def hunted(species):
        own = own_wanted(policy, snapshot, species)
        refused = own and hunt_refused(policy, snapshot, species, keeps)
        if own and not refused or peer_wanted(policy, snapshot, species, short) and keeps(species):
            return True
        if refused:
            floored(policy, species)
        return False
    return hunted


def floored(policy, species):
    """Note that the floor (release.REFUSED_BELOW) refused the hunt for ``species`` in this decision, which
    the decision's floor check prices against its pick (floor_check)."""
    noted = getattr(policy, 'floored', None)
    if noted is not None:
        noted.add(species)


def floor_check(policy, snapshot, pick, pinned, current_time):
    """Log values.FLOOR_LINE and add one to the floor's count for each hunt the floor refused in this
    decision (floored) whose price the arbiter would order ahead of ``pick``, with the manager's ``pinned``
    key. With no pick, any value counts. A species is logged once per PC the floor read (release.pc_digest).

    The refused hunt is priced as hunt_price prices a repeat, at the best encounter rate the table has for
    it now. A hunt the battle keeps no share of on the ladder (hunt_share) is worth nothing, so it is not
    asked again on that PC."""
    noted, policy.floored = getattr(policy, 'floored', None), set()
    if not noted:
        return
    from .postgame import best_tail
    from .release import pc_digest
    logged = getattr(policy, 'floor_logged', None)
    if logged is None:
        logged = policy.floor_logged = set()
    digest = pc_digest(policy, snapshot)
    for species in sorted(noted):
        if (species, digest) in logged:
            continue
        chance, rate = hunt_share(policy, snapshot, species), best_rate(policy, species, current_time)
        if not chance or not rate:
            logged.add((species, digest))
            continue
        per = target_expected(policy, snapshot, {'species': species, 'chance': rate})
        tries = standdown_bound(per) / per
        value = values.hunt_catch(best_tail(policy.data, snapshot, species), chance, tries)
        option = Candidate(f'hunt:{hunt_key(species)}', Tier.PROGRESS, value, per * DECISION_FRAMES)
        if value <= 0 or pick is not None and arbiter.rank([option, pick.candidate], pinned)[0] is not option:
            continue
        logged.add((species, digest))
        log.info(values.FLOOR_LINE.format(floor='REFUSED_BELOW', species=species_name(policy, species), p=chance,
                                          F=values.full_chance(chance, tries), v=value, f=option.expected_frames))
        count = getattr(policy, 'floor_refused', None)
        if count is not None:
            count('REFUSED_BELOW')


def best_rate(policy, species, current_time):
    """The best encounter rate in percent the table gives ``species`` at ``current_time``, summed over the
    rows of one map and method as the hunt's draw sums them, or 0. Each answer is kept until the time of
    day changes."""
    kept = facts(policy).answer('best rate', current_time, dict)
    if species not in kept:
        rates = Counter()
        for row in policy.data.encounters:
            if row['species'] == species and matching_time(row['time'], current_time):
                rates[row['map'], row['method'], row['time'] == 'rare trees'] += row['chance']
        kept[species] = max(rates.values(), default=0)
    return kept[species]


def species_name(policy, species):
    """The name of ``species``, or its number when the data has none."""
    return getattr(policy.data, 'species', {}).get(species, {}).get('name', species)


def hunt_noted(policy, pick):
    """Log values.PICK_LINE when ``pick`` runs a Pokédex hunt that is a repeat, or a better-DV hunt, whose
    price kept its pass chance and F (hunt_price, postgame.choose), once each time the hunt or its terms
    change. A new entry's hunt (chance 1) is not logged."""
    if pick.source == 'hunt':
        kind, record = 'hunt', policy.collection.get('target')
    elif pick.source == 'postgame':
        from .postgame import state as postgame_state
        kind, record = 'quality', postgame_state(policy).get('activity')
        record = record if record and record.get('kind') == 'quality' else None
    else:
        return
    if not record or record.get('hunt_chance', 1) >= 1:
        return
    method = (record.get('row') or record).get('method')
    noted = (kind, record['species'], method, record['hunt_chance'], record['hunt_F'])
    if noted != getattr(policy, 'hunt_noted', None):
        policy.hunt_noted = noted
        log.info(values.PICK_LINE.format(kind=kind, species=species_name(policy, record['species']), method=method,
                                         p=record['hunt_chance'], F=record['hunt_F']))


def throw_signature(snapshot):
    """What can change a throw's odds: the party's species and moves and the kinds of ball held."""
    party = sorted((mon.species, tuple(sorted(move for move in mon.moves if move))) for mon in snapshot.party if not mon.egg)
    return repr((party, sorted(item for item, count in snapshot.pockets['balls'] if count)))


def defer(policy, snapshot, species):
    """Leave ``species`` uncaught until the party or the ball pocket changes (planning.throws)."""
    policy.collection.setdefault('deferred', {})[str(species)] = throw_signature(snapshot)


def deferred(policy, snapshot, species):
    """Whether a catch of ``species`` waits for a new move, member or ball, so no hunt goes for it."""
    return policy.collection.get('deferred', {}).get(str(species)) == throw_signature(snapshot)


def lapras(policy, snapshot, mem, Goal):
    """Meet the Union Cave Lapras, which surfaces on Fridays until the day's battle sets its flag."""
    if (not wanted(policy, snapshot, LAPRAS) or weekday(mem) != FRIDAY
            or mem.byte('wDailyFlags2') & 2 or not snapshot.badges & 8
            or not snapshot.event('EVENT_GOT_HM03_SURF') or not snapshot.can_catch):
        policy.collection.pop('lapras', None)
        return None
    # Give up for the day if the meeting never happens, so other Friday work still gets done.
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
    """Find breeding and evolution partners that were collected but later traded away.

    Called several times per step, so the answer is kept in the facts until the dex or a held copy
    changes. Callers only read it.
    """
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
        # Ditto stays even after the Pokédex is full. It is the Day Care partner for every gift and
        # static that has no wild source, and for genderless families like Magnemite and Staryu.
        needed.add(132)
    return needed


def league_run(policy, snapshot):
    """A postgame League run and the team that would take it, as the oracle reads them (planning/league.run)."""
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
    """The stand-down that keeps a trainee out of League runs after a run it was in failed.

    The monitor keeps it, so the reload to the League entry save, which rewinds the run's own records
    and the loss it noted, leaves it in place.
    """
    return 'league:' + train_key(identity)


def league_trainees(policy, snapshot):
    """The training project's trainee, in the party or a box, below the lowest level the League's lineup
    fields (planning/league.run), with its identity. A list of at most one.

    A boxed trainee counts too. A Gold run left its level 25 Poliwhirl in a box and took a level 100
    Typhlosion with weak partners to the Elite Four for prize money, where the Typhlosion ran out of
    attacks. A trainee at the lineup's lowest level joins the team and adds the depth the oracle asks
    for after a loss.
    """
    from .training import find
    project = getattr(policy, 'collection', {}).get('training') or {}
    want = project.get('identity')
    if want is None:
        return []
    low = league_run(policy, snapshot)[0].low or 0
    mon = find(snapshot.party + snapshot.stored, want, project.get('species'))
    return [(mon, want)] if mon is not None and mon.level < low else []


def trainee_out(policy, snapshot):
    """Whether a trainee a failed League run took in still stands down from League runs."""
    return any(standing_down(policy, league_key(want)) for _, want in league_trainees(policy, snapshot))


def league_closed(policy, snapshot):
    """Whether a postgame League run may not start, or go on from outside the League: the oracle's Train
    verdict (league_verdict), or a trainee a failed run took in that is still below the lineup's lowest level."""
    return league_verdict(policy, snapshot) is not None or trainee_out(policy, snapshot)


def funding_closed(policy, snapshot):
    """Whether a League run for prize money may not start, or go on from outside the League.

    A funding run is for money the work needs, not for a ready team, so the oracle stops one only after
    a run lost (``league_lost``). A Gold run took a level 100 Typhlosion and a level 22 trainee to the
    Elite Four for prize money, lost, and restarted from the entry save again and again. The trainee
    such a run took in stays out until it reaches the lineup's lowest level.
    """
    if policy.collection.get('league_lost') is not None and league_closed(policy, snapshot):
        return True
    return trainee_out(policy, snapshot)


def league_restarted(policy, snapshot):
    """Stand down from League runs the trainee the run under way took in, after a reload restarted
    the run from its entry save. ``snapshot`` is the game before the reload. True when one stood down."""
    trainees = league_trainees(policy, snapshot)
    for _, want in trainees:
        stand_down(policy, league_key(want))
    return bool(trainees)


def lose_league(policy, snapshot):
    """End the League run under way as lost: the oracle counts the loss (``league_lost``), and the
    trainee the run took in stands down from League runs."""
    state = policy.collection
    for key in ('league_loop', 'funding', 'league_entered'):
        state.pop(key, None)
    state['league_lost'] = league_run(policy, snapshot)[1].depth
    league_restarted(policy, snapshot)


def league_funding(policy, snapshot, Goal, *, again=False):
    """Run the Elite Four again for prize money, ending with a Hall of Fame entry.

    ``again`` is the postgame loop of a run with nothing else left, which challenges the League for
    its own sake rather than for money.
    """
    if not policy.in_league(snapshot):
        if snapshot.event('EVENT_WILLS_ROOM_ENTRANCE_CLOSED'):
            return Goal('funds_arrive', 'Return to the League reception', 'INDIGO_PLATEAU_POKECENTER_1F', 17, 10)
        label = ('Challenge the Elite Four again for another Hall of Fame entry' if again
                 else 'Challenge the League to fund the next expedition')
        return policy.person(snapshot, 'funds_will', label, 'WILLS_ROOM', 'WillScript_Battle')
    for trainer, room in [('WILL', 'WILLS'), ('KOGA', 'KOGAS'), ('BRUNO', 'BRUNOS'), ('KAREN', 'KARENS')]:
        if not snapshot.event(f'EVENT_BEAT_ELITE_4_{trainer}'):
            return policy.person(snapshot, 'funds_' + trainer.lower(), 'Continue the League expedition',
                                 room + '_ROOM', trainer.title() + 'Script_Battle')
    if not snapshot.event('EVENT_BEAT_CHAMPION_LANCE'):
        return policy.person(snapshot, 'funds_lance', 'Challenge Champion Lance again', 'LANCES_ROOM', 'LancesRoomLanceScript')
    return Goal('funds_champion', 'Record another League victory', 'HALL_OF_FAME', 4, 7)


def call_off_league(policy):
    """Treat the postgame League run under way as lost, so the team prepares before the next.

    The guards call this after restarting the same attempt from the entry save again and again. The
    entry save was taken before the run went in, so this marks it entered and the League loop then
    sees a team outside the League without its Hall of Fame entry, as after a black out. A run for
    prize money (``funding``) is called off the same way.
    """
    if not league_run_under_way(policy):
        return False
    policy.collection['league_entered'] = True
    return True


def league_run_under_way(policy):
    """Whether a postgame League run is under way, a repeat run or one for prize money, so one can be called off."""
    state = policy.collection
    return state.get('league_loop') is not None or state.get('funding') is not None


def league_loop(policy, snapshot, Goal):
    """The next step of a postgame League run under way, or None once it is over or called off."""
    state = policy.collection
    loop = state.get('league_loop')
    if loop is not None and snapshot.hall_of_fame_count >= loop:
        state.pop('league_loop', None)
        state.pop('league_entered', None)
        state.pop('league_lost', None)
    elif loop is not None and not policy.in_league(snapshot) and state.get('league_entered'):
        # Leaving the League without its Hall of Fame entry means the team blacked out. A live Crystal
        # run took one level 71 Poliwhirl and its trainees back to Lance every twenty minutes and lost
        # each time, so the next run waits for the team to grow.
        lose_league(policy, snapshot)
    elif loop is not None and not policy.in_league(snapshot) and league_closed(policy, snapshot):
        # A postgame run is optional, so a team too weak to finish it trains instead of trying.
        state.pop('league_loop', None)
    elif loop is not None:
        # A postgame League run, once started, finishes with its Hall of Fame entry before new work.
        if policy.in_league(snapshot):
            state['league_entered'] = True
        return league_funding(policy, snapshot, Goal, again=True)
    return None


# Frames of one map crossed on the way to a rung's goal, about thirty steps.
MAP_FRAMES = 30 * FRAMES_PER_TILE
# Frames a rung's work takes once its walk is over. A short errand is a talk, a gift, a pickup or a
# purchase, as Gen I prices it (policies/strategic.py).
ERRAND_FRAMES = 3000
# A static or returned legend's battle and catch.
LEGEND_FRAMES = 6000
# A Ruins of Alph puzzle, a Celebi shrine visit, a Day Care pairing or a Game Corner prize.
ACTIVITY_FRAMES = 12000
# A Bug-Catching Contest, twenty minutes of the park.
CONTEST_FRAMES = 30000
# A wait by the phone for a stone trainer's call, at 3600 frames a game minute. A call comes about
# every 25 game minutes, after the 20 minute timer and its retries, and it rings on any walk with
# service too.
PHONE_WAIT_FRAMES = 25 * 3600
# Training toward an evolution, as Gen I prices it (policies/collection.py EXPECTED_FRAMES).
EVOLVE_FRAMES = 60000
# A League run of five rooms, about thirty battles.
LEAGUE_FRAMES = 30 * FRAMES_PER_BATTLE
# A Battle Tower challenge with its preparation: seven battles, the trip to Olivine and the team swap.
TOWER_FRAMES = 60000
# Frames lost by leaving the rung under way for another: the walk back to it and the steps it took.
INTERRUPT_FRAMES = 2 * ERRAND_FRAMES
# A map the route search cannot reach counts as this many maps away.
FAR_MAPS = 50
# Setup steps a trip may start before the trip itself starts (policy/state.py Goal.trip). At this many, the
# trip's setups stand down, so another trip runs (count_setup). Twice the most a healthy trip takes: three
# starts when it waits for balls and its sleeper waits in the PC (the ball buy, the withdraw, then the lead).
# Measured over 41 Gen II replays (batch six raw pr4-setup-limit.txt): 10 trips started after setups, the
# highest count was 2 and none stood down. A step costs 7,904 to 18,062 frames. Revisit only if a hosted log
# shows a trip reaching count 4 or more.
SETUP_LIMIT = 6
# Goals that accrue on any walk, which the arbiter never picks. The Day Care counts the steps of any
# walk, so pacing Goldenrod for its egg runs only when no other rung has work.
PASSIVE = frozenset(('collection_hatch',))
_MISSING = object()


def _slots(policy):
    """The state a rung's build may write: the collection's fields, the stand-downs and spent budgets, the
    menu task and the milestones."""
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
    """The entries a build set, or removed with _MISSING, in a table other rungs write as well: a monitor
    table or the milestones. They land one by one, so what another rung wrote there since stays."""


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
    """Put back every slot ``_save`` took."""
    now = _slots(policy)
    for slot in set(now) | set(saved):
        value = saved.get(slot, _MISSING)
        if _differs(slot, now.get(slot, _MISSING), value):
            _set(policy, slot, value)


def draft(policy, build):
    """Run ``build`` and take its writes back. Returns what ``build`` gave and its writes, each slot's new
    value or _MISSING for a slot it removed, which ``write`` lands.

    A build replaces a value it changes and never edits one the state held before it (tests/conftest.py
    checks this), so a one-level copy puts the old state back exactly. A collection field is written when
    it holds another object, and so is the menu task. A monitor table or the milestones, which a build adds
    to in place, are written when they no longer equal their copy, as the entries that changed, so a
    stand-down another rung landed after the build stays. A goal or menu task that holds an object
    the build wrote holds the one ``write`` lands. A build that fails puts nothing back.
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
                # A table the build made, as the monitor makes one when it is first read, is new entries too.
                table = kind == 'monitor' and isinstance(value, dict) and (old is _MISSING or isinstance(old, dict))
                writes[kind, key] = _entries(value, {} if old is _MISSING else old) if table else value
                undo[kind, key] = old
    if getattr(policy, 'menu', None) is not menu:
        writes['menu'], undo['menu'] = policy.menu, menu
    if (value := getattr(policy, 'completed', None)) != completed:
        # The milestones dict is cleared in place when it is put back, so its writes are its changed entries.
        both = isinstance(value, dict) and isinstance(completed, dict)
        writes['completed'], undo['completed'] = _entries(value, completed) if both else value, completed
    write(policy, undo)
    return result, writes


def write(policy, writes):
    """Land the writes a ``draft`` took."""
    for slot, value in writes.items():
        _set(policy, slot, value)


def stand_downs(writes):
    """The writes of a draft's ``writes`` that set a key aside or let one go: every monitor entry of each
    key whose stand-down the build changed, its count, failure and rows too."""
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

    Each rung's build runs in a draft, so it writes nothing, and offers its goal with its tier, worth and
    frames and a commit that lands its writes only when it is picked. A rung that offers nothing, as when
    it stands down, lands its writes at once, since they record what it saw. So does a passive goal, such
    as the Day Care walk, which runs on any walk and only when no rung has active work. A stand-down any
    build writes lands at once too, whether its goal is picked, passed over or blocked. A rung whose best
    tier cannot beat the best offer so far is not asked.
    """

    def __init__(self, policy, snapshot):
        self.policy, self.snapshot = policy, snapshot
        self.offers = []
        # Every rung's candidate, the passive and the colliding ones too, for the survey and the catalogue.
        self.candidates, self.passive = [], []
        self.stopped = False
        # The ladder's record, the rung the last decision picked, which any other rung pays INTERRUPT_FRAMES
        # to cut into. A checkpoint keeps it, so the first decision after a load still charges the cut.
        self.running = getattr(policy, 'ladder_record', None)
        # The next activity a manager set (planning/pin.py). Its rung is asked even below the best tier so
        # far, since the pinned lane ranks it first, and passes the same checks as any other rung.
        self.pin = getattr(policy, 'pin', None)
        self.pin_rung = self.pin.key.split(':', 1)[0] if self.pin else None
        # The key of the offer that is the pinned goal, which the decision ranks in the pinned lane.
        self.pinned_key = None
        # Why the pinned goal cannot run in this decision, a Failure from planning/decide.py.
        self.pin_parked = None
        # A survey asks every rung, for the goal list a manager picks from, and changes nothing.
        self.survey = getattr(policy, 'ladder_survey', False)
        self.asked, self.labels = set(), {}
        # The shop's answers to the hunts with no ball it was asked about (unarmed).
        self.restocks = {}
        # In a survey, the goals a rung left out for now, each (key, title, Failure), for the catalogue.
        self.skipped = []

    def pinned(self, key):
        """Whether the candidate ``key`` is the pinned goal. A pin on a rung that stood down names the
        rung alone, so any goal that rung offers is the pinned one."""
        if self.pin is None:
            return False
        return key == self.pin.key or ':' not in self.pin.key and key.split(':', 1)[0] == self.pin_rung

    def best(self):
        """The best offer's candidate so far, or None."""
        ranked = arbiter.rank([offered.candidate for offered in self.offers], self.pinned_key)
        return ranked[0] if ranked else None

    def decision(self):
        return decide.decide(self.offers, self.pinned_key)

    def travel(self, goal):
        """Frames of the walk to ``goal``'s map, by the maps on the way. A setup step's walk goes on from its
        map to its trip's (policy/state.py Goal.trip)."""
        trip = getattr(goal, 'trip', None)
        frames = self.walk(self.snapshot, goal)
        if trip is None:
            return frames
        start = self.policy.data.map_ids.get(goal.map_name)
        return frames + self.walk(self.snapshot if start in (None, self.snapshot.map) else replace(self.snapshot, map=start), trip)

    def walk(self, snapshot, goal):
        """Frames of the walk from ``snapshot``'s map to ``goal``'s."""
        mid = self.policy.data.map_ids.get(goal.map_name)
        walk = getattr(getattr(self.policy, 'nav', None), 'walk', None)
        if mid is None or walk is None or mid == snapshot.map:
            return 0
        path = walk(snapshot, mid)
        return MAP_FRAMES * (len(path) if path is not None else FAR_MAPS)

    def unarmed(self, name, goal):
        """The Failure of a rung whose goal goes out to catch with no ball it may throw (ledger.empty_hunt), or
        None while the shop errand offers a trip that buys some (errands.Shop.restocks). Only such a goal asks
        the shop, as its rung would run, since the phase and the goal decide what the shop buys. Rungs that
        would ask alike share the answer."""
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

    def offer(self, name, tier, value, work, build, price=None, blocked=None):
        """Ask rung ``name``, whose best tier is ``tier``. ``build`` gives its goal or None. ``price``,
        given the goal, gives its tier, value and frames of work if they differ from ``tier``, ``value``
        and ``work``. ``blocked``, given the goal,
        gives the Failure that keeps it from starting, or None. A blocked goal is not offered, its build
        writes only its stand-downs, and a pin on it waits with the reason."""
        if self.stopped:
            return
        best = self.best()
        if best is not None and arbiter.ahead(best, tier) and not self.survey and name != self.pin_rung:
            return
        if self.policy.monitor_tables.get(STOOD_DOWN) and standing_down(self.policy, rung_key(name)):
            # The watchdog gave up on this rung after its reloads did not help (emulator.py). A pin on it
            # waits, and says why.
            if name == self.pin_rung:
                self.pin_parked = decide.STOOD_DOWN
            if self.survey:
                kind = standdown_monitor(self.policy).failure(rung_key(name), self.policy.clock)
                self.skipped.append((name, RUNGS.get(name, name).capitalize(), decide.FAILURES.get(kind, decide.STOOD_DOWN)))
            return
        self.asked.add(name)

        def built():
            # A price and a block read what the build wrote, such as the hunt's new target, so they run in
            # the draft.
            goal = build()
            if goal is None:
                return None, None, None
            priced = None if price is None else price(goal)
            return goal, priced, (None if blocked is None else blocked(goal)) or self.unarmed(name, goal)
        (goal, priced, failure), writes = draft(self.policy, built)
        # A build that stood one source down and offered the next lost the stand-down when its goal was
        # not picked, and stood the source down again at the next decision.
        write(self.policy, stand_downs(writes))
        waiting = getattr(self.policy, 'no_route_waiting', None)
        if goal is not None and failure is None and waiting is not None and waiting(goal):
            # The walk to this goal found no route lately (policy.no_route), so another rung runs first.
            failure = decide.NO_ROUTE
        trip = getattr(goal, 'trip', None)
        if trip is not None and failure is None and standing_down(self.policy, setup_key(f'{name}:{trip.key}')):
            # The trip's setups started SETUP_LIMIT times with no trip (count_setup), so another trip runs.
            failure = decide.STOOD_DOWN
        if failure is not None:
            # A parked setup step is listed and matched under its trip's key, the key it is offered under once
            # it can run, so a pin set on it then starts.
            key = f'{name}:{(trip or goal).key}'
            if self.pinned(key):
                self.pin_parked = failure
            if self.survey:
                self.skipped.append((key, goal.label, failure))
            return
        if goal is None:
            # A rung that offers nothing but asks for League prize money, as the Game Corner prize
            # partner does, ends the rungs: the League run starts in this decision.
            funding = self.policy.collection.get('funding')
            write(self.policy, writes)
            self.stopped = funding is None and self.policy.collection.get('funding') is not None
            return
        if priced is not None:
            tier, value, work = priced
        interrupt = INTERRUPT_FRAMES if self.running is not None and name != self.running else 0.0
        # A setup step is the first step of its trip, so it is offered under the trip's key and priced as the
        # trip with the walk to the step on top.
        candidate = Candidate(f'{name}:{(trip or goal).key}', tier, value, work + self.travel(goal),
                              passive=goal.key in PASSIVE, interrupt_frames=interrupt, goal=name)
        self.candidates.append(candidate)
        self.labels[candidate.key] = goal.label
        if candidate.passive:
            write(self.policy, writes)
            self.passive.append((name, goal))
            return
        if self.pinned(candidate.key):
            self.pinned_key = candidate.key
        from .pipeline import offer
        offered = offer('rung', goal, candidate, source=name, commit=partial(write, self.policy, writes))
        # Two rungs that offer one goal are one offer, the better of the two.
        earlier = next((other for other in self.offers if other.key == offered.key), None)
        if earlier is not None:
            if arbiter.rank([earlier.candidate, candidate], self.pinned_key)[0] is earlier.candidate:
                return
            self.offers.remove(earlier)
        self.offers.append(offered)

    def settle(self, pick):
        """Start, end or drop the manager's pin once the decision has weighed the rungs.

        The pin starts when the decision picks its key and ends, done or not, when a later decision picks
        something else. A run that ends because its goal was parked is journaled with the reason. A pin
        whose goal is parked before it starts, because its rung stood down or its walk found no route
        lately, waits with the reason, which the API state carries. A pin whose rung was asked and offered
        another goal or none cannot run now, so it is dropped with a journal entry. A pin that lost only to
        upkeep waits for the next decision. A pin on a rung that stood down takes the key of the goal that
        rung starts.
        """
        policy = self.policy
        if self.pin is None or self.survey:
            return
        # A new pin, since ``undone`` puts the old one back after a question asked outside a decision.
        policy.pin = current = replace(self.pin, parked=self.pin_parked)
        key = None if pick is None else pick.candidate.key
        if key is not None and self.pinned(key):
            current.key, current.started = key, True
        elif current.started:
            policy.pin = None
            if current.parked:
                pin_events(policy).append(pin.gave_up(current.label, current.parked))
        elif current.parked:
            return
        elif self.pin_rung in self.asked and not any(self.pinned(c.key) for c in self.candidates):
            policy.pin = None
            pin_events(policy).append(pin.gave_up(current.label, pin.UNAVAILABLE))


def box_switch(policy, snapshot):
    """The box the collection switches to before the active box runs out (release.switch_box), or None.
    Only the postgame collection makes the early switch, and never in the League."""
    if 'red' not in getattr(policy, 'completed', {}) or policy.in_league(snapshot):
        return None
    from .release import switch_box
    return switch_box(snapshot)


def holds(policy, snapshot, mem, Goal):
    """The goal of an activity under way, or of a failed precondition, which no rung cuts into.

    A started contest, Tower challenge, League funding run or postgame League run finishes first, since
    leaving it loses what it has done. With no ball pocket that can catch, every catch waits for a box,
    and a full party switches boxes before the active one runs out (box_switch).
    """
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
    if (not snapshot.can_catch or box_switch(policy, snapshot) is not None) and not policy.in_league(snapshot):
        if any(count < 20 for count in snapshot.box_counts):
            goal = policy.storage_goal(snapshot)
            # A box change between other work keeps the lead it finds (Goal.lead).
            return replace(goal, key='collection_box', label='Make room for new catches', lead='keep')
    if state.get('funding') is not None:
        goal = funding_run(policy, snapshot, Goal)
        if state.get('funding') is not None:
            return goal
    return league_loop(policy, snapshot, Goal)


def funding_run(policy, snapshot, Goal):
    """The next step of the League run for prize money under way, or None once it is over, lost or
    closed (funding_closed). ``funding`` is left set while the run goes on."""
    state = policy.collection
    funding = state.get('funding')
    if funding is None:
        return None
    if snapshot.hall_of_fame_count >= funding:
        state.pop('funding', None)
        state.pop('league_entered', None)
        state.pop('league_lost', None)
    elif not policy.in_league(snapshot) and state.get('league_entered'):
        # Out of the League without its Hall of Fame entry: the team blacked out, or the run was called
        # off after it restarted from the entry save (call_off_league). It is lost, as a League loop's is.
        lose_league(policy, snapshot)
    elif not policy.in_league(snapshot) and funding_closed(policy, snapshot):
        state.pop('funding', None)
    else:
        if policy.in_league(snapshot):
            state['league_entered'] = True
        return league_funding(policy, snapshot, Goal)
    return None


def count_setup(policy, pick):
    """Count a setup step the pick starts against its trip (policy/state.py Goal.trip), and stand the trip's
    setups down once SETUP_LIMIT started with no trip. A step picked again in the next decision goes on, so
    it counts once, and any other pick in between makes it a new start.

    A trip is a goal that a counted setup prepared, so its start clears every setup count: the setups before
    it were the run at work, as when roaming beasts came onto near routes between Ho-Oh's lead steps (Silver,
    Dec 13) and each beast's trip was made. A goal that is no such trip, as a release visit, clears nothing.

    Two setups that undo each other, as two returns' leads did when each was priced apart from its trip,
    flip the party with no trip started, and a party swap resets the stuck clocks, so no other guard sees it.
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
    """The goal holds() gives, unless a park set it aside after it stalled (emulator._park), so the rungs run
    until its stand-down runs out."""
    goal = holds(policy, snapshot, mem, Goal)
    if goal and policy.monitor_tables.get(STOOD_DOWN) and standing_down(policy, hold_key(goal.key)):
        return None
    return goal


def start_funding(policy, snapshot, Goal):
    """Start a League run for prize money when the purse is short of what wanted work needs, or None."""
    state = policy.collection
    from .breeding import pairings
    from .ledger import BREEDING_FUNDS, funding_short
    from .. import config
    starter_gifts = getattr(config, 'LEAGUE_REWARDS', False) and not {152, 155, 158} <= snapshot.owned
    from .quests import static_wanted, ultra_shortfall
    from .store_stock import shortfall as store_shortfall
    if not (funding_short(policy, snapshot) or starter_gifts
            or snapshot.can_catch and ultra_shortfall(policy, snapshot) and static_wanted(policy, snapshot)
            # A wanted Day Care pair waits for its money to start, and nothing else earns it.
            or snapshot.money < BREEDING_FUNDS and not state.get('breeding')
            and getattr(snapshot, 'daycare', None) is not None and pairings(policy, snapshot)
            or store_shortfall(policy, snapshot)):
        return None
    if funding_closed(policy, snapshot):
        return None
    state['funding'] = snapshot.hall_of_fame_count + 1
    return league_funding(policy, snapshot, Goal)


def _alone(policy, goal, source, tier, value, frames):
    """Offer ``goal`` as the collection's only goal, from ``source``, and return it."""
    from .pipeline import offer
    policy.collection_offers, policy.collection_pinned, policy.collection_goal = [], None, goal
    if goal is not None:
        candidate = Candidate(f'{source}:{goal.key}', tier, value, frames, goal=source)
        policy.collection_offers = [offer('rung', goal, candidate, source=source)]
    return goal


def journey(policy, snapshot, mem, Goal):
    """The collection's next goal: an activity under way, or else the decide pipeline's pick of the rungs.

    Every rung offers its goal with its tier, its value and the frames of its walk and work, and the
    pipeline picks the most value per frame in the highest tier. Enablers such as the Super Rod, the
    move tutors, a League run for money and pickups that expire are upkeep. New entries and what opens
    them are progress. A repeat Tower challenge is filler and the postgame activities keep their own
    tiers. The clock wait and the Day Care walk accrue on any walk, so they are passive and never hold
    back active work. The rungs' offers go on the step's ballot (policy.journey), and the pick's writes
    land now, since the step reads them next. The collection's phase names what this decision runs: the
    picked rung, 'held', 'funding', 'hatching' or 'waiting'. Only these exits write it, since a rung that
    offers nothing still lands what it wrote.
    """
    state = policy.collection
    # The decision that asked the collection, which tells the decide pipeline the story goal is its own.
    policy.collection_decision = getattr(policy, 'decisions', None)
    policy.collection_offers, policy.collection_pinned, policy.collection_goal = [], None, None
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
        return goal
    current_time = time_of_day(mem) if hasattr(mem, 'byte') else 'day'
    rungs = Rungs(policy, snapshot)
    # The hunts the floor refuses while the rungs are asked, for the floor check after the pick (floored).
    policy.floored = set()
    new = values.NEW_ENTRY
    offer = rungs.offer
    UPKEEP, PROGRESS = Tier.UPKEEP, Tier.PROGRESS

    def super_rod():
        if snapshot.event('EVENT_GOT_SUPER_ROD'):
            return None
        return policy.person(snapshot, 'super_rod', 'Get the Super Rod for the Pokédex expedition',
                             'ROUTE_12_SUPER_ROD_HOUSE', 'Route12SuperRodHouseFishingGuruScript')

    def tutor(flag, map_name, script, label):
        return lambda: None if snapshot.event(flag) else policy.person(snapshot, flag.lower(), label, map_name, script)

    from .item_sources import phones, pickups
    from .quests import flash_gift, gifts, legends, stones, trade_items
    from .ruins import journey as ruins
    from .npc_trades import journey as npc_trades
    from .tower import journey as tower
    from .celebi import journey as celebi
    from .contest import journey as contest
    from .breeding import hatching, journey as breed
    from .gamecorner import journey as prizes
    from .store_stock import journey as store
    from .champion_shop import journey as champion_shop
    from .training import journey as training
    from . import postgame
    offer('super_rod', UPKEEP, new, ERRAND_FRAMES, super_rod)
    offer('headbutt_tutor', UPKEEP, new, ERRAND_FRAMES, tutor('EVENT_GOT_TM02_HEADBUTT', 'ILEX_FOREST',
          'IlexForestHeadbuttGuyScript', 'Learn about Headbutt encounters'))
    offer('rock_smash_tutor', UPKEEP, new, ERRAND_FRAMES, tutor('EVENT_GOT_TM08_ROCK_SMASH', 'ROUTE_36',
          'Route36RockSmashGuyScript', 'Learn about Rock Smash encounters'))
    offer('funding', UPKEEP, new, LEAGUE_FRAMES, lambda: start_funding(policy, snapshot, Goal))
    # A stone a phone trainer holds today and the Monday night Moon Stone expire, so they are upkeep.
    offer('pickups', UPKEEP, new, ERRAND_FRAMES, lambda: pickups(policy, snapshot, mem, Goal))
    offer('ruins', PROGRESS, new, ACTIVITY_FRAMES, lambda: ruins(policy, snapshot, Goal))
    offer('lapras', PROGRESS, new, LEGEND_FRAMES, lambda: lapras(policy, snapshot, mem, Goal))
    offer('gifts', PROGRESS, new, ERRAND_FRAMES, lambda: gifts(policy, snapshot, Goal))
    offer('trade_items', PROGRESS, new, ERRAND_FRAMES, lambda: trade_items(policy, snapshot, Goal))
    offer('npc_trades', PROGRESS, new, 2 * ERRAND_FRAMES, lambda: npc_trades(policy, snapshot, mem, Goal))
    # The first Tower challenge earns its prize once. It is worth little against a new entry.
    if 'tower' not in policy.completed:
        offer('tower', PROGRESS, values.SMALL, TOWER_FRAMES, lambda: tower(policy, snapshot, Goal))
    offer('celebi', PROGRESS, new, ACTIVITY_FRAMES, lambda: celebi(policy, snapshot, Goal))
    offer('contest', PROGRESS, new, CONTEST_FRAMES, lambda: contest(policy, snapshot, Goal))
    offer('breed', PROGRESS, new, ACTIVITY_FRAMES, lambda: breed(policy, snapshot, Goal))
    offer('prizes', PROGRESS, new, ACTIVITY_FRAMES, lambda: prizes(policy, snapshot, Goal))
    offer('stones', PROGRESS, new, ERRAND_FRAMES, lambda: stones(policy, snapshot, Goal))
    # Registering a number is an errand, but the wait lasts until a call comes. Other open work goes
    # first, since the call rings during it and pickups collects the stone it brings.
    offer('phones', PROGRESS, new, ERRAND_FRAMES, lambda: phones(policy, snapshot, mem, Goal),
          price=lambda goal: (PROGRESS, new, PHONE_WAIT_FRAMES) if goal.key == 'collection_phone_wait' else None)
    offer('store', PROGRESS, new, ERRAND_FRAMES, lambda: store(policy, snapshot, Goal))
    offer('champion_shop', PROGRESS, new, ERRAND_FRAMES, lambda: champion_shop(policy, snapshot, Goal))
    offer('hatching', PROGRESS, new, ERRAND_FRAMES, lambda: hatching(policy, snapshot, Goal))
    offer('peer_store', PROGRESS, new, ERRAND_FRAMES, lambda: peer_store(policy, snapshot, Goal))
    # A training plan asks the hatching trip first (training.journey). The hatching rung asked it in this
    # decision already, so the training rung does not ask again.
    offer('training', PROGRESS, new, EVOLVE_FRAMES,
          lambda: training(policy, snapshot, mem, Goal, hatch='hatching' not in rungs.asked))
    offer('legends', PROGRESS, new, LEGEND_FRAMES, lambda: legends(policy, snapshot, Goal))
    offer('hunt', PROGRESS, new, 0, lambda: pokedex_hunt(policy, snapshot, Goal, current_time),
          price=lambda goal: hunt_price(policy, snapshot), blocked=lambda goal: hunt_blocked(policy, snapshot))
    # A finished run keeps playing the way Red, Blue and Yellow do: better-DV hunts, training ten levels
    # at a time, a due marathon, shiny searches and League runs, as the postgame's own arbiter picks them.
    offer('postgame', Tier.RACE, values.SMALL, 0, lambda: postgame.journey(policy, snapshot, mem, Goal, current_time),
          price=lambda goal: postgame_price(policy, snapshot))
    # The battle keeps a walking return of an owned legendary only for a better roll (release.keeps_another),
    # so with a copy held its trip is priced as one better-DV catch that gains a little each week it waits.
    # With none held it is the species' copy, a new entry (return_price).
    for dex in sorted(policy.returned & set(snapshot.owned) & RETURNED_LEGENDS):
        offer('returned', *return_price(policy, snapshot, dex), LEGEND_FRAMES,
              lambda dex=dex: legends(policy, snapshot, Goal, returned={dex}))
    if 'tower' in policy.completed:
        # A repeat challenge earns nothing new, so it is filler.
        offer('tower', Tier.FILLER, values.SMALL, TOWER_FRAMES, lambda: tower(policy, snapshot, Goal))
    wait = waiting(policy, snapshot, mem, current_time) if hasattr(mem, 'byte') else None
    # The labels below name this wait, so the clock wait is worked out once a decision.
    named = wait_name(wait)
    policy.ladder_offers = rungs.candidates + ([wait] if wait is not None else [])
    policy.ladder_decision = getattr(policy, 'decisions', None)
    policy.ladder_labels = rungs.labels
    if rungs.survey:
        policy.ladder_skipped = rungs.skipped
    if state.get('funding') is not None and not policy.in_league(snapshot) and funding_closed(policy, snapshot):
        state.pop('funding', None)
    if state.get('funding') is not None:
        # A rung that offered nothing, such as the Game Corner prize partner, just asked for League prize
        # money. Start that run now, or one decision picks a later goal such as the Tohjo Falls Moon
        # Stone and the next one walks away from it. No rung's goal runs, so none of their writes land.
        policy.ladder_rung, policy.ladder_pick = 'funding', None
        policy.ladder_record = 'funding'
        state['phase'] = 'funding'
        goal = league_funding(policy, snapshot, Goal)
        frames = LEAGUE_FRAMES + (rungs.travel(goal) if goal is not None else 0)
        return _alone(policy, goal, 'funding', Tier.UPKEEP, new, frames)
    pick = rungs.decision().pick
    if pick is not None and 'gifts:gift_hm05' not in rungs.labels:
        # A pick that ends in a dark cave goes for Flash first. The gifts rung was asked before the pick was known.
        offer('gifts', PROGRESS, new, ERRAND_FRAMES, lambda: flash_gift(policy, snapshot, pick.goal))
        policy.ladder_offers = rungs.candidates + ([wait] if wait is not None else [])
        pick = rungs.decision().pick
    if not rungs.survey:
        floor_check(policy, snapshot, pick, rungs.pinned_key, current_time)
    rungs.settle(pick)
    if pick is None:
        policy.ladder_rung = policy.ladder_pick = policy.ladder_record = None
        if rungs.passive:
            name, passive = rungs.passive[0]
            state['phase'] = name
            goal = labelled(passive, named)
            return _alone(policy, goal, name, Tier.FILLER, 0.0, ERRAND_FRAMES)
        eggs = any(mon.egg for mon in snapshot.party)
        # Carried eggs hatch on this walk, so only a walk without them is idle.
        state['phase'] = 'hatching' if eggs else 'waiting'
        # Nothing else is useful until the cartridge clock opens a window or a trade brings new work.
        # The plan is rebuilt every step, so clock-gated work starts as soon as its window opens.
        goal = patrol(policy, snapshot, Goal, waiting_label(snapshot, named))
        return _alone(policy, goal, 'collection', Tier.FILLER, 0.0, ERRAND_FRAMES)
    # The step reads the menu task and the collection the pick wrote right after this, so they land now and
    # the step's ballot carries the offers without their writes.
    pick.commit()
    if not rungs.survey:
        hunt_noted(policy, pick)
    count_setup(policy, pick)
    policy.ladder_rung, policy.ladder_pick = pick.source, pick.candidate.key
    policy.ladder_record = pick.source
    state['phase'] = pick.source
    goal = pick.goal
    if pick.source in {'breed', 'hatching', 'training'}:
        goal = labelled(goal, named)
    policy.collection_offers = [replace(offered, goal=goal, commit=None) if offered is pick
                                else replace(offered, commit=None) for offered in rungs.offers]
    policy.collection_pinned, policy.collection_goal = rungs.pinned_key, goal
    return goal


def pin_events(policy):
    """Journal rows about the pin that the emulator has not written yet."""
    if not hasattr(policy, 'pin_events'):
        policy.pin_events = []
    return policy.pin_events


@contextmanager
def undone(policy):
    """Undo everything the block writes on ``policy`` and its errands, so asking the plan a question outside
    a decision spends no budget, stands nothing down and leaves no choice behind."""
    saved = _save(policy)
    rng = policy.rng.getstate() if hasattr(policy, 'rng') else None
    parts = (getattr(policy, name, None) for name in ('heal', 'shop', 'visit_team'))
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
    """Every rung's candidate for this moment, best first, with labels, the activity that holds the
    ladder if one does, and the goals the rungs left out for now, each (key, title, Failure). Each rung is
    asked as a decision would ask it and then everything is undone."""
    with undone(policy):
        policy.ladder_survey = True
        policy.ladder_skipped = []
        journey(policy, snapshot, mem, Goal)
        offers = arbiter.rank(getattr(policy, 'ladder_offers', None) or [])
        labels = dict(getattr(policy, 'ladder_labels', None) or {})
        hold = getattr(policy, 'ladder_hold', None)
        skipped = list(policy.ladder_skipped)
    return offers, labels, hold, skipped


# Plain words for each collection rung, the kinds of the goal catalogue.
RUNGS = {
    'super_rod': 'get the Super Rod',
    'headbutt_tutor': 'learn about Headbutt encounters',
    'rock_smash_tutor': 'learn about Rock Smash encounters',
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
    'breed': 'breed a missing Pokémon at the Day Care',
    'prizes': 'exchange Game Corner coins for a Pokémon',
    'stones': 'get an evolution stone',
    'phones': 'collect a stone a phone contact holds',
    'store': 'buy extra Goldenrod Dept. Store stock',
    'champion_shop': 'buy limited TMs and Champion supplies',
    'hatching': 'hatch the eggs the party carries',
    'peer_store': 'box a Pokémon a peer adventure can take',
    'training': 'raise a collected partner',
    'legends': 'meet a legendary Pokémon',
    'hunt': 'find a wild Pokémon for the Pokédex',
    'postgame': 'keep playing once the Pokédex work runs out',
}
GOAL_PARAM = ('goal', 'key', 'the goal the rung offers')


def catalogue(policy, snapshot, mem, Goal):
    """The collection goals for the goal catalogue (planning/catalogue.py), best first, and why there
    are none.

    The goals the rungs offer come first in rank order, with the cost and worth their candidates priced.
    The goals they left out follow, each with why. A passive goal such as the clock wait runs on any walk,
    so it is not listed. The survey undoes every write.
    """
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


def goal_list(policy, snapshot, mem, Goal, query=None, limit=pin.LIMIT):
    """The goals a manager can set as the next activity, best first, then the goals that wait, and why
    the list is empty.

    Offers with one label serve one want, so each label is listed once under its best offer's key. A
    passive goal such as the clock wait runs on any walk, so it is not listed. ``query`` and ``limit``
    are as in pin.grouped.
    """
    if 'red' not in policy.completed:
        return [], 'Finish the story first'
    offers, labels, hold, skipped = survey(policy, snapshot, mem, Goal)
    rows = []
    for offer in offers:
        if offer.passive:
            continue
        label = labels.get(offer.key, offer.key)
        rows.append((offer.key, label, label, offer.tier))
    listed = {offer.key for offer in offers}
    for key, title, failure in skipped:
        if key not in listed:
            rows.append((key, title, title, None, failure))
            listed.add(key)
    goals = pin.grouped(rows, query, limit)
    if goals:
        return goals, None
    if query and rows:
        return [], 'No goal matches that name'
    if hold is not None:
        return [], f'{hold.label} finishes first'
    return [], 'Nothing to do until the game changes'


# The shares of met copies the hunt's price asks the battle about, largest first (hunt_share).
HUNT_SHARES = (0.1, 0.05, 0.02, 0.01, 0.005)


def hunt_share(policy, snapshot, species):
    """The largest share on HUNT_SHARES whose copies the battle keeps (release.keeps_share), or 0.

    The battle keeps every copy at least as rare as one bar, so the share is a lower bound on the chance a
    met copy is kept."""
    from .release import keeps_share
    return next((share for share in HUNT_SHARES if keeps_share(policy, snapshot, species, share)), 0)


def hunt_price(policy, snapshot):
    """The Pokédex hunt's tier, value and frames, with its frames from the encounter rate of the target the
    hunt chose.

    A new entry is worth NEW_ENTRY. A repeat, or a catch the battle would refuse (hunt_refused), is worth
    the catch a kept copy makes times the chance one turns up before the hunt stands down
    (values.hunt_catch): the chance a met copy is kept is hunt_share and the copies met are those in the
    stand-down bound (standdown.bound). The target keeps the chance and F as hunt_chance and hunt_F, which
    land only when the hunt is picked."""
    target = policy.collection.get('target')
    if not target:
        return Tier.PROGRESS, values.SMALL, ERRAND_FRAMES
    species = target['species']
    repeat = (species in snapshot.owned and not policy.demand.get(species)
              and species not in policy.collection.get('prerequisites', ()) and species not in item_hunts(policy, snapshot)
              or hunt_refused(policy, snapshot, species))
    per = target_expected(policy, snapshot, target)
    if repeat:
        from .postgame import best_tail
        chance, tries = hunt_share(policy, snapshot, species), standdown_bound(target.get('expected') or per) / per
        value = values.hunt_catch(best_tail(policy.data, snapshot, species), chance, tries)
        full = values.full_chance(chance, tries)
    else:
        value, chance, full = values.NEW_ENTRY, 1, 1
    if (target.get('hunt_chance'), target.get('hunt_F')) != (chance, full):
        policy.collection['target'] = kinds.target({**target, 'hunt_chance': chance, 'hunt_F': full})
    return Tier.PROGRESS, value, per * DECISION_FRAMES


def hunt_blocked(policy, snapshot):
    """Why the Pokédex hunt cannot start, or None: its battle would refuse nearly every copy it meets
    (hunt_refused). The balls of every hunt are asked in one place (Rungs.unarmed)."""
    target = policy.collection.get('target')
    if target and hunt_refused(policy, snapshot, target['species']):
        return CATCH_REFUSED
    return None


# The hunts the step stopped with no ball and no buy trip, though the ladder had counted on one: {goal key:
# [clock, *what the refusal rested on]}. It is no stand-down, so the hunt's backoff and count stay as they are.
EMPTY_HUNTS = 'empty_hunts'
EMPTY_HUNT_FRAMES = 3600


def _refusal(policy, snapshot):
    from .errands import BUY_KEY
    return [snapshot.map, snapshot.money, standing_down(policy, BUY_KEY)]


def note_empty(policy, snapshot, goal):
    """Set the ``goal`` the step found no buy trip for aside, so the next decision runs other work."""
    standdown_monitor(policy).rows(EMPTY_HUNTS)[goal.key] = [policy.clock, *_refusal(policy, snapshot)]


def noted_empty(policy, snapshot, goal):
    """Whether ``goal`` is still set aside. Only a hunt with no ball asks, so a found ball ends it at once. The
    map, the money or the ball purchases' stand-down changing ends it too, and so does the wait."""
    row = policy.monitor_tables.get(EMPTY_HUNTS, {}).get(goal.key)
    return (row is not None and policy.clock - row[0] < EMPTY_HUNT_FRAMES
            and list(row[1:]) == _refusal(policy, snapshot))


RETURNED_LEGENDS = frozenset({243, 244, 245, 249, 250, 251})


def return_price(policy, snapshot, dex):
    """The tier and value of a trip to the walking return of owned legendary ``dex``: a new entry when a
    plan demands another copy, otherwise the rule Red, Blue and Yellow share (values.delivered_return),
    from the copies held, the best one's tail and the days since the claim's delivery."""
    from .postgame import best_tail
    if policy.demand.get(dex):
        return Tier.PROGRESS, values.NEW_ENTRY
    mons = snapshot.party + snapshot.stored + tuple(mon for mon in getattr(snapshot, 'daycare', ()) if mon)
    held = any(mon.species == dex and not mon.egg for mon in mons)
    return values.delivered_return(held, best_tail(policy.data, snapshot, dex),
                                   values.days_since(getattr(policy, 'returned_at', {}).get(dex)))


def postgame_price(policy, snapshot):
    """The postgame activity's own tier, value and frames, or a filler League run's. The walk to its map is
    left out, since the rung adds it (Rungs.travel)."""
    from . import postgame
    activity = postgame.state(policy).get('activity')
    if not activity:
        return Tier.FILLER, values.SMALL, LEAGUE_FRAMES
    candidate = postgame.candidate(policy, snapshot, activity, walk=False)
    return candidate.tier, candidate.value, candidate.expected_frames * DECISION_FRAMES


def encounter_species(policy):
    """Every species in the cartridge's wild tables, kept in the facts since the tables never change."""
    data = policy.data
    return facts(policy).answer('encounter species', (data.encounters,),
                                lambda: frozenset(row['species'] for row in data.encounters))


def pokedex_hunt(policy, snapshot, Goal, current_time):
    """Walk the Pokédex hunt target, choosing one first when there is none, or None with nothing to hunt."""
    data, state = policy.data, policy.collection
    target = state.get('target')
    # With every box full and nothing to release, a hunt could never keep a catch.
    room = not policy.no_room(snapshot)
    hunted = hunt_wanted(policy, snapshot)
    lift_refusals(policy, snapshot)
    leaves = {}

    def hopeless(species, level):
        # A catch the battle would only run from, judged before travelling (planning.throws). A Lv 40
        # Kingler on a super rod took 17 minutes of fishing for one battle that left it at once.
        if level is None:
            return False
        if (species, level) not in leaves:
            leaves[species, level] = policy.leaves_wild(snapshot, species, level)
        return leaves[species, level]

    if (target and (not hunted(target['species']) or not matching_time(target['time'], current_time)
                   or not room or standing_down(policy, hunt_key(target['species']))
                   or deferred(policy, snapshot, target['species']) or hopeless(target['species'], target.get('level')))):
        key = hunt_key(target['species'])
        if not wanted(policy, snapshot, target['species']):
            # Caught, or its item found: the search is done, so what it spent at each site goes too.
            forget_hunt(policy, target['species'])
        elif hunt_refused(policy, snapshot, target['species']) and not standing_down(policy, key):
            stand_down_refused(policy, snapshot, target['species'])
            floored(policy, target['species'])
        state['target'] = target = None
    if target is None:
        # Each species in the table is asked once, and a table nobody is hunted on is not walked. A Crystal
        # save 6,680 hours in, with a complete Pokédex and no PC room for a linked adventure's copy, walked
        # all 3,202 rows on every decision and found nothing.
        live = {dex for dex in encounter_species(policy) if hunted(dex)} if room else ()
        if not live:
            return None
        groups = {}
        items = dict(snapshot.items)
        for row in data.encounters:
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
        carriers = item_hunts(policy, snapshot)
        ranked = sorted(groups.items(), key=lambda pair: (not bool(policy.demand.get(pair[0][2])
                         or pair[0][2] in state['prerequisites'] or pair[0][2] in carriers),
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
            choices.append((not bool(policy.demand.get(species) or species in state['prerequisites']
                                     or species in carriers),
                            species in snapshot.owned,
                            len(route) + 50 / max(1, row['chance']), species, mid, method, row))
        if choices:
            target = dict(min(choices, key=lambda row: row[:-1])[-1], started=policy.decisions)
            target['expected'] = target_expected(policy, snapshot, target, distances.get(target['map'], 0) % 9999)
            state['target'] = kinds.target(target)
        else:
            return None
    return hunt(policy, snapshot, Goal)


def postgame_league(policy, snapshot, mem, current_time):
    """Whether a postgame League run may start: the Champion is beaten and the team is ready.

    A clock window opening later does not hold the run back, since the clock wait is passive and
    clock-gated work starts on the first decision after its window opens.
    """
    if 'champion' not in getattr(policy, 'completed', {}) or not snapshot.hall_of_fame_count:
        return False
    return not league_closed(policy, snapshot)


HUNT_METHODS = {'grass', 'surf', 'old rod', 'good rod', 'super rod', 'headbutt', 'rock smash'}
# The field move each field hunt method starts its encounters with, as (move, menu label). Its machine is
# TM_ and the label.
FIELD_HUNTS = {'headbutt': (29, 'HEADBUTT'), 'rock smash': (249, 'ROCK SMASH')}


def usable(policy, snapshot, row, items):
    """Whether the party can search an encounter row now: walking, surfing, a rod in the bag, or a
    Headbutt or Rock Smash it knows or can be taught."""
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
    """The menu task a hunt ``method`` starts each encounter with, as (task class, what it names): Use and the
    rod for the Old, Good and Super Rod, FieldMove and the move's label for Headbutt and Rock Smash. None for
    grass and Surf, which walk into their encounters. arrive starts the cast from it, and hunt_casts tells it."""
    if method.endswith('rod'):
        return Use, policy.data.items[method.upper().replace(' ', '_')]
    if method in FIELD_HUNTS:
        return FieldMove, FIELD_HUNTS[method][1]
    return None


def hunt_casts(policy, menu):
    """Whether ``menu`` is the running hunt's own cast: the task its encounter row's method starts each encounter
    with (method_cast), while a hunt goal searches for that row's target. The hunt's budget ends each target
    (observe_search), as the battle timeout ends a battle, so the invariants leave these casts to it. The same
    task outside a hunt goal, or under a goal that names another target, is no such cast."""
    goal = getattr(policy, 'goal', None)
    if menu is None or getattr(goal, 'key', None) not in HUNT_GOALS:
        return False
    row = active_target(policy)
    cast = method_cast(policy, row['method']) if row else None
    if cast is None or row.get('species') != goal.species:
        return False
    kind, value = cast
    return isinstance(menu, kind) and (menu.item if kind is Use else menu.label) == value


# Where the run passes time when nothing else is useful, the last resort of the plan.
PATROL_MAP, PATROL_HOME = 'ROUTE_29', (12, 8)


def patrol(policy, snapshot, Goal, label):
    """Walk between the Route 29 grass tiles when nothing else is useful, the last resort of the plan.

    The cartridge clock follows game time, so a wait lasts up to a few million frames. Standing still
    for that long looks like a frozen run and does nothing, while walking the grass keeps the
    screen moving and battles wild Pokémon until the plan finds real work again.
    """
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

    A cave's floor outside its walls counts as an encounter tile too, and aiming there walks nowhere. Nothing
    can be judged while the player is between tiles, so all of them stay until the player lands.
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


def hunt(policy, snapshot, Goal, target=None, label=None):
    """Walk an encounter row. ``target`` is a postgame search, which ``label`` names, instead of the
    Pokédex hunt target. A postgame search that cannot go on ends and gives None."""
    data, state = policy.data, policy.collection
    postgame = target is not None
    target = target or state['target']
    mid, method = target['map'], target['method']
    points = encounter_points(policy, snapshot, mid, method, rare=target['time'] == 'rare trees')
    if not points:
        if postgame:
            return unavailable(policy, snapshot, Goal)
        # No tile of its map yields it, so the next pick looks elsewhere until the stand-down ends.
        stand_down(policy, hunt_key(target['species']))
        state['target'] = None
        return Goal('collection_wait', 'Replan the Pokédex expedition', data.maps[snapshot.map]['constant'], snapshot.x,
                    snapshot.y, waits=True)
    if mid == snapshot.map:
        candidates = []
        ordered = sorted(points, key=lambda point: (abs(point[0] - snapshot.x) + abs(point[1] - snapshot.y),
                         policy.nav.visits.get((mid, point[0], point[1]), 0)))
        for x, y, face in ordered:
            if (x, y) == (snapshot.x, snapshot.y) and method in {'grass', 'surf'}:
                continue
            path = policy.nav.local(snapshot, [(x, y)], policy.memory, surf=True)
            # The steps leave a door on any side, the walk only by its own regions.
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
            if postgame:
                return unavailable(policy, snapshot, Goal)
            # No reachable tile yields it, so the next pick looks elsewhere until the stand-down ends.
            stand_down(policy, hunt_key(target['species']))
            state['target'] = None
            return Goal('collection_wait', 'Replan the Pokédex expedition', data.maps[snapshot.map]['constant'],
                        snapshot.x, snapshot.y, waits=True)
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
    # Every hunt runs from the battles it cannot catch from (planner design S5). This is the one place
    # that sets the hunt scope: Pokédex, carrier, better-copy and shiny searches alike.
    return Goal(key, f'{label} in {data.maps[mid]["name"]}', data.maps[mid]['constant'], x, y, face, kind=HUNT,
                species=target['species'])


# Steps a postgame outing waits for its encounter map to finish loading before it is abandoned.
LOADING, LOADING_STEPS = 'outing:loading', 21


def unavailable(policy, snapshot, Goal):
    """Allow map transitions to finish before abandoning a postgame outing."""
    if exhausted(policy, LOADING, LOADING_STEPS):
        return abandon(policy)
    return Goal('collection_wait', 'Wait for the encounter map to finish loading',
                policy.data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y, waits=True)


def abandon(policy):
    from .postgame import drop
    drop(policy)
    return None


def give_up(policy):
    """Drop the hunt target after the game refused its rod or field move, so the next plan picks another."""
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
    from .gamecorner import arrive as prize
    result = prize(policy, snapshot)
    if result is not None:
        return result
    from .teams import arrive as team
    result = team(policy, snapshot)
    if result is not None:
        return result
    from .breeding import arrive as breed
    result = breed(policy, snapshot)
    if result is not None:
        return result
    from .quests import arrive as gift
    result = gift(policy, snapshot)
    if result is not None:
        return result
    from .npc_trades import arrive as npc_trade
    result = npc_trade(policy, snapshot)
    if result is not None:
        return result
    from .item_sources import arrive as item_source
    result = item_source(policy, snapshot)
    if result is not None:
        return result
    from .store_stock import arrive as store
    result = store(policy, snapshot)
    if result is not None:
        return result
    from .champion_shop import arrive as champion_shop
    result = champion_shop(policy, snapshot)
    if result is not None:
        return result
    from .training import arrive as train
    result = train(policy, snapshot)
    if result is not None:
        return result
    if key == 'collection_peer_store':
        return peer_store_arrive(policy, snapshot)
    if key == 'collection_release':
        from .ledger import release_step
        return release_step(policy, snapshot)
    if key == 'collection_box':
        # The roomiest other box, so one more catch does not fill it again (release.switch_box).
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
