"""Free PC storage by letting the lowest-value Pokémon go, with the rules in pcvalue.py.

Catch goals, one-time encounters and field-move errands all need a free box slot. Once every box
is full the only way to make room is to release a Pokémon. This module turns a Gen II snapshot into
pcvalue rows: Unown count by letter, Crystal's caught data marks gifts and events, breeding stock is
capped stock and League rewards are found by their mark.

A release visit takes a held item off first when a party slot and a bag entry are free
(ledger.box_units). Otherwise a spare holding an item no plan wants goes with it, and the item's price
counts in what the release costs, as it does for a release straight from the box. A spare holding an
item a plan wants, the Exp. Share included, goes with it only when a full party cannot take it off and
the bag or another Pokémon keeps a copy, so the last copy never leaves.
"""
from functools import cache
from hashlib import blake2b

from pokecore.identity import family

from ..trade.preferences import identity, signature
from .facts import facts

BOX_CAPACITY = 20
# The Exp. Share item number in all three games (pret constants/item_constants.asm). Mr. Pokémon gives the
# only one, so it comes off its holder before a release (ledger.py).
EXP_SHARE = 0x39
# Crystal's caught landmark for a gift and for an event Pokémon (pokecore gen2/ram.py caught_details).
GIFT_LANDMARK, EVENT_LANDMARK = 0x7E, 0x7F


def headroom(snapshot):
    """Free slots across every box."""
    return sum(BOX_CAPACITY - count for count in snapshot.box_counts)


def room(snapshot):
    """Free slots a catch may fill, across the party and every box (pcvalue.reserve_allows)."""
    return headroom(snapshot) + max(6 - len(getattr(snapshot, 'party', ())), 0)


def roomiest_box(snapshot):
    """The box other than the active one with the most free slots, the first of a tie, or None when
    every other box is full."""
    active = getattr(snapshot, 'active_box', None)
    free = [(BOX_CAPACITY - count, -box) for box, count in enumerate(snapshot.box_counts)
            if box != active and count < BOX_CAPACITY]
    return -max(free)[1] if free else None


def switch_box(snapshot):
    """The box to switch to before the active box runs out, or None.

    With six in the party a catch goes to the active box only, whatever room the other boxes have, so a
    shiny met once that box is full is run from (can_catch). Once the active box is down to its last slot
    the run switches to the roomiest other box, and only to one with two free slots or more, so the next
    catch does not send it straight back to a PC.
    """
    counts, active = getattr(snapshot, 'box_counts', None), getattr(snapshot, 'active_box', None)
    if not counts or active is None or len(getattr(snapshot, 'party', ())) < 6:
        return None
    if active < len(counts) and BOX_CAPACITY - counts[active] > 1:
        return None
    box = roomiest_box(snapshot)
    return box if box is not None and BOX_CAPACITY - counts[box] >= 2 else None


def _keys(mon):
    """Every identity form the plans record: the trade key, the trainer and DV signature that teams
    and older trade settings use, and the training pair."""
    record = {'trainer_id': mon.trainer_id, 'dvs': mon.dvs, 'dex': mon.species}
    return identity(record), signature(record), (mon.trainer_id, tuple(mon.dvs))


def _pair(value):
    try:
        trainer, dvs = value
        return trainer, tuple(dvs)
    except (TypeError, ValueError):
        return None


# Collection keys holding the copy a rung withdrew from the PC for its own work (training.identity), until
# that work ends or the rung gives up, with its species under the key plus SPECIES (claim). plan_partners
# lists it, so hatch_spares leaves it, and every other PC deposit takes it last (breeding.carried).
NPC_TRADE_CLAIM, STONE_SHOW_CLAIM, BREED_CLAIM = CLAIMS = ('npc_trade_withdraw', 'stone_show_withdraw', 'breed_withdraw')
SPECIES = '_species'


def claim(collection, key, mon):
    """Record ``mon`` as the copy the rung behind ``key`` (CLAIMS) withdrew for its own work."""
    collection[key], collection[key + SPECIES] = [mon.trainer_id, list(mon.dvs)], mon.species


def unclaim(collection, key):
    collection.pop(key, None)
    collection.pop(key + SPECIES, None)


def partner(pair, species=None):
    """A copy a plan relies on, as (trainer, DVs, evolution family). Trainer ID and DVs alone are not unique
    (breeding.member), so the family tells a lookalike of another species apart, and holds the copy through
    an evolution as training.find does. A plan that recorded no species keeps None, which holds any copy."""
    pair = _pair(pair)
    return pair and (*pair, None if species is None else family(species))


def holds(partners, mon):
    """Whether ``mon`` is one of ``partners`` (plan_partners): by a string key, or by trainer, DVs and family."""
    trainer, dvs = mon.trainer_id, tuple(mon.dvs)
    return ((trainer, dvs, None) in partners or (trainer, dvs, family(mon.species)) in partners
            or any(key in partners for key in _keys(mon)[:2]))


def _claims(collection):
    parents = [_pair(pair) for pair in (collection.get('breeding') or {}).get('parents', ())]
    found = [(key, partner(collection.get(key), collection.get(key + SPECIES))) for key in CLAIMS]
    return [(key, copy) for key, copy in found if copy and (key != BREED_CLAIM or copy[:2] in parents)]


def claims(collection):
    """The copies rungs withdrew for their own work (CLAIMS), as partners. A Day Care partner's claim holds
    while the breeding project still names it a parent, so an ended project or an older save claims nothing."""
    return [copy for _, copy in _claims(collection)]


def claimed(collection, mon):
    """Whether ``mon`` is a copy a rung withdrew for its own work (CLAIMS)."""
    return holds(claims(collection), mon)


def plan_partners(collection, trainees=True):
    """Identities a running plan relies on: breeding parents, trainees unless ``trainees`` is False, copies a
    rung withdrew for its own work (CLAIMS) and assembled teams. Each copy is a partner, with the species where
    the plan recorded it."""
    keys = set(claims(collection))
    breeding = collection.get('breeding') or {}
    keys.update(map(partner, breeding.get('parents', ()), breeding.get('species') or (None, None)))
    for project in (collection.get('training'), (collection.get('tower') or {}).get('previous_training')):
        if project and trainees:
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


# HM01 Cut, HM02 Fly, HM03 Surf, HM04 Strength, HM06 Whirlpool and HM07 Waterfall, the HMs the
# policy teaches for the field (policy.py).
TAUGHT_HMS = frozenset({15, 19, 57, 70, 250, 127})


def taught_machines(data):
    """The move ids of the TMs and HMs the bot teaches, per Pokédex number that can learn them.

    The bot teaches only the one-time TMs the Goldenrod Champion clerks sell (champion_shop.limited_tms),
    bought or found, and TAUGHT_HMS. Iron Tail, which it teaches a Normal lead, is one of those TMs."""
    from .champion_shop import limited_tms
    try:
        taught = set(limited_tms(data).values()) | TAUGHT_HMS
    except (AttributeError, KeyError):
        taught = set(TAUGHT_HMS)
    return {dex: taught.intersection(row.get('machines') or ()) for dex, row in getattr(data, 'species', {}).items()}


def families(data):
    """The game's final forms per Pokédex number, for rarity.py, kept on ``data``. Special is the mean of
    Special Attack and Special Defense, which share one DV, so a family scores as it does in Gen I."""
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
    """Each Pokédex number's next stages, for pcvalue.Inputs.evolutions, kept on ``data``."""
    cached = getattr(data, '_evolutions', None)
    if cached is None:
        cached = {dex: tuple(evolution['species'] for evolution in row.get('evolutions', []))
                  for dex, row in getattr(data, 'species', {}).items()}
        data._evolutions = cached
    return cached


def hunt_focus(collection):
    """The species an open quality hunt works on, for pcvalue.Inputs.focus. A DV hunt's best copy
    is locked until the hunt ends."""
    activity = ((collection or {}).get('postgame') or {}).get('activity') if isinstance(collection, dict) else None
    return frozenset({activity['species']}) if activity and activity.get('kind') == 'quality' else frozenset()


def rarity(data):
    """A copy's rarity from its Pokédex number and DVs, the shape pcvalue.Inputs takes. A species
    without stats rates by the DV total."""
    return families(data).rarity


def rated(snapshot, demand=None, stock=(), preferences=None, partners=(), owners=None, rewards=frozenset(),
          requested=None, names=None, focus=frozenset(), favor=None, extra=(), rarity=None, team=frozenset(),
          evolutions=None):
    """Every Pokémon scored with pcvalue.rate, in party then box order. ``demand`` maps a species to the
    linked adventures missing it, which keeps that many copies and counts as trade demand. ``favor`` is
    the Favor shiny or Favor DVs setting, ``extra`` rows are rated after the PC and ``rarity``,
    ``team``, ``focus`` and ``evolutions`` are as in pcvalue.Inputs, rarity by the DV total when not
    given. The snapshot's Pokédex is Inputs.owned, so a family keeps copies for its missing stages."""
    from collections import Counter
    from ..pcvalue import Inputs, rate
    from ..rarity import generic
    rows = entries(snapshot, names or {}, preferences, partners, stock, owners, rewards, requested) + list(extra)
    owned = getattr(snapshot, 'owned', None)
    return rate(rows, Inputs(demand=dict(demand or {}), focus=frozenset(focus), wishes=Counter(demand or {}),
                             favor=favor, rarity=rarity or generic, team=frozenset(team),
                             evolutions=evolutions or {}, owned=None if owned is None else frozenset(owned)))


def team_keys(party):
    """The (dex, DVs) of each party member with known DVs, for pcvalue.Inputs.team."""
    return frozenset((mon.species, tuple(mon.dvs)) for mon in party
                     if not getattr(mon, 'egg', False) and len(getattr(mon, 'dvs', ())) == 5)


def release_rated(policy, snapshot, keep=(), preferences=None, marks=frozenset(), extra=()):
    """``rated`` with a running policy's own inputs: plan demand and partners, breeding stock, trade
    preferences, linked adventures, League reward marks and the owner's release requests.

    ``keep`` adds stock species, ``preferences`` stands in for the stored ones and ``marks`` adds
    League reward marks, such as a gift's before it is delivered. ``extra`` rows are rated with the PC.
    """
    from pokecore.gen2.breeding import breeding_stock
    stock = set(breeding_stock(policy.data, [mon.species for mon in snapshot.party + snapshot.stored if not mon.egg]))
    stock.update(keep)
    owners = policy.release_owners() if hasattr(policy, 'release_owners') else None
    marks = frozenset(policy.league_marks() if hasattr(policy, 'league_marks') else ()) | marks
    requested = policy.release_requests() if hasattr(policy, 'release_requests') else {}
    favor = policy.pc_favor() if hasattr(policy, 'pc_favor') else None
    names = {sid: row.get('name', '?') for sid, row in getattr(policy.data, 'species', {}).items()}
    if preferences is None:
        preferences = policy.trade_preferences() if hasattr(policy, 'trade_preferences') else {}
    return rated(snapshot, policy.demand, stock, preferences,
                 plan_partners(policy.collection), owners, marks, requested, names, focus=hunt_focus(policy.collection),
                 favor=favor, extra=extra, rarity=rarity(policy.data),
                 team=getattr(getattr(policy, 'visit_team', None), 'keys', frozenset()), evolutions=evolutions(policy.data))


def may_release(policy, snapshot, box, position):
    """Whether the one release rule (pcvalue.may_go) lets the boxed Pokémon at ``box``, ``position`` go.
    Every Gen II release asks it before its first press, however its spare was chosen. A Pokémon holding an
    item the save must keep (ledger.kept_item) stays until the item is off."""
    from ..pcvalue import may_go
    from .ledger import kept_item
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    return any(row.entry.slot == (box, position) and may_go(row) and kept_item(policy.data, snapshot, row.entry.record) is None
               for row in rated)


def level_stages(data, species):
    """Every species a held ``species`` may still evolve into with no item or trade, or itself when none is left."""
    later = [stage for row in data.species[species].get('evolutions', ()) if row['method'] in ('level', 'stat', 'happiness')
             for stage in {row['species'], *level_stages(data, row['species'])}]
    return list(dict.fromkeys(later)) or [species]


def worth_levels(policy, snapshot, mon):
    """Whether the PC would keep the held ``mon`` after the levels a training project gives it
    (pcvalue.worth_levels). Its roles in the running plans count, but not the trainee's own."""
    from ..pcvalue import worth_levels as worth
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    entry = next((row.entry for row in rated if row.entry.record is mon), None)
    return entry is None or worth(rated, entry, level_stages(policy.data, mon.species),
                                  holds(plan_partners(policy.collection, trainees=False), mon))


def refill_takes(policy, snapshot, box, position):
    """Whether the release visit under way lets the boxed Pokémon at ``box``, ``position`` go now
    (pcvalue.refill_takes). With every spare gone, a Crystal visit released six copies kept for linked
    adventures to reach the refill mark, and its Pokédex hunt caught them again with the room it freed.
    The caught copies filled the boxes back to the reserve, so the next visit did the same."""
    from ..pcvalue import refill_takes as takes
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    row = next((row for row in rated if row.entry.slot == (box, position)), None)
    return row is None or takes(row, headroom(snapshot))


def keeps_another(policy, snapshot, dex, level=5, dvs=None, gift=False):
    """Whether the PC would keep one more copy of ``dex`` (pcvalue.worth), with ``dvs`` when known.

    A walking return or a repeat gift is skipped when its Pokémon would be the next spare, as
    Sudowoodo, Eevee and Tyrogue were, received and released again every return. Its DVs are rolled
    in the encounter, so it is rated with none and only beats copies through a plan's demand or by
    being the first. With ``dvs`` it is kept by the same rule as a Gen I catch (collection.improves).
    The copy is rated with the origin it will carry (_with_new): ``gift`` for a gift, otherwise a
    catch. It is rated as the next release rates the PC, and not kept when the PC visit it brings would release it or a
    rarer copy for it (pcvalue.pushes_out). This is the Gen II catch rule for an owned species, the
    one every catch of an owned species asks with the wild DVs. A copy kept for an improve reason is
    noted on the policy's goal watch, so its catch writes an ``improve`` row. Before the Hall of Fame
    a catch only its family would keep is not taken.
    """
    found = catch_worth(policy, snapshot, dex, level, dvs, gift)
    if dvs and (watch := getattr(policy, 'goal_watch', None)) is not None:
        watch.expect(dex, dvs, found)
    return found.keep


def catch_worth(policy, snapshot, dex, level=5, dvs=None, gift=False, boxed=0):
    """keeps_another's pcvalue.worth, whose reason says why a refused copy is left, with ``boxed`` party
    Pokémon counted as boxed already. Boxing one from the party takes a box slot and frees a party slot,
    so the room a catch may fill stays as it was."""
    from .. import pcvalue
    owned = getattr(snapshot, 'owned', None)
    boxes = hasattr(snapshot, 'box_counts')
    # A catch before the Champion is not taken for its family alone (pcvalue.worth's story).
    return pcvalue.worth(_with_new(policy, snapshot, dex, level, dvs, gift), missing=owned is not None and dex not in owned,
                         headroom=headroom(snapshot) - boxed if boxes else None,
                         active_box=getattr(snapshot, 'active_box', None), room=room(snapshot) if boxes else None,
                         story=bool(dvs) and not getattr(snapshot, 'hall_of_fame_count', 0))


def keeps_worst_copy(policy, snapshot, dex):
    """Whether the battle's catch rule (keeps_another) keeps the worst wild ``dex`` a hunt may meet
    (pcvalue.WORST_WILD). A hunt for a copy a linked adventure lacks is wanted only while it does
    (collection.hunt_wanted), so its battles keep every copy they meet. The Pokédex hunt asks hunt_wanted
    at each decision, so a running hunt ends at the first decision the test says no. Gen I's
    Collection.keeps_worst_copy is the same test. A room test the hunt asked before let it open with
    six in the party and one free box slot, where the battle keeps only an upgrade.

    The PC is rated once the hunt's own trip has boxed what peer_store boxes, its trainee included,
    since a picked hunt drops the training. Counted before, a Gold run withdrew a Kakuna to train, which
    freed the slot the hunt needed, so the hunt was picked, boxed the Kakuna and lost the slot again.
    Training and the hunt took turns every minute for nearly three hours.

    The answers are kept in the facts, by species, while the rating, the slots, the open box, the
    Pokédex and the Hall of Fame mark hold (hunt_keeps). pc_rated hands back the same rated list until
    rating_key changes, and nothing writes its rows."""
    return hunt_keeps(policy, snapshot)(dex)


# Not measured: a set floor until a hunt's price weighs the chance its catch is kept. A hunt whose
# battle keeps fewer of the copies it meets is not opened (collection.hunt_refused).
REFUSED_BELOW = 0.01


def keeps_share(policy, snapshot, dex, share=REFUSED_BELOW):
    """Whether the battle's catch rule (keeps_another) keeps at least ``share`` of the wild ``dex`` a hunt
    may meet. A Crystal hunt for a plan's prerequisite went back each decision to a battle that refused
    every copy it met, since a catch would push out a rarer copy. With a PC like that one the battle keeps
    0.2% of the rolls.

    The catch rule keeps a copy, a shiny aside, when it is at least as rare as one bar the PC sets. Counted
    over all 65,536 rolls in five PC states, no other copy was kept. So one copy answers for the share:
    the commonest among the rarest ``share`` (rarity.roll_within), rated as keeps_worst_copy rates the
    worst, and its answers are kept in the facts on the same inputs."""
    return hunt_keeps(policy, snapshot)(dex, share)


def hunt_keeps(policy, snapshot):
    """keeps_worst_copy as a test of the species, and keeps_share with a ``share``, for every ask of one
    hunt scan (collection.hunt_wanted). The PC inputs are worked out at the first ask only. A deep Crystal
    scan asked about 66 species, and each built rating_key again for the same snapshot."""
    from ..pcvalue import WORST_WILD

    @cache
    def pc():
        boxed, inputs = _hunt_pc(policy, snapshot)
        return boxed, facts(policy).answer('hunt copy kept', inputs, dict)

    def keeps(dex, share=None):
        boxed, kept = pc()
        if (dex, share) not in kept:
            dvs = WORST_WILD if share is None else families(policy.data).roll_within(dex, share)
            kept[dex, share] = catch_worth(policy, snapshot, dex, dvs=dvs, boxed=boxed).keep
        return kept[dex, share]
    return keeps


def pc_digest(policy, snapshot):
    """A short digest of the PC inputs keeps_share reads (_hunt_pc), worked out once per change of them.
    A refused hunt's stand-down keeps it, so the stand-down lifts once they change
    (collection.lift_refusals). A digest that differs after a worker restart only asks the rule again."""
    _, inputs = _hunt_pc(policy, snapshot)
    return facts(policy).answer('pc digest', inputs, lambda: blake2b(repr(inputs).encode(), digest_size=8).hexdigest())


def _hunt_pc(policy, snapshot):
    """The party Pokémon a hunt's trip boxes (keeps_worst_copy), and the rating, slots, open box, Pokédex
    and Hall of Fame mark the hunt's catch tests are kept on."""
    from .collection import peer_store_slots
    boxes = hasattr(snapshot, 'box_counts')
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    boxed = (len(peer_store_slots(policy, snapshot, trainee=False))
             if boxes and len(getattr(snapshot, 'party', ())) > 1 else 0)
    return boxed, (rated, headroom(snapshot) - boxed if boxes else None, room(snapshot) if boxes else None,
                   getattr(snapshot, 'active_box', None), getattr(snapshot, 'owned', None),
                   bool(getattr(snapshot, 'hall_of_fame_count', 0)))


def hatch_worth(policy, snapshot):
    """A test, called with an egg's species and DVs, of whether the PC would keep what the egg hatches
    into (pcvalue.worth): a missing Pokédex entry, a copy its family or a plan needs, a shiny or a rarer
    copy, rated with the DVs once the egg is laid. The egg already holds its slot, so a hatch brings no
    PC visit. Gold once boxed dozens of Sneasel eggs, and fetching them one by one held a trainee in the
    PC for days. Every training step asks this for each boxed egg, so the answers are kept until
    rating_key changes, and one test serves every egg of a scan. A Gold save 6,873 hours in boxed 21
    eggs, and building the key once per egg took a sixth of its time."""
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
    """Whether the PC would keep what one egg of ``dex`` hatches into (hatch_worth)."""
    return hatch_worth(policy, snapshot)(dex, dvs)


def reserve_allows(policy, snapshot, dex, dvs=None):
    """Whether a catch with its own rule, as a missing entry, a missing Unown letter, a field-move
    partner, a shiny or an item carrier is, may take a slot from the reserve (pcvalue.reserve_allows).
    ``dvs`` may be a function, called only once the reserve is reached."""
    from .. import pcvalue
    if not hasattr(snapshot, 'box_counts') or room(snapshot) > pcvalue.UPGRADE_RESERVE:
        return True
    dvs = dvs() if callable(dvs) else dvs
    return pcvalue.reserve_allows(_with_new(policy, snapshot, dex, dvs=dvs), room(snapshot), missing=True)


def _with_new(policy, snapshot, dex, level=5, dvs=None, gift=False):
    """The PC rated as the next release rates it, with one more copy of ``dex`` last.

    The copy carries the group and origin release_rated will read once it is held (pcvalue.incoming). Crystal's caught data marks
    a gift, while a catch and a hatched egg carry their map. Gold and Silver keep no caught data, so
    every copy there is a catch. Rated as a gift, a wild Crystal copy scored 80 points over the held
    ones, ranked first and had to be twice as rare as the best, so the battle ran from copies the PC
    keeps once caught."""
    from ..pcvalue import incoming
    names = getattr(policy.data, 'species', {})
    phantom = incoming(dex, names.get(dex, {}).get('name', '?'), level, dvs=dvs,
                       gift=gift and getattr(policy.data, 'game', '') == 'crystal')
    return (policy.pc_rated(snapshot, extra=(phantom,)) if hasattr(policy, 'pc_rated')
            else release_rated(policy, snapshot, extra=(phantom,)))


def pending(policy, snapshot):
    """Whether an owner's release request waits for the next PC visit. A Keep, party, egg or unconfirmed
    last copy request waits without starting one, and a request that names no one held Pokémon, because
    it has gone or its key fits several copies, is dropped."""
    from ..pcvalue import requested
    asked = policy.release_requests() if hasattr(policy, 'release_requests') else {}
    if not asked:
        return False
    held = set(named_requests([*snapshot.party, *snapshot.stored], asked).values())
    if hasattr(policy, 'prune_release_requests') and not set(asked) <= held:
        if not policy.prune_release_requests(held):
            return False
    rated = policy.pc_rated(snapshot) if hasattr(policy, 'pc_rated') else release_rated(policy, snapshot)
    return bool(requested(rated))


def spares(snapshot, demand=None, keep=(), preferences=None, partners=(), owners=None, rewards=frozenset(),
           requested=None):
    """Boxed Pokémon that may be released, lowest value first (pcvalue.queue).

    ``demand`` maps species to the copies a plan needs, and species in ``keep`` (breeding stock, a
    wished species) are capped stock. ``preferences`` are the stored trade preferences, ``partners``
    the identities a plan relies on (see plan_partners), ``owners`` the player and linked adventures,
    ``rewards`` the League reward marks and ``requested`` an owner's release requests by trade key.
    """
    from ..pcvalue import queue
    return [row.entry.record for row in queue(rated(snapshot, demand, keep, preferences, partners, owners,
                                                    rewards, requested))]


def entries(snapshot, names, preferences=None, partners=(), stock=(), owners=None, rewards=frozenset(),
            requested=None):
    """The party and PC as pcvalue rows.

    ``names`` maps a species to its name. ``preferences`` are the stored trade preferences: Keep locks
    a Pokémon, and an offered one is capped stock. ``partners`` are the identities a plan relies on
    (plan_partners), ``stock`` the breeding stock species, ``owners`` the player and linked adventures,
    ``rewards`` the League reward marks (rewards.marks) and ``requested`` maps a trade key to an owner's
    release request, which goes to the one Pokémon it names (named_requests).
    """
    from ..pcvalue import Entry, group, held_origin
    from ..rewards import mark
    preferences, requested = preferences or {}, requested or {}
    locked = {key for key, value in preferences.items() if value.get('state') in ('locked', 'withdrawn')}
    offered = {key for key, value in preferences.items() if value.get('state') == 'offered'}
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
            bool(offered & keys) and mon.species not in stock))
    return rows


def _reader(mons):
    """The family keys of ``mons`` and a reader of one as the PC page lists it (preferences.answering)."""
    from .views import mon_view
    return [_keys(mon)[0] for mon in mons], lambda index: mon_view(mons[index], egg_view=True)


def named_requests(mons, requested):
    """{index in ``mons``, the party then the PC: the key of the owner's release request that names it}
    (preferences.picked)."""
    from ..trade.preferences import picked
    return picked(requested, *_reader(mons)) if requested else {}


def request_slots(snapshot, key):
    """The (box, position) of each held Pokémon a release request's key names, None for a party copy."""
    from ..trade.preferences import answering
    mons = [*snapshot.party, *snapshot.stored]
    return [None if mons[index].box is None else (mons[index].box, mons[index].position)
            for index in answering(key, *_reader(mons))]


def target(snapshot, demand=None, keep=(), preferences=None, partners=(), allowed=None, owners=None,
           rewards=frozenset(), requested=None):
    """The next spare to release, or None."""
    return next((mon for mon in spares(snapshot, demand, keep, preferences, partners, owners, rewards, requested)
                 if allowed is None or allowed(mon)), None)
