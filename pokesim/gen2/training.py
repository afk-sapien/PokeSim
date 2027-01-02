"""Raise collected partners through normal battles, held items and evolution."""
from collections import Counter
from dataclasses import replace
import json

from .menus import ChangeBox, Give, PutAway, Remedy, Storage, StoreOne, Take, Toss, block_key
from .navigation import can_cut, can_surf
from pokecore.gen2.ram import calculated_stats, experience_at
from pokecore.identity import family
from ..pcvalue import SUPPLY, may_use_up, worth_levels
from ..planning.jobs import EVOLVE
from ..planning.stance import TRAIN
from ..progress_events import Choice
from ..stalls import ended
from .facts import facts
from .ledger import (LEAD_LAG, UNUSED, fight_room, fighter, fits, free_slot_task, kept_item, make_room, members_room, quantity,
                     room, tidy_goal)
from .requests import give_way, reads, stones, unasked
from .standdown import (TRAINING_DECISIONS, egg_key, exhausted, forget, kind_key, lead_key, monitor, project_scope,
                        rung_key, site_key, spend, stand_down, standing_down, train_key)
from . import kinds

SITE = 'SILVER_CAVE_ROOM_1'
# How many other maps a training project may fall back on.
SITES = 8
RED_SCALE_KEY = 'gift:exp_share:MR_POKEMONS_HOUSE'


def identity(mon):
    return [mon.trainer_id, list(mon.dvs)]


def begin(policy, project, snapshot=None):
    """Make ``project`` the training project and return it.

    A new trainee drops the item holder (share_holder) named for the old one. The trainee is its identity and its
    family root, since Pokémon of different families can share trainer and DVs. The start level is set here because
    journey can return before it reaches the trainee.
    """
    def trainee(record):
        record = record or {}
        return [record.get('identity'), family(record.get('species'))]

    if snapshot is not None and project is not None and 'start_level' not in project:
        mon = find(snapshot.party + snapshot.stored, project['identity'], project.get('species'))
        if mon is not None:
            project = project.replace(start_level=mon.level)
    if trainee(project) != trainee(policy.collection.get('training')):
        policy.collection.pop('share_holder', None)
    policy.collection['training'] = project
    return project


def find(mons, key, species=None):
    """The first of ``mons`` with the trainer ID and DVs in ``key``, or None.

    Two Pokémon can share both. A known species picks among them: that species first, then its evolution family.
    """
    root = None if species is None else family(species)
    first = None
    for mon in mons:
        if identity(mon) == key and (root is None or family(mon.species) == root):
            if species is None or mon.species == species:
                return mon
            first = first or mon
    return first


def wild_levels(policy):
    """The top wild level of each map with walking encounters (grass or cave floor). Shared, so callers only read it."""
    return facts(policy).answer('wild levels', (policy.data.encounters,), _wild_levels, policy.data.encounters)


def _wild_levels(encounters):
    top = {}
    for row in encounters:
        if row['method'] == 'grass':
            top[row['map']] = max(top.get(row['map'], 0), row['level'])
    return top


def walk_points(policy, snapshot, mid):
    """The encounter tiles of map ``mid`` the player can reach from here. A cave lists every floor tile, even those
    outside its walls."""
    from .collection import encounter_points
    if mid not in wild_levels(policy):
        return []
    points = encounter_points(policy, snapshot, mid, 'grass')
    if not points:
        return []
    regions = policy.nav.regions
    # The same Cut and Surf test as the walk itself, or the walk finds no route to the tile picked here.
    cut, surf = can_cut(snapshot), can_surf(snapshot)
    if regions.between(snapshot, cut, surf):
        # In a ledge jump nothing can be judged until the player lands, so every tile counts for now.
        return points
    def within(wanted):
        return [point for point in points if wanted & regions.memberships(mid, point[:2], cut, surf)]
    if snapshot.map == mid and (here := within(regions.memberships(mid, (snapshot.x, snapshot.y), cut, surf, arrive=True))):
        return here
    # Ground without an encounter tile, such as the shelf by the ladder in the first Silver Cave room, trains where
    # the walk off it ends.
    route = regions.route(snapshot, mid, [point[:2] for point in points], cut=cut, surf=surf)
    return within({route[-1][1][1]}) if route else []


def site(policy, snapshot, project, mon):
    """The map a training project walks, or None when no map can still train ``mon``.

    The project's own map comes first, then the others by the highest wild level the party's best member still
    outlevels. In Gen II every wild win pays experience below level 100.
    """
    if mon.level >= 100:
        return None
    data = policy.data
    top = wild_levels(policy)
    usable =lambda mid: mid in top and not standing_down(policy, site_key(mid))
    first = data.map_ids[project.get('map') or SITE]
    # On the map itself the walk waits while its collision loads (walk_goal).
    if usable(first) and (snapshot.map == first or walk_points(policy, snapshot, first)):
        return data.maps[first]['constant']
    best = max((row.level for row in snapshot.party if not row.egg), default=0)
    others = sorted((mid for mid in top if mid != first), key=lambda mid: (top[mid] > best, -top[mid]))
    return next((data.maps[mid]['constant'] for mid in others[:SITES]
                 if usable(mid) and walk_points(policy, snapshot, mid)), None)


def shareless(data, snapshot):
    """Whether the cartridge has lost its only Exp. Share, which no shop or person hands out again."""
    share = data.items['EXP_SHARE']
    return not dict(snapshot.items).get(share) and not any(mon.held_item == share for mon in snapshot.party + snapshot.stored)


# Refusals of one training project's item task before the project stands down.
ITEM_REFUSALS = 3


def share_room(data, snapshot, mon, item=None):
    """The item that moving ``item`` (by default the Exp. Share) to ``mon`` hands back and the bag has no room for,
    or None.

    The game takes the given item out of the bag before it puts the held one back, so a last copy frees its entry.
    """
    share = data.items['EXP_SHARE']
    item = item or share
    moving = {item, share}
    swap = mon.held_item if mon.held_item and mon.held_item != item else None
    if swap and not fits(data, snapshot, swap, leaving=item):
        return swap
    taken = [row.held_item for row in snapshot.party if row is not mon and row.held_item in moving]
    return next((entry for entry in dict.fromkeys(taken) if not fits(data, snapshot, entry)), None)


def trainee_index(policy, snapshot):
    project = policy.collection.get('training')
    if not project:
        return None
    mon = find((mon for mon in snapshot.party if not mon.egg), project['identity'], project.get('species'))
    return None if mon is None else snapshot.party.index(mon)


def trainee_slot(policy, snapshot):
    """The party slot of a trainee levelling without an Exp. Share, which leads so it joins every battle."""
    project = policy.collection.get('training')
    if not project or project.get('item'):
        return None
    slot = trainee_index(policy, snapshot)
    if slot is None:
        return None
    mon = snapshot.party[slot]
    if mon.held_item == policy.data.items['EXP_SHARE']:
        return None
    if not (shareless(policy.data, snapshot)
            or share_room(policy.data, snapshot, mon, held_wanted(policy, snapshot, project, mon))):
        return None
    return slot


# Levels a fighter on the training walk keeps over the site's top wild level.
LEAD_MARGIN = 5


def walk_top(policy):
    """The top wild level of the map the training walk trains on, or None off the training walk."""
    goal = policy.goal
    if goal is None or goal.key != 'collection_train' or not policy.collection.get('training'):
        return None
    return wild_levels(policy).get(policy.data.map_ids.get(goal.map_name))


def walk_fit(policy, mon, top):
    """Whether ``mon`` can fight on a training walk whose map's top wild level is ``top``. The walk's fighters, its
    lead and the trainee's item must all go by this one test."""
    return (top is not None and not mon.egg and mon.level >= top + LEAD_MARGIN
            and bool(fighter(policy.data, mon).strong_max))


def walk_fighters(policy, snapshot):
    """The party slots that can fight on the training walk, each with its room (ledger.fight_room). None off the walk
    and when no member is fit, where the usual heal and lead rules apply."""
    top = walk_top(policy)
    if top is None:
        return None
    data, party = policy.data, snapshot.party
    fit = [i for i, mon in enumerate(party) if walk_fit(policy, mon, top)]
    if not fit:
        return None
    rooms = {i: fight_room(data, party[i]) for i in fit}
    return {i: room for i, room in rooms.items() if room}


def walk_map(policy, project, map_name=None):
    if map_name:
        return map_name
    goal = getattr(policy, 'goal', None)
    if goal is not None and goal.key == 'collection_train':
        return goal.map_name
    return project.get('site') or SITE


def walk_lead(policy, project, mon, map_name=None):
    """Whether the trainee ``mon`` leads the training walk: it is fit for the walk's map and has not given the lead
    back (heal_trip). The Lucky Egg pays only the member that fights, so this also decides who holds it."""
    top = wild_levels(policy).get(policy.data.map_ids.get(walk_map(policy, project, map_name)))
    return walk_fit(policy, mon, top) and not standing_down(policy, lead_key(project))


def share_lead(policy, snapshot, slot):
    if walk_top(policy) is None:
        return False
    return walk_lead(policy, policy.collection['training'], snapshot.party[slot])


def sealed(policy, snapshot):
    """Whether party and boxes are so full that stored Pokémon and what they hold are out of reach."""
    return len(snapshot.party) >= 6 and bool(getattr(policy, 'no_room', lambda snapshot: False)(snapshot))


def held_wanted(policy, snapshot, project, mon, map_name=None):
    """The item the trainee ``mon`` holds on the walk: the Lucky Egg while it leads the walk, else the Exp. Share.

    The egg pays a trainee that wins its battles alone half again, and the share pays it nothing more. Behind a
    partner only the share pays. The egg is wanted only when it can be had and the bag can take what the swap
    hands back.
    """
    data = policy.data
    share, egg = data.items['EXP_SHARE'], data.items.get('LUCKY_EGG')
    if egg is None:
        return share
    if not (dict(snapshot.items).get(egg) or any(row.held_item == egg for row in snapshot.party)
            or not sealed(policy, snapshot) and any(row.held_item == egg for row in snapshot.stored)):
        return share
    if not walk_lead(policy, project, mon, map_name) or standing_down(policy, egg_key(project)):
        return share
    blocked = share_room(data, snapshot, mon, egg)
    return share if blocked and not room(data, snapshot, 'collection_tidy', blocked) else egg


def holder_out(policy, snapshot):
    """Whether the holder named for the trainee's item is in the party, by name alone."""
    state = policy.collection
    wanted = state.get('share_holder')
    return bool(wanted and state.get('training')) and any(identity(row) == wanted for row in snapshot.party)


def item_elsewhere(data, snapshot, mon, item):
    """The party slot that must hand something over before ``mon`` walks with ``item``, or None. A partner's Exp.
    Share must go too, since it would take half of each battle."""
    moving = {item, data.items['EXP_SHARE']}
    return next((i for i, row in enumerate(snapshot.party) if row is not mon and row.held_item in moving), None)


def note_item(policy, snapshot):
    """Forget the holder named for the trainee's item once the trainee holds it. Called whichever work is picked, or
    the holder keeps a party slot the eggs could have."""
    state = policy.collection
    project = state.get('training')
    if not project or not state.get('share_holder'):
        return
    mon = find(snapshot.party, project['identity'], project.get('species'))
    if mon is None:
        return
    item = held_wanted(policy, snapshot, project, mon)
    if mon.held_item == item and item_elsewhere(policy.data, snapshot, mon, item) is None:
        state.pop('share_holder')


def giving(policy, snapshot):
    """Whether the give of the trainee's item is under way. The game takes a given item out of the bag some frames
    before the trainee holds it, so for a moment it is in neither place."""
    give, current = getattr(policy, 'menu', None), getattr(policy, 'goal', None)
    return (current is not None and current.key == 'collection_equip' and isinstance(give, Give)
            and not give.finished(snapshot))


def handing_over(policy, snapshot):
    """Whether the Take and the give of the trainee's item come next or run. It goes by the item as well as the
    holder's name, since a copy alike in trainer and DVs can hold something else."""
    if giving(policy, snapshot):
        return True
    if not holder_out(policy, snapshot):
        return False
    state = policy.collection
    wanted, project = state['share_holder'], state['training']
    trainee = find(snapshot.party + snapshot.stored, project['identity'], project.get('species'))
    item = trainee is not None and held_wanted(policy, snapshot, project, trainee)
    return bool(item) and (bool(dict(snapshot.items).get(item))
                           or any(row.held_item == item and identity(row) == wanted for row in snapshot.party))


def item_holder(policy, snapshot):
    """The Pokémon the running trip to the PC fetches the trainee's item from, or None. Copies alike in trainer and
    DVs all answer to the holder's name, so the item must match too, or a copy in the party ends every fetch."""
    state, goal = policy.collection, policy.goal
    wanted, project = state.get('share_holder'), state.get('training')
    if not wanted or not project or goal is None or goal.key != 'collection_train_pc':
        return None
    trainee = find(snapshot.party + snapshot.stored, project['identity'], project.get('species'))
    item = trainee is not None and held_wanted(policy, snapshot, project, trainee)
    return next((row for row in snapshot.party + snapshot.stored
                 if item and row.held_item == item and identity(row) == wanted), None)


def egg_fetch(policy, snapshot):
    """Whether the running trip to the PC fetches the Lucky Egg. A stall there costs the egg, never the project."""
    mon = item_holder(policy, snapshot)
    return mon is not None and mon.held_item == policy.data.items.get('LUCKY_EGG')


def stored_holder(policy, snapshot):
    """The boxed Pokémon the trainee's walk will fetch its item from, or None. A hatching trip brings it out in the
    same box session."""
    project = policy.collection.get('training')
    if not project or project.get('item'):
        return None
    mon = find(snapshot.party, project['identity'], project.get('species'))
    if mon is None:
        return None
    item = held_wanted(policy, snapshot, project, mon)
    if dict(snapshot.items).get(item) or any(row.held_item == item for row in snapshot.party):
        return None
    return next((row for row in snapshot.stored if row.held_item == item), None)


# Faints, or heal trips in a row with fewer wins between them, after which a leading trainee gives the lead back.
LEAD_FALLS = 2
# Faints without a level between them after which another Pokémon trains.
TRAINEE_FALLS = 3


def falls_key(project):
    return 'falls:' + train_key(project['identity'])


def heal_trip(policy, snapshot):
    """Count a heal trip that the trainee's own wear called for. After LEAD_FALLS a leading one gives the lead back to a
    partner, and after TRAINEE_FALLS it rests, each until the stand-down's wait runs out. The monitor's tables keep the
    counts through a reload."""
    slot, project = trainee_index(policy, snapshot), policy.collection.get('training')
    if slot is None:
        return
    mon = snapshot.party[slot]
    if not mon.hp and exhausted(policy, falls_key(project), TRAINEE_FALLS):
        stand_down(policy, train_key(project['identity']))
        policy.collection['training'] = None
        return
    if slot == trainee_slot(policy, snapshot) or not share_lead(policy, snapshot, slot):
        return
    if 0 not in members_room(policy.data, [mon]).values():
        return
    key = lead_key(project)
    fell = not mon.hp and exhausted(policy, 'fell:' + key, LEAD_FALLS)
    forget(policy, 'win:' + key)
    short = exhausted(policy, 'trip:' + key, LEAD_FALLS)
    if fell or short:
        stand_down(policy, key)


def training_spent(policy, snapshot):
    """Whether the training walk needs a Pokémon Center, or None to leave it to the usual rule.

    A fainted Pokémon gains no experience. A leading trainee's own wear also sends the party to heal, but one that
    only holds the share heals once it faints.
    """
    able = walk_fighters(policy, snapshot)
    if able is None:
        return None
    if not able:
        return True
    slot = trainee_index(policy, snapshot)
    if slot is None:
        return False
    mon = snapshot.party[slot]
    if slot == trainee_slot(policy, snapshot) or share_lead(policy, snapshot, slot):
        return 0 in members_room(policy.data, [mon]).values()
    return not mon.hp


def training_lead(policy, snapshot):
    """The party slot that leads the training walk, or None to leave the lead to the usual rule. A leading trainee
    gains a participant's share of each battle on top of the Exp. Share's."""
    able = walk_fighters(policy, snapshot)
    if not able:
        return None
    trainee = trainee_index(policy, snapshot)
    if trainee in able:
        if share_lead(policy, snapshot, trainee):
            return trainee
        able = {slot: room for slot, room in able.items() if slot != trainee}
        if not able:
            return None
    if 0 in able:
        return 0
    return max(able, key=able.get)


def level_lead_slot(party):
    """The slot the level reorder moves to the front, or None when the lead keeps its place."""
    strongest = max((i for i, mon in enumerate(party) if not mon.egg), key=lambda i: party[i].level, default=0)
    return strongest if strongest and party[strongest].level > party[0].level + LEAD_LAG else None


def happiness_levels(friendship):
    """Level ups needed to reach evolution friendship, using the cartridge's +5, +3 and +2 tiers."""
    levels = 0
    while friendship < 220:
        friendship += 5 if friendship < 100 else 3 if friendship < 200 else 2
        levels += 1
    return levels


def spendable(policy, snapshot, mon):
    """Whether the held ``mon`` may be used up (pcvalue.may_use_up)."""
    rated = policy.pc_rated(snapshot)
    # The rating may come from an equal earlier snapshot, and it has the order of this one.
    return may_use_up(rated, next(row for row, other in zip(rated, (*snapshot.party, *snapshot.stored)) if other is mon))


def keeps_form(policy, snapshot, slot):
    """Whether the party member in ``slot`` must not evolve now: no person asked about it, its evolutions bring nothing
    new, and its species would lose the one that stays."""
    from .collection import prerequisites
    mon = snapshot.party[slot]
    later = {evo['species'] for evo in policy.data.species[mon.species]['evolutions']}
    return (bool(later and unasked(policy, [mon])) and later <= {*snapshot.owned} - {*prerequisites(policy, snapshot)}
            and not spendable(policy, snapshot, mon))


def requested(policy, snapshot, demand, species, mon, *, item=True):
    """Whether cable demand wants ``mon`` to evolve into ``species``, and ``mon`` may be used up.

    That is for a family with no wild source, or with ``item`` any family when ``mon`` could travel and no copy here
    can. A party copy the peer store would box counts as able to travel.
    """
    from pokecore.gen2.breeding import single_source
    from .collection import peer_store_slots
    data = policy.data
    if not demand.get(species) or mon is None or not spendable(policy, snapshot, mon):
        return False
    copies = [other for other in snapshot.party + snapshot.stored if other.species == species and not other.egg]
    if species in single_source(data) and len(copies) <= demand[species]:
        return True
    return (item and could_travel(mon)
            and not any(spare_copy(data, snapshot, other) for other in unasked(policy, copies))
            and not any(snapshot.party[slot].species == species
                        for slot in peer_store_slots(policy, snapshot, trainee=False)))


def could_travel(mon):
    """Whether nothing lasting keeps this copy from automatic trading. Must match the rules of trading._kept."""
    return not mon.shiny and tuple(mon.dvs) != (15,) * 5 and sum(mon.stat_exp) < 20000


def spare_copy(data, snapshot, mon):
    """Whether automatic trading could offer this copy. Must match trading._kept and trading.offers."""
    return mon.box is not None and kept_item(data, snapshot, mon, trade=True) is None and could_travel(mon)


def stone_needed(data, snapshot, item, keep):
    """Whether ``item`` would evolve another partner here into an entry this cartridge still lacks."""
    return any(evo['method'] == 'item' and data.items.get(evo['requirements'][0]) == item
               and evo['species'] not in snapshot.owned and mon is not keep
               for mon in snapshot.party + snapshot.stored if not mon.egg
               for evo in data.species[mon.species]['evolutions'])


def wrong_time(evo, current_time):
    if evo['method'] != 'happiness':
        return False
    return (evo['requirements'][0] == 'TR_NITE' and current_time != 'night'
            or evo['requirements'][0] == 'TR_MORNDAY' and current_time == 'night')


def spares(rated, snapshot):
    """{(box, position): its row of ``rated``, the PC's rating} of the Pokémon that may evolve with no entry to gain: another
    copy stays, and neither a person, a plan nor a linked game counts on this one."""
    copies = Counter(mon.species for mon in snapshot.party + snapshot.stored if not mon.egg)
    free = {(mon.box, mon.position) for mon in snapshot.stored if copies[mon.species] > 1 and not mon.shiny and not mon.egg}
    return {row.entry.slot: row for row in rated if row.entry.slot in free and row.reason != SUPPLY
            and not (row.entry.locked or row.entry.role or row.entry.requested or row.entry.friend)}


def outgrows(rated, row, species):
    """Whether ``row`` is missed once it is a ``species``: it may not be used up, or it is the best of its own and would
    be one more spare there."""
    return (not may_use_up(rated, row)
            or row.status == 'floor' and not worth_levels(rated, row.entry, [species], False, None))


def projects(policy, snapshot, current_time, demand=None, spare=False):
    """The evolutions a new entry, a plan or a linked game needs, or with ``spare`` those of Pokémon nothing needs."""
    from .collection import prerequisites
    data, needed = policy.data, prerequisites(policy, snapshot)
    demand = demand or {}
    # A stone a person's request needs stays for it.
    inventory = Counter(dict(snapshot.items)) - stones(policy)
    rated = policy.pc_rated(snapshot) if spare else ()
    free = spares(rated, snapshot)

    def wanted(mon, evo):
        if spare:
            row = free.get((mon.box, mon.position))
            return row is not None and not outgrows(rated, row, evo['species'])
        return (evo['species'] not in snapshot.owned or evo['species'] in needed
                or requested(policy, snapshot, demand, evo['species'], mon, item=evo['method'] == 'item'))
    rows = []
    for mon in unasked(policy, snapshot.party + snapshot.stored):
        for evo in () if mon.egg else data.species[mon.species]['evolutions']:
            if evo['method'] == 'trade' or not wanted(mon, evo):
                continue
            # The last stone of its kind is no spare.
            item = usable_stone(data, snapshot, mon, evo, inventory, 1 + spare) if evo['method'] == 'item' else None
            cost = level_cost(data, mon, evo, current_time) if evo['method'] != 'item' else 0 if item else None
            if cost is not None:
                rows.append((cost, mon.box is not None, mon.species, identity(mon), evo['species'], item))
    return rows


def usable_stone(data, snapshot, mon, evo, inventory, least):
    """The item that evolves ``mon`` when the bag holds ``least`` of it to spend, or None."""
    item = data.items[evo['requirements'][0]]
    if inventory.get(item, 0) < least:
        return None
    # A stone spent on a peer's request must not be the one this cartridge's own entry needs.
    if evo['species'] in snapshot.owned and inventory[item] < 2 and stone_needed(data, snapshot, item, mon):
        return None
    return item


def level_cost(data, mon, evo, current_time):
    """The experience ``mon`` still needs to evolve by level, stats or friendship, or None when it cannot now."""
    method, requirements = evo['method'], evo['requirements']
    level = mon.level + 1
    if method == 'happiness':
        if wrong_time(evo, current_time):
            return None
        level = mon.level + max(1, happiness_levels(mon.friendship))
    elif method in {'level', 'stat'}:
        level = max(level, int(requirements[0]))
    if level > 100:
        return None
    if method == 'stat':
        stats = calculated_stats(data.species[mon.species]['stats'], level, mon.dvs, mon.stat_exp)
        if requirements[1] != ('ATK_LT_DEF' if stats[1] < stats[2] else 'ATK_GT_DEF' if stats[1] > stats[2] else 'ATK_EQ_DEF'):
            return None
    return experience_at(level, data.species[mon.species]['growth']) - mon.experience


def kept_projects(policy, snapshot, current_time):
    """``projects`` for this policy, kept in its facts until what it reads changes. ``inputs`` must name everything
    it reads and hold nothing that is edited in place."""
    from .collection import peer_store_slots, prerequisites
    demand = getattr(policy, 'demand', None) or {}
    inputs = (snapshot.party, snapshot.stored, snapshot.items, snapshot.owned, current_time,
              tuple(sorted(demand.items())), prerequisites(policy, snapshot),
              tuple(peer_store_slots(policy, snapshot, trainee=False)), reads(policy))
    return list(facts(policy).answer('training projects', inputs,
                                     lambda: projects(policy, snapshot, current_time, demand)))


def kept_spares(policy, snapshot, current_time):
    """The ``projects`` of the spares, kept until the held Pokémon, the bag or the rating's inputs change."""
    inputs = policy.rating_key(snapshot), snapshot.items, current_time, reads(policy)
    return facts(policy).answer('spare projects', inputs, lambda: projects(policy, snapshot, current_time, spare=True))


def next_project(policy, snapshot, current_time, terminal, spare, closed):
    """The record of the next project, or None. ``closed`` says that the PC hands nothing over."""
    def ready(rows):
        return [row for row in rows if not standing_down(policy, train_key(row[3])) and not (row[1] and closed)]
    rows, extra = kept_projects(policy, snapshot, current_time), {'terminal': False}
    if not rows and terminal:
        species, extra = policy.data.species, {'terminal': True}
        rows = [(experience_at(100, species[mon.species]['growth']) - mon.experience,
                 mon.box is not None, mon.species, identity(mon), mon.species, None)
                for mon in unasked(policy, snapshot.party + snapshot.stored) if not mon.egg and mon.level < 100]
    rows = ready(rows)
    if not rows and spare:
        rows, extra = ready(kept_spares(policy, snapshot, current_time)), {'terminal': False, 'spare': True}
    if not rows:
        return None
    wait = policy.turns.rotation.wait
    # A spare whose next form is held at level 100 brings the least.
    raised = {mon.species for mon in snapshot.party + snapshot.stored if mon.level >= 100} if extra.get('spare') else ()
    _, _, species, key, target, item = min(rows, key=lambda row: (row[4] in raised, wait(EVOLVE, family(row[2]), True), row))
    return {'identity': key, 'target': target, 'item': item, 'species': species, **extra}


def journey(policy, snapshot, mem, Goal, *, terminal=False, hatch=True, spare=False):
    """The goal of the training project, or of the next one. ``spare`` also evolves Pokémon nothing needs."""
    data, state = policy.data, policy.collection
    give_way(policy)
    if giving(policy, snapshot):
        return policy.goal
    from .breeding import hatching
    # Training is the walking time that hatches eggs, so stored eggs join the party first. ``hatch`` is False when
    # the caller has asked for the hatching trip already.
    goal = hatching(policy, snapshot, Goal) if hatch else None
    if goal:
        return goal
    project = state.get('training')
    if project and project.get('terminal') and not project.get('level_goal') and not terminal:
        state['training'] = None
    if project and project.get('postgame') and not terminal:
        # Postgame training only runs from postgame.journey, but an evolution for the Pokédex replaces it at once.
        current_time = ('morning', 'day', 'night')[min(2, mem.byte('wTimeOfDay'))]
        if not kept_projects(policy, snapshot, current_time):
            return None
        state['training'] = None
    share = data.items['EXP_SHARE']
    inventory = dict(snapshot.items)
    missing = shareless(data, snapshot)
    if missing and inventory.get(data.items['RED_SCALE']) and not standing_down(policy, RED_SCALE_KEY):
        # Mr. Pokémon keeps the Exp. Share and the scale while the Items pocket is full.
        goal = make_room(policy, snapshot, share, RED_SCALE_KEY)
        if goal is None:
            return policy.person(snapshot, 'exp_share', 'Exchange the Red Scale for Exp. Share',
                                 'MR_POKEMONS_HOUSE', 'MrPokemonsHouse_MrPokemonScript')
        if goal:
            return goal
    current_time = ('morning', 'day', 'night')[min(2, mem.byte('wTimeOfDay'))]
    project = state.get('training')
    from .collection import prerequisites
    demand = getattr(policy, 'demand', {})
    if (project and project.get('request') is None and not (project.get('terminal') or project.get('spare'))
            and project['target'] in snapshot.owned
            and project['target'] not in prerequisites(policy, snapshot)):
        source = find(snapshot.party + snapshot.stored, project['identity'], project.get('species'))
        if not requested(policy, snapshot, demand, project['target'], source, item=bool(project.get('item'))):
            state['training'] = project = None
    if project and standing_down(policy, train_key(project['identity'])):
        state['training'] = project = None
    closed = sealed(policy, snapshot)
    if project is None:
        fresh = next_project(policy, snapshot, current_time, terminal, spare, closed)
        if fresh is None:
            return None
        project = begin(policy, kinds.project(fresh), snapshot)
    mon = find(snapshot.party + snapshot.stored, project['identity'], project.get('species'))
    reached = mon is not None and not project.get('item') and mon.level >= project.get('level_goal', 100)
    if mon is None or mon.species != project['species'] and not project.get('terminal') or reached:
        if reached and mon.level > project.get('start_level', mon.level):
            # A goal met at the project's first decision, as by a copy alike in identity, ran nothing.
            ended(policy)
        state['training'] = None
        return None
    if project.get('terminal'):
        project = state['training'] = project.replace(species=mon.species, target=mon.species)
    place = None if project['item'] else site(policy, snapshot, project, mon)
    if place is None and not project['item']:
        state['training'] = None
        return None
    project = state['training'] = project.replace(site=place, start_level=project.get('start_level', mon.level))
    spot = {'map_name': place} if place else {}
    evo = next((evo for evo in data.species[mon.species]['evolutions'] if evo['species'] == project['target']), None)
    if (evo and not project.get('terminal') and wrong_time(evo, current_time)
            and happiness_levels(mon.friendship) <= 1 and mon.held_item != data.items['EVERSTONE']):
        # The next level evolves this Eevee, by day into Espeon and at night into Umbreon. The Exp. Share would
        # level it in any battle, so it waits without the share.
        if mon.box is None and mon.held_item == share:
            state['take_slot'] = snapshot.party.index(mon)
            return tidy_goal(policy, snapshot, Goal, share) or Goal(
                'collection_take', f'Hold {mon.name} back until the time of day suits',
                data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y)
        state['training'] = None
        return None
    if mon.held_item == data.items['EVERSTONE']:
        state['take_slot'] = snapshot.party.index(mon) if mon.box is None else None
        if mon.box is None:
            return tidy_goal(policy, snapshot, Goal, mon.held_item) or Goal(
                'collection_take', 'Remove Everstone before evolution', data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y)
    if mon.box is not None and closed:
        state['training'] = None
        return None
    # A carried egg with no spare beside it hatches first, so the swap never stores a field move holder.
    from .breeding import hatch_walk
    walk = hatch_walk(policy, snapshot)

    def pc_step(label):
        # The PC step is priced as the walk it prepares (Goal.trip), or it outranks work the walk loses to and the
        # two swap the party back and forth.
        trip = None if project['item'] else walk_goal(policy, snapshot, Goal, lambda: f'Train {mon.name}', **spot)
        return replace(policy.storage_goal(snapshot), key='collection_train_pc', label=label, trip=trip)

    if mon.box is not None:
        if walk:
            return walk_goal(policy, snapshot, Goal, lambda: f'Walk to hatch the egg before {mon.name} joins', **spot)
        return pc_step(f'Prepare {mon.name} for training')
    if project['item']:
        return Goal('collection_evolve_item', f'Evolve {mon.name}', data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y)
    # For the Stats page. A trainee past its evolution level evolves at the next level up. Friendship names no level.
    level = (project.get('level_goal', 100) if project.get('terminal')
             else max(mon.level + 1, int(evo['requirements'][0])) if evo and evo['method'] in {'level', 'stat'} else None)
    choice = Choice(mon, next(i for i, row in enumerate(snapshot.party) if row is mon), level)
    item = held_wanted(policy, snapshot, project, mon, place)
    blocked = share_room(data, snapshot, mon, item)
    if blocked and not (missing and item == share):
        goal = tidy_goal(policy, snapshot, Goal, blocked)
        if goal:
            return goal
    if missing and item == share or blocked:
        # The only Exp. Share is gone for good or cannot be moved, so the trainee leads and is switched out of a
        # battle it cannot win, which still splits the experience with it.
        target = 'level ' + str(project.get('level_goal', 100)) if project.get('terminal') else data.species[project['target']]['name']
        return walk_goal(policy, snapshot, Goal, lambda: f'Train {mon.name} toward {target} in the lead', choice=choice, **spot)
    other = item_elsewhere(data, snapshot, mon, item)
    if mon.held_item != item or other is not None:
        name = data.item_names.get(item, 'the item')
        if other is not None:
            state['take_slot'] = other
            taken = snapshot.party[other].held_item
            label = ('Pass Exp. Share to the next partner' if item == share
                     else f'Take {data.item_names.get(taken, "the item")} for {mon.name}')
            return tidy_goal(policy, snapshot, Goal, taken) or Goal(
                'collection_take', label, data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y)
        if not inventory.get(item):
            # The share stays on the trainee until a boxed egg is in hand.
            holder = next((row for row in snapshot.stored if row.held_item == item), None)
            if holder and closed:
                return None
            if holder:
                # Named now, so the hatching trip brings it out in the slot a hatched egg frees.
                state['share_holder'] = identity(holder)
            if holder and walk:
                return walk_goal(policy, snapshot, Goal, lambda: f'Walk to hatch the egg before fetching {name}', **spot)
            if holder:
                return pc_step(f'Retrieve {name} from storage')
            return None
        return Goal('collection_equip', f'Give {name} to {mon.name}', data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y)
    state.pop('share_holder', None)
    target = 'level ' + str(project.get('level_goal', 100)) if project.get('terminal') else data.species[project['target']]['name']
    return walk_goal(policy, snapshot, Goal, lambda: f'Train {mon.name} toward {target}', choice=choice, **spot)


def walk_goal(policy, snapshot, Goal, label, *, map_name=SITE, choice=None):
    """Walk encounter tiles, which trains the party and counts carried eggs down.

    ``choice`` is None for a walk that only hatches an egg. None when no encounter tile can be reached.
    """
    data = policy.data
    mid = data.map_ids[map_name]
    points = walk_points(policy, snapshot, mid)
    if not points and snapshot.map != mid:
        return None
    if not points:
        return Goal('collection_train', 'Wait for the training map to finish loading',
                    data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y, lead='train', choice=choice)
    if snapshot.map == mid:
        candidates = [(policy.nav.local(snapshot, [point[:2]], policy.memory), point) for point in points
                      if 0 < abs(point[0] - snapshot.x) + abs(point[1] - snapshot.y) <= 3]
        candidates = [(len(path), policy.nav.visits.get((mid, *point[:2]), 0), point)
                      for path, point in candidates if path]
        if candidates:
            x, y, _ = min(candidates)[2]
        else:
            x, y, _ = points[0]
    else:
        x, y = (9, 31) if map_name == 'SILVER_CAVE_ROOM_1' else points[0][:2]
    return Goal('collection_train', label(), map_name, x, y, kind=TRAIN, lead='train', choice=choice)


def tidy_tasks(state, snapshot, item, count):
    """The ways to put the tidy's ``item`` away, best first. The bin comes only after a full item PC refused the item,
    and never for one copy of a full stack or for a gift."""
    if state.get('tidy_one'):
        return (StoreOne(item, quantity(snapshot, item)),)
    if state.get('tidy_for'):
        return (PutAway(item, count),)
    return (PutAway(item, count), Toss(item, count))


def gift_tidy(policy, snapshot):
    """Put away the spare entry a reward, gift or pickup waits on (ledger.make_room). When the PC refuses it the tidy
    ends, and make_room picks another spare."""
    state = policy.collection
    item = state.get('tidy_item')
    count = dict(snapshot.items).get(item)
    if count:
        allowed = getattr(policy, 'allowed', lambda task, snapshot: True)
        task = next((task for task in tidy_tasks(state, snapshot, item, count) if allowed(task, snapshot)), None)
        if task is not None:
            policy.menu = task
            return 'a'
    for name in ('tidy_item', 'tidy_one', 'tidy_for'):
        state.pop(name, None)
    return 'b'


def store_unused(policy, snapshot):
    """Start to put the next item no plan uses into the PC. False with none left that the PC takes."""
    names = {policy.data.items.get(name) for name in UNUSED}
    tasks = (PutAway(item, count) for item, count in snapshot.items if item in names)
    task = next((task for task in tasks if policy.allowed(task, snapshot)), None)
    if task is not None:
        policy.menu = task
    return task is not None


def stored_slot(policy, snapshot, keep):
    """The slot of a full party that goes into the PC to make a place. An egg only hatches in the party, so it goes back
    last. The trainee, in ``keep``, stays too, or fetching its Exp. Share would send it to the PC."""
    from .breeding import hatch_store, put_away_rank
    from .field_keep import fetched
    slot, owned, party = hatch_store(policy, snapshot), fetched(snapshot), snapshot.party

    def order(i):
        claimed, *rest = put_away_rank(policy, snapshot, party, party[i], owned)
        return (claimed, identity(party[i]) in keep, *rest, party[i].egg,
                party[i].held_item == policy.data.items['EXP_SHARE'], party[i].level)
    return min(range(1, 6), key=order) if slot is None else slot


def arrive(policy, snapshot):
    state, data = policy.collection, policy.data
    if policy.goal.key == 'collection_tidy' and state.get('tidy_for'):
        return gift_tidy(policy, snapshot)
    project = state.get('training')
    if not project:
        return None
    wanted = state.get('share_holder') if policy.goal.key == 'collection_train_pc' else None
    share, egg = data.items['EXP_SHARE'], data.items.get('LUCKY_EGG')
    mon = item_holder(policy, snapshot)
    # A trip for the Lucky Egg that cannot go on costs the egg, never the project.
    egg_trip = mon is not None and mon.held_item == egg
    species = None if wanted else project.get('species')
    wanted = wanted or project['identity']
    mon = mon or find(snapshot.party + snapshot.stored, wanted, species)
    key = policy.goal.key
    if key == 'collection_tidy':
        item = state.get('tidy_item')
        count = dict(snapshot.items).get(item)
        if not count:
            state.pop('tidy_item', None)
            state.pop('tidy_one', None)
            return 'b'
        tasks = tidy_tasks(state, snapshot, item, count)
        allowed = getattr(policy, 'allowed', lambda task, snapshot: True)
        task = next((task for task in tasks if allowed(task, snapshot)), None)
        if task is None:
            egg_tidy = mon is not None and held_wanted(policy, snapshot, project, mon) == egg
            return held_back(policy, tasks[-1], project, egg=egg_tidy)
        ask(policy, project, task)
        return 'a'
    if key == 'collection_train_pc' and mon:
        if mon.box is None:
            state.pop('share_holder', None)
            return 'b'
        if store_unused(policy, snapshot):
            return 'a'
        if len(snapshot.party) == 6:
            if snapshot.box_counts[snapshot.active_box] >= 20:
                task = free_slot_task(policy, snapshot)
                if task is not None:
                    policy.menu = task
                    return 'a'
                if egg_trip:
                    stand_down(policy, egg_key(project))
                else:
                    stand_down(policy, train_key(project['identity']))
                    state['training'] = None
                state.pop('share_holder', None)
                return 'b'
            policy.menu = Storage('DEPOSIT', stored_slot(policy, snapshot, (project['identity'], wanted)), 6)
        elif snapshot.active_box != mon.box:
            policy.menu = ChangeBox(mon.box)
        else:
            ask(policy, project, Storage('WITHDRAW', mon.position, len(snapshot.party)))
        return 'a'
    if mon and mon.box is None:
        slot = snapshot.party.index(mon)
        if key == 'collection_equip':
            item = held_wanted(policy, snapshot, project, mon)
            task, egg_trip = Give(item, slot), item == egg
        elif key == 'collection_take':
            other = state['take_slot']
            task = Take(other)
            taken = snapshot.party[other].held_item if other < len(snapshot.party) else None
            # Taking the egg, or the share off a partner so the trainee can hold the egg, is the egg's task.
            egg_trip = taken == egg or (taken == share and other != slot
                                        and held_wanted(policy, snapshot, project, mon) == egg)
        elif key == 'collection_evolve_item':
            count = dict(snapshot.items).get(project['item'])
            if not count:
                # The stone was used or sold on the way.
                state['training'] = None
                return None
            task = Remedy(project['item'], slot, count)
        else:
            return 'wait' if key == 'collection_train' else None
        if not getattr(policy, 'allowed', lambda task, snapshot: True)(task, snapshot):
            return held_back(policy, task, project, egg=egg_trip)
        ask(policy, project, task)
        return 'wait'
    return None


def ask(policy, project, task):
    """Start the menu ``task``, marked so that a refusal counts against the ``project`` (MenuPart.block)."""
    task.asked_by = asker(project)
    policy.menu = task


def asker(project):
    return 'project:' + json.dumps(project_scope(project))


def held_back(policy, task, project, egg=False, box=None):
    """Wait out a refused item task, and stand the project down once the game keeps refusing it.

    A block names the task, box and slot, not the Pokémon, so only a refusal of the project's own request (ask)
    counts. A task that moves the Lucky Egg (``egg``) stands only the egg down.
    """
    key = block_key(task, box)
    until = policy.blocked[key]
    if getattr(policy, 'refused_by', {}).get(key) != asker(project) or not policy.charge(key):
        return 'wait'
    project.setdefault('refused', []).append(until)
    if egg:
        if exhausted(policy, 'refused:' + egg_key(project), ITEM_REFUSALS):
            stand_down(policy, egg_key(project))
            return 'b'
        return 'wait'
    if exhausted(policy, refusal_key(project['identity']), ITEM_REFUSALS):
        stand_down(policy, train_key(project['identity']))
        policy.collection['training'] = None
        return None
    return 'wait'


def refusal_key(identity):
    return 'refused:' + train_key(identity)


def observe(policy, snapshot):
    """Count each decision a training trip spends, and stand it down after too many without experience."""
    project = policy.collection.get('training')
    goal = getattr(policy, 'goal', None)
    if not project or goal is None or goal.key != 'collection_train':
        return
    mon = find(snapshot.party, project['identity'], project.get('species'))
    if mon is None:
        return
    events = ('experience',) if mon.experience > project.get('experience', mon.experience) else ()
    project['experience'] = mon.experience
    if mon.level > project.get('reached', mon.level):
        forget(policy, falls_key(project))
    project['reached'] = mon.level
    if idle_win(policy, snapshot, project, mon, events):
        return
    if events:
        project['gained'] = True
        # LEAD_FALLS wins clear the heal trips in a row (heal_trip).
        key = lead_key(project)
        if monitor(policy).spent('trip:' + key) and exhausted(policy, 'win:' + key, LEAD_FALLS):
            forget(policy, 'trip:' + key)
    if spend(policy, train_key(project['identity']), TRAINING_DECISIONS, events, progressed=project.get('gained', False)):
        site_failed(policy, project)
        policy.collection['training'] = None


# Walk battles won in a row with no experience for the trainee before the training goal stands down. A late
# stand-down costs a few cheap battles, a wrong one the whole project.
IDLE_WINS = 10
IDLE_KEY = 'idle:training'


def idle_win(policy, snapshot, project, mon, events):
    """Count a walk battle won while the trainee ``mon`` gained nothing, and say whether the training goal stood
    down for it.

    The game pays the members in party order, so only the whole battle says whether the trainee was paid. The run
    is counted across trainees, since the next one can meet the same fault.
    """
    others = [[identity(row), row.experience] for row in snapshot.party if row is not mon and not row.egg]
    before = {str(key): experience for key, experience in project.get('others') or ()}
    project['others'] = others
    if events:
        forget(policy, IDLE_KEY)
        project['walk_battle'] = 'paid' if snapshot.in_battle else None
        return False
    if snapshot.in_battle:
        if project.get('walk_battle') != 'paid' and any(
                experience > before.get(str(key), experience) for key, experience in others):
            project['walk_battle'] = 'idle'
        return False
    if project.pop('walk_battle', None) != 'idle' or not exhausted(policy, IDLE_KEY, IDLE_WINS):
        return False
    if project.get('request') is not None:
        stand_down(policy, train_key(project['identity']))
    else:
        stand_down(policy, kind_key('train') if project.get('postgame') else rung_key('training'))
    policy.collection['training'] = None
    return True


def site_failed(policy, project):
    """Stand down the site of a training stint that gained no experience at all."""
    if project.get('site') and not project.get('gained'):
        stand_down(policy, site_key(policy.data.map_ids[project['site']]))
