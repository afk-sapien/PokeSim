"""Durable captures and collection achievements for the 251-species cartridges."""
from collections import Counter
import hashlib
import time

from .. import progress_events, shiny
from ..state import kv, tracking
from pokecore.gen2.hooks import capture_hooks, contest_hook, encounter_hook, hatch_hook
from pokecore.gen2.ram import Memory
from pokecore.gen2.state import current_item

CAPTURES = 'capture-statistics-v1'
MILESTONES = 'pokedex-milestones-v1'
EGG = 0xFD
LEVEL_BALL = 159


def empty_goals():
    return {'level_100': [], 'perfect_species': [], 'high_quality_species': [],
            'perfect_groups': {}, 'perfect_catches': 0}


def wild_battle(store, data, pb):
    """Count the wild battle opening on ``pb`` for the running goal and return (species, DV bytes), or None when
    it is no encounter. Battle types 2 and 3 are the debug battle and the catching tutorial."""
    mem = Memory(pb.memory, data)
    species = mem.byte('wEnemyMonSpecies')
    if not 1 <= species <= 251 or mem.byte('wBattleMode') != 1 or mem.byte('wBattleType') in (2, 3):
        return None
    dvs = mem.read('wEnemyMonDVs', 2)
    progress_events.encounter(store, species)
    return species, dvs


def hear_wild_battles(pb, store, data):
    """Count wild battles for a run that keeps no capture ledger (gen2/adapter.py)."""
    pb.hook_register(*encounter_hook(pb.memory, data), lambda pb: wild_battle(store, data, pb), pb)


def data_cache(data, name):
    """A cache kept on the game data itself. One keyed by the data would keep alive every copy a Gen I worker
    loads for a Time Capsule trade."""
    return vars(data).setdefault(name, {})


def ancestors(data, species):
    cache = data_cache(data, '_ancestors')
    if species not in cache:
        family = {species}
        while True:
            parents = {sid for sid, row in data.species.items()
                       if any(evo['species'] in family for evo in row['evolutions'])}
            if parents <= family:
                break
            family.update(parents)
        cache[species] = frozenset(family)
    return cache[species]


def level_credit(data, species):
    return {species} if data.species[species]['evolutions'] else ancestors(data, species)


def new_ledger(complete_history):
    """``complete_history`` says the ledger starts with the game, so it counts every capture."""
    return {'counts': {}, 'total': 0, 'started_at': time.time(), 'complete_history': complete_history,
            'available': True}


def count_capture(db, species):
    """Must run inside the transaction that kept the capture's receipt, or a reload counts it twice."""
    value = kv.get(db, CAPTURES)
    value['counts'][str(species)] = value['counts'].get(str(species), 0) + 1
    value['total'] += 1
    kv.update(db, CAPTURES, value)


class Tracker:
    def __init__(self, store, data, *, fresh):
        self.store, self.data = store, data
        self.candidate = self.confirmed = None
        # The party and boxes ``confirmed`` was last read from. The same two objects need no second read.
        self.read_from = (None, None)
        # Catches the hook saw since the start, so a battle can tell whether it ended in one.
        self.caught = 0
        # The species a Level Ball caught, until the journal took it.
        self.level_ball = None
        with store.transaction() as db:
            kv.add(db, CAPTURES, new_ledger(fresh))
            shiny.start(db, 2, available=True, fresh=fresh)

    def attach(self, pb):
        for bank, address in capture_hooks(pb.memory, self.data):
            pb.hook_register(bank, address, self.captured, pb)
        pb.hook_register(*encounter_hook(pb.memory, self.data), self.encountered, pb)
        pb.hook_register(*contest_hook(pb.memory, self.data), self.contest_caught, pb)
        pb.hook_register(*contest_keep_hook(pb.memory, self.data), self.contest_kept, pb)
        pb.hook_register(*hatch_hook(pb.memory, self.data), self.hatching, pb)

    def hatching(self, pb):
        """Count each shiny Egg about to hatch as acquired.

        HatchEggs hatches every party Egg whose cycle count (the happiness byte) is zero. The fingerprint is the
        RAM at this call plus the slot, so a reload that replays it counts nothing.
        """
        mem = Memory(pb.memory, self.data)
        species = mem.read('wPartySpecies', 6)
        hatching = []
        for slot, kind in enumerate(species):
            if kind == 0xFF:
                break
            raw = mem.read('wPartyMons', 48, slot * 48)
            if kind == EGG and not raw[27] and 1 <= raw[0] <= 251 and shiny.shiny_bytes(raw[21:23]):
                hatching.append((slot, raw[0]))
        if not hatching:
            return
        ram = hashlib.sha256(bytes(pb.memory[0xC000:0xE000])).hexdigest()
        with self.store.hook_transaction('Gen II hatch') as db:
            for slot, dex in hatching:
                shiny.record(db, 'acquired', f'hatch:{slot}:{ram}', dex, generation=2)

    def encountered(self, pb):
        if (opened := wild_battle(self.store, self.data, pb)) is None:
            return
        species, dvs = opened
        if not shiny.shiny_bytes(dvs):
            return
        fingerprint = hashlib.sha256(bytes(pb.memory[0xC000:0xE000])).hexdigest()
        with self.store.hook_transaction('Gen II shiny') as db:
            shiny.record(db, 'seen', fingerprint, species, generation=2)

    def contest_caught(self, pb):
        """Count a shiny Bug-Catching Contest catch (battle type 6) as acquired."""
        mem = Memory(pb.memory, self.data)
        species = mem.byte('wEnemyMonSpecies')
        if (not 1 <= species <= 251 or mem.byte('wBattleMode') != 1 or mem.byte('wBattleType') != 6
                or not shiny.shiny_bytes(mem.read('wEnemyMonDVs', 2))):
            return
        fingerprint = hashlib.sha256(bytes(pb.memory[0xC000:0xE000])).hexdigest()
        with self.store.hook_transaction('Gen II contest shiny') as db:
            shiny.record(db, 'acquired', fingerprint, species, generation=2)

    def contest_kept(self, pb):
        """Count the Pokémon the player held at the end of the contest as caught. Catches let go for a later one
        never reach this point.
        """
        species = Memory(pb.memory, self.data).byte('wContestMonSpecies')
        if not 1 <= species <= 251:
            return
        fingerprint = 'contest:' + hashlib.sha256(bytes(pb.memory[0xC000:0xE000])).hexdigest()
        with self.store.hook_transaction('Gen II contest keep') as db:
            if not tracking.add_capture(db, fingerprint, species, time.time()):
                return
            progress_events.record(db, 'catch', frame=progress_events.frame(self.store), species=species)
            from ..activity_ledger import increment
            increment(db, 'caught', species)
            count_capture(db, species)

    def captured(self, pb):
        mem = Memory(pb.memory, self.data)
        species = mem.byte('wWildMon')
        if not 1 <= species <= 251 or mem.byte('wBattleMode') != 1 or mem.byte('wBattleType') in (2, 3, 6):
            return
        self.caught = getattr(self, 'caught', 0) + 1
        fingerprint = hashlib.sha256(bytes(pb.memory[0xC000:0xE000])).hexdigest()
        # The capture routine has already restored a transformed Ditto's own DVs here.
        dvs = mem.read('wEnemyMonDVs', 2)
        perfect = dvs == b'\xff\xff'
        with self.store.hook_transaction('Gen II catch') as db:
            if not tracking.add_capture(db, fingerprint, species, time.time()):
                return
            if current_item(pb.memory, self.data.game) == LEVEL_BALL:
                self.level_ball = species
            trainer = mem.word('wPlayerID') if 'wPlayerID' in self.data.symbols else None
            identity = progress_events.identity(trainer, dvs, species)
            progress_events.record(db, 'catch', frame=progress_events.frame(self.store), species=species,
                                   identity=identity)
            progress_events.improved(self.store, db, species, dvs, identity)
            from ..activity_ledger import increment
            increment(db, 'caught', species)
            from .returns import consume
            consume(db, species)
            count_capture(db, species)
            if shiny.shiny_bytes(dvs):
                shiny.record(db, 'acquired', fingerprint, species, generation=2)
            if perfect:
                goals = {**empty_goals(), **kv.get(db, MILESTONES, {})}
                goals['perfect_catches'] += 1
                goals['perfect_species'] = sorted(set(goals['perfect_species']) | {species})
                kv.put(db, MILESTONES, goals)

    def observe(self, snapshot):
        if not snapshot.valid or not snapshot.started or self.store.read('trade_hold'):
            self.candidate = None
            return
        if snapshot.party is self.read_from[0] and snapshot.stored is self.read_from[1]:
            return
        rows = snapshot.party + snapshot.stored
        token = tuple((mon.species, mon.level, mon.dvs, mon.trainer_id, mon.egg) for mon in rows)
        if token == self.confirmed:
            self.read_from = snapshot.party, snapshot.stored
            return
        if token != self.candidate:
            self.candidate = token
            return
        goals = {**empty_goals(), **(self.store.get(MILESTONES) or {})}
        maxed, perfect, quality = (set(goals[key]) for key in ('level_100', 'perfect_species', 'high_quality_species'))
        groups = Counter()
        for mon in rows:
            if mon.egg:
                continue
            if mon.level == 100:
                maxed.update(level_credit(self.data, mon.species))
            if sum(mon.dvs) >= 60:
                quality.add(mon.species)
            if sum(mon.dvs) == 75:
                perfect.add(mon.species)
                groups[f'{mon.trainer_id}:{min(ancestors(self.data, mon.species))}'] += 1
        for group, count in groups.items():
            goals['perfect_groups'][group] = max(count, goals['perfect_groups'].get(group, 0))
        goals.update(level_100=sorted(maxed), perfect_species=sorted(perfect), high_quality_species=sorted(quality))
        from .. import progress
        with self.store.transaction() as db:
            kv.put(db, MILESTONES, goals)
            progress.goals_changed(db, time.time())
        self.confirmed = token
        self.read_from = snapshot.party, snapshot.stored


def contest_keep_hook(memory, data):
    """(bank, address) of CheckPartyFullAfterContest, checked against its opening
    ``ld a, [wContestMonSpecies] / and a / jp z``. ValueError on a mismatch."""
    bank, address = data.symbols['CheckPartyFullAfterContest']
    species = data.symbols['wContestMonSpecies'][1]
    signature = bytes((0xFA, species & 0xFF, species >> 8, 0xA7, 0xCA))
    if bytes(memory[bank, address:address + len(signature)]) != signature:
        raise ValueError('Gen II contest keep signature mismatch')
    return bank, address


def record_gift(db, event_id, species, *, frame=None):
    """Count a committed custom gift toward Total caught, once per journal entry."""
    if (not kv.exists(db, CAPTURES) or not 1 <= species <= 251
            or not tracking.add_capture(db, f'gift-event:{event_id}', species, time.time())):
        return
    progress_events.record(db, 'receive', frame=frame, species=species)
    count_capture(db, species)


def apply(payload, store, data=None):
    goals = {**empty_goals(), **(store.get(MILESTONES) or {})}
    groups = goals.pop('perfect_groups')
    held = [mon for mon in payload['party'] + (payload.get('storage') or {}).get('pokemon', []) if not mon.get('egg')]
    goals.update(perfect_found=max(goals['perfect_catches'], sum(groups.values())), perfect_count_is_minimum=True,
                 perfect_held=sum(mon.get('dv_total') == 75 for mon in held),
                 three_star_held=sum(mon.get('dv_stars') == 3 for mon in held))
    # A species counts as shiny when acquired or held now, and final evolutions credit earlier forms.
    shinies = shiny.status(store, 2)
    shinies['held'] = sum(bool(mon.get('shiny')) for mon in held)
    shinies['held_species'] = sorted({mon['dex'] for mon in held if mon.get('shiny') and mon.get('dex')})
    found = set(shinies['acquired_species']) | set(shinies['held_species'])
    shinies['collection_species'] = sorted({dex for species in found
                                            for dex in (level_credit(data, species) if data else {species})})
    return {**payload, 'milestones': goals, 'catches': store.get(CAPTURES) or {'available': False}, 'shiny': shinies}
