"""Free PC storage by letting the lowest-value Pokémon go, with the rules in pcvalue.py.

A release loses the held item for good, so the last copy of an item a plan wants must never leave with one.
"""
from functools import cache
from hashlib import blake2b

from pokecore.identity import family

from ..runtime.requests import releases
from ..trade.preferences import identity, signature
from .facts import facts
from .requests import families as families_asked

BOX_CAPACITY = 20
# Item number in all three games (pret constants/item_constants.asm). Mr. Pokémon gives the only one.
EXP_SHARE = 0x39
# Crystal's caught landmark for a gift and for an event Pokémon (pokecore gen2/ram.py caught_details).
GIFT_LANDMARK, EVENT_LANDMARK = 0x7E, 0x7F


def headroom(snapshot):
    """Free slots across every box."""
    return sum(BOX_CAPACITY - count for count in snapshot.box_counts)


def room(policy, snapshot):
    """Free slots a catch may fill, across the party and every box (pcvalue.reserve_allows), less those of the
    Pokémon at the Day Care, which come home, and of a breeding project's egg until that is held."""
    project = getattr(policy, 'collection', {}).get('breeding')
    coming = sum(map(bool, getattr(snapshot, 'daycare', None) or ())) + bool(project and not project.get('hatched'))
    return headroom(snapshot) + max(6 - len(getattr(snapshot, 'party', ())), 0) - coming


def last_place(policy, snapshot):
    """Whether the last free place is all that is left. No gift, prize, contest catch or egg may take it, since with
    none no Pokémon can leave the PC and nothing but the party plays on. When something may go, a release makes room
    for them first."""
    from ..pcvalue import UPGRADE_RESERVE
    return bool(getattr(snapshot, 'box_counts', ())) and room(policy, snapshot) <= UPGRADE_RESERVE


def full(policy, snapshot, takes_last=False):
    """Whether only the last place is left and nothing may go to win it back at once, so no hunt runs. A missing entry
    and a shiny a person asked for (``takes_last``) may still take that place."""
    from ..pcvalue import may_go
    if not last_place(policy, snapshot) or takes_last and room(policy, snapshot) > 0:
        return False
    return not any(map(may_go, rating(policy, snapshot)))


def rating(policy, snapshot):
    """The rated PC, the plan's own while it keeps one."""
    return policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)


def shiny_full(policy, snapshot):
    """``full`` for the bot's own shiny hunt, which may take the last place when a copy can go after it."""
    return full(policy, snapshot) and full(policy, snapshot, rating(policy, snapshot).goes_when_full)


def free_box(snapshot):
    """The first box with a free slot, or None when all are full."""
    return next((box for box, count in enumerate(snapshot.box_counts) if count < BOX_CAPACITY), None)


def roomiest_box(snapshot):
    """The box other than the active one with the most free slots, or None when all are full."""
    active = getattr(snapshot, 'active_box', None)
    free = [(BOX_CAPACITY - count, -box) for box, count in enumerate(snapshot.box_counts)
            if box != active and count < BOX_CAPACITY]
    return -max(free)[1] if free else None


def switch_box(snapshot):
    """The box to switch to before the active box runs out, or None.

    With six in the party a catch goes to the active box only, whatever room the other boxes have. The new
    box needs two free slots, or the next catch would send the run straight back to a PC.
    """
    counts, active = getattr(snapshot, 'box_counts', None), getattr(snapshot, 'active_box', None)
    if not counts or active is None or len(getattr(snapshot, 'party', ())) < 6:
        return None
    if active < len(counts) and BOX_CAPACITY - counts[active] > 1:
        return None
    box = roomiest_box(snapshot)
    return box if box is not None and BOX_CAPACITY - counts[box] >= 2 else None


def _keys(mon):
    """Every identity form the plans record: (trade key, signature of teams and older settings, training pair)."""
    record = {'trainer_id': mon.trainer_id, 'dvs': mon.dvs, 'dex': mon.species}
    return identity(record), signature(record), (mon.trainer_id, tuple(mon.dvs))


def _pair(value):
    try:
        trainer, dvs = value
        return trainer, tuple(dvs)
    except (TypeError, ValueError):
        return None


# Collection keys holding the copy a rung withdrew from the PC for its own work, so no other PC work puts it
# back. Its species is under the key plus SPECIES.
NPC_TRADE_CLAIM, STONE_SHOW_CLAIM, BREED_CLAIM = CLAIMS = ('npc_trade_withdraw', 'stone_show_withdraw', 'breed_withdraw')
SPECIES = '_species'
# The collection key of {trade index: [[trainer, DVs], species, clock], or None once the hold ran out}, the copy caught
# for each returned NPC trade still open (pcvalue.TRADE_HOLD).
TRADE_HOLDS = 'npc_trade_holds'
# The present for a linked game, whose 'copy' is held the same way (presents.py).
PRESENT = 'present'


def claim(collection, key, mon):
    collection[key], collection[key + SPECIES] = [mon.trainer_id, list(mon.dvs)], mon.species


def unclaim(collection, key):
    collection.pop(key, None)
    collection.pop(key + SPECIES, None)


def partner(pair, species=None):
    """A copy a plan relies on, as (trainer, DVs, evolution family). Trainer ID and DVs alone are not unique,
    and the family stays the same through an evolution. None as the family holds any copy."""
    pair = _pair(pair)
    return pair and (*pair, None if species is None else family(species))


def holds(partners, mon):
    """Whether ``mon`` is one of ``partners`` (plan_partners)."""
    trainer, dvs = mon.trainer_id, tuple(mon.dvs)
    return ((trainer, dvs, None) in partners or (trainer, dvs, family(mon.species)) in partners
            or any(key in partners for key in _keys(mon)[:2]))


def _claims(collection):
    parents = [_pair(pair) for pair in (collection.get('breeding') or {}).get('parents', ())]
    found = [(key, partner(collection.get(key), collection.get(key + SPECIES))) for key in CLAIMS]
    return [(key, copy) for key, copy in found if copy and (key != BREED_CLAIM or copy[:2] in parents)]


def claims(collection):
    """The copies rungs withdrew (CLAIMS), as partners. A Day Care partner's claim holds only while the breeding
    project still names it a parent."""
    return [copy for _, copy in _claims(collection)]


def claimed(collection, mon):
    return holds(claims(collection), mon)


def plan_partners(collection, queued=()):
    """Identities a running plan relies on, a mix of partner tuples and the string keys of assembled teams.
    ``queued`` are the family keys the request queue asks for (requests.families)."""
    held = [*(collection.get(TRADE_HOLDS) or {}).values(), (collection.get(PRESENT) or {}).get('copy')]
    keys = {*claims(collection), *queued, *(partner(*hold[:2]) for hold in held if hold)}
    breeding = collection.get('breeding') or {}
    keys.update(map(partner, breeding.get('parents', ()), breeding.get('species') or (None, None)))
    for project in (collection.get('training'), (collection.get('tower') or {}).get('previous_training'),
                    (collection.get('request_aside') or {}).get('training')):
        if project:
            keys.add(partner(project.get('identity'), project.get('species')))
    keys.discard(None)
    tower = collection.get('tower') or {}
    keys.update(key for key in [*collection.get('activity_team', ()), *tower.get('team', ()), *tower.get('original', ())]
                if isinstance(key, str))
    return keys


def gift(mon):
    """Whether Crystal's caught data marks the Pokémon as a gift or an event (pret engine/pokemon/caught_data.asm).

    Gold and Silver keep no caught data, so their gifts and events cannot be told apart from catches.
    """
    return (getattr(mon, 'caught', 0) & 0x7F) in (GIFT_LANDMARK, EVENT_LANDMARK)


# Move ids of Cut, Fly, Surf, Strength, Whirlpool and Waterfall, the HMs the policy teaches.
TAUGHT_HMS = frozenset({15, 19, 57, 70, 250, 127})


def taught_machines(data):
    """{Pokédex number: move ids of the TMs and HMs the bot teaches that it can learn}."""
    from .champion_shop import limited_tms
    try:
        taught = set(limited_tms(data).values()) | TAUGHT_HMS
    except (AttributeError, KeyError):
        taught = set(TAUGHT_HMS)
    return {dex: taught.intersection(row.get('machines') or ()) for dex, row in getattr(data, 'species', {}).items()}


def families(data):
    """The game's final forms per Pokédex number, for rarity.py, kept on ``data``. Special is the mean of
    Special Attack and Special Defense, which share one DV."""
    cached = getattr(data, '_families', None)
    if cached is None:
        from ..rarity import SELF_KO, Families
        species = {}
        for dex, row in getattr(data, 'species', {}).items():
            stats = row.get('stats') or ()
            if len(stats) == 6:
                hp, attack, defense, speed, special_attack, special_defense = stats
                species[dex] = ((hp, attack, defense, speed, (special_attack + special_defense) / 2),
                                tuple(row.get('types') or ()), [move for _, move in row.get('learnset', [])],
                                [evolution['species'] for evolution in row.get('evolutions', [])])
        moves = {key: (move['power'], move['accuracy'], move['type'])
                 for key, move in getattr(data, 'moves', {}).items() if move.get('effect') not in SELF_KO}
        cached = Families(species, moves, taught_machines(data))
        data._families = cached
    return cached


def evolutions(data):
    cached = getattr(data, '_evolutions', None)
    if cached is None:
        cached = {dex: tuple(evolution['species'] for evolution in row.get('evolutions', []))
                  for dex, row in getattr(data, 'species', {}).items()}
        data._evolutions = cached
    return cached


def hard(data):
    """pcvalue.hard_to_get for the cartridge. An egg brings an earlier stage back, so any wild member of a family
    leads to the rest."""
    cached = getattr(data, '_hard', None)
    if cached is None:
        from ..pcvalue import hard_to_get
        from .dex_sources import SOURCES
        wild = {row['species'] for row in getattr(data, 'encounters', None) or ()}
        wild |= {dex for dex, source in SOURCES if source.kind in ('wild', 'contest')}
        family = {}
        for dex, later in evolutions(data).items():
            for child in later:
                family.setdefault(dex, set()).add(child)
                family.setdefault(child, set()).add(dex)
        cached = data._hard = hard_to_get(wild, family)
    return cached


def hunt_focus(collection):
    """The species an open quality hunt works on. Its best copy is locked until the hunt ends."""
    activity = ((collection or {}).get('postgame') or {}).get('activity') if isinstance(collection, dict) else None
    return frozenset({activity['species']}) if activity and activity.get('kind') == 'quality' else frozenset()


def rarity(data):
    return families(data).rarity


def rated(snapshot, demand=None, stock=(), preferences=None, partners=(), owners=None, rewards=frozenset(),
          requested=None, names=None, focus=frozenset(), favor=None, extra=(), rarity=None, team=frozenset(),
          evolutions=None, last=None, hard=None, let_go=None, player=None):
    """Every Pokémon scored with pcvalue.rate, in party then box order, then the ``extra`` rows.

    ``demand`` maps a species to how many linked adventures miss it. The other arguments are as in entries,
    pcvalue.Inputs and pcvalue.rate.
    """
    from collections import Counter
    from ..pcvalue import Inputs, no_place, rate
    from ..rarity import generic
    rows = entries(snapshot, names or {}, preferences, partners, stock, owners, rewards, requested, player) + list(extra)
    owned = getattr(snapshot, 'owned', None)
    return rate(rows, Inputs(demand=dict(demand or {}), focus=frozenset(focus), wishes=Counter(demand or {}),
                             favor=favor, rarity=rarity or generic, team=frozenset(team),
                             evolutions=evolutions or {}, owned=None if owned is None else frozenset(owned),
                             hard=hard or {}, let_go=let_go or {}, no_place=no_place(snapshot)), last)


def team_keys(party):
    return frozenset((mon.species, tuple(mon.dvs)) for mon in party
                     if not getattr(mon, 'egg', False) and len(getattr(mon, 'dvs', ())) == 5)


def release_rated(policy, snapshot, keep=(), preferences=None, marks=frozenset(), extra=(), last=None):
    """``rated`` with a running policy's own inputs.

    ``keep`` adds stock species, ``preferences`` stands in for the stored ones and ``marks`` adds League reward
    marks, such as a gift's before it is delivered.
    """
    from pokecore.gen2.breeding import breeding_stock
    stock = set(breeding_stock(policy.data, [mon.species for mon in snapshot.party + snapshot.stored if not mon.egg]))
    stock.update(keep)
    owners = policy.release_owners() if hasattr(policy, 'release_owners') else None
    marks = frozenset(policy.league_marks() if hasattr(policy, 'league_marks') else ()) | marks
    requested = releases(policy)
    favor = policy.pc_favor() if hasattr(policy, 'pc_favor') else None
    names = {sid: row.get('name', '?') for sid, row in getattr(policy.data, 'species', {}).items()}
    if preferences is None:
        preferences = policy.trade_preferences() if hasattr(policy, 'trade_preferences') else {}
    return rated(snapshot, policy.demand, stock, preferences,
                 plan_partners(policy.collection, families_asked(policy)), owners, marks, requested, names,
                 focus=hunt_focus(policy.collection), favor=favor, extra=extra, rarity=rarity(policy.data),
                 team=getattr(getattr(policy, 'visit_team', None), 'keys', frozenset()), evolutions=evolutions(policy.data),
                 last=last, hard=hard(policy.data), let_go=policy.collection.get('let_go'),
                 player=policy.player_id() if hasattr(policy, 'player_id') else None)


def may_release(policy, snapshot, box, position):
    """Whether the boxed Pokémon may go. Every Gen II release must ask this before its first press. A Pokémon
    holding an item the save must keep (ledger.kept_item) stays until the item is off."""
    from ..pcvalue import may_go
    from .ledger import kept_item
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    return any(row.entry.slot == (box, position) and may_go(row) and kept_item(policy.data, snapshot, row.entry.record) is None
               for row in rated)


def note_let_go(policy, snapshot, menu):
    """Once ``menu`` is about to confirm a release, keep the bar it leaves (pcvalue.remember) in the save, so a
    rollback takes both back. Every runner of a Gen II release must call it before each press."""
    from ..pcvalue import remember
    from .menus import Release, may_lose
    if not isinstance(menu, Release) or not may_lose(menu, snapshot):
        return
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    row = next((row for row in rated if row.entry.slot == (menu.box, menu.position)), None)
    if row is not None and row.covered:
        policy.collection['let_go'] = remember(policy.collection.get('let_go') or {}, row)


def refill_takes(policy, snapshot, box, position):
    """Whether the release visit under way lets the boxed Pokémon go now. A visit that released copies kept for
    linked adventures would only have them caught again and the boxes refilled."""
    from ..pcvalue import refill_takes as takes
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    row = next((row for row in rated if row.entry.slot == (box, position)), None)
    return row is None or takes(row, headroom(snapshot), rated)


def keeps_another(policy, snapshot, dex, level=5, dvs=None, gift=False):
    """Whether the PC would keep one more copy of ``dex``, the catch rule for an owned species.

    Leave ``dvs`` out when they are not rolled yet, as for a walking return. The copy is rated as the next
    release rates the PC, so nothing is caught to be released again. With ``dvs`` this also tells the goal
    watch to expect the catch.
    """
    found = catch_worth(policy, snapshot, dex, level, dvs, gift)
    if dvs and (watch := getattr(policy, 'goal_watch', None)) is not None:
        watch.expect(dex, dvs, found)
    return found.keep


def catch_worth(policy, snapshot, dex, level=5, dvs=None, gift=False, boxed=0, rated=None):
    """The pcvalue.worth of one more copy, with ``boxed`` party Pokémon counted as boxed already. ``rated`` is
    this snapshot's rating, when the caller holds it."""
    from .. import pcvalue
    owned = getattr(snapshot, 'owned', None)
    boxes = hasattr(snapshot, 'box_counts')
    return pcvalue.worth(_with_new(policy, snapshot, dex, level, dvs, gift, rated), missing=owned is not None and dex not in owned,
                         headroom=headroom(snapshot) - boxed if boxes else None,
                         active_box=getattr(snapshot, 'active_box', None), room=room(policy, snapshot) if boxes else None,
                         story=bool(dvs) and not getattr(snapshot, 'hall_of_fame_count', 0))


# A hunt whose battle keeps a smaller share of the copies it meets is not opened. A guess, not measured.
REFUSED_BELOW = 0.01


def keeps_share(policy, snapshot, dex, share=REFUSED_BELOW):
    """Whether the battle's catch rule (keeps_another) keeps at least ``share`` of the wild ``dex`` a hunt may
    meet.

    The rule keeps a copy at least as rare as one bar the PC sets, a shiny aside. So the commonest copy among
    the rarest ``share`` (rarity.roll_within) answers for all of them."""
    return hunt_keeps(policy, snapshot)(dex, share)


def hunt_keeps(policy, snapshot):
    """A test ``keeps(dex, share=None)``: whether the battle keeps the worst wild copy a hunt may meet, or with
    ``share``, what keeps_share says.

    The PC is rated as it stands once the hunt's own trip has boxed what peer_store boxes, the trainee
    included. Rated before that, training and the hunt would take turns."""
    from ..pcvalue import WORST_WILD

    @cache
    def pc():
        boxed, inputs = _hunt_pc(policy, snapshot)
        return boxed, inputs[0], facts(policy).answer('hunt copy kept', inputs, dict)

    def keeps(dex, share=None):
        boxed, rated, kept = pc()
        if (dex, share) not in kept:
            dvs = WORST_WILD if share is None else families(policy.data).roll_within(dex, share)
            kept[dex, share] = catch_worth(policy, snapshot, dex, dvs=dvs, boxed=boxed, rated=rated).keep
        return kept[dex, share]
    return keeps


def pc_digest(policy, snapshot):
    """A short digest of the PC inputs keeps_share reads. A refused hunt's stand-down keeps it and lifts once it
    changes (collection.lift_refusals). It may differ after a worker restart, which only asks the rule again."""
    _, inputs = _hunt_pc(policy, snapshot)
    return facts(policy).answer('pc digest', inputs, lambda: blake2b(repr(inputs).encode(), digest_size=8).hexdigest())


def _hunt_pc(policy, snapshot):
    """(count of party Pokémon a hunt's trip boxes, the inputs its catch tests are kept on, the rating first)."""
    from .collection import peer_store_slots
    boxes = hasattr(snapshot, 'box_counts')
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    boxed = (len(peer_store_slots(policy, snapshot, trainee=False))
             if boxes and len(getattr(snapshot, 'party', ())) > 1 else 0)
    return boxed, (rated, headroom(snapshot) - boxed if boxes else None, room(policy, snapshot) if boxes else None,
                   getattr(snapshot, 'active_box', None), getattr(snapshot, 'owned', None),
                   bool(getattr(snapshot, 'hall_of_fame_count', 0)))


def hatch_worth(policy, snapshot):
    """A test ``keeps(dex, dvs=None)`` of whether the PC would keep what an egg hatches into.

    Every training step asks it for each boxed egg and rating_key is slow to build, so make one test per scan
    and not one per egg."""
    from .. import pcvalue
    owned = getattr(snapshot, 'owned', None)
    if owned is None:
        return lambda dex, dvs=None: True
    answers = facts(policy).answer('hatch worth', policy.rating_key(snapshot), dict) if hasattr(policy, 'rating_key') else {}

    def keeps(dex, dvs=None):
        egg = (dex, tuple(dvs or ()))
        if egg not in answers:
            answers[egg] = pcvalue.worth(_with_new(policy, snapshot, dex, 5, dvs), missing=dex not in owned).keep
        return answers[egg]
    return keeps


def keeps_hatch(policy, snapshot, dex, dvs=None):
    return hatch_worth(policy, snapshot)(dex, dvs)


def reserve_allows(policy, snapshot, dex, dvs=None):
    """Whether a catch with its own rule, such as a missing entry or a shiny, may take a slot from the reserve. A present
    may where its hunt may. ``dvs`` may be a function, called only once the reserve is reached."""
    from .. import pcvalue
    from .presents import closed, hunted
    if not last_place(policy, snapshot) or dex == hunted(policy) and not closed(policy, snapshot, dex):
        return True
    dvs = dvs() if callable(dvs) else dvs
    return pcvalue.reserve_allows(_with_new(policy, snapshot, dex, dvs=dvs), room(policy, snapshot),
                                  missing=dex not in snapshot.owned, own_rule=True)


def _with_new(policy, snapshot, dex, level=5, dvs=None, gift=False, rated=None):
    """The PC rated as the next release rates it, with one more copy of ``dex`` last.

    The copy must carry the origin release_rated will read once it is held, or the battle refuses copies the PC
    would keep. Only Crystal's caught data marks a gift, so in Gold and Silver every copy counts as a catch."""
    from ..pcvalue import incoming
    names = getattr(policy.data, 'species', {})
    phantom = incoming(dex, names.get(dex, {}).get('name', '?'), level, dvs=dvs,
                       gift=gift and getattr(policy.data, 'game', '') == 'crystal')
    if rated is not None:
        return rated.adding((phantom,))
    return (policy.pc_rated(snapshot, extra=(phantom,)) if hasattr(policy, 'pc_rated')
            else release_rated(policy, snapshot, extra=(phantom,)))


def pending(policy, snapshot):
    """Whether an owner's release request should start a PC visit. This also drops requests that do not name
    exactly one held Pokémon, or that name one in the request queue."""
    from ..pcvalue import requested
    asked = policy.release_requests() if hasattr(policy, 'release_requests') else {}
    if not asked:
        return False
    held = set(named_requests([*snapshot.party, *snapshot.stored], releases(policy)).values())
    if hasattr(policy, 'prune_release_requests') and not set(asked) <= held:
        if not policy.prune_release_requests(held):
            return False
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    return bool(requested(rated))


def spares(snapshot, demand=None, keep=(), preferences=None, partners=(), owners=None, rewards=frozenset(),
           requested=None):
    """Boxed Pokémon that may be released, lowest value first. ``keep`` is the ``stock`` of entries."""
    from ..pcvalue import queue
    return [row.entry.record for row in queue(rated(snapshot, demand, keep, preferences, partners, owners,
                                                    rewards, requested))]


def entries(snapshot, names, preferences=None, partners=(), stock=(), owners=None, rewards=frozenset(),
            requested=None, player=None):
    """The party and PC as pcvalue rows.

    ``names`` maps a species to its name. ``preferences`` are the stored trade preferences, ``partners`` the
    identities a plan relies on (plan_partners), ``stock`` the breeding stock species, ``owners`` the trainer
    IDs of the player and linked adventures, ``rewards`` the League reward marks, ``requested`` maps a trade
    key to an owner's release request and ``player`` is the player's own trainer ID.
    """
    from ..pcvalue import Entry, group, held_origin
    from ..rewards import mark
    preferences, requested = preferences or {}, requested or {}
    locked = {key for key, value in preferences.items() if value.get('state') in ('locked', 'withdrawn')}
    offered = {key for key, value in preferences.items() if value.get('state') == 'offered'}
    friends = {key: value['place'] for key, value in preferences.items() if value.get('state') == 'friend'}
    rows = []
    mons = [*snapshot.party, *snapshot.stored]
    named = named_requests(mons, requested)
    for index, mon in enumerate(mons):
        keys = set(_keys(mon))
        origin = held_origin(mon.species, reward=mark(mon.trainer_id, mon.dvs) in rewards, gift=gift(mon),
                             stranger=owners is not None and mon.trainer_id not in owners)
        rows.append(Entry(
            None if mon.box is None else (mon.box, mon.position), group(mon.species, mon.dvs), names.get(mon.species, '?'),
            mon.level, mon.experience, tuple(mon.dvs), tuple(mon.stat_exp), bool(mon.egg), origin,
            bool(locked & keys), holds(partners, mon), bool(offered & keys) or mon.species in stock,
            requested[named[index]] if index in named else '', mon,
            bool(offered & keys) and mon.species not in stock, max((friends.get(key, 0) for key in keys), default=0),
            player is not None and mon.trainer_id != player and mon.trainer_id in owners))
    return rows


def _reader(mons):
    """(family keys of ``mons``, a reader of one by index), the arguments preferences.answering takes."""
    from .views import mon_view
    return [_keys(mon)[0] for mon in mons], lambda index: mon_view(mons[index], egg_view=True)


def named_requests(mons, requested):
    """{index in ``mons``: the key of the owner's release request that names it}."""
    from ..trade.preferences import picked
    return picked(requested, *_reader(mons)) if requested else {}


def request_slots(snapshot, key):
    """The (box, position) of each held Pokémon a release request's key names, None for a party copy."""
    from ..trade.preferences import answering
    mons = [*snapshot.party, *snapshot.stored]
    return [None if mons[index].box is None else (mons[index].box, mons[index].position)
            for index in answering(key, *_reader(mons))]
