"""Raise collected partners through normal battles, held items and evolution."""
from dataclasses import replace
import json

from .menus import ChangeBox, Give, PutAway, Release, Remedy, Storage, StoreOne, Take, Toss, block_key
from pokecore.gen2.ram import calculated_stats, experience_at
from pokecore.identity import family
from ..planning.stance import TRAIN
from ..progress_events import Choice
from ..stalls import ended
from .facts import facts
from .ledger import LEAD_LAG, fight_room, fighter, fits, kept_item, make_room, members_room, quantity, room, tidy_goal
from .standdown import (TRAINING_DECISIONS, egg_key, exhausted, forget, kind_key, lead_key, monitor, project_scope,
                        rung_key, site_key, spend, stand_down, standing_down, train_key)
from . import kinds

# Mt. Silver provides renewable experience for the trained champion and its partner.
SITE = 'SILVER_CAVE_ROOM_1'
# Maps beside the project's own that a training project may fall back on.
SITES = 8
# The stand-down key of the Red Scale swap, named like a gift's (quests.gift_key).
RED_SCALE_KEY = 'gift:exp_share:MR_POKEMONS_HOUSE'


def identity(mon):
    return [mon.trainer_id, list(mon.dvs)]


def begin(policy, project, snapshot=None):
    """Make ``project`` the training project and return it.

    The holder named for an item fetch (share_holder) belongs to the trainee it was named for, so a project
    for another trainee, or one after a project ended, starts without one and journey names its own. A name
    left from a project that ended on the walk to hatch an egg sent the next trainee's trip to the PC for the
    old holder first. Two Pokémon of different families can share trainer and DVs (find), so the trainee is its
    identity and its family root, which stays the same through evolution, as in the stand-down keys
    (standdown.project_scope).

    The trainee's level in ``snapshot`` is the project's start level, which a run rises past to count as ended
    (journey). The project's first decision can return before journey reaches the trainee, as on the walk that
    fetches stored eggs (breeding.hatching), so the start level is the one at the begin. A project that already
    has one, as one put back after the Battle Tower, keeps it.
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

    Two Pokémon can share both, as a Rhydon and an Electrode in a Crystal party did (#705). A known
    species picks among them: that species first, then another of its evolution family, which is what
    the Pokémon becomes when it evolves. A Pokémon of another family never answers.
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
    """The top wild level of each map whose cartridge wild table has walking encounters (grass or cave floor).

    Callers only read it. It is kept in the facts until ``data.encounters`` is replaced, as loading a
    cartridge's own table does, since the rows are never changed in place.
    """
    return facts(policy).answer('wild levels', (policy.data.encounters,), _wild_levels, policy.data.encounters)


def _wild_levels(encounters):
    top = {}
    for row in encounters:
        if row['method'] == 'grass':
            top[row['map']] = max(top.get(row['map'], 0), row['level'])
    return top


def walk_points(policy, snapshot, mid):
    """The encounter tiles of map ``mid`` the player can reach from here.

    Empty when the map's cartridge wild table has no walking encounters. A cave counts every floor tile,
    and the floor outside its walls is out of reach: a first League trip once aimed at Victory Road's top
    left corner, found no route and stood in Mr. Pokémon's House for hours.
    """
    from .collection import encounter_points
    if mid not in wild_levels(policy):
        return []
    points = encounter_points(policy, snapshot, mid, 'grass')
    if not points:
        return []
    regions = policy.nav.regions
    # Cut and Surf open the way as they do for the walk itself, which needs the badge and a party member
    # that knows the move. With the badge alone, a Gold run aimed at Route 34 past the tree in Ilex Forest
    # before it had Cut, found no route on the walk and stalled.
    cut = bool(snapshot.badges & 2) and any(15 in mon.moves for mon in snapshot.party)
    surf = bool(snapshot.badges & 8) and any(57 in mon.moves for mon in snapshot.party)
    if regions.between(snapshot, cut, surf):
        # Nothing can be judged until the player lands, so every tile counts for now. A Crystal run judged
        # from a ledge jump outside the Silver Cave, ended training and stood down one trainee after another.
        return points
    def within(wanted):
        return [point for point in points if wanted & regions.memberships(mid, point[:2], cut, surf)]
    if snapshot.map == mid and (here := within(regions.memberships(mid, (snapshot.x, snapshot.y), cut, surf, arrive=True))):
        return here
    # Ground without a tile of its own, such as the shelf by the ladder in the first Silver Cave room, trains
    # where the walk off it ends. A Silver run on that shelf waited for a map that had long loaded.
    route = regions.route(snapshot, mid, [point[:2] for point in points], cut=cut, surf=surf)
    return within({route[-1][1][1]}) if route else []


def site(policy, snapshot, project, mon):
    """The map a training project walks, or None when no map can still train ``mon``.

    The project's own map comes first, then every other map with walking encounters in the cartridge's
    wild table, the highest wild level the party's best member still outlevels first. Every wild battle
    a Gen II party wins pays experience, so a map can train any trainee under level 100. A map is left out
    once a whole stint there gave no experience (observe), or when none of its encounter tiles can be
    reached from here.
    """
    if mon.level >= 100:
        return None
    data = policy.data
    top = wild_levels(policy)
    usable =lambda mid: mid in top and not standing_down(policy, site_key(mid))
    first = data.map_ids[project.get('map') or SITE]
    # On the map itself, the walk waits there while its collision loads (walk_goal).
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


# Refusals of one training project's item task before the project stands down. The monitor keeps the count.
ITEM_REFUSALS = 3


def share_room(data, snapshot, mon, item=None):
    """The item that moving ``item``, the Exp. Share unless given, to ``mon`` hands back and the bag has no room
    for, or None.

    Giving an item to a Pokémon that holds something else puts that item in the bag, and taking it from
    another party member puts it there. The Lucky Egg sends the share to the bag from whoever holds it, since
    a partner holding the share takes half of what the egg pays the trainee (held_wanted). Each one needs
    room the ledger has to find. The game takes the given item out of the bag before it puts the held one
    back, so a last copy of the given item leaves its entry free for it when both belong to one pocket, by the
    rule Core's shortcut checks (ledger.fits).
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
    """The party slot of the Pokémon the training project raises, or None."""
    project = policy.collection.get('training')
    if not project:
        return None
    mon = find((mon for mon in snapshot.party if not mon.egg), project['identity'], project.get('species'))
    return None if mon is None else snapshot.party.index(mon)


def trainee_slot(policy, snapshot):
    """The party slot of a partner levelling without an Exp. Share, which leads so it joins every battle.

    A trainee that holds the share is never one, even while a full bag holds up its swap for the Lucky Egg:
    it keeps its slot, and only the training walk's lead rule moves it (training_lead)."""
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


# Levels a fighter on the training walk keeps over the site's top wild level. A trainee this far above its
# opponent fights the battle out rather than switch (Policy.trainee_switch).
LEAD_MARGIN = 5


def walk_top(policy):
    """The top wild level of the map the training walk trains on, or None off the training walk."""
    goal = policy.goal
    if goal is None or goal.key != 'collection_train' or not policy.collection.get('training'):
        return None
    return wild_levels(policy).get(policy.data.map_ids.get(goal.map_name))


def walk_fit(policy, mon, top):
    """Whether ``mon`` can fight on a training walk whose map's top wild level is ``top``: it is no egg, knows an
    attack (ledger.fighter) and stands at least LEAD_MARGIN above ``top``, so a wild battle there costs it little.

    The one test both for the walk's fighters (walk_fighters) and for the trainee's lead and item (walk_lead), so
    the item can never go by a rule the lead does not. A Gold replay trained a Ditto that knew only Transform: a
    level test alone gave it the Lucky Egg while a partner led, and it gained nothing in 28 battles."""
    return (top is not None and not mon.egg and mon.level >= top + LEAD_MARGIN
            and bool(fighter(policy.data, mon).strong_max))


def walk_fighters(policy, snapshot):
    """The party slots that can fight on the training walk, each with its room (ledger.fight_room), or
    None to leave the heal walk and the lead to their usual rules.

    A fighter is fit for the walk's map (walk_fit) and has room left. None off the training walk and when no
    member is fit, where any member's wear still sends the party to heal (ledger.battle_room). Callers pass the
    party as the field cures in the bag leave it (ledger.cured), as the heal check reads it.
    """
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
    """The map the training walk trains on: ``map_name`` when the caller is about to build the walk there, the
    walk's own map while it runs, else the project's site, else the map the walk tries first (SITE)."""
    if map_name:
        return map_name
    goal = getattr(policy, 'goal', None)
    if goal is not None and goal.key == 'collection_train':
        return goal.map_name
    return project.get('site') or SITE


def walk_lead(policy, project, mon, map_name=None):
    """Whether the trainee ``mon`` leads the training walk: it is fit for the walk's map (walk_map), by the test
    every fighter there passes (walk_fit), and has not given the lead back to a partner for its project
    (heal_trip).

    One answer gives both the lead (training_lead) and the Lucky Egg (held_wanted). The egg pays only the member
    that fights, so a trainee that holds it never walks behind another member. Gold's trainee held the egg for
    the project's site while its walk ran on a harder map, where a partner led. Only wear can still part the two
    while the walk runs, and a leading trainee's own wear sends the party to heal (training_spent)."""
    top = wild_levels(policy).get(policy.data.map_ids.get(walk_map(policy, project, map_name)))
    return walk_fit(policy, mon, top) and not standing_down(policy, lead_key(project))


def share_lead(policy, snapshot, slot):
    """Whether the trainee in ``slot`` leads the training walk that runs now (walk_lead)."""
    if walk_top(policy) is None:
        return False
    return walk_lead(policy, policy.collection['training'], snapshot.party[slot])


def sealed(policy, snapshot):
    """Whether a full party with every box full and nothing to release keeps the PC from swapping anyone in, so
    stored Pokémon and what they hold are out of reach."""
    return len(snapshot.party) >= 6 and bool(getattr(policy, 'no_room', lambda snapshot: False)(snapshot))


def held_wanted(policy, snapshot, project, mon, map_name=None):
    """The item the trainee ``mon`` holds on the walk: the Lucky Egg while it leads the walk, else the Exp. Share.

    A trainee that leads the walk (walk_lead, on the map walk_map names for ``map_name``) wins its battles
    alone, so the egg pays it half again while the share pays it nothing more, and the share goes to the bag.
    Otherwise a partner leads and the trainee only holds an item, which only the share pays.
    Until journey picks the map, the map the walk tries first (SITE) stands for it, so a hatching trip that
    comes first fetches and hands over the item the walk will want.
    The egg goes on only when it can be had: in the bag, on a party member, or on a boxed Pokémon the PC can
    bring out (not sealed). It stays off once the trainee gave the lead back (heal_trip), once the egg
    stood down, and while the bag has no room for what the swap hands back and nothing in it can go to the PC
    to make some. A bag the PC can make room in is tidied first (journey).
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
    """Whether the holder named for the trainee's item is in the party, by name alone. The name goes once the
    trainee holds the item, so a hatching trip that brought the holder out ends there (breeding.hatching), as
    the give makes it a spare."""
    state = policy.collection
    wanted = state.get('share_holder')
    return bool(wanted and state.get('training')) and any(identity(row) == wanted for row in snapshot.party)


def item_elsewhere(data, snapshot, mon, item):
    """The party slot that must hand something over before ``mon`` walks with ``item``, or None: another holder of
    it, or of the Exp. Share while ``mon`` holds the Lucky Egg, since the share would take half of each battle."""
    moving = {item, data.items['EXP_SHARE']}
    return next((i for i, row in enumerate(snapshot.party) if row is not mon and row.held_item in moving), None)


def note_item(policy, snapshot):
    """Forget the holder named for the trainee's item (share_holder) once the trainee holds it, whichever work is
    picked. Only the walk did, so while other work ran the holder kept a party slot the eggs could have, and the
    first decision that picked the walk freed it and lost the next one to hatching."""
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
    """Whether the give of the trainee's item is under way and its item has not landed. The game takes a given
    item out of the bag a moment before the trainee holds it, so for the give's last frames the item is in
    neither place and held_wanted reads the other one."""
    give, current = getattr(policy, 'menu', None), getattr(policy, 'goal', None)
    return (current is not None and current.key == 'collection_equip' and isinstance(give, Give)
            and not give.finished(snapshot))


def handing_over(policy, snapshot):
    """Whether the Take and the give of the trainee's item come next or run (journey): the give is under way
    (giving), or the named holder is in the party and the item the trainee wants (held_wanted) is on it or,
    once taken, in the bag.

    It goes by the item as well as the name, as item_holder does. A copy alike in trainer and DVs that holds
    something else hands nothing over, and neither does the Lucky Egg holder once the egg stood down.
    """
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
    """The Pokémon the running trip to the PC fetches the trainee's item from, or None.

    The trip goes by the holder's name (share_holder) and by the item the trainee wants (held_wanted). Copies
    alike in trainer and DVs all answer to the name, and one already in the party ended each fetch before the
    holder came out: a Silver run went back to the PC for three days for an Exp. Share on one of four such
    Aerodactyl (issue #113). A copy holding the other of the two items ended it the same way, and one holding
    the Lucky Egg made a stalled fetch of the Exp. Share read as a trip for the egg.
    """
    state, goal = policy.collection, policy.goal
    wanted, project = state.get('share_holder'), state.get('training')
    if not wanted or not project or goal is None or goal.key != 'collection_train_pc':
        return None
    trainee = find(snapshot.party + snapshot.stored, project['identity'], project.get('species'))
    item = trainee is not None and held_wanted(policy, snapshot, project, trainee)
    return next((row for row in snapshot.party + snapshot.stored
                 if item and row.held_item == item and identity(row) == wanted), None)


def egg_fetch(policy, snapshot):
    """Whether the running trip to the PC fetches the Lucky Egg for the trainee rather than the trainee itself
    or its Exp. Share. A stall there costs the egg, never the project (standdown.stalled_objectives)."""
    mon = item_holder(policy, snapshot)
    return mon is not None and mon.held_item == policy.data.items.get('LUCKY_EGG')


def stored_holder(policy, snapshot):
    """The boxed Pokémon the walk of the party's trainee will fetch its item from (journey), or None.

    A trip to hatch eggs brings it out in the same box session (breeding.hatching), so the walk needs no trip of
    its own. That trip can come before journey picks the walk's map, and held_wanted then reads the map the walk
    tries first.
    """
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


# Faints, or heal trips in a row with fewer wins between them, after which a trainee that leads the walk with
# its share gives the lead back to a partner (heal_trip).
LEAD_FALLS = 2


def heal_trip(policy, snapshot):
    """Count a trip to a Pokémon Center that a trainee leading the walk with its share (share_lead) called for.

    After LEAD_FALLS faints, or LEAD_FALLS trips in a row with fewer than LEAD_FALLS wins between them, it
    gives the lead back to a partner for its project, which leads as it did before the trainee stood tall
    enough. The trainee then heals only once it faints. A trip another member's wear called for counts nothing.
    The counts and the stand-down live in the monitor's tables, so a reload or an owner's rewind keeps them,
    and the partner leads until the stand-down's wait runs out.
    """
    slot = trainee_index(policy, snapshot)
    if slot is None or slot == trainee_slot(policy, snapshot) or not share_lead(policy, snapshot, slot):
        return
    mon = snapshot.party[slot]
    if 0 not in members_room(policy.data, [mon]).values():
        return
    key = lead_key(policy.collection['training'])
    fell = not mon.hp and exhausted(policy, 'fell:' + key, LEAD_FALLS)
    forget(policy, 'win:' + key)
    short = exhausted(policy, 'trip:' + key, LEAD_FALLS)
    if fell or short:
        stand_down(policy, key)


def training_spent(policy, snapshot):
    """Whether the training walk needs a Pokémon Center, or None to leave it to the usual rule (walk_fighters).

    It does once no fighter is left, or once the trainee has fainted, since a fainted Pokémon gains no
    experience. A trainee that leads, with an Exp. Share (share_lead) or without one (trainee_slot), fights
    every battle first, so its own wear sends the party to heal: worn, it would lose the participant's share
    to a partner or faint for nothing. A partner's wear alone does not while another can fight, and neither
    does the wear of a trainee too low to lead, which only holds the share.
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
    """The party slot that leads the training walk, or None to leave the lead to the usual rule.

    The trainee leads while it is a fighter (walk_fighters), so it gains a participant's share of each
    battle on top of the Exp. Share's, until it gives the lead back to a partner (heal_trip). Otherwise the
    lead keeps its place while it is a fighter, and a worn lead gives way to the fighter with the most room.
    None off the training walk and once no fighter is left, when the party is due at a Pokémon Center.
    """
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
    """The slot the level reorder (Policy.level_lead) moves to the front, the highest-level Pokémon once
    the lead is more than LEAD_LAG levels behind it, or None when the lead keeps its place."""
    strongest = max((i for i, mon in enumerate(party) if not mon.egg), key=lambda i: party[i].level, default=0)
    return strongest if strongest and party[strongest].level > party[0].level + LEAD_LAG else None


def happiness_levels(friendship):
    """Level ups needed to reach evolution friendship, using the cartridge's +5, +3 and +2 tiers."""
    levels = 0
    while friendship < 220:
        friendship += 5 if friendship < 100 else 3 if friendship < 200 else 2
        levels += 1
    return levels


def requested(policy, snapshot, demand, species, *, source=None):
    """Whether cable demand wants another evolved copy of a family with no wild source.

    An item evolution of ``source`` makes a copy for a peer even when the family has a wild source,
    if no copy here could travel: automatic trading keeps a trained partner, so a single veteran
    never leaves. The new copy must be able to travel itself, or it is one more veteran. A copy in
    the party could travel once the peer store boxes it, so it counts when the peer store would box
    it after the training ends, the same answer as once it is boxed.
    """
    from pokecore.gen2.breeding import single_source
    from .collection import peer_store_slots
    data = policy.data
    copies = [mon for mon in snapshot.party + snapshot.stored if mon.species == species and not mon.egg]
    if not demand.get(species):
        return False
    if species in single_source(data) and len(copies) <= demand[species]:
        return True
    return (source is not None and could_travel(source)
            and not any(spare_copy(data, snapshot, mon) for mon in copies)
            and not any(snapshot.party[slot].species == species
                        for slot in peer_store_slots(policy, snapshot, trainee=False)))


def could_travel(mon):
    """Whether nothing lasting keeps this copy from automatic trading. Its shine, its DVs and its
    stat experience stay through evolution and the PC, as the rules of trading._kept read them."""
    return not mon.shiny and tuple(mon.dvs) != (15,) * 5 and sum(mon.stat_exp) < 20000


def spare_copy(data, snapshot, mon):
    """Whether automatic trading could offer this copy, the rules of trading._kept and trading.offers that a
    snapshot shows: offers skip a Pokémon holding an item the save keeps (ledger.kept_item)."""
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


def projects(policy, snapshot, current_time, demand=None):
    from .collection import prerequisites
    data, needed = policy.data, prerequisites(policy, snapshot)
    demand = demand or {}
    inventory = dict(snapshot.items)
    rows = []
    for mon in snapshot.party + snapshot.stored:
        if mon.egg:
            continue
        for evo in data.species[mon.species]['evolutions']:
            if (evo['species'] in snapshot.owned and evo['species'] not in needed
                    and not requested(policy, snapshot, demand, evo['species'],
                                      source=mon if evo['method'] == 'item' else None)
                    or evo['method'] == 'trade'):
                continue
            if mon.level == 100 and evo['method'] != 'item':
                continue
            requirements = evo['requirements']
            if evo['method'] == 'item':
                item = data.items[requirements[0]]
                if not inventory.get(item):
                    continue
                # A stone spent on a peer's request must not be the one this cartridge's own entry needs.
                if (evo['species'] in snapshot.owned and inventory[item] < 2
                        and stone_needed(data, snapshot, item, mon)):
                    continue
                cost, level = 0, mon.level
            else:
                item = None
                level = max(mon.level + 1, int(requirements[0])) if evo['method'] in {'level', 'stat'} else mon.level + 1
                if evo['method'] == 'stat':
                    stats = calculated_stats(data.species[mon.species]['stats'], level, mon.dvs, mon.stat_exp)
                    condition = 'ATK_LT_DEF' if stats[1] < stats[2] else 'ATK_GT_DEF' if stats[1] > stats[2] else 'ATK_EQ_DEF'
                    if requirements[1] != condition:
                        continue
                if evo['method'] == 'happiness':
                    if wrong_time(evo, current_time):
                        continue
                    level = mon.level + max(1, happiness_levels(mon.friendship))
                if level > 100:
                    continue
                cost = experience_at(level, data.species[mon.species]['growth']) - mon.experience
            rows.append((cost, mon.box is not None, mon.species, identity(mon), evo['species'], item))
    return rows


def kept_projects(policy, snapshot, current_time):
    """``projects`` for this policy, kept in its facts until what it reads changes.

    It reads the party, the boxes, the bag, the Pokédex, the time of day, the demand, the prerequisites
    and the party slots the peer store would box. The prerequisites go in as their answer, since they
    also read the Day Care, whose Pokémon gain experience as the player walks, and so do the slots,
    since they also read the plans. The snapshot's regions and the prerequisites are frozen, and the
    demand goes in as a copy, so nothing in the key is edited in place.
    """
    from .collection import peer_store_slots, prerequisites
    demand = getattr(policy, 'demand', None) or {}
    inputs = (snapshot.party, snapshot.stored, snapshot.items, snapshot.owned, current_time,
              tuple(sorted(demand.items())), prerequisites(policy, snapshot),
              tuple(peer_store_slots(policy, snapshot, trainee=False)))
    return list(facts(policy).answer('training projects', inputs,
                                     lambda: projects(policy, snapshot, current_time, demand)))


def journey(policy, snapshot, mem, Goal, *, terminal=False, hatch=True):
    data, state = policy.data, policy.collection
    # The give keeps its goal until the item lands (giving).
    if giving(policy, snapshot):
        return policy.goal
    from .breeding import hatching
    # Training is the walking time that hatches eggs, so stored eggs join the party first. With ``hatch`` False
    # the caller asked the hatching trip in this decision already.
    goal = hatching(policy, snapshot, Goal) if hatch else None
    if goal:
        return goal
    project = state.get('training')
    if project and project.get('terminal') and not project.get('level_goal') and not terminal:
        state['training'] = None
    if project and project.get('postgame') and not terminal:
        # Postgame training waits behind collection work and only runs from postgame.journey, but an
        # evolution that adds a Pokédex entry takes its place at once.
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
    if (project and not project.get('terminal') and project['target'] in snapshot.owned
            and project['target'] not in prerequisites(policy, snapshot)):
        source = find(snapshot.party + snapshot.stored, project['identity'],
                      project.get('species')) if project.get('item') else None
        if not requested(policy, snapshot, demand, project['target'], source=source):
            state['training'] = project = None
    if project and standing_down(policy, train_key(project['identity'])):
        state['training'] = project = None
    # A full party with every box full and nothing to release cannot swap anyone in at the PC, so
    # stored partners and a stored Exp. Share are out of reach. Plan only around the party then,
    # instead of walking to the PC to stand each stored partner down in turn.
    closed = sealed(policy, snapshot)
    if project is None:
        choices = kept_projects(policy, snapshot, current_time)
        terminal_project = False
        if not choices and terminal:
            terminal_project = True
            choices = [(experience_at(100, data.species[mon.species]['growth']) - mon.experience,
                        mon.box is not None, mon.species, identity(mon), mon.species, None)
                       for mon in snapshot.party + snapshot.stored if not mon.egg and mon.level < 100]
        choices = [row for row in choices if not standing_down(policy, train_key(row[3]))
                   and not (row[1] and closed)]
        if not choices:
            return None
        _, _, species, key, target, item = min(choices)
        project = begin(policy, kinds.project(
            {'identity': key, 'target': target, 'item': item, 'species': species, 'terminal': terminal_project}),
            snapshot)
    mon = find(snapshot.party + snapshot.stored, project['identity'], project.get('species'))
    reached = mon is not None and not project.get('item') and mon.level >= project.get('level_goal', 100)
    if mon is None or mon.species != project['species'] and not project.get('terminal') or reached:
        if reached and mon.level > project.get('start_level', mon.level):
            # The trainee rose to its level goal inside the project, a run ended normally. A goal met at the
            # project's first decision, as by a copy alike in identity, ran nothing.
            ended(policy)
        state['training'] = None
        return None
    if project.get('terminal'):
        project = state['training'] = project.replace(species=mon.species, target=mon.species)
    # Every walk heads for a map the cartridge has wild Pokémon on, and a project with nowhere left to
    # train ends.
    place = None if project['item'] else site(policy, snapshot, project, mon)
    if place is None and not project['item']:
        state['training'] = None
        return None
    project = state['training'] = project.replace(site=place, start_level=project.get('start_level', mon.level))
    spot = {'map_name': place} if place else {}
    evo = next((evo for evo in data.species[mon.species]['evolutions'] if evo['species'] == project['target']), None)
    if (evo and not project.get('terminal') and wrong_time(evo, current_time)
            and happiness_levels(mon.friendship) <= 1 and mon.held_item != data.items['EVERSTONE']):
        # The next level brings evolution friendship, and Espeon needs morning or day while Umbreon needs
        # night. Exp. Share would level this Eevee in any battle, so it waits without the share.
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
        # A PC step that brings the trainee or its item out is a setup of the walk, so the collection prices it as
        # the walk with the PC on the way (policy/state.py Goal.trip). Priced at the PC alone, it outranked a
        # roaming beast's lead step while the walk lost to it, and the two swapped the sixth slot 14 times in
        # 18 game minutes (Gold, Dec 19). An item evolution walks nowhere.
        trip = None if project['item'] else walk_goal(policy, snapshot, Goal, lambda: f'Train {mon.name}', **spot)
        return replace(policy.storage_goal(snapshot), key='collection_train_pc', label=label, trip=trip)

    if mon.box is not None:
        if walk:
            return walk_goal(policy, snapshot, Goal, lambda: f'Walk to hatch the egg before {mon.name} joins', **spot)
        return pc_step(f'Prepare {mon.name} for training')
    if project['item']:
        return Goal('collection_evolve_item', f'Evolve {mon.name}', data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y)
    # What the walks below train and to which level, for the Stats page. An evolution by level comes at its level,
    # or at the next level up for a trainee already past it, as projects counts it. Friendship names no level.
    level = (project.get('level_goal', 100) if project.get('terminal')
             else max(mon.level + 1, int(evo['requirements'][0])) if evo and evo['method'] in {'level', 'stat'} else None)
    choice = Choice(mon, next(i for i, row in enumerate(snapshot.party) if row is mon), level)
    # The walk below runs on ``place``, so the item is the one its lead calls for there.
    item = held_wanted(policy, snapshot, project, mon, place)
    blocked = share_room(data, snapshot, mon, item)
    if blocked and not (missing and item == share):
        # The bag has no entry for the item that moving the share or the egg hands back. Put a spare item in the
        # PC first.
        goal = tidy_goal(policy, snapshot, Goal, blocked)
        if goal:
            return goal
    if missing and item == share or blocked:
        # The cartridge's only Exp. Share is gone for good, or nothing in the full bag can be put away to make
        # room for the item that moving the share hands back, so the partner leads instead: the policy keeps
        # it in front and switches it out on the first turn of a battle it cannot win, which still splits the
        # experience with it. A trainee tall enough for the egg leads alone and needs no share, so it goes on.
        target = 'level ' + str(project.get('level_goal', 100)) if project.get('terminal') else data.species[project['target']]['name']
        return walk_goal(policy, snapshot, Goal, lambda: f'Train {mon.name} toward {target} in the lead', choice=choice, **spot)
    # A new trainee takes the egg from the one before.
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
                # Named from the start of the wait, so the hatching trip brings it out in the slot a hatched egg
                # frees.
                state['share_holder'] = identity(holder)
            if holder and walk:
                return walk_goal(policy, snapshot, Goal, lambda: f'Walk to hatch the egg before fetching {name}', **spot)
            if holder:
                return pc_step(f'Retrieve {name} from storage')
            return None
        # Giving the egg to a trainee that holds the share hands the share back to the bag in the same step.
        return Goal('collection_equip', f'Give {name} to {mon.name}', data.maps[snapshot.map]['constant'], snapshot.x, snapshot.y)
    state.pop('share_holder', None)
    target = 'level ' + str(project.get('level_goal', 100)) if project.get('terminal') else data.species[project['target']]['name']
    return walk_goal(policy, snapshot, Goal, lambda: f'Train {mon.name} toward {target}', choice=choice, **spot)


def walk_goal(policy, snapshot, Goal, label, *, map_name=SITE, choice=None):
    """Walk encounter tiles, which trains the party and counts carried eggs down.

    ``choice`` is the Pokémon the walk trains (progress_events.Choice), or None for a walk that only hatches an egg.

    ``label`` names the walk once the grass is known. None when no encounter tile of the map can be reached.
    The walk owns the lead (Goal.lead), so the trainee or a member that can fight the map leads it
    (Policy.level_lead).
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
    """The ways to put the tidy's ``item`` away, best first. A full stack of the item coming back makes room by
    putting one copy away, never in the bin (ledger.room, tidy_goal). A spare entry picked to free an entry goes
    whole, even one of 99, and when a full item PC refuses it, which the policy then blocks for a while, it goes
    in the bin instead, since it is the one worth least that no plan uses. A tidy for a gift only stores, since
    a gift is never worth a stock thrown away."""
    if state.get('tidy_one'):
        return (StoreOne(item, quantity(snapshot, item)),)
    if state.get('tidy_for'):
        return (PutAway(item, count),)
    return (PutAway(item, count), Toss(item, count))


def gift_tidy(policy, snapshot):
    """Put away the spare entry a reward, gift or pickup waits on (ledger.make_room), with or without a training
    project. When the PC refuses it, the spare stays in the bag and the tidy ends. The gift asks again, and
    make_room picks another spare while that one's store is blocked, or stands the gift down for a full bag when
    no spare stores, so its giver is not talked to again at once."""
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
    # A trip for the Lucky Egg that cannot go on costs the egg, never the project (held_wanted).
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
            # A tidy that makes room for the Lucky Egg's swap is the egg's task.
            egg_tidy = mon is not None and held_wanted(policy, snapshot, project, mon) == egg
            return held_back(policy, tasks[-1], project, egg=egg_tidy)
        ask(policy, project, task)
        return 'a'
    if key == 'collection_train_pc' and mon:
        if mon.box is None:
            state.pop('share_holder', None)
            return 'b'
        if len(snapshot.party) == 6:
            if snapshot.box_counts[snapshot.active_box] >= 20:
                box = next((i for i, count in enumerate(snapshot.box_counts) if count < 20), None)
                spare = policy.release_target(snapshot) if box is None else None
                if box is not None:
                    policy.menu = ChangeBox(box)
                elif spare is not None:
                    policy.menu = (ChangeBox(spare.box) if spare.box != snapshot.active_box
                                   else Release(spare.box, spare.position, [spare.species, spare.trainer_id, list(spare.dvs)]))
                elif egg_trip:
                    # No box has room and nothing can be released, so the trainee trains on with the share.
                    stand_down(policy, egg_key(project))
                    state.pop('share_holder', None)
                    return 'b'
                else:
                    # No box has room and nothing can be released, so this partner cannot join the party.
                    stand_down(policy, train_key(project['identity']))
                    state['training'] = None
                    state.pop('share_holder', None)
                    return 'b'
                return 'a'
            from .breeding import hatch_store, put_away_rank
            from .field_keep import fetched
            # An egg only hatches in the party, so only a member that keeps a field move stays ahead of it,
            # and an egg brought out to hatch goes back only when it is far from hatching and nothing else
            # can (hatch_walk). The trainee stays too, or fetching its Exp. Share would send it to the PC.
            keep, owned, party = (project['identity'], wanted), fetched(snapshot), snapshot.party
            slot = hatch_store(policy, snapshot)
            if slot is None:
                def order(i):
                    claimed, *rest = put_away_rank(policy, snapshot, party, party[i], owned)
                    return (claimed, identity(party[i]) in keep, *rest, party[i].egg,
                            party[i].held_item == data.items['EXP_SHARE'], party[i].level)
                slot = min(range(1, 6), key=order)
            policy.menu = Storage('DEPOSIT', slot, 6)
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
                # The stone was used or sold on the way, so this evolution has to be planned again.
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
    """Start the menu ``task`` for the training ``project``, marked as its request, so a refusal of it counts
    against the project (MenuPart.block, held_back)."""
    task.asked_by = asker(project)
    policy.menu = task


def asker(project):
    """The mark of a request the training ``project`` made: its trainee and goal (standdown.project_scope), the
    scope an egg refusal is charged against, so another goal for the same trainee never pays for it."""
    return 'project:' + json.dumps(project_scope(project))


def held_back(policy, task, project, egg=False, box=None):
    """Wait out a refused item task, and stand the project down once the game keeps refusing it.

    The policy blocks a refused shortcut for a minute, and the plan would otherwise name it again the moment
    the block ends. Each block counts once, by the frame it ends on, even when a restored save replays it
    (MenuPart.charge), and only when the refused request was the project's own (ask). A block names the task and, for a withdrawal, the box and slot (menus.block_key), not
    the Pokémon, so one left by another errand or another project is waited out free. A task that moves the
    Lucky Egg (``egg``) stands only the egg down, and the trainee trains on with the Exp. Share (held_wanted).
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
    """Count each decision a training trip spends against its trainee. Experience the trainee gains is
    progress. A trip that spent three times its expected decisions without any stands down."""
    project = policy.collection.get('training')
    goal = getattr(policy, 'goal', None)
    if not project or goal is None or goal.key != 'collection_train':
        return
    mon = find(snapshot.party, project['identity'], project.get('species'))
    if mon is None:
        return
    events = ('experience',) if mon.experience > project.get('experience', mon.experience) else ()
    project['experience'] = mon.experience
    if idle_win(policy, snapshot, project, mon, events):
        return
    if events:
        project['gained'] = True
        # LEAD_FALLS wins clear the trips in a row of a trainee that leads with its share (heal_trip).
        key = lead_key(project)
        if monitor(policy).spent('trip:' + key) and exhausted(policy, 'win:' + key, LEAD_FALLS):
            forget(policy, 'trip:' + key)
    if spend(policy, train_key(project['identity']), TRAINING_DECISIONS, events, progressed=project.get('gained', False)):
        # A whole stint without experience means the site cannot train, so the next trainee
        # does not take the same walk. The stand-down counts as one failed attempt there.
        site_failed(policy, project)
        policy.collection['training'] = None


# Walk battles in a row the party wins while the trainee gains no experience, after which the training goal
# stands down (idle_win). The bound is the larger of twice the longest such run in healthy replays and a floor
# of 10. A late stand-down costs about 10 cheap walk battles, a wrong one the whole training project.
IDLE_WINS = 10
IDLE_KEY = 'idle:training'


def idle_win(policy, snapshot, project, mon, events):
    """Count a walk battle won while the trainee ``mon`` gained nothing, and say whether the training goal stood
    down for it.

    A battle is won when another party member gains experience in it. The game pays the members in party order,
    so a battle that pays the trainee can pay a teammate before or after it, and only the whole battle says
    whether the trainee was paid. Experience the trainee gains (``events``) starts the run again at once. A won
    battle that paid the trainee nothing counts once, at the first decision after it ends, however many
    teammates it paid. After IDLE_WINS in a row the goal that drafted the walk stands down, the postgame's
    training or the collection's, and the project ends. The trainee and its site keep their records and train
    later. Gold spent each stint's whole budget (observe) before it dropped its trainee and stood its site down,
    and the next trainee met the same fault on a fresh site, so training as a goal never stood down. The run is
    counted across trainees for that reason, and kept with the save.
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
    stand_down(policy, kind_key('train') if project.get('postgame') else rung_key('training'))
    policy.collection['training'] = None
    return True


def site_failed(policy, project):
    """Stand down the site of a training stint that gained no experience at all."""
    if project.get('site') and not project.get('gained'):
        stand_down(policy, site_key(policy.data.map_ids[project['site']]))
