"""Plans Day Care and hatching trips. Core holds the breeding rules (``pokecore.gen2.breeding``)."""
from copy import deepcopy
from dataclasses import replace
from functools import cache, partial
from itertools import combinations
from operator import itemgetter

from pokecore.gen2.breeding import TYROGUE, branch_parents, descendants_wanted, egg_lines, free_slots, offspring, retrieval_cost
from pokecore.identity import family

from .menus import ChangeBox, DayCare, Storage, block_key
from .release import BREED_CLAIM, claim, free_box, hatch_worth, keeps_hatch, last_place, room
from .field_keep import fetched, field_keep
from .requests import queued, reads, unasked
from ..pcvalue import comes_home, lodges
from ..planning.jobs import BREED
from ..planning.ledger import BOX_RESERVE, FIELD_MOVES, box_wanted
from .training import ask, held_back, holder_out, identity, level_lead_slot, sealed, stored_holder


# Eggs carried at once, beside the lead.
HATCH_BATCH = 5
# No new pair is bred while this many eggs wait in the party and the PC.
WAITING_EGGS = 3
# Free places an egg of a species held needs: its own, and two for the PC trips of its parents.
EGG_PLACES = 3
# PC operations a hatching trip may take before it stands down instead of looping at the PC.
HATCH_OPS = 30
# Egg cycles left at most on a carried egg a PC swap waits for. Each cycle is 256 steps.
HATCH_WAIT = 1
HATCH_KEY = 'hatch'
BREED_KEY = 'breed'
# Hatching trips that may end with every pull refused before hatching stands down.
HATCH_REFUSALS = 3
# Babies that evolve into more than one species, themselves (Eevee, Tyrogue, Slowpoke) or as the stage they
# evolve into (Oddish, Poliwag).
BRANCHING = {133, 236, 79}
MIDDLE_STAGES = {43: 44, 60: 61}


def member(mon, project, index):
    """Whether ``mon`` is the project's parent in Day Care slot ``index``.

    Two Pokémon of one trainer can share all five DVs, so the species is compared too.
    """
    species = project.get('species')
    return identity(mon) == project['parents'][index] and (species is None or mon.species == species[index])


def parent(mon, project):
    return any(member(mon, project, index) for index in range(2))


def standing(policy, snapshot, project):
    """``project`` with its species, or None once a person's request asks for a parent that is not in care yet."""
    if 'species' not in project:
        project = recorded_species(policy.data, snapshot, project)
    here = snapshot.party + snapshot.stored
    if project and any(member(mon, project, index) and queued(policy, mon) for mon in here for index in (0, 1)):
        return None
    return project


def recorded_species(data, snapshot, project):
    """Fill in the parent species an older save lacks, or None when no pair fits."""
    pool = snapshot.party + snapshot.stored + tuple(mon for mon in snapshot.daycare if mon)
    options = [[mon for mon in pool if identity(mon) == wanted] for wanted in project['parents']]
    for first in options[0]:
        for second in options[1]:
            if first is not second and project['target'] in offspring(data, first, second):
                return {**project, 'species': [first.species, second.species]}
    return None


def finished(project, snapshot):
    """Whether the project's egg exists or was seen before (note_egg). A caught copy never ends a duplicate
    project, since its pair still has no egg."""
    return bool(project.get('hatched') or project['target'] in snapshot.owned and not project.get('duplicate')
                or any(mon.egg and mon.species == project['target'] for mon in snapshot.party + snapshot.stored))


def note_egg(state, snapshot):
    """Remember that the running project is finished, since its egg can hatch, evolve or leave before both
    parents are home."""
    project = state.get('breeding')
    if project and not project.get('hatched') and finished(project, snapshot):
        state['breeding'] = {**project, 'hatched': True}


def keeps_field_move(policy, snapshot, slot):
    party = snapshot.party
    return any(field_keep(policy.data, party, party[slot], fetched(snapshot)))


def spare_slots(policy, snapshot, project):
    """Party slots the breeding errands may send to the PC, best choice first.

    A member that keeps a field move stays, or the policy would fetch it straight back for the next HM
    obstacle. A copy another rung withdrew for its own work goes last (carried).
    """
    party, complete = snapshot.party, finished(project, snapshot)
    slots = [i for i, mon in enumerate(party) if i and not mon.egg and not keeps_field_move(policy, snapshot, i)
             and (complete or not parent(mon, project))]
    return sorted(slots, key=lambda i: (carried(policy, snapshot, party[i]),
                                        bool(FIELD_MOVES.intersection(party[i].moves)), party[i].level))


def make_room(policy, snapshot, Goal, label, project):
    spare = spare_slots(policy, snapshot, project)
    if not spare and any(mon.egg for mon in snapshot.party):
        # Hatching an egg gives the party a Pokémon it can spare.
        return nursery(policy, snapshot, Goal)
    if not spare or free_slots(snapshot) < 1:
        if finished(project, snapshot):
            # Its parents are still in the Day Care, so it waits for room while other goals run.
            return None
        # Otherwise the errand would press B at the PC forever.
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
    """Every field of ``mon`` the pair search reads, as a cache key (pairings). A field read there and missing
    here gives stale pairs. A Tyrogue's branch also reads its level and stat experience."""
    row = (mon.species, mon.egg, mon.box is not None, FIELD_MOVES.intersection(mon.moves), mon.dvs,
           mon.trainer_id, mon.level < 100)
    return row + (mon.level, mon.stat_exp) if mon.species == TYROGUE else row


def in_care(snapshot):
    """The Day Care parents as a cache key. The cartridge adds experience to each parent on every step the
    player walks, so the key leaves it out."""
    return tuple(view(mon) if mon else None for mon in getattr(snapshot, 'daycare', ()))


def places(snapshot):
    """The free PC places, less those the Pokémon at the Day Care come home to. A pair on its way there changes
    nothing, since each parent leaves the place it needs again."""
    return free_slots(snapshot) - sum(map(bool, getattr(snapshot, 'daycare', None) or ()))


def short(snapshot):
    """Whether the PC is within its reserve, so eggs come one at a time and never twice of one family."""
    return places(snapshot) <= BOX_RESERVE


def roomless(policy, snapshot):
    """The species whose egg has no place: every one at the last place, and those registered below EGG_PLACES."""
    if last_place(policy, snapshot):
        return frozenset(policy.data.species)
    return frozenset() if places(snapshot) >= EGG_PLACES else frozenset(snapshot.owned)


def takes_egg_place(policy, snapshot, species):
    """Whether ``species``, registered but held nowhere and met by chance, would leave fewer than EGG_PLACES. An egg can
    bring one too. A hunt's own target and a linked game's wish are not met by chance."""
    from .postgame import hunt_project
    if places(snapshot) > EGG_PLACES or policy.demand.get(species) or 'red' not in policy.completed:
        return False
    hunt = hunt_project(policy) or {}
    daycare = (mon for mon in getattr(snapshot, 'daycare', None) or () if mon)
    return species != hunt.get('species') and all(mon.species != species for mon in (*snapshot.party, *snapshot.stored, *daycare))


def pairings(policy, snapshot, spare=False):
    """Every Day Care pair worth breeding, as (target, first boxed, second boxed, identities, species). With ``spare``
    the best pair for each species that needs none, whose egg may still hatch into a better copy or a shiny.

    The search is slow for a large collection, so the last answer is kept until its key changes. A hatch
    for demand asks the PC rating (release.keeps_hatch), which reads every field, so under demand the key
    holds the whole party and PC and not only each view.
    """
    data, parents = policy.data, snapshot.daycare
    if eggs_wait(snapshot):
        return []
    barred = egg_lines(data, snapshot) | roomless(policy, snapshot)
    if any(policy.demand.values()):
        held = (snapshot.party, snapshot.stored)
    else:
        held = (tuple(map(view, snapshot.party)), tuple(map(view, snapshot.stored)))
    key = (*held, in_care(snapshot), frozenset(snapshot.owned), tuple(sorted(policy.demand.items())), barred, reads(policy))
    cached = getattr(policy, '_breeding_pairings', (None,))
    if cached[0] == key:
        return cached[2 if spare else 1]
    mons = [mon for mon in unasked(policy, snapshot.party[1:] + snapshot.stored + tuple(mon for mon in parents if mon))
            if not mon.egg and (mon.box is not None or not FIELD_MOVES.intersection(mon.moves))]
    needs = cache(partial(egg_needed, policy, snapshot))
    choices, spares = [], {}
    for first, second in combinations(mons, 2):
        for target in offspring(data, first, second) - barred:
            pair = (target, first.box is not None, second.box is not None, identity(first), identity(second),
                    first.species, second.species)
            if needs(target):
                choices.append(pair)
                continue
            # A shiny parent hands down most of its DVs, and then the best ones do.
            hope = (first.shiny + second.shiny, sum(first.dvs) + sum(second.dvs))
            spares[target] = max(spares.get(target, (hope, pair)), (hope, pair), key=itemgetter(0))
    spares = [pair for _, pair in spares.values()]
    policy._breeding_pairings = (key, choices, spares)
    return spares if spare else choices


def egg_needed(policy, snapshot, baby):
    """Whether a missing entry, a linked game or an evolution waits for one more ``baby``."""
    data, held = policy.data, snapshot.party + snapshot.stored
    if baby not in snapshot.owned or descendants_wanted(data, snapshot, policy.demand, baby):
        return True
    if policy.demand.get(baby, 0) and keeps_hatch(policy, snapshot, baby):
        return True
    evolutions = data.species[baby]['evolutions']
    if (any(evo['method'] in {'level', 'happiness', 'stat'} and evo['species'] not in snapshot.owned for evo in evolutions)
            and not any(mon.species == baby and mon.level < 100 for mon in held)):
        return True
    if baby in MIDDLE_STAGES:
        middle = MIDDLE_STAGES[baby]
        branches = {evo['species'] for evo in data.species[middle]['evolutions']} - snapshot.owned
        return sum(mon.species in {baby, middle} for mon in held) < len(branches)
    return baby in BRANCHING and not branch_parents(data, snapshot, baby,
                                                    {evo['species'] for evo in evolutions} - snapshot.owned)


def next_pair(policy, snapshot):
    """The pair to breed next, of the species that waited longest for a turn, or None. A pair no plan needs comes only
    when there is no other, and only when the PC would keep its best egg. ``short`` of room a species not held comes
    before both."""
    rotation, tight = policy.turns.rotation, short(snapshot)
    held = {mon.species for mon in snapshot.party + snapshot.stored if not mon.egg} if tight else ()

    def order(row):
        return row[0] in held, rotation.wait(BREED, family(row[0])), row

    def turns(rows):
        return sorted((row for row in rows if not (tight and rotation.latest(BREED, family(row[0])))), key=order)
    needed = next(iter(turns(pairings(policy, snapshot))), None)
    if needed and needed[0] not in held:
        return needed
    keeps = hatch_worth(policy, snapshot)
    spare = next((row for row in turns(pairings(policy, snapshot, spare=True)) if keeps(row[0], (15,) * 5)), None)
    return min(filter(None, (needed, spare)), key=lambda row: row[0] in held, default=None)


def journey(policy, snapshot, Goal):
    state, data = policy.collection, policy.data
    parents = snapshot.daycare
    project = state.get('breeding')
    if project is not None:
        project = state['breeding'] = standing(policy, snapshot, project)
    # Eggs brought from the PC hatch on the walks of other errands, so they do not hold the run here.
    brought = brought_eggs(state, snapshot)
    walk = any(mon.egg and (not brought or egg_key(mon) not in brought) for mon in snapshot.party)
    if project is None and walk:
        return nursery(policy, snapshot, Goal)
    if project is None:
        from .ledger import BREEDING_FUNDS
        from .standdown import standing_down
        payable = snapshot.money >= BREEDING_FUNDS and not standing_down(policy, BREED_KEY)
        if payable and (pair := next_pair(policy, snapshot)) is not None:
            target, _, _, first, second, *species = deepcopy(pair)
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
            return talk_goal(policy, snapshot, index, leaves=False)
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
                return make_room(policy, snapshot, Goal, 'Bring the breeding partner from storage', project)
            return pc_goal(policy, snapshot, Goal, 'Bring the breeding partner from storage')
        return talk_goal(policy, snapshot, index, leaves=True)
    return nursery(policy, snapshot, Goal)


def egg_key(mon):
    return [mon.trainer_id, list(mon.dvs), mon.species]


def brought_eggs(state, snapshot):
    """The keys of the eggs a hatching trip took from the PC that are still eggs."""
    if not state.get('hatching'):
        return []
    held = [egg_key(mon) for mon in snapshot.party + snapshot.stored if mon.egg]
    brought = [key for key in state.get('hatching') or () if key in held]
    if brought:
        state['hatching'] = brought
    else:
        state.pop('hatching', None)
    return brought


def eggs_wait(snapshot):
    """Whether so many eggs wait that no new pair is bred, which is one while ``short`` of room."""
    eggs = sum(getattr(mon, 'egg', False) for mon in (*snapshot.party, *getattr(snapshot, 'stored', ())))
    return eggs >= (1 if short(snapshot) else WAITING_EGGS)


def hatches_all(policy, snapshot):
    """Whether every waiting egg hatches, whatever the PC thinks of it. An egg is never released, so it holds its slot
    for good, and too many stop the breeding (eggs_wait). Otherwise only while the boxes are below their reserve, or
    below the refill mark while eggs of a trip are out. A carried egg counts as boxed, since what hatches needs a
    slot, so the trip itself never ends the shortage."""
    if eggs_wait(snapshot):
        return True
    counts = getattr(snapshot, 'box_counts', None)
    eggs = sum(getattr(mon, 'egg', False) for mon in snapshot.party)
    return counts is not None and bool(box_wanted(free_slots(snapshot) - eggs, bool(policy.collection.get('hatching'))))


def _hatches(policy, snapshot, mons):
    """The eggs among ``mons`` to hatch, with every one a trip has brought out before. The slow PC rating is not
    built when none is an egg."""
    eggs = [mon for mon in mons if getattr(mon, 'egg', False)]
    if not eggs or hatches_all(policy, snapshot):
        return eggs
    brought, keeps = brought_eggs(policy.collection, snapshot), hatch_worth(policy, snapshot)
    return (mon for mon in eggs if egg_key(mon) in brought or keeps(mon.species, mon.dvs))


def carried(policy, snapshot, mon):
    """Whether a party member is an egg a hatching trip brought from the PC, or a copy another rung withdrew
    for its own work (release.CLAIMS)."""
    from .release import claimed
    state = getattr(policy, 'collection', {})
    if getattr(mon, 'egg', False):
        return egg_key(mon) in brought_eggs(state, snapshot)
    return claimed(state, mon)


def put_away_rank(policy, snapshot, team, mon, owned):
    """How strongly ``mon`` stays when a member of ``team`` goes to the PC, lowest first. ``owned`` is from fetched.

    An egg brought out to hatch goes before a water HM member, since the egg makes one round trip while that
    member would be fetched back and swapped without end. While the hatching trip still fills the party it
    would fetch the egg back too, so the egg stays most until then.
    """
    from .npc_trades import partner_waits
    refetched, sole = field_keep(policy.data, team, mon, owned)
    stays = carried(policy, snapshot, mon)
    filling = policy.collection.get('hatch_fill') and not partner_waits(policy, snapshot)
    return stays and (not mon.egg or bool(filling)), refetched, stays, sole


def hatch_spares(policy, snapshot, *, trainee=True):
    """Party slots a hatching trip may send to the PC to carry an egg, best choice first.

    Members the next errand would fetch straight back stay. An activity team may go, since a finished
    activity can leave its last team on record. With ``trainee`` False the training project's trainee may
    go too, from the lead as well when the level reorder would then move it out (training.level_lead_slot).
    While every egg hatches they may take every other slot, so then the strongest member stays too.
    """
    from .release import holds, partner, plan_partners
    state, party = policy.collection, snapshot.party
    partners = {key for key in plan_partners(state if trainee else {**state, 'training': None})
                if not isinstance(key, str)}
    # Once every beast is caught the roaming search never runs again to clear its sleeper's record.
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
    ace = max(party, key=lambda mon: (not mon.egg, mon.level)) if party and hatches_all(policy, snapshot) else None
    slots = [i for i, mon in enumerate(party) if (i or trainee_leads) and not mon.egg and mon is not ace
             and not keeps_field_move(policy, snapshot, i) and mon.held_item != share and not holds(partners, mon)]
    return sorted(slots, key=lambda i: (bool(FIELD_MOVES.intersection(party[i].moves)),
                                        bool(party[i].held_item), party[i].level))


def goes_first(policy, snapshot, stored):
    """Whether a trainee waiting in the PC, or the partner of an in-game trade, needs the party slot before an egg."""
    from .npc_trades import partner_waits
    project = policy.collection.get('training')
    return project and any(identity(mon) == project['identity'] for mon in stored) or partner_waits(policy, snapshot)


def hatching(policy, snapshot, Goal):
    """Bring a few eggs from the PC into the party so the walks of other errands hatch them.

    The trip starts once the party carries none and fills it up to HATCH_BATCH eggs. While every egg hatches
    (hatches_all) it ends for good once the party has no slot to give, so one free slot never starts a visit for
    one more egg.
    """
    from .standdown import standing_down
    state = policy.collection
    carried = sum(getattr(mon, 'egg', False) for mon in snapshot.party)
    stored = getattr(snapshot, 'stored', ())
    hatches = list(_hatches(policy, snapshot, stored))
    boxed = any(not pull_blocked(policy, snapshot, mon) for mon in hatches)
    if not boxed and carried < HATCH_BATCH and hatches:
        refused_trip(policy, snapshot, hatches)
    # A Battle Tower run or a Time Capsule restore needs an exact party, so the eggs wait for it.
    if (not boxed or carried >= HATCH_BATCH or state.get('breeding') or state.get('tower')
            or state.get('time_capsule_restore') or standing_down(policy, HATCH_KEY) or carried and not state.get('hatch_fill')):
        state.pop('hatch_fill', None)
        state.pop('hatch_ops', None)
        return None
    if goes_first(policy, snapshot, stored):
        return None
    project = state.get('training')
    if len(snapshot.party) >= 6 and (not hatch_spares(policy, snapshot) or free_slots(snapshot) < 1):
        # Once the holder is out the trip ends. Swapping it for one more egg would take a second visit.
        if holder_out(policy, snapshot) or hatches_all(policy, snapshot):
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

    With no spare the swap could only store a member that keeps a field move, which the next route fetches
    straight back. An egg's friendship byte holds the cycles left, and it keeps them in the box.
    """
    return any(snapshot.party[i].friendship <= HATCH_WAIT for i in _held_up(policy, snapshot))


def hatch_store(policy, snapshot):
    """The party slot of the carried egg a PC swap stores, the furthest from hatching, or None when none
    holds the swap up or one is about to hatch (hatch_walk)."""
    eggs = _held_up(policy, snapshot)
    if not eggs or any(snapshot.party[i].friendship <= HATCH_WAIT for i in eggs):
        return None
    return max(eggs, key=lambda i: snapshot.party[i].friendship)


def pull(snapshot, mon):
    return Storage('WITHDRAW', mon.position, len(snapshot.party))


def pull_blocked(policy, snapshot, mon):
    """Whether the game refused the pull lately. The block lasts a minute, by box and slot (menus.block_key)."""
    until = getattr(policy, 'blocked', {}).get(block_key(pull(snapshot, mon), mon.box))
    return until is not None and until > policy.clock


def refused_trip(policy, snapshot, eggs):
    """End a hatching trip when the game refused the pull of every egg left. It counts only when a refusal is
    new (MenuPart.charge), so a trip replayed from a restored save counts once."""
    from .standdown import exhausted, stand_down
    state = policy.collection
    keys = [block_key(pull(snapshot, mon), mon.box) for mon in eggs]
    fresh = state.pop('hatch_fill', None) and [key for key in keys if policy.charge(key)]
    if fresh and exhausted(policy, 'refused:' + HATCH_KEY, HATCH_REFUSALS):
        stand_down(policy, HATCH_KEY)
    state.pop('hatch_ops', None)


def hatch_arrive(policy, snapshot):
    """Withdraw the holder of the trainee's item and then a stored egg, or first deposit a spare partner.

    A holder the PC will not hand over counts against its item (training.held_back) and never the eggs.
    """
    from .standdown import stand_down
    state = policy.collection
    state['hatch_ops'] = state.get('hatch_ops', 0) + 1
    pending, keeps = list(_hatches(policy, snapshot, snapshot.stored)), hatch_worth(policy, snapshot)
    eggs = sorted((mon for mon in pending if not pull_blocked(policy, snapshot, mon)),
                  key=lambda mon: (not keeps(mon.species, mon.dvs), mon.box != snapshot.active_box, mon.box))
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
        stand_down(policy, HATCH_KEY)
        state.pop('hatch_fill', None)
        state.pop('hatch_ops', None)
        return 'b'
    if len(snapshot.party) < 6:
        mon = eggs[0]
        if mon.box != snapshot.active_box:
            policy.menu = ChangeBox(mon.box)
        elif mon is holder:
            # A refusal of the holder counts against the project (training.held_back).
            ask(policy, state['training'], pull(snapshot, mon))
        else:
            if mon.egg and egg_key(mon) not in state.setdefault('hatching', []):
                state['hatching'].append(egg_key(mon))
            policy.menu = pull(snapshot, mon)
        return 'a'
    spares = hatch_spares(policy, snapshot)
    if snapshot.box_counts[snapshot.active_box] >= 20:
        box = free_box(snapshot)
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


# Stands for the breeding project at a PC visit that makes room for a lodger. It has no parents to keep.
LODGING = {'hatched': True}


def lodger(policy, snapshot):
    """The Day Care talk that leaves a level 100 party member there while everything is full, or takes it back once
    its place leaves the last one free, or None. Both are read from the save alone, so a restart changes nothing."""
    parents, fees = snapshot.daycare, retrieval_cost(policy.data, snapshot)
    if policy.collection.get('breeding'):
        return None
    if any(parents) and comes_home(room(policy, snapshot)) and snapshot.money >= fees:
        # The man stands outside while an egg waits.
        return DayCare(1) if parents[1] else None if snapshot.egg_ready else DayCare(0)
    if not sealed(policy, snapshot):
        return None
    party, rated = snapshot.party, policy.pc_rated(snapshot)
    strong = [slot for slot, mon in enumerate(party) if mon.level >= 100 and not mon.egg]
    slots = [slot for slot in hatch_spares(policy, snapshot) if lodges(rated[slot]) and not queued(policy, party[slot])]
    if len(strong) < 2:
        return None
    # Two that could breed would bring an egg.
    return next((DayCare(index, slot) for index in (1, 0) if parents[index] is None and not (index == 0 and snapshot.egg_ready)
                 for slot in slots if not (parents[1 - index] and offspring(policy.data, parents[1 - index], party[slot]))), None)


def lodge(policy, snapshot, Goal):
    """The way out of a full PC. The party slot a lodger leaves lets the PC swap again."""
    talk = lodger(policy, snapshot)
    if talk is None:
        return None
    if talk.slot is None and len(snapshot.party) == 6:
        return make_room(policy, snapshot, Goal, 'Make room for the Pokémon at the Day Care', LODGING)
    return talk_goal(policy, snapshot, talk.parent, talk.slot is not None)


def talk_goal(policy, snapshot, index, leaves):
    key, label = ('leave', 'Leave a partner at the Day Care') if leaves else ('take', 'Retrieve the Day Care partner')
    return policy.person(snapshot, f'collection_breed_{key}_{index}', label, 'DAY_CARE',
                         'DayCareManScript_Inside' if index == 0 else 'DayCareLadyScript')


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
    if key == 'collection_breed_pc':
        return pc_arrive(policy, snapshot, project or LODGING)
    if not key.startswith('collection_breed_'):
        return None
    if not project:
        policy.menu = lodger(policy, snapshot)
        return 'a' if policy.menu else None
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
    return None


def pc_arrive(policy, snapshot, project):
    if len(snapshot.party) == 6:
        if snapshot.box_counts[snapshot.active_box] >= 20:
            box = free_box(snapshot)
            if box is not None:
                policy.menu = ChangeBox(box)
                return 'a'
            return 'b'
        candidates = spare_slots(policy, snapshot, project)
        if not candidates:
            return 'b'
        policy.menu = Storage('DEPOSIT', candidates[0], 6)
        return 'a'
    species, wanted = policy.collection.get('breed_withdraw_species'), policy.collection.get('breed_withdraw')
    mon = next((mon for mon in snapshot.stored if identity(mon) == wanted and (species is None or mon.species == species)), None)
    if mon:
        policy.menu = ChangeBox(mon.box) if mon.box != snapshot.active_box else Storage('WITHDRAW', mon.position, len(snapshot.party))
    return 'a'
