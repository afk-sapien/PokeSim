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
from ..trade import LEAGUE_PAUSE, SEALED
from ..trade.preferences import answers, base, find, tagged
from ..planning.queue import QUEUED
from ..state import journal, kv, ledgers
from . import trace
from .requests import queued

PREFIX = ledgers.INTERACTIONS
KEEP_FINISHED = 20
RECLAIM_BYTES = 32 * 2 ** 20
# The rebuild runs inside the 45 seconds a worker has to start, and 573 MB on a busy disk took longer.
REBUILD_BYTES = 256 * 2 ** 20
BUSY = 'Busy finishing a trade — available again in a few minutes'
# The coordinator sends its collection requests about every 10 seconds, and its longest wait, through one
# trade, is 31 minutes. An hour with no note means it is gone.
COORDINATOR_SILENCE_SECONDS = 3600
log = logging.getLogger(__name__)


def wall():
    return time.monotonic()


def start_timer(seconds, function):
    timer = threading.Timer(seconds, function)
    timer.daemon = True
    timer.start()
    return timer


class CoordinatorSilence:
    """Count a coordinator silent for COORDINATOR_SILENCE_SECONDS as an empty note.

    The silence counts on the wall clock, as adventures play at different speeds. The withdrawal is the
    coordinator's own empty note, so a replay sees it arrive. ``heard`` and ``check`` run on the game thread,
    and only the timer waits on its own.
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
    """Every unreleased interaction. Released ones can add up to hundreds of megabytes, too much to parse at
    every startup."""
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
        from ..trade.friends import add as add_friend
        add_friend(db, record.get('incoming_key'), sent=record.get('selected_key'))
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
    """The adventure's PlayClock frame. A restart promotes a commit before the emulator and its clock exist, so
    then this is the clock the adventure last saved."""
    from ..progress_events import frame
    at = frame(store)
    if at is None:
        at = (kv.get(db, 'play_clock') or {}).get('frames')
    return at


def _traded_mon(side):
    """Name, species, level and trainer from one Gen I side of a swap, or None when an old record lacks them."""
    if not isinstance(side, dict) or not side.get('struct'):
        return None
    from pokecore.gen1 import PARTY_STRUCT
    from ..ram import SPECIES_NAMES, decode_text
    try:
        struct = bytes.fromhex(side['struct'])
        nickname, trainer = (decode_text(bytes.fromhex(side.get(key) or '')) for key in ('nickname', 'trainer'))
    except ValueError:
        return None
    if len(struct) != PARTY_STRUCT:
        return None
    species = struct[0]
    name = SPECIES_NAMES.get(species, f'species {species}')
    # Byte 3 is the level it had in its last box.
    return {'species': species, 'name': name.title(), 'nick': nickname or name.title(),
            'level': struct[33], 'trainer': trainer}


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
    # The checkpoint manifest carries no trainer name, so it comes from the Pokémon that arrived.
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
    """Discard the staged snapshots of finished exchanges. Capped, since each row carries a whole policy snapshot."""
    with store.transaction() as db:
        ledgers.compact_finished(db, COMPACT_PER_START)


def _prune_finished(store, keep=KEEP_FINISHED):
    """Drop the checkpoint files of all but the newest finished exchanges, which nothing reads again. A folder
    whose exchange is unfinished, or has no record at all, is left alone."""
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
    """SQLite reuses free pages but never returns them, so past the threshold the file is rebuilt. One with more than
    REBUILD_BYTES in use keeps them for its next rows."""
    with store.reading() as db:
        free = ledgers.free_bytes(db)
        if free < threshold or ledgers.used_bytes(db) > REBUILD_BYTES:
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

    ``protect`` holds trade keys and ``wished`` Pokédex numbers. Malformed entries are dropped.
    """
    protect = [key for key in data.get('protect') or () if isinstance(key, str) and 1 <= len(key) <= 256]
    wished = [dex for dex in data.get('wished') or () if type(dex) is int and 1 <= dex <= 251]
    return {'protect': protect[:256], 'wished': wished[:256]}


def capsule_types_reason(mon):
    """Why the Time Capsule would reject this Gen I Pokémon, or an empty string.

    Gen II compares the two type bytes stored in the incoming record with the species' own types. When they
    differ the game says the Pokémon "appears to be abnormal" and cancels the trade every time.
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


def kept_home(mon, policy):
    """Why ``mon`` itself cannot be traded by hand, or ''."""
    if mon.get('egg'):
        return 'Eggs cannot be traded'
    if not mon.get('trade_key') or mon.get('trade_ambiguous'):
        from ..trade.preferences import blocked
        return blocked(mon)
    return QUEUED if queued(policy, mon) else ''


def manual_rows(payload, generation, last_party_blocked=False, policy=None):
    """Every party and boxed Pokémon. A row is blocked only when the cable itself cannot carry it or when a
    request of the policy's queue asks for it, never by a trade preference or protection rule."""
    party = payload.get('party') or []
    stored = (payload.get('storage') or {}).get('pokemon') or []
    battlers = [mon for mon in party if not mon.get('egg')]
    rows = []
    for location, mon in [('party', mon) for mon in party] + [('box', mon) for mon in stored]:
        blocked = kept_home(mon, policy)
        if not blocked and location == 'party' and last_party_blocked and len(battlers) <= 1:
            blocked = 'The game refuses to trade away the only Pokémon that can battle'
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
                     **(capsule_fields(mon) if generation == 1 else {})})
    return rows


def merge_partners(store, data):
    from ..trade.partners import LIMIT, valid
    partners = data.get('partners', [])
    if not isinstance(partners, list) or len(partners) > LIMIT or not all(valid(value) for value in partners):
        raise ValueError('Invalid trade partners')
    if partners:
        store.add_trade_partners(partners)


def wanted_shinies(data, held):
    """The (dex, DVs) of the extra shinies the other adventures would take (pcvalue.Inputs.wanted). The note names none
    with None, while this adventure cannot offer any for now, and then the ones ``held`` stay."""
    rows = data.get('shinies', [])
    if rows is None:
        return held
    if not isinstance(rows, list) or len(rows) > 251 or not all(
            isinstance(row, list) and len(row) == 6 and all(type(value) is int and 0 <= value <= 251 for value in row) for row in rows):
        raise ValueError('Invalid extra shinies')
    return frozenset((dex, tuple(dvs)) for dex, *dvs in rows)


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


def _pause(status):
    """Why nothing can be offered right now, or '' when trading is open."""
    from ..policies.collection import LEAGUE
    return LEAGUE_PAUSE if (status.get('game') or {}).get('map') in LEAGUE else ''


def passed_on(policy, rated, stored):
    """({(box, position): place}, their rows) of the presents of a game with nothing else to give (trade/presents.py)."""
    places = policy.presents(rated) if isinstance(rated, (list, tuple)) and hasattr(policy, 'presents') else {}
    return places, tuple(mon for mon in stored if (mon.box, mon.position) in places and not mon.trade_ambiguous)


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
        status = self.emu.status()
        payload = apply(live_status(status.get('game'), (status.get('strategy') or {}).get('collection')),
                        self.store.trade_preferences())
        from ..league_partners import apply as league_partners
        payload = league_partners(payload, self.store)
        # A trade gives what the PC's own rows let go (trade/worth.py), so the plan, the hunt and the
        # copies kept for the other adventures count.
        policy, snapshot = getattr(self.emu, 'policy', None), getattr(self.emu, 'snapshot', None)
        collection = getattr(policy, 'collection', None)
        demanded = collection.demand() if hasattr(collection, 'demand') else {}
        demanded = demanded if isinstance(demanded, dict) else {}
        from ..trade.worth import covered_offers, extra_shinies, given, shipped
        from ..investment import dex_forms
        rated = policy.pc_rated(snapshot) if snapshot is not None and hasattr(policy, 'pc_rated') else None
        gives, covered, shinies = None, frozenset(), frozenset()
        if isinstance(rated, (list, tuple)):
            shinies = extra_shinies(rated)
            covered = covered_offers(rated) | shinies
            gives = given(rated) | covered
        inv = normalise(self.bootstrap.adventure_id, '', payload, demand=demanded, gives=gives, covered=covered)
        from .preparation import room_for, with_queued_kept
        from ..pc_list import guarded
        from .policy import stack_pointer
        sp = stack_pointer(getattr(self.emu, 'pb', None))
        candidates = []
        fits = room_for(self.emu, with_queued_kept(self.store.trade_preferences(), snapshot, policy), sp)
        blocked = '' if fits(None) else SEALED
        pause = _pause(status)
        available = not pause and not blocked
        records = {(row.get('box'), row.get('position'), row.get('species')): row
                   for row in (payload.get('storage') or {}).get('pokemon') or ()}
        # Without the stack pointer a Gen I PC list can stop at a nickname holding a text command, so
        # the slots pc_list guards cannot be withdrawn.
        unlisted = guarded(getattr(self.emu, 'snapshot', None), sp)
        # The spare the game lets go next. A trade that picks it races the release and finds it gone.
        releasing = getattr(getattr(self.emu, 'policy', None), 'release_spare', None)
        releasing = releasing if isinstance(releasing, tuple) else None
        presents, given_on = passed_on(policy, rated, inv.stored)
        for mon in (*offers(inv, True), *given_on) if available else ():
            from ..broker.routine import EVOLVES
            from ..strategy_data import SPECIES
            side = mon.as_side()
            slot = (side['box'] - 1, side['position'] - 1)
            record = records.get((side['box'], side['position'], side['species'])) or {}
            if slot in unlisted or slot == releasing or queued(policy, record) or not fits(mon.trade_key):
                continue
            candidates.append({**side, **capsule_fields(record),
                               'last_copy': inv.held[mon.species] == 1,
                               'present': presents.get((side['box'], side['position']), 0),
                               'covered': (side['box'], side['position']) in covered,
                               'extra_shiny': (side['box'], side['position']) in shinies,
                               'trade_preference': mon.trade_preference,
                               'arrived_dex': SPECIES[EVOLVES.get(mon.species, mon.species)]['dex']})
        # With it the other adventures may release copies this one traded them.
        player = getattr(getattr(self.emu, 'snapshot', None), 'player_id', None)
        return {**payload, 'adventure_id': self.bootstrap.adventure_id, 'player_id': player,
                'generation': self.bootstrap.generation, 'offers': candidates, 'pc': shipped(rated, dex_forms),
                'revision': digest(payload), 'trade_pause': pause, 'trade_blocked': blocked,
                'holding': bool(self.store.get('trade_hold'))}

    def manual_inventory(self):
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
                'time_capsule_ready': False, 'reason': reason,
                'pokemon': manual_rows(payload, 1, policy=getattr(self.emu, 'policy', None))}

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

    def collection_demand(self, data):
        requests = data.get('requests', {})
        if not isinstance(requests, dict) or len(requests) > 151:
            raise ValueError('Collection requests must map Pokédex entries to demand counts')
        cleaned = {}
        for key, count in requests.items():
            if not str(key).isdigit() or not 1 <= int(key) <= 151 or type(count) is not int or not 1 <= count <= 10000:
                raise ValueError('Invalid collection request')
            cleaned[int(key)] = count
        peers = data.get('peers', 0)
        if type(peers) is not int or not 0 <= peers <= 10000:
            raise ValueError('Invalid collection request')
        # The demand steers the planner, so a replay has to see it arrive.
        collection = getattr(self.emu.policy, 'collection', None)
        shinies = wanted_shinies(data, getattr(collection, 'wanted_shinies', frozenset()))
        trace.note(self.emu, 'trade_demand', {'requests': cleaned, 'peers': peers, 'shinies': len(shinies)})
        if collection is not None:
            collection.set_demand(cleaned, peers, shinies)
        merge_partners(self.store, data)
        return {'requests': cleaned}

    def requests_standing(self):
        collection = getattr(self.emu.policy, 'collection', None)
        return bool(collection is not None and (collection.demand() or collection.peers or collection.wanted_shinies))

    def reserve(self, data, **fields):
        """The saved record of this exchange, new with ``fields`` when it has none yet."""
        tid = validate_id(data['id'])
        plan_digest, selected = data['plan_digest'], data['selected_key']
        record = self.store.get(PREFIX + tid)
        if record:
            if record['plan_digest'] != plan_digest or record['selected_key'] != selected:
                raise ValueError('Interaction parameters changed')
            return record
        if data.get('manual'):
            self.manual_choice(selected)
        elif find(self.inventory()['offers'], selected) is None:
            raise ValueError('The selected Pokémon is not an eligible boxed offer')
        if any(row['phase'] not in {'aborted', 'released'} for row in _records(self.store)):
            raise ValueError('Another interaction already reserves this adventure')
        return _save(self.store, {'id': tid, 'phase': 'preparing', 'decision': None,
            'plan_digest': plan_digest, 'selected_key': selected, **fields,
            'was_paused': self.emu.paused, 'was_manual': self.emu.manual_mode,
            'time_capsule': bool(data.get('time_capsule')), 'manual': bool(data.get('manual'))})

    def prepared_source(self, tid, prepared):
        """The checkpoint a finished preparation left, or None while it is under way."""
        if prepared.get('phase') == 'failed':
            raise ValueError(prepared.get('error', 'Trade preparation failed'))
        if prepared.get('phase') != 'ready':
            return None
        hold = self.store.get('trade_hold')
        if not hold or hold['id'] != tid or not hold.get('source'):
            raise ValueError('The prepared source checkpoint is missing')
        return self.store.state_path(hold['source'])

    def better_stays(self, record, snapshot, slot):
        """Refuse to send party ``slot`` by itself once it is locked, or is a shiny and no better one is sure to stay.
        Asked when it is ready and again before the exchange is final, since a person can lock either one in between."""
        from ..pcvalue import better_shiny_stays, claimed, shiny
        policy = getattr(self.emu, 'policy', None)
        if record.get('manual') or not hasattr(policy, 'pc_rated'):
            return
        # The party's rows come first, in its order.
        rated = policy.pc_rated(snapshot)
        row = rated[slot]
        if row.entry.locked:
            raise ValueError('This Pokémon was locked')
        if shiny(row.entry) and (claimed(row.entry) or not better_shiny_stays(rated, row)):
            raise ValueError('No better shiny Pokémon of this species is sure to stay')

    def still_gains(self, record, mon):
        """Refuse a shiny ``mon`` by itself once this adventure holds one as rare, since it can catch one while the exchange
        is prepared. It is the question the coordinator asked when it chose the exchange (worth.Receiver)."""
        from ..shiny import is_shiny
        from ..trade.worth import Receiver
        if not record.get('manual') and is_shiny(mon) and not Receiver(self.inventory()).gain(mon).points:
            raise ValueError('This adventure holds a shiny Pokémon of this species that is as rare')

    def held_snapshot(self):
        from ..ram import read_snapshot
        return read_snapshot(self.emu.pb.memory, self.emu.frame)

    def copy_source(self, tid, source):
        """Copy the checkpoint into the exchange's folder. Returns its path and SHA-256."""
        raw = source.read_bytes()
        directory = self.root / tid
        directory.mkdir(exist_ok=True)
        path = directory / 'source.state'
        CheckpointStore.atomic_write(path, raw)
        return path, hashlib.sha256(raw).hexdigest()

    def prepare(self, data):
        record = self.reserve(data)
        if record['phase'] != 'preparing':
            return record
        tid, selected = record['id'], record['selected_key']
        from .preparation import begin
        prepared = begin(self.emu, selected, tid, manual=record.get('manual', False), **keeps(data))
        source = self.prepared_source(tid, prepared)
        if source is None:
            return {**record, 'preparation': prepared}
        metadata = self.store.checkpoint_metadata(source)
        path, checksum = self.copy_source(tid, source)
        from ..interactions.cable_metadata import BUILDS
        from ..interactions.verification import individual_key, party
        symbols = BUILDS[self.emu.rom_sha1]['symbols']
        slot = prepared['party_slot']
        row = party(self.emu.pb.memory, symbols)[slot]
        from pokecore.centers import safe_center
        from ..ram import read_snapshot
        snapshot = read_snapshot(self.emu.pb.memory, self.emu.frame)
        # The struct bytes give only the family key. The nickname tells a twin apart.
        if (not same(individual_key(row), base(selected)) or slot >= len(snapshot.party)
                or not answers(asdict(snapshot.party[slot]), tagged(selected))):
            raise ValueError('Prepared party member does not match the selected individual')
        if not safe_center(snapshot, snapshot.map, self.emu.pb.memory):
            raise ValueError('Prepared adventure is not in a supported Center')
        self.better_stays(record, snapshot, slot)
        record.update(phase='prepared', source_name=source.name, source_metadata=metadata,
                      source_center_map=snapshot.map,
                      source={'adventure_id': self.bootstrap.adventure_id,
                              'rom_path': self.runtime.settings.rom_path,
                              'checkpoint_path': str(path), 'cartridge_save_path': None,
                              'checkpoint_sha256': checksum,
                              'party_slot': slot, 'selected_key': selected},
                      outgoing={key: value.hex() for key, value in row.items()})
        from ..league_partners import export
        # League records keep the trainer and DV signature that older releases exchange.
        record['outgoing_league_record'] = export(self.store, legacy(selected), asdict(snapshot.party[slot]), snapshot)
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
        self.better_stays(record, self.held_snapshot(), record['source']['party_slot'])
        application = self.store.dir.parent.parent
        expected_root = (application / 'interactions' / record['id'] / 'attempts' / data['attempt_id'] / 'outputs').resolve()
        for name in ('state_path', 'cartridge_save_path'):
            path = Path(result[name]).resolve()
            if path.parent != expected_root:
                raise ValueError('Cable result is outside its transaction workspace')
        raw = _artifact(result['state_path'], result['checkpoint_sha256'])
        save = _artifact(result['cartridge_save_path'], result['cartridge_sha256'])
        self.verify_result(record, result, raw, save, data['incoming'])
        self.still_gains(record, self.incoming_record(record, data))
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
        from ..trade import friends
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
        record['incoming_key'] = friends.name(incoming_mon)
        from ..trade.partners import received
        record['incoming_trainers'] = [received(data['incoming']['struct'])]
        from pokecore.identity import GEN1_DEX
        return {**incoming_mon, 'level': record['incoming_display']['level'], 'dex': GEN1_DEX[incoming_mon['species']],
                'arrived_dex': GEN1_DEX[record['incoming_display']['species']]}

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
            before, boxes = party(pb.memory, symbols), boxed_inventory(pb.memory, symbols)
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
        # Only an unreleased commit is ever promoted from this snapshot, which dwarfs the rest of the record.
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
            # A game thread busy past the wait is not a fault. The manager skips this adventure or shows its
            # last list.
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
        if operation not in {'prepare', 'stage', 'apply', 'release', 'abort', 'collection_demand'}:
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
            # TimeoutError is an OSError, not a RuntimeError.
            raise HTTPException(409, str(error)) from error
