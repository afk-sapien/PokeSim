"""Red stands on Mt. Silver again after each League win, and a ready team fights him for the watchers."""
from dataclasses import make_dataclass
import json
from types import SimpleNamespace

import pytest

from pokesim.gen2 import bank, collection, contest, kanto, ledger, red, tower
from pokesim.gen2.journal import events
from pokesim.gen2.policy import Goal, Policy
from pokesim.gen2.standdown import stand_down
from pokesim.planning.jobs import TRAIN
from pokesim.planning.losses import LastBattle
from pokesim.planning.monitor import Monitor
from pokesim.planning.stance import TRAVEL
from test_gen2_journal import DATA, mon as journal_mon, snap
from test_gen2_less_waiting import lead, snapshot
from test_gen2_requests import hunt, queue
from test_gen2_turns import Run

HOUR = 216000
DAY = 24 * HOUR
THERE = 'EVENT_RED_IN_MT_SILVER'


@pytest.fixture
def peak(real_data, monkeypatch):
    """A game past Red with a level 100 lead, full medicine and Red on Mt. Silver."""
    policy = Policy(real_data)
    policy.completed.update(champion=1, red=1)
    policy.clock = 100 * DAY
    policy.matchup = lambda snapshot: lambda key: peak.score
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 9, 11, 'up')
    monkeypatch.setattr(collection, 'money_short', lambda policy, snapshot: (
        peak.floor if snapshot.money < peak.floor else 0, None))
    fields = vars(snapshot([lead()])) | {'map': real_data.map_ids['PALLET_TOWN'], 'in_battle': 0, 'trainer_class': 0,
                                         'enemy_species': 0, 'enemy_level': 0, 'all_fainted': False}
    state = make_dataclass('State', fields)(**fields)
    peak = SimpleNamespace(policy=policy, state=state, away=set(), score=100, floor=3000, data=real_data)
    state.event = lambda name: name != THERE or THERE in peak.away

    def hold(potions, money, revives=0):
        state.items = tuple((real_data.items[name], count) for name, count in
                            (('HYPER_POTION', potions), ('REVIVE', revives)) if count)
        state.money = money
    peak.hold = hold
    peak.goal = lambda: red.journey(policy, state, Goal)
    hold(5, 20000, revives=2)
    return peak


def fight(peak, lost=False):
    """The steps of a battle with Red, and of the blackout that ends a lost one."""
    peak.state.in_battle, peak.state.trainer_class = 2, 63
    peak.state.enemy_species, peak.state.enemy_level = 25, 81
    # As every step outside a battle leaves it.
    peak.policy.battle_began = None
    red.observe(peak.policy, peak.state, None)
    battle = LastBattle()
    battle.observe(peak.state)
    peak.state.in_battle, peak.state.all_fainted = 0, lost
    red.observe(peak.policy, peak.state, battle.observe(peak.state))
    peak.state.all_fainted = False


def test_a_ready_team_challenges_red_again_while_he_is_there(peak):
    goal = peak.goal()
    assert (goal.key, goal.map_name, goal.kind) == ('red', 'SILVER_CAVE_ROOM_3', TRAVEL)
    assert goal.label == 'Challenge Red again on Mt. Silver'
    peak.away.add(THERE)
    assert peak.goal() is None
    assert 'red' in peak.policy.completed


def test_red_rests_a_week_after_a_battle_and_four_after_a_loss(peak):
    fight(peak)
    peak.policy.clock += 7 * DAY - 1
    assert peak.goal() is None
    peak.policy.clock += 1
    assert peak.goal()
    fight(peak, lost=True)
    peak.policy.clock += 28 * DAY - 1
    assert peak.goal() is None
    peak.policy.clock += 1
    assert peak.goal()


def test_the_story_fights_on_after_a_loss_and_the_week_starts_with_the_first_win(peak):
    del peak.policy.completed['red']
    peak.state.event = lambda name: name not in {THERE, 'EVENT_TRAINERS_IN_CERULEAN_GYM', 'EVENT_VIRIDIAN_GYM_BLUE'}
    story = lambda: kanto.journey(peak.policy, peak.state, SimpleNamespace(byte=lambda name: 10), Goal)  # noqa: E731
    assert (story().key, story().label) == ('red', 'Challenge Red on Mt. Silver')
    fight(peak, lost=True)
    assert (story().key, story().label) == ('red', 'Challenge Red on Mt. Silver')
    peak.policy.clock += 27 * DAY
    fight(peak)
    peak.policy.completed['red'] = 1
    peak.policy.clock += 7 * DAY - 1
    assert peak.goal() is None
    peak.policy.clock += 1
    assert peak.goal()


def test_a_first_win_soon_after_a_loss_starts_the_week_anew(peak):
    fight(peak, lost=True)
    peak.policy.clock += 6 * DAY
    fight(peak)
    since = Monitor(peak.policy.monitor_tables).since
    assert since(red.FOUGHT) == peak.policy.clock and since(red.LOST) == peak.policy.clock - 6 * DAY


def test_the_rest_comes_back_from_a_save(peak):
    fight(peak, lost=True)
    saved = json.loads(json.dumps(peak.policy.state_dict()))
    later = Policy(peak.data)
    later.clock, later.matchup, later.person = peak.policy.clock, peak.policy.matchup, peak.policy.person
    later.load_state_dict(saved)
    assert red.journey(later, peak.state, Goal) is None
    later.clock += 28 * DAY
    assert red.journey(later, peak.state, Goal)


def test_a_team_that_is_not_ready_stays_away(peak):
    peak.score = 74
    assert peak.goal() is None
    peak.score = 100
    peak.policy.boss_training = lambda snapshot, goal: Goal('boss_training', 'Train', 'SILVER_CAVE_ROOM_1', 9, 31)
    assert peak.goal() is None


@pytest.mark.parametrize('potions, revives, money, goes', [
    (0, 0, 18399, False), (0, 0, 18400, True), (5, 2, 9399, False), (5, 2, 9400, True)])
def test_the_purse_must_hold_twice_the_kit(peak, potions, revives, money, goes):
    peak.hold(potions, money, revives)
    assert bool(peak.goal()) == goes


def test_a_loss_must_leave_a_purse_that_pays_the_waiting_work(peak):
    peak.hold(0, 20000)
    peak.floor = 5500
    assert peak.goal()
    peak.floor = 5501
    assert peak.goal() is None
    assert 'funding' not in peak.policy.collection


@pytest.mark.parametrize('days', [1, 8])
def test_moms_savings_cover_a_loss_however_old_the_last_league_win_is(peak, monkeypatch, days):
    peak.hold(0, 20000)
    peak.floor, peak.policy.memory = 5501, b'a cartridge'
    monkeypatch.setattr(bank, 'read_player', lambda *args: {'moms_money': mom[0]})
    stand_down(peak.policy, red.LEAGUE_WON)
    peak.policy.clock += days * DAY
    mom = [999999]
    assert peak.goal()
    assert not {'mom', 'funding'} & peak.policy.collection.keys()
    mom[0] = 0
    assert peak.goal() is None
    # The kit itself is paid from the purse, and nobody goes to Mom for it.
    mom[0] = 999999
    peak.hold(0, 5000)
    assert peak.goal() is None and 'mom' not in peak.policy.collection


def test_the_shop_buys_medicine_only_for_the_walk_to_red(peak, monkeypatch):
    monkeypatch.setattr(ledger, 'early_refill', lambda *args: False)
    monkeypatch.setattr(ledger, 'cure_wanted', lambda *args: False)
    kit = lambda: [(row[0], row[2]) for row in ledger.supplies(peak.policy, peak.state)  # noqa: E731
                   if row[0] in {'potions', 'revives'}]
    peak.hold(1, 20000)
    peak.policy.goal = Goal('collection_train', 'Train', 'SILVER_CAVE_ROOM_1', 9, 31)
    assert not kit()
    peak.policy.goal = peak.goal()
    assert kit() == [('potions', 4), ('revives', 2)]
    peak.hold(5, 20000, revives=2)
    assert not kit()


@pytest.fixture
def run(data, monkeypatch):
    run = Run(data, monkeypatch)
    run.open = {TRAIN: 21}
    due = []
    monkeypatch.setattr(red, 'journey', lambda *args: run.goal('red') if due else None)
    run.red = due
    return run


def test_red_comes_between_two_turns_and_after_a_request(run):
    assert run.decide() == TRAIN
    run.red.append(1)
    assert run.decide() == TRAIN
    assert run.decide(10 * HOUR) == 'red'
    # He is no job of the Queue page.
    assert run.policy.turns.job is None
    run.policy.requests = queue(hunt('a'))
    assert run.decide() == 'request'
    run.policy.requests = queue()
    assert run.decide() == 'red'
    run.red.clear()
    assert run.decide() == TRAIN


@pytest.mark.parametrize('module, name', [(contest, 'contest'), (tower, 'tower')])
def test_nothing_under_way_gives_way_to_red(run, monkeypatch, module, name):
    run.red.append(1)
    run.policy.collection[name] = {'entered': True}
    monkeypatch.setattr(module, 'journey', lambda *args: run.goal(name))
    run.decide()
    assert run.policy.goal.key == name


def test_a_league_run_goes_on(run, monkeypatch):
    run.red.append(1)
    run.policy.collection['funding'] = 9
    monkeypatch.setattr(collection, 'league_funding', lambda *args: run.goal('funds_will'))
    monkeypatch.setattr(collection, 'funding_closed', lambda *args: False)
    run.decide()
    assert run.policy.goal.key == 'funds_will'


def test_the_journal_names_a_win_and_a_loss():
    from pokesim.gen2.emulator import Event
    battle = snap(in_battle=2, trainer_class=63, enemy_species=16, enemy_level=81, map_name='Silver Cave Room 3')
    won, = events(battle, snap(map_name='Silver Cave Room 3'), {}, DATA, Event, LastBattle())
    assert (won.type, won.title, won.notable) == ('trainer', 'Defeated Red', True)
    last, hurt = LastBattle(), (journal_mon(hp=0),)
    last.observe(battle)
    lost, = events(battle, snap(party=hurt, map_name='Silver Cave Room 3'), {}, DATA, Event, last)
    assert (lost.type, lost.title, lost.priority) == ('blackout', 'Lost to Red', 4)
