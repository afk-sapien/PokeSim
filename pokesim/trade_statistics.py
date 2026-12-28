"""Durable per-species counts for verified completed exchanges."""
import hashlib
import json
import time

from pokecore.gen1 import (PARTY_STRUCT, W_IN_GAME_TRADE_GIVE_MON_SPECIES, W_IN_GAME_TRADE_TEXT_INDEX,
                           W_PARTY_COUNT, W_PARTY_MONS, WRAM_END, WRAM_START)

from .activity_ledger import increment
from .state import kv, ledgers
from .strategy_data import SPECIES

KEY = 'trade-statistics-v1'


def record(db, identity, sent, received, generation=1):
    """Must run in the transaction that publishes the trade.

    Species are internal indexes in generation 1 and Pokédex numbers in generation 2.
    """
    if type(sent) is not int or type(received) is not int:
        return False
    if generation == 2:
        if not (1 <= sent <= 251 and 1 <= received <= 251):
            return False
        outgoing, incoming = sent, received
    else:
        if sent not in SPECIES or received not in SPECIES:
            return False
        outgoing, incoming = SPECIES[sent]['dex'], SPECIES[received]['dex']
    if ledgers.add_trade_receipt(db, identity, outgoing, incoming):
        increment(db, 'traded_out', outgoing)
        increment(db, 'traded_in', incoming)
    return True


def record_gen2(db, identity, sent, received):
    return record(db, identity, sent, received, generation=2)


def _outgoing(raw):
    """(generation, species) of a released outgoing struct, or None."""
    if not isinstance(raw, str):
        return None
    try:
        struct = bytes.fromhex(raw)
    except ValueError:
        return None
    if len(struct) in (33, 44):
        return 1, struct[0]
    # A 48-byte Gen II party struct opens with its Pokédex number.
    return (2, struct[0]) if len(struct) == 48 else None


def _managed(db, identity, raw, received, sent_list=None, received_list=None):
    outgoing = _outgoing(raw)
    if not isinstance(identity, str) or outgoing is None:
        return False
    counted = record(db, 'managed:' + identity, outgoing[1], received, generation=outgoing[0])
    # A Gen II cable session can exchange several Pokémon. Each later pair has its own receipt.
    if counted and outgoing[0] == 2 and isinstance(sent_list, list) and isinstance(received_list, list):
        for index in range(1, min(len(sent_list), len(received_list))):
            row = received_list[index]
            record(db, f'managed:{identity}:{index}', sent_list[index],
                   row.get('species') if isinstance(row, dict) else None, generation=2)
    return counted


def managed(db, receipt):
    if receipt.get('decision') != 'COMMIT' or receipt.get('phase') != 'released':
        return
    outgoing = receipt.get('outgoing')
    staged = receipt.get('staged')
    evidence = staged.get('evidence') if isinstance(staged, dict) else None
    evidence = evidence if isinstance(evidence, dict) else {}
    # The incoming struct describes the offered Pokémon before trade evolution.
    _managed(db, receipt.get('id'), outgoing.get('struct') if isinstance(outgoing, dict) else None,
             evidence.get('received_species'), evidence.get('sent_species'), evidence.get('received'))


def _array(value):
    try:
        return json.loads(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _history(db):
    """Record every released managed trade not yet counted. Returns how many could not be."""
    missing = 0
    # Old rows can hold large policy snapshots, so never load whole rows here.
    for identity, raw, received, sent_list, received_list in ledgers.released_trades(db):
        if not _managed(db, identity, raw, received, _array(sent_list), _array(received_list)):
            missing += 1
    return missing + ledgers.legacy_trades(db)


def initialize(db):
    if kv.exists(db, KEY):
        return
    kv.add(db, KEY, {'npc_since': None, 'missing_history': _history(db)})


def backfill_gen2(db):
    value = kv.get(db, KEY)
    value['missing_history'] = _history(db)
    kv.update(db, KEY, value)


def npc(store, memory):
    # TradeText THANKS is written only after the replacement and evolution finish.
    count = memory[W_PARTY_COUNT]
    if memory[W_IN_GAME_TRADE_TEXT_INDEX] != 3 or not 1 <= count <= 6:
        return
    sent = memory[W_IN_GAME_TRADE_GIVE_MON_SPECIES]
    received = memory[W_PARTY_MONS + (count - 1) * PARTY_STRUCT]
    identity = 'npc:' + hashlib.sha256(bytes(memory[WRAM_START:WRAM_END])).hexdigest()
    with store.transaction() as db:
        record(db, identity, sent, received)


def tracking(db):
    value = kv.get(db, KEY)
    if value['npc_since'] is None:
        value['npc_since'] = time.time()
        kv.update(db, KEY, value)
