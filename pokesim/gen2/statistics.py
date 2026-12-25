"""Observed Gen II activity and collection trends in the shared statistics schema."""
import time

from ..state import kv, tracking

KEY = 'adventure-statistics-v1'
INTERVAL = 30


def collection(snapshot):
    """The collection gauges, from the party and every box. An Egg is not a Pokémon held yet.

    Battle Power is rated from the cartridge data the snapshot was read with."""
    from pokecore.gen2.battle_power import battle_power, reference_types, type_powers
    from ..statistics import battle_gauges
    rows = [mon for mon in snapshot.party + snapshot.stored if not mon.egg]
    powers = sorted((sum(mon.stats) for mon in rows), reverse=True)
    data, rated = getattr(snapshot, 'data', None), []
    for mon in rows if getattr(data, 'species', None) else ():
        rating = {'species': mon.species, 'level': mon.level, 'dvs': mon.dvs, 'stat_exp': mon.stat_exp,
                  'moves': mon.moves, 'friendship': mon.friendship}
        if (power := battle_power(rating, data)) is not None:
            rated.append((power, type_powers(rating, data)))
    names = [data.type_names.get(kind, str(kind)) for kind in reference_types(data)] if rated else []
    return {**battle_gauges(rated, names),
            'held': len(rows), 'collection_power': sum(powers), 'strongest_six_power': sum(powers[:6]),
            'average_power': round(sum(powers) / len(rows), 1) if rows else None,
            'average_dv': round(sum(sum(mon.dvs) * 100 / 75 for mon in rows) / len(rows), 1) if rows else None,
            'average_level': round(sum(mon.level for mon in rows) / len(rows), 1) if rows else None,
            'high_quality_held': sum(sum(mon.dvs) >= 60 for mon in rows)}


class Statistics:
    def __init__(self, store, clock=None):
        from ..adventure_records import RecordTracker
        from ..statistics import GAUGES
        self.store = store
        # First achievements, timed on the app play clock like Gen I.
        self.records = RecordTracker(store, generation=2)
        self.clock = clock
        self.value = store.get(KEY) or {'started_at': None, 'counters': dict.fromkeys(
            ('steps', 'battles', 'damage_dealt', 'damage_taken', 'active_frames'), 0)}
        current = self.value.get('current') or {}
        self.gauges = {key: current[key] for key in GAUGES if key in current} or None
        self.previous = self.candidate = None
        self.last_flush = self.last_collection = 0
        from ..money_flow import MoneyFlow
        self.money = MoneyFlow()

    def observe(self, snapshot):
        if not snapshot.started or not snapshot.valid or self.store.read('trade_hold'):
            self.previous = self.candidate = None
            self.money.reset()
            return
        now = time.time()
        if self.value['started_at'] is None:
            self.value['started_at'] = now
        self.records.observe(snapshot, self.clock() if self.clock else None, now=now)
        before, counters = self.previous, self.value['counters']
        if before and 0 < snapshot.frame - before.frame <= 120:
            counters['active_frames'] += snapshot.frame - before.frame
            self.money.observe(self.value, before, snapshot, now)
            if snapshot.in_battle and not before.in_battle:
                counters['battles'] += 1
            if snapshot.in_battle and snapshot.in_battle == before.in_battle:
                if (snapshot.enemy_species, snapshot.enemy_level, snapshot.enemy_max_hp) == (
                        before.enemy_species, before.enemy_level, before.enemy_max_hp):
                    counters['damage_dealt'] += max(0, before.enemy_hp - snapshot.enemy_hp)
                for old, mon in zip(before.party, snapshot.party):
                    if (old.species, old.trainer_id, old.dvs) == (mon.species, mon.trainer_id, mon.dvs):
                        counters['damage_taken'] += max(0, old.hp - mon.hp)
        self.previous = snapshot
        if now - self.last_collection >= INTERVAL or self.gauges is None:
            # Two matching observations avoid reporting a half-written PC transfer, as in Gen I.
            candidate = collection(snapshot)
            if candidate == self.candidate:
                self.gauges = candidate
                self.last_collection = now
            self.candidate = candidate
        if self.gauges is None or now - self.last_flush < INTERVAL:
            return
        self.flush(snapshot, now)

    def flush(self, snapshot, now=None):
        from ..statistics import compact, marathons
        if snapshot is None or not snapshot.started or self.value['started_at'] is None:
            return
        now = time.time() if now is None else now
        captures = self.store.read('capture-statistics-v1') or {}
        self.value['counters']['steps'] = (self.store.read('cartridge-steps-v1') or {}).get('total', 0)
        current = {**self.value['counters'], **(self.gauges or {}),
                   'recorded_hours': round(self.value['counters']['active_frames'] / 216000, 3),
                   'captures': captures.get('total', 0)}
        with self.store.transaction() as db:
            # Johto Marathons finished, from the journal as in Gen I.
            current['marathons'] = marathons(db, 'Johto Marathon')
            self.value.setdefault('baseline', {'ts': now, **current})
            self.value.update(current=current, updated_at=now)
            tracking.add_history(db, now, current)
            compact(db, self.value, now)
            kv.put(db, KEY, self.value)
        self.last_flush = now
