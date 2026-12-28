"""Observed Gen II activity and collection trends in the shared statistics schema."""
import time

from ..statistics import Tracker, battle_gauges


def collection(snapshot):
    """The collection gauges, from the party and every box, Eggs left out."""
    from pokecore.gen2.battle_power import battle_power, reference_types, type_powers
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


class Statistics(Tracker):
    def __init__(self, store, clock=None):
        super().__init__(store, generation=2)
        self.clock = clock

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
        if self.read_gauges(snapshot, collection, now):
            self.flush(snapshot, now)

    def flush(self, snapshot, now=None):
        if snapshot is None or not snapshot.started or self.value['started_at'] is None:
            return
        now = time.time() if now is None else now
        captures = self.store.read('capture-statistics-v1') or {}
        steps = (self.store.read('cartridge-steps-v1') or {}).get('total', 0)
        value = {**self.value, 'counters': {**self.value['counters'], 'steps': steps}}
        self.save(value, captures.get('total', 0), now, 'Johto Marathon')
