"""Collection goals survive rewinds without inventing stars or rare individuals."""
from dataclasses import replace
import random
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from pokesim.catches import CatchTracker, SUPPORTED
from pokesim.milestones import KEY, MilestoneTracker, apply, empty, is_perfect, level_credit, status
from pokesim.policies.collection import candidate
from pokesim.policies.director import AdventureDirector
from pokesim.store import Store
from pokesim.strategy_data import SPECIES
from pokesim.trade import preferences
from pokesim.web.app import create_app
from pokesim.web.pokedex import live_status
from test_events import snap
from test_duplicates import snapshot, stored
from test_strategy import mon


def species(dex):
    return next(sid for sid, row in SPECIES.items() if row['dex'] == dex)


def partner(dex=3, level=100, perfect=False, trainer=123):
    return mon(species=species(dex), level=level, trainer_id=trainer,
               dvs=(15,) * 5 if perfect else (8,) * 5)


@pytest.fixture
def tracking(tmp_path):
    store = Store(tmp_path)
    try:
        yield store, MilestoneTracker(store)
    finally:
        store.close()


def settle(tracker, snapshot):
    tracker.observe(snapshot)
    tracker.observe(replace(snapshot, frame=snapshot.frame + 30))


def test_a_confirmed_party_and_boxes_are_not_read_again(tracking, monkeypatch):
    from pokesim import milestones
    _, tracker = tracking
    read = Mock(side_effect=milestones._party_rows)
    monkeypatch.setattr(milestones, '_party_rows', read)
    boxed = snapshot([stored(0, species=species(134), level=100, trainer_id=123)], party=(partner(),))
    settle(tracker, boxed)
    assert read.call_count == 2
    settle(tracker, boxed)
    assert read.call_count == 2
    tracker.observe(replace(boxed, party=(partner(6),)))
    assert read.call_count == 3
    for part in ('stored_pokemon', 'stored_details'):
        settle(tracker, boxed)
        read.reset_mock()
        tracker.observe(replace(boxed, **{part: ()}))
        assert read.call_count == 1, part


def test_a_confirmed_party_is_confirmed_anew_after_a_title_screen(tracking, monkeypatch):
    from pokesim import milestones
    _, tracker = tracking
    current = snap(party=(partner(),))
    settle(tracker, current)
    tracker.observe(replace(current, map=0, party=(), playtime=(0, 0, 0)))
    assert tracker.previous is None
    settle(tracker, current)
    assert tracker.previous == tracker.confirmed


def test_terminal_evolution_stars_only_its_own_line():
    assert level_credit(species(3)) == {1, 2, 3}
    assert level_credit(species(2)) == {2}
    assert level_credit(species(134)) == {133, 134}
    assert level_credit(species(135)) == {133, 135}
    assert level_credit(species(136)) == {133, 136}
    assert level_credit(species(151)) == {151}


@pytest.mark.parametrize('dvs', [None, (), (15,) * 4, (15,) * 6, (14, 15, 15, 15, 15),
                               (True,) * 5, (15.0,) * 5, ('15',) * 5, (16,) * 5])
def test_incomplete_or_invalid_dvs_never_receive_perfect_credit(dvs):
    assert not is_perfect({'dvs': dvs})


def test_all_five_dvs_must_be_maximum():
    assert is_perfect({'dvs': [15] * 5})
    assert is_perfect({'dvs': (15,) * 5})


def test_settled_party_and_boxes_grant_stars_and_exact_perfect_species(tracking):
    store, tracker = tracking
    boxed = stored(0, species=species(134), level=100, dvs=(15,) * 5, trainer_id=123)
    s = snapshot([boxed], party=(partner(), partner(151, 99, True)))
    tracker.observe(s)
    assert status(store)['level_100'] == []
    settle(tracker, s)
    value = status(store)
    assert value['level_100'] == [1, 2, 3, 133, 134]
    assert value['perfect_species'] == [134, 151]
    assert value['perfect_found'] == 2
    payload = apply(live_status(s.to_dict()), store)
    assert payload['milestones']['perfect_held'] == 2
    assert 'perfect_groups' not in payload['milestones']
    assert [p['perfect_dvs'] for p in payload['party']] == [False, True]
    assert payload['storage']['pokemon'][0]['perfect_dvs']


def test_evolution_rename_and_box_moves_do_not_inflate_perfect_count(tracking):
    store, tracker = tracking
    settle(tracker, snap(party=(partner(1, 20, True),)))
    settle(tracker, snap(party=(replace(partner(2, 40, True), nick='NEW NAME'),)))
    boxed = stored(0, species=species(3), level=100, dvs=(15,) * 5, trainer_id=123)
    settle(tracker, snapshot([boxed], party=(partner(25, 50),)))
    assert status(store)['perfect_found'] == 1
    assert status(store)['perfect_species'] == [1, 2, 3]
    assert status(store)['level_100'] == [1, 2, 3]


def test_identical_perfect_individuals_are_counted_without_using_ambiguous_trade_keys(tracking):
    store, tracker = tracking
    settle(tracker, snap(party=(partner(3, 100, True), partner(3, 99, True), partner(25, 50, True))))
    assert status(store)['perfect_found'] == 3
    settle(tracker, snap(party=(partner(3, 99, True),)))
    assert status(store)['perfect_found'] == 3


def test_invalid_transient_and_trade_hold_snapshots_do_not_grant_credit(tracking):
    store, tracker = tracking
    bad = snap(party=(partner(3, 101, True),))
    settle(tracker, bad)
    settle(tracker, snap())
    tracker.observe(snap(party=(partner(),)))
    tracker.observe(snap())
    assert status(store)['level_100'] == []
    store.set('trade_hold', True)
    settle(tracker, snap(party=(partner(3, 100, True),)))
    assert status(store)['perfect_found'] == 0


def test_history_survives_reopen_checkpoint_rewind_and_event_pruning(tmp_path):
    store = Store(tmp_path)
    tracker = MilestoneTracker(store)
    settle(tracker, snap(party=(partner(3, 100, True),)))
    store.close()
    store = Store(tmp_path)
    try:
        tracker = MilestoneTracker(store)
        settle(tracker, snap(party=(partner(1, 5),)))
        store.prune_events(0)
        store.set('policy_state', {})
        assert status(store)['level_100'] == [1, 2, 3]
        assert status(store)['perfect_found'] == 1
        store.restart(1, {KEY: empty()})
        assert status(store)['level_100'] == []
        assert status(store)['perfect_found'] == 0
    finally:
        store.close()


def test_perfect_capture_receipt_is_atomic_and_replay_safe(tracking):
    store, tracker = tracking
    settle(tracker, snap(party=(partner(25, 50, True),)))
    catches = CatchTracker(store, sorted(SUPPORTED)[0])
    memory = bytearray(65536)
    memory[0xd11c] = species(25)
    memory[0xd057] = 1
    memory[0xcff1:0xcff3] = bytes((255, 255))
    memory[0xd359:0xd35b] = (123).to_bytes(2, 'big')
    pb = SimpleNamespace(memory=memory)
    catches.completed(pb)
    catches.completed(pb)
    settle(tracker, snap(party=(partner(25, 50, True), partner(25, 20, True))))
    assert status(store)['perfect_found'] == 2
    assert status(store)['perfect_catches'] == 1
    memory[0xda44] = 1
    catches.completed(pb)
    assert status(store)['perfect_found'] == 3
    memory[0xcff1] = 254
    catches.completed(pb)
    assert status(store)['perfect_found'] == 3


def test_perfect_partner_cannot_be_manually_offered(tracking):
    store, _ = tracking
    payload = live_status(snap(party=(partner(25, 50, True),)).to_dict())
    key = preferences.identity(payload['party'][0])
    with pytest.raises(ValueError, match='Perfect DV'):
        preferences.update(store, payload, key, 'offered')


def test_training_prefers_an_unearned_star_over_high_level_completed_species():
    missing = {'method': 'train', 'key': 'new', 'mastery_needed': True, 'initial_level': 50, 'target_level': 60}
    done = {'method': 'train', 'key': 'old', 'mastery_needed': False, 'initial_level': 99, 'target_level': 100}
    options = [candidate(project, 0, {}, False, set()) for project in (missing, done)]
    assert AdventureDirector.select(options, {'new': missing, 'old': done}) == missing


def test_api_exposes_persistent_goals_even_without_running_game(tracking):
    store, tracker = tracking
    settle(tracker, snap(party=(partner(3, 100, True),)))
    emu = Mock()
    emu.status.return_value = {'game': None, 'strategy': {}}
    with TestClient(create_app(emu, store)) as client:
        data = client.get('/api/pokedex/status').json()
    assert data['milestones']['level_100'] == [1, 2, 3]
    assert data['milestones']['perfect_species'] == [3]
    assert data['milestones']['perfect_found'] == 1
    assert data['milestones']['perfect_held'] == 0


def test_perfect_receipt_and_goal_roll_back_together(tracking, monkeypatch):
    from pokesim.catches import status as catch_status
    store, _ = tracking
    catches = CatchTracker(store, sorted(SUPPORTED)[0])
    def fail(*args):
        raise RuntimeError('Interrupted before goal update')
    monkeypatch.setattr('pokesim.milestones.record_capture', fail)
    with pytest.raises(RuntimeError):
        catches.record('receipt', 25, perfect=True, species=species(25), trainer_id=123)
    assert catch_status(store)['total'] == 0
    assert status(store)['perfect_found'] == 0
    assert store.db.execute('SELECT COUNT(*) FROM capture_receipts').fetchone()[0] == 0


def test_perfect_duplicates_are_never_traded_even_when_offered():
    from pokesim.broker.inventory import normalise
    from pokesim.broker.routine import offers, listings
    from pokesim.policies.team import release_target
    perfect = stored(0, trainer_id=123, dvs=(15,) * 5)
    s = snapshot([perfect, replace(perfect, position=1)], party=(partner(1, 99),))
    # A perfect duplicate is a spare worth 250 more, so a release takes it only after every plain spare.
    assert release_target(s) == (0, 1)
    payload = live_status(s.to_dict())
    for entry in payload['storage']['pokemon']:
        entry['trade_preference'] = 'offered'
    inv = normalise('red', '', payload)
    assert not offers(inv, allow_last_copies=True)
    assert all(row['perfect_dvs'] for row in listings(inv) if row['box'])


def test_repeat_catches_need_another_partner_and_use_a_bounded_ball_budget():
    from pokesim.policies.collection import Collection
    from pokesim.policies.battle import choose_battle
    from pokesim.strategy_data import ITEMS, MAPS
    target = species(69)
    me = partner(3, 100)
    enemy = replace(partner(69, 5), hp=10, max_hp=10, moves=(), pp=())
    s = snap(party=(me,), owned=frozenset({3, 69}), in_battle=1,
             items=((ITEMS['POKE_BALL'], 10),))
    assert choose_battle(s, me, enemy, 0, repeat_species=target).kind == 'item'
    assert choose_battle(s, me, enemy, 0, repeat_species=target, catch_attempts=5).kind != 'item'
    assert choose_battle(replace(s, items=((ITEMS['MASTER_BALL'], 1),)), me, enemy, 0,
                         repeat_species=target).kind != 'item'
    c = Collection()
    c.project = {'species': target, 'method': 'grass', 'map': MAPS['ROUTE_1'],
                 'repeat': True, 'initial_count': 0, 'key': 'repeat'}
    c.remaining = 36000
    c.observe(replace(s, in_battle=0))
    assert c.project is not None
    c.observe(replace(s, frame=30, in_battle=0, party=(me, enemy)))
    assert c.project is None


@pytest.mark.parametrize('dvs, stars, total', [
    ((0, 0, 0, 0, 0), 1, 0),
    ((7, 7, 7, 8, 8), 1, 37),
    ((8, 7, 7, 8, 8), 2, 38),
    ((11, 12, 12, 12, 12), 2, 59),
    ((12, 12, 12, 12, 12), 3, 60),
    ((14, 15, 15, 15, 15), 3, 74),
    ((15, 15, 15, 15, 15), 4, 75),
])
def test_dv_star_boundaries(dvs, stars, total):
    from pokesim.pokemon import dv_rating
    assert dv_rating({'dvs': dvs, 'level': 5, 'stat_exp': (0,) * 5}) == {
        'dv_stars': stars, 'dv_total': total, 'dv_percent': round(total * 100 / 75, 1)}
    assert dv_rating({'dvs': list(dvs), 'level': 100, 'stat_exp': (65535,) * 5})['dv_stars'] == stars


@pytest.mark.parametrize('dvs', [None, (), (15,) * 4, (15,) * 6, (True,) * 5,
                               (15.0,) * 5, ('15',) * 5, (16,) * 5, (-1,) * 5])
def test_unknown_dvs_do_not_receive_stars(dvs):
    from pokesim.pokemon import dv_rating
    assert dv_rating({'dvs': dvs}) == {'dv_stars': None, 'dv_total': None, 'dv_percent': None}


def test_three_star_history_is_durable_but_held_count_tracks_inventory(tracking):
    store, tracker = tracking
    strong = replace(partner(1, 20), dvs=(12,) * 5)
    boxed = stored(0, species=species(2), dvs=(13,) * 5, trainer_id=123)
    s = snapshot([boxed], party=(strong, strong, partner(3, 20, True)))
    tracker.observe(s)
    assert status(store)['high_quality_species'] == []
    settle(tracker, s)
    value = apply(live_status(s.to_dict()), store)
    assert value['milestones']['three_star_held'] == 3
    assert value['milestones']['perfect_held'] == 1
    assert value['milestones']['high_quality_species'] == [1, 2, 3]
    assert [p['dv_stars'] for p in value['party']] == [3, 3, 4]
    assert value['storage']['pokemon'][0]['dv_stars'] == 3
    tracker = MilestoneTracker(store)
    s = snap(party=(partner(25, 5),))
    settle(tracker, s)
    value = apply(live_status(s.to_dict()), store)['milestones']
    assert value['three_star_held'] == 0
    assert value['high_quality_species'] == [1, 2, 3]
    store.restart(1, {KEY: empty()})
    assert status(store)['high_quality_species'] == []


def test_older_milestones_backfill_only_known_perfect_species(tracking):
    store, tracker = tracking
    store.set(KEY, {'level_100': [1, 2, 3], 'perfect_species': [3],
                    'perfect_groups': {'123:153': 1}, 'perfect_catches': 0})
    assert status(store)['high_quality_species'] == [3]
    settle(tracker, snap(party=(replace(partner(25, 20), dvs=(12,) * 5),)))
    assert status(store)['high_quality_species'] == [3, 25]
    assert status(store)['perfect_found'] == 1


def test_three_star_species_credit_requires_stable_valid_observations(tracking):
    store, tracker = tracking
    s = snap(party=(replace(partner(134, 20), dvs=(12,) * 5),))
    tracker.observe(s)
    tracker.observe(snap())
    assert status(store)['high_quality_species'] == []
    store.set('trade_hold', True)
    settle(tracker, s)
    assert status(store)['high_quality_species'] == []
    store.set('trade_hold', None)
    settle(tracker, s)
    assert status(store)['high_quality_species'] == [134]


def test_battle_changes_reuse_goals_but_new_levels_and_dvs_recalculate(tracking, monkeypatch):
    from pokesim import milestones
    store, tracker = tracking
    calculate = Mock(wraps=milestones._goal_token)
    monkeypatch.setattr(milestones, '_goal_token', calculate)
    initial = snapshot([stored(0)], party=(partner(3, 99),))
    settle(tracker, initial)
    hurt = replace(initial.party[0], hp=1, pp=(1, 0, 0, 0), experience=999999, nick='NEW')
    settle(tracker, replace(initial, party=(hurt,), x=9, frame=60))
    assert calculate.call_count == 1
    maxed = replace(initial, party=(replace(hurt, level=100),))
    tracker.observe(maxed)
    assert status(store)['level_100'] == []
    tracker.observe(maxed)
    assert status(store)['level_100'] == [1, 2, 3]
    perfect = replace(maxed, party=(replace(hurt, level=100, dvs=(15,) * 5),))
    settle(tracker, perfect)
    assert calculate.call_count == 3
    assert status(store)['perfect_found'] == 1
    store.restart(1, {KEY: empty()})
    tracker = MilestoneTracker(store)
    settle(tracker, perfect)
    assert status(store)['perfect_found'] == 1
    assert calculate.call_count == 4


def test_cached_goals_still_require_consecutive_observations_after_trade_hold(tracking):
    store, tracker = tracking
    current = snap(party=(partner(3, 100, True),))
    tracker.observe(current)
    store.set('trade_hold', True)
    tracker.observe(current)
    store.set('trade_hold', None)
    tracker.observe(current)
    assert status(store)['perfect_found'] == 0
    tracker.observe(current)
    assert status(store)['perfect_found'] == 1


def test_cache_distinguishes_invalid_float_dvs_from_perfect_integer_dvs(tracking):
    store, tracker = tracking
    current = snap(party=(replace(partner(3, 99), dvs=(15.0,) * 5),))
    settle(tracker, current)
    assert status(store)['perfect_found'] == 0
    settle(tracker, replace(current, party=(partner(3, 99, True),)))
    assert status(store)['perfect_found'] == 1


def test_perfect_collection_backfills_terminal_ancestors_without_extra_finds(tracking):
    store, tracker = tracking
    store.set(KEY, {'level_100': [], 'perfect_species': [3, 134],
                    'perfect_groups': {'first': 1, 'second': 1}, 'perfect_catches': 0})
    value = status(store)
    assert value['perfect_collection'] == [1, 2, 3, 133, 134]
    assert value['perfect_found'] == 2
    settle(tracker, snap(party=(partner(135, 40, True),)))
    assert status(store)['perfect_collection'] == [1, 2, 3, 133, 134, 135]
    assert status(store)['perfect_found'] == 3


def test_shiny_collection_persists_evolution_credit_without_counting_wild_sightings(tracking):
    from pokesim.shiny import record
    store, tracker = tracking
    shiny = replace(partner(134, 40), dvs=(0, 10, 10, 10, 10))
    s = snap(party=(shiny, shiny))
    tracker.observe(s)
    assert status(store)['shiny_species'] == []
    settle(tracker, s)
    with store.db:
        record(store.db, 'seen', 'wild-only', 150)
        record(store.db, 'acquired', 'gift-a', 3)
        record(store.db, 'acquired', 'gift-b', 3)
    value = apply(live_status(s.to_dict()), store)['shiny']
    assert value['held'] == 2
    assert value['acquired'] == 2
    assert value['collection_species'] == [1, 2, 3, 133, 134]
    # A reload and a later inventory with no shinies retain collection credit.
    tracker = MilestoneTracker(store)
    settle(tracker, snap(party=(partner(25, 5),)))
    value = apply(live_status(snap(party=(partner(25, 5),)).to_dict()), store)['shiny']
    assert value['held'] == 0
    assert value['collection_species'] == [1, 2, 3, 133, 134]
    assert 135 not in value['collection_species'] and 150 not in value['collection_species']


def test_stats_api_keeps_individual_totals_separate_from_species_coverage(tracking):
    from pokesim.catches import KEY as catch_key
    from pokesim.shiny import record
    store, tracker = tracking
    s = snap(party=(partner(3, 50, True), replace(partner(134, 20), dvs=(0, 10, 10, 10, 10))))
    settle(tracker, s)
    store.set(catch_key, {'total': 42, 'counts': {'3': 42}, 'available': True, 'complete_history': False})
    with store.db:
        record(store.db, 'seen', 'wild', 150)
        record(store.db, 'acquired', 'caught', 134)
    emu = Mock()
    emu.status.return_value = {'game': s.to_dict(), 'strategy': {}}
    with TestClient(create_app(emu, store)) as client:
        stats = client.get('/api/statistics').json()['collection_records']
        dex = client.get('/api/pokedex/status').json()
    assert stats['catches']['total'] == 42
    assert stats['perfect_found'] == 1
    assert stats['perfect_count_is_minimum']
    assert stats['shiny']['seen'] == stats['shiny']['acquired'] == stats['shiny']['held'] == 1
    assert dex['milestones']['perfect_collection'] == [1, 2, 3]
    assert dex['shiny']['collection_species'] == [133, 134]
