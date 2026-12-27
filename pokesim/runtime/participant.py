"""Adventure-owned durable cable preparation, staging and publication."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import io
import json
import logging
from pathlib import Path
import shutil
import threading
import time

from fastapi import HTTPException, Request

from ..checkpoints import CheckpointStore
from pokecore.identity import legacy, same
from ..app.registry import digest, validate_id
from ..trade.preferences import answers, base, find, tagged
from ..state import journal, kv, ledgers
from . import trace

PREFIX = ledgers.INTERACTIONS
KEEP_FINISHED = 20
RECLAIM_BYTES = 32 * 2 ** 20
# A trade hold lasts while the adventure walks to a Pokémon Center, trades and saves.
BUSY = 'Busy finishing a trade — available again in a few minutes'
# The coordinator sends each linked adventure its collection requests at every pass it gets through,
# about every 10 seconds, and waits longest through one trade (PREPARE_SECONDS plus a 960 second
# session, 31 minutes). An hour with no note means it is gone, so the requests it left are withdrawn.
COORDINATOR_SILENCE_SECONDS = 3600
log = logging.getLogger(__name__)


def wall():
    """The host's wall clock, which the coordinator counts its passes on."""
    return time.monotonic()


def start_timer(seconds, function):
    timer = threading.Timer(seconds, function)
    timer.daemon = True
    timer.start()
    return timer


class CoordinatorSilence:
    """Count a coordinator silent for COORDINATOR_SILENCE_SECONDS as an empty note.

    A request stands until the coordinator's next note replaces it. The silence counts on the wall clock
    the coordinator runs on, as adventures play at different speeds, from its last note or else from the
    start of this process, so a request loaded from a save waits a full silence from the reload. A
    request a reload brings back after the withdrawal goes at the next check. The withdrawal is the
    coordinator's own empty note, so a replay sees it arrive. ``heard`` and ``check`` run on the game
    thread in order with the notes, and only the timer waits on its own thread.
    """

    def __init__(self, call, standing, withdraw):
        self.call, self.standing, self.withdraw = call, standing, withdraw
        self.last = wall()
        self.timer = start_timer(COORDINATOR_SILENCE_SECONDS, self.due)

    def heard(self):
        self.last = wall()

    def due(self):
        try:
            self.call(self.check, 45)
        except TimeoutError:
            # The check still waits in the game thread's queue and runs once the thread is free.
            pass
        except RuntimeError:
            # The game is not running, so nothing collects now. Look again after another silence.
            self.timer = start_timer(COORDINATOR_SILENCE_SECONDS, self.due)

    def check(self):
        left = self.last + COORDINATOR_SILENCE_SECONDS - wall()
        if left <= 0 and self.standing():
            log.info('Collection requests withdrawn after %d minutes with no note from the coordinator',
                     COORDINATOR_SILENCE_SECONDS // 60)
            self.withdraw()
        self.timer = start_timer(left if left > 0 else COORDINATOR_SILENCE_SECONDS, self.due)


def _records(store):
    """Every unfinished interaction. A released one is inert to both callers.

    Each record keeps the whole policy snapshot it was staged from, so an adventure
    that has traded for days holds hundreds of megabytes of finished exchanges here.
    Parsing those on every startup is what the released filter avoids.
    """
    with store.reading() as db:
        rows = ledgers.unreleased(db)
    return [json.loads(row) for row in rows]


def _record(store, tid):
    validate_id(tid)
    value = store.get(PREFIX + tid)
    if value is None:
        raise ValueError('This adventure has no record of that interaction')
    return value


def _save(store, record):
    store.set(PREFIX + record['id'], record)
    return record


def _artifact(path, expected):
    path = Path(path)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('Interaction artifact checksum failed')
    return raw


def _promote(store, record):
    if record.get('decision') != 'COMMIT':
        raise ValueError('The interaction has no durable commit receipt')
    stage = record['staged']
    state = _artifact(stage['state_path'], stage['checkpoint_sha256'])
    from pokecore.emulator_state import retag_checkpoint
    metadata = {**retag_checkpoint(record['source_metadata']), 'sha256': stage['checkpoint_sha256'], 'trade_id': record['id']}
    path = store.states / f"auto-v1-link-{record['id']}.state"
    if not path.exists():
        CheckpointStore.atomic_write(path, state)
    elif hashlib.sha256(path.read_bytes()).hexdigest() != stage['checkpoint_sha256']:
        raise ValueError('The committed checkpoint is damaged')
    CheckpointStore.atomic_write(path.with_suffix('.json'), json.dumps(metadata).encode())
    with store.durable() as db:
        if record.get('cartridge_generation') != 2:
            from ..league_partners import merge
        else:
            from ..gen2.league import merge
        merge(db, record.get('incoming_league_record'))
        # The Pokémon that arrived names the linked adventure's trainer, so its copies may be released later.
        from ..trade.partners import add as add_partners
        add_partners(db, [value for value in record.get('incoming_trainers') or () if value is not None])
        # Store.trade_partners reads the row again after this commit.
        store._trade_partners = None
        if record.get('cartridge_generation') == 2:
            # Only the receiving side counts a shiny, once per exchange however often this commit is retried.
            from ..shiny import record as record_shiny
            for index, dex in enumerate(record.get('incoming_shiny') or ()):
                record_shiny(db, 'acquired', f"trade:{record['id']}:{index}", dex, generation=2)
        kv.put(db, 'trade_barrier', record['id'])
        kv.put(db, 'trade_hold', {'id': record['id'], 'source': record['source_name'], 'phase': 'prepared'})
        marker = 'managed_journal:' + record['id']
        if not kv.exists(db, marker):
            location = 'Pokémon Center'
            if record.get('cartridge_generation') != 2:
                from pokecore.centers import CENTERS
                location = CENTERS.get(record.get('source_center_map'), {}).get('name', location)
            title, body, detail = _trade_story(record)
            journal.add(db, time.time(), 'trade', title, body, 1, 4, location,
                        detail=json.dumps(detail) if detail else None)
            from ..progress_events import journal as count_entry
            count_entry(db, 'trade', frame=_frame(store, db))
            kv.add(db, marker, True)
    return path


def _frame(store, db):
    """The receiving adventure's PlayClock frame for its trade row. A restart promotes a commit before
    the emulator and its clock exist, so then the row takes the clock the adventure last saved."""
    from ..progress_events import frame
    at = frame(store)
    if at is None:
        at = (kv.get(db, 'play_clock') or {}).get('frames')
    return at


def _traded_mon(side):
    """Name, species and level from one side of a swap, or None when the record predates this."""
    if not isinstance(side, dict) or not side.get('struct'):
        return None
    from ..ram import SPECIES_NAMES, decode_text
    from ..trade import boxes
    try:
        struct = bytes.fromhex(side['struct'])
        nickname = decode_text(bytes.fromhex(side['nickname'])) if side.get('nickname') else ''
    except ValueError:
        return None
    if len(struct) < boxes.BOX_STRUCT:
        return None
    species = struct[boxes.SPECIES]
    name = SPECIES_NAMES.get(species, f'species {species}')
    trainer = ''
    if side.get('ot_name'):
        try:
            trainer = decode_text(bytes.fromhex(side['ot_name']))
        except ValueError:
            trainer = ''
    return {'species': species, 'name': name.title(), 'nick': nickname or name.title(),
            'level': struct[boxes.LEVEL], 'trainer': trainer}


def arrived(mon, data, describe):
    """The Pokémon ``mon`` arrived as. A trade evolution changes its species after the other side sent it.

    ``describe(species)`` gives the fields a species sets. A Pokémon without a nickname is renamed too.
    """
    evidence = data.get('result', {}).get('evidence', {})
    species = evidence.get('received_species')
    if not mon or not species or species == mon['species']:
        return mon
    mon = {**mon, 'species': species, **describe(species)}
    if evidence.get('default_name_evolved'):
        mon['nick'] = mon['name'].upper()
    return mon


def _trade_story(record):
    """A journal entry that says what crossed the cable, falling back to the old wording."""
    generic = ('Cable Club trade completed',
               'Both cartridges completed their exchange and saved the result.', None)
    sent = record.get('outgoing_display') or _traded_mon(record.get('outgoing'))
    got = record.get('incoming_display') or _traded_mon(record.get('incoming'))
    if not sent or not got:
        return generic
    if record.get('cartridge_generation') == 2:
        SPECIES = {mon['species']: {'dex': mon['species']} for mon in (sent, got)}
    else:
        from ..strategy_data import SPECIES
    # The checkpoint manifest carries no trainer name, so the names come from the Pokemon: the
    # original trainer of the one that arrived is the adventure on the other end of the cable.
    peer = got.get('trainer') or ''
    title = f"Traded {sent['nick']} for {got['nick']}"
    origin = f", first trained by {peer}" if peer else ''
    body = (f"{sent['nick']} the {sent['name']} at level {sent['level']} went down the cable, and "
            f"{got['nick']} the {got['name']} at level {got['level']} came back{origin}.")
    detail = {'kind': 'trade', 'peer': peer,
              'sent': {**sent, 'dex': SPECIES.get(sent['species'], {}).get('dex')},
              'received': {**got, 'dex': SPECIES.get(got['species'], {}).get('dex')}}
    return title, body, detail


COMPACT_PER_START = 100


def _compact_released(store):
    """Discard staged snapshots that finished exchanges kept from older versions.

    Released and aborted exchanges never promote their snapshot again. SQLite rewrites
    the rows itself, so a backlog of finished exchanges never has to be parsed. The batch
    is capped because each row carries a whole policy snapshot.
    """
    with store.transaction() as db:
        ledgers.compact_finished(db, COMPACT_PER_START)


def _prune_finished(store, keep=KEEP_FINISHED):
    """Drop the checkpoint files of all but the newest finished exchanges.

    Startup and every release or abort run this, so an adventure that trades for weeks keeps only
    ``keep`` folders. A released exchange was promoted into the adventure's own saves and an aborted one
    went back to its source save, so nothing reads these files again. A folder whose
    exchange is unfinished, or has no record at all, is left alone.
    """
    root = store.dir / 'interactions'
    if not root.is_dir():
        return 0
    with store.reading() as db:
        finished = ledgers.finished(db)
    folders = sorted((path for path in root.iterdir() if path.is_dir() and path.name in finished),
                     key=lambda path: path.stat().st_mtime)
    removed = 0
    for path in folders[:-keep] if keep > 0 else []:
        try:
            shutil.rmtree(path)
            removed += 1
        except OSError:
            log.exception('Cannot remove the finished exchange folder %s', path)
    if removed:
        log.info('removed %d finished exchange folders', removed)
    return removed


def _reclaim(store, threshold=RECLAIM_BYTES):
    """Give back the pages that stripped snapshots and rewritten policy state left empty.

    SQLite reuses free pages but never returns them, so a database that once held
    hundreds of finished snapshots stays that size. Rebuilding it takes about as long
    as copying the live data, which is a few megabytes, and only happens past the threshold.
    """
    with store.reading() as db:
        free = ledgers.free_bytes(db)
        if free < threshold:
            return 0
        try:
            given_back = ledgers.vacuum(db)
        except Exception:
            log.exception('Cannot reclaim free space in the adventure database')
            return 0
    if not given_back:
        log.info('rebuilt the database, and its %d MB of free space goes back at a later checkpoint, since '
                 'another connection was reading it', free // 2 ** 20)
        return 0
    log.info('reclaimed %d MB of free database space', free // 2 ** 20)
    return free


def keeps(data):
    """What a PC must keep if preparing this trade has to release a spare to make room.

    ``protect`` names this adventure's Pokémon hand-picked for a trade or open offer, and
    ``wished`` the species any adventure wishes for. Malformed entries are dropped.
    """
    protect = [key for key in data.get('protect') or () if isinstance(key, str) and 1 <= len(key) <= 256]
    wished = [dex for dex in data.get('wished') or () if type(dex) is int and 1 <= dex <= 251]
    return {'protect': protect[:256], 'wished': wished[:256]}


def capsule_types_reason(mon):
    """Why the Time Capsule would reject this Red, Blue or Yellow Pokémon, or an empty string.

    Gold, Silver and Crystal compare the two type bytes stored in the incoming record with the
    species' own types. When they differ the game says the Pokémon "appears to be abnormal" and
    cancels the trade, so no amount of retrying gets it through.
    """
    from ..strategy_data import SPECIES
    types, data = tuple(mon.get('types') or ()), SPECIES.get(mon.get('species'))
    if len(types) != 2 or not data or tuple(data['types']) == types:
        return ''
    name = data['name'].title()
    return (f'Its saved record lists different types than a {name} has, so Gold, Silver and Crystal '
            'reject it as abnormal')


def capsule_fields(mon):
    reason = capsule_types_reason(mon)
    return {'time_capsule_compatible': not reason, 'time_capsule_reason': reason}


def manual_rows(payload, generation, last_party_blocked=False):
    """Every party and boxed Pokémon the owner may pick for a manual trade.

    No trade preference or protection rule hides a Pokémon here. A row is only blocked
    when the cable itself cannot carry it, and the reason says why.
    """
    party = payload.get('party') or []
    stored = (payload.get('storage') or {}).get('pokemon') or []
    battlers = [mon for mon in party if not mon.get('egg')]
    rows = []
    for location, mon in [('party', mon) for mon in party] + [('box', mon) for mon in stored]:
        if mon.get('egg'):
            blocked = 'Eggs cannot be traded'
        elif not mon.get('trade_key') or mon.get('trade_ambiguous'):
            from ..trade.preferences import blocked as unidentified
            blocked = unidentified(mon)
        elif location == 'party' and last_party_blocked and len(battlers) <= 1:
            blocked = 'The game refuses to trade away the only Pokémon that can battle'
        else:
            blocked = ''
        rows.append({'trade_key': mon.get('trade_key'), 'species': mon.get('species'), 'dex': mon.get('dex'),
                     'name': mon.get('name'), 'nickname': mon.get('nick'), 'level': mon.get('level'),
                     'location': location, 'box': mon.get('box') if location == 'box' else None,
                     'slot': mon.get('position') if location == 'box' else mon.get('slot'),
                     'egg': bool(mon.get('egg')), 'shiny': bool(mon.get('shiny')),
                     'power': mon.get('power'), 'battle_power': mon.get('battle_power'),
                     'type_names': mon.get('type_names') or [], 'dv_stars': mon.get('dv_stars'),
                     'dv_total': mon.get('dv_total'), 'dv_percent': mon.get('dv_percent'),
                     'perfect_dvs': bool(mon.get('perfect_dvs')),
                     'cartridge_generation': generation, 'blocked': blocked,
                     # Gen I rows only: Gen II rows get their own Time Capsule checks.
                     **(capsule_fields(mon) if generation == 1 else {})})
    return rows


def merge_partners(store, data):
    """Keep the linked adventures' trainer ids the coordinator sent with its collection requests."""
    from ..trade.partners import LIMIT, valid
    partners = data.get('partners', [])
    if not isinstance(partners, list) or len(partners) > LIMIT or not all(valid(value) for value in partners):
        raise ValueError('Invalid trade partners')
    if partners:
        store.add_trade_partners(partners)


def recover_storage(store):
    """Reconcile committed files before the emulator chooses its startup checkpoint.

    Each promotion commits in ``store.durable()``, so it is on the disk before the emulator loads it.
    """
    _compact_released(store)
    _prune_finished(store)
    _reclaim(store)
    for record in _records(store):
        if record.get('decision') == 'COMMIT' and record['phase'] != 'released':
            _promote(store, record)
        elif record.get('decision') == 'ABORT':
            hold = store.get('trade_hold')
            if hold and hold['id'] == record['id']:
                store.set('trade_hold', None)
            preparation = store.get('interaction_preparation')
            if preparation and preparation['id'] == record['id']:
                store.set('interaction_preparation', None)
            record['phase'] = 'aborted'
            _save(store, record)
        elif record['phase'] not in {'aborted', 'released'} and not store.get('trade_hold'):
            store.set('trade_hold', {'id': record['id'], 'source': record.get('source_name'), 'phase': 'recovering'})


class Participant:
    def __init__(self, runtime, bootstrap):
        self.runtime = runtime
        self.store = runtime.store
        self.emu = runtime.emulator
        self.bootstrap = bootstrap
        self.root = self.store.dir / 'interactions'
        self.root.mkdir(exist_ok=True)

    def inventory(self):
        from ..web.pokedex import live_status
        from ..trade.preferences import apply
        from ..broker.inventory import normalise
        from ..broker.routine import offers
        from ..policies.collection import LEAGUE
        status = self.emu.status()
        payload = apply(live_status(status.get('game'), (status.get('strategy') or {}).get('collection')),
                        self.store.trade_preferences())
        from ..league_partners import apply as league_partners
        payload = league_partners(payload, self.store)
        # A trade gives what the PC's own rows let go (trade/worth.py), so the plan, the hunt and the
        # copies kept for the other adventures count. A test double without a PC rates the payload.
        policy, snapshot = getattr(self.emu, 'policy', None), getattr(self.emu, 'snapshot', None)
        collection = getattr(policy, 'collection', None)
        demanded = collection.demand() if hasattr(collection, 'demand') else {}
        demanded = demanded if isinstance(demanded, dict) else {}
        from ..trade.worth import given, shipped
        from ..investment import dex_forms
        rated = policy.pc_rated(snapshot) if snapshot is not None and hasattr(policy, 'pc_rated') else None
        gives = given(rated) if isinstance(rated, (list, tuple)) else None
        inv = normalise(self.bootstrap.adventure_id, '', payload, demand=demanded, gives=gives)
        # Only the owning runtime imports game-specific data to derive offers.
        from .preparation import SEALED, sealed
        from ..pc_list import guarded
        from .policy import stack_pointer
        sp = stack_pointer(getattr(self.emu, 'pb', None))
        candidates = []
        blocked = SEALED if sealed(getattr(self.emu, 'snapshot', None), self.store.trade_preferences(),
                                   self.store.trade_partners(), sp) else ''
        available = (status.get('game') or {}).get('map') not in LEAGUE and not blocked
        # The offer is built from the same PC rows, located by box and position.
        records = {(row.get('box'), row.get('position'), row.get('species')): row
                   for row in (payload.get('storage') or {}).get('pokemon') or ()}
        # Without the stack pointer a Gen I PC list can stop at a nickname holding a text command, so
        # the slots pc_list guards cannot be withdrawn. Offering one fails every trade that picks it.
        unlisted = guarded(getattr(self.emu, 'snapshot', None), sp)
        # The spare the game lets go next. A trade that picks it races the release and then finds
        # the Pokémon gone, so it fails as one that cannot be identified.
        releasing = getattr(getattr(self.emu, 'policy', None), 'release_spare', None)
        releasing = releasing if isinstance(releasing, tuple) else None
        for mon in offers(inv, True) if available else ():
            from ..broker.routine import EVOLVES
            from ..strategy_data import SPECIES
            side = mon.as_side()
            slot = (side['box'] - 1, side['position'] - 1)
            if slot in unlisted or slot == releasing:
                continue
            candidates.append({**side, **capsule_fields(records.get((side['box'], side['position'], side['species'])) or {}),
                               'last_copy': inv.held[mon.species] == 1,
                               'trade_preference': mon.trade_preference,
                               'arrived_dex': SPECIES[EVOLVES.get(mon.species, mon.species)]['dex']})
        # The coordinator passes this to the other linked adventures, whose releases may then let go of
        # copies this adventure traded them.
        player = getattr(getattr(self.emu, 'snapshot', None), 'player_id', None)
        # The PC's own rating, which the trade score rates an offer to this adventure with.
        return {**payload, 'adventure_id': self.bootstrap.adventure_id, 'player_id': player,
                'generation': self.bootstrap.generation, 'offers': candidates, 'pc': shipped(rated, dex_forms),
                'revision': digest(payload), 'trade_blocked': blocked, 'holding': bool(self.store.get('trade_hold'))}

    def manual_inventory(self):
        """The whole party and PC for a manual trade, with only hard limits marked."""
        from ..web.pokedex import live_status
        from ..trade.preferences import apply
        status = self.emu.status()
        payload = apply(live_status(status.get('game'), (status.get('strategy') or {}).get('collection')), {})
        hold = self.store.get('trade_hold')
        holding = bool(hold)
        reason = (BUSY if holding else
                  'Resume autonomous play in this adventure before trading' if self.emu.paused or self.emu.manual_mode else
                  'Waiting for the game to start' if not payload.get('started', True) else '')
        return {'adventure_id': self.bootstrap.adventure_id, 'cartridge_generation': 1, 'holding': holding,
                'hold_id': hold.get('id') if isinstance(hold, dict) else None,
                'time_capsule_ready': False, 'reason': reason, 'pokemon': manual_rows(payload, 1)}

    def manual_choice(self, selected):
        inventory = self.manual_inventory()
        if inventory['reason']:
            raise ValueError(inventory['reason'])
        row = find(inventory['pokemon'], selected)
        if row is None:
            raise ValueError('The selected Pokémon is no longer in this adventure')
        if row['blocked']:
            raise ValueError(row['blocked'])
        return row

    def would_keep(self, data):
        """Whether the PC would keep an incoming trade rather than release it as the next spare.

        Live, two games traded the same species back and forth: each copy scored a small gain at the
        coordinator, and the receiver's PC let it go at the next visit. Rated here with the PC's own rules,
        as the copy it is once held (pcvalue.incoming): ``gift`` says it stays a gift here, and a
        request from before the flag reads as no gift.
        """
        from .. import pcvalue
        dex, level, gift = data.get('dex'), data.get('level', 5), data.get('gift', False)
        dvs, stat_exp = list(data.get('dvs') or ()), list(data.get('stat_exp') or ())
        if (type(dex) is not int or not 1 <= dex <= 251 or type(level) is not int or not 1 <= level <= 100
                or type(gift) is not bool or any(len(values) not in (0, 5) or any(type(value) is not int or value < 0 for value in values)
                       for values in (dvs, stat_exp))):
            raise ValueError('Invalid incoming Pokémon')
        policy, snapshot = getattr(self.emu, 'policy', None), getattr(self.emu, 'snapshot', None)
        if snapshot is None or not hasattr(policy, 'pc_rated'):
            return {'keep': True}
        incoming = pcvalue.incoming(dex, str(data.get('name') or '?')[:20], level, dvs=dvs, stat_exp=stat_exp,
                                    gift=gift)
        owned = getattr(snapshot, 'owned', None)
        rows = policy.pc_rated(snapshot, extra=(incoming,))
        # The PC visit the trade brings must not release it or a rarer copy (pcvalue.pushes_out).
        counts = getattr(snapshot, 'box_counts', None)
        return {'keep': pcvalue.worth(rows, missing=owned is not None and dex not in owned,
                                      headroom=sum(20 - count for count in counts) if counts else None,
                                      active_box=getattr(snapshot, 'active_box', None)).keep}

    def collection_demand(self, data):
        requests = data.get('requests', {})
        if not isinstance(requests, dict) or len(requests) > 151:
            raise ValueError('Collection requests must map Pokédex entries to demand counts')
        cleaned = {}
        for key, count in requests.items():
            if not str(key).isdigit() or not 1 <= int(key) <= 151 or type(count) is not int or not 1 <= count <= 10000:
                raise ValueError('Invalid collection request')
            cleaned[int(key)] = count
        # The demand steers the planner, so a replay has to see it arrive.
        trace.note(self.emu, 'trade_demand', {'requests': cleaned})
        collection = getattr(self.emu.policy, 'collection', None)
        if collection is not None:
            collection.set_demand(cleaned)
        merge_partners(self.store, data)
        return {'requests': cleaned}

    def requests_standing(self):
        """Whether the coordinator's last note left a request standing."""
        collection = getattr(self.emu.policy, 'collection', None)
        return bool(collection is not None and collection.demand())

    def prepare(self, data):
        tid = validate_id(data['id'])
        plan_digest = data['plan_digest']
        selected = data['selected_key']
        record = self.store.get(PREFIX + tid)
        if record:
            if record['plan_digest'] != plan_digest or record['selected_key'] != selected:
                raise ValueError('Interaction parameters changed')
            if record['phase'] != 'preparing':
                return record
        else:
            if data.get('manual'):
                self.manual_choice(selected)
            elif find(self.inventory()['offers'], selected) is None:
                raise ValueError('The selected Pokémon is not an eligible boxed offer')
            if any(row['phase'] not in {'aborted', 'released'} for row in _records(self.store)):
                raise ValueError('Another interaction already reserves this adventure')
            record = _save(self.store, {'id': tid, 'phase': 'preparing', 'decision': None,
                'plan_digest': plan_digest, 'selected_key': selected,
                'was_paused': self.emu.paused, 'was_manual': self.emu.manual_mode,
                'time_capsule': bool(data.get('time_capsule')), 'manual': bool(data.get('manual'))})
        from .preparation import begin
        prepared = begin(self.emu, selected, tid, manual=record.get('manual', False), **keeps(data))
        if prepared.get('phase') == 'failed':
            raise ValueError(prepared.get('error', 'Trade preparation failed'))
        if prepared.get('phase') != 'ready':
            return {**record, 'preparation': prepared}
        hold = self.store.get('trade_hold')
        if not hold or hold['id'] != tid or not hold.get('source'):
            raise ValueError('The prepared source checkpoint is missing')
        source = self.store.state_path(hold['source'])
        metadata = self.store.checkpoint_metadata(source)
        raw = source.read_bytes()
        directory = self.root / tid
        directory.mkdir(exist_ok=True)
        path = directory / 'source.state'
        CheckpointStore.atomic_write(path, raw)
        from ..interactions.cable_metadata import BUILDS
        from ..interactions.verification import party
        from ..trade.preferences import identity
        from ..ram import individual_data
        build = BUILDS[self.emu.rom_sha1]
        symbols = build['symbols']
        rows = party(self.emu.pb, symbols)
        slot = prepared['party_slot']
        row = rows[slot]
        chosen = {**individual_data(row['struct']), 'species': row['struct'][0]}
        from pokecore.centers import safe_center
        from ..ram import read_snapshot
        snapshot = read_snapshot(self.emu.pb.memory, self.emu.frame)
        # The struct bytes give the family key. The nickname tells a twin apart, and the preparation
        # followed a copy picked by its stats to this slot.
        if (not same(identity(chosen), base(selected)) or slot >= len(snapshot.party)
                or not answers(asdict(snapshot.party[slot]), tagged(selected))):
            raise ValueError('Prepared party member does not match the selected individual')
        if not safe_center(snapshot, snapshot.map, self.emu.pb.memory):
            raise ValueError('Prepared adventure is not in a supported Center')
        record.update(phase='prepared', source_name=source.name, source_metadata=metadata,
                      source_center_map=snapshot.map,
                      source={'adventure_id': self.bootstrap.adventure_id,
                              'rom_path': self.runtime.settings.rom_path,
                              'checkpoint_path': str(path), 'cartridge_save_path': None,
                              'checkpoint_sha256': hashlib.sha256(raw).hexdigest(),
                              'party_slot': slot, 'selected_key': selected},
                      outgoing={key: value.hex() for key, value in row.items()})
        from ..league_partners import export
        # League records keep the trainer and DV signature that older releases exchange.
        record['outgoing_league_record'] = export(self.store, legacy(selected), asdict(snapshot.party[slot]))
        return _save(self.store, record)

    def stage(self, data):
        record = _record(self.store, data['id'])
        if record.get('decision'):
            if record.get('attempt_id') != data['attempt_id']:
                raise ValueError('Stale session attempt')
            return record
        if record['phase'] == 'staged':
            if record['attempt_id'] != data['attempt_id'] or record['staged']['checkpoint_sha256'] != data['result']['checkpoint_sha256']:
                raise ValueError('A different session result is already staged')
            return record
        if record['phase'] != 'prepared' or record['plan_digest'] != data['plan_digest']:
            raise ValueError('Adventure is not prepared for this plan')
        result = data['result']
        if (result['adventure_id'] != self.bootstrap.adventure_id
                or result['source']['checkpoint_sha256'] != record['source']['checkpoint_sha256']
                or not same(result['selected_key'], base(record['selected_key']))):
            raise ValueError('Cable result does not match the held adventure')
        hold = self.store.get('trade_hold')
        if not hold or hold['id'] != record['id']:
            raise ValueError('Adventure reservation was lost')
        application = self.store.dir.parent.parent
        expected_root = (application / 'interactions' / record['id'] / 'attempts' / data['attempt_id'] / 'outputs').resolve()
        for name in ('state_path', 'cartridge_save_path'):
            path = Path(result[name]).resolve()
            if path.parent != expected_root:
                raise ValueError('Cable result is outside its transaction workspace')
        raw = _artifact(result['state_path'], result['checkpoint_sha256'])
        save = _artifact(result['cartridge_save_path'], result['cartridge_sha256'])
        self.verify_result(record, result, raw, save, data['incoming'])
        self.incoming_record(record, data)
        directory = self.root / record['id']
        target, cartridge = directory / 'staged.state', directory / 'staged.sav'
        CheckpointStore.atomic_write(target, raw)
        CheckpointStore.atomic_write(cartridge, save)
        record.update(phase='staged', attempt_id=data['attempt_id'], staged={**result,
                      'state_path': str(target), 'cartridge_save_path': str(cartridge)},
                      incoming=dict(data['incoming']))
        return _save(self.store, record)

    def incoming_record(self, record, data):
        from ..league_partners import validate
        from ..trade.preferences import signature as identity
        from ..ram import individual_data
        if record.get('time_capsule'):
            from ..gen2.timecapsule_conversion import convert
            from ..gen2.timecapsule_records import bundle, to_gen1
            game_data = bundle(self.runtime.settings.game_data_dir)
            league = to_gen1(data.get('incoming_league_record'), data['incoming'], game_data)
            converted = convert({key: bytes.fromhex(value) for key, value in data['incoming'].items()}, 1, game_data)
            data = {**data, 'incoming': {key: value.hex() for key, value in converted.items()},
                    'incoming_league_record': league}
        from ..ram import SPECIES_NAMES, decode_text
        record['incoming_display'] = arrived(_traded_mon(data['incoming']), data,
                                             lambda species: {'name': SPECIES_NAMES[species].title()})
        incoming_mon = individual_data(bytes.fromhex(data['incoming']['struct']))
        incoming_mon['species'] = bytes.fromhex(data['incoming']['struct'])[0]
        incoming_mon['nick'] = decode_text(bytes.fromhex(data['incoming']['nickname']))
        incoming_key = identity(incoming_mon)
        record['incoming_league_record'] = validate(data.get('incoming_league_record'), incoming_key, incoming_mon)
        from ..trade.partners import received
        record['incoming_trainers'] = [received(data['incoming']['struct'])]

    def verify_result(self, record, result, state, save, incoming):
        from types import SimpleNamespace
        from ..yellow import open_emulator
        from ..interactions.cable_metadata import BUILDS
        from ..interactions.verification import party, boxed_inventory, verify_exchange, verify_restarts
        symbols = BUILDS[self.emu.rom_sha1]['symbols']
        rom = Path(self.runtime.settings.rom_path).read_bytes()
        pb = open_emulator(io.BytesIO(rom), ram_file=io.BytesIO(bytes(32768)), window='null', sound_emulated=False, log_level='ERROR')
        pb.set_emulation_speed(0)
        try:
            pb.load_state(io.BytesIO(_artifact(record['source']['checkpoint_path'], record['source']['checkpoint_sha256'])))
            before, boxes = party(pb, symbols), boxed_inventory(pb, symbols)
            from ..ram import read_snapshot
            from pokecore.centers import safe_center
            source = read_snapshot(pb.memory, 0)
            if not safe_center(source, source.map, pb.memory):
                raise ValueError('Prepared checkpoint is not in a supported Center')
            if record.get('source_center_map', source.map) != source.map:
                raise ValueError('Prepared checkpoint Center does not match its reservation')
            pb.load_state(io.BytesIO(state))
            side = SimpleNamespace(pb=pb, sym=symbols, frame=0, attached=False, rom_bytes=rom,
                source_center_map=source.map,
                counts=result['evidence']['transport'], get=lambda name: pb.memory[symbols[name][1]])
            received = {key: bytes.fromhex(value) for key, value in incoming.items()}
            if record.get('time_capsule'):
                from ..gen2.timecapsule_conversion import convert
                from ..gen2.timecapsule_records import bundle
                received = convert(received, 1, bundle(self.runtime.settings.game_data_dir))
            expected, _ = verify_exchange(side, before, received, record['source']['party_slot'], boxes)
            verify_restarts(side, state, save, expected)
        finally:
            pb.stop(save=False)

    def apply(self, data):
        record = _record(self.store, data['id'])
        if record.get('decision') == 'ABORT':
            raise ValueError('This interaction was aborted')
        if record.get('attempt_id') != data['attempt_id'] or record.get('staged', {}).get('checkpoint_sha256') != data['checkpoint_sha256']:
            raise ValueError('Commit does not match the staged result')
        if record['plan_digest'] != data['plan_digest']:
            raise ValueError('Commit does not match the plan')
        if record['phase'] == 'released':
            return record
        record.update(decision='COMMIT', phase='committed')
        _save(self.store, record)
        path = _promote(self.store, record)
        with trace.reason(self.emu, 'trade'):
            self.emu._load_state_file(path)
        self.emu.paused = True
        self.store.set('trade_hold', {'id': record['id'], 'source': record['source_name'], 'phase': 'loaded'})
        record['phase'] = 'applied'
        return _save(self.store, record)

    def release(self, data):
        record = _record(self.store, data['id'])
        if record['phase'] == 'released':
            return record
        if record['phase'] != 'applied' or record['decision'] != 'COMMIT':
            raise ValueError('Both committed results must be applied before release')
        record['phase'] = 'released'
        # Only an unreleased commit is ever promoted from this snapshot, and it dwarfs
        # the rest of the record, so a released exchange has no reason to carry it.
        record.pop('source_metadata', None)
        prepared = self.store.get('interaction_preparation') or {}
        with self.store.transaction() as db:
            from ..trade_statistics import managed
            managed(db, record)
            kv.put(db, PREFIX + record['id'], record)
            for key in ('interaction_preparation', 'trade_hold'):
                kv.put(db, key, None)
        _prune_finished(self.store)
        self.emu.paused = False
        if getattr(self.emu, 'generation', 1) == 1 and (pb := getattr(self.emu, 'pb', None)):
            # The game copies a received nickname byte for byte, damage included.
            from ..ram import repair_party_nicknames
            repair_party_nicknames(pb.memory)
        self.emu.policy.on_restore()
        self.emu.stuck_frame = getattr(self.emu, 'frame', 0)
        if getattr(self.emu, 'generation', 1) == 1 and prepared.get('id') == record['id']:
            from .preparation import begin_restore
            begin_restore(self.emu, prepared)
        return record

    def abort(self, data):
        tid = validate_id(data['id'])
        record = self.store.get(PREFIX + tid)
        if record is None:
            return _save(self.store, {'id': tid, 'phase': 'aborted', 'decision': 'ABORT',
                                     'plan_digest': None, 'selected_key': None})
        if record.get('decision') == 'COMMIT':
            raise ValueError('A committed interaction cannot abort')
        if record['phase'] == 'aborted':
            return record
        record.update(decision='ABORT', phase='aborting')
        _save(self.store, record)
        if getattr(self.emu, 'generation', 1) == 2:
            # A release this preparation has open goes back to the policy, which backs it out.
            cancel = lambda emu, tid: emu.preparation and emu.preparation.hand_back()
        else:
            from .preparation import cancel
        hold = self.store.get('trade_hold')
        if hold and hold['id'] == tid:
            if record.get('source_name'):
                with trace.reason(self.emu, 'trade'):
                    self.emu._load_state_file(self.store.state_path(record['source_name']))
            self.store.set('trade_hold', None)
        preparation = self.store.get('interaction_preparation')
        if preparation and preparation.get('id') == tid:
            cancel(self.emu, tid)
            self.store.set('interaction_preparation', None)
        # Another exchange's preparation that runs now goes on as it is.
        if not (self.emu.preparation and preparation and preparation.get('id') != tid):
            self.emu.preparation = None
            self.emu.paused = record.get('was_paused', False)
            self.emu.manual_mode = record.get('was_manual', False)
            self.emu.policy.on_restore()
        record['phase'] = 'aborted'
        # Like a release: the snapshot is only ever promoted by a commit.
        record.pop('source_metadata', None)
        _save(self.store, record)
        _prune_finished(self.store)
        return record


def install(app, runtime, participant_type=Participant):
    participant = participant_type(runtime, app.state.bootstrap)
    app.state.participant = participant
    silence = CoordinatorSilence(runtime.call, participant.requests_standing,
                                 lambda: participant.collection_demand({'requests': {}}))

    def listing(function):
        try:
            return runtime.call(function)
        except TimeoutError as error:
            # A game thread busy past the wait is not a fault. The manager skips this adventure or
            # shows its last list, so the worker answers busy instead of logging a 500 with a traceback.
            raise HTTPException(409, str(error)) from error

    @app.get('/internal/participant/inventory')
    def inventory():
        return listing(participant.inventory)

    @app.get('/internal/participant/manual-inventory')
    def manual_inventory():
        return listing(participant.manual_inventory)

    @app.get('/internal/participant/status/{tid}')
    def status(tid: str):
        try:
            return _record(runtime.store, tid)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post('/internal/participant/{operation}')
    async def command(operation: str, request: Request):
        if operation not in {'prepare', 'stage', 'apply', 'release', 'abort', 'collection_demand', 'would_keep'}:
            raise HTTPException(404)
        from ..request_body import json_body
        data = await json_body(request, limit=262144)
        import asyncio

        def run():
            result = getattr(participant, operation)(data)
            if operation == 'collection_demand':
                silence.heard()
            return result
        try:
            return await asyncio.to_thread(runtime.call, run, 45)
        except (ValueError, RuntimeError, KeyError, TimeoutError) as error:
            # TimeoutError is an OSError, not a RuntimeError, so it used to escape as a 500
            # with a traceback even though its own message asks the caller to retry.
            raise HTTPException(409, str(error)) from error
