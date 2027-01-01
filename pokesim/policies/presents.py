"""The present a Red, Blue or Yellow game gives a linked adventure (trade/presents.py): when it is hunted, where, and which
copy is held for it."""
from functools import partial

from pokecore.identity import same

from ..planning import jobs, queue
from ..trade import presents
from ..trade.preferences import identity

# The key of its hold in Collection.trade_holds.
KEY = 'present'
# The budget of its hunt, and the most frames between two of an ordinary Pokémon, about one in ten that live there.
LIMIT, COMMON = 20 * 3600, 10000


def watch(collection, snapshot):
    """Read the newest arrival, let a held copy go that is in the way (presents.holding), and hold a copy the PC would
    let go (presents.kept_back). The story comes first."""
    from . import collection as c
    if not collection.completed_champion:
        return
    saved = presents.watched(collection.present, collection.trade_preferences(), collection.clock)
    room, rated = c.catch_room(snapshot), partial(collection.pc_rated, snapshot)
    if saved['copy']:
        saved = presents.holding(saved, collection.clock, snapshot, rated, room)
    elif (collection.peers and presents.due(saved, collection.clock) and KEY not in collection.trade_holds
            and not (collection.project or {}).get('present')):
        saved = presents.kept_back(rated(), saved, collection.clock, room, identity,
                                   demand={dex for dex, count in collection.demand().items() if count})
    collection.present = saved


def offered(collection, rated):
    """The place of each boxed Pokémon the game gives because it has nothing else (trade.presents.offered)."""
    saved = collection.present
    return presents.offered(rated, saved, collection.clock, lambda record: same(identity(record), saved['copy']))


def project(collection, draw):
    """The catch of a common Pokémon to give away, at the nearest place, or None. A missing entry goes first."""
    from . import collection as c
    if not collection.peers or c.shiny_full(c.catch_room(draw.s), draw.rated):
        return None
    watch(collection, draw.s)
    if (KEY in collection.trade_holds or not presents.wanted(draw.rated(), collection.present, collection.clock)
            or any(c.turn_kind(row) == jobs.CATCH and row.get('needed_capture') for row in draw.candidates)):
        return None
    reach, asked, found = collection._reach(draw, c.shiny_full), wished(collection), []
    for species, source in collection._open_sources(draw.s, collection.sources()):
        run = {**source, 'species': species, 'repeat': True, 'initial_count': c.held_count(draw.s, species), 'catch_goal': 1,
               'partner': True, 'present': True, 'limit': LIMIT}
        if (source['method'] != 'grass' or c.dex(species) not in draw.s.owned or c.dex(species) in asked
                or c.per_target(run, collection.wild) > COMMON
                or collection._source_refusal(draw, species, source, reach(species, source)) is not None):
            continue
        goal = c.kinds.rules('grass').target(c.kinds.View(collection, draw.s), run)
        distance = draw.distance_to(goal.targets) if goal and goal.targets else None
        if distance is not None:
            found.append((c.pick_frames(run, distance, collection.wild), species, source['map'], run))
    return min(found, key=lambda row: row[:3])[-1] if found else None


def sought(collection, run, species, snapshot):
    """Whether a wild ``species`` is what the hunt ``run`` came for. Any copy will do, as one of the two is given away."""
    from . import collection as c
    return bool(run.get('present')) and species == run['species'] and (
        snapshot is None or not c.shiny_full(c.catch_room(snapshot), partial(collection.pc_rated, snapshot)))


def wished(collection):
    """The Pokédex numbers a linked adventure or a request of the owner wants, which are no presents."""
    requests = collection.requests()
    hunts = requests.queue.requests if requests is not None else ()
    return {*collection.demand(), *(row.target['species'] for row in hunts if row.kind == queue.HUNT)}


def settle(collection, snapshot, hold):
    """Hold the copy the catch leaves over, or none when the PC keeps them all."""
    from . import collection as c
    spare = presents.left_over(collection.pc_rated(snapshot), c.dex(hold['give']), getattr(snapshot, 'active_box', None))
    collection.trade_holds = {key: row for key, row in collection.trade_holds.items() if key != KEY}
    if spare and collection.present:
        collection.present = {**collection.present, 'copy': identity(spare)}
        collection.activity_events.append({'type': 'visit', 'priority': 2, 'tags': 'gift',
                                           'title': f'Caught {c.name(hold["give"])} to give to a linked game'})
