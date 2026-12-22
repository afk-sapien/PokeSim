"""Long-running stats survive saves without inventing historical activity."""
from dataclasses import replace
import json

from fastapi.testclient import TestClient
from types import SimpleNamespace

from pokesim import statistics
from pokesim.catches import KEY, CatchTracker, SUPPORTED
from pokesim.events import Event
from pokesim.pokemon import stored_strength
from pokesim.ram import PartyMon, StoredMon
from pokesim.screen import W_ENEMY_HP, W_ENEMY_MAX_HP
from pokesim.state import journal
from pokesim.store import Store
from pokesim.web.app import create_app
from test_events import snap


def individual():
    return PartyMon(153, 30, 30, 15, 'LEAF', dvs=(15,) * 5, stat_exp=(0,) * 5, trainer_id=100)


def observe(tracker, frame, *, now=100, **kwargs):
    tracker.observe(snap(frame=frame, party=(individual(),), **kwargs), now=now)


def test_power_and_dvs_include_every_box_and_team_without_duplicates():
    mon = individual()
    box = StoredMon(4, 0, 153, 15, 'BUD', (), 3375, (0,) * 5, (0,) * 5, 100)
    snapshot = snap(party=(mon,), stored_details=(box,), stored_pokemon=((4, 153, 15, 'BUD'),))
    data = statistics.collection(snapshot)
    assert data['held'] == 2
    assert data['average_dv'] == 50
    assert data['high_quality_held'] == 1
    assert data['collection_power'] == stored_strength(vars(mon))['power'] + stored_strength(vars(box))['power']
    assert data['strongest_six_power'] == data['collection_power']
    assert statistics.collection(snap())['collection_power'] is None


def test_battle_power_gauges_sum_the_strongest_and_keep_each_types_best_answer():
    from pokesim.battle_power import REFERENCE_TYPES, battle_power, type_powers
    from pokesim.pokemon import TYPES
    leaf, plain = replace(individual(), moves=(75, 33, 0, 0)), replace(individual(), nick='BUD', moves=(33, 0, 0, 0))
    gauges = statistics.collection(snap(party=(leaf, plain)))
    assert gauges['strongest_six_battle_power'] == gauges['best_thirty_battle_power'] == (
        battle_power(vars(leaf)) + battle_power(vars(plain)))
    assert gauges['type_power'] == {TYPES[kind]: max(type_powers(vars(leaf))[index], type_powers(vars(plain))[index])
                                    for index, kind in enumerate(REFERENCE_TYPES)}
    # One that knows no moves cannot be rated.
    assert statistics.collection(snap(party=(individual(),)))['type_power'] is None

    gauges = statistics.battle_gauges([(power, (power, 1)) for power in range(1, 36)], ['Fire', 'Water'])
    assert gauges['strongest_six_battle_power'] == sum(range(30, 36))
    assert gauges['best_thirty_battle_power'] == sum(range(6, 36))
    assert gauges['type_power'] == {'Fire': 35, 'Water': 1}
    assert set(statistics.battle_gauges([], ['Fire']).values()) == {None}


def test_type_view_names_each_types_best_answer_and_the_weakest_types():
    species = {1: {'dex': 1}, 2: {'dex': 2}}
    game = {'party': [{'species': 1, 'nick': 'A', 'level': 50}],
            'storage': {'pokemon': [{'species': 2, 'nick': 'B', 'level': 40, 'box': 3},
                                    {'species': 2, 'nick': 'C', 'level': 5, 'box': 3}, {'species': 1, 'egg': True}]}}
    ratings = {'A': ((99.609375, 50.0, 70.0), (900, 400, 600)), 'B': ((99.6, 99.61, 10.0), (800, 700, 100))}
    view = statistics.type_view(game, lambda mon: (ratings.get(mon['nick']) or (None,))[0],
                                lambda mon: ratings[mon['nick']][1], lambda: ['Fire', 'Water', 'Grass'], species)
    assert [row['power'] for row in view['types']] == [900, 700, 600]
    assert [row['holder']['name'] for row in view['types']] == ['A', 'B', 'A']
    assert view['types'][1]['holder']['box'] == 3 and view['types'][2]['holder']['box'] is None
    assert [row['best_percent'] for row in view['types']] == [99.6, 99.6, 70.0]
    assert [row['at_cap'] for row in view['types']] == [2, 1, 0]
    assert view['weakest'] == ['Grass', 'Water', 'Fire']
    # C cannot be rated, and an Egg is not held yet.
    assert view['partial']
    # The type names are not asked for while nothing can be rated.
    assert statistics.type_view({}, lambda mon: None, lambda mon: None, lambda: 1 / 0, species) is None


def test_weakest_types_break_ties_by_best_hit_and_stop_at_a_tie_across_the_cut():
    def rows(*values):
        return [{'type': name, 'power': power, 'best_percent': best} for name, power, best in values]

    # A deep Red collection: five types share the second lowest power, so the lower best hit decides.
    deep = rows(('Normal', 5720, 92.8), ('Fighting', 6832, 99.6), ('Bug', 5720, 99.6), ('Ghost', 5720, 83.4),
                ('Electric', 5720, 99.6), ('Psychic', 4683, 79.0), ('Ice', 5720, 99.6))
    assert statistics.weakest_types(deep) == ['Psychic', 'Ghost', 'Normal']
    # When the third place is a tie with the fourth, none of the tied types is named.
    tied = rows(('Normal', 5720, 99.6), ('Bug', 5720, 99.6), ('Ghost', 5720, 83.4), ('Psychic', 4683, 79.0))
    assert statistics.weakest_types(tied) == ['Psychic', 'Ghost']
    assert statistics.weakest_types(rows(('Fire', 900, 99.6), ('Water', 900, 99.6), ('Grass', 900, 99.6),
                                         ('Ice', 900, 99.6))) == []
    assert statistics.weakest_types(rows(('Fire', 900, 99.6), ('Water', 900, 99.6))) == ['Fire', 'Water']


def test_a_type_rows_best_hit_is_its_holders_own_and_breaks_a_power_tie():
    species = {1: {'dex': 1}}
    game = {'party': [{'species': 1, 'nick': nick, 'level': 50} for nick in 'ABCD']}
    # A has the most power against Fire with a weak hit, and B the best hit. C and D tie on Water power.
    ratings = {'A': ((60.0, 10.0), (900, 100)), 'B': ((99.6, 10.0), (700, 100)),
               'C': ((10.0, 50.0), (100, 800)), 'D': ((10.0, 90.0), (100, 800))}
    view = statistics.type_view(game, lambda mon: ratings[mon['nick']][0], lambda mon: ratings[mon['nick']][1],
                                lambda: ['Fire', 'Water'], species)
    assert [(row['holder']['name'], row['power'], row['best_percent']) for row in view['types']] == [
        ('A', 900, 60.0), ('D', 800, 90.0)]
    # The tooltip still counts every Pokémon held at the cap.
    assert [row['at_cap'] for row in view['types']] == [1, 0]


def test_history_rates_the_party_and_pc_without_the_day_care():
    """The live type table and the Battle Power chart's stated scope are the party and the PC, so those gauges
    leave out the Pokémon at the Day Care. The held count still has it."""
    from pokecore.formulas import experience_at
    from pokesim.strategy_data import SPECIES
    leaf = replace(individual(), moves=(75, 33, 0, 0))
    inside = StoredMon(None, 0, 153, 80, 'BIG', (75, 33, 0, 0), experience_at(80, SPECIES[153]['growth']),
                       (15,) * 5, (0,) * 5, 100)
    walking, alone = (statistics.collection(snap(party=(leaf,), daycare=mon)) for mon in (inside, None))
    for gauge in ('strongest_six_battle_power', 'best_thirty_battle_power', 'type_power'):
        assert walking[gauge] == alone[gauge] is not None, gauge
    assert (walking['held'], alone['held']) == (2, 1)


def test_steps_reject_warps_invalid_gaps_restores_and_trade_holds(tmp_path):
    store = Store(tmp_path)
    tracker = statistics.StatisticsTracker(store)
    observe(tracker, 0)
    observe(tracker, 30, x=6)
    observe(tracker, 60, x=20)
    observe(tracker, 90, map=2, x=21)
    observe(tracker, 999, x=22)
    tracker.reset_baseline()
    observe(tracker, 1000, x=23)
    store.set('trade_hold', True)
    observe(tracker, 1030, x=24)
    store.set('trade_hold', None)
    observe(tracker, 1060, x=25)
    observe(tracker, 1090, x=26)
    tracker.flush(now=200)
    assert statistics.status(store)['current']['steps'] == 2
    reopened = statistics.StatisticsTracker(Store(tmp_path))
    observe(reopened, 1, x=0, now=300)
    observe(reopened, 31, x=1, now=301)
    reopened.flush(now=302)
    assert statistics.status(reopened.store)['current']['steps'] == 3


def test_observed_damage_rejects_switches_healing_and_new_battles(tmp_path):
    store = Store(tmp_path)
    tracker = statistics.StatisticsTracker(store)
    memory = bytearray(65536)
    memory[W_ENEMY_MAX_HP + 1] = 100
    memory[W_ENEMY_HP + 1] = 100
    mon = individual()
    def sample(frame, hp, enemy_hp, **kwargs):
        memory[W_ENEMY_HP + 1] = enemy_hp
        tracker.observe(snap(frame=frame, party=(replace(mon, hp=hp),), **kwargs), memory, now=100 + frame)
    sample(0, 30, 100)
    sample(30, 30, 100, in_battle=1, enemy_species=84)
    sample(60, 20, 70, in_battle=1, enemy_species=84)
    sample(90, 30, 100, in_battle=1, enemy_species=84)
    sample(120, 30, 30, in_battle=1, enemy_species=85)
    sample(150, 30, 0)
    tracker.flush(now=300)
    data = statistics.status(store)['current']
    assert data['damage_taken'] == 10
    assert data['damage_dealt'] == 30
    assert data['battles'] == 1


def test_capture_receipts_and_existing_marathons_seed_stats_once(tmp_path):
    store = Store(tmp_path)
    catches = CatchTracker(store, next(iter(SUPPORTED)), fresh=True)
    catches.record('first', 1)
    catches.record('first', 1)
    store.add_event(Event('marathon', 'Kanto Marathon finished!'), snap(), None, None)
    store.add_event(Event('marathon', 'Kanto Marathon called off'), snap(), None, None)
    tracker = statistics.StatisticsTracker(store)
    observe(tracker, 0)
    observe(tracker, 30)
    tracker.flush(now=200)
    tracker.flush(now=201)
    assert statistics.status(store)['current']['captures'] == 1
    assert statistics.status(store)['current']['marathons'] == 1
    store.restart(1, {KEY: catches.empty(True)})
    catches = CatchTracker(store, next(iter(SUPPORTED)), fresh=True)
    tracker = statistics.StatisticsTracker(store)
    tracker.flush(now=202)
    catches.record('second', 2)
    tracker.flush(now=203)
    assert statistics.status(store)['current']['captures'] == 2


def test_hourly_history_compacts_old_days_and_keeps_latest(tmp_path):
    store = Store(tmp_path)
    tracker = statistics.StatisticsTracker(store)
    observe(tracker, 0)
    observe(tracker, 30)
    with store.db:
        for hour in range(24 * 60):
            store.db.execute('INSERT OR REPLACE INTO statistics_history VALUES (?, ?, ?)',
                             (hour, hour * 3600, json.dumps({'steps': hour})))
    tracker.flush(now=60 * statistics.DAY)
    rows = list(store.db.execute('SELECT ts FROM statistics_history'))
    assert len(rows) <= 30 + 24 * 30 + 1
    result = statistics.status(store)
    assert len(result['history']) <= 600
    assert result['history'][-1]['ts'] == 60 * statistics.DAY
    assert result['history'][0]['ts'] == 100
    assert result['history'][1]['ts'] == 23 * 3600


def test_stats_routes_are_scoped_and_entries_do_not_load_charts(tmp_path):
    store = Store(tmp_path)
    client = TestClient(create_app(SimpleNamespace(status=lambda: {}), store, base_path='/games/red', adventure_id='red'))
    entries = client.get('/journal').text
    legacy = client.get('/journal/stats', follow_redirects=False)
    assert legacy.headers['location'] == '/games/red/stats'
    stats = client.get('/stats').text
    assert '/games/red/stats' in entries
    assert 'Journal pages' not in entries
    assert 'progress.js' not in entries
    assert '/games/red/static/statistics.js' in stats
    assert 'aria-current="page">Stats' in stats
    result = client.get('/api/statistics').json()
    assert result.pop('event_returns')['activities'] == []
    assert not result.pop('mew_returns')['league_required']
    assert result.pop('overview')['play_clock'] is None
    assert len(result.pop('milestone_records')['milestones']) == 7
    assert result.pop('recent')['day']['catches'] is None
    assert result.pop('hunt') is None
    assert result.pop('highlights') == {'level100': None, 'strongest': [], 'battle': None,
                                        'perfect': [], 'perfect_count': 0, 'dvs': None}
    records = result.pop('collection_records')
    assert records['perfect_found'] == 0
    assert records['fair_wild_dvs'] is False
    assert records['shiny']['held'] == 0
    assert not records['catches']['available']
    returns = result.pop('legendary_returns')
    assert returns['interval'] == 1000000 and not returns['available']
    tallies = result.pop('tallies')
    assert tallies['complete_history'] and tallies['faints'] == 0 and tallies['trainer_win_rate'] is None
    money = result.pop('money_flow')
    assert not money['available'] and money['net'] is None
    goals = result.pop('goal_time')
    assert not goals['available'] and goals['shares'] == [] and goals['stand_downs'] == []
    assert result.pop('types') is None
    assert result == {
        'started_at': None, 'updated_at': None, 'current': {}, 'history': [], 'marathon': {}}


def test_large_counters_survive_restart(tmp_path):
    store = Store(tmp_path)
    tracker = statistics.StatisticsTracker(store)
    observe(tracker, 0)
    observe(tracker, 30)
    tracker.value['counters']['steps'] = 10_000_000_000
    tracker.flush(now=300)
    reopened = statistics.StatisticsTracker(Store(tmp_path))
    assert reopened.value['counters']['steps'] == 10_000_000_000


def test_comparison_counts_each_generation_against_its_own_pokedex():
    # Red, Blue and Yellow read a shiny from the DVs. Gold, Silver and Crystal flag it.
    shiny_dvs, plain_dvs = [0, 10, 10, 10, 10], [15, 15, 15, 15, 15]
    red = {'league_rewards': {'wins': 4}, 'game': {'owned': 140, 'hall_of_fame_count': 1, 'party': [{'dvs': shiny_dvs}],
                                                   'storage': {'pokemon': [{'dvs': plain_dvs}, {'dvs': shiny_dvs}]}}}
    assert statistics.comparison(red, gen2=False) == {'registered': 140, 'dex_total': 151, 'shinies_held': 2, 'league_wins': 4}
    # An Egg is not held yet, and without a rewards ledger the Hall of Fame count stands in.
    gold = {'game': {'owned': 219, 'dex_total': 251, 'hall_of_fame_count': 2,
                     'party': [{'shiny': True}, {'shiny': True, 'egg': True}], 'storage': {'pokemon': [{'shiny': False}]}}}
    assert statistics.comparison(gold, gen2=True) == {'registered': 219, 'dex_total': 251, 'shinies_held': 1, 'league_wins': 2}
    # Before the game is read there is nothing to compare.
    assert statistics.comparison({}, gen2=False) is None
    assert statistics.comparison({'game': {'map_name': 'Pallet Town'}}, gen2=True) is None


def test_the_supervisor_summary_carries_the_figures_with_level_100_species_from_the_newest_progress_row(tmp_path):
    from pokesim.state import tracking
    store = Store(tmp_path)
    state = {'speed': 1, 'game': {'owned': 151, 'party': [], 'storage': {'pokemon': []}}}
    client = TestClient(create_app(SimpleNamespace(status=lambda: state), store))
    assert client.get('/api/summary').json()['collection']['level100_species'] is None
    with store.transaction() as db:
        tracking.add_progress_row(db, 2.0, (8, 151, 151, 1, 42, 0))
    figures = client.get('/api/summary').json()['collection']
    assert figures == {'registered': 151, 'dex_total': 151, 'shinies_held': 0, 'league_wins': None, 'level100_species': 42}
    state['game'] = {'map_name': 'Pallet Town'}
    assert client.get('/api/summary').json()['collection'] is None


def test_malformed_and_stale_collection_does_not_become_zero(tmp_path):
    store = Store(tmp_path)
    tracker = statistics.StatisticsTracker(store)
    observe(tracker, 0)
    tracker.observe(snap(frame=30), now=101)
    assert tracker.gauges is None
    tracker.observe(snap(frame=60), now=102)
    tracker.flush(now=103)
    current = statistics.status(store)['current']
    assert current['collection_power'] is None
    assert current['average_dv'] is None


def test_thirty_second_flush_is_atomic_and_first_baseline_survives(tmp_path):
    store = Store(tmp_path)
    tracker = statistics.StatisticsTracker(store)
    observe(tracker, 0)
    observe(tracker, 30, x=6)
    observe(tracker, 60, x=7, now=110)
    assert statistics.status(store)['current']['steps'] == 1
    observe(tracker, 90, x=8, now=131)
    data = statistics.status(store)
    assert data['current']['steps'] == 3
    assert data['history'][0]['steps'] == 1
    assert data['history'][-1]['steps'] == 3


def test_hundred_thousand_hour_history_is_bounded(tmp_path):
    store = Store(tmp_path)
    with store.db:
        store.db.executemany('INSERT INTO statistics_history VALUES (?, ?, ?)',
                             ((hour, hour * 3600, json.dumps({'steps': hour * 100000}))
                              for hour in range(100_001)))
    data = statistics.status(store)
    assert len(data['history']) <= 600
    assert data['history'][0]['steps'] == 0
    assert data['history'][-1]['steps'] == 10_000_000_000


def test_save_before_first_observation_keeps_collection_on_restart(tmp_path):
    store = Store(tmp_path)
    tracker = statistics.StatisticsTracker(store)
    observe(tracker, 0)
    observe(tracker, 30)
    before = statistics.status(store)['current']
    restored = statistics.StatisticsTracker(store)
    restored.flush(now=200)
    after = statistics.status(store)['current']
    assert {key: after[key] for key in statistics.GAUGES} == {key: before[key] for key in statistics.GAUGES}


def test_failed_history_transaction_does_not_consume_capture_delta(tmp_path):
    import sqlite3
    import pytest
    store = Store(tmp_path)
    catches = CatchTracker(store, next(iter(SUPPORTED)), fresh=True)
    tracker = statistics.StatisticsTracker(store)
    observe(tracker, 0)
    observe(tracker, 30)
    catches.record('new-capture', 25)
    with store.db:
        store.db.execute("CREATE TRIGGER reject_stats BEFORE INSERT ON statistics_history "
                         "BEGIN SELECT RAISE(ABORT, 'test failure')" + chr(59) + ' END')
    with pytest.raises(sqlite3.IntegrityError):
        tracker.flush(now=200)
    assert tracker.value['capture_baseline'] == 0
    assert statistics.status(store)['current']['captures'] == 0
    with store.db:
        store.db.execute('DROP TRIGGER reject_stats')
    tracker.flush(now=201)
    tracker.flush(now=202)
    assert statistics.status(store)['current']['captures'] == 1


def test_running_hunt_counts_saved_and_pending_encounters_for_its_goal(tmp_path):
    from pokesim.progress_events import HOUR, GoalWatch, encounter
    from pokesim.state.journal import add_encounters
    store = Store(tmp_path)
    names, places = {123: 'Scyther'}.get, {220: 'Safari Zone Center'}.get
    assert statistics.running_hunt(store, names, places) is None
    clock = [HOUR + 600]
    store.clock = lambda: clock[0]
    store.goal_watch = watch = GoalWatch()
    watch.observe(store, 'train:1', '', None, 220)
    assert statistics.running_hunt(store, names, places) is None
    watch.observe(store, 'safari:123', '', (123, 220, 'safari'), 220, 'safari')
    with store.transaction() as db:
        # Rows a worker restart kept, and another goal's that must not count.
        add_encounters(db, 'safari:123', 0, 40, 2)
        add_encounters(db, 'grass:50', 1, 9, 9)
    clock[0] += 3600 * 60
    encounter(store, 123)
    encounter(store, 50)
    hunt = statistics.running_hunt(store, names, places)
    assert hunt == {'species': 123, 'name': 'Scyther', 'kind': 'catch', 'place': 'Safari Zone Center',
                    'method': 'safari', 'encounters': 42, 'target': 3, 'seconds': 3600}
    # The next decision writes the pending two, so the count stays the same.
    watch.observe(store, 'safari:123', '', (123, 220, 'safari'), 220, 'safari')
    assert statistics.running_hunt(store, names, places)['encounters'] == 42
    # A shiny search takes any species on its map, and a Gen II kind names it.
    watch.observe(store, 'postgame.shiny', '', (None, 220, 'postgame.shiny', 'shiny'), 220, 'good_rod')
    encounter(store, 50)
    shiny = statistics.running_hunt(store, names, places)
    assert (shiny['kind'], shiny['name'], shiny['method'], shiny['target'], shiny['seconds']) == ('shiny', None, 'good rod', 1, 0)


def test_running_hunt_leaves_an_earlier_gen2_search_out_of_the_next_ones_counts(tmp_path):
    """Gold, Silver and Crystal file every better-DV search under one goal key, 'quality' (gen2/kinds.py
    Quality takes Activity.goal_key), and every shiny search under 'shiny'. A search for one species that
    starts after a search for another must not show the earlier one's encounters, or its target meetings
    as meetings of the new species, while its game time starts from zero."""
    from pokesim.gen2 import standdown
    from pokesim.progress_events import HOUR, GoalWatch, encounter
    store = Store(tmp_path)
    names, places = {16: 'first species', 19: 'second species'}.get, {'ROUTE_29': 'first map', 'ROUTE_30': 'second map'}.get
    clock = [HOUR + 600]
    store.clock = lambda: clock[0]
    store.goal_watch = watch = GoalWatch()

    def decide(collection, place):
        # As invariants.reported hands each Gold, Silver and Crystal decision to the goal watch.
        policy = SimpleNamespace(collection={'target': None, 'training': None, **collection})
        watch.observe(store, *standdown.goal_key(policy), hunt=standdown.hunt(policy), place=place,
                      method=standdown.hunt_method(policy))

    def search(species, place):
        row = {'map': place, 'species': species, 'method': 'grass', 'time': 'any', 'chance': 30, 'started': 40}
        activity = {'kind': 'quality', 'species': species, 'row': row, 'started': 40, 'seen': [], 'caught': 0}
        decide({'postgame': {'activity': activity, 'searches': {}, 'shiny_maps': [], 'finished': 0}}, place)

    search(16, 'ROUTE_29')
    for species in (16, 16, 16, 21, 21):
        encounter(store, species)
    first = statistics.running_hunt(store, names, places)
    assert (first['species'], first['kind'], first['encounters'], first['target']) == (16, 'better', 5, 3)
    # Training runs between the two searches, and the second search starts a game hour later.
    clock[0] += HOUR
    decide({'training': {'identity': [1, [15, 15, 15, 15, 15]], 'target': 17, 'item': None, 'species': 16,
                         'terminal': False}}, 'ROUTE_29')
    clock[0] += HOUR
    search(19, 'ROUTE_30')
    second = statistics.running_hunt(store, names, places)
    assert (second['species'], second['kind'], second['seconds']) == (19, 'better', 0)
    # No wild battle has been met on the second search yet.
    assert (second['encounters'], second['target']) == (0, 0)


def test_running_hunt_keeps_its_own_counts_through_a_worker_restart(tmp_path):
    """A Red, Blue or Yellow worker restart saves the goal watch (state_dict) and restores it. The hunt it
    left counts on from its own start, not from every search its key ran before it, and another hunt under
    that key leaves the earlier counts out as a new one does."""
    from pokesim.progress_events import GoalWatch, encounter
    store = Store(tmp_path)
    store.clock = lambda: 7200
    store.goal_watch = watch = GoalWatch()
    first, second = (16, 'ROUTE_29', 'postgame.quality', 'better'), (19, 'ROUTE_30', 'postgame.quality', 'better')
    watch.observe(store, 'quality', hunt=first, place='ROUTE_29', method='grass')
    for species in (16, 16, 21):
        encounter(store, species)
    watch.observe(store, 'train:1', place='ROUTE_29')
    watch.observe(store, 'quality', hunt=second, place='ROUTE_30', method='grass')
    for species in (19, 21):
        encounter(store, species)
    # The next decision writes them, as one does before the autosave that keeps the watch.
    watch.observe(store, 'quality', hunt=second, place='ROUTE_30', method='grass')
    before = statistics.running_hunt(store, lambda _: None, lambda _: None)
    assert (before['species'], before['encounters'], before['target']) == (19, 2, 1)
    saved = json.loads(json.dumps(watch.state_dict()))
    store.goal_watch = same = GoalWatch().restore(saved)
    same.observe(store, 'quality', hunt=second, place='ROUTE_30', method='grass')
    after = statistics.running_hunt(store, lambda _: None, lambda _: None)
    assert (after['species'], after['encounters'], after['target']) == (19, 2, 1)
    store.goal_watch = other = GoalWatch().restore(saved)
    other.observe(store, 'quality', hunt=first, place='ROUTE_29', method='grass')
    again = statistics.running_hunt(store, lambda _: None, lambda _: None)
    assert (again['species'], again['encounters'], again['target']) == (16, 0, 0)


def test_running_hunt_shows_a_gen1_dv_hunt_as_a_search_for_a_better_copy(tmp_path):
    """Red, Blue and Yellow run a better-DV hunt as a wild project with dv_hunt set, which Gold, Silver and
    Crystal run as postgame.quality. Right now names both a search for a better copy (kind 'better')."""
    from pokesim.policies.collection import Collection, dex, hunt_method
    from pokesim.progress_events import GoalWatch
    store = Store(tmp_path)
    store.clock = lambda: 7200
    store.goal_watch = watch = GoalWatch()
    project = {'species': 26, 'method': 'safari', 'map': 220, 'key': '26:safari:220:', 'repeat': True,
               'catch_goal': 1, 'dv_hunt': True}
    collection = SimpleNamespace(project=project)
    # As invariants.decided hands each Red, Blue and Yellow decision to the goal watch.
    watch.observe(store, Collection.project_key.fget(collection), '', hunt=Collection.hunt(collection), place=220,
                  method=hunt_method(project))
    hunt = statistics.running_hunt(store, {dex(26): 'hunted species'}.get, {220: 'its map'}.get)
    assert (hunt['species'], hunt['method']) == (dex(26), 'safari')
    assert hunt['kind'] == 'better'


def test_stats_route_sends_the_hunt_and_a_window_since_the_last_visit(tmp_path):
    from pokesim.progress_events import GoalWatch
    store = Store(tmp_path)
    client = TestClient(create_app(SimpleNamespace(status=lambda: {}), store))
    assert client.get('/api/statistics?since=-1').status_code == 422
    result = client.get('/api/statistics').json()
    assert result['hunt'] is None and 'last' not in result['recent']
    store.clock = lambda: 7200
    store.goal_watch = watch = GoalWatch()
    watch.observe(store, 'grass:123', '', (123, 220, 'grass'), 220, 'grass')
    result = client.get('/api/statistics', params={'since': 1000}).json()
    assert result['recent']['last']['since'] == 1000
    assert result['hunt']['name'] == 'Scyther' and result['hunt']['place'] == 'Safari Zone Center'
    assert (result['hunt']['encounters'], result['hunt']['seconds']) == (0, 0)


def test_recent_window_since_the_last_visit_counts_from_that_moment(tmp_path):
    store = Store(tmp_path)
    with store.db:
        store.db.executemany('INSERT INTO progress(ts,badges,owned,league,level100) VALUES (?,0,?,?,?)',
                             [(100000, 20, 2, 3), (110000, 22, 4, 5), (120000, 25, 5, 5)])
    periods = statistics.recent(store, now=130000, since=115000)
    assert periods['last']['since'] == 115000 and periods['last']['until'] == 130000
    assert periods['last']['registered'] == 3 and periods['last']['league'] == 1
    assert periods['day']['registered'] == 5
    # A visit stamped after now, from a clock set ahead, is an empty window.
    assert statistics.recent(store, now=130000, since=140000)['last']['registered'] == 0
    assert 'previous' not in periods['last']


def test_recent_windows_compare_with_the_one_before_only_where_the_record_covers_it(tmp_path):
    from pokesim import shiny
    from pokesim.state import kv, tracking
    day = statistics.DAY
    now = 100 * day
    store = Store(tmp_path)
    with store.db as db:
        db.executemany('INSERT INTO progress(ts,badges,owned,league,level100) VALUES (?,0,?,?,?)',
                       [(now - 20 * day, 100, 10, 40), (now - 10 * day, 110, 30, 44),
                        (now - 3 * day, 120, 50, 47), (now - 1000, 121, 60, 48)])
        kv.put(db, shiny.KEY, {**shiny.empty(), 'available': True, 'started_at': now - 20 * day})
        for name, kind, age in [('a', 'acquired', 2), ('b', 'seen', 5), ('c', 'acquired', 9)]:
            tracking.add_shiny(db, 1, kind, name, 129, now - age * day)
    periods = statistics.recent(store, now=now)
    week = periods['week']
    assert (week['registered'], week['league'], week['level100'], week['shinies']) == (11, 30, 4, 1)
    previous = week['previous']
    assert (previous['since'], previous['until']) == (now - 14 * day, now - 7 * day)
    assert (previous['registered'], previous['league'], previous['level100'], previous['shinies']) == (10, 20, 4, 1)
    # The day before had no new progress row, so its changes are none rather than unknown.
    assert (periods['day']['previous']['registered'], periods['day']['previous']['league']) == (0, 0)
    # No record reaches back 60 days, so the month has nothing to set beside it.
    month = periods['month']
    assert month['shinies'] == 2 and month['registered'] == 21
    assert all(month['previous'][key] is None for key in ('registered', 'league', 'level100', 'shinies', 'catches'))
    # Catches are not tracked here, so no window counts them.
    assert week['catches'] is None and previous['catches'] is None


def journal_entries(store, now):
    with store.db as db:
        for age, kind, title, priority in [
                (3600, 'evolve', 'Pidgey evolved into Pidgeotto!', 4),
                (1800, 'evolve', 'Pidgeotto evolved into Pidgeot!', 4),
                (2 * 86400, 'badge', 'Beat Brock! Got the Boulder Badge', 5),
                (600, 'champion', 'Champion! League victory #3', 5),
                (300, 'level', 'Pidgeot grew to level 41', 2),
                (900, 'catch', 'Caught Scyther!', 4),
                (1200, 'trade', 'Traded Abra for Mr. Mime', 4),
                (10 * 86400, 'hatch', 'Togepi hatched from its Egg', 4)]:
            journal.add(db, now - age, kind, title, '', 1, priority, '')


def test_recent_moments_name_one_entry_of_each_kind_by_priority_then_age(tmp_path):
    store = Store(tmp_path)
    journal_entries(store, 1_000_000)
    statements = []
    store.db.set_trace_callback(statements.append)
    periods = statistics.recent(store, now=1_000_000, since=1_000_000 - 1000)
    store.db.set_trace_callback(None)

    def titles(key):
        return [row['title'] for row in periods[key]['moments']]
    # A League result is counted in the totals, and a level the journal logs low is not a moment.
    assert titles('day') == ['Caught Scyther!', 'Traded Abra for Mr. Mime', 'Pidgeotto evolved into Pidgeot!']
    assert titles('week') == ['Caught Scyther!', 'Traded Abra for Mr. Mime', 'Pidgeotto evolved into Pidgeot!',
                              'Beat Brock! Got the Boulder Badge']
    # One entry of each kind, newest first, up to MOMENTS of them.
    assert titles('month') == titles('week') + ['Togepi hatched from its Egg']
    assert titles('last') == ['Caught Scyther!']
    assert set(periods['day']['moments'][0]) == {'id', 'ts', 'type', 'title', 'species_dex'}
    # Each kind is one lookup in its index, however long the journal grows.
    lookups = [sql for sql in statements if 'priority >= 4' in sql]
    assert len(lookups) == len(journal.HIGHLIGHT_TYPES)
    for sql in lookups:
        plan = ' '.join(row[3] for row in store.db.execute(f'EXPLAIN QUERY PLAN {sql}'))
        assert 'USING INDEX events_highlights' in plan, plan


def test_recent_moments_leave_out_league_gifts_but_keep_an_older_gift(tmp_path):
    from pokesim.gen2.rewards import gift_title as gen2_gift
    from pokesim.runtime.reward_delivery import gift_title as gen1_gift
    store = Store(tmp_path)
    now = 1_000_000
    with store.db as db:
        journal.add(db, now - 5000, 'obtain', 'Received Mew from the custom PokeSim event', '', 1, 4, '')
        for age, title in [(900, gen1_gift('SPARKY', 25, 7)), (600, gen2_gift('Chikorita')), (300, gen1_gift('', 1, 8))]:
            journal.add(db, now - age, 'obtain', title, 'An optional custom gift joined the PC.', 1, 4, '')
    statements = []
    store.db.set_trace_callback(statements.append)
    periods = statistics.recent(store, now=now, since=now - 1000)
    store.db.set_trace_callback(None)
    # The Journal keeps every gift. The moments name the older gift and no League gift.
    assert len(list(journal.every_entry(store.db))) == 4
    assert [row['title'] for row in periods['day']['moments']] == ['Received Mew from the custom PokeSim event']
    assert periods['last']['moments'] == []
    (lookup,) = [sql for sql in statements if 'League reward' in sql]
    plan = ' '.join(row[3] for row in store.db.execute(f'EXPLAIN QUERY PLAN {lookup}'))
    assert 'USING INDEX events_highlights' in plan, plan


def test_stats_route_draws_each_moment_with_its_species(tmp_path):
    import time
    store = Store(tmp_path)
    journal_entries(store, time.time())
    moments = TestClient(create_app(SimpleNamespace(status=lambda: {}), store)).get(
        '/api/statistics').json()['recent']['day']['moments']
    assert [(row['title'], row.get('species_dex')) for row in moments] == [
        ('Caught Scyther!', 123), ('Traded Abra for Mr. Mime', None), ('Pidgeotto evolved into Pidgeot!', 18)]


def test_stats_route_draws_a_trade_moment_with_the_pokemon_received(tmp_path):
    """A trade's title holds nicknames, so its species comes from what the exchange recorded."""
    import time
    from pokesim.runtime.participant import _trade_story
    store = Store(tmp_path)
    abra, mime = ({'nick': nick, 'name': name, 'species': species, 'level': 20, 'trainer': 'BLUE'}
                  for nick, name, species in [('SPARKY', 'Abra', 148), ('MIMEY', 'Mr. Mime', 42)])
    title, body, detail = _trade_story({'outgoing_display': abra, 'incoming_display': mime})
    with store.db as db:
        journal.add(db, time.time() - 60, 'trade', title, body, 1, 4, '', detail=json.dumps(detail))
    (row,) = TestClient(create_app(SimpleNamespace(status=lambda: {}), store)).get(
        '/api/statistics').json()['recent']['day']['moments']
    assert (row['title'], row['species_dex']) == ('Traded SPARKY for MIMEY', 122)
