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
# The Battle Power line sums the strongest this many held, which keeps moving once the strongest six are done.
BEST = 30
# Recent progress names at most this many journal.HIGHLIGHT_TYPES entries, one beside each period total.
# The window's League wins are counted in the totals instead.
MOMENTS = 5


def moments(rows, cutoff):
    """Up to MOMENTS of ``rows`` dated ``cutoff`` or later, the highest priority first and then the newest,
    shown newest first. ``rows`` holds one entry of each type, so no two are of a kind."""
    chosen = sorted((row for row in rows if row['ts'] >= cutoff),
                    key=lambda row: (row['priority'], row['ts']), reverse=True)[:MOMENTS]
    return [{key: row[key] for key in ('id', 'ts', 'type', 'title', 'species_dex')}
            for row in sorted(chosen, key=lambda row: row['ts'], reverse=True)]


def marathons(db, course='Kanto Marathon'):
    """Races finished on ``course``, counted from the journal, which outlasts checkpoint restores."""
    title = 'Johto Marathon finished!' if course == 'Johto Marathon' else 'Kanto Marathon finished!'
    return tracking.marathons(db, title)


def battle_gauges(rated, names):
    """The Battle Power gauges of either generation. ``rated`` holds (Battle Power, typed powers) of each
    Pokémon held that can be rated, and ``names`` names the reference types in typed-power order.

    A typed power is the Battle Power a Pokémon would have if every opponent were that one type, so
    ``type_power`` keeps, for each type, that of the strongest answer to it held. All are None while
    nothing held can be rated.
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
    # The page counts and rates the party and the PC, so both held counts and Battle Power leave out the
    # Pokémon at the Day Care. The sums and averages count it.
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
    """Thin old history once a day inside the caller's transaction. Both generations share it."""
    if int(now // DAY) == value.get('compacted_day'):
        return
    # Retain hourly endpoints for 30 days, then one endpoint per day indefinitely.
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


class StatisticsTracker:
    def __init__(self, store):
        self.store = store
        from .adventure_records import RecordTracker
        self.records = RecordTracker(store)
        self.value = store.get(KEY) or {'started_at': None, 'current': {}, 'counters': dict.fromkeys(COUNTERS, 0)}
        self.previous = None
        self.enemy = None
        self.gauges = {key: self.value['current'][key] for key in GAUGES if key in self.value['current']} or None
        self.candidate = None
        self.last_collection = self.last_flush = 0
        from .money_flow import MoneyFlow
        self.money = MoneyFlow()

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
                # Identity and slot must match. Switching, healing and box writes are not damage.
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
        if now - self.last_collection >= INTERVAL or self.gauges is None:
            # Two matching observations avoid reporting a half-written PC transfer.
            candidate = collection(snapshot)
            if candidate == self.candidate:
                self.gauges = candidate
                self.last_collection = now
            self.candidate = candidate
        if self.gauges is not None and now - self.last_flush >= INTERVAL:
            self.flush(now=now)

    def flush(self, *, now=None):
        if self.value['started_at'] is None:
            return
        now = time.time() if now is None else now
        from .catches import status as catches
        captures = catches(self.store)
        # Receipts predate this tracker. Preserve their verified total through a fresh run too.
        value = {**self.value, 'counters': dict(self.value['counters'])}
        total = captures['total']
        previous = value.get('capture_baseline', 0)
        value['captures'] = value.get('captures', 0) + (total - previous if total >= previous else total)
        value['capture_baseline'] = total
        current = {**value['counters'], **(self.gauges or {}),
                   'recorded_hours': round(value['counters']['active_frames'] / 216000, 3),
                   'captures': value['captures'] if captures['available'] else None}
        with self.store.transaction() as db:
            # The journal is durable across checkpoint restores and includes pre-upgrade races.
            current['marathons'] = marathons(db)
            value.setdefault('baseline', {'ts': now, **current})
            value.update(current=current, updated_at=now)
            tracking.add_history(db, now, current)
            compact(db, value, now)
            kv.put(db, KEY, value)
        self.value = value
        self.last_flush = now


def change(end, start, index):
    """How far progress column ``index`` moved from row ``start`` to row ``end``, or None if either is unknown."""
    return end[index] - start[index] if (
        end and start and end[index] is not None and start[index] is not None) else None


def recent(store, *, now=None, since=None, generation=1):
    """Use bounded database queries, never the downsampled chart response.

    ``since`` adds a ``last`` window from that time, the reader's last visit as their browser keeps it. It
    is never stored here. Each window's ``moments`` are journal entries for its list (see moments).

    The day, week and month windows also carry ``previous``: the same figures over the window of the same
    length just before. A figure there is None unless its record covers that whole earlier window, so a
    comparison never sets a full window beside part of one.
    """
    from .catches import status as catches_status
    from .shiny import status as shiny_status
    from .state import journal
    now = time.time() if now is None else now
    catches = catches_status(store)
    shinies = shiny_status(store, generation)
    # Shiny receipts are dated from the ledger's start. Without a ledger nothing is counted.
    shiny_start = shinies['started_at'] if shinies['available'] else None
    periods = {}
    windows = [('day', DAY), ('week', 7 * DAY), ('month', 30 * DAY)] + (
        [('last', max(0, now - since))] if since is not None else [])
    with store.reading() as db:
        receipts = tracking.has_capture_receipts(db)
        unknown_gifts = bool(receipts and tracking.undated_gifts(db))
        latest = tracking.latest_progress(db)
        # The newest of each type in the longest window is also the newest in a shorter one, or that one has none.
        newest = journal.newest_highlights(db, now - max(seconds for _, seconds in windows))
        # (row, (from, to)) of each catch count, all counted in one pass once every window is known.
        catch_spans = []
        for key, seconds in windows:
            cutoff = now - seconds
            first = tracking.progress_from(db, cutoff)
            # If nothing changed during the window, its last earlier record is a valid baseline.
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
                    # Each is None unless its record reaches back past the earlier window's start.
                    'catches': None,
                    'shinies': tracking.shinies_between(db, generation, start, cutoff) if (
                        shiny_start and shiny_start <= start) else None,
                    **{metric: change(prior, earlier, index)
                       for index, metric in enumerate(('league', 'registered', 'level100'), 1)}}
                if counted and not unknown_gifts and (catches.get('started_at') or now) <= start:
                    catch_spans.append((result['previous'], (start, cutoff)))
            periods[key] = result
        # Gift backfills carry an import timestamp. The counts use the original event date instead.
        counts = tracking.captures_in(db, [span for _, span in catch_spans])
        for (row, _), count in zip(catch_spans, counts):
            row['catches'] = count
    return periods


def running_hunt(store, species_name, place_name):
    """The hunt the adventure runs now, for the Stats page's Right now panel, or None while none runs.

    The goal and its hunt are the ones the last decision gave the goal watch (progress_events.GoalWatch), so
    the two always agree. A heal, a box errand or a training walk that interrupts a hunt leaves it on the watch, so
    none shows unless the last decision ran the hunt itself (GoalWatch.hunting). The encounters come from ``encounter_counts`` plus the ones the
    next decision writes, less what the goal's key counted before the hunt began (GoalWatch.base), which a Red,
    Blue or Yellow worker restart keeps. They count every wild battle while the hunt ran, and ``target`` the
    ones on the hunt's map that met its target, or any species there for a shiny search. Both are None for a
    hunt whose earlier counts could not be read when it began. ``kind`` is what the hunt looks for,
    'catch', 'better' or 'shiny', as its own goal recorded it. ``seconds`` is game time from the hunt's start,
    or from a later worker restart, which the watch counts from.
    """
    from .progress_events import frame
    watch = getattr(store, 'goal_watch', None)
    # A decision and a restart change the hunt, its base and the rows under this lock too.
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
    # An Egg is not a Pokémon held yet.
    rows = [mon for mon in game.get('party', []) + (game.get('storage') or {}).get('pokemon', []) if not mon.get('egg')]
    return {'play_clock': state.get('play_clock'), 'league_wins': league_wins(state),
            'held': len(rows) if game else None, 'areas': state.get('areas_discovered'),
            'money': game.get('money'), 'steps': steps.get('steps') if steps.get('available') else None,
            'steps_since': steps.get('started_at'), 'perfect_held': records['milestones']['perfect_held']}


def league_wins(state):
    """League victories from the rewards ledger, or the cartridge's Hall of Fame count without one."""
    return (state.get('league_rewards') or {}).get('wins', (state.get('game') or {}).get('hall_of_fame_count'))


def comparison(state, gen2):
    """The few figures the Statistics page sets beside the other adventures, each against its own Pokédex.

    The supervisor keeps them in the adventure's stored summary, so the Library and the comparison read
    them without opening another adventure. The worker's summary adds ``level100_species`` from the
    newest progress row. None until the game has been read.
    """
    from .shiny import is_shiny
    game = state.get('game') or {}
    if not isinstance(game.get('owned'), int):
        return None
    shiny = (lambda mon: bool(mon.get('shiny'))) if gen2 else is_shiny
    # An Egg is not a Pokémon held yet, and Red, Blue and Yellow read a shiny from the DVs.
    held = game.get('party', []) + (game.get('storage') or {}).get('pokemon', [])
    return {'registered': game['owned'], 'dex_total': game.get('dex_total') or (251 if gen2 else 151),
            'shinies_held': sum(shiny(mon) for mon in held if not mon.get('egg')), 'league_wins': league_wins(state)}


# The Stats page lists this many of the strongest and of the perfect Pokémon held.
SHOWN = 3
# Five DVs of 15, derived HP included, on both generations' scale.
PERFECT = 75


def highlights(game, scores=None, species=None):
    """Strongest Battle Power and best DVs, scored with the adventure generation's own data.

    Gen I defaults read the shared tables; Gen II passes its own scorers and species. ``strongest`` lists
    the SHOWN highest Battle Powers, ``perfect`` the SHOWN highest-level Pokémon held with perfect DVs and
    ``perfect_count`` all of them, and ``level100`` counts the Pokémon held at level 100. A stored one
    names its PC box, and one in the party has no box. Eggs are not Pokémon held yet.
    """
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
    """The Pokémon in the party and the boxes of a status ``game``. Eggs are not Pokémon held yet."""
    return [mon for mon in (game or {}).get('party', []) + ((game or {}).get('storage') or {}).get('pokemon', [])
            if not mon.get('egg')]


def held_entry(mon, species, value=None):
    """How the Stats page names a Pokémon held. A stored one names its PC box, and one in the party has no box."""
    dex = species[mon['species']]['dex']
    return {'name': mon.get('nick') or mon.get('name') or f'#{dex}', 'species': mon.get('name'), 'dex': dex,
            'level': mon.get('level'), 'value': value, 'box': mon.get('box')}


# A move that knocks a reference opponent out in one hit at full accuracy, 255 in 256, scores 99.6 percent.
CAP = 99.6
# The type table names this many of the types with the weakest answers.
WEAKEST = 3


def type_view(game, outcomes, powers, names, species):
    """The Stats page's live type table, or None while nothing held can be rated.

    ``outcomes(mon)`` gives a Pokémon's percent of HP per turn and ``powers(mon)`` its typed power against
    each reference type, in the order ``names()`` names them, asked only once something is rated. Both are
    None when it cannot be rated. Against
    each type the table keeps the best typed power held, who holds it and that holder's own percent of HP
    per turn, which also breaks a tie on power, and how many held reach CAP. ``weakest`` names the weakest
    types as weakest_types picks them, the weakest first.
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
    """The WEAKEST types with the lowest best typed power, the lower best percent first on a tie. A tie across
    the cut names none of the tied types, so the list never picks one of them arbitrarily."""
    rank = sorted(types, key=lambda row: (row['power'], row['best_percent']))
    named = rank[:WEAKEST]
    if len(rank) > WEAKEST:
        cut = (rank[WEAKEST]['power'], rank[WEAKEST]['best_percent'])
        named = [row for row in named if (row['power'], row['best_percent']) != cut]
    return [row['type'] for row in named]
