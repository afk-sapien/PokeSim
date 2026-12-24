"""Collect missing hatchlings through the cartridge's two parent Day Care.

Core holds the breeding rules (``pokecore.gen2.breeding``). This module plans the trips.
"""
from copy import deepcopy
from dataclasses import replace
from itertools import combinations

from pokecore.gen2.breeding import TYROGUE, branch_parents, descendants_wanted, egg_lines, free_slots, offspring

from .menus import ChangeBox, DayCare, Storage, block_key
from .release import BREED_CLAIM, claim, hatch_worth, keeps_hatch
from .field_keep import fetched, field_keep
from ..planning.ledger import FIELD_MOVES
from .training import ask, held_back, holder_out, identity, level_lead_slot, stored_holder


# Eggs carried at once while hatching the ones stored in the PC. The rest of the party stays free for
# field moves, trainees and partners.
HATCH_BATCH = 3
# PC operations a hatching trip may take before it stands down instead of looping at the PC.
HATCH_OPS = 30
# Egg cycles left at most on a carried egg a PC swap waits for. Each cycle is 256 steps, about 35,000 frames
# on the training walk, most of them in battle, so a longer wait costs a trainee more than one PC trip.
HATCH_WAIT = 1
HATCH_KEY = 'hatch'
BREED_KEY = 'breed'
# Hatching trips that ended with the pull of every egg left refused, after which hatching stands down rather
# than walk back to the PC each minute for eggs the game will not hand over.
HATCH_REFUSALS = 3


def member(mon, project, index):
    """Whether ``mon`` is the project's parent in Day Care slot ``index``.

    Trainer ID and DVs alone are not unique. Two boxed Pokémon caught by the same trainer can share
    all five DVs, so a project also records each parent's species once it knows them.
    """
    species = project.get('species')
    return identity(mon) == project['parents'][index] and (species is None or mon.species == species[index])


def parent(mon, project):
    return any(member(mon, project, index) for index in range(2))


def recorded_species(data, snapshot, project):
    """Fill in the parent species of a project saved before they were recorded, or None when no pair fits."""
    pool = snapshot.party + snapshot.stored + tuple(mon for mon in snapshot.daycare if mon)
    options = [[mon for mon in pool if identity(mon) == wanted] for wanted in project['parents']]
    for first in options[0]:
        for second in options[1]:
            if first is not second and project['target'] in offspring(data, first, second):
                return {**project, 'species': [first.species, second.species]}
    return None


def finished(project, snapshot):
    """Whether the project's egg is in the party or the PC, or was seen before (note_egg). A missing target is
    also done once it is owned. A caught copy never ends a duplicate project, since its pair still has no egg."""
    return bool(project.get('hatched') or project['target'] in snapshot.owned and not project.get('duplicate')
                or any(mon.egg and mon.species == project['target'] for mon in snapshot.party + snapshot.stored))


def note_egg(state, snapshot):
    """Remember that the running project is finished, since its egg can hatch, evolve or leave before both
    parents are home. The collection asks on every decision, whichever work is picked."""
    project = state.get('breeding')
    if project and not project.get('hatched') and finished(project, snapshot):
        state['breeding'] = {**project, 'hatched': True}


def keeps_field_move(policy, snapshot, slot):
    """Whether party ``slot`` stays for a field move (field_keep): it alone knows one, or the policy would
    fetch a water HM partner straight back once it left."""
    party = snapshot.party
    return any(field_keep(policy.data, party, party[slot], fetched(snapshot)))


def spare_slots(policy, snapshot, project):
    """Party slots the breeding errands may send to the PC, best choice first.

    A parent still needed at the Day Care stays, and so does a member that keeps a field move. Storing
    that one would make the policy fetch it straight back for the next HM obstacle. A copy another rung
    withdrew for its own work goes last (carried).
    """
    party, complete = snapshot.party, finished(project, snapshot)
    slots = [i for i, mon in enumerate(party) if i and not mon.egg and not keeps_field_move(policy, snapshot, i)
             and (complete or not parent(mon, project))]
    return sorted(slots, key=lambda i: (carried(policy, snapshot, party[i]),
                                        bool(FIELD_MOVES.intersection(party[i].moves)), party[i].level))


def make_room(policy, snapshot, Goal, label, project):
    spare = spare_slots(policy, snapshot, project)
    if not spare and any(mon.egg for mon in snapshot.party):
        # Every member is needed. Hatching an egg gives the party a Pokémon it can spare.
        return nursery(policy, snapshot, Goal)
    if not spare or free_slots(snapshot) < 1:
        if finished(project, snapshot):
            # Its parents are still in the Day Care, so it waits for room while other goals run.
            return None
        # Nothing the PC may take, or nowhere to put it: the errand would press B at the PC forever.
        from .standdown import stand_down
        stand_down(policy, BREED_KEY)
        policy.collection['breeding'] = None
        return None
    return pc_goal(policy, snapshot, Goal, label)


def nursery(policy, snapshot, Goal):
    y = policy.collection.setdefault('nursery_end', 10)
    if snapshot.map == policy.data.map_ids['GOLDENROD_CITY'] and (snapshot.x, snapshot.y) == (20, y):
        y = policy.collection['nursery_end'] = 28 if y == 10 else 10
    x = 20
    return Goal('collection_hatch', 'Walk with the eggs and the Day Care partners', 'GOLDENROD_CITY', x, y)


def view(mon):
    """What the pair search reads of ``mon`` (pairings): species, egg, boxed or not, the field moves it
    knows, DVs and trainer ID (identity), and whether it is under level 100. A Tyrogue's branch also reads
    its level and stat experience (branch_parents). HP, PP, status, experience, friendship and stats change
    on every walk and battle, and none of them changes a pair."""
    row = (mon.species, mon.egg, mon.box is not None, FIELD_MOVES.intersection(mon.moves), mon.dvs,
           mon.trainer_id, mon.level < 100)
    return row + (mon.level, mon.stat_exp) if mon.species == TYROGUE else row


def in_care(snapshot):
    """The Day Care parents as a kept answer's key, each as its view. The cartridge adds experience to each
    parent on every step the player walks, and no answer keyed on them reads it, so the answer lasts across
    the walk."""
    return tuple(view(mon) if mon else None for mon in getattr(snapshot, 'daycare', ()))


def pairings(policy, snapshot):
    """Every Day Care pair worth breeding, as (target, first boxed, second boxed, identities, species).

    The search tries every pair of Pokémon in the party, the PC and the Day Care, so it is slow for a
    large collection. Its answer depends only on those Pokémon, the Pokédex and the demand list, which
    stay the same across the many policy steps of a menu, a walk or an animation, so the last answer is
    kept until one of them changes. Each Pokémon counts by its view, so HP, experience and the rest of a
    trainee's walk keep the answer. A hatch for demand asks the PC rating (release.keeps_hatch), which
    reads every field, so under demand the whole party and PC count.
    """
    data, parents = policy.data, snapshot.daycare
    room = free_slots(snapshot) >= 3
    unhatched = egg_lines(data, snapshot)
    if any(policy.demand.values()):
        held = (snapshot.party, snapshot.stored)
    else:
        held = (tuple(map(view, snapshot.party)), tuple(map(view, snapshot.stored)))
    key = (*held, in_care(snapshot), frozenset(snapshot.owned), tuple(sorted(policy.demand.items())), room)
    cached = getattr(policy, '_breeding_pairings', None)
    if cached is not None and cached[0] == key:
        return cached[1]
    mons = [mon for mon in snapshot.party[1:] + snapshot.stored + tuple(mon for mon in parents if mon)
            if not mon.egg and (mon.box is not None or not FIELD_MOVES.intersection(mon.moves))]
    choices = []
    wanted = {}
    for first, second in combinations(mons, 2):
        babies = offspring(data, first, second)
        missing = babies - snapshot.owned
        for baby in babies:
            if descendants_wanted(data, snapshot, policy.demand, baby):
                missing.add(baby)
            if policy.demand.get(baby, 0):
                # Cable demand breeds a child the PC would keep for it (release.keeps_hatch).
                if baby not in wanted:
                    wanted[baby] = keeps_hatch(policy, snapshot, baby)
                if wanted[baby]:
                    missing.add(baby)
            level_evolution = any(evo['method'] in {'level', 'happiness', 'stat'}
                                  and evo['species'] not in snapshot.owned
                                  for evo in data.species[baby]['evolutions'])
            if (baby in snapshot.owned and level_evolution
                    and not any(mon.species == baby and mon.level < 100
                                for mon in snapshot.party + snapshot.stored)):
                missing.add(baby)
        for baby in babies & {133, 236, 43, 60, 79}:
            branches = {evo['species'] for evo in data.species[baby]['evolutions']}
            if baby in (43, 60):
                middle = 44 if baby == 43 else 61
                branches = {evo['species'] for evo in data.species[middle]['evolutions']}
                available = sum(mon.species in {baby, middle} for mon in snapshot.party + snapshot.stored)
                ready = available >= len(branches - snapshot.owned)
            else:
                ready = branch_parents(data, snapshot, baby, branches - snapshot.owned)
            if not ready:
                missing.add(baby)
        for target in missing:
            if target in unhatched:
                # An egg of this line is still waiting to hatch, so hatch it before breeding another.
                continue
            if target in snapshot.owned and not room:
                # A spare copy needs a box slot for each egg and parent shuffle, or the PC errand loops.
                continue
            choices.append((target, first.box is not None, second.box is not None, identity(first), identity(second),
                            first.species, second.species))
    policy._breeding_pairings = (key, choices)
    return choices


def journey(policy, snapshot, Goal):
    state, data = policy.collection, policy.data
    parents = snapshot.daycare
    project = state.get('breeding')
    if project is not None and 'species' not in project:
        project = state['breeding'] = recorded_species(data, snapshot, project)
    # Eggs brought from the PC hatch on the walks of other errands, so they do not hold the run here.
    brought = brought_eggs(state, snapshot)
    walk = any(mon.egg and (not brought or egg_key(mon) not in brought) for mon in snapshot.party)
    if project is None and walk:
        return nursery(policy, snapshot, Goal)
    if project is None:
        from .standdown import standing_down
        choices = [] if standing_down(policy, BREED_KEY) else pairings(policy, snapshot)
        from .ledger import BREEDING_FUNDS
        if choices and snapshot.money >= BREEDING_FUNDS:
            target, _, _, first, second, *species = deepcopy(min(choices))
            project = state['breeding'] = {'target': target, 'parents': [first, second], 'species': species,
                'duplicate': target in snapshot.owned}
    if project is None:
        return nursery(policy, snapshot, Goal) if walk else None
    unhatched = project['target'] in egg_lines(data, snapshot)
    note_egg(state, snapshot)
    project = state['breeding']
    complete = project.get('hatched') or unhatched
    # While an egg waits the Day Care man stands outside on Route 34, so his partner comes back only
    # after the egg. Talking to his empty spot inside would loop forever.
    man_partner = parents[0] and (complete or not member(parents[0], project, 0))
    if snapshot.egg_ready and (not unhatched or man_partner):
        if len(snapshot.party) == 6:
            return make_room(policy, snapshot, Goal, 'Make room for the Day Care egg', project)
        return policy.person(snapshot, 'collection_breed_egg', 'Receive the Day Care egg', 'ROUTE_34', 'DayCareManScript_Outside')
    if (not complete and all(parents) and all(member(mon, project, index) for index, mon in enumerate(parents))
            and project['target'] not in offspring(data, *parents)):
        # These two can never produce the target, so walking with them would wait forever.
        state['breeding'] = None
        return None
    for index, mon in enumerate(parents):
        if mon and (complete or not member(mon, project, index)):
            if len(snapshot.party) == 6:
                return make_room(policy, snapshot, Goal, 'Make room to retrieve the Day Care partner', project)
            return policy.person(snapshot, 'collection_breed_take_' + str(index), 'Retrieve the Day Care partner',
                                 'DAY_CARE', 'DayCareManScript_Inside' if index == 0 else 'DayCareLadyScript')
    if complete:
        state['breeding'] = None
        return nursery(policy, snapshot, Goal) if walk else None
    for index, current in enumerate(parents):
        if current:
            continue
        mon = next((mon for mon in snapshot.party + snapshot.stored if member(mon, project, index)), None)
        if mon is None:
            state['breeding'] = None
            return None
        if mon.box is not None:
            claim(state, BREED_CLAIM, mon)
            if len(snapshot.party) == 6:
                # A full party of eggs and sole field-move holders has nothing the PC can take, so the
                # errand would stand at the PC forever. The eggs hatch first and free a slot.
                return make_room(policy, snapshot, Goal, 'Bring the breeding partner from storage', project)
            return pc_goal(policy, snapshot, Goal, 'Bring the breeding partner from storage')
        return policy.person(snapshot, 'collection_breed_leave_' + str(index), 'Leave a partner at the Day Care',
                             'DAY_CARE', 'DayCareManScript_Inside' if index == 0 else 'DayCareLadyScript')
    return nursery(policy, snapshot, Goal)


def egg_key(mon):
    return [mon.trainer_id, list(mon.dvs), mon.species]


def brought_eggs(state, snapshot):
    """The eggs a hatching trip took from the PC that are still eggs, as egg keys."""
    if not state.get('hatching'):
        return []
    held = [egg_key(mon) for mon in snapshot.party + snapshot.stored if mon.egg]
    brought = [key for key in state.get('hatching') or () if key in held]
    if brought:
        state['hatching'] = brought
    else:
        state.pop('hatching', None)
    return brought


def _hatches(policy, snapshot, mons):
    """The eggs among ``mons`` worth hatching (release.hatch_worth), one at a time. The PC's rating key
    is built once for all of them, and not at all when none is an egg."""
    eggs = [mon for mon in mons if getattr(mon, 'egg', False)]
    keeps = hatch_worth(policy, snapshot) if eggs else None
    return (mon for mon in eggs if keeps(mon.species, mon.dvs))


def carried(policy, snapshot, mon):
    """Whether a party member is an egg a hatching trip brought from the PC that is worth hatching, or a
    copy another rung withdrew for its own work (release.CLAIMS).

    Every PC deposit ranks such a member after the ones no errand wants (put_away_rank), so an egg taken out to
    hatch stays out and a withdrawn copy stays until its work ends. An egg that adds nothing may go back to make
    room for a trainee, and so may one far from hatching when nothing else can (hatch_store).
    """
    from .release import claimed
    state = getattr(policy, 'collection', {})
    if getattr(mon, 'egg', False):
        return egg_key(mon) in brought_eggs(state, snapshot) and any(_hatches(policy, snapshot, (mon,)))
    return claimed(state, mon)


def put_away_rank(policy, snapshot, team, mon, owned):
    """How strongly ``mon`` stays when a member of ``team`` goes to the PC, lowest first. ``owned`` is from fetched.

    A copy another rung withdrew stays most, then a member the policy would fetch straight back for a water HM,
    then an egg brought out to hatch, then a member by the field moves only it knows (field_keep). The egg goes
    before the HM member because it makes one round trip, while that member would be swapped without end. While
    the hatching trip still fills the party it would fetch the egg back too, so the egg stays most until then.
    A trade's boxed partner keeps that trip waiting (hatching), so the egg may go meanwhile.
    """
    from .npc_trades import partner_waits
    refetched, sole = field_keep(policy.data, team, mon, owned)
    stays = carried(policy, snapshot, mon)
    filling = (policy.collection.get('hatch_fill') and sum(row.egg for row in team) < HATCH_BATCH
               and not partner_waits(policy, snapshot))
    return stays and (not mon.egg or bool(filling)), refetched, stays, sole


def hatch_spares(policy, snapshot, *, trainee=True):
    """Party slots a hatching trip may send to the PC to carry an egg, best choice first.

    The lead, the eggs, a member that keeps a field move, the breeding parents, the trainees, the Exp.
    Share holder and the legendary sleeper stay, or the next errand would fetch them straight back. An
    activity team is left out, because its errands run ahead of this one and a finished activity can
    leave its last team on record. With ``trainee`` False the training project's trainee may go too, as
    it may once another rung's goal is picked over the training (collection.draft drops its writes),
    from the lead as well when the level reorder would then move it out (training.level_lead_slot),
    since training put it there.
    """
    from .release import holds, partner, plan_partners
    state, party = policy.collection, snapshot.party
    partners = {key for key in plan_partners(state if trainee else {**state, 'training': None})
                if not isinstance(key, str)}
    # The roaming search's sleeper stays only while a beast it is for still roams. Once every beast is caught the
    # search never runs again to clear its record.
    from .quests import beasts_roaming
    sleeper = state.get('roam_lead')
    if sleeper and not beasts_roaming(policy, snapshot):
        sleeper = None
    partners.update(filter(None, map(partner, (state.get('share_holder'), sleeper))))
    share = policy.data.items.get('EXP_SHARE')
    project = state.get('training') or {}
    trainee_copy = None if trainee else partner(project.get('identity'), project.get('species'))
    trainee_leads = (trainee_copy is not None and bool(party) and holds({trainee_copy}, party[0])
                     and level_lead_slot(party) is not None)
    slots = [i for i, mon in enumerate(party) if (i or trainee_leads) and not mon.egg
             and not keeps_field_move(policy, snapshot, i) and mon.held_item != share and not holds(partners, mon)]
    return sorted(slots, key=lambda i: (bool(FIELD_MOVES.intersection(party[i].moves)),
                                        bool(party[i].held_item), party[i].level))


def hatching(policy, snapshot, Goal):
    """Bring a few eggs from the PC into the party so the walks of other errands hatch them.

    Eggs only hatch in the party, and an egg boxed to make room would otherwise wait forever. The trip
    fills the party up to HATCH_BATCH eggs once it carries none, then leaves the walking to training,
    hunts and the patrol. Every training plan asks here first, so the trip also fits in the training
    that prepares a legendary or roamer lead. With every box and the party full the eggs wait for the
    release errand to free a slot.
    """
    from .standdown import standing_down
    state = policy.collection
    carried = sum(getattr(mon, 'egg', False) for mon in snapshot.party)
    stored = getattr(snapshot, 'stored', ())
    # Only eggs that add something get a trip, and only ones whose pull the game did not refuse lately. The rest
    # stay boxed rather than hold up training.
    hatches = list(_hatches(policy, snapshot, stored))
    boxed = any(not pull_blocked(policy, snapshot, mon) for mon in hatches)
    if not boxed and carried < HATCH_BATCH and state.get('hatch_fill') and hatches:
        refused_trip(policy, snapshot, hatches)
    # A Battle Tower run or a Time Capsule restore needs an exact party, so the eggs wait for it.
    if (not boxed or carried >= HATCH_BATCH or state.get('breeding') or state.get('tower')
            or state.get('time_capsule_restore') or standing_down(policy, HATCH_KEY) or carried and not state.get('hatch_fill')):
        state.pop('hatch_fill', None)
        state.pop('hatch_ops', None)
        return None
    # A trainee waiting in the PC needs the party slot, so the eggs wait for it, and so does the partner of an
    # in-game trade under way. The holder of the item its walk fetches comes out ahead of the eggs instead
    # (hatch_arrive).
    from .npc_trades import partner_waits
    project = state.get('training') or {}
    if project and any(identity(mon) == project['identity'] for mon in stored) or partner_waits(policy, snapshot):
        return None
    if len(snapshot.party) >= 6 and (not hatch_spares(policy, snapshot) or free_slots(snapshot) < 1):
        # Once the holder is out the trip ends with the party full. The give makes the holder a spare, and
        # going back to the PC to swap it for one more egg would be a second visit. The eggs left in the box
        # come out with the next trip, once the carried ones hatch.
        if holder_out(policy, snapshot):
            state.pop('hatch_fill', None)
            state.pop('hatch_ops', None)
        return None
    if project and 'share_holder' not in state and (holder := stored_holder(policy, snapshot)) is not None:
        state['share_holder'] = identity(holder)
    state['hatch_fill'] = True
    goal = policy.storage_goal(snapshot)
    return replace(goal, key='collection_hatch_pc', label='Bring eggs from storage to hatch')


def _held_up(policy, snapshot):
    """The slots of the carried eggs in a full party with no spare beside them, which hold a PC swap up."""
    party = snapshot.party
    if len(party) < 6:
        return []
    eggs = [i for i, mon in enumerate(party) if mon.egg and carried(policy, snapshot, mon)]
    return eggs if eggs and not hatch_spares(policy, snapshot) else []


def hatch_walk(policy, snapshot):
    """Whether a PC swap should wait while the party walks an egg to hatching.

    An egg brought out to hatch stays out, so with a full party and no spare beside it the swap could only
    store a member that keeps a field move, which the next route fetches straight back. The swap waits only
    for an egg HATCH_WAIT cycles from hatching, whose hatched partner soon becomes a spare. Otherwise it
    stores an egg (hatch_store), which keeps its cycles in the box and comes back out to hatch (hatching).
    """
    return any(snapshot.party[i].friendship <= HATCH_WAIT for i in _held_up(policy, snapshot))


def hatch_store(policy, snapshot):
    """The party slot of the carried egg a PC swap stores rather than wait on, the furthest from hatching, or
    None when no carried egg holds the swap up or one is about to hatch (hatch_walk)."""
    eggs = _held_up(policy, snapshot)
    if not eggs or any(snapshot.party[i].friendship <= HATCH_WAIT for i in eggs):
        return None
    return max(eggs, key=lambda i: snapshot.party[i].friendship)


def pull(snapshot, mon):
    """The withdrawal that brings the stored ``mon`` into the party."""
    return Storage('WITHDRAW', mon.position, len(snapshot.party))


def pull_blocked(policy, snapshot, mon):
    """Whether the game refused the pull of the stored ``mon`` lately, which the policy blocks for a minute by its
    box and slot (menus.block_key)."""
    until = getattr(policy, 'blocked', {}).get(block_key(pull(snapshot, mon), mon.box))
    return until is not None and until > policy.clock


def refused_trip(policy, snapshot, eggs):
    """End a hatching trip when the game refused the pull of every egg left (``eggs``) lately, so they wait in
    the box (pull_blocked). Such an end counts when one of its refusals is new to the count (MenuPart.charge), so
    a trip replayed from a restored save counts once, and HATCH_REFUSALS of them stand hatching down."""
    from .standdown import exhausted, stand_down
    state = policy.collection
    keys = [block_key(pull(snapshot, mon), mon.box) for mon in eggs]
    fresh = state.pop('hatch_fill', None) and [key for key in keys if policy.charge(key)]
    if fresh and exhausted(policy, 'refused:' + HATCH_KEY, HATCH_REFUSALS):
        stand_down(policy, HATCH_KEY)
    state.pop('hatch_ops', None)


def hatch_arrive(policy, snapshot):
    """Withdraw the holder named for the trainee's item fetch (hatching) and then a stored egg, or deposit a spare
    partner first when the party is full.

    A pull the game refused is blocked for a minute by its box and slot. While its pull is blocked the holder
    waits, and a refusal of the pull its project asked for counts against the item it holds (training.held_back),
    so a holder the PC will not hand over costs that item and never the eggs. An egg whose pull is blocked waits
    in the box, and a trip with only such eggs left ends (refused_trip).
    """
    from .standdown import stand_down
    state = policy.collection
    state['hatch_ops'] = state.get('hatch_ops', 0) + 1
    pending = list(_hatches(policy, snapshot, snapshot.stored))
    eggs = sorted((mon for mon in pending if not pull_blocked(policy, snapshot, mon)),
                  key=lambda mon: (mon.box != snapshot.active_box, mon.box))
    holder = stored_holder(policy, snapshot)
    if holder is not None and identity(holder) == state.get('share_holder'):
        if pull_blocked(policy, snapshot, holder):
            held_back(policy, pull(snapshot, holder), state['training'],
                      egg=holder.held_item == policy.data.items.get('LUCKY_EGG'), box=holder.box)
        else:
            eggs.insert(0, holder)
    else:
        holder = None
    if pending and not eggs:
        refused_trip(policy, snapshot, pending)
        return 'b'
    if not eggs or state['hatch_ops'] > HATCH_OPS:
        # Nothing left to bring, or the trip keeps failing. Leave the PC and let other work go on.
        stand_down(policy, HATCH_KEY)
        state.pop('hatch_fill', None)
        state.pop('hatch_ops', None)
        return 'b'
    if len(snapshot.party) < 6:
        mon = eggs[0]
        if mon.box != snapshot.active_box:
            policy.menu = ChangeBox(mon.box)
        elif mon is holder:
            # The project asks for the holder, so a refusal of it counts against the project (training.held_back).
            ask(policy, state['training'], pull(snapshot, mon))
        else:
            if mon.egg and egg_key(mon) not in state.setdefault('hatching', []):
                state['hatching'].append(egg_key(mon))
            policy.menu = pull(snapshot, mon)
        return 'a'
    spares = hatch_spares(policy, snapshot)
    if snapshot.box_counts[snapshot.active_box] >= 20:
        box = next((i for i, count in enumerate(snapshot.box_counts) if count < 20), None)
        if box is None or not spares:
            stand_down(policy, HATCH_KEY)
            return 'b'
        policy.menu = ChangeBox(box)
        return 'a'
    if not spares:
        stand_down(policy, HATCH_KEY)
        return 'b'
    policy.menu = Storage('DEPOSIT', spares[0], len(snapshot.party))
    return 'a'


def pc_goal(policy, snapshot, Goal, label):
    goal = policy.storage_goal(snapshot)
    return replace(goal, key='collection_breed_pc', label=label)


def arrive(policy, snapshot):
    key, state = policy.goal.key, policy.collection
    project = state.get('breeding')
    if key == 'collection_hatch':
        return 'wait'
    if key == 'collection_hatch_pc':
        return hatch_arrive(policy, snapshot)
    if not project:
        return None
    if key.startswith('collection_breed_leave_'):
        index = int(key[-1])
        slot = next((i for i, mon in enumerate(snapshot.party) if member(mon, project, index)), None)
        if slot is None:
            return 'b'
        policy.menu = DayCare(index, slot)
        return 'a'
    if key.startswith('collection_breed_take_'):
        policy.menu = DayCare(int(key[-1]))
        return 'a'
    if key == 'collection_breed_pc':
        if len(snapshot.party) == 6:
            if snapshot.box_counts[snapshot.active_box] >= 20:
                box = next((i for i, count in enumerate(snapshot.box_counts) if count < 20), None)
                if box is not None:
                    policy.menu = ChangeBox(box)
                    return 'a'
                return 'b'
            candidates = spare_slots(policy, snapshot, project)
            if not candidates:
                return 'b'
            policy.menu = Storage('DEPOSIT', candidates[0], 6)
        else:
            species = state.get('breed_withdraw_species')
            mon = next((mon for mon in snapshot.stored if identity(mon) == state.get('breed_withdraw')
                        and (species is None or mon.species == species)), None)
            if mon:
                policy.menu = ChangeBox(mon.box) if mon.box != snapshot.active_box else Storage('WITHDRAW', mon.position, len(snapshot.party))
        return 'a'
    return None
