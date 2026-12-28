"""Durable adventure totals and compact collection trends."""
from dataclasses import asdict
import time

from .state import kv, tracking


KEY = 'adventure-statistics-v1'
INTERVAL = 30
DAY = 86400
COUNTERS = ('steps', 'battles', 'damage_dealt', 'damage_taken', 'active_frames')
GAUGES = ('held', 'collection_power', 'strongest_six_power', 'average_power',
          'average_dv', 'average_level', 'high_quality_held',
          'strongest_six_battle_power', 'best_thirty_battle_power', 'type_power')
# How many the Battle Power line sums. It keeps moving once the strongest six are done.
BEST = 30
MOMENTS = 5


def moments(rows, cutoff):
    """The MOMENTS most important ``rows`` since ``cutoff``, newest first."""
    chosen = sorted((row for row in rows if row['ts'] >= cutoff),
                    key=lambda row: (row['priority'], row['ts']), reverse=True)[:MOMENTS]
    return [{key: row[key] for key in ('id', 'ts', 'type', 'title', 'species_dex')}
            for row in sorted(chosen, key=lambda row: row['ts'], reverse=True)]


def marathons(db, course='Kanto Marathon'):
    """Counted from the journal, which outlasts checkpoint restores."""
    title = 'Johto Marathon finished!' if course == 'Johto Marathon' else 'Kanto Marathon finished!'
    return tracking.marathons(db, title)


def battle_gauges(rated, names):
    """``rated`` holds (Battle Power, typed powers) of each Pokémon that can be rated, and ``names`` the types
    in typed-power order. A typed power is the Battle Power against that one type alone.
    """
    powers = sorted((power for power, _ in rated), reverse=True)
    return {'strongest_six_battle_power': sum(powers[:6]) if powers else None,
            'best_thirty_battle_power': sum(powers[:BEST]) if powers else None,
            'type_power': {name: max(typed[index] for _, typed in rated)
                           for index, name in enumerate(names)} if rated else None}


def collection(snapshot):
    from .battle_power import REFERENCE_TYPES, battle_power, type_powers
    from .pokemon import TYPES, dv_rating, stored_strength
    daycare = getattr(snapshot, 'daycare', None)
    # Held counts and Battle Power leave out the Day Care, as the page does. Sums and averages count it.
    stored = [asdict(mon) for mon in snapshot.party] + snapshot.storage_entries()
    rows = stored + ([asdict(daycare)] if daycare else [])
    powers = [stored_strength(mon)['power'] for mon in rows]
    dvs = [dv_rating(mon)['dv_percent'] for mon in rows]
    stars = [dv_rating(mon)['dv_stars'] for mon in stored]
    complete = all(power is not None for power in powers)
    rated = [(power, type_powers(mon)) for mon in stored if (power := battle_power(mon)) is not None]
    return {
        **battle_gauges(rated, [TYPES[kind] for kind in REFERENCE_TYPES]),
        'held': len(stored),
        'collection_power': sum(powers) if complete else None,
        'strongest_six_power': sum(sorted(powers, reverse=True)[:6]) if complete else None,
        'average_power': round(sum(powers) / len(rows), 1) if rows and complete else None,
        'average_dv': round(sum(dvs) / len(rows), 1) if rows and all(v is not None for v in dvs) else None,
        'average_level': round(sum(mon['level'] for mon in rows) / len(rows), 1) if rows else None,
        'high_quality_held': sum(count >= 3 for count in stars) if None not in stars else None,
    }


def compact(db, value, now):
    """Thin old history once a day, inside the caller's transaction."""
    if int(now // DAY) == value.get('compacted_day'):
        return
    # Hourly rows for 30 days, then one per day forever.
    tracking.thin_history(db, now - 30 * DAY, DAY)
    value['compacted_day'] = int(now // DAY)


def status(store):
    with store.reading() as db:
        value = kv.get(db, KEY, {})
        rows = tracking.history(db, 599)
        baseline = value.get('baseline')
        if baseline and rows and baseline['ts'] < rows[0]['ts']:
            rows.insert(0, baseline)
        return {'started_at': value.get('started_at'), 'updated_at': value.get('updated_at'),
                'current': value.get('current', {}), 'history': rows}


class Tracker:
    """The counters and collection gauges of one adventure, kept the same way in both generations."""

    def __init__(self, store, generation=1):
        from .adventure_records import RecordTracker
        from .money_flow import MoneyFlow
        self.store = store
        self.records = RecordTracker(store, generation=generation)
        self.money = MoneyFlow()
        self.value = store.get(KEY) or {'started_at': None, 'current': {}, 'counters': dict.fromkeys(COUNTERS, 0)}
        current = self.value.get('current') or {}
        self.gauges = {key: current[key] for key in GAUGES if key in current} or None
        self.previous = self.candidate = None
        self.last_collection = self.last_flush = 0

    def read_gauges(self, snapshot, collection, now):
        """Read the gauges with ``collection`` when they are due. Returns whether a flush is due."""
        if now - self.last_collection >= INTERVAL or self.gauges is None:
            # Two matching observations avoid reporting a half-written PC transfer.
            candidate = collection(snapshot)
            if candidate == self.candidate:
                self.gauges = candidate
                self.last_collection = now
            self.candidate = candidate
        return self.gauges is not None and now - self.last_flush >= INTERVAL

    def save(self, value, captures, now, course):
        """Store ``value`` with a history row. The tracker keeps its old value when the store refuses."""
        current = {**value['counters'], **(self.gauges or {}),
                   'recorded_hours': round(value['counters']['active_frames'] / 216000, 3), 'captures': captures}
        with self.store.transaction() as db:
            current['marathons'] = marathons(db, course)
            value.setdefault('baseline', {'ts': now, **current})
            value.update(current=current, updated_at=now)
            tracking.add_history(db, now, current)
            compact(db, value, now)
            kv.put(db, KEY, value)
        self.value = value
        self.last_flush = now


class StatisticsTracker(Tracker):
    def __init__(self, store):
        super().__init__(store)
        self.enemy = None

    def reset_baseline(self):
        self.previous = self.enemy = self.candidate = None
        self.records.previous = None
        self.money.reset()
        self.last_collection = 0

    def observe(self, snapshot, memory=None, *, now=None, clock=None):
        from .screen import W_ENEMY_HP, W_ENEMY_MAX_HP, W_PLAYER_MON_NUMBER
        now = time.time() if now is None else now
        if not snapshot.valid or not snapshot.started or self.store.read('trade_hold'):
            self.reset_baseline()
            return
        if self.value['started_at'] is None:
            self.value['started_at'] = now
        self.records.observe(snapshot, clock, now=now)
        previous = self.previous
        counters = self.value['counters']
        continuous = previous is not None and 0 < snapshot.frame - previous.frame <= 120
        if continuous:
            counters['active_frames'] += snapshot.frame - previous.frame
            self.money.observe(self.value, previous, snapshot, now)
            walking = (not snapshot.in_battle and not previous.in_battle
                       and not snapshot.start_menu and not previous.start_menu
                       and snapshot.map == previous.map)
            if walking and abs(snapshot.x - previous.x) + abs(snapshot.y - previous.y) == 1:
                counters['steps'] += 1
            if snapshot.in_battle in (1, 2) and not previous.in_battle:
                counters['battles'] += 1
            if snapshot.in_battle in (1, 2) and snapshot.in_battle == previous.in_battle:
                # Switching, healing and box writes are not damage.
                for before, after in zip(previous.party, snapshot.party):
                    identity = lambda mon: (mon.species, mon.nick, mon.trainer_id, mon.dvs, mon.max_hp)
                    if identity(before) == identity(after):
                        counters['damage_taken'] += max(0, before.hp - after.hp)
        enemy = None
        if memory is not None and snapshot.in_battle in (1, 2):
            hp = memory[W_ENEMY_HP] * 256 + memory[W_ENEMY_HP + 1]
            maximum = memory[W_ENEMY_MAX_HP] * 256 + memory[W_ENEMY_MAX_HP + 1]
            if 0 <= hp <= maximum <= 999 and maximum:
                token = (snapshot.in_battle, snapshot.opponent, snapshot.enemy_species,
                         snapshot.enemy_level, maximum, memory[W_PLAYER_MON_NUMBER])
                enemy = (token, hp)
                if continuous and self.enemy and self.enemy[0] == token:
                    counters['damage_dealt'] += max(0, self.enemy[1] - hp)
        self.previous, self.enemy = snapshot, enemy
        if self.read_gauges(snapshot, collection, now):
            self.flush(now=now)

    def flush(self, *, now=None):
        if self.value['started_at'] is None:
            return
        now = time.time() if now is None else now
        from .catches import status as catches
        captures = catches(self.store)
        value = {**self.value, 'counters': dict(self.value['counters'])}
        total = captures['total']
        previous = value.get('capture_baseline', 0)
        value['captures'] = value.get('captures', 0) + (total - previous if total >= previous else total)
        value['capture_baseline'] = total
        self.save(value, value['captures'] if captures['available'] else None, now, 'Kanto Marathon')


def change(end, start, index):
    return end[index] - start[index] if (
        end and start and end[index] is not None and start[index] is not None) else None


def recent(store, *, now=None, since=None, generation=1):
    """``since`` adds a ``last`` window from that time, the reader's last visit, which is never stored.

    ``previous`` holds the same figures over the window just before. A figure is None unless its record
    covers that whole window, so a full window is never compared with part of one.
    """
    from .catches import status as catches_status
    from .shiny import status as shiny_status
    from .state import journal
    now = time.time() if now is None else now
    catches = catches_status(store)
    shinies = shiny_status(store, generation)
    shiny_start = shinies['started_at'] if shinies['available'] else None
    periods = {}
    windows = [('day', DAY), ('week', 7 * DAY), ('month', 30 * DAY)] + (
        [('last', max(0, now - since))] if since is not None else [])
    with store.reading() as db:
        receipts = tracking.has_capture_receipts(db)
        unknown_gifts = bool(receipts and tracking.undated_gifts(db))
        latest = tracking.latest_progress(db)
        newest = journal.newest_highlights(db, now - max(seconds for _, seconds in windows))
        # (row, (from, to)), all counted in one pass below.
        catch_spans = []
        for key, seconds in windows:
            cutoff = now - seconds
            first = tracking.progress_from(db, cutoff)
            prior = tracking.progress_until(db, cutoff)
            baseline = prior or first
            capture_since = max(cutoff, catches.get('started_at') or now)
            counted = receipts and catches['available']
            result = {'since': cutoff, 'until': now, 'catches': None, 'catches_since': capture_since,
                      'progress_since': max(cutoff, baseline[0]) if baseline else None, 'undated_gifts': unknown_gifts,
                      'shinies': tracking.shinies_between(db, generation, cutoff, now) if shiny_start else None}
            if counted:
                catch_spans.append((result, (capture_since, now)))
            for index, metric in enumerate(('league', 'registered', 'level100'), 1):
                result[metric] = change(latest, baseline, index)
            result['partial'] = (unknown_gifts or not prior or catches.get('started_at') is None or capture_since > cutoff)
            result['moments'] = moments(newest, cutoff)
            if key != 'last':
                start = cutoff - seconds
                earlier = tracking.progress_until(db, start)
                result['previous'] = {
                    'since': start, 'until': cutoff,
                    'catches': None,
                    'shinies': tracking.shinies_between(db, generation, start, cutoff) if (
                        shiny_start and shiny_start <= start) else None,
                    **{metric: change(prior, earlier, index)
                       for index, metric in enumerate(('league', 'registered', 'level100'), 1)}}
                if counted and not unknown_gifts and (catches.get('started_at') or now) <= start:
                    catch_spans.append((result['previous'], (start, cutoff)))
            periods[key] = result
        # Gift backfills carry an import timestamp, so captures_in uses the original event date.
        counts = tracking.captures_in(db, [span for _, span in catch_spans])
        for (row, _), count in zip(catch_spans, counts):
            row['catches'] = count
    return periods


def running_hunt(store, species_name, place_name):
    """The hunt the last decision ran (progress_events.GoalWatch), or None.

    ``encounters`` counts every wild battle of the hunt and ``target`` the ones that met its target. Both are
    None when the counts from before the hunt could not be read. ``kind`` is 'catch', 'better' or 'shiny'.
    ``seconds`` is game time from the hunt's start or a later worker restart.
    """
    from .progress_events import frame
    watch = getattr(store, 'goal_watch', None)
    # A decision and a restart change the hunt, its base and the rows under this lock.
    with store.reading():
        key, target, start, method, base = (getattr(watch, name, None) for name in ('key', 'hunt', 'start', 'method', 'base'))
        if not key or not target or not watch.hunting:
            return None
        if base and None in base:
            encounters = met = None
        else:
            encounters, met = watch.counted(store, key)
            if base:
                encounters, met = encounters - base[0], met - base[1]
    species, place, _, aim = (*target, None, None, None)[:4]
    now = frame(store)
    return {'species': species, 'name': species_name(species) if species else None, 'kind': aim or 'catch',
            'place': place_name(place) if place is not None else None,
            'method': method.replace('_', ' ') if isinstance(method, str) else None,
            'encounters': encounters, 'target': met,
            'seconds': (now - start) // 60 if now is not None and start is not None and now >= start else None}


def overview(state, records, steps):
    game = state.get('game') or {}
    rows = [mon for mon in game.get('party', []) + (game.get('storage') or {}).get('pokemon', []) if not mon.get('egg')]
    return {'play_clock': state.get('play_clock'), 'league_wins': league_wins(state),
            'held': len(rows) if game else None, 'areas': state.get('areas_discovered'),
            'money': game.get('money'), 'steps': steps.get('steps') if steps.get('available') else None,
            'steps_since': steps.get('started_at'), 'perfect_held': records['milestones']['perfect_held']}


def league_wins(state):
    return (state.get('league_rewards') or {}).get('wins', (state.get('game') or {}).get('hall_of_fame_count'))


def comparison(state, gen2):
    """The figures compared across adventures, or None until the game has been read. Kept in the stored
    summary, so no other adventure has to be opened."""
    from .shiny import is_shiny
    game = state.get('game') or {}
    if not isinstance(game.get('owned'), int):
        return None
    shiny = (lambda mon: bool(mon.get('shiny'))) if gen2 else is_shiny
    held = game.get('party', []) + (game.get('storage') or {}).get('pokemon', [])
    return {'registered': game['owned'], 'dex_total': game.get('dex_total') or (251 if gen2 else 151),
            'shinies_held': sum(shiny(mon) for mon in held if not mon.get('egg')), 'league_wins': league_wins(state)}


SHOWN = 3
# Five DVs of 15, derived HP included.
PERFECT = 75


def highlights(game, scores=None, species=None):
    """The defaults are Gen I's scorers and species. Gen II passes its own."""
    from urllib.parse import urlencode
    if scores is None:
        from .battle_power import battle_power
        from .pokemon import dv_rating
        scores = (battle_power, lambda mon: dv_rating(mon)['dv_total'])
    if species is None:
        from .strategy_data import SPECIES as species
    rows = held(game)

    def entry(mon, value=None):
        return held_entry(mon, species, value)
    result = {'level100': sum(mon.get('level') == 100 for mon in rows) if game else None}
    for (key, sort), score in zip([('battle', 'battle_power'), ('dvs', 'dvs')], scores):
        known = [(score(mon), mon) for mon in rows if mon.get('species') in species]
        eligible = sorted(((value, mon) for value, mon in known if value is not None), key=lambda row: row[0], reverse=True)
        if key == 'battle':
            result['strongest'] = [entry(mon, value) for value, mon in eligible[:SHOWN]]
        else:
            perfect = sorted((mon for value, mon in eligible if value == PERFECT), key=lambda mon: mon.get('level') or 0, reverse=True)
            result['perfect'] = [entry(mon) for mon in perfect[:SHOWN]]
            result['perfect_count'] = len(perfect)
        if not eligible:
            result[key] = None
            continue
        value, mon = eligible[0]
        result[key] = {**entry(mon, value), 'partial': len(eligible) < len(rows),
                       'url': 'pc?' + urlencode({'scope': 'all', 'q': f'#{entry(mon)["dex"]}', 'sort': sort, 'order': 'desc'})}
    return result


def held(game):
    return [mon for mon in (game or {}).get('party', []) + ((game or {}).get('storage') or {}).get('pokemon', [])
            if not mon.get('egg')]


def held_entry(mon, species, value=None):
    dex = species[mon['species']]['dex']
    return {'name': mon.get('nick') or mon.get('name') or f'#{dex}', 'species': mon.get('name'), 'dex': dex,
            'level': mon.get('level'), 'value': value, 'box': mon.get('box')}


# The most a move can score: full accuracy is 255 in 256.
CAP = 99.6
WEAKEST = 3


def type_view(game, outcomes, powers, names, species):
    """The Stats page's type table, or None while nothing held can be rated.

    ``outcomes(mon)`` gives percent of HP per turn and ``powers(mon)`` the typed power against each type, in
    the order of ``names()``. Both are None when the Pokémon cannot be rated.
    """
    rows = [mon for mon in held(game) if mon.get('species') in species]
    rated = [(mon, (value, powers(mon))) for mon in rows if (value := outcomes(mon)) is not None]
    if not rated:
        return None
    types = []
    for index, name in enumerate(names()):
        mon, (hits, typed) = max(rated, key=lambda row: (row[1][1][index], row[1][0][index]))
        types.append({'type': name, 'power': typed[index], 'holder': held_entry(mon, species, typed[index]),
                      'best_percent': round(hits[index], 1),
                      'at_cap': sum(round(values[index], 1) >= CAP for _, (values, _) in rated)})
    return {'types': types, 'weakest': weakest_types(types), 'partial': len(rated) < len(rows)}


def weakest_types(types):
    """A tie across the cut names none of the tied types, so none is picked arbitrarily."""
    rank = sorted(types, key=lambda row: (row['power'], row['best_percent']))
    named = rank[:WEAKEST]
    if len(rank) > WEAKEST:
        cut = (rank[WEAKEST]['power'], rank[WEAKEST]['best_percent'])
        named = [row for row in named if (row['power'], row['best_percent']) != cut]
    return [row['type'] for row in named]
