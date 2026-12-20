"""The Gen II collection rungs: each offers its goal to the decide pipeline as its own source."""
import inspect
import os
from types import SimpleNamespace

import pytest

from pokesim.gen2 import collection, errands, tower
from pokesim.gen2.collection import ERRAND_FRAMES, INTERRUPT_FRAMES, MAP_FRAMES, Rungs
from pokesim.planning import decide, values
from pokesim.planning.arbiter import Candidate, Tier
from pokesim.planning.pin import Pin


def goal(key, map_name='HERE'):
    return SimpleNamespace(key=key, label=key, map_name=map_name, x=1, y=1, face=None)


def policy(**extra):
    data = SimpleNamespace(map_ids={'HERE': 1, 'NEAR': 2, 'FAR': 3})
    hops = {(1, 1): [], (1, 2): [None], (1, 3): [None] * 20}
    nav = SimpleNamespace(walk=lambda snapshot, target: hops.get((snapshot.map, target)))
    return SimpleNamespace(data=data, nav=nav, collection={'target': None}, monitor_tables={}, menu=None, completed={},
                           decisions=10, clock=10, **extra)


def ladder(owner):
    return Rungs(owner, SimpleNamespace(map=1))


def picked(rungs):
    """The rung the decision over ``rungs`` picks, or None."""
    pick = rungs.decision().pick
    return None if pick is None else pick.source


def build(owner, key, result, tables=None, **changes):
    def run():
        owner.collection.update(changes)
        owner.monitor_tables.update(tables or {})
        return result
    return run


def test_the_cheaper_rung_wins_in_a_tier_and_only_the_pick_writes():
    owner = policy()
    rungs = ladder(owner)
    rungs.offer('far', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES,
                build(owner, 'far', goal('far', 'FAR'), {'spent': {'far': 5}}, far=1))
    rungs.offer('near', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, build(owner, 'near', goal('near', 'NEAR'), near=1))
    rungs.offer('later', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES,
                build(owner, 'later', goal('later', 'FAR'), {'stood_down': {'later': 3}}, later=1))
    # Each rung builds in a draft, so nothing but a stand-down is written until the decision picks.
    assert owner.collection == {'target': None} and owner.monitor_tables == {'stood_down': {'later': 3}}
    pick = rungs.decision().pick
    assert pick.source == 'near' and pick.goal.key == 'near' and pick.candidate.tier == Tier.PROGRESS
    pick.commit()
    # Only the pick's writes land, and every rung's stand-down. A budget a loser spent never does.
    assert owner.collection == {'target': None, 'near': 1}
    assert owner.monitor_tables == {'stood_down': {'later': 3}}
    near = next(candidate for candidate in rungs.candidates if candidate.goal == 'near')
    assert near.expected_frames == ERRAND_FRAMES + MAP_FRAMES


def test_a_blocked_rung_is_not_offered_writes_nothing_and_a_pin_on_it_says_why():
    failure = decide.Failure(decide.NEEDS, 'needs more balls')
    for survey in (False, True):
        owner = policy(pin=Pin('hunt:hunt', 'hunt'), ladder_survey=survey)
        rungs = ladder(owner)
        rungs.offer('hunt', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES,
                    build(owner, 'hunt', goal('hunt'), target={'species': 177}), blocked=lambda goal: failure)
        rungs.offer('training', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, build(owner, 'training', goal('training')))
        assert picked(rungs) == 'training' and rungs.pin_parked is failure
        assert rungs.skipped == ([('hunt:hunt', 'hunt', failure)] if survey else [])
        assert owner.collection == {'target': None}
    owner = policy()
    rungs = ladder(owner)
    rungs.offer('hunt', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, build(owner, 'hunt', goal('hunt')),
                blocked=lambda goal: None)
    assert picked(rungs) == 'hunt'


def test_a_later_rung_builds_from_the_starting_state():
    owner = policy()
    rungs = ladder(owner)
    seen = []
    rungs.offer('first', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES,
                build(owner, 'first', goal('first'), target={'species': 7}))
    rungs.offer('second', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES,
                lambda: seen.append(owner.collection['target']) or goal('second', 'FAR'))
    assert seen == [None]


def test_a_higher_tier_wins_and_a_lower_rung_is_not_asked():
    owner = policy()
    rungs = ladder(owner)
    asked = []
    rungs.offer('rod', Tier.UPKEEP, values.NEW_ENTRY, 10 ** 6, lambda: goal('rod', 'FAR'))
    rungs.offer('gift', Tier.PROGRESS, values.NEW_ENTRY, 1, lambda: asked.append('gift') or goal('gift'))
    assert picked(rungs) == 'rod' and not asked


def test_a_hunt_rung_below_the_pick_is_not_asked():
    hunt = (Tier.FILLER, values.NEW_ENTRY, 1)
    for first, tier in (('train', Tier.UPGRADE), ('story', Tier.STORY)):
        owner = policy()
        rungs = ladder(owner)
        rungs.offer(first, tier, values.SMALL, 10 ** 6, lambda: goal(first, 'FAR'))
        rungs.offer('postgame', Tier.FILLER, values.SMALL, 1, lambda: pytest.fail('asked'),
                    price=lambda found: hunt)
        assert picked(rungs) == first


def test_a_rung_that_offers_nothing_keeps_its_stand_down():
    owner = policy()
    rungs = ladder(owner)
    rungs.offer('hunt', Tier.PROGRESS, values.NEW_ENTRY, 0, build(owner, 'hunt', None, {'stood_down': {'hunt:7': 3}}))
    assert picked(rungs) is None and owner.monitor_tables['stood_down'] == {'hunt:7': 3}


def test_a_stand_down_lands_when_its_rung_is_passed_over_or_blocked():
    from pokesim.gen2.collection import REFUSED_HUNTS
    from pokesim.gen2.standdown import exhausted, stand_down, standing_down
    from pokesim.planning.monitor import SPENT
    needs = decide.Failure(decide.NEEDS, 'needs more balls')
    for blocked in (None, lambda found: needs):
        owner = policy()
        owner.monitor_tables[SPENT] = {'hunt:7': 4, 'wait:9': 2}
        rungs = ladder(owner)

        def hunt():
            # The rung stands a refused hunt down and offers the next target, as the Pokédex hunt does.
            stand_down(owner, 'hunt:7')
            owner.monitor_tables[REFUSED_HUNTS] = {'hunt:7': [10, 'pc']}
            exhausted(owner, 'wait:9', 10)
            owner.collection['target'] = {'species': 9}
            return goal('hunt:9', 'FAR')

        rungs.offer('hunt', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, hunt, blocked=blocked)
        rungs.offer('near', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, build(owner, 'near', goal('near', 'NEAR')))
        pick = rungs.decision().pick
        assert pick.source == 'near'
        pick.commit()
        # The stand-down records what the build saw, so it lands with its row and drops its count. The
        # decision the passed-over goal counted, and its other writes, land only when it is picked.
        assert standing_down(owner, 'hunt:7')
        assert owner.monitor_tables[REFUSED_HUNTS] == {'hunt:7': [10, 'pc']}
        assert owner.monitor_tables[SPENT] == {'wait:9': 2}
        assert owner.collection == {'target': None}


def test_the_day_care_walk_is_passive_and_runs_only_without_other_work():
    owner = policy()
    rungs = ladder(owner)
    rungs.offer('breed', Tier.PROGRESS, values.NEW_ENTRY, 0, lambda: goal('collection_hatch'))
    assert picked(rungs) is None and [(name, g.key) for name, g in rungs.passive] == [('breed', 'collection_hatch')]
    rungs.offer('training', Tier.PROGRESS, values.NEW_ENTRY, 10 ** 6, lambda: goal('collection_train', 'FAR'))
    assert picked(rungs) == 'training'
    assert any(candidate.passive for candidate in rungs.candidates)


def test_two_rungs_that_offer_one_goal_are_one_offer():
    owner = policy()
    rungs = ladder(owner)
    rungs.offer('gifts', Tier.PROGRESS, values.SMALL, ERRAND_FRAMES, lambda: goal('shared'))
    rungs.offer('stones', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, lambda: goal('shared'))
    assert [offered.source for offered in rungs.offers] == ['stones']
    rungs.offer('phones', Tier.PROGRESS, values.SMALL, ERRAND_FRAMES, lambda: goal('shared'))
    assert [offered.source for offered in rungs.offers] == ['stones'] and picked(rungs) == 'stones'


def test_cutting_into_the_running_rung_pays_the_interrupt():
    owner = policy(ladder_record='hunt')
    rungs = ladder(owner)
    rungs.offer('hunt', Tier.PROGRESS, values.NEW_ENTRY, 3 * ERRAND_FRAMES, lambda: goal('collection_hunt'))
    # Cheaper by less than the walk back to the hunt, so the hunt goes on.
    rungs.offer('gift', Tier.PROGRESS, values.NEW_ENTRY, 3 * ERRAND_FRAMES - INTERRUPT_FRAMES // 2, lambda: goal('gift'))
    assert picked(rungs) == 'hunt'
    gift = next(candidate for candidate in rungs.candidates if candidate.goal == 'gift')
    assert gift.interrupt_frames == INTERRUPT_FRAMES


def test_the_clock_wait_is_a_passive_candidate_worth_its_catch():
    owner = policy()
    owner.data = SimpleNamespace(encounters=[], species={})
    mem = SimpleNamespace(byte=lambda name: 0)
    original = collection.clock_wait
    try:
        collection.clock_wait = lambda *args: 'Lapras waits for Friday'
        import pokesim.gen2.ledger as ledger
        room = ledger.catch_room
        ledger.catch_room = lambda *args: True
        try:
            wait = collection.waiting(owner, SimpleNamespace(), mem, 'day')
            assert wait.passive and wait.value == values.NEW_ENTRY
            assert collection.named_wait(owner, SimpleNamespace(), mem, 'day') == 'Lapras waits for Friday'
            ledger.catch_room = lambda *args: False
            assert collection.waiting(owner, SimpleNamespace(), mem, 'day').value == 0
            assert collection.named_wait(owner, SimpleNamespace(), mem, 'day') is None
        finally:
            ledger.catch_room = room
    finally:
        collection.clock_wait = original
    from pokesim.planning import arbiter
    hunt = Candidate('hunt', Tier.PROGRESS, values.SMALL, 10 ** 7)
    assert arbiter.choose([wait, hunt]) is hunt


def test_the_old_timers_are_gone():
    assert not hasattr(tower, 'RETRY_AFTER')
    for module in (collection, tower):
        source = inspect.getsource(module)
        assert "'attempts'" not in source and 'tower_after\'] =' not in source
    shop = inspect.getsource(__import__('pokesim.gen2.errands', fromlist=['Shop']).Shop.offer)
    for name in ('MAHOGANY_MART_1F', 'BLACKTHORN_MART', 'ICE_PATH_', 'len(route) > 5', 'BLACKTHORN_GYM_1F'):
        assert name not in shop
    assert 'clock_wait(policy' not in inspect.getsource(collection.postgame_league)


def test_a_hunt_with_no_tile_stands_down_instead_of_timing_a_retry(monkeypatch):
    owner = policy()
    owner.data.maps = {1: {'constant': 'HERE'}}
    owner.collection['target'] = {'species': 7, 'map': 1, 'method': 'grass', 'time': 'any'}
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **kwargs: [])
    Goal = lambda *args, **kwargs: SimpleNamespace(key=args[0], **kwargs)  # noqa: E731
    wait = collection.hunt(owner, SimpleNamespace(map=1, x=1, y=1), Goal)
    assert wait.key == 'collection_wait' and wait.waits
    assert owner.collection['target'] is None and 'attempts' not in owner.collection
    from pokesim.gen2.standdown import hunt_key, standing_down
    assert standing_down(owner, hunt_key(7))


@pytest.fixture(scope='module', params=['gold', 'crystal'])
def real_data(request):
    from pokesim.gen2.data import GameData
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


def test_a_checkpoint_keeps_the_running_rung_so_cutting_in_still_pays(real_data):
    """The ladder's record, the rung the last decision picked, is saved with the policy, so the first decision
    after a load still charges INTERRUPT_FRAMES to a rung that cuts into it. A save from before the record reads
    as none. The pick itself is not saved."""
    import json
    from pokesim.gen2.policy import Policy
    saved = Policy(real_data, starter='cyndaquil')
    saved.ladder_record = 'hunt'
    owner = Policy(real_data, starter='cyndaquil')
    owner.load_state_dict(json.loads(json.dumps(saved.state_dict())))
    assert getattr(owner, 'ladder_record', None) == 'hunt' and getattr(owner, 'ladder_rung', None) is None
    rungs = Rungs(owner, SimpleNamespace(map=0))
    rungs.offer('gift', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, lambda: goal('gift'))
    assert rungs.candidates[0].interrupt_frames == INTERRUPT_FRAMES
    older = {key: value for key, value in saved.state_dict().items() if key != 'ladder_record'}
    owner.load_state_dict(json.loads(json.dumps(older)))
    assert owner.ladder_record is None


def test_puzzle_maps_come_from_the_map_data(real_data):
    names = {real_data.maps[mid]['constant'] for mid in errands.puzzle_maps(real_data)}
    assert {'ICE_PATH_1F', 'ICE_PATH_B1F', 'ICE_PATH_B3F', 'MAHOGANY_GYM', 'BLACKTHORN_GYM_1F', 'BLACKTHORN_GYM_2F'} <= names
    assert not names & {'MAHOGANY_MART_1F', 'BLACKTHORN_MART', 'GOLDENROD_CITY', 'ROUTE_44'}


def test_a_shop_trip_weighs_its_walk_puzzles_and_what_it_breaks_off(real_data):
    ids = real_data.map_ids
    owner = SimpleNamespace(data=real_data, completed={}, goal=None, in_league=lambda snapshot: False,
                            in_transmitter_room=lambda snapshot: False)
    town = SimpleNamespace(map=ids['GOLDENROD_CITY'], pockets={'balls': [(5, 3)]})
    assert errands.worth_trip(owner, town, 'buy_balls', 5)
    assert not errands.worth_trip(owner, town, 'buy_balls', 6)
    # The shop already chosen is walked to however far it is, but never through a puzzle.
    assert errands.worth_trip(owner, town, 'buy_balls', 20, current=True)
    assert not errands.worth_trip(owner, town, 'buy_balls', 2, [ids['ICE_PATH_B1F']], current=True)
    # After Red, and with no ball left, a longer trip is worth it.
    owner.completed = {'red': 1}
    assert errands.worth_trip(owner, town, 'buy_balls', 20)
    empty = SimpleNamespace(map=ids['GOLDENROD_CITY'], pockets={'balls': []})
    assert errands.worth(owner, empty) == errands.EMPTY_FRAMES
    # Nothing is worth breaking off a puzzle, the League or a story dungeon for.
    ice = SimpleNamespace(map=ids['ICE_PATH_B1F'], pockets={'balls': []})
    assert errands.exit_cost(owner, ice) == errands.SEQUENCE_FRAMES
    assert not errands.worth_trip(owner, ice, 'buy_balls', 1)
    owner.completed = {}
    owner.goal = SimpleNamespace(map_name='GOLDENROD_UNDERGROUND_WAREHOUSE')
    warehouse = SimpleNamespace(map=ids['GOLDENROD_UNDERGROUND_WAREHOUSE'], pockets={'balls': [(5, 3)]})
    assert errands.exit_cost(owner, warehouse) == errands.SEQUENCE_FRAMES
    owner.goal = SimpleNamespace(map_name='GOLDENROD_CITY')
    assert errands.exit_cost(owner, warehouse) == 0


def test_a_pin_on_a_parked_training_pc_step_starts_once_the_step_can_run():
    """Astra 7, 0.7.16 review. #961 gave training's PC step its walk as its trip (training.journey pc_step), so
    the step is offered under the walk's key, training:collection_train. Parked, as when its setups stood down
    (count_setup), it was listed and matched under its own key, training:collection_train_pc, so a pin set from
    the list was dropped as not available once the stand-down ended. The pin it waited for must start."""
    from pokesim.gen2.standdown import setup_key, stand_down
    walk = goal('collection_train', 'FAR')
    step = SimpleNamespace(**vars(goal('collection_train_pc')), trip=walk)
    owner = policy(ladder_survey=True)
    stand_down(owner, setup_key('training:collection_train'))
    rungs = ladder(owner)
    rungs.offer('training', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, lambda: step)
    # The manager pins the parked step under the key the catalogue lists it by.
    (listed, _, failure), = rungs.skipped
    assert failure == decide.STOOD_DOWN
    owner.ladder_survey, owner.pin = False, Pin(listed, 'Prepare the trainee for training')

    def decision():
        rungs = ladder(owner)
        rungs.offer('near', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, lambda: goal('near', 'NEAR'))
        rungs.offer('training', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, lambda: step)
        pick = rungs.decision().pick
        rungs.settle(pick)
        return pick

    assert decision().source == 'near'
    assert owner.pin is not None and owner.pin.parked == decide.STOOD_DOWN
    # The stand-down ends, so the step can run, and the pin it waited for starts.
    owner.clock += 10 ** 9
    pick = decision()
    assert owner.pin is not None, owner.pin_events
    assert pick.source == 'training' and owner.pin.started
