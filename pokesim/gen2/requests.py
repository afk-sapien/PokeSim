"""How a Generation II adventure works through its request queue (runtime/requests.py).

A hunt is kept as ``collection['request']``. A training or an evolution takes ``collection['training']`` with its
request's id as ``request``, and the bot's own project waits in ``collection['request_aside']``.
"""
from __future__ import annotations

from pokecore.gen1_battle_power import dv_rating
from pokecore.identity import family_key

from ..planning import decide
from ..planning.queue import AFTER_CHAMPION, ANY, EVOLVE, HUNT, MARATHON, RESTS, SHINY, STUCK, TRAIN
from ..planning.queue import stones as needed_stones
from ..runtime.policy import Action
from ..stalls import ended
from ..trade.preferences import answers, assign, base, tagged
from .facts import facts
from .marathon import race
from .places import best, blocked, success_key
from .standdown import egg_key, rung_key, stand_down, standing_down, train_key

TOWER = 'The Battle Tower challenge finishes first'
CONTEST = 'The Bug-Catching Contest finishes first'
LEAGUE = 'The League run finishes first'
SHIP = 'The trip on the S.S. Aqua finishes first'
NO_ROOM = 'The party and every PC box are full'
NO_WAY = 'No way there now'
NO_SITE = 'No place to train it can be reached'
NOT_HERE = 'It is not in the party or the PC'
IN_CARE = 'It is at the Day Care'
ALIKE = 'Another one is too much like it to tell them apart'
HELD = 'held'


def queue(policy):
    return getattr(policy, 'requests', None) or ()


def words(why):
    """A planner's reason as the pages show it."""
    why = NO_WAY if why is decide.NO_ROUTE else str(why)
    return why[:1].upper() + why[1:]


def queued(policy, mon):
    """Whether a request asks for the held Pokémon ``mon``."""
    asked = queue(policy)
    return bool(asked) and asked.protects(mon.to_dict(egg_view=True))


def families(policy):
    """The family keys of the Pokémon in the queue."""
    asked = queue(policy)
    return frozenset(map(base, asked.keys)) if asked else frozenset()


def unasked(policy, mons):
    """``mons`` the bot's own work may take. That work names a Pokémon by trainer, DVs and family, so a twin of a
    queued one is left out too."""
    kept = families(policy)
    return [mon for mon in mons if family_key(mon.trainer_id, mon.dvs, mon.species) not in kept] if kept else mons


def give_way(policy):
    """Drop the bot's own training project, and the item menu it has open, once a request asks for its Pokémon.
    Every project passes here on each decision and at its next step, however it came back."""
    from .training import asker
    state, kept = policy.collection, families(policy)
    project = state.get('training') if kept else None
    if (not project or project.get('request') is not None
            or family_key(*project['identity'], project.get('species')) not in kept):
        return
    if getattr(policy.menu, 'asked_by', None) == asker(project):
        policy.menu = None
    state['training'] = None
    state.pop('share_holder', None)


def stones(policy):
    """The evolution items the queue needs, as {item id: count}."""
    return needed_stones(queue(policy))


def reads(policy):
    """What the kept answers of other modules read of the queue."""
    asked = queue(policy)
    return (asked.keys, tuple(sorted(stones(policy).items()))) if asked else ()


def training(policy):
    """The id of the request the training project serves, or None."""
    return (policy.collection.get('training') or {}).get('request')


def holders(mons, key):
    """The Pokémon of ``mons`` the trade key names, eggs left out."""
    return [mon for mon in mons if not mon.egg and answers(mon.to_dict(egg_view=True), key)]


def held(policy, snapshot, key):
    """``holders`` of a queued key in the party and the PC. The PC is read again only when it changes."""
    keys = policy.requests.keys
    found = []
    for name in ('party', 'stored'):
        mons = getattr(snapshot, name)
        named = facts(policy).answer(f'request {name}', (mons, keys), lambda: {key: holders(mons, key) for key in keys})
        found += named.get(key, ())
    return found


def alike(mons, named):
    """Whether the Pokémon ``named`` by one key cannot be told from another of ``mons``. A project names its trainee
    by trainer, DVs and family, which a twin with another nickname shares."""
    from .training import find, identity
    return len(named) > 1 or find(mons, identity(named[0]), named[0].species) is not named[0]


def hold(policy, why):
    """Every request waits for ``why``."""
    if not getattr(policy, 'ladder_survey', False):
        for row in queue(policy):
            policy.requests.wait(row.id, why)


def behind(policy, goal):
    """The held goal ``goal`` runs. Room for a catch is part of the work, and any other belongs to a League run."""
    if goal.key != 'collection_box':
        hold(policy, LEAGUE)


def suspend(policy, snapshot):
    """Set the running hunt aside until the plan picks it again, and drop the work of a request that ended."""
    state, ids = policy.collection, {row.id for row in queue(policy)}
    record = state.get('request')
    if record and record['request'] in ids:
        record['suspended'] = True
    elif record:
        state['request'] = None
    if training(policy) is not None and training(policy) not in ids:
        take_back(policy)
    racing = race(policy)
    if racing and racing.get('request') not in {None, *(row.id for row in queue(policy) if row.rests is None)}:
        from .postgame import finish
        finish(policy)
    if ids and not snapshot.hall_of_fame_count:
        hold(policy, AFTER_CHAMPION)


def take_back(policy):
    """Give the bot its own training project back."""
    state = policy.collection
    aside = state.pop('request_aside', None)
    if aside is None:
        return
    state['training'] = aside['training']
    state.pop('share_holder', None)
    if aside['share_holder']:
        state['share_holder'] = aside['share_holder']


def install(policy, snapshot, mon, row, **goal):
    """Make the request's work on ``mon`` the training project."""
    from . import kinds
    from .training import begin, identity
    if training(policy) == row.id:
        return
    take_back(policy)
    state = policy.collection
    state['request_aside'] = {'training': state.get('training'), 'share_holder': state.get('share_holder')}
    begin(policy, kinds.project({'identity': identity(mon), 'species': mon.species, 'request': row.id, **goal}), snapshot)


def key_of(row):
    return f'request:{row.id}'


def offer(rungs, mem, Goal):
    """Offer the first request that can run on the ladder ``rungs``. Each one before it waits with its reason."""
    policy, snapshot = rungs.policy, rungs.snapshot
    asked = queue(policy)
    if not asked or rungs.survey:
        take_back(policy)
        return
    racing = (race(policy) or {}).get('request')
    # Nothing cuts into a marathon, so its request goes before the others until it is over.
    for row in sorted(asked, key=lambda row: row.id != racing):
        key, (name, build) = key_of(row), BUILDS[row.kind]
        if row.rests is not None:
            why = RESTS
        elif standing_down(policy, rung_key(key)):
            why = STUCK
        else:
            why = rungs.ask(key, name, lambda row=row, build=build: build(policy, snapshot, mem, Goal, row))
        if why is None:
            return
        asked.wait(row.id, why)
    asked.run(None)
    take_back(policy)


def taken(policy, key):
    """The plan picked the request ``key``. Returns the rung its work is like."""
    row = next(row for row in policy.requests if key_of(row) == key)
    policy.requests.run(row.id)
    return BUILDS[row.kind][0]


def before_red(policy, snapshot, mem, Goal):
    """The goal of a request between the Champion and Red, where no ladder runs, or None for the next story step."""
    from .collection import Rungs
    if not queue(policy):
        return None
    if policy.data.maps[snapshot.map]['constant'].startswith('FAST_SHIP'):
        hold(policy, SHIP)
        return None
    if policy.in_league(snapshot) or policy.collection.get('funding') is not None:
        hold(policy, LEAGUE)
        return None
    rungs = Rungs(policy, snapshot)
    offer(rungs, mem, Goal)
    pick = rungs.decision().pick
    if pick is None:
        return None
    policy.collection_decision, policy.ladder_hold = policy.decisions, None
    return rungs.take(pick)


def _hunt(policy, snapshot, mem, Goal, row):
    from dataclasses import replace

    from . import kinds
    from .collection import hunt, time_of_day
    from .release import full
    target, state = row.target, policy.collection
    if training(policy) is not None:
        take_back(policy)
    if full(policy, snapshot, target['success'] == SHINY or target['species'] not in snapshot.owned):
        return None, NO_ROOM
    why = blocked(policy, target['species']).get(success_key(target))
    if why:
        return None, why
    now, record = time_of_day(mem), state.get('request')
    if not record or record['request'] != row.id:
        record = kinds.request({'kind': kinds.REQUEST_HUNT.kind, 'request': row.id, 'species': target['species']})

    def look(chosen):
        return best(policy, snapshot, target, now, chosen,
                    lambda place: standing_down(policy, place_key(row.id, place.key)))
    # A hunt under way keeps its place, and one taken up again looks for the best one anew.
    kept = record.get('spot') if policy.requests.running == row.id else None
    place, why = look(target['place'] or kept)
    if place is None and kept and not target['place']:
        place, why = look(None)
    if place is None:
        return None, why
    record = state['request'] = record.replace(suspended=False, spot=place.key, row=place.row(target['species'], now))
    if not snapshot.can_catch:
        return replace(policy.storage_goal(snapshot), key='collection_box', label='Make room for new catches', lead='keep'), None
    goal = hunt(policy, snapshot, Goal, target=record['row'], label=row.label, end=_end)
    return goal, STUCK if goal is None else None


def place_key(ident, spot):
    return f'request:{ident}:{spot}'


def end_place(policy):
    """Stand the place of the running hunt down. False when the hunt that runs is no request."""
    record = policy.collection.get('request')
    if not record or record.get('suspended'):
        return False
    stand_down(policy, place_key(record['request'], record['spot']))
    return True


def _end(policy):
    end_place(policy)


def _subject(policy, snapshot, row):
    """(the Pokémon a request is about, None), or (None, why it waits)."""
    from .training import identity, sealed
    found = held(policy, snapshot, row.target['key'])
    if not found:
        return None, IN_CARE if holders(filter(None, snapshot.daycare), row.target['key']) else NOT_HERE
    if alike([*snapshot.party, *snapshot.stored], found):
        return None, ALIKE
    mon = found[0]
    if standing_down(policy, train_key(identity(mon))):
        return None, STUCK
    if mon.box is not None and sealed(policy, snapshot):
        return None, NO_ROOM
    return mon, None


def _train(policy, snapshot, mem, Goal, row):
    from .training import journey
    mon, why = _subject(policy, snapshot, row)
    if why:
        return None, why
    install(policy, snapshot, mon, row, target=mon.species, item=None, terminal=True, level_goal=row.target['level'])
    goal = journey(policy, snapshot, mem, Goal, terminal=True, hatch=False)
    return goal, NO_SITE if goal is None else None


def _evolve(policy, snapshot, mem, Goal, row):
    from .stones import fetch
    from .training import journey
    mon, why = _subject(policy, snapshot, row)
    if why:
        return None, why
    into, item = row.target['into'], row.target['item']
    if not any(evo['species'] == into for evo in policy.data.species[mon.species]['evolutions']):
        return None, f'It can no longer evolve into {policy.data.species[into]["name"]}'
    if not dict(snapshot.items).get(item):
        if training(policy) is not None:
            take_back(policy)
        return fetch(policy, snapshot, mem, Goal, item)
    install(policy, snapshot, mon, row, target=into, item=item, terminal=False)
    goal = journey(policy, snapshot, mem, Goal, terminal=True, hatch=False)
    return goal, STUCK if goal is None else None


def _marathon(policy, snapshot, mem, Goal, row):
    from . import kinds, postgame
    from .marathon import candidate, closed, goal
    if training(policy) is not None:
        take_back(policy)
    data = postgame.own(policy)
    if (data['activity'] or {}).get('request') != row.id:
        why = closed(policy, snapshot)
        if why:
            return None, why
        # The bot's own turn ends here.
        postgame.finish(policy)
        activity = {**candidate(snapshot), 'request': row.id}
        data['activity'] = kinds.start(kinds.activity(activity), activity)
    data['activity']['suspended'] = False
    return goal(policy, data['activity'], Goal), None


def raced(policy, ident, finished):
    """The marathon of the request ``ident`` is over. One called off is run again later."""
    row = next((row for row in queue(policy) if row.id == ident), None)
    if row is not None and finished:
        policy.requests.finish(ident)
    elif row is not None and row.rests is None:
        stand_down(policy, rung_key(key_of(row)))


# Each kind's build with the rung its work is like, which names the phase and prices its supplies.
BUILDS = {HUNT: ('hunt', _hunt), TRAIN: ('training', _train), EVOLVE: ('training', _evolve), MARATHON: ('postgame', _marathon)}


def stall_key(policy, source, snapshot):
    """The stand-down key of the running request that stalled, or None when no request ran."""
    from . import kinds
    from .training import egg_fetch
    if source not in (None, 'request') or (getattr(policy, 'picked', None) or (None,))[0] != 'request':
        return None
    rules, record = kinds.running(policy.collection)
    if rules is kinds.REQUEST_HUNT:
        return place_key(record['request'], record['spot'])
    if training(policy) is None:
        return rung_key(policy.ladder_pick)
    if snapshot is not None and egg_fetch(policy, snapshot):
        return egg_key(record)
    return train_key(record['identity'])


def hunting(policy):
    """The hunt the queue runs now, or None. It stays that hunt on a detour to heal or shop."""
    asked = queue(policy)
    row = asked.active if asked else None
    return row if row is not None and row.kind == HUNT else None


def match(policy, snapshot):
    """What the wild foe is to the running hunt: HELD for a shiny or a rating it asks for, which is held to the end,
    ANY for a plain copy it asks for, or None."""
    row = hunting(policy)
    if (row is None or snapshot.in_battle != 1 or snapshot.bug_contest
            or policy.wild_species(snapshot) != row.target['species']):
        return None
    if row.target['success'] == ANY:
        return ANY
    if row.target['success'] == SHINY:
        return HELD if policy.wild_shiny(snapshot) else None
    # A transformed Ditto shows its copy's DVs, and a catch keeps its own.
    return HELD if (dv_rating({'dvs': policy.reads.enemy.dvs})['dv_stars'] or 0) >= row.target['rating'] else None


def observe(policy, snapshot):
    """Count the wild Pokémon a hunt asked for, and end each request whose goal is reached."""
    if not queue(policy):
        return
    give_way(policy)
    _resume(policy, snapshot)
    if snapshot.in_battle:
        _meet(policy, snapshot)
    else:
        _finish(policy, snapshot)


def _resume(policy, snapshot):
    """Take up the hunt of a battle again after a load in it or right after it. The queue forgets at a load which
    request ran, and the save has the hunt with the foe it met."""
    record, asked = policy.collection.get('request'), policy.requests
    if (asked.running is None and record and any(row.id == record['request'] for row in asked)
            and (record.get('met') or snapshot.in_battle and not record.get('suspended'))):
        asked.run(record['request'])


def _alike(snapshot, species, dvs):
    return [mon for mon in (*snapshot.party, *snapshot.stored)
            if mon.species == species and list(mon.dvs) == dvs and not mon.egg]


def _meet(policy, snapshot):
    row, record = hunting(policy), policy.collection.get('request')
    if (row is None or not record or record['request'] != row.id or snapshot.in_battle != 1 or snapshot.bug_contest
            or not policy.reads.enemy.species or policy.wild_species(snapshot) != row.target['species']):
        return
    if not record.get('met'):
        record['met'], record['foe'] = True, None
        policy.requests.saw()
    dvs = list(policy.reads.enemy.dvs)
    if match(policy, snapshot) and (record.get('foe') or [None])[0] != dvs:
        record['foe'] = [dvs, len(_alike(snapshot, row.target['species'], dvs))]


def _finish(policy, snapshot):
    record = policy.collection.get('request')
    if record:
        record['met'] = False
        row = hunting(policy)
        if row is not None and record.get('foe') and record['request'] == row.id:
            dvs, before = record['foe']
            caught = _alike(snapshot, row.target['species'], dvs)
            if len(caught) > before:
                _done(policy, row, trade_key(snapshot, caught[-1]))
    for row in tuple(policy.requests):
        if row.key:
            _look(policy, snapshot, row)


def _look(policy, snapshot, row):
    """Note the level of the one Pokémon a training or an evolution asks for, and end the request at its goal."""
    found = held(policy, snapshot, row.target['key'])
    if len(found) != 1:
        return
    mon = found[0]
    policy.requests.reached(row.id, mon.level)
    if mon.level >= row.target['level'] if row.kind == TRAIN else mon.species == row.target['into']:
        _done(policy, row)


def _done(policy, row, key=None):
    policy.requests.finish(row.id, key)
    # A sign of life for the stall watch.
    ended(policy)


def trade_key(snapshot, mon):
    mons = [*snapshot.party, *snapshot.stored]
    rows = [held.to_dict(egg_view=True) for held in mons]
    assign(rows)
    return tagged(next(row['trade_key'] for held, row in zip(mons, rows) if held is mon))


def stop_evolution(policy, snapshot):
    """The B that stops the evolution of a Pokémon whose training asks for none, or that its species needs as it is
    (training.keeps_form), or None. Another member may evolve after the same battle, so the game's own party slot says
    who it is."""
    from .training import keeps_form
    if 'evolving' not in snapshot.text:
        return None
    keys = [row.target['key'] for row in queue(policy) if row.kind == TRAIN and not row.target['evolve']]
    slot = policy.reads.ui.party_slot
    if slot < len(snapshot.party) and (any(holders([snapshot.party[slot]], key) for key in keys)
                                       or keeps_form(policy, snapshot, slot)):
        policy.mode = 'Stop an evolution'
        return Action('b', 8, 8)
    return None
