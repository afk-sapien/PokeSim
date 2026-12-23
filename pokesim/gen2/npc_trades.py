"""In-game NPC trades for Gold, Silver and Crystal.

Core owns the trade table (pret data/events/npc_trades.asm) and the rule for which Pokémon a
person accepts. Each trade's index is also its bit in wTradeFlags, and engine/events/npc_trade.asm
sets that bit before the trade animation, so a set bit means the trade has happened on this cartridge.
"""
from dataclasses import dataclass, replace

from .facts import facts
from .ledger import fits
from .menus import ChangeBox, Storage, Take, choose, tracked
from .release import NPC_TRADE_CLAIM as CLAIM, SPECIES, claim, holds, partner, unclaim
from pokecore.gen2.ram import Memory
from pokecore.gen2.state import npc_trade_qualifies as qualifies
from pokecore.gen2.tables import NPC_TRADES as TRADES, NpcTrade, npc_trades as trades  # noqa: F401  (re-exported)
from pokecore.timecapsule import is_mail
from ..runtime.ledger import pokemon_key
from ..trade.preferences import AUTO, KEEP, protected
from .field_keep import fetched, field_keep


def flags(memory, data):
    return Memory(memory, data).byte('wTradeFlags')


def kept(policy):
    """The identity keys no NPC trade hands over: the ones the owner set to Never trade and the ones a
    running plan relies on (release.plan_partners), except the copy the trade itself withdrew."""
    from .release import plan_partners
    preferences = policy.trade_preferences() if hasattr(policy, 'trade_preferences') else {}
    keys = {key for key, value in preferences.items() if (value or {}).get('state') in (KEEP, 'withdrawn')}
    return frozenset(keys | plan_partners({**getattr(policy, 'collection', {}), CLAIM: None}))


def guarded(mon, keys):
    """Whether the managed trade rule (trade.preferences.protected) keeps ``mon`` from every automatic
    trade: its key is in ``keys`` (kept), or it is shiny or has perfect DVs."""
    return bool(protected(KEEP if holds(keys, mon) else AUTO, mon.dvs))


def candidate(data, snapshot, trade, keys=frozenset()):
    """The copy to hand over: a party member or box copy that no plan depends on and the managed trade rule
    lets go (guarded). A party member that alone knows a field move stays, and one the policy would fetch a
    water HM partner for once it left goes only when no other copy can (field_keep). A held item comes off
    first (arrive), so a copy whose item the bag has no room for stays, and one with mail, which is no bag item."""
    party, owned = snapshot.party, fetched(snapshot)
    choices = []
    for mon in party + snapshot.stored:
        item = mon.held_item
        if not qualifies(mon, trade) or guarded(mon, keys) or item and (is_mail(item) or not fits(data, snapshot, item)):
            continue
        refetched, sole = field_keep(data, party, mon, owned) if mon.box is None else (False, 0)
        if sole:
            continue
        choices.append((refetched, bool(item), mon.box is not None, mon.level, mon.box or 0, mon.position or 0, mon))
    return min(choices, key=lambda row: row[:6])[-1] if choices else None


def worth_trading(policy, snapshot, trade):
    """Whether the trade brings a species that is not owned yet, or another copy that was returned or that a plan
    asks for and no spare copy covers, while a copy stays for every plan that needs the one handed over."""
    from .collection import held_counts
    if trade.give not in snapshot.owned:
        return True
    asked = policy.demand.get(trade.give, 0)
    # A walking return reopens a trade because its Pokémon has no other source.
    if (trade.give not in getattr(policy, 'returned', ())
            and not (asked and held_counts(policy, snapshot)[trade.give] <= asked)):
        return False
    # Only copies the trade rule lets go can be sent, so a kept one covers no request. The count is kept in the
    # facts until the party, the boxes or the kept keys change.
    keys = kept(policy)
    held = facts(policy).answer(('trade holdings', trade.index), (snapshot.party, snapshot.stored, keys),
                                lambda: sum(qualifies(mon, trade) and not guarded(mon, keys)
                                            for mon in snapshot.party + snapshot.stored))
    return held > policy.demand.get(trade.request, 0)


def wild(data, species):
    return any(row['species'] == species for row in data.encounters)


def requests(policy, snapshot, memory):
    """Requested species worth catching because the trade would register a new species or a returned one.

    A held copy the trade rule keeps (guarded) does not count, so a shiny or locked one asks for another.
    Runs every step, so the open trades and their held copies are kept in the facts until the wild table,
    the trade flags, the dex, a held copy or the returned species change. A read of the trade settings
    parses every one, so they are read only while an open trade's species is held. Callers only read it.
    """
    if memory is None or 'wTradeFlags' not in policy.data.symbols:
        return frozenset()
    value = flags(memory, policy.data)
    returned = frozenset(getattr(policy, 'returned', ()))
    inputs = (policy.data.encounters, value, snapshot.owned, snapshot.party, snapshot.stored, returned)
    wanted, held = facts(policy).answer('trade requests', inputs, lambda: _requests(policy, snapshot, value, returned))
    if not held:
        return wanted
    keys = kept(policy)
    return wanted | {species for species, copies in held if all(guarded(mon, keys) for mon in copies)}


def _requests(policy, snapshot, value, returned=frozenset()):
    """The open trades' wild requests with no copy to give, and the others with the copies they have."""
    wanted, held = set(), []
    for trade in trades(policy.data.game):
        if (value >> trade.index & 1 or trade.give in snapshot.owned and trade.give not in returned
                or not wild(policy.data, trade.request)):
            continue
        copies = tuple(mon for mon in snapshot.party + snapshot.stored
                       if qualifies(mon, trade) and not guarded(mon, frozenset()))
        if copies:
            held.append((trade.request, copies))
        else:
            wanted.add(trade.request)
    return frozenset(wanted), tuple(held)


def completed(memory, data, history):
    """Trades whose flag is newly set, appending each index to the persisted history list."""
    if 'wTradeFlags' not in data.symbols:
        return []
    value = flags(memory, data)
    rows = [trade for trade in trades(data.game) if value >> trade.index & 1 and trade.index not in history]
    history.extend(trade.index for trade in rows)
    return rows


def record(policy, snapshot, memory):
    """Note trades the cartridge has completed in the persisted collection state."""
    value = flags(memory, policy.data)
    log = policy.collection.setdefault('npc_trades', [])
    known = {row['index'] for row in log}
    new = [{'index': trade.index, 'npc': trade.npc, 'request': trade.request, 'give': trade.give,
            'decision': policy.decisions}
           for trade in trades(policy.data.game) if value >> trade.index & 1 and trade.index not in known]
    if new:
        policy.collection['npc_trades'] = log + new
    return value


def journey(policy, snapshot, mem, Goal):
    from pokecore.gen2.breeding import free_slots
    if 'wTradeFlags' not in policy.data.symbols or getattr(mem, 'memory', None) is None:
        return None
    value = record(policy, snapshot, mem.memory)
    data = policy.data
    for trade in trades(data.game):
        if value >> trade.index & 1 or not worth_trading(policy, snapshot, trade):
            continue
        # Read here, for a trade worth making, since a read of the trade settings parses every one.
        keys = kept(policy)
        mon = facts(policy).answer(('trade candidate', trade.index),
                                   (snapshot.party, snapshot.stored, keys, fetched(snapshot),
                                    getattr(snapshot, 'pockets', None)),
                                   lambda: candidate(data, snapshot, trade, keys))
        if mon is None:
            continue
        if mon.box is not None and len(snapshot.party) == 6 and free_slots(snapshot) < 1:
            # With the party and every box full the PC cannot swap the partner out, so the errand would
            # press B at the PC forever. The trade waits until there is room.
            continue
        request, give = data.species[trade.request]['name'], data.species[trade.give]['name']
        if policy.collection.get('npc_trade') != trade.index:
            unclaim(policy.collection, CLAIM)
        policy.collection['npc_trade'] = trade.index
        trip = policy.person(snapshot, 'collection_npc_trade', f'Trade {request} to {trade.npc} for {give}',
                             trade.map_name, trade.script)
        if mon.box is None:
            return trip
        # The PC step is a setup of the walk to the trader, so it is priced as that trip (policy/state.py Goal.trip).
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
    mon = candidate(policy.data, snapshot, trade, kept(policy))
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
        # A trainee or the holder of its item would be fetched straight back, so a member no plan needs goes first.
        slot = next(iter(hatch_spares(policy, snapshot)), None) or min(range(1, 6), key=lambda i: (
            put_away_rank(policy, snapshot, party, party[i], owned), party[i].egg,
            party[i].held_item == policy.data.items['EXP_SHARE'], party[i].level))
        if snapshot.box_counts[snapshot.active_box] >= 20:
            box = next((i for i, count in enumerate(snapshot.box_counts) if count < 20), None)
            if box is None:
                return 'b'
            policy.menu = ChangeBox(box)
        else:
            policy.menu = Storage('DEPOSIT', slot, len(snapshot.party))
        return 'a'
    policy.menu = ChangeBox(mon.box) if mon.box != snapshot.active_box else Storage('WITHDRAW', mon.position, len(snapshot.party))
    return 'a'


def partner_waits(policy, snapshot):
    """Whether the partner of a trade under way is still in the PC, so the next free party slot is its own. A
    trade the watchdog set aside is not asked again for a while, and holds no slot meanwhile."""
    from .standdown import rung_key, standing_down
    copy = partner(policy.collection.get(CLAIM), policy.collection.get(CLAIM + SPECIES))
    return (copy is not None and any(holds({copy}, mon) for mon in snapshot.stored)
            and not standing_down(policy, rung_key('npc_trades')))


def kept_back(policy, snapshot, task):
    """Whether the copy a running ``Trade`` hands over is now kept (guarded). The owner can lock it, or a plan
    can claim it, while the person still talks."""
    mon = tracked(task, snapshot)
    return mon is not None and guarded(mon, kept(policy))


@dataclass
class Trade:
    """Answer the trader YES, pick the requested partner and let the exchange finish.

    The task ends when the cartridge sets the trade's wTradeFlags bit, which happens before the
    animation, or when the chosen partner leaves its slot. Conversation handling finishes the
    remaining text.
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
        """Back out of the conversation with B, which answers NO and closes the party list."""
        self.exit_steps = self.exit_steps or 1

    def step(self, snapshot, mem):
        self.steps += 1
        if mem.byte('wTradeFlags') >> self.index & 1 or tracked(self, snapshot) is None:
            return None
        if self.exit_steps or self.steps > 300:
            # B until the talk is closed. Left at the question, the talk would go on and answer YES.
            self.exit_steps += 1
            return 'b' if self.exit_steps < 8 or snapshot.script_running and self.exit_steps <= 40 else None
        # The trade party menu shows each gender where other menus show HP, so it has no slash.
        if 'CANCEL' in snapshot.text and ('/' in snapshot.text or 'Choose a' in snapshot.text):
            cursor = mem.byte('wMenuCursorY') - 1
            return 'a' if cursor == self.slot else 'down' if cursor < self.slot else 'up'
        return choose(snapshot.tiles, 'YES', exact=True) or 'a'
