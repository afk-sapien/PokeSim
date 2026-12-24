"""Generation II participants in durable managed Cable Club exchanges."""
from collections import Counter
import hashlib
import io
from pathlib import Path
from types import SimpleNamespace

from pokecore.gen2.clock import boot

from .. import config
from ..app.registry import digest, validate_id
from ..checkpoints import CheckpointStore
from pokecore.identity import same
from ..shiny import shiny_bytes
from ..runtime import trace
from ..runtime.participant import Participant as BaseParticipant, BUSY, PREFIX, _records, _save, _artifact, arrived, keeps, manual_rows, merge_partners
from ..trade.partners import received
from ..trade.preferences import answers, apply, base, find, name as setting_name, protected, tagged
from .cable_verification import available_trade_item, checkpoint_clock, continue_save, evolved_species, individual_key, party, verify_exchange
from .preparation import begin, reserves
from pokecore.gen2.ram import Memory, read_snapshot
from .web import live_status
from .timecapsule import compatible, unlocked
from .timecapsule_conversion import convert
from .views import mon_view


def status(emu, payload, adventure_id):
    return {'connected': bool(adventure_id), 'instance': adventure_id or emu.data.game,
            'version': emu.data.game, 'generation': 2, 'managed': bool(adventure_id),
            'viewer_only': config.VIEWER_ONLY, 'holding': bool(emu.store.get('trade_hold')),
            'offers': listings(emu, payload), 'opportunities': [], 'history': emu.store.events(types=['trade'], limit=50),
            'peers': [], 'trading': {'enabled': bool(adventure_id), 'managed': bool(adventure_id)},
            'message': 'Useful exchanges happen automatically with compatible adventures in this library.'}


def _paused(emu, snapshot):
    """Why no boxed Pokémon can be offered right now, or '' when trading is open."""
    collection = emu.policy.collection
    if snapshot is None:
        return 'Waiting for the game to start'
    if emu.policy.in_league(snapshot):
        return 'Trading pauses during the Pokémon League'
    if collection.get('tower') or collection.get('contest'):
        return 'Trading pauses during the current event'
    if collection.get('time_capsule_restore'):
        return 'Trading pauses while the team is restored'
    return ''


SEALED = 'The party and every PC box are full and no spare duplicate can be released, so no boxed Pokémon can join the party for a trade'
CROWDED = ('The party is full and every Pokémon after the lead is the only one knowing one of its field moves, '
           'so none can go to the PC to make room for a trade')


def crowded(snapshot):
    """Whether a full party has no reserve an automatic trade could deposit for a boxed offer."""
    party = getattr(snapshot, 'party', ())
    return len(party) >= 6 and not reserves(party)


def sealed(snapshot, policy=None):
    """Whether a full party and full PC leave a boxed Pokémon no way to reach the party.

    Preparation must deposit a party member before it withdraws the offer, and Gen II has no PC swap.
    When every box is full, preparation releases one safe spare duplicate first (see Policy.trade_spare),
    so the PC only counts as sealed when there is none.
    """
    counts = getattr(snapshot, 'box_counts', ())
    if not (len(getattr(snapshot, 'party', ())) >= 6 and bool(counts) and all(count >= 20 for count in counts)):
        return False
    spare = getattr(policy, 'trade_spare', None)
    return spare is None or spare(snapshot) is None


def _kept(mon, stock):
    """Why one boxed Pokémon stays out of automatic offers, or '' when it is eligible."""
    preference = mon.get('trade_preference', 'auto')
    if mon.get('egg'):
        return 'Eggs are not traded'
    if not mon.get('trade_key') or mon.get('trade_ambiguous'):
        from ..trade.preferences import blocked
        return blocked(mon)
    reason = protected(preference, mon.get('dvs', ()), mon.get('shiny'))
    if reason:
        return reason
    if preference == 'offered':
        return ''
    if mon['species'] in stock:
        # The Day Care breeds a spare to send instead, so the parent itself stays.
        return 'Kept as a Day Care parent; a bred spare is sent instead'
    if sum(mon.get('stat_exp', ())) >= 20000:
        return 'Trained partner kept by automatic selection'
    return ''


def _stock(emu, rows):
    from pokecore.gen2.breeding import breeding_stock
    return breeding_stock(emu.data, [mon['species'] for mon in rows if not mon.get('egg')])


def offers(emu, payload):
    snapshot = emu.snapshot
    if _paused(emu, snapshot) or sealed(snapshot, emu.policy) or crowded(snapshot):
        return []
    party = payload.get('party') or []
    stored = (payload.get('storage') or {}).get('pokemon') or []
    held = Counter(mon['species'] for mon in party + stored)
    stock = _stock(emu, party + stored)
    # A trade gives what the PC's own rows let go (trade/worth.py), the last copy of a species, which
    # the coordinator sends only for a new Pokédex entry, or a Pokémon set to Prefer to trade.
    from ..trade.worth import given
    from .ledger import fits, kept_item
    gives = given(emu.policy.pc_rated(snapshot)) if hasattr(emu.policy, 'pc_rated') else None
    result = []
    # A boxed twin that shares its key with a party copy is not offered: a trade of that key picks
    # the party copy first, and party members stay home.
    party_keys = {mon.get('trade_key') for mon in party} - {None}
    for mon in stored:
        if _kept(mon, stock) or mon.get('trade_key') in party_keys:
            continue
        if (gives is not None and (mon['box'], mon['position']) not in gives and held[mon['species']] > 1
                and mon.get('trade_preference') != 'offered'):
            continue
        equip = available_trade_item(emu.data, mon['species'], mon.get('held_item', 0), dict(snapshot.items),
                                     held_species={row['species'] for row in party + stored if not row.get('egg')})
        raw = bytes([mon['species'], equip or mon.get('held_item', 0)])
        actual = next(member for member in snapshot.stored if member.box + 1 == mon['box'] and member.position + 1 == mon['position'])
        if kept_item(emu.data, snapshot, actual, trade=True) is not None:
            # The item would leave with the trade, and a plan needs it.
            continue
        # The Time Capsule spends no item, so its walk takes a kept one off and needs bag room for it.
        kept = kept_item(emu.data, snapshot, actual)
        capsule = compatible(actual, emu.data) and (kept is None or fits(emu.data, snapshot, kept))
        result.append({**mon, 'time_capsule_compatible': capsule, 'last_copy': held[mon['species']] == 1,
                       'arrived_dex': evolved_species(raw), 'equip_item': equip, 'cartridge_generation': 2})
    return result


def listings(emu, payload):
    """Every party and boxed Pokémon with its trade setting, for the Trading page's per-Pokémon list.

    offers() stays the eligibility list the coordinator trades from. A boxed Pokémon it lists
    carries that offer's details too.
    """
    party = payload.get('party') or []
    stored = (payload.get('storage') or {}).get('pokemon') or []
    eligible = {mon['trade_key']: mon for mon in offers(emu, payload)}
    rows = []
    places = [(mon, {}) for mon in stored] + [(mon, {'box': 0, 'position': mon.get('slot')}) for mon in party]
    for mon, place in places:
        preference = mon.get('trade_preference', 'auto')
        rows.append({**eligible.get(mon.get('trade_key'), mon), **place, 'shiny': bool(mon.get('shiny')),
                     'perfect_dvs': tuple(mon.get('dvs', ())) == (15,) * 5, 'preference': preference,
                     'setting': setting_name(preference),
                     'editable': bool(mon.get('trade_key')) and not mon.get('trade_ambiguous') and not mon.get('egg')})
    return rows


def capsule_reason(mon, data):
    """Why one Gen II Pokémon cannot go through the Time Capsule to a Gen I game."""
    if mon is None or mon.egg:
        return 'Eggs cannot go through the Time Capsule'
    if not 1 <= mon.species <= 151:
        return 'Red, Blue and Yellow only know the first 151 species'
    if any(move > 165 for move in mon.moves):
        return 'It knows a move that does not exist in Red, Blue and Yellow'
    if 'MAIL' in data.item_names.get(mon.held_item, '').upper():
        return 'It holds Mail, which the Time Capsule cannot carry'
    return 'It cannot go through the Time Capsule'


def display(row, data):
    raw = row['struct']
    return {'species': raw[0], 'dex': raw[0], 'name': data.species[raw[0]]['name'],
            'nick': data.text(row['nickname']), 'level': raw[31], 'trainer': data.text(row['trainer'])}


class Participant(BaseParticipant):
    def inventory(self):
        state = self.emu.status()
        payload = apply(live_status(state.get('game'), (state.get('strategy') or {}).get('collection')),
                        self.store.trade_preferences())
        memory = Memory(self.emu.pb.memory, self.emu.data)
        player = memory.word('wPlayerID') if getattr(self.emu.snapshot, 'started', False) else None
        # The PC's own rating, which the trade score rates an offer to this adventure with.
        from ..trade.worth import shipped
        from .release import families
        snapshot, policy = self.emu.snapshot, self.emu.policy
        rated = policy.pc_rated(snapshot) if snapshot is not None and hasattr(policy, 'pc_rated') else None
        return {**payload, 'adventure_id': self.bootstrap.adventure_id, 'player_id': player,
                'generation': self.bootstrap.generation, 'cartridge_generation': 2,
                'offers': offers(self.emu, payload), 'pc': shipped(rated, families(self.emu.data).forms),
                'revision': digest(payload),
                'time_capsule_ready': unlocked(self.emu.snapshot, memory),
                'trade_blocked': (SEALED if sealed(self.emu.snapshot, self.emu.policy) else
                                  CROWDED if crowded(self.emu.snapshot) else ''),
                'holding': bool(self.store.get('trade_hold'))}

    def manual_inventory(self):
        """The whole party and PC for a manual trade, with only hard limits marked."""
        state = self.emu.status()
        payload = apply(live_status(state.get('game'), (state.get('strategy') or {}).get('collection')), {})
        snapshot = self.emu.snapshot
        hold = self.store.get('trade_hold')
        holding = bool(hold)
        paused = _paused(self.emu, snapshot)
        if paused == 'Trading pauses during the Pokémon League':
            # Preparation finishes the League run first, so it only delays a manual trade.
            paused = ''
        reason = (BUSY if holding else
                  'Resume autonomous play in this adventure before trading' if self.emu.paused or self.emu.manual_mode else
                  paused)
        rows = manual_rows(payload, 2, last_party_blocked=True)
        if sealed(snapshot, self.emu.policy):
            for row in rows:
                if row['location'] == 'box' and not row['blocked']:
                    row['blocked'] = SEALED
        if snapshot is not None:
            members = list(snapshot.party) + list(snapshot.stored)
            located = [('party', index + 1, None) for index in range(len(snapshot.party))]
            located += [('box', member.position + 1, member.box + 1) for member in snapshot.stored]
            actual = {place: member for place, member in zip(located, members)}
            for row in rows:
                member = actual.get((row['location'], row['slot'], row['box']))
                row['time_capsule_compatible'] = bool(member is not None and not row['egg'] and compatible(member, self.emu.data))
                row['time_capsule_reason'] = '' if row['time_capsule_compatible'] else capsule_reason(member, self.emu.data)
        return {'adventure_id': self.bootstrap.adventure_id, 'cartridge_generation': 2, 'holding': holding,
                'hold_id': hold.get('id') if isinstance(hold, dict) else None,
                'time_capsule_ready': bool(snapshot is not None and unlocked(snapshot, Memory(self.emu.pb.memory, self.emu.data))),
                'reason': reason, 'pokemon': rows}

    def collection_demand(self, data):
        requests = data.get('requests', {})
        if not isinstance(requests, dict) or len(requests) > 251:
            raise ValueError('Invalid collection requests')
        if any(not str(k).isdigit() or not 1 <= int(k) <= 251 or type(v) is not int or not 1 <= v <= 10000
               for k, v in requests.items()):
            raise ValueError('Invalid collection request')
        supply, peers = data.get('supply', []), data.get('peers', 0)
        if (not isinstance(supply, list) or len(supply) > 251 or type(peers) is not int or not 0 <= peers <= 10000
                or any(type(dex) is not int or not 1 <= dex <= 251 for dex in supply)):
            raise ValueError('Invalid collection supply')
        # The demand steers the planner, so a replay has to see it arrive.
        trace.note(self.emu, 'trade_demand', {'requests': requests, 'supply': supply, 'peers': peers})
        self.emu.policy.demand = {int(k): v for k, v in requests.items()}
        # Species a linked peer offers, which the store errand waits for instead of buying an item.
        self.emu.policy.peer_supply = set(supply)
        self.emu.policy.peers = peers
        merge_partners(self.store, data)
        return {'requests': self.emu.policy.demand}

    def requests_standing(self):
        """Whether a request stands, from the last note or from a save (the policy keeps the demand)."""
        policy = self.emu.policy
        return bool(policy.demand or getattr(policy, 'peer_supply', None) or getattr(policy, 'peers', 0))

    def prepare(self, data):
        if data.get('session'):
            return self.prepare_session(data)
        tid = validate_id(data['id'])
        selected, plan_digest = data['selected_key'], data['plan_digest']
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
                'plan_digest': plan_digest, 'selected_key': selected, 'cartridge_generation': 2,
                'was_paused': self.emu.paused, 'was_manual': self.emu.manual_mode,
                'time_capsule': bool(data.get('time_capsule')), 'manual': bool(data.get('manual'))})
        prepared = begin(self.emu, selected, tid, time_capsule=record.get('time_capsule', False),
                         manual=record.get('manual', False), **keeps(data))
        if prepared['phase'] == 'failed':
            raise ValueError(prepared.get('error', 'Trade preparation failed'))
        if prepared['phase'] != 'ready':
            return {**record, 'preparation': prepared}
        hold = self.store.get('trade_hold')
        if not hold or hold['id'] != tid or not hold.get('source'):
            raise ValueError('The prepared source checkpoint is missing')
        source = self.store.state_path(hold['source'])
        raw = source.read_bytes()
        directory = self.root / tid
        directory.mkdir(exist_ok=True)
        path = directory / 'source.state'
        CheckpointStore.atomic_write(path, raw)
        row = party(self.emu.pb, self.emu.data)[prepared['party_slot']]
        snapshot = read_snapshot(self.emu.pb.memory, self.emu.data, self.emu.frame)
        # The struct bytes give the family key. The nickname tells a twin apart, and the preparation
        # followed a copy picked by its stats to this slot.
        if (not same(individual_key(row), base(selected)) or prepared['party_slot'] >= len(snapshot.party)
                or not answers(mon_view(snapshot.party[prepared['party_slot']], egg_view=True), tagged(selected))):
            raise ValueError('Prepared party member does not match the selected individual')
        if snapshot.map != self.emu.data.map_ids['POKECENTER_2F'] or snapshot.in_battle:
            raise ValueError('Prepared adventure is not in a Pokémon Center')
        if prepared.get('original_party'):
            record['time_capsule_original'] = prepared['original_party']
        record.update(phase='prepared', source_name=source.name, source_metadata=self.store.checkpoint_metadata(source),
                      source_center_map=snapshot.map, outgoing_display=display(row, self.emu.data),
                      source={'adventure_id': self.bootstrap.adventure_id, 'rom_path': self.runtime.settings.rom_path,
                              'game_data_dir': self.runtime.settings.game_data_dir,
                              'checkpoint_path': str(path), 'cartridge_save_path': None,
                              'checkpoint_sha256': hashlib.sha256(raw).hexdigest(),
                              'party_slot': prepared['party_slot'], 'selected_key': selected},
                      outgoing={key: value.hex() for key, value in row.items()})
        from .league import export
        record['outgoing_league_record'] = export(self.store, self.emu.data, mon_view(snapshot.party[prepared['party_slot']], egg_view=True))
        return _save(self.store, record)

    def prepare_session(self, data):
        """Walk to the Cable Club with the whole party for a session the owner drives."""
        tid, plan_digest = validate_id(data['id']), data['plan_digest']
        record = self.store.get(PREFIX + tid)
        if record:
            if record['plan_digest'] != plan_digest or not record.get('session'):
                raise ValueError('Interaction parameters changed')
            if record['phase'] != 'preparing':
                return record
        else:
            if self.store.get('trade_hold'):
                raise ValueError(BUSY)
            if any(row['phase'] not in {'aborted', 'released'} for row in _records(self.store)):
                raise ValueError('Another interaction already reserves this adventure')
            record = _save(self.store, {'id': tid, 'phase': 'preparing', 'decision': None,
                'plan_digest': plan_digest, 'selected_key': None, 'cartridge_generation': 2,
                'was_paused': self.emu.paused, 'was_manual': self.emu.manual_mode,
                'time_capsule': False, 'manual': True, 'session': True})
        prepared = begin(self.emu, None, tid, manual=True, session=True)
        if prepared['phase'] == 'failed':
            raise ValueError(prepared.get('error', 'Trade preparation failed'))
        if prepared['phase'] != 'ready':
            return {**record, 'preparation': prepared}
        hold = self.store.get('trade_hold')
        if not hold or hold['id'] != tid or not hold.get('source'):
            raise ValueError('The prepared source checkpoint is missing')
        source = self.store.state_path(hold['source'])
        raw = source.read_bytes()
        directory = self.root / tid
        directory.mkdir(exist_ok=True)
        path = directory / 'source.state'
        CheckpointStore.atomic_write(path, raw)
        snapshot = read_snapshot(self.emu.pb.memory, self.emu.data, self.emu.frame)
        if snapshot.map != self.emu.data.map_ids['POKECENTER_2F'] or snapshot.in_battle:
            raise ValueError('Prepared adventure is not in a Pokémon Center')
        record.update(phase='prepared', source_name=source.name, source_metadata=self.store.checkpoint_metadata(source),
                      source_center_map=snapshot.map, outgoing_display=None, outgoing=None,
                      source={'adventure_id': self.bootstrap.adventure_id, 'rom_path': self.runtime.settings.rom_path,
                              'game_data_dir': self.runtime.settings.game_data_dir,
                              'checkpoint_path': str(path), 'cartridge_save_path': None,
                              'checkpoint_sha256': hashlib.sha256(raw).hexdigest(),
                              'party_slot': 0, 'selected_key': None})
        return _save(self.store, record)

    def incoming_record(self, record, data):
        if record.get('session'):
            # The first exchange tells the journal story. A session carries no League records.
            result = data['result']
            before = [{key: bytes.fromhex(value) for key, value in row.items()} for row in result['party_before']]
            after = [{key: bytes.fromhex(value) for key, value in row.items()} for row in result['party_after']]
            from .manual_session import fingerprint
            kept = Counter(fingerprint(row) for row in after)
            lost = [row for row in before if not kept[fingerprint(row)]]
            had = Counter(fingerprint(row) for row in before)
            gained = [row for row in after if not had[fingerprint(row)]]
            record['outgoing_display'] = display(lost[0], self.emu.data) if lost else None
            record['incoming_display'] = display(gained[0], self.emu.data) if gained else None
            record['outgoing'] = {key: value.hex() for key, value in lost[0].items()} if lost else None
            record['incoming_league_record'] = None
            # An Egg is counted when it hatches, not when it arrives.
            record['incoming_shiny'] = [row['struct'][0] for row in gained
                                        if shiny_bytes(row['struct'][21:23]) and self.emu.data.text(row['nickname']) != 'EGG']
            record['incoming_trainers'] = [received(row['struct'], 2) for row in gained]
            return
        incoming = {key: bytes.fromhex(value) for key, value in data['incoming'].items()}
        incoming = convert(incoming, 2, self.emu.data)
        record['incoming_display'] = arrived(display(incoming, self.emu.data), data, lambda species: {
            'dex': species, 'name': self.emu.data.species[species]['name']})
        record['incoming_trainers'] = [received(incoming['struct'], 2)]
        # The exchange never delivers an Egg. A trade evolution arrives as the evolved species.
        record['incoming_shiny'] = ([evolved_species(incoming['struct'])]
                                    if shiny_bytes(incoming['struct'][21:23]) else [])
        from .league import validate
        from pokecore.gen2.ram import decode_mon
        mon = decode_mon(incoming['struct'], incoming['nickname'], self.emu.data)
        league = data.get('incoming_league_record')
        if record.get('time_capsule'):
            from .timecapsule_records import to_gen2
            league = to_gen2(league, data['incoming'], self.emu.data)
        record['incoming_league_record'] = validate(league, self.emu.data, mon_view(mon, egg_view=True))

    def verify_session(self, record, result, state, save):
        """Check this side of an owner-driven session against its own prepared source."""
        from .manual_session import fingerprint, verify_progress
        data = self.emu.data
        rom = Path(self.runtime.settings.rom_path).read_bytes()
        decode = lambda rows: [{key: bytes.fromhex(value) for key, value in row.items()} for row in rows]
        claimed_before, claimed_after = decode(result['party_before']), decode(result['party_after'])
        trades = result['evidence']['trades']
        pb = boot(io.BytesIO(rom), sound=False)
        try:
            pb.load_state(io.BytesIO(_artifact(record['source']['checkpoint_path'], record['source']['checkpoint_sha256'])))
            before, snapshot = party(pb, data), read_snapshot(pb.memory, data)
            if snapshot.map != data.map_ids['POKECENTER_2F'] or snapshot.in_battle:
                raise ValueError('Prepared source is outside the Pokémon Center')
            if before != claimed_before:
                raise ValueError('The session started from a different party')
            pb.load_state(io.BytesIO(state))
            after = party(pb, data)
            if after != claimed_after or len(after) != len(before):
                raise ValueError('The staged checkpoint differs from the verified session')
            if Memory(pb.memory, data).byte('wLinkMode') != 0:
                raise ValueError('The returned checkpoint is still in link mode')
            verify_progress(snapshot, read_snapshot(pb.memory, data))
            lost = Counter(map(fingerprint, before)) - Counter(map(fingerprint, after))
            gained = Counter(map(fingerprint, after)) - Counter(map(fingerprint, before))
            if not 0 < trades or sum(lost.values()) > trades or sum(lost.values()) != sum(gained.values()):
                raise ValueError('The session did not exchange Pokémon one for one')
            restarted = continue_save(rom, save, data, rtc=checkpoint_clock(rom, state))
            try:
                if party(restarted, data) != after:
                    raise ValueError('Cartridge save differs from the staged checkpoint')
            finally:
                restarted.stop(save=False)
        finally:
            pb.stop(save=False)

    def verify_result(self, record, result, state, save, incoming):
        if record.get('session'):
            return self.verify_session(record, result, state, save)
        data = self.emu.data
        rom = Path(self.runtime.settings.rom_path).read_bytes()
        pb = boot(io.BytesIO(rom), sound=False)
        try:
            pb.load_state(io.BytesIO(_artifact(record['source']['checkpoint_path'], record['source']['checkpoint_sha256'])))
            before, snapshot = party(pb, data), read_snapshot(pb.memory, data)
            if snapshot.map != data.map_ids['POKECENTER_2F'] or snapshot.in_battle:
                raise ValueError('Prepared source is outside the Pokémon Center')
            received = {key: bytes.fromhex(value) for key, value in incoming.items()}
            received = convert(received, 2, data)
            pb.load_state(io.BytesIO(state))
            side = SimpleNamespace(pb=pb, data=data, frame=0)
            expected, _ = verify_exchange(side, before, received, record['source']['party_slot'], snapshot, time_capsule=record.get('time_capsule', False))
            if Memory(pb.memory, data).byte('wLinkMode') != 0:
                raise ValueError('The returned checkpoint is still in link mode')
            restarted = continue_save(rom, save, data, rtc=checkpoint_clock(rom, state))
            try:
                if party(restarted, data) != expected:
                    raise ValueError('Cartridge save differs from the staged checkpoint')
                verify_exchange(SimpleNamespace(pb=restarted, data=data, frame=0), before, received,
                                record['source']['party_slot'], snapshot, time_capsule=record.get('time_capsule', False))
            finally:
                restarted.stop(save=False)
        finally:
            pb.stop(save=False)

    def restore_team(self, record):
        original = record.get('time_capsule_original')
        if original and not record.get('team_restore_scheduled'):
            self.emu.policy.collection['time_capsule_restore'] = original
            record['team_restore_scheduled'] = True
            self.emu._autosave()
            _save(self.store, record)
        # A late answer about an earlier exchange leaves the one preparing now alone.
        if getattr(self.emu.preparation, 'state', {}).get('id') == record['id']:
            self.emu.preparation.hand_back()
        return record

    def release(self, data):
        return self.restore_team(super().release(data))

    def abort(self, data):
        preparation = self.store.get('interaction_preparation') or {}
        record = super().abort(data)
        if preparation.get('id') == record['id'] and preparation.get('original_party'):
            record['time_capsule_original'] = preparation['original_party']
        return self.restore_team(record)


def install(app, runtime):
    from ..runtime.participant import install as install_participant
    install_participant(app, runtime, Participant)
