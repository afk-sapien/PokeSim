"""In-game NPC trades for Gold, Silver and Crystal.

Each trade's index is also its bit in wTradeFlags, which the cartridge sets before the trade animation
(engine/events/npc_trade.asm).
"""
from dataclasses import dataclass, replace

from .facts import facts
from .ledger import fits
from .menus import ChangeBox, Storage, Take, choose, pick_party, tracked
from .release import NPC_TRADE_CLAIM as CLAIM, SPECIES, TRADE_HOLDS, claim, free_box, holds, partner, unclaim
from pokecore.gen2.ram import Memory
from pokecore.gen2.state import npc_trade_qualifies as qualifies
from pokecore.gen2.tables import NPC_TRADES as TRADES, NpcTrade, npc_trades as trades  # noqa: F401  (re-exported)
from pokecore.timecapsule import is_mail
from ..investment import RARE_TAIL, VETERAN_LEVEL
from ..pcvalue import TRADE_HOLD, spares, trade_hold
from ..runtime.ledger import pokemon_key
from ..trade.preferences import AUTO, FRIEND, KEEP, protected
from .field_keep import fetched, field_keep


def flags(memory, data):
    return Memory(memory, data).byte('wTradeFlags')


def kept(policy):
    """The identity keys no NPC trade hands over: the owner's Never trade ones, recent arrivals from linked
    adventures and the ones a running plan relies on, except the copies the trades themselves hold or withdrew."""
    from .release import plan_partners
    from .requests import families
    preferences = policy.trade_preferences() if hasattr(policy, 'trade_preferences') else {}
    keys = {key for key, value in preferences.items() if (value or {}).get('state') in (KEEP, 'withdrawn', FRIEND)}
    return frozenset(keys | plan_partners({**getattr(policy, 'collection', {}), CLAIM: None, TRADE_HOLDS: None}, families(policy)))


def prized(data, snapshot, species):
    """The identity keys of the copies of ``species`` that no trade takes, since they are very rare or the trained one, by
    the bounds of investment.automatic_trade_protected. A returned trade takes only a spare instead (allowed)."""
    from .release import _keys, families
    copies = [mon for mon in (*snapshot.party, *snapshot.stored) if mon.species == species and not mon.egg]
    best = max(copies, key=lambda mon: mon.level, default=None)
    return {_keys(mon)[0] for mon in copies if mon is best and mon.level >= VETERAN_LEVEL
            or (families(data).rarity(species, mon.dvs) or 1) <= RARE_TAIL} - {None}


def guarded(mon, keys):
    """Whether ``mon`` is kept from every automatic trade. Shiny and perfect DVs guard it too."""
    return bool(protected(KEEP if holds(keys, mon) else AUTO, mon.dvs))


def candidate(data, snapshot, trade, keys=frozenset(), among=None):
    """The copy to hand over, the first that can go of ``among`` when given, or None. A held item comes off first, so
    a copy whose item the bag has no room for stays, and so does one with mail, which is no bag item."""
    party, owned, ranked = snapshot.party, fetched(snapshot), among is not None
    choices = []
    for place, mon in enumerate(among if ranked else party + snapshot.stored):
        item = mon.held_item
        if not qualifies(mon, trade) or guarded(mon, keys) or item and (is_mail(item) or not fits(data, snapshot, item)):
            continue
        refetched, sole = field_keep(data, party, mon, owned) if mon.box is None else (False, 0)
        if sole:
            continue
        choices.append((place * ranked, refetched, bool(item), mon.box is not None, mon.level, mon.box or 0,
                        mon.position or 0, mon))
    return min(choices, key=lambda row: row[:7], default=(None,))[-1]


def allowed(policy, snapshot, trade, hunting=False):
    """The copies a returned trade for a species already owned may take, the first to take first: those a release would
    let go (pcvalue.spares), or the one held for it or claimed at the PC. None when any copy will do. With ``hunting`` a
    spare the boxes have room to keep counts too, since another catch would only join it."""
    from .collection import held_counts
    from .release import headroom
    if trade.give not in snapshot.owned or trade.give not in getattr(policy, 'returned', ()):
        return None
    if held_counts(policy, snapshot)[trade.request] < 2:
        return ()
    hold = (policy.collection.get(TRADE_HOLDS) or {}).get(str(trade.index))
    copy = partner(*hold[:2]) if hold else partner(policy.collection.get(CLAIM), policy.collection.get(CLAIM + SPECIES))
    taken = tuple(mon for mon in snapshot.party + snapshot.stored
                  if copy and mon.species == trade.request and holds({copy}, mon))
    room = 0 if hunting else headroom(snapshot), snapshot.active_box
    rated = None if taken else policy.pc_rated(snapshot)
    return taken or facts(policy).answer(('trade spares', trade.index, hunting), (rated, room),
                                         lambda: tuple(spares(rated, trade.request, *room)))


def hunt_partners(policy, snapshot, value):
    """The species the returned trades hunt, as no held copy is a spare. The spare a catch leaves is held for its trade
    (release.TRADE_HOLDS), which hunts no other until it is done. A catch that leaves none sets the hunt aside for a
    while."""
    from .collection import encounter_species, held_counts
    from .standdown import hunt_key, standing_down
    before, policy.partners = getattr(policy, 'partners', {}), {}
    saved, holds = getattr(policy, 'collection', {}).get(TRADE_HOLDS) or {}, {}
    for trade in trades(policy.data.game):
        among = None if value >> trade.index & 1 else allowed(policy, snapshot, trade, hunting=True)
        if among is None or trade.request not in encounter_species(policy):
            continue
        index, key, held = str(trade.index), hunt_key(trade.request), held_counts(policy, snapshot)[trade.request]
        if index in saved:
            holds[index] = running(policy, saved[index])
        elif held > before.get(trade.request, held) and (hold := opened(policy, snapshot, trade)):
            holds[index] = hold
        elif among == () and not standing_down(policy, key):
            policy.partners[trade.request] = held
    if holds or saved:
        policy.collection[TRADE_HOLDS] = holds
    return frozenset(policy.partners)


def opened(policy, snapshot, trade):
    """The hold on the spare a catch for ``trade`` left, or None after setting its hunt aside."""
    from .standdown import hunt_key, stand_down
    spare = trade_hold(policy.pc_rated(snapshot), trade.request, snapshot.active_box)
    if spare is None:
        stand_down(policy, hunt_key(trade.request))
        return None
    return [[spare.trainer_id, list(spare.dvs)], spare.species, policy.clock]


def running(policy, hold):
    """``hold`` (release.TRADE_HOLDS), or None once it ran out."""
    return hold if hold and policy.clock - hold[2] < TRADE_HOLD else None


def worth_trading(policy, snapshot, trade):
    """Whether the trade brings a species or copy the run wants, and leaves every requested copy it hands over
    covered."""
    from .collection import held_counts
    if trade.give not in snapshot.owned:
        return True
    asked = policy.demand.get(trade.give, 0)
    # A walking return reopens a trade because its Pokémon has no other source.
    if (trade.give not in getattr(policy, 'returned', ())
            and not (asked and held_counts(policy, snapshot)[trade.give] <= asked)):
        return False
    # Only copies the trade rule lets go can be sent, so a kept one covers no request.
    keys = kept(policy)
    held = facts(policy).answer(('trade holdings', trade.index), (snapshot.party, snapshot.stored, keys),
                                lambda: sum(qualifies(mon, trade) and not guarded(mon, keys)
                                            for mon in snapshot.party + snapshot.stored))
    return held > policy.demand.get(trade.request, 0)


def wild(data, species):
    return any(row['species'] == species for row in data.encounters)


def requests(policy, snapshot, memory):
    """Requested species worth catching because the trade would register a new species or a returned one.

    A guarded copy does not count, so a shiny or locked one asks for another. This runs every step, and a
    read of the trade settings parses every one, so they are read only while an open trade's species is held.
    """
    from .collection import held_counts
    from .presents import hunt as hunt_present
    if memory is None or 'wTradeFlags' not in policy.data.symbols:
        return frozenset()
    value = flags(memory, policy.data)
    inputs = (policy.data.encounters, value, snapshot.owned, snapshot.party, snapshot.stored)
    wanted, held = facts(policy).answer('trade requests', inputs, lambda: _requests(policy, snapshot, value))
    if partners := hunt_partners(policy, snapshot, value):
        wanted |= partners
    if present := hunt_present(policy, snapshot):
        wanted |= present
        policy.partners.update((species, held_counts(policy, snapshot)[species]) for species in present)
    if not held:
        return wanted
    keys = kept(policy)
    kept_only = {species for species, copies in held
                 if all(guarded(mon, keys | prized(policy.data, snapshot, species)) for mon in copies)}
    # As partners, the hunt and its battle take another copy though the species is held.
    policy.partners.update((species, held_counts(policy, snapshot)[species]) for species in kept_only)
    return wanted | kept_only


def _requests(policy, snapshot, value):
    """(wild requests with no copy that fits, ((species, copies), ...) for the others)."""
    wanted, held = set(), []
    for trade in trades(policy.data.game):
        if value >> trade.index & 1 or trade.give in snapshot.owned or not wild(policy.data, trade.request):
            continue
        copies = tuple(mon for mon in snapshot.party + snapshot.stored if qualifies(mon, trade))
        if copies:
            held.append((trade.request, copies))
        else:
            wanted.add(trade.request)
    return frozenset(wanted), tuple(held)


def completed(memory, data, history):
    """Trades whose flag is newly set. Each index is appended to ``history``, which is saved."""
    if 'wTradeFlags' not in data.symbols:
        return []
    value = flags(memory, data)
    rows = [trade for trade in trades(data.game) if value >> trade.index & 1 and trade.index not in history]
    history.extend(trade.index for trade in rows)
    return rows


def record(policy, snapshot, memory):
    value = flags(memory, policy.data)
    log = policy.collection.setdefault('npc_trades', [])
    known = {row['index'] for row in log}
    new = [{'index': trade.index, 'npc': trade.npc, 'request': trade.request, 'give': trade.give,
            'decision': policy.decisions}
           for trade in trades(policy.data.game) if value >> trade.index & 1 and trade.index not in known]
    if new:
        policy.collection['npc_trades'] = log + new
    return value


def chosen(policy, snapshot, trade):
    """The ``candidate`` of ``trade``, kept until what it reads changes."""
    keys, among = kept(policy), allowed(policy, snapshot, trade)
    if among is None:
        keys |= prized(policy.data, snapshot, trade.request)
    return facts(policy).answer(('trade candidate', trade.index),
                                (snapshot.party, snapshot.stored, keys, fetched(snapshot),
                                 getattr(snapshot, 'pockets', None), among),
                                lambda: candidate(policy.data, snapshot, trade, keys, among))


def journey(policy, snapshot, mem, Goal):
    from pokecore.gen2.breeding import free_slots
    if 'wTradeFlags' not in policy.data.symbols or getattr(mem, 'memory', None) is None:
        return None
    value = record(policy, snapshot, mem.memory)
    data = policy.data
    for trade in trades(data.game):
        if value >> trade.index & 1 or not worth_trading(policy, snapshot, trade):
            continue
        mon = chosen(policy, snapshot, trade)
        if mon is None:
            continue
        if mon.box is not None and len(snapshot.party) == 6 and free_slots(snapshot) < 1:
            # The PC cannot swap the partner out, so the errand would press B at the PC forever.
            continue
        request, give = data.species[trade.request]['name'], data.species[trade.give]['name']
        if policy.collection.get('npc_trade') != trade.index:
            unclaim(policy.collection, CLAIM)
        policy.collection['npc_trade'] = trade.index
        trip = policy.person(snapshot, 'collection_npc_trade', f'Trade {request} to {trade.npc} for {give}',
                             trade.map_name, trade.script)
        if mon.box is None:
            return trip
        # The PC step is priced as the trip it sets up (policy/state.py Goal.trip).
        return replace(policy.storage_goal(snapshot), key='collection_npc_trade_pc',
                       label=f'Bring {request} from storage for {trade.npc}’s trade', trip=trip)
    policy.collection.pop('npc_trade', None)
    unclaim(policy.collection, CLAIM)
    return None


def arrive(policy, snapshot):
    key = policy.goal.key
    if key not in {'collection_npc_trade', 'collection_npc_trade_pc'}:
        return None
    index = policy.collection.get('npc_trade')
    trade = next((row for row in trades(policy.data.game) if row.index == index), None)
    if trade is None:
        return 'b'
    mon = chosen(policy, snapshot, trade)
    if mon is None:
        return 'b'
    if key == 'collection_npc_trade':
        if mon.box is not None:
            return 'b'
        slot = next(i for i, row in enumerate(snapshot.party) if row is mon)
        policy.menu = Take(slot, pokemon_key(mon)) if mon.held_item else Trade(slot, trade.index)
        return 'wait' if mon.held_item else 'a'
    if mon.box is None:
        return 'b'
    # Claimed before a slot is freed for it, so a hatching trip leaves that slot alone (partner_waits).
    claim(policy.collection, CLAIM, mon)
    if len(snapshot.party) == 6:
        from .breeding import hatch_spares, put_away_rank
        party, owned = snapshot.party, fetched(snapshot)
        # A trainee or the holder of its item would be fetched straight back.
        slot = next(iter(hatch_spares(policy, snapshot)), None) or min(range(1, 6), key=lambda i: (
            put_away_rank(policy, snapshot, party, party[i], owned), party[i].egg,
            party[i].held_item == policy.data.items['EXP_SHARE'], party[i].level))
        if snapshot.box_counts[snapshot.active_box] >= 20:
            box = free_box(snapshot)
            if box is None:
                return 'b'
            policy.menu = ChangeBox(box)
        else:
            policy.menu = Storage('DEPOSIT', slot, len(snapshot.party))
        return 'a'
    policy.menu = ChangeBox(mon.box) if mon.box != snapshot.active_box else Storage('WITHDRAW', mon.position, len(snapshot.party))
    return 'a'


def partner_waits(policy, snapshot):
    """Whether the partner of a trade under way is still in the PC, so the next free party slot is its own."""
    from .standdown import rung_key, standing_down
    copy = partner(policy.collection.get(CLAIM), policy.collection.get(CLAIM + SPECIES))
    return (copy is not None and any(holds({copy}, mon) for mon in snapshot.stored)
            and not standing_down(policy, rung_key('npc_trades')))


def kept_back(policy, snapshot, task):
    """Whether the copy a running ``Trade`` hands over is now guarded. The owner can lock it, or a plan can
    claim it, while the person still talks."""
    mon = tracked(task, snapshot)
    return mon is not None and guarded(mon, kept(policy))


@dataclass
class Trade:
    """Answer the trader YES, pick the requested partner and let the exchange finish.

    The task ends before the trade animation. Conversation handling finishes the remaining text.
    """
    slot: int
    index: int
    steps: int = 0
    exit_steps: int = 0
    member: str | None = None

    def giving_up(self, snapshot):
        """Whether the partner can still be handed over by this task's next press."""
        return not self.exit_steps and tracked(self, snapshot) is not None

    def back_out(self):
        """Back out with B, which answers NO and closes the party list."""
        self.exit_steps = self.exit_steps or 1

    def step(self, snapshot, mem):
        self.steps += 1
        if mem.byte('wTradeFlags') >> self.index & 1 or tracked(self, snapshot) is None:
            return None
        if self.exit_steps or self.steps > 300:
            # Left at the question, the talk would go on and answer YES.
            self.exit_steps += 1
            return 'b' if self.exit_steps < 8 or snapshot.script_running else None
        # The trade party menu shows each gender where other menus show HP, so it has no slash.
        if 'CANCEL' in snapshot.text and ('/' in snapshot.text or 'Choose a' in snapshot.text):
            return pick_party(mem, self.slot)
        return choose(snapshot.tiles, 'YES', exact=True) or 'a'
