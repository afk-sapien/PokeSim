"""How a Gen II adventure works through its request queue (gen2/requests.py): the order, the waits and the lane."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokecore.gen2.ram import Mon, Snapshot
from pokesim import invariants
from pokesim.gen2 import collection, kanto, kinds, requests
from pokesim.gen2.collection import ERRAND_FRAMES, Rungs
from pokesim.gen2.policy import Goal, Policy
from pokesim.gen2.standdown import rung_key, stand_down, train_key
from pokesim.gen2.training import identity
from pokesim.gen2.turns import Turns
from pokesim.planning import decide, values
from pokesim.planning.arbiter import Tier
from pokesim.planning.queue import AFTER_CHAMPION, RESTS
from pokesim.runtime.requests import Requests
from pokesim.runtime.supervision import Tables
from pokesim.trade.preferences import assign, tagged
from tests.game_data import gen2_game
from tests.test_gen2_battle_start import Cartridge


def hunt(ident='a', species=16, success='any', **target):
    return {'id': ident, 'kind': 'hunt', 'label': f'Hunt {species}', 'hours': 2, 'target': {
        'species': species, 'success': success, 'rating': None, 'place': None, 'method': 'wild', **target}}


def train(key, level=50, evolve=True, ident='t'):
    return {'id': ident, 'kind': 'train', 'label': 'Train it', 'hours': 2,
            'target': {'key': key, 'level': level, 'evolve': evolve}}


def evolve(key, into, item, ident='e'):
    return {'id': ident, 'kind': 'evolve', 'label': 'Evolve it', 'hours': 2, 'target': {'key': key, 'into': into, 'item': item}}


def queue(*rows):
    asked = Requests()
    for row in rows:
        asked.edit({'op': 'add', 'request': row})
    return asked


def mon(data, species, level=30, **fields):
    row = Mon(species, data.species[species]['name'].upper(), level, 90, 90, 0, 0, (33, 0, 0, 0), (35, 0, 0, 0), (35, 0, 0, 0),
              (90, 50, 50, 50, 50, 50), level ** 3, (9, 9, 9, 9, 9), (0,) * 5, 100, 70, data=data)
    return replace(row, **fields)


def adventure(data, *party, stored=(), rows=(), at='ROUTE_29', time=1, items=((5, 20),), champion=1, **fields):
    """(policy, snapshot, memory) of a Champion on a route with ``rows`` in its queue."""
    party = party or (mon(data, 157, 80),)
    snapshot = Snapshot(
        frame=3600, map=data.map_ids[at], x=5, y=5, player_name='GOLD', rival_name='SILVER', party=party, stored=tuple(stored),
        box_counts=(len(stored),) + (0,) * 13, active_box=0, owned=frozenset({16, *(row.species for row in party)}),
        seen=frozenset({16}), badges=0xffff, items=items, pockets={'balls': tuple(items)}, money=90000, coins=0, in_battle=0,
        enemy_species=0, enemy_level=0, enemy_hp=0, enemy_max_hp=0, trainer_class=0, battle_type=0, playtime=(1, 0, 0),
        hall_of_fame_count=champion, event_flags=bytes(256), tiles=(), objects=(), valid=True, data=data)
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.monitor_tables = Tables(clock=lambda: policy.clock)
    policy.memory = Cartridge(data, wTimeOfDay=time)
    policy.requests = queue(*rows)
    return policy, replace(snapshot, **fields), collection.Memory(policy.memory, data)


def key_of(snapshot, wanted):
    rows = [row.to_dict(egg_view=True) for row in (*snapshot.party, *snapshot.stored)]
    assign(rows)
    return next(tagged(row['trade_key']) for row, held in zip(rows, (*snapshot.party, *snapshot.stored)) if held is wanted)


def goal(key, **fields):
    return SimpleNamespace(key=key, label=f'Label {key}', map_name='HERE', x=1, y=1, face=None, trip=None, waits=False, **fields)


@pytest.fixture
def ladder(monkeypatch):
    """A policy whose requests answer from ``answers``: {id: (goal, why)}."""
    owner = SimpleNamespace(
        data=SimpleNamespace(map_ids={'HERE': 1}, maps={1: {'constant': 'HERE'}}), monitor_tables={}, menu=None, completed={},
        nav=SimpleNamespace(walk=lambda snapshot, target: []), collection={'target': None}, decisions=10, clock=10,
        no_route_waiting=lambda goal: False, in_league=lambda snapshot: False, answers={}, built=[], turns=Turns())

    def build(policy, snapshot, mem, Goal, row):
        owner.built.append(row.id)
        policy.collection['started'] = row.id
        return owner.answers.get(row.id, (goal('collection_hunt'), None))
    monkeypatch.setattr(requests, 'BUILDS', dict.fromkeys(('hunt', 'train', 'evolve'), ('hunt', build)))
    monkeypatch.setattr(Rungs, 'unarmed', lambda self, name, goal: None)
    owner.requests = queue(hunt('a'), hunt('b', 19))

    def weigh(upkeep=False):
        rungs = Rungs(owner, SimpleNamespace(map=1))
        if upkeep:
            rungs.offer('restock', Tier.UPKEEP, values.SMALL, 50 * ERRAND_FRAMES, lambda: goal('restock'))
        requests.offer(rungs, None, None)
        for name, tier in (('story', Tier.STORY), ('gift', Tier.PROGRESS)):
            rungs.offer(name, tier, values.NEW_ENTRY, 0, lambda: pytest.fail('asked behind a request')
                        if rungs.request else goal('gift'))
        return rungs, rungs.decision().pick
    owner.weigh = weigh
    return owner


def test_the_first_request_runs_before_the_bots_own_work(ladder):
    rungs, pick = ladder.weigh()
    assert pick.source == 'request' and ladder.built == ['a']
    rungs.take(pick)
    assert ladder.requests.running == 'a' and ladder.collection['started'] == 'a'
    assert (ladder.ladder_rung, ladder.collection['phase']) == ('request', 'hunt')


def test_each_request_before_the_one_that_runs_waits_with_its_reason(ladder):
    ladder.answers['a'] = None, 'It appears only at night'
    rungs, pick = ladder.weigh()
    assert ladder.collection == {'target': None}
    rungs.take(pick)
    assert ladder.requests.running == 'b' and ladder.requests.waits == {'a': 'It appears only at night'}
    # Later it can run again, and the one behind it gives way.
    ladder.answers.clear()
    rungs, pick = ladder.weigh()
    rungs.take(pick)
    assert ladder.requests.running == 'a' and ladder.requests.waits == {}


def test_a_shiny_hunt_back_from_its_turn_lets_the_bot_go_first(ladder):
    ladder.requests = queue({**hunt('a', success='shiny'), 'encounters': 1})
    rungs, pick = ladder.weigh()
    rungs.take(pick)
    ladder.requests.saw()
    ladder.requests.tick(100)
    _, pick = ladder.weigh()
    assert pick.source in {'story', 'gift'} and ladder.requests.waits == {'a': RESTS}
    ladder.requests.own('a job', 1, 160)
    ladder.requests.own('another', 1, 220)
    assert ladder.weigh()[1].source == 'request'


def test_the_bots_own_work_goes_on_when_every_request_waits(ladder):
    ladder.answers.update(a=(None, 'Needs Surf'), b=(None, 'Needs Headbutt'))
    _, pick = ladder.weigh()
    assert pick.source in {'story', 'gift'} and ladder.requests.running is None
    assert ladder.requests.waits == {'a': 'Needs Surf', 'b': 'Needs Headbutt'}


def test_upkeep_goes_first_and_ends_no_request(ladder):
    rungs, pick = ladder.weigh(upkeep=True)
    assert pick.source == 'restock' and [row.id for row in ladder.requests] == ['a', 'b'] and ladder.requests.waits == {}
    ladder.requests.run('a')
    ladder.weigh(upkeep=True)
    assert ladder.requests.running == 'a'


@pytest.mark.parametrize('block, why', [
    (lambda owner: stand_down(owner, rung_key('request:a')), requests.STUCK),
    (lambda owner: setattr(owner, 'no_route_waiting', lambda goal: owner.built[-1] == 'a'), requests.NO_WAY)])
def test_a_request_that_stood_down_or_has_no_way_waits_and_is_tried_again(ladder, block, why):
    ladder.requests.run('a')
    block(ladder)
    rungs, pick = ladder.weigh()
    rungs.take(pick)
    assert ladder.requests.running == 'b' and ladder.requests.waits == {'a': why}
    assert [row.id for row in ladder.requests] == ['a', 'b']
    ladder.clock, ladder.no_route_waiting = 10 ** 9, lambda goal: False
    rungs, pick = ladder.weigh()
    rungs.take(pick)
    assert ladder.requests.running == 'a'


def test_a_planner_reason_reads_as_plain_words():
    assert requests.words(decide.NO_ROUTE) == requests.NO_WAY
    assert requests.words(decide.Failure(decide.NEEDS, 'needs more balls')) == 'Needs more balls'


def test_a_survey_leaves_the_queue_alone(ladder):
    ladder.requests.run('a')
    ladder.ladder_survey = True
    rungs = Rungs(ladder, SimpleNamespace(map=1))
    requests.offer(rungs, None, None)
    assert not ladder.built and rungs.request is None and ladder.requests.running == 'a'


def test_every_request_waits_for_the_champion():
    data = gen2_game('gold')
    policy, snapshot, _ = adventure(data, rows=[hunt(), hunt('b', 19)], champion=0)
    requests.suspend(policy, snapshot)
    assert policy.requests.waits == {'a': AFTER_CHAMPION, 'b': AFTER_CHAMPION}
    policy.requests.waits.clear()
    requests.suspend(policy, replace(snapshot, hall_of_fame_count=1))
    assert policy.requests.waits == {}


def kanto_step(policy, snapshot, mem):
    policy.story_step = lambda snapshot, key, title: goal(key)
    return kanto.journey(policy, snapshot, mem, Goal).key


def test_between_the_champion_and_red_a_request_runs_before_the_next_story_step(monkeypatch):
    data = gen2_game('gold')
    policy, snapshot, mem = adventure(data, rows=[hunt()], x=30, y=8)
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **kwargs: [(30, 9, None)])
    assert kanto_step(policy, snapshot, mem) == 'collection_hunt'
    assert policy.requests.running == 'a' and policy.ladder_rung == 'request'
    # Nothing else of the ladder was asked.
    assert [offered.source for offered in policy.collection_offers] == ['request']


def test_the_story_goes_on_while_a_request_waits():
    data = gen2_game('gold')
    policy, snapshot, mem = adventure(data, rows=[hunt(species=1)])
    assert kanto_step(policy, snapshot, mem) == 'ticket'
    assert policy.requests.waits == {'a': 'It has no place in the wild in this game'}


@pytest.mark.parametrize('place, why', [('FAST_SHIP_1F', requests.SHIP), ('WILLS_ROOM', requests.LEAGUE)])
def test_a_story_step_under_way_finishes_first(place, why):
    data = gen2_game('gold')
    policy, snapshot, mem = adventure(data, rows=[hunt()], at=place)
    assert kanto_step(policy, snapshot, mem) != 'collection_hunt'
    assert policy.requests.waits == {'a': why}


def test_a_new_request_at_the_head_takes_over_and_the_bots_project_comes_back():
    data = gen2_game('gold')
    own, asked = mon(data, 19, 20, trainer_id=7), mon(data, 16, 12)
    policy, snapshot, _ = adventure(data, mon(data, 157, 80), own, asked)
    mine = {'identity': identity(own), 'target': 20, 'item': None, 'species': 19, 'terminal': False}
    policy.collection['training'], policy.collection['share_holder'] = kinds.project(mine), {'slot': 1}
    policy.requests = queue(train(key_of(snapshot, asked)))
    row = policy.requests.queue.requests[0]
    requests.install(policy, snapshot, asked, row, target=16, item=None, terminal=True, level_goal=50)
    project = policy.collection['training']
    assert (project['identity'], project['request'], kinds.training(project)) == (identity(asked), 't', kinds.REQUEST_TRAINING)
    # A save keeps both.
    saved = json.loads(json.dumps(policy.collection))
    kinds.adopt(saved)
    assert saved['request_aside']['training']['target'] == 20
    policy.requests.edit({'op': 'cancel', 'id': 't'})
    requests.suspend(policy, snapshot)
    assert policy.collection['training']['target'] == 20 and policy.collection['share_holder'] == {'slot': 1}
    assert 'request_aside' not in policy.collection


def test_nothing_drops_or_replaces_a_request_training_whose_species_is_owned(monkeypatch):
    from pokesim.gen2 import training
    data = gen2_game('gold')
    asked = mon(data, 16, 12, held_item=data.items['EXP_SHARE'])
    policy, snapshot, mem = adventure(data, mon(data, 157, 80), asked)
    policy.requests = queue(train(key_of(snapshot, asked), level=100))
    monkeypatch.setattr(training, 'site', lambda *args: 'ROUTE_29')
    monkeypatch.setattr(training, 'walk_points', lambda *args: [(5, 5, 0)])
    row = policy.requests.queue.requests[0]
    for _ in range(3):
        found, why = requests._train(policy, snapshot, mem, Goal, row)
        assert why is None and found.key.startswith('collection_')
        assert policy.collection['training']['level_goal'] == 100 and policy.collection['training']['terminal']


def test_a_twin_that_cannot_be_told_apart_and_a_missing_pokemon_wait():
    data = gen2_game('gold')
    first, second = mon(data, 16, 12, nick='ONE'), mon(data, 16, 12, nick='TWO')
    policy, snapshot, mem = adventure(data, mon(data, 157, 80), first, second)
    policy.requests = queue(train(key_of(snapshot, second)))
    row = policy.requests.queue.requests[0]
    assert requests._train(policy, snapshot, mem, Goal, row) == (None, requests.ALIKE)
    assert requests._train(policy, replace(snapshot, party=snapshot.party[:1]), mem, Goal, row) == (None, requests.NOT_HERE)
    lent = replace(snapshot, party=snapshot.party[:1], daycare=(second, None))
    assert requests._train(policy, lent, mem, Goal, row) == (None, requests.IN_CARE)


@pytest.mark.parametrize('level, evolve_into, done', [(49, None, False), (50, None, True), (50, 17, True)])
def test_a_training_is_done_at_its_level_also_once_evolved(level, evolve_into, done):
    data = gen2_game('gold')
    asked = mon(data, 16, 12)
    policy, snapshot, _ = adventure(data, mon(data, 157, 80), asked)
    policy.requests = queue(train(key_of(snapshot, asked)))
    grown = replace(asked, level=level, species=evolve_into or 16)
    requests.observe(policy, replace(snapshot, party=(snapshot.party[0], grown)))
    assert len(policy.requests) == (0 if done else 1)
    # Never in a battle, whose result a loss could still take back.
    if done:
        policy.requests = queue(train(key_of(snapshot, asked)))
        policy.reads = SimpleNamespace(enemy=SimpleNamespace(species=0))
        requests.observe(policy, replace(snapshot, party=(snapshot.party[0], grown), in_battle=1))
        assert len(policy.requests) == 1


def test_a_stall_stands_down_what_the_request_was_doing():
    data = gen2_game('gold')
    asked = mon(data, 16, 12)
    policy, snapshot, _ = adventure(data, mon(data, 157, 80), asked)
    policy.picked, policy.ladder_pick, policy.ladder_rung = ('request', 'collection_hunt'), 'request:a', 'request'
    policy.goal = Goal('collection_hunt', 'Hunt', 'ROUTE_29', 1, 1)
    policy.collection['request'] = kinds.request({'kind': 'request.hunt', 'request': 'a', 'species': 16, 'spot': 'grass:1'})
    assert requests.stall_key(policy, 'request', snapshot) == 'request:a:grass:1'
    policy.collection['request'] = None
    assert requests.stall_key(policy, 'request', snapshot) == rung_key('request:a')
    policy.collection['training'] = kinds.project({
        'identity': identity(asked), 'species': 16, 'target': 16, 'item': None, 'terminal': True, 'request': 't'})
    assert requests.stall_key(policy, 'request', snapshot) == train_key(identity(asked))
    policy.picked = 'hunt', 'collection_hunt'
    assert requests.stall_key(policy, 'hunt', snapshot) is None


@pytest.mark.parametrize('kind', ['hunt', 'train'])
def test_a_healthy_request_never_reads_as_quiet_however_long_it_runs(kind):
    """The watch spares a request every frame it charges while it meets wild Pokémon, past the cap of the bot's own
    hunts. Only its own limit ends it."""
    from pokesim.gen2.standdown import goal_key, hunt as hunt_counters
    from pokesim.progress_events import GoalWatch
    data = gen2_game('gold')
    asked = mon(data, 16, 12)
    policy, snapshot, _ = adventure(data, mon(data, 157, 80), asked, at='ROUTE_29')
    if kind == 'hunt':
        policy.goal = Goal('collection_hunt', 'Hunt', 'ROUTE_29', 1, 1)
        policy.collection['request'] = kinds.request({
            'kind': 'request.hunt', 'request': 'a', 'species': 16, 'spot': 'grass:1', 'suspended': False,
            'row': {'map': snapshot.map, 'method': 'grass', 'species': 16, 'chance': 1, 'time': 'any'}})
    else:
        policy.goal = Goal('collection_train', 'Train', 'ROUTE_29', 1, 1)
        policy.collection['training'] = kinds.project({
            'identity': identity(asked), 'species': 16, 'target': 16, 'item': None, 'terminal': True, 'request': 't'})
    watch = GoalWatch()
    watch.key, watch.hunt, watch.last = goal_key(policy)[0], hunt_counters(policy), 0
    clock = SimpleNamespace(frames=0, exempt=0, settled=0, hunts=0, spared={})
    host = SimpleNamespace(play_clock=clock)
    steps, long = 1500, invariants.HUNT_CAP // 1000
    for step in range(steps):
        collection.observe_search(policy, snapshot)
        policy.clock += long
        clock.frames += long
        watch.last = clock.frames
        collection.observe_search(policy, snapshot)
        frames, *charge = policy.charged
        policy.charged = (long, *charge)
        invariants.spare(host, watch, policy)
    assert clock.exempt == steps * long > invariants.HUNT_CAP
