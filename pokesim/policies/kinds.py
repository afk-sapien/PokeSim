"""The rules of each Gen I goal kind: its key, its goal now, when it is done, its budget and its label.

A kind is a project's method. ``run`` names the fields it writes once its goal is under way. Every other
field is a param, and GoalRun (planning/goals.py) refuses a write to one. The design is in
docs/design/typed-goals.md.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace

from ..planning import rotation
from ..planning import sights as places
from ..planning.goals import Abandon, Rules
from ..planning.stance import HUNT, TRAIN
from ..progress_events import Choice
from ..shiny import is_shiny
from ..strategy_data import ITEMS, MAPS, WORLD, event_set
from . import collection as c
from . import marathon, requests, sights, training
from .move_development import evolution_wait, move_name
from .navigation import CYCLING_HILL
from .progression import BAG_SLOTS, Goal, approaches_to, at, bag_room, object_goal

# Run fields every kind may write. ``unkept`` ends a hunt for a linked adventure's copy once its battle runs
# from the target. ``met`` is the wanted copy a request's hunt last met (Collection.meet).
BASE_RUN = frozenset({'gains', 'progress_mark', 'support_trip', 'budget_frames', 'supplies_prepared',
                      'closest_distance', 'hunt_number', 'capped', 'unkept', 'receipts', 'met'})
# What a hunt's copy is for, by the first field its project holds.
PURPOSES = (('request', 'a request in the queue'), ('partner', 'a partner an in-game trade needs'),
            ('shiny', 'a shiny one'), ('dv_hunt', 'more chances to find high DV partners'),
            ('repeat', 'another partner for the collection'))
# The params the goal catalogue lists, each (name, type, about). A species param is a Pokédex number.
SPECIES = ('species', 'species', 'the Pokémon to get')
MAP = ('map', 'map', 'the map it is on')
ITEM = ('item', 'item', 'the item to get')
PARENT = ('parent', 'species', 'the held Pokémon it works with')
# The purse shopping.item_for wants before it buys an evolution stone.
STONE_PURSE = 2500


def stone_sold(s):
    """Whether the Celadon counter can sell ``s`` an evolution stone."""
    from .ledger import first_sale
    return s.money >= STONE_PURSE and (len(s.items) < BAG_SLOTS or first_sale(s, 'items', 'sale') is not None)


def gift(view, goal):
    """``goal``, the walk to an item, or first the PC visit that makes it a bag entry, since a giver refuses
    an item into a full bag. None when no room can be made."""
    s = view.s
    if len(s.items) < BAG_SLOTS:
        return goal
    if view.collection.director.room_parked('bag_room', view.collection.clock):
        return None
    return bag_room(s, 1)


@dataclass
class View:
    """What a kind's rules read. ``trainee`` is a party index."""
    collection: object
    s: object
    trainee: int | None = None
    race_finished: bool = False
    appearances: dict | None = None


class Kind(Rules):
    """A kind's rules. A method with no class of its own, as an older save may hold, takes these."""
    run = BASE_RUN
    # The director's category for its outcome counts. A legendary project is 'legendary' whatever its kind.
    category = 'collection'
    # Frames the kind's own clock starts with, or None for a kind whose budget the monitor keeps.
    clock = None
    # Whether its encounters feed the hunt counters.
    wild = False
    # A repeat of the kind brings its own balls, which the Safari Zone gives instead.
    own_balls = False
    # A repeat of the kind also counts the battle's catch receipts (caught).
    battle_caught = False
    # Plain words for the kind and its params, for the goal catalogue.
    about = 'a collection goal'
    params = ()

    # A pickled goal finds its kind's one rules object again by name.
    def __reduce__(self):
        return rules, (self.kind,)

    @property
    def own_clock(self):
        """Whether the kind keeps its own clock, so it has no budget on the monitor and runs on while
        another goal's visit suspends it."""
        return self.clock is not None

    def key(self, p):
        return str(p.get('species', 0)) + ':' + p['method'] + ':' + str(p.get('map', 0)) + ':' + str(p.get('fragment', ''))

    def battle_progress(self, p):
        """Whether a battle that ends is progress for ``p``."""
        return False

    def target(self, view, p):
        """The goal at ``p``'s source, once the party is ready for it."""
        return None

    def step(self, view, p):
        """``p``'s goal now: getting the party ready, or the goal at its source."""
        return self.target(view, p)

    def owned(self, view, run):
        s = view.s
        target, item = run.get('species'), run.get('item')
        finished = (target and c.dex(target) in s.owned) or (not target and item and any(i == ITEMS[item] for i, q in s.items if q))
        if run.get('repeat'):
            caught = self.caught(s, run)
            run.setdefault('gains', {})['catches'] = max(run.get('gains', {}).get('catches', 0), caught)
            finished = caught >= run.get('catch_goal', 1)
        if run.get('event_return'):
            finished = run['event_return'] not in getattr(view.collection, 'returned_events', {})
        return finished

    def caught(self, s, run):
        """The copies a repeat has gained past its start. A release at the PC can bring the copies held back down,
        and a reload just after the ball loses the receipt, so a battle kind takes the larger of the two."""
        held = max(0, c.held_count(s, run.get('species')) - run['initial_count'])
        return max(run.get('receipts', 0), held) if self.battle_caught else held

    def returned(self, view, run, finished):
        """``finished``, unless a returned legendary or an evolution that upgrades a held copy decides it."""
        target = run.get('species')
        if run.get('legendary_return'):
            finished = c.dex(target) not in getattr(view.collection, 'returned_legendaries', ())
        if run.get('upgrade_evolution'):
            index = view.collection.trainee(view.s, run)
            finished = index is not None and view.s.party[index].species == target
        return finished

    def finished(self, view, run):
        """Whether the run is done, or an Abandon when it cannot go on."""
        return self.returned(view, run, self.owned(view, run))

    def budget(self, p):
        """Frames ``p`` may spend without progress before it stands down, or None for a kind with its own clock.
        A request's ``limit`` replaces it."""
        return None if self.own_clock else p.get('limit') or 3 * c.expected_frames(p)

    def label(self, run):
        target, item = run.get('species'), run.get('item')
        return c.name(target) if target else item.replace('_', ' ').title() if item else run['method'].title()

    def values(self, p):
        """The catalogue's params of the project ``p``, with each species as its Pokédex number."""
        found = {}
        for name, type_, _ in self.params:
            value = p.get(name)
            found[name] = c.dex(value) if type_ == 'species' and value is not None else value
        return found


class Hunt(Kind):
    wild = True
    # 'arrived' says that the hunt stands where it can meet something (Collection._idle).
    run = BASE_RUN | {'arrived'}
    own_balls = True
    battle_caught = True
    params = (SPECIES, MAP)

    def key(self, p):
        return (super().key(p) + (':shiny' if p.get('shiny') and not p.get('request') else '')
                + (':present' if p.get('present') else ''))

    def battle_progress(self, p):
        return True

    def finished(self, view, run):
        if run.get('request'):
            # It ends on the copy it asks for (Collection._caught), not on any catch of the species.
            return False
        if run.get('shiny'):
            return self.caught(view.s, run) > 0 and any(
                mon['species'] == run['species'] and is_shiny(mon) for mon in requests.rows(view.s))
        return super().finished(view, run)

    def target(self, view, p):
        sid = p.get('species')
        points = c.tiles(p)
        if not p.get('request') and view.collection.demand().get(c.dex(sid), 0):
            purpose = 'a partner another adventure needs'
        else:
            purpose = next((text for field, text in PURPOSES if p.get(field)), 'a missing Pokédex entry')
        return Goal('collect_hunt', 'Find ' + c.name(sid), f'Search {c.place(p["map"])} for {purpose}',
                    tuple(t[:3] for t in points), approaches=tuple(t for t in points if t[3]), kind=HUNT)


class Grass(Hunt):
    kind = 'grass'
    about = 'catch a wild Pokémon in the grass'


class Surf(Hunt):
    kind = 'surf'
    about = 'catch a wild Pokémon on the water'


class Fish(Hunt):
    kind = 'fish'
    about = 'catch a Pokémon with a fishing rod'


class Safari(Hunt):
    kind = 'safari'
    own_balls = False
    about = 'catch a Pokémon in the Safari Zone'


class SafariVisit(Kind):
    """One paid entry. The game ends it when the 30 balls or the 502 steps are used up, and one left early gives
    nothing back."""
    kind = 'safari_visit'
    category = 'exploration'
    about = 'visit the Safari Zone for whatever is worth a ball'
    params = (MAP,)
    run = BASE_RUN | {'entered', 'plain'}

    def battle_progress(self, p):
        return True

    def budget(self, p):
        return rotation.TURN

    def target(self, view, p):
        return Goal('collect_hunt', 'Visit the Safari Zone', f'Search {c.place(p["map"])} for anything worth a ball',
                    tuple(spot[:3] for spot in c.tiles({'method': 'safari', 'map': p['map']})), kind=HUNT)

    def finished(self, view, run):
        inside = event_set(view.s.event_flags, 'EVENT_IN_SAFARI_ZONE')
        if inside:
            run['entered'] = True
        return bool(run.get('entered')) and not inside


class Source(Kind):
    """A Pokémon a person, a ball on the floor or the lab hands over in one room."""
    # The kind puts the Pokémon in the party, so a full party first stores a reserve.
    received = False
    params = (SPECIES, MAP)

    def fragment(self, view, p, room):
        return p['fragment']

    def wait(self, view, p):
        """A goal that comes before the source, or None."""
        return None

    def step(self, view, p):
        s = view.s
        if self.received and len(s.party) >= 6:
            # A party of field-move holders, Yellow's Pikachu and the strongest battler has nothing to deposit.
            if not c.partner_exchange_possible(s):
                return None
            return Goal('party_collection_space', 'Make room for a gift', 'Store a reserve before receiving a Pokémon',
                        c.CENTERS, 'up', True)
        return self.target(view, p)

    def target(self, view, p):
        room = WORLD[p['map']]['symbol']
        fragment = self.fragment(view, p, room)
        first = self.wait(view, p)
        if first is not None:
            return first
        goal = object_goal('collect_' + self.kind, 'Collect ' + c.name(p.get('species')),
                           'Visit a remaining source for the Pokédex', room, fragment)
        # A legendary expedition is a hunt for its legendary, so it runs from every other battle.
        return replace(goal, kind=HUNT) if c.legendary_project(p) else goal

    def held(self, view, run, finished):
        """``finished``, or an Abandon once the source closed with no new copy held."""
        s, target = view.s, run.get('species')
        if c.legendary_project(run) or not target:
            return finished
        held = run.setdefault('initial_held', run.get('initial_count', c.held_count(s, target)))
        if not finished and not s.in_battle and not view.collection.available(s, run):
            if c.held_count(s, target) <= held:
                # The game closed the source, for example once the other Fighting Dojo ball is taken.
                return Abandon(f'{c.name(target)} is no longer offered here')
            finished = True
        return finished


class Static(Source):
    kind = 'static'
    run = BASE_RUN | {'initial_held'}
    about = 'battle and catch a Pokémon standing in the world'
    battle_caught = True

    def key(self, p):
        if c.legendary_project(p):
            return f'legendary:{p["species"]}:{p["map"]}'
        return super().key(p)

    def battle_progress(self, p):
        return c.legendary_project(p)

    def target(self, view, p):
        s = view.s
        if c.dex(p.get('species')) == 144 and not all(event_set(s.event_flags, flag) for flag in
                ('EVENT_SEAFOAM4_BOULDER1_DOWN_HOLE', 'EVENT_SEAFOAM4_BOULDER2_DOWN_HOLE')):
            return replace(at('collect_seafoam_current', 'Slow the current for Articuno',
                              'Push the Seafoam boulders into the holes before using Surf',
                              'SEAFOAM_ISLANDS_B3F', 6, 15), kind=HUNT)
        return super().target(view, p)

    def finished(self, view, run):
        s, collection = view.s, view.collection
        target = run.get('species')
        if (c.legendary_project(run) and not s.in_battle
                and (c.dex(target) not in s.owned or run.get('legendary_return')
                     and c.dex(target) in getattr(collection, 'returned_legendaries', ()))
                and run.get('flag') and event_set(s.event_flags, run['flag'])):
            return Abandon('Legendary encounter ended without a catch')
        finished = self.owned(view, run)
        if (c.snorlax_project(run) and not s.in_battle and run.get('flag')
                and event_set(s.event_flags, run['flag'])):
            # The walking return closes once Route 12 is behind, so judge the battle here.
            finished = self.caught(s, run) >= 1 if run.get('repeat') else c.dex(target) in s.owned
            if not finished:
                return Abandon('Snorlax battle ended without a catch')
        return self.held(view, run, self.returned(view, run, finished))


class Gift(Source):
    kind = 'gift'
    run = BASE_RUN | {'initial_held'}
    received = True
    about = 'receive a Pokémon someone gives away'

    def fragment(self, view, p, room):
        fragment, number = p['fragment'], c.dex(p.get('species'))
        if number in (106, 107) and not event_set(view.s.event_flags, 'EVENT_BEAT_KARATE_MASTER'):
            fragment = 'KARATE_MASTER'
        if number == 133:
            fragment = 'EEVEE_POKEBALL'
        return fragment

    def finished(self, view, run):
        finished = super().finished(view, run)
        if c.dex(run.get('species')) in (106, 107):
            finished = event_set(view.s.event_flags, run['flag'])
        return self.held(view, run, finished)


class Trade(Source):
    kind = 'trade'
    run = BASE_RUN | {'parent', 'box', 'give_key'}
    about = 'trade a held Pokémon to a person for theirs'

    def battle_progress(self, p):
        return True

    def fragment(self, view, p, room):
        return p['fragment'] or c.TRADE_NPCS[room]

    def step(self, view, p):
        from ..trade.preferences import identity
        partner = view.collection.trade_candidate(view.s, p)
        if partner is None:
            return None
        p['parent'] = p['give']
        p['box'] = partner.get('box')
        p['give_key'] = identity(partner)
        if 'party_index' not in partner:
            return Goal('party_collection', 'Prepare an NPC trade',
                        'Retrieve ' + c.name(p['give']) + ' from storage for ' + c.name(p['species']),
                        c.CENTERS, 'up', True)
        return self.target(view, p)


class Fossil(Source):
    kind = 'fossil'
    received = True
    about = 'revive a fossil at the Cinnabar lab'
    params = (SPECIES,)

    def wait(self, view, p):
        if event_set(view.s.event_flags, 'EVENT_LAB_STILL_REVIVING_FOSSIL'):
            return at('collect_fossil_walk', 'Give the fossil lab time', 'Step outside while the fossil is revived',
                      'CINNABAR_ISLAND', 6, 10)
        return None

    def finished(self, view, run):
        finished = super().finished(view, run)
        if run.get('initial_owned'):
            finished = finished or bool(view.s.owned - set(run['initial_owned']))
        return finished


class ReturnFossil(Kind):
    kind = 'return_fossil'
    about = 'pick up the fossil left behind again'
    params = (ITEM,)

    def target(self, view, p):
        room = WORLD[p['map']]['symbol']
        fragment = 'SCIENTIST2' if p['item'] == 'OLD_AMBER' else p['item']
        return gift(view, object_goal('collect_pickup', 'Collect another fossil', 'Bring it to the Cinnabar lab', room, fragment))


class Marathon(Kind):
    kind = 'marathon'
    # 'race' is the race's number (marathon.written), taken when its first row is written.
    run = BASE_RUN | {'checkpoint', 'race_frames', 'healed_here', 'race'}
    category = 'recreation'
    clock = marathon.BUDGET
    about = 'run the sightseeing race around the region'

    def target(self, view, p):
        return marathon.goal(p)

    def finished(self, view, run):
        super().finished(view, run)
        return view.race_finished


class Rematch(Kind):
    kind = 'rematch'
    run = BASE_RUN | {'parent', 'trainee_key', 'trainee_nick', 'family', 'scoped_partner', 'box',
                      'league_rotation', 'rotation_ready'}
    category = 'supplies'
    about = 'battle the Elite Four and the Champion again'

    def step(self, view, p):
        if view.s.map not in c.LEAGUE:
            rotation = view.collection.league_rotation_goal(view.s, p, view.appearances)
            if rotation:
                return rotation
        return self.target(view, p)

    def target(self, view, p):
        serves = p.get('serves')
        purpose = (f'Earn prize money for {c.name(serves.get("species") or serves.get("parent"))}' if serves
                   else 'Train the team while no other work is left')
        if view.s.map != MAPS['INDIGO_PLATEAU_LOBBY']:
            return at('collect_rematch', 'Return for a League rematch', purpose, 'INDIGO_PLATEAU_LOBBY', 8, 10)
        # The title must start with "Challenge", so the boss check guards the walk into Lorelei's room and the
        # party heals first. Inside the League no nurse is in reach.
        return object_goal('league_lorelei', 'Challenge Lorelei in a League rematch',
                           purpose, 'LORELEIS_ROOM', 'LORELEI')

    def finished(self, view, run):
        super().finished(view, run)
        return view.s.hall_of_fame_count > run['hof_count'] or view.s.map == MAPS['HALL_OF_FAME']


class Trainer(Kind):
    kind = 'trainer'
    category = 'exploration'
    about = 'battle the trainers of a map not yet beaten'
    params = (MAP,)

    def key(self, p):
        # One trip is for the whole map, whoever of it the project names for an older version (_draw_places).
        return super().key({**p, 'fragment': ''})

    @staticmethod
    def beside(s, m):
        """Where to stand to meet each trainer left on map ``m``. On Cycling Road only their body stops the
        Bicycle, so they are met from above."""
        return tuple(spot for _, person in c.unbeaten(s).get(m, ()) for spot in approaches_to(m, person, person[:2])
                     if m != CYCLING_HILL or spot[3] == 'down')

    def target(self, view, p):
        beside = self.beside(view.s, p['map'])
        return Goal('collect_trainer', 'Meet an unbeaten trainer', 'Explore and earn experience and supplies',
                    tuple(spot[:3] for spot in beside), beside[0][3] if beside else None, True, approaches=beside)

    def finished(self, view, run):
        super().finished(view, run)
        return not self.beside(view.s, run['map'])


class Explore(Kind):
    kind = 'explore'
    category = 'exploration'
    about = 'visit an area not yet explored'
    params = (MAP,)

    def target(self, view, p):
        return Goal('collect_explore', 'Explore ' + c.place(p['map']), 'Visit an area that has not been explored',
                    (tuple(p['target']),))

    def finished(self, view, run):
        super().finished(view, run)
        s = view.s
        return (s.map, s.x, s.y) == tuple(run['target'])


class Prize(Kind):
    kind = 'prize'
    about = 'exchange Game Corner coins for a Pokémon'
    params = (SPECIES,)
    # The coins held when the visit started, so the coins it buys are its gain.
    run = BASE_RUN | {'initial_coins'}

    def finished(self, view, run):
        # A visit that buys coins and then stops on the rematch floor made progress, so it gets no stand-down.
        bought = view.s.coins - run.setdefault('initial_coins', view.s.coins)
        if bought > 0:
            run.setdefault('gains', {})['coins'] = bought
        return super().finished(view, run)

    def target(self, view, p):
        s, collection = view.s, view.collection
        if not dict(s.items).get(ITEMS['COIN_CASE']):
            # The man by the diner's top left corner gives the case (CeladonDinerGymGuideText in pokered).
            return gift(view, object_goal('collect_coins', 'Get the Coin Case', 'Prepare to exchange coins for Porygon',
                                          'CELADON_DINER', 'GYM_GUIDE'))
        cost = c.PORYGON_COINS.get(collection.version, 9999)
        if s.coins < cost:
            # Under funds_needed a League rematch for prize money comes before new Pokédex entries.
            from .ledger import funds_needed
            if s.money - c.COINS_PRICE < funds_needed(s):
                collection.remaining = 0
                return None
            return at('collect_coins', 'Save coins for Porygon', f'{s.coins} of {cost} coins saved', 'GAME_CORNER', 5, 8, 'up')
        return at('collect_prize', 'Collect Porygon', 'Exchange saved coins for a new Pokédex entry', 'GAME_CORNER_PRIZE_ROOM', 4, 3, 'up')


class Rod(Kind):
    kind = 'rod'
    category = 'supplies'
    about = 'get a fishing rod'
    params = (ITEM,)

    def target(self, view, p):
        return gift(view, object_goal('collect_rod', 'Obtain ' + p['item'].replace('_', ' ').title(),
                                      'Unlock more fishing encounters', p['room'], 'FISHING_GURU'))


class Amber(Kind):
    kind = 'amber'
    about = 'collect the Old Amber from the museum'
    params = (ITEM,)

    def target(self, view, p):
        return gift(view, object_goal('collect_amber', 'Collect Old Amber', 'Revive Aerodactyl at the Cinnabar lab',
                                      'MUSEUM_1F', 'SCIENTIST2'))


class Partner(Kind):
    """A kind that works with one held Pokémon, the trainee, which may come out of a box first."""

    def step(self, view, p):
        collection, s = view.collection, view.s
        if p.get('trainee_key') and len(collection.partner_matches(s, p)) != 1:
            return None
        index = collection.trainee(s, p)
        if index is None:
            if p.get('trainee_key'):
                matches = [mon for mon in collection.partner_matches(s, p) if 'party_index' not in mon]
                if len(matches) != 1:
                    return None
                p['box'] = matches[0]['box']
            else:
                # A visit in between may have put it into another box.
                boxes = {mon['box'] for mon in s.storage_entries() if mon['species'] == p['parent']}
                if s.stored_pokemon and not boxes:
                    return None
                if boxes and p.get('box') not in boxes:
                    p['box'] = min(boxes)
            if not c.partner_exchange_possible(s):
                return None
            return Goal('party_collection', 'Withdraw a training partner',
                        'Keep the main battlers and bring a reserve out of storage', c.CENTERS, 'up', True)
        return self.work(view, p, index)

    def work(self, view, p, index):
        """The goal once the trainee is in the party at ``index``."""
        return None


class Evolve(Partner):
    kind = 'evolve'
    run = BASE_RUN | {'initial_experience', 'box'}
    category = 'evolution'
    about = 'evolve a held Pokémon'
    params = (SPECIES, PARENT)

    def key(self, p):
        key = super().key(p)
        if p.get('trainee_key'):
            key += ':' + p['trainee_key']
        return key

    def work(self, view, p, index):
        s, version = view.s, view.collection.version
        mon = s.party[index]
        evo = p['evolution']
        if evo['method'] == 'item':
            wait_for = None if p.get('request') or p.get('spare') else evolution_wait(asdict(mon), evo)
            if wait_for:
                level, move = wait_for
                return Goal('collect_train', f'Learn {move_name(move)} before evolving',
                            f'Train {mon.nick or c.name(p["parent"])} to level {level} before using a stone',
                            c.evolution_training_targets(version, mon.level), kind=TRAIN,
                            choice=Choice(mon, index, level))
            if not dict(s.items).get(ITEMS[evo['requirement']]):
                if evo['requirement'] == 'MOON_STONE':
                    # The policy's purchase plan (requests.moon_stone_plan) buys it at the Champion counter.
                    return Goal('collect_stone', 'Buy a Moon Stone', 'The Champion counter in Celadon sells it',
                                (requests.counter('MOON_STONE'),))
                return at('collect_stone', 'Buy an evolution stone',
                          'Evolve a Pokémon it can spare' if p.get('spare') else 'Complete another Pokédex entry',
                          'CELADON_MART_4F', 5, 5, 'down')
            return Goal('collect_evolve', 'Evolve ' + c.name(p['parent']), 'Use ' + evo['requirement'].replace('_', ' ').title(),
                        ((s.map, s.x, s.y),))
        # A trainee already past the evolution's level evolves at its next level up.
        return Goal('collect_train', 'Train ' + c.name(p['parent']) + ' toward ' + c.name(p['species']),
                    f'Work toward level {evo["requirement"]}, then resume other activities',
                    c.evolution_training_targets(version, mon.level), kind=TRAIN,
                    choice=Choice(mon, index, max(mon.level + 1, evo['requirement'])))


class Train(Partner):
    kind = 'train'
    run = BASE_RUN | {'parent', 'initial_experience', 'training_session', 'box'}
    category = 'training'
    clock = training.TRAINING_BUDGET
    about = 'train a held Pokémon to a level'
    params = (PARENT, ('target_level', 'level', 'the level to reach'))

    def key(self, p):
        key = f'train:{p.get("trainee_key") or p["parent"]}:{p["target_level"]}'
        if p.get('scoped_partner'):
            key += ':' + str(p['parent']) + ':' + p.get('trainee_nick', '')
        return key

    def work(self, view, p, index):
        mon = view.s.party[index]
        return Goal('collect_train', f'Train {mon.nick or c.name(mon.species)} to level {p["target_level"]}',
                    f'Level {mon.level} of {p["target_level"]}. Stay with this partner while training is productive',
                    c.training_targets(view.collection.version, mon.level), kind=TRAIN,
                    choice=Choice(mon, index, p['target_level']))

    def finished(self, view, run):
        super().finished(view, run)
        return view.trainee is not None and view.s.party[view.trainee].level >= run['target_level']

    def label(self, run):
        return f'{c.name(run["parent"])} toward level {run["target_level"]}'


class DayCare(Kind):
    """Leave a boxed copy at the Day Care to walk to level 100, or take it back to a box at 100."""
    kind = 'day_care'
    category = 'training'
    about = 'leave a held Pokémon at the Day Care to reach level 100'
    params = (PARENT,)

    def key(self, p):
        # The return leg that brings a lent seat home stands down apart from its errand.
        return f'day_care:{p["trainee_key"]}' + (':return' if p.get('return_leg') else '')

    def step(self, view, p):
        move = c.Collection.day_care_move(view.s, p)
        if not isinstance(move, tuple):
            return None
        name = p.get('trainee_nick') or c.name(p['parent'])
        if move[0] == 'give':
            return object_goal('collect_day_care', f'Leave {name} at the Day Care',
                               'It gains a level for each walk while it waits there', 'DAYCARE', 'DAYCARE_GENTLEMAN')
        if move[0] == 'take':
            return object_goal('collect_day_care', f'Take {name} back from the Day Care',
                               'It reached level 100', 'DAYCARE', 'DAYCARE_GENTLEMAN')
        return Goal('party_collection', 'Swap a Pokémon at the PC', f'Carry {name} between the boxes and the Day Care',
                    c.CENTERS, 'up', True)

    def finished(self, view, run):
        move = c.Collection.day_care_move(view.s, run)
        return move if isinstance(move, Abandon) else move is None

    def label(self, run):
        return f'{c.name(run["parent"])} at the Day Care'


class Sight(Kind):
    """A visit to a place for the sight of it (planning/sights.py)."""
    kind = 'sight'
    category = 'exploration'
    about = 'visit a place or a person for the fun of it'
    run = BASE_RUN | places.RUN

    def key(self, p):
        return f'sight:{p["sight"]}'

    def target(self, view, p):
        row = sights.BY_KEY[p['sight']]
        return sights.goal(view.s, row, sights.stop_of(view.s, row, p), c.CENTERS)

    def finished(self, view, run):
        row = sights.BY_KEY[run['sight']]
        if row.lost and not run['stop'] and not sights.ready(view.s, row):
            return Abandon('The money for coins went elsewhere')
        return places.finished(row, run, view.collection.clock,
                               bool(row.flag) and event_set(view.s.event_flags, row.flag))

    def label(self, run):
        return sights.BY_KEY[run['sight']].title


RULES = {rules.kind: rules for rules in (
    Grass(), Surf(), Fish(), Safari(), SafariVisit(), Static(), Gift(), Trade(), Fossil(), ReturnFossil(), Marathon(),
    Rematch(), Trainer(), Explore(), Prize(), Rod(), Amber(), Evolve(), Train(), DayCare(), Sight())}
OTHER = Kind()


def rules(method):
    return RULES.get(method, OTHER)
