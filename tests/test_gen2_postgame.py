"""A finished Gen II run keeps playing the way Red, Blue and Yellow do, with a shiny search as filler."""
import os
from types import SimpleNamespace

import pytest

from pokesim.gen2.data import GameData

ORDINARY = (0, 8, 8, 8, 8)
PERFECT = (15,) * 5


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


def mon(species, *, box=0, position=0, level=30, dvs=ORDINARY, **extra):
    fields = dict(species=species, name=str(species), gender='Male', egg=False, box=box, position=position, trainer_id=4321,
                  dvs=dvs, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0), level=level, friendship=70, held_item=0,
                  experience=30000, stat_exp=(0,) * 5, shiny=False)
    fields.update(extra)
    return SimpleNamespace(**fields)


def lead():
    return mon(157, box=None, dvs=PERFECT, moves=(57, 15, 53, 0), level=100, trainer_id=1)


def snapshot(party, stored=()):
    return SimpleNamespace(frame=60000, party=tuple(party), stored=tuple(stored), daycare=(None, None), owned=set(range(1, 252)),
                           box_counts=(5,) * 14, active_box=0, map=1, x=1, y=1, items=(), can_catch=True, badges=0xFFFF,
                           hall_of_fame_count=3, pockets={'balls': [(5, 20)]}, event=lambda name: True)


def clock():
    return SimpleNamespace(byte=lambda name: {'wTimeOfDay': 1}.get(name, 0), memory=None)


def expedition(data, decisions=1000):
    return SimpleNamespace(data=data, collection={}, monitor_tables={}, demand={}, decisions=decisions,
                           clock=decisions, completed={'champion': 1},
                           returned=set(), no_room=lambda snapshot: False, memory=None, goal=None)


def row(mid, species=16, method='grass'):
    return {'map': mid, 'method': method, 'species': species, 'time': 'any', 'chance': 30}


def test_training_takes_the_best_copy_ten_levels_at_a_time(data, monkeypatch):
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [row(5)]})
    policy = expedition(data)
    best = mon(16, position=0, level=34, dvs=PERFECT)
    state = snapshot([lead()], [best, mon(16, position=1, level=50)])
    assert postgame.trainee(policy, state, 'day') == {'kind': 'train', 'identity': [4321, list(PERFECT)], 'species': 16,
                                                      'level_goal': 40}
    # A level 100 copy about as strong leaves nothing to gain from training this species.
    done = mon(16, position=2, level=100, dvs=PERFECT, trainer_id=99)
    assert postgame.trainee(policy, snapshot([lead()], [best, done]), 'day') is None


def test_a_party_copy_trains_before_a_boxed_one_only_a_little_stronger(data, monkeypatch):
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {})
    policy = expedition(data)
    # The lead is a better Typhlosion, so the levels are for a linked adventure that lacks one.
    policy.demand = {157: 1}
    near, boxed = (0, 14, 14, 14, 14), (0, 15, 15, 15, 15)
    party = mon(156, box=None, level=20, dvs=near, experience=8000)
    stored = [mon(156, level=22, dvs=boxed, experience=10000), mon(155, position=1, level=5, experience=150)]
    assert postgame.potential(data, party) * (1 + postgame.MIN_UPGRADE) >= postgame.potential(data, stored[0])
    # The party copy trains instead of a boxed Cyndaquil coming out, so no PC trip is made.
    assert postgame.trainee(policy, snapshot([lead(), party], stored), 'day') == {
        'kind': 'train', 'identity': [4321, list(near)], 'species': 156, 'level_goal': 30}
    # A boxed copy clearly stronger is still the one trained.
    weak = mon(156, box=None, level=20, dvs=ORDINARY, experience=8000, trainer_id=7)
    assert postgame.potential(data, weak) * (1 + postgame.MIN_UPGRADE) < postgame.potential(data, stored[0])
    assert postgame.trainee(policy, snapshot([lead(), weak], stored), 'day')['identity'] != [7, list(ORDINARY)]


PIDGEY, PIDGEOTTO, PIDGEOT = 16, 17, 18


def raising(data, monkeypatch, *held, collection=None, party=None, **snapshot_fields):
    """What trainee picks for a party of the lead and a level 15 Pidgey, the only one held, beside the boxed ``held``."""
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {})
    policy = expedition(data)
    policy.collection.update(collection or {})
    for name in ('demand', 'trade_preferences'):
        if name in snapshot_fields:
            setattr(policy, name, snapshot_fields.pop(name))
    pidgey = mon(PIDGEY, box=None, level=15, experience=2000) if party is None else party
    view = snapshot([lead(), pidgey], [mon(sid, position=i, level=100, dvs=PERFECT, trainer_id=50 + i)
                                       for i, sid in enumerate(held)])
    for name, value in snapshot_fields.items():
        setattr(view, name, value)
    return postgame.trainee(policy, view, 'day')


def test_the_only_copy_of_an_early_stage_is_not_trained_into_a_spare(data, monkeypatch):
    # A Crystal run trained the only copy of an early stage to level 20. Two evolutions on it ranked under a
    # better copy, so the PC let it go, and the empty early stage was caught and trained again.
    picked = {'kind': 'train', 'identity': [4321, list(ORDINARY)], 'species': PIDGEY, 'level_goal': 20}
    assert raising(data, monkeypatch) == picked
    assert raising(data, monkeypatch, PIDGEOT) is None
    # The project ends every ten levels, so a stage on the way counts too.
    assert raising(data, monkeypatch, PIDGEOTTO) is None


def test_levels_a_linked_adventure_or_the_pokedex_needs_are_still_trained(data, monkeypatch):
    # A copy is raised for the trade although a better Pidgeot is held, and one Pidgeot is enough for that.
    assert raising(data, monkeypatch, PIDGEOT, demand={PIDGEOT: 1})['species'] == PIDGEY
    assert raising(data, monkeypatch, PIDGEOT, PIDGEOT, demand={PIDGEOT: 1}) is None
    # One Gloom covers one of its two stages, so the Oddish that becomes the second Gloom is worth its levels.
    oddish = mon(43, box=None, level=15, experience=2000)
    missing = set(range(1, 252)) - {45, 182}
    assert raising(data, monkeypatch, 44, party=oddish, owned=missing)['species'] == 43
    assert raising(data, monkeypatch, 44, party=oddish) is None


def test_only_the_training_projects_own_role_is_left_out_of_the_question(data, monkeypatch):
    own = {'identity': [4321, list(ORDINARY)], 'species': PIDGEY}
    # The role a training project gives its trainee ends with the project, so it keeps nothing.
    assert raising(data, monkeypatch, PIDGEOT, collection={'training': own}) is None
    assert raising(data, monkeypatch, PIDGEOT, collection={'tower': {'previous_training': own}}) is None
    # A copy withdrawn to be handed over, a breeding parent and a Tower team member are other plans' copies.
    claim = {'npc_trade_withdraw': own['identity'], 'npc_trade_withdraw_species': PIDGEY}
    parent = {'breeding': {'parents': [own['identity']], 'species': [PIDGEY]}}
    for plan in (claim, parent):
        assert raising(data, monkeypatch, PIDGEOT, collection={**plan, 'training': own})['species'] == PIDGEY


@pytest.mark.parametrize('state, trains', [('locked', True), ('offered', True), ('available', False)])
def test_the_owners_keep_and_an_offered_copy_stay_worth_levels(data, monkeypatch, state, trains):
    from pokesim.trade.preferences import identity
    key = identity({'trainer_id': 4321, 'dvs': ORDINARY, 'dex': PIDGEY})
    picked = raising(data, monkeypatch, PIDGEOT, trade_preferences=lambda: {key: {'state': state}})
    assert (picked is not None) == trains


def test_a_copy_not_worth_levels_does_not_shut_out_a_weaker_one(data, monkeypatch):
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {})
    monkeypatch.setattr(postgame, 'worth_levels', lambda policy, snapshot, mon: mon.trainer_id != 9)
    strong, weak = mon(19, level=30, dvs=PERFECT, trainer_id=9), mon(19, position=1, level=30)
    assert postgame.trainee(expedition(data), snapshot([lead()], [strong, weak]), 'day')['identity'][0] == 4321


def test_training_ends_when_no_copy_is_worth_levels(data):
    # The terminal walk used to train any copy to 100 once nothing else was asked for.
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import journey
    policy = expedition(data)
    state = snapshot([lead(), mon(PIDGEY, box=None, level=99)])
    assert journey(policy, state, clock(), Goal, terminal=True) is None
    assert not policy.collection.get('training')


def test_ordinary_copies_wait_for_their_better_dv_hunts(data, monkeypatch):
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [row(5)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    state = snapshot([lead()], [mon(16, level=50)])
    assert postgame.trainee(policy, state, 'day') is None
    # Once the hunts for it are spent, the best copy found is trained.
    postgame.state(policy)['searches']['16'] = postgame.SEARCH_BUDGET
    assert postgame.trainee(policy, state, 'day')['level_goal'] == 60


def night_only(monkeypatch, postgame):
    """Species 16 listed only at night, as huntable reads the encounter rows."""
    from pokesim.gen2.collection import matching_time
    night = dict(row(5), time='night')
    monkeypatch.setattr(postgame, 'huntable', lambda policy, snapshot, current_time=None: {
        16: [night]} if current_time is None or matching_time(night['time'], current_time) else {})


def test_a_copy_waits_only_for_a_hunt_that_can_start_at_this_time_of_day(data, monkeypatch):
    # A copy below HUNT_FIRST_BELOW waited for a hunt listed only at another time of day, which quality()
    # never offered (docs/design/trained-out-adventure.md, section 4).
    from pokesim.gen2 import postgame
    night_only(monkeypatch, postgame)
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    state = snapshot([lead()], [mon(16, level=50)])
    offered = postgame.offers(policy, state, 'day', shiny_search=False)
    assert 'quality' not in offered and offered['train']['species'] == 16
    # At night the hunt can start, so the copy waits for it.
    offered = postgame.offers(policy, state, 'night', shiny_search=False)
    assert offered['quality']['species'] == 16 and 'train' not in offered


@pytest.mark.parametrize('blocked', ['out of reach', 'standing down', 'wanted', 'kind standing down'])
def test_a_copy_never_waits_for_a_hunt_that_cannot_be_offered(data, monkeypatch, blocked):
    # A stood-down quality kind (docs/design/trained-out-adventure.md item 2) offers no hunt for a million
    # frames, so a copy that waited on one then waited on nothing.
    from pokesim.gen2 import collection, postgame
    from pokesim.gen2.standdown import hunt_key, kind_key
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [row(5)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: None if blocked == 'out of reach' else rows[0])
    if blocked == 'standing down':
        stood = postgame.standing_down
        monkeypatch.setattr(postgame, 'standing_down', lambda policy, key: key == hunt_key(16) or stood(policy, key))
    if blocked == 'wanted':
        monkeypatch.setattr(collection, 'wanted', lambda policy, snapshot, species: species == 16)
    policy = expedition(data)
    if blocked == 'kind standing down':
        postgame.stand_down(policy, kind_key('quality'))
    offered = postgame.offers(policy, snapshot([lead()], [mon(16, level=50)]), 'day', shiny_search=False)
    assert 'quality' not in offered and offered['train']['species'] == 16


def test_a_copy_waiting_for_its_hunt_never_leaves_the_postgame_with_nothing_when_balls_are_short(data, monkeypatch):
    # A Silver Champion with a Master Ball and four other balls had every copy waiting for a better DV
    # hunt. The hunt needs five balls without the Master Ball, and the shop restocks only below four
    # with it, so nothing started and the run patrolled Route 29, healing PP at Cherrygrove for hours.
    from pokesim.gen2 import ledger, postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [row(5)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    state = snapshot([lead()], [mon(16, level=50)])
    state.money = 100000
    state.pockets = {'balls': [(data.items['MASTER_BALL'], 1), (data.items['POKE_BALL'], 1),
                               (data.items['GREAT_BALL'], 3)]}
    assert postgame.trainee(policy, state, 'day') is None
    assert postgame.offers(policy, state, 'day') or any(goal == 'balls' for goal, *_ in ledger.supplies(policy, state))


def test_for_any_ball_pocket_and_purse_a_hunt_starts_or_its_balls_are_offered_or_training_goes_on(data, monkeypatch):
    # The postgame waits only on what can start: the hunt starts now, or the shop's ball errand that lets
    # it start is offered with money to pay for a ball, or the copy that waited for the hunt trains.
    from pokesim.gen2 import ledger, postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [row(5)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    master, poke, great = (data.items[name] for name in ('MASTER_BALL', 'POKE_BALL', 'GREAT_BALL'))
    for masters in (0, 1):
        for pokes in range(8):
            for greats in (0, 3):
                for money in (0, 199, 200, 5000):
                    state = snapshot([lead()], [mon(16, level=50)])
                    state.money = money
                    state.pockets = {'balls': [(item, count) for item, count in ((master, masters), (poke, pokes), (great, greats))
                                               if count]}
                    # The shop errand buys the first ball it can pay for past the money held back.
                    purse = money - ledger.held_money(data, state, 'balls')
                    offered = any(goal == 'balls' and any(ledger.price(data, name) <= purse for name in names)
                                  for goal, names, _ in ledger.supplies(policy, state))
                    assert (postgame.hunting(policy, state) or offered
                            or postgame.offers(policy, state, 'day').get('train')), (masters, pokes, greats, money)


def test_a_better_dv_hunt_picks_the_most_ordinary_best_copy(data, monkeypatch):
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [row(5)], 19: [row(6, 19)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    state = snapshot([lead()], [mon(16), mon(19, position=1, dvs=PERFECT)])
    hunt = postgame.quality(policy, state, 'day')
    assert hunt['kind'] == 'quality' and hunt['species'] == 16 and hunt['row']['map'] == 5
    # A species still missing from the Pokédex is collection work, never a postgame hunt.
    state.owned = state.owned - {16}
    assert postgame.quality(policy, state, 'day') is None


def test_a_rare_species_is_hunted_only_while_its_next_catch_pays(data, monkeypatch):
    from pokesim.gen2 import postgame
    rare, common = dict(row(5, 16), chance=5), dict(row(6, 19), chance=30)
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [rare], 19: [common]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    good = (0, 12, 12, 12, 12)
    assert 0.1 < postgame.tail(data, mon(16, dvs=good)) < 0.2
    # Equally good copies: the common species pays for its next catch and the rare one does not.
    state = snapshot([lead()], [mon(16, dvs=good), mon(19, position=1, dvs=good)])
    assert postgame.quality(policy, state, 'day')['species'] == 19
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [rare]})
    assert postgame.quality(policy, state, 'day') is None
    # With an ordinary best copy the rare species is still worth it, and the hunt ends at a good catch.
    first = mon(16)
    hunt = postgame.quality(policy, snapshot([lead()], [first]), 'day')
    assert hunt['species'] == 16
    postgame.state(policy)['activity'] = hunt
    worse = mon(16, position=1, trainer_id=99)
    # Each catch took as long as the table rate says.
    each = postgame.search_expected(5)
    policy.decisions = hunt['started'] + each
    assert not postgame.done(policy, snapshot([lead()], [first, worse]), hunt, 'day')
    policy.decisions += each
    assert postgame.done(policy, snapshot([lead()], [first, worse, mon(16, position=2, dvs=good)]), hunt, 'day')
    assert hunt['caught'] == 2
    # Training no longer waits for a hunt that would not pay.
    assert postgame.trainee(policy, snapshot([lead()], [mon(16, level=50, dvs=good)]), 'day')['species'] == 16


def test_a_hunt_running_dry_ends_before_its_stand_down_budget_and_is_not_picked_again(data, monkeypatch):
    from pokesim.gen2 import postgame
    from pokesim.gen2.standdown import search_expected
    common = dict(row(5, 16), chance=30)
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [common]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    policy.decisions = 1000
    first = mon(16, dvs=(0, 12, 12, 12, 12))
    state = snapshot([lead()], [first])
    hunt = postgame.quality(policy, state, 'day')
    assert hunt['species'] == 16
    postgame.state(policy)['activity'] = hunt
    # The table rate is one catch already seen, so the hunt pays until a dry run stretches it past WORTH.
    dry = postgame.catch_value(postgame.tail(data, first)) / postgame.WORTH - search_expected(30)
    assert 0 < dry < 3 * hunt['expected']
    policy.decisions = 1000 + int(dry) - 10
    assert not postgame.done(policy, state, hunt, 'day')
    policy.decisions = 1000 + int(dry) + 10
    assert postgame.done(policy, state, hunt, 'day') and hunt['caught'] == 0
    postgame.finish(policy)
    assert postgame.state(policy)['effort']['16'][1] == 0
    assert postgame.quality(policy, state, 'day') is None


def test_a_search_that_spared_its_cap_is_done(data, monkeypatch):
    """A postgame search whose record invariants.spare marked capped is done, so it finishes as at any
    other end and the arbiter picks again (docs/design/trained-out-adventure.md item 1 part 4)."""
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [dict(row(5, 16), chance=30)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    policy.decisions = 1000
    state = snapshot([lead()], [mon(16, dvs=(0, 12, 12, 12, 12))])
    hunt = postgame.quality(policy, state, 'day')
    postgame.state(policy)['activity'] = hunt
    assert not postgame.done(policy, state, hunt, 'day')
    hunt['capped'] = True
    assert postgame.done(policy, state, hunt, 'day')


def test_a_better_dv_hunt_ends_at_its_first_better_copy(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    first = mon(16)
    # An older save's hunt kept no starting tail, so it beats the best copy held when it is next checked.
    hunt = {'kind': 'quality', 'species': 16, 'row': row(5), 'started': 1000, 'seen': [postgame.ident(first)], 'caught': 0}
    postgame.state(policy)['activity'] = hunt
    caught = [mon(16, position=1, trainer_id=99)]
    assert not postgame.done(policy, snapshot([lead()], [first] + caught), hunt, 'day')
    assert hunt['tail'] == postgame.tail(data, first) and hunt['caught'] == 1
    caught.append(mon(16, position=2, dvs=(0, 12, 12, 12, 12)))
    assert postgame.done(policy, snapshot([lead()], [first] + caught), hunt, 'day') and hunt['caught'] == 2
    postgame.finish(policy)
    assert postgame.state(policy)['searches'] == {'16': 1} and postgame.state(policy)['activity'] is None


def test_a_shiny_search_counts_encounters_without_a_cap_and_keeps_its_count_on_reload(data):
    import json
    from pokesim.gen2 import postgame
    policy = expedition(data)
    session = {'kind': 'shiny', 'row': row(5, None), 'started': 1000, 'shinies': 0}
    postgame.state(policy)['activity'] = session
    view = snapshot([lead()], [mon(16)])
    view.map = 5
    for encounter in range(1, 151):
        view.in_battle = 0
        postgame.observe(policy, view)
        view.in_battle = 1
        for _ in range(10):
            postgame.observe(policy, view)
        assert session['encounters'] == encounter
        assert not postgame.done(policy, view, session, 'day')
    # A checkpoint in the final battle cannot count it twice.
    policy.collection = json.loads(json.dumps(policy.collection))
    postgame.observe(policy, view)
    assert postgame.state(policy)['activity']['encounters'] == 150
    postgame.finish(policy)
    assert postgame.state(policy)['finished'] == 1 and 'shiny_break' not in postgame.state(policy)


def test_older_saves_drop_the_rotation_state(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    policy.collection['postgame'] = {'activity': None, 'recent': ['train', 'shiny'], 'searches': {}, 'shiny_break': 2,
                                     'shiny_maps': []}
    data_ = postgame.state(policy)
    assert data_['finished'] == 2 and 'recent' not in data_ and 'shiny_break' not in data_


def test_each_shiny_search_battle_counts_as_progress_and_a_dry_map_stands_down(data):
    from pokesim.gen2 import collection, postgame
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import monitor, standing_down
    policy = expedition(data)
    session = {'kind': 'shiny', 'row': row(5, None), 'started': 1000, 'shinies': 0, 'maps': 0}
    postgame.state(policy)['activity'] = session
    policy.goal = Goal('collection_hunt', 'Search for a shiny in Route 29', 'ROUTE_29', 1, 1)
    view = snapshot([lead()])
    view.map, view.in_battle = 5, 0
    for _ in range(200):
        collection.observe_search(policy, view)
    session['encounters'] = 1
    collection.observe_search(policy, view)
    assert monitor(policy).spent('shiny:5') == 0
    # With no battle met for three times the decisions one is expected to take, the map stands down.
    calls = 0
    while not standing_down(policy, 'shiny:5') and calls < 1000:
        collection.observe_search(policy, view)
        calls += 1
    assert calls == round(3 * postgame.search_expected(100))


def test_shiny_searches_stop_on_a_shiny_and_have_no_time_limit(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    session = {'kind': 'shiny', 'row': row(5, None), 'started': 1000, 'shinies': 0}
    postgame.state(policy)['activity'] = session
    view = snapshot([lead()], [mon(16)])
    policy.decisions += 100000
    view.frame += 10 * 60 * 60 * 60
    assert not postgame.done(policy, view, session, 'day')
    view.stored += (mon(16, position=1, shiny=True),)
    assert postgame.done(policy, view, session, 'day')


def test_shiny_outings_ignore_trainers_and_unrelated_wild_battles(data):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    session = {'kind': 'shiny', 'row': row(5, None), 'started': 1000, 'shinies': 0}
    postgame.state(policy)['activity'] = session
    view = snapshot([lead()])
    for map_id, battle, target in [(5, 2, None), (6, 1, None), (5, 0, None), (5, 1, row(5))]:
        view.map, view.in_battle = map_id, battle
        policy.collection['target'] = target
        # A Pokédex hunt that holds the plan finds the outing suspended (policy.story).
        session['suspended'] = target is not None
        postgame.observe(policy, view)
    assert session.get('encounters', 0) == 0


def offer(monkeypatch, quality=None, train=None, shiny=None, race=False):
    from pokesim.gen2 import collection, marathon, postgame
    monkeypatch.setattr(postgame, 'quality', lambda *args: quality)
    monkeypatch.setattr(postgame, 'trainee', lambda *args: train)
    monkeypatch.setattr(postgame, 'shiny', lambda *args: shiny)
    monkeypatch.setattr(marathon, 'eligible', lambda *args: race)
    monkeypatch.setattr(marathon, 'candidate', lambda snapshot: {'kind': 'marathon'})
    monkeypatch.setattr(collection, 'postgame_league', lambda *args: True)


def test_the_arbiter_ranks_the_postgame_by_tier_then_value_per_decision(data, monkeypatch):
    from pokesim.gen2 import postgame
    from pokesim.planning.arbiter import Tier
    policy = expedition(data)
    trainee = mon(19, position=1, level=50, dvs=PERFECT)
    state = snapshot([lead()], [mon(16), trainee])
    hunt = {'kind': 'quality', 'species': 16, 'row': row(5), 'expected': postgame.search_expected(30)}
    train = {'kind': 'train', 'identity': postgame.ident(trainee), 'species': 19, 'level_goal': 60}
    search = {'kind': 'shiny', 'row': row(7, None), 'shinies': 0}
    offer(monkeypatch, hunt, train, search)
    by_kind = {kind: postgame.candidate(policy, state, activity) for kind, activity in
               (('quality', hunt), ('train', train), ('shiny', search))}
    # Training outranks better copies, which sit in Gen I's hunt tier with the shiny search.
    from pokesim.policies.collection import HUNT_TIER
    assert by_kind['train'].tier == Tier.UPGRADE < by_kind['quality'].tier == HUNT_TIER == by_kind['shiny'].tier
    assert by_kind['quality'].score > by_kind['shiny'].score
    assert postgame.choose(policy, state, clock(), 'day') is train
    offer(monkeypatch, hunt, shiny=search)
    assert postgame.choose(policy, state, clock(), 'day') is hunt
    # A due race outranks both, and its own cooldown keeps it rare.
    offer(monkeypatch, hunt, train, search, race=True)
    assert postgame.choose(policy, state, clock(), 'day') == {'kind': 'marathon'}
    # With nothing else on offer the shiny search runs, ahead of the League, and its map counts as searched.
    offer(monkeypatch, shiny=search)
    assert postgame.choose(policy, state, clock(), 'day') is search and postgame.state(policy)['shiny_maps'] == [7]
    offer(monkeypatch)
    assert postgame.choose(policy, state, clock(), 'day') == {'kind': 'league'}


def test_the_postgame_rung_prices_the_walk_to_its_map_once(data):
    """The rungs add the walk to a goal's map, MAP_FRAMES a map (Rungs.travel). The postgame price added it again
    from the activity's own map count, 150 decisions a map, for a better-DV hunt and a shiny search alike."""
    from pokesim.gen2 import collection, postgame
    from pokesim.planning.arbiter import Tier
    policy = expedition(data)
    policy.nav, policy.menu = SimpleNamespace(walk=lambda snapshot, target: [None] * 3), None
    state = snapshot([lead()], [mon(16)])
    hunt = {'kind': 'quality', 'species': 16, 'row': row(5), 'started': policy.decisions, 'caught': 0}
    search = {'kind': 'shiny', 'row': row(7, None), 'shinies': 0}
    walks = {'quality': lambda maps: postgame.search_expected(30, maps),
             'shiny': lambda maps: postgame.search_expected(100, maps, odds=1 / postgame.SHINY_ODDS)}
    away = next(name for name, mid in data.map_ids.items() if mid != state.map)
    for activity in (hunt, search):
        prices = []
        for maps in (0, 3):
            postgame.state(policy)['activity'] = dict(activity, expected=walks[activity['kind']](maps))
            prices.append(collection.postgame_price(policy, state)[2])
        # Three maps away the price is the same work on site, and the rung's candidate adds the walk once.
        assert prices[0] == prices[1], activity['kind']
        rungs = collection.Rungs(policy, state)
        goal = SimpleNamespace(key='postgame', label='postgame', map_name=away, x=1, y=1, face=None)
        rungs.offer('postgame', Tier.RACE, 0, 0, lambda: goal, price=lambda goal: collection.postgame_price(policy, state))
        assert rungs.candidates[-1].expected_frames == prices[0] + 3 * collection.MAP_FRAMES, activity['kind']


def test_a_better_copy_hunt_is_worth_its_catch_times_the_chance_a_kept_one_turns_up_in_its_budget(data):
    # The battle keeps a met copy with the share hunt_share finds, at most the best copy's tail ``odds``
    # over RARITY_STEP. The hunt stands down after three times its expected decisions, so it meets three
    # catches' worth of battles, and a kept copy turns up in them with F = 1 - (1 - chance) ** 3.
    from pokesim.gen2 import collection, postgame
    from pokesim.pcvalue import RARITY_STEP
    from pokesim.planning.values import QUALITY
    policy = expedition(data)
    state = snapshot([lead()], [mon(16)])
    odds = postgame.best_tail(data, state, 16)
    chance = collection.hunt_share(policy, state, 16)
    assert 0 < chance <= odds / RARITY_STEP < odds < 1
    hunt = {'kind': 'quality', 'species': 16, 'row': row(5), 'expected': postgame.search_expected(30)}
    assert postgame.quality_chance(policy, state, hunt) == pytest.approx((chance, 1 - (1 - chance) ** 3))
    expected = QUALITY * (odds - chance / 2) * (1 - (1 - chance) ** 3)
    assert postgame.candidate(policy, state, hunt).value == pytest.approx(expected)


def test_a_better_copy_hunt_opens_only_when_the_battle_keeps_a_perfect_copy(data, monkeypatch):
    # Six in the party and one free box slot, so only an upgrade may take the slot (pcvalue.reserve_allows).
    # The one Pidgey held is in the party and may not go, so no catch is an upgrade.
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [row(5)]})
    monkeypatch.setattr(postgame, 'reachable', lambda policy, snapshot, rows: rows[0])
    policy = expedition(data)
    party = [mon(157 + 3 * index, box=None, position=index, dvs=PERFECT, moves=(57, 15, 53, 0), level=100,
                 trainer_id=1) for index in range(5)] + [mon(16, box=None, position=5)]
    full = snapshot(party)
    full.box_counts = (19,) + (20,) * 13
    assert [species for species, _ in postgame.actionable(policy, full, 'day')] == []
    room = snapshot([lead()], [mon(16)])
    assert [species for species, _ in postgame.actionable(policy, room, 'day')] == [16]


def test_training_goes_ahead_of_a_better_copy_hunt_and_a_shiny_search(data, monkeypatch):
    from pokesim.gen2 import postgame
    policy = expedition(data)
    trainee = mon(19, position=1, level=50, dvs=PERFECT)
    state = snapshot([lead()], [mon(16), trainee])
    hunt = {'kind': 'quality', 'species': 16, 'row': row(5), 'expected': postgame.search_expected(30)}
    train = {'kind': 'train', 'identity': postgame.ident(trainee), 'species': 19, 'level_goal': 60}
    search = {'kind': 'shiny', 'row': row(7, None), 'shinies': 0}
    offer(monkeypatch, hunt, train, search)
    assert postgame.choose(policy, state, clock(), 'day') is train
    offer(monkeypatch, train=train, shiny=search)
    assert postgame.choose(policy, state, clock(), 'day') is train


def test_a_shiny_search_asks_the_arbiter_again_after_each_battle(data, monkeypatch):
    from pokesim.gen2 import postgame
    from pokesim.gen2.policy import Goal
    policy = expedition(data)
    view = snapshot([lead()], [mon(16)])
    view.map, view.in_battle = 5, 0
    session = {'kind': 'shiny', 'row': row(5, None), 'started': 1000, 'shinies': 0, 'encounters': 0, 'in_battle': False}
    postgame.state(policy)['activity'] = session
    asked = []
    offer(monkeypatch)
    monkeypatch.setattr(postgame, 'offers', lambda *args, **kwargs: asked.append(1) or {})
    # Nothing is asked before the first battle, or while one is on.
    assert not postgame.outranked(policy, view, session, 'day') and not asked
    session['encounters'], view.in_battle = 1, 1
    assert not postgame.outranked(policy, view, session, 'day') and not asked
    view.in_battle = 0
    assert not postgame.outranked(policy, view, session, 'day') and len(asked) == 1
    # Each battle is asked about once.
    assert not postgame.outranked(policy, view, session, 'day') and len(asked) == 1
    # A race that came due takes over once the next battle is over.
    session['encounters'] = 2
    monkeypatch.setattr(postgame, 'offers', lambda *args, **kwargs: {'marathon': {'kind': 'marathon'}})
    assert postgame.outranked(policy, view, session, 'day')
    session['encounters'] = 3
    monkeypatch.setattr(postgame, 'choose', lambda *args: None)
    assert postgame.step(policy, view, clock(), Goal, 'day') is None
    assert postgame.state(policy)['activity'] is None and postgame.state(policy)['finished'] == 1


def test_a_league_run_is_the_fallback_once_nothing_else_is_left(data, monkeypatch):
    from pokesim.gen2 import collection, postgame
    offered = []
    for kind in ('quality', 'trainee', 'shiny'):
        monkeypatch.setattr(postgame, kind, lambda *args, kind=kind: offered.append(kind))
    monkeypatch.setattr(collection, 'postgame_league', lambda *args: True)
    policy = expedition(data)
    assert postgame.choose(policy, snapshot([lead()]), clock(), 'day') == {'kind': 'league'}
    assert sorted(offered) == ['quality', 'shiny', 'trainee']
    # A team not ready for the League has nothing to do here, as before.
    monkeypatch.setattr(collection, 'postgame_league', lambda *args: False)
    assert postgame.choose(policy, snapshot([lead()]), clock(), 'day') is None


def test_postgame_work_steps_aside_for_a_pokedex_hunt(data, monkeypatch):
    from pokesim.gen2 import breeding, postgame, training
    from pokesim.gen2.policy import Goal
    policy = expedition(data)
    postgame.state(policy)['activity'] = {'kind': 'shiny', 'row': row(1, None), 'started': 1000, 'shinies': 0}
    state = snapshot([lead()], [mon(16)])
    assert postgame.shiny_session(policy, state)
    policy.collection['target'] = row(7, 251)
    # The hunt's goal holds the plan, so policy.story suspends the search.
    postgame.state(policy)['activity']['suspended'] = True
    assert not postgame.shiny_session(policy, state) and postgame.quality_species(policy) is None
    # A postgame trainee waits behind collection work instead of pulling the run to Mt. Silver.
    monkeypatch.setattr(breeding, 'hatching', lambda *args: None)
    project = {'identity': postgame.ident(state.stored[0]), 'target': 16, 'item': None, 'species': 16,
               'terminal': True, 'level_goal': 40, 'postgame': True}
    policy.collection['training'] = project
    assert training.journey(policy, state, clock(), Goal) is None and policy.collection['training'] is project


def test_a_higher_priority_errand_suspends_hunt_battle_rules(data):
    from pokesim.gen2 import postgame
    from pokesim.gen2.policy import Policy
    policy = Policy(data)
    view = snapshot([lead()])
    view.map = data.map_ids['POKECENTER_2F']
    for kind in ('quality', 'shiny'):
        activity = {'kind': kind, 'species': 16, 'row': row(view.map), 'started': 0, 'shinies': 0}
        postgame.state(policy)['activity'] = activity
        assert postgame.quality_species(policy) == 16 if kind == 'quality' else postgame.shiny_session(policy, view)
        assert policy.journey(view, clock()).key == 'return_from_cable'
        assert postgame.quality_species(policy) is None
        assert not postgame.shiny_session(policy, view)


def test_a_stalled_search_stands_down_across_a_reload(data):
    from pokesim.gen2 import postgame
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import carry_over, stalled_objectives, standing_down
    session = {'kind': 'shiny', 'row': row(5, None), 'started': 1000, 'shinies': 0}
    policy = expedition(data)
    postgame.state(policy)['activity'] = dict(session)
    policy.goal = Goal('collection_hunt', 'Search for a shiny in Route 29', 'ROUTE_29', 1, 1)
    stalled = stalled_objectives(policy)
    assert stalled['keys'] == ['shiny:5']
    restored = expedition(data)
    postgame.state(restored)['activity'] = dict(session)
    carry_over(restored, stalled)
    assert postgame.state(restored)['activity'] is None and standing_down(restored, 'shiny:5')


def test_unloaded_encounter_tiles_get_a_bounded_retry(data, monkeypatch):
    from pokesim.gen2 import collection, postgame
    from pokesim.gen2.policy import Goal
    policy = expedition(data)
    view = snapshot([lead()])
    view.map, view.x, view.y = data.map_ids['ROUTE_29'], 2, 3
    activity = {'kind': 'shiny', 'row': row(view.map, None), 'started': 0, 'shinies': 0}
    postgame.state(policy)['activity'] = activity
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **kwargs: [])
    for _ in range(20):
        wait = collection.hunt(policy, view, Goal, target=activity['row'])
        # The wait says so, so the Bicycle loan may start while the map loads (policy/story.py).
        assert wait.key == 'collection_wait' and wait.waits
        assert postgame.state(policy)['activity'] is activity
    assert collection.hunt(policy, view, Goal, target=activity['row']) is None
    assert postgame.state(policy)['activity'] is None


def test_both_hunts_take_the_grass_the_bot_already_stands_in(data, monkeypatch):
    """The region router answers an empty route for a patch in the region the player is in."""
    from pokesim.gen2 import collection, postgame
    from pokesim.gen2.routes import Regions
    mid = data.map_ids['ROUTE_29']
    entry = data.maps[mid]
    grass = [(x, y, None) for y in range(entry['height']) for x in range(entry['width'])
             if entry['collision'][y * entry['width'] + x] in (0x10, 0x14, 0x18, 0x1C)]
    policy = expedition(data)
    policy.nav = SimpleNamespace(regions=Regions(data), walk=lambda snapshot, target: [] if target == snapshot.map else None)
    view = snapshot([lead()])
    view.map, (view.x, view.y, _) = mid, grass[0]
    assert policy.nav.regions.route(view, mid, [point[:2] for point in grass], cut=True, surf=True) == []
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **kwargs: grass)
    monkeypatch.setattr(postgame, 'huntable', lambda *args: {16: [row(mid)]})
    assert postgame.reachable(policy, view, [row(mid)])['map'] == mid
    assert postgame.shiny(policy, view, 0)['row']['map'] == mid
