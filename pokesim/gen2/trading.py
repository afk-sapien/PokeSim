"""Generation II participants in durable managed Cable Club exchanges."""
from collections import Counter
import io
from pathlib import Path
from types import SimpleNamespace

from pokecore.gen2.clock import boot

from .. import config
from ..app.registry import digest
from pokecore.identity import same
from ..pcvalue import may_go
from ..planning.queue import QUEUED
from ..shiny import shiny_bytes
from ..runtime import trace
from ..runtime.participant import Participant as BaseParticipant, BUSY, _save, _artifact, arrived, keeps, manual_rows, merge_partners, wanted_shinies
from ..runtime.requests import queue_of
from ..trade import LEAGUE_PAUSE, SEALED, friends
from ..trade.partners import received
from ..trade.preferences import AUTO, FRIEND, answers, apply, base, kin, leaves_room, name as setting_name, protected, tagged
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
    """Why nothing can be offered right now, or '' when trading is open."""
    collection = emu.policy.collection
    if snapshot is None:
        return 'Waiting for the game to start'
    if emu.policy.in_league(snapshot):
        return LEAGUE_PAUSE
    if collection.get('tower') or collection.get('contest'):
        return 'Trading pauses during the current event'
    if collection.get('time_capsule_restore'):
        return 'Trading pauses while the team is restored'
    return ''


CROWDED = ('The party is full and every Pokémon after the lead is the only one knowing one of its field moves, '
           'so none can go to the PC to make room for a trade')


def crowded(snapshot):
    """Whether a full party has no reserve an automatic trade could deposit for a boxed offer."""
    party = getattr(snapshot, 'party', ())
    return len(party) >= 6 and not reserves(party)


def sealed(snapshot, policy=None):
    """Whether a full party and full PC leave a boxed Pokémon no way to reach the party.

    Gen II has no PC swap, so preparation must deposit a party member first. It may release one safe spare to
    make room (Policy.trade_spare).
    """
    return not room_for(snapshot, policy)(None)


def room_for(snapshot, policy=None):
    """The question whether the boxed Pokémon of a trade key can reach the party (preferences.leaves_room)."""
    counts = getattr(snapshot, 'box_counts', ())
    if not (len(getattr(snapshot, 'party', ())) >= 6 and bool(counts) and all(count >= 20 for count in counts)):
        return lambda key: True
    from .ledger import member
    from .release import _keys
    ask = getattr(policy, 'trade_spare', None)
    spare = ask(snapshot) if ask else None
    first = spare and (_keys(spare)[0] or '?')
    return leaves_room(first, lambda: ask(snapshot, refused=[member(mon) for mon in snapshot.stored if kin(_keys(mon)[0]) == kin(first)]),
                       lambda key: ask(snapshot, (key,)))


def capsule_room(snapshot, data, rated):
    """The question whether the PC can take every party member the Time Capsule refuses while the Pokémon of a (box,
    position) is traded. Preparation deposits them all but the last. It may release what the PC lets go but that one, and
    in a full PC it swaps them for boxed ones the Time Capsule accepts, which takes a free party slot or one place to
    start with (Preparation.make_way)."""
    party = getattr(snapshot, 'party', ())
    refused = min(sum(not compatible(member, data) for member in party), len(party) - 1)
    free, spares = sum(20 - count for count in getattr(snapshot, 'box_counts', ())), [row.entry.slot for row in rated if may_go(row)]
    known = sum(compatible(mon, data) for mon in snapshot.stored) if refused > free else 0

    def room(slot):
        places = free + len(spares) - (slot in spares)
        return refused <= places or (places > 0 or len(party) < 6) and refused <= places + known

    return room


def _enters_capsule(emu, snapshot, mon):
    """Whether the boxed ``mon`` can go through the Time Capsule. It spends no item, so its walk takes a kept one off and
    needs bag room for it."""
    from .ledger import fits, kept_item
    kept = kept_item(emu.data, snapshot, mon)
    return compatible(mon, emu.data) and (kept is None or fits(emu.data, snapshot, kept))


def _given(emu, payload, snapshot):
    """(the boxed slots the PC gives away or None without a rating, the trained ones among them that a friend may
    get, the covered ones that go only where they are better, extra shinies too, the place of each present)."""
    from ..trade.worth import covered_offers, extra_shinies, given, trained_doubles
    from .presents import offered
    if not hasattr(emu.policy, 'pc_rated'):
        return None, frozenset(), frozenset(), {}
    rated = emu.policy.pc_rated(snapshot)
    trained, presents = trained_doubles(rated), offered(emu.policy, rated)
    covered = covered_offers(rated) | extra_shinies(rated)
    free = _free(emu, payload, trained | covered)
    return given(rated) | free | presents.keys(), trained & free, covered & free, presents


def _free(emu, payload, slots):
    """The boxed ``slots`` less those that won a League run and those the bot raises next."""
    from .league import apply as league_wins
    if not slots:
        return slots
    listed = getattr(emu.store, 'jobs', None)
    raised = [job.key for job in (listed.now.job, *listed.ranked) if job is not None and job.key] if listed else []
    return frozenset((mon['box'], mon['position'])
                     for mon in league_wins(payload, emu.store, emu.data)['storage']['pokemon']
                     if (mon['box'], mon['position']) in slots and mon.get('elite_four_wins') == 0
                     and not any(answers(mon, key) for key in raised))


def _kept(mon, stock, asked=None, trained=False, present=False, covered=False):
    """Why one boxed Pokémon stays out of automatic offers, or '' when it is eligible. ``asked`` is the request
    queue (runtime/requests.py), ``trained`` and ``covered`` say that another game may get it though it is trained, a
    covered one though it is shiny too, and ``present`` that it travels on though it is a new arrival
    (trade/presents.py)."""
    preference = mon.get('trade_preference', 'auto')
    if present and preference == FRIEND:
        preference = AUTO
    if mon.get('egg'):
        return 'Eggs are not traded'
    if not mon.get('trade_key') or mon.get('trade_ambiguous'):
        from ..trade.preferences import blocked
        return blocked(mon)
    reason = protected(preference, mon.get('dvs', ()), mon.get('shiny'), extra=covered)
    if reason:
        return reason
    if asked and asked.protects(mon):
        return QUEUED
    if preference == 'offered':
        return ''
    if mon['species'] in stock:
        return 'Kept as a Day Care parent; a bred spare is sent instead'
    from .presents import TRAINED
    if sum(mon.get('stat_exp', ())) >= TRAINED and not (trained or covered):
        return 'Trained partner kept by automatic selection'
    return ''


def _stock(emu, rows):
    from pokecore.gen2.breeding import breeding_stock
    return breeding_stock(emu.data, [mon['species'] for mon in rows if not mon.get('egg')])


def _wanted_here(mon, slot, gives, held):
    """Whether the PC keeps the boxed ``mon`` beside another of its species. ``gives`` is as in _given."""
    return (gives is not None and slot not in gives and held[mon['species']] > 1
            and mon.get('trade_preference') != 'offered')


def offers(emu, payload):
    snapshot = emu.snapshot
    if _paused(emu, snapshot) or crowded(snapshot):
        return []
    fits = room_for(snapshot, emu.policy)
    party = payload.get('party') or []
    stored = (payload.get('storage') or {}).get('pokemon') or []
    held = Counter(mon['species'] for mon in party + stored if not mon.get('egg'))
    stock = _stock(emu, party + stored)
    # The last copy of a species is listed too. The coordinator sends it only for a new Pokédex entry.
    from .ledger import kept_item
    gives, doubles, covered, presents = _given(emu, payload, snapshot)
    room = capsule_room(snapshot, emu.data, emu.policy.pc_rated(snapshot) if hasattr(emu.policy, 'pc_rated') else ())
    result = []
    # A trade of a key shared with a party copy picks the party copy first, and party members stay home.
    party_keys = {mon.get('trade_key') for mon in party} - {None}
    for mon in stored:
        slot = mon['box'], mon['position']
        if (_kept(mon, stock, queue_of(emu.policy), slot in doubles, slot in presents, slot in covered)
                or mon.get('trade_key') in party_keys):
            continue
        if _wanted_here(mon, slot, gives, held):
            continue
        equip = available_trade_item(emu.data, mon['species'], mon.get('held_item', 0), dict(snapshot.items),
                                     held_species={row['species'] for row in party + stored if not row.get('egg')})
        raw = bytes([mon['species'], equip or mon.get('held_item', 0)])
        actual = next(member for member in snapshot.stored if member.box + 1 == mon['box'] and member.position + 1 == mon['position'])
        if kept_item(emu.data, snapshot, actual, trade=True) is not None:
            # The item would leave with the trade, and a plan needs it.
            continue
        result.append({**mon, 'time_capsule_compatible': room((actual.box, actual.position)) and _enters_capsule(emu, snapshot, actual),
                       'last_copy': held[mon['species']] == 1, 'trained': slot in doubles, 'covered': slot in covered,
                       'extra_shiny': slot in covered and bool(mon.get('shiny')), 'present': presents.get(slot, 0),
                       'arrived_dex': evolved_species(raw), 'equip_item': equip, 'cartridge_generation': 2})
    return [row for row in result if fits(row['trade_key'])]


def listings(emu, payload):
    """Every party and boxed Pokémon with its trade setting, for the Trading page. A party row has box 0."""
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
        from ..trade.worth import shipped
        from .release import families
        snapshot, policy = self.emu.snapshot, self.emu.policy
        rated = policy.pc_rated(snapshot) if snapshot is not None and hasattr(policy, 'pc_rated') else None
        return {**payload, 'adventure_id': self.bootstrap.adventure_id, 'player_id': player,
                'generation': self.bootstrap.generation, 'cartridge_generation': 2,
                'offers': offers(self.emu, payload), 'pc': shipped(rated, families(self.emu.data).forms),
                'revision': digest(payload),
                'time_capsule_ready': unlocked(self.emu.snapshot, memory),
                'trade_pause': _paused(self.emu, snapshot),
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
        if paused == LEAGUE_PAUSE:
            # Preparation finishes the League run first, so it only delays a manual trade.
            paused = ''
        reason = (BUSY if holding else
                  'Resume autonomous play in this adventure before trading' if self.emu.paused or self.emu.manual_mode else
                  paused)
        rows = manual_rows(payload, 2, last_party_blocked=True, policy=self.emu.policy)
        fits = room_for(snapshot, self.emu.policy)
        for row in rows:
            if row['location'] == 'box' and not row['blocked'] and not fits(row['trade_key']):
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
        policy = self.emu.policy
        policy.wanted_shinies = wanted_shinies(data, getattr(policy, 'wanted_shinies', frozenset()))
        trace.note(self.emu, 'trade_demand', {'requests': requests, 'supply': supply, 'peers': peers,
                                              'shinies': len(policy.wanted_shinies)})
        self.emu.policy.demand = {int(k): v for k, v in requests.items()}
        self.emu.policy.peer_supply = set(supply)
        self.emu.policy.peers = peers
        merge_partners(self.store, data)
        return {'requests': self.emu.policy.demand}

    def requests_standing(self):
        policy = self.emu.policy
        return bool(policy.demand or getattr(policy, 'peer_supply', None) or getattr(policy, 'peers', 0)
                    or getattr(policy, 'wanted_shinies', None))

    def prepare(self, data):
        record = self.reserve(data, cartridge_generation=2)
        if record['phase'] != 'preparing':
            return record
        tid, selected = record['id'], record['selected_key']
        prepared = begin(self.emu, selected, tid, time_capsule=record.get('time_capsule', False),
                         manual=record.get('manual', False), **keeps(data))
        source = self.prepared_source(tid, prepared)
        if source is None:
            return {**record, 'preparation': prepared}
        path, checksum = self.copy_source(tid, source)
        row = party(self.emu.pb, self.emu.data)[prepared['party_slot']]
        snapshot = read_snapshot(self.emu.pb.memory, self.emu.data, self.emu.frame)
        # The struct bytes give the family key. The nickname tells a twin apart, and the preparation
        # followed a copy picked by its stats to this slot.
        if (not same(individual_key(row), base(selected)) or prepared['party_slot'] >= len(snapshot.party)
                or not answers(mon_view(snapshot.party[prepared['party_slot']], egg_view=True), tagged(selected))):
            raise ValueError('Prepared party member does not match the selected individual')
        if snapshot.map != self.emu.data.map_ids['POKECENTER_2F'] or snapshot.in_battle:
            raise ValueError('Prepared adventure is not in a Pokémon Center')
        self.better_stays(record, snapshot, prepared['party_slot'])
        if prepared.get('original_party'):
            record['time_capsule_original'] = prepared['original_party']
        record.update(phase='prepared', source_name=source.name, source_metadata=self.store.checkpoint_metadata(source),
                      source_center_map=snapshot.map, outgoing_display=display(row, self.emu.data),
                      source={'adventure_id': self.bootstrap.adventure_id, 'rom_path': self.runtime.settings.rom_path,
                              'game_data_dir': self.runtime.settings.game_data_dir,
                              'checkpoint_path': str(path), 'cartridge_save_path': None,
                              'checkpoint_sha256': checksum,
                              'party_slot': prepared['party_slot'], 'selected_key': selected},
                      outgoing={key: value.hex() for key, value in row.items()})
        from .league import export
        sent = mon_view(snapshot.party[prepared['party_slot']], egg_view=True)
        record['outgoing_league_record'] = export(self.store, self.emu.data, sent, snapshot)
        return _save(self.store, record)

    def held_snapshot(self):
        return read_snapshot(self.emu.pb.memory, self.emu.data, self.emu.frame)

    def incoming_record(self, record, data):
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
        view = mon_view(mon, egg_view=True)
        record['incoming_key'] = friends.name(view)
        record['incoming_league_record'] = validate(league, self.emu.data, view)
        return {**view, 'dex': mon.species, 'arrived_dex': evolved_species(incoming['struct'])}

    def verify_result(self, record, result, state, save, incoming):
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
