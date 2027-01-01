"""What a Gold, Silver or Crystal run does after Red: its own work in turns, short visits first (gen2/turns.py)."""
import json
from types import SimpleNamespace

import pytest

from pokecore.identity import family
from pokesim.gen2 import breeding, collection, explore, npc_trades, postgame, quests, requests, training
from pokesim.gen2.collection import journey
from pokesim.gen2.policy import Goal, Policy
from pokesim.gen2.turns import Turns
from pokesim.planning.jobs import BETTER, BREED, CATCH, EVOLVE, EXPLORE, MARATHON, SHINY, TRAIN
from pokesim.planning.rotation import HUNT_TURN, TURN
from test_gen2_less_waiting import clock, expedition, lead, mon, snapshot, stub_activities
from test_gen2_requests import hunt, queue, train

ROW = {'map': 5, 'method': 'grass', 'species': None, 'time': 'any', 'chance': 30}
STEP = 60 * 60


class Run:
    """A finished run whose work is what ``open`` names, {kind: species}, and whose visits are the rungs in ``due``."""

    def __init__(self, data, monkeypatch):
        self.open, self.due, self.asked = {}, set(), []
        stub_activities(monkeypatch)
        self.policy = expedition(data)
        self.policy.completed = {'champion': 1, 'red': 1}
        self.policy.no_route_waiting = lambda goal: False
        self.policy.requests = queue()
        self.state = snapshot([lead()], [mon(16)])
        self.state.in_battle = 0
        # Whether the pair in care still has no egg.
        self.laying = False
        monkeypatch.setattr(collection, 'hunt_repeats', lambda *args: False)
        monkeypatch.setattr(collection, 'hunt_blocked', lambda *args: None)
        monkeypatch.setattr(collection.Rungs, 'unarmed', lambda *args: None)
        monkeypatch.setattr(requests, 'BUILDS', {'hunt': ('hunt', lambda *args: (self.goal('request'), None))})
        monkeypatch.setattr(collection, 'pokedex_hunt', self.catch)
        monkeypatch.setattr(training, 'journey', self.evolve)
        monkeypatch.setattr(postgame, 'journey', self.activity)
        monkeypatch.setattr(breeding, 'journey', self.breed)
        monkeypatch.setattr(explore, 'journey', lambda *args: self.goal('explore') if self.open.get(EXPLORE) else None)
        for module, name, rung in ((quests, 'gifts', 'gifts'), (npc_trades, 'journey', 'npc_trades'),
                                   (quests, 'stones', 'stones'), (quests, 'legends', 'returned')):
            monkeypatch.setattr(module, name, lambda *args, rung=rung, **kwargs: self.visit(rung, kwargs))

    def goal(self, key, species=None):
        return Goal(key, key, 'ROUTE_29', 1, 1, species=species)

    def visit(self, rung, kwargs):
        # The catch of a legendary shares the walk with a return of one.
        return self.goal(rung) if rung in self.due and (rung != 'returned' or kwargs.get('returned')) else None

    def catch(self, policy, snapshot, Goal, current_time, only=None):
        if only is not None:
            return self.goal('collection_hunt', min(only))
        self.asked.append(CATCH)
        species = self.open.get(CATCH)
        policy.collection['target'] = species and {'species': species, 'map': 5}
        return species and self.goal('collection_hunt', species)

    def evolve(self, policy, snapshot, mem, Goal, **kwargs):
        self.asked.append(EVOLVE)
        species = self.open.get(EVOLVE)
        policy.collection['training'] = species and {'identity': [1, [1] * 5], 'species': species, 'target': species + 1}
        return species and self.goal('collection_train')

    def activity(self, policy, snapshot, mem, Goal, current_time, kind, start=True):
        turn = next(turn for turn, name in postgame.ACTIVITY.items() if name == kind)
        self.asked.append(turn)
        species, running = self.open.get(turn), postgame.state(policy)['activity']
        if not species or not start and (running or {}).get('kind') != kind:
            return None
        policy.collection['postgame'] = {**postgame.state(policy), 'activity': running if running else {
            'kind': kind, 'species': species, 'row': ROW, 'identity': [1, [1] * 5], 'level_goal': 100}}
        return self.goal(f'postgame_{kind}')

    def breed(self, policy, snapshot, Goal):
        self.asked.append(BREED)
        project = policy.collection.get('breeding')
        if project is None and not self.open.get(BREED):
            return None
        policy.collection['breeding'] = project or {'target': self.open[BREED]}
        return self.goal('collection_hatch' if self.laying else 'breed')

    def decide(self, frames=STEP):
        """The kind of the turn that works after ``frames`` more, or the rung of what goes before it."""
        self.policy.clock += frames
        self.policy.decisions += 1
        self.asked.clear()
        self.policy.goal = journey(self.policy, self.state, clock(), Goal)
        rung, turns = self.policy.ladder_rung, self.policy.turns
        return turns.rotation.kind if rung is not None and rung == turns.rung else rung or 'idle'

    def turns(self, count):
        """The kinds of the next ``count`` turns, each played to its end."""
        return [self.decide(TURN) for _ in range(count)]


@pytest.fixture
def run(data, monkeypatch):
    return Run(data, monkeypatch)


ALL = {CATCH: 16, SHINY: 19, TRAIN: 21, BETTER: 23, EVOLVE: 25}


def test_every_kind_gets_a_turn_before_one_repeats(run):
    run.open = dict(ALL)
    kinds = run.turns(15)
    assert kinds[:5] == [*ALL]
    assert set(kinds[5:10]) == set(kinds[10:]) == set(ALL)
    assert all(now != then for now, then in zip(kinds, kinds[1:]))


def test_no_kind_runs_twice_in_a_row_while_another_can(run):
    run.open = {SHINY: 19, BETTER: 23}
    assert run.turns(4) == [SHINY, BETTER] * 2
    run.open = {BETTER: 23}
    assert run.turns(3) == [BETTER] * 3


def test_only_the_turn_under_way_is_asked_until_it_is_over(run):
    run.open = dict(ALL)
    assert run.decide() == CATCH
    for _ in range(HUNT_TURN // STEP - 1):
        assert run.decide() == CATCH and run.asked == [CATCH]
    run.state.in_battle = 1
    assert run.decide() == CATCH and run.asked == [CATCH]
    run.state.in_battle = 0
    assert run.decide() == SHINY and run.policy.turns.rotation.spent == 0
    assert run.policy.collection['target'] is None


def test_a_turn_with_nothing_left_to_do_gives_way_at_once(run):
    run.open = {SHINY: 19, BETTER: 23}
    assert run.decide() == SHINY
    del run.open[SHINY]
    assert run.decide() == BETTER


def test_a_turn_goes_on_with_the_next_species_for_the_time_it_has_left(run):
    run.open = {CATCH: 16, TRAIN: 21}
    assert run.decide() == CATCH and run.decide() == CATCH
    run.open[CATCH] = 19
    assert run.decide() == CATCH
    turns = run.policy.turns
    assert (turns.rotation.turns, turns.rotation.spent, turns.job.species) == (1, 2 * STEP, 19)
    assert run.decide(HUNT_TURN) == TRAIN


@pytest.mark.parametrize('rung', ['gifts', 'npc_trades', 'returned'])
def test_a_visit_goes_before_the_turn_which_goes_on_with_the_time_it_had_left(run, rung):
    run.open = dict(ALL)
    run.policy.returned = {249}
    assert run.decide() == CATCH and run.decide() == CATCH
    run.due = {rung}
    assert run.decide() == rung
    spent = run.policy.turns.rotation.spent
    assert spent == 2 * STEP
    assert run.decide(3 * TURN) == rung
    run.due.clear()
    assert run.decide() == CATCH and run.policy.turns.rotation.spent == spent
    assert run.decide() == CATCH and run.policy.turns.rotation.spent == spent + STEP


def test_a_missing_species_of_this_hour_goes_before_all_but_a_request(run, monkeypatch):
    run.open, run.due = dict(ALL), {'gifts', 'stones'}
    monkeypatch.setattr(collection, 'fleeting', lambda *args: {191})
    assert run.decide() == 'hunt' and run.policy.goal.species == 191
    run.policy.requests = queue(hunt('a'))
    run.due.clear()
    assert run.decide() == 'request'
    run.policy.requests = queue()
    monkeypatch.setattr(collection, 'fleeting', lambda *args: frozenset())
    assert run.decide() == CATCH and run.policy.turns.rotation.spent == 0


def test_the_chase_of_a_returned_beast_is_a_turn_and_no_visit(run, monkeypatch):
    run.open = {TRAIN: 21}
    run.policy.returned = {243}
    beasts = lambda *args, returned=(), **kwargs: run.goal('collection_roam_hunt', 243) if set(returned) == {243} else None  # noqa: E731
    monkeypatch.setattr(quests, 'legends', beasts)
    assert run.decide() == CATCH and run.policy.ladder_rung == 'legends'
    assert run.decide(HUNT_TURN) == TRAIN


def test_only_a_missing_species_with_hours_of_its_own_is_fleeting(data):
    policy, state = expedition(data), snapshot([lead()])
    state.owned = frozenset()
    timed = {time: collection.fleeting(policy, state, time) for time in ('morning', 'day', 'night')}
    rows = [row for row in data.encounters if row['species'] in timed['night']]
    assert rows and all(row['time'] not in {'any', 'rare trees'} for row in rows)
    for species in timed['night'] - timed['day']:
        assert not any('day' in row['time'].split('/') for row in rows if row['species'] == species)
    caught = snapshot([lead()])
    caught.owned = frozenset(range(1, 252))
    assert not collection.fleeting(policy, caught, 'night')


def test_a_turn_asks_for_short_work_once_a_minute(run, monkeypatch):
    asked, real = [], collection.short_work
    monkeypatch.setattr(collection, 'short_work', lambda *args: asked.append(1) or real(*args))
    run.open = dict(ALL)
    assert [run.decide(600) for _ in range(7)] == [CATCH] * 7
    # Once as the turn starts and once a minute later.
    assert len(asked) == 2
    run.due = {'gifts'}
    assert run.decide(3600) == 'gifts' and run.decide(1) == 'gifts'
    assert len(asked) == 4


def test_a_visit_under_way_is_finished_before_any_other_short_work(run, monkeypatch):
    asked, real = [], collection.Rungs.offer

    def offer(rungs, name, *args, **kwargs):
        before = len(rungs.asked)
        real(rungs, name, *args, **kwargs)
        asked.extend([name] * (len(rungs.asked) > before))
    monkeypatch.setattr(collection.Rungs, 'offer', offer)
    run.open, run.due = dict(ALL), {'stones'}
    assert run.decide() == 'stones'
    # A gift goes before stones when both are new, and yet the walk to the stone goes on.
    run.due = {'stones', 'gifts'}
    asked.clear()
    assert run.decide(600) == 'stones' and 'npc_trades' not in asked
    assert [run.decide(3600) for _ in range(5)] == ['stones'] * 5
    # Once it is over the next one goes at once, and then the turn.
    run.due = {'gifts'}
    assert run.decide(600) == 'gifts'
    run.due = set()
    assert run.decide(600) == CATCH


def test_a_request_and_a_missing_species_there_only_now_go_before_a_visit_under_way(run, monkeypatch):
    run.open, run.due = dict(ALL), {'stones'}
    assert run.decide() == 'stones'
    monkeypatch.setattr(collection, 'fleeting', lambda *args: {16})
    # It is looked for once a minute.
    assert run.decide(600) == 'stones' and run.decide(3600) == 'hunt'
    monkeypatch.setattr(collection, 'fleeting', lambda *args: None)
    run.policy.turns.end(run.policy)
    assert run.decide() == 'stones'
    run.policy.requests = queue(hunt('a'))
    assert run.decide(600) == 'request' and not run.policy.turns.visit


def test_a_trip_to_the_pc_waits_for_the_visit_under_way_while_a_catch_has_a_place(run, monkeypatch):
    from pokesim.gen2 import release
    from pokesim.gen2.policy.storage import goes_first
    policy, state = run.policy, run.state
    policy.in_league, policy.goal, state.can_catch = lambda snapshot: False, None, True
    monkeypatch.setattr(release, 'switch_box', lambda snapshot: 3)
    run.open = dict(ALL)
    assert collection.box_switch(policy, state) == 3 and not goes_first(policy, state)
    policy.turns.visit = 'stones'
    assert collection.box_switch(policy, state) is None and goes_first(policy, state)
    # With no place left a shiny could not be caught, so the trip goes first.
    state.can_catch = False
    assert collection.box_switch(policy, state) == 3 and not goes_first(policy, state)


def test_a_legendary_in_its_room_goes_before_a_league_run_for_coins(data, monkeypatch):
    from pokesim.gen2 import gamecorner
    policy = expedition(data)
    state = snapshot([lead()])
    state.items, state.coins, state.money, state.owned = ((data.items['COIN_CASE'], 1),), 0, 100, frozenset()
    monkeypatch.setattr(collection, 'funding_closed', lambda *args: False)
    waits = [True]
    monkeypatch.setattr(quests, 'static_wanted', lambda *args: waits[0])
    assert gamecorner.journey(policy, state, Goal) is None and 'funding' not in policy.collection
    waits[0] = False
    assert gamecorner.journey(policy, state, Goal) is None and policy.collection['funding']


def test_a_visit_goes_before_a_persons_request_and_an_errand_or_a_turn_does_not(run):
    run.open = dict(ALL)
    run.policy.requests = queue(hunt('a'))
    run.due = {'stones'}
    assert run.decide() == 'request'
    assert not run.asked
    run.due = {'stones', 'gifts'}
    assert run.decide() == 'gifts'
    run.due = {'stones'}
    assert run.decide() == 'request'
    run.policy.requests = queue()
    assert run.decide() == 'stones'


def test_no_visit_cuts_into_a_requested_training_with_one_level_to_go(run, monkeypatch):
    monkeypatch.setattr(requests, 'BUILDS', {'train': ('training', lambda *args: (run.goal('request'), None))})
    run.open, asked = dict(ALL), queue(train('a key', level=20, ident='a'))
    run.policy.requests = asked
    assert run.decide() == 'request' and asked.running == 'a'
    run.due = {'gifts'}
    asked.reached('a', 19)
    assert run.decide() == 'request'
    asked.reached('a', 18)
    assert run.decide() == 'gifts'


def test_the_visit_that_waited_longest_goes_first(run):
    run.open = {MARATHON: 1}
    run.policy.returned = {249}
    run.due = {'npc_trades'}
    assert run.decide() == 'npc_trades'
    # A gift is the shorter walk, but it came later.
    run.due = {'npc_trades', 'gifts'}
    assert run.decide() == 'npc_trades'
    run.due = {'returned', 'gifts'}
    assert run.decide() == 'gifts'
    run.due = {'returned', 'npc_trades'}
    assert run.decide() == 'returned'


def test_a_pair_with_no_egg_yet_is_no_visit_that_waits(run):
    run.open = {TRAIN: 21}
    run.policy.collection['breeding'] = {'target': 16}
    assert run.decide() == 'breed'
    run.laying = True
    assert run.decide() == TRAIN and not run.policy.turns.since
    run.due = {'gifts'}
    assert run.decide() == 'gifts'
    run.laying = False
    assert run.decide() == 'gifts'


def test_nothing_cuts_into_a_marathon_which_runs_past_the_length_of_a_turn(run):
    run.open = {MARATHON: 1, **ALL}
    assert run.turns(6)[-1] == MARATHON
    run.due = {'gifts'}
    run.policy.requests = queue(hunt('a'))
    assert [run.decide(TURN) for _ in range(3)] == [MARATHON] * 3
    assert set(run.asked) == {MARATHON}
    del run.open[MARATHON]
    assert run.decide() == 'gifts'


def test_a_breeding_turn_lasts_from_the_pair_to_the_hatch(run):
    run.open = {BREED: 16, TRAIN: 21}
    assert run.decide() == TRAIN
    assert run.decide(TURN) == BREED
    turns = run.policy.turns
    assert turns.rung == 'breed' and turns.job.kind == BREED
    # The pair is at the Day Care now, and the walk for the egg is the turn's own.
    run.laying = True
    assert run.decide(10 * STEP) == BREED and turns.rotation.spent == 10 * STEP
    assert run.policy.ladder_pick is not None
    # The parents are home and the egg is carried.
    run.policy.collection['breeding'], run.state.party = None, (lead(), mon(16, egg=True))
    assert run.decide(10 * STEP) == BREED and turns.job.kind == BREED
    assert run.decide(TURN) == TRAIN


def test_a_carried_egg_keeps_no_other_turn_from_starting(run):
    run.open, run.laying = {TRAIN: 21, SHINY: 19, BREED: 16}, True
    run.state.party = (lead(), mon(16, egg=True))
    kinds = run.turns(6)
    assert set(kinds[:3]) == set(kinds[3:]) == {SHINY, TRAIN, BREED}


def test_a_league_run_that_pays_for_a_pair_is_named_for_it(run, monkeypatch):
    from pokesim.gen2 import jobs, ledger, store_stock
    policy, state = run.policy, run.state
    monkeypatch.setattr(ledger, 'funding_short', lambda *args: None)
    monkeypatch.setattr(store_stock, 'shortfall', lambda *args: 0)
    monkeypatch.setattr(collection, 'funding_closed', lambda *args: False)
    monkeypatch.setattr(collection, 'league_funding', lambda *args: 'run')
    monkeypatch.setattr(breeding, 'next_pair', lambda *args: (16, 0, 1, [], []))
    state.daycare, state.money = (None, None), 2999
    policy.collection.pop('breeding', None)
    # No pair starts before Red is beaten, so none pays for a run.
    red = policy.completed.pop('red', None)
    assert collection.start_funding(policy, state, Goal) is None
    policy.completed['red'] = red
    assert collection.start_funding(policy, state, Goal) == 'run'
    now = jobs.now(policy, state)
    assert (now.job.kind, now.job.species) == (BREED, 16) and now.note
    # A later run for another need does not keep the name.
    policy.collection['funding'] += 1
    assert jobs.now(policy, state).job is None
    policy.collection['funding'], state.money = None, 3000
    assert collection.start_funding(policy, state, Goal) is None


def test_the_queue_shows_the_turn_and_the_next_ones_and_keeps_them_during_a_visit(run):
    from pokesim.gen2 import jobs
    run.open = dict(ALL)
    assert run.decide() == CATCH
    shown = [job.kind for job in run.policy.turns.coming]
    assert shown == [*ALL]
    now = jobs.now(run.policy, run.state).job
    assert now.kind == CATCH and now == run.policy.turns.coming[0]
    run.due = {'gifts'}
    assert run.decide() == 'gifts'
    assert [job.kind for job in run.policy.turns.coming] == shown and jobs.now(run.policy, run.state).job == now


def test_a_turn_at_exploring_is_on_the_page_and_can_be_skipped(run):
    from pokesim.gen2 import jobs
    run.open = {EXPLORE: 1, TRAIN: 2}
    assert run.decide() == TRAIN
    coming = run.policy.turns.coming[1]
    assert (coming.kind, coming.title) == (EXPLORE, 'Explore') and coming.turn
    assert run.decide(TURN) == EXPLORE
    assert jobs.now(run.policy, run.state).job == coming


def test_the_turns_survive_a_save(run):
    run.open = dict(ALL)
    run.policy.returned = {249}
    assert run.turns(2) == [CATCH, SHINY]
    run.due = {'returned'}
    run.decide()
    saved = json.loads(json.dumps(run.policy.turns.to_dict()))
    run.policy.turns = Turns(saved)
    assert run.policy.turns.to_dict() == saved
    run.due = {'returned', 'gifts'}
    assert run.decide() == 'returned'
    run.due = set()
    assert run.decide() == SHINY
    assert run.turns(3) == [TRAIN, BETTER, EVOLVE]


def test_a_policy_saves_its_turns_and_an_older_save_starts_anew(data):
    policy = Policy(data, starter='cyndaquil')
    policy.turns.rung, policy.turns.subject = 'hunt', 16
    policy.turns.rotation.charge(STEP)
    state = json.loads(json.dumps(policy.state_dict()))
    loaded = Policy(data, starter='cyndaquil')
    loaded.load_state_dict(state)
    assert loaded.turns.to_dict() == policy.turns.to_dict()
    del state['turns']
    loaded.load_state_dict(state)
    assert loaded.turns.to_dict() == Turns().to_dict()


def test_the_first_turn_ends_what_an_older_save_was_doing(run):
    run.open = {CATCH: 16}
    run.policy.collection.update(
        target={'species': 19, 'map': 5}, training={'identity': [1, [2] * 5], 'species': 19, 'target': 20},
        postgame={'activity': {'kind': 'quality', 'species': 19, 'row': ROW}, 'finished': 4, 'searches': {'19': 1}})
    assert run.decide() == CATCH
    assert run.policy.collection['postgame'] == {'activity': None, 'finished': 5}
    assert run.policy.collection['training'] is None and run.policy.collection['target']['species'] == 16


def test_training_takes_the_species_in_turns_the_ones_with_no_level_100_copy_first(data):
    from functools import partial

    from pokesim.gen2.release import release_rated
    from pokesim.planning.rotation import Work
    policy = expedition(data)
    policy.pc_rated = partial(release_rated, policy)
    # The shiny Pidgey trains beside the plain one at level 100.
    state = snapshot([lead()], [mon(16, level=100, dvs=(8,) * 5), mon(16, position=1), mon(19, position=2), mon(21, position=3)])
    state.stored = state.stored[:4]
    trained = []
    for _ in range(4):
        trained.append(postgame.trainee(policy, state)['species'])
        policy.turns.rotation.begin(Work(TRAIN, family(trained[-1])))
        policy.turns.rotation.charge(TURN)
    assert set(trained[:2]) == {19, 21} and trained[2:] == trained[:2]


@pytest.mark.parametrize('kind', ['tower', 'contest'])
def test_the_fun_runs_between_two_turns(run, monkeypatch, kind):
    run.open = dict(ALL)
    run.decide()
    module = __import__(f'pokesim.gen2.{kind}', fromlist=['journey'])
    monkeypatch.setattr(module, 'journey', lambda *args: run.goal(kind))
    assert run.decide() == CATCH
    assert run.decide(TURN) == kind
    monkeypatch.setattr(module, 'journey', lambda *args: None)
    assert run.decide() == SHINY


def test_the_tower_is_played_once_a_game_day(data, monkeypatch):
    if data.game != 'crystal':
        pytest.skip('Only Crystal has the Battle Tower')
    from pokesim.gen2 import tower
    values = {'wDailyFlags1': 0, 'wFruitTreeFlags': 0, 'wCurDay': 3}
    monkeypatch.setattr(tower, 'Memory', lambda *args: SimpleNamespace(byte=lambda name, *args: values[name]))
    monkeypatch.setattr(tower, 'prize_room', lambda *args: None)
    policy = SimpleNamespace(data=data, collection={}, monitor_tables={}, clock=0, memory=None, person=lambda *args: 'berry')
    state = SimpleNamespace(event=lambda name: True, items=(), pockets={'items': ()}, party=(), stored=())
    assert tower.challenge(policy, state, Goal) == 'berry'
    policy.collection['tower_day'] = 3
    assert tower.challenge(policy, state, Goal) is None
    values['wCurDay'] = 4
    assert tower.challenge(policy, state, Goal) == 'berry'


def test_the_contest_is_entered_once_a_contest_day_without_a_need(data, monkeypatch):
    from pokesim.gen2 import contest
    values = {'wCurDay': 2, 'wDailyFlags1': 0}
    monkeypatch.setattr(contest, 'Memory', lambda *args: SimpleNamespace(byte=lambda name: values.get(name, 0)))
    policy = expedition(data)
    policy.person = lambda snapshot, key, label, *where: Goal(key, label, where[0], 0, 0)
    state = snapshot([lead()])
    state.map = data.map_ids['ROUTE_29']
    assert not contest.needs_sun_stone(policy, state) and not contest.targets(policy, state)

    def enters():
        policy.collection.pop('contest', None)
        return contest.journey(policy, state, Goal) is not None
    assert enters()
    values['wDailyFlags1'] = 2
    assert not enters()
    values.update(wCurDay=3, wDailyFlags1=0)
    assert not enters()
