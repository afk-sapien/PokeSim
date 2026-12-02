"""In-game NPC trades for Gold, Silver and Crystal.

Core owns the trade table (pret data/events/npc_trades.asm) and the rule for which Pokémon a
person accepts. Each trade's index is also its bit in wTradeFlags, and engine/events/npc_trade.asm
sets that bit before the trade animation, so a set bit means the trade has happened on this cartridge.
"""
from dataclasses import dataclass, replace

from .facts import facts
from .menus import ChangeBox, Storage, choose, tracked
from .release import NPC_TRADE_CLAIM as CLAIM
from pokecore.gen2.ram import Memory
from pokecore.gen2.state import npc_trade_qualifies as qualifies
from pokecore.gen2.tables import NPC_TRADES as TRADES, NpcTrade, npc_trades as trades  # noqa: F401  (re-exported)
from ..planning.ledger import FIELD_MOVES
from ..trade.preferences import AUTO, KEEP, protected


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
    from .release import _keys
    return bool(protected(KEEP if keys.intersection(_keys(mon)) else AUTO, mon.dvs))


def candidate(snapshot, trade, keys=frozenset()):
    """The copy to hand over: an untouched party member or box copy that no plan depends on and the
    managed trade rule lets go (guarded)."""
    party = snapshot.party
    counts = {move: sum(move in mon.moves for mon in party if not mon.egg) for move in FIELD_MOVES}
    choices = []
    for mon in party + snapshot.stored:
        if not qualifies(mon, trade) or mon.held_item or guarded(mon, keys):
            continue
        if mon.box is None and any(counts[move] == 1 for move in mon.moves if move in FIELD_MOVES):
            continue
        choices.append((mon.box is not None, mon.level, mon.box or 0, mon.position or 0, mon))
    return min(choices, key=lambda row: row[:4])[-1] if choices else None


def worth_trading(policy, snapshot, trade):
    # The count of Pokémon the person accepts is kept in the facts until the party or the boxes change.
    held = facts(policy).answer(('trade holdings', trade.index), (snapshot.party, snapshot.stored),
                                lambda: sum(qualifies(mon, trade) for mon in snapshot.party + snapshot.stored))
    if trade.give not in snapshot.owned or trade.give in getattr(policy, 'returned', ()):
        # A walking return reopened this trade because its Pokémon has no other source.
        return held - policy.demand.get(trade.request, 0) >= 1 if trade.give in snapshot.owned else True
    spare = held - policy.demand.get(trade.request, 0)
    return spare >= 2 or spare >= 1 and trade.request not in policy.collection.get('prerequisites', ())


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
        mon = facts(policy).answer(('trade candidate', trade.index), (snapshot.party, snapshot.stored, keys),
                                   lambda: candidate(snapshot, trade, keys))
        if mon is None:
            continue
        if mon.box is not None and len(snapshot.party) == 6 and free_slots(snapshot) < 1:
            # With the party and every box full the PC cannot swap the partner out, so the errand would
            # press B at the PC forever. The trade waits until there is room.
            continue
        request, give = data.species[trade.request]['name'], data.species[trade.give]['name']
        if policy.collection.get('npc_trade') != trade.index:
            policy.collection.pop(CLAIM, None)
        policy.collection['npc_trade'] = trade.index
        policy.collection['phase'] = 'trading'
        if mon.box is not None:
            goal = policy.storage_goal(snapshot)
            return replace(goal, key='collection_npc_trade_pc', label=f'Bring {request} from storage for {trade.npc}’s trade')
        return policy.person(snapshot, 'collection_npc_trade', f'Trade {request} to {trade.npc} for {give}',
                             trade.map_name, trade.script)
    policy.collection.pop('npc_trade', None)
    policy.collection.pop(CLAIM, None)
    return None


def arrive(policy, snapshot):
    key = policy.goal.key
    if key not in {'collection_npc_trade', 'collection_npc_trade_pc'}:
        return None
    index = policy.collection.get('npc_trade')
    trade = next((row for row in trades(policy.data.game) if row.index == index), None)
    if trade is None:
        return 'b'
    mon = candidate(snapshot, trade, kept(policy))
    if mon is None:
        return 'b'
    if key == 'collection_npc_trade':
        if mon.box is not None:
            return 'b'
        policy.menu = Trade(next(i for i, row in enumerate(snapshot.party) if row is mon), trade.index)
        return 'a'
    if mon.box is None:
        return 'b'
    if len(snapshot.party) == 6:
        from .breeding import carried
        counts = {move: sum(move in row.moves for row in snapshot.party) for move in FIELD_MOVES}
        slot = min(range(1, 6), key=lambda i: (
            carried(policy, snapshot, snapshot.party[i]), sum(counts[move] == 1 for move in snapshot.party[i].moves if move in FIELD_MOVES), snapshot.party[i].egg,
            snapshot.party[i].held_item == policy.data.items['EXP_SHARE'],
            snapshot.party[i].level))
        if snapshot.box_counts[snapshot.active_box] >= 20:
            box = next((i for i, count in enumerate(snapshot.box_counts) if count < 20), None)
            if box is None:
                return 'b'
            policy.menu = ChangeBox(box)
        else:
            policy.menu = Storage('DEPOSIT', slot, len(snapshot.party))
        return 'a'
    from .training import identity
    policy.collection[CLAIM] = identity(mon)
    policy.menu = ChangeBox(mon.box) if mon.box != snapshot.active_box else Storage('WITHDRAW', mon.position, len(snapshot.party))
    return 'a'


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
    member: list | None = None

    def step(self, snapshot, mem):
        self.steps += 1
        if mem.byte('wTradeFlags') >> self.index & 1 or tracked(self, snapshot) is None:
            return None
        if self.exit_steps or self.steps > 300:
            self.exit_steps += 1
            return 'b' if self.exit_steps < 8 else None
        # The trade party menu shows each gender where other menus show HP, so it has no slash.
        if 'CANCEL' in snapshot.text and ('/' in snapshot.text or 'Choose a' in snapshot.text):
            cursor = mem.byte('wMenuCursorY') - 1
            return 'a' if cursor == self.slot else 'down' if cursor < self.slot else 'up'
        return choose(snapshot.tiles, 'YES', exact=True) or 'a'
