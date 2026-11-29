"""The invariant counters in pokesim/invariants.py, on fake policies and snapshots, and in both workers."""
import queue
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from pokesim.emulator import Emulator as Gen1
from pokesim.gen2.emulator import Emulator as Gen2
from pokesim.invariants import LIMITS, MINUTE, REPEATED, WINDOW, Invariants, count
from pokesim.runtime.policy import Action
from pokesim.store import Store
from test_stall_truth import gen1_game, gen1_help, gen2_game, gen2_help, truth

KAKUNA = SimpleNamespace(species=14, nick='KAKUNA', trainer_id=100, dvs=(1, 2, 3, 4))
LEAD = SimpleNamespace(species=157, nick='TYPHLOSION', trainer_id=100, dvs=(15, 15, 15, 15))


def read(*party, in_battle=0, valid=True):
    return SimpleNamespace(party=tuple(party), in_battle=in_battle, valid=valid)


def quiet():
    """A policy with no menu task, shortcut, stand-down or back-out."""
    return SimpleNamespace()


def test_one_pokemon_boxed_and_taken_out_again_trips_pc_churn():
    # A live Gold run boxed one Pokémon and took it out again, 260 deposits and 259 withdrawals in 4 game
    # hours (#791). Each party read is seen twice before it counts, so a read in the middle of a PC menu
    # is no move.
    counters, policy = Invariants(2), quiet()
    frame, tripped, gap = 0, [], 4 * 60 * MINUTE // 519
    for move in range(519):
        party = read(LEAD, KAKUNA) if move % 2 else read(LEAD)
        frame += gap
        tripped += counters.observe(policy, party, frame) + counters.observe(policy, party, frame + 60)
    assert tripped == ['pc_churn']
    worst, who = counters.report()['pc_churn']
    assert worst > LIMITS[2]['pc_churn'] and who == 'KAKUNA'
    assert counters.tripped['pc_churn'].startswith('KAKUNA moved between the party and the PC ')


def test_an_evolution_a_battle_or_a_glitched_read_is_no_move():
    counters, policy = Invariants(2, limits={'pc_churn': 1}), quiet()
    beedrill = SimpleNamespace(**{**vars(KAKUNA), 'species': 15, 'nick': 'BEEDRILL'})
    reads = [read(LEAD, KAKUNA), read(LEAD, KAKUNA), read(LEAD, beedrill), read(LEAD, beedrill),
             read(LEAD, in_battle=1), read(LEAD, in_battle=1), read(LEAD, valid=False), read(LEAD, valid=False),
             read(LEAD), read(LEAD, beedrill), read(LEAD, beedrill)]
    assert [counters.observe(policy, snapshot, frame) for frame, snapshot in enumerate(reads)] == [[]] * len(reads)
    assert counters.report()['pc_churn'] == [0, None]


def test_moves_count_in_any_60_game_minutes():
    counters, policy = Invariants(2, limits={'pc_churn': 2}), quiet()
    for minute, party in enumerate([read(LEAD, KAKUNA), read(LEAD), read(LEAD, KAKUNA)]):
        counters.observe(policy, party, minute * 61 * MINUTE)
        assert counters.observe(policy, party, minute * 61 * MINUTE + 1) == []
    assert counters.report()['pc_churn'] == [1, 'KAKUNA']


def test_a_crystal_trade_preparation_pressing_a_in_the_pack_trips_task_repeat():
    # A Crystal trade began in the Pack on a key item. Preparation pressed A, which cycled the Pack, the
    # item menu and its text until the 108,000 frame deadline (#789). The counter must catch it inside
    # 15 game minutes.
    counters, policy = Invariants(2), quiet()
    trade = {'phase': 'travelling'}
    tripped = []
    for frame in range(0, 15 * MINUTE + 1, 600):
        tripped += counters.observe(policy, read(LEAD), frame, trade)
    assert tripped == ['task_repeat']
    assert counters.tripped['task_repeat'] == (f'the trade phase travelling held for more than '
                                               f'{LIMITS[2]["trade_minutes"]:g} game minutes in one stretch')


def test_a_healthy_trade_preparation_and_a_rendezvous_wait_trip_nothing():
    # A Red preparation walks to a Pokémon Center, uses the PC, walks to the Cable Club and waits there.
    # The rendezvous waits on the other player, so its time is not judged.
    counters, policy = Invariants(1), quiet()
    assert counters.observe(policy, read(LEAD), 0) == []
    phases = [('travelling', 0), ('storage', 6_000), ('travelling', 9_000), ('rendezvous', 10_366)]
    for (phase, start), (_, end) in zip(phases, phases[1:] + [(None, 10_366 + 60 * MINUTE)]):
        for frame in range(start, end, 120):
            assert counters.observe(policy, read(LEAD), frame, {'phase': phase}) == []
    assert counters.report()['trade_minutes'] == [round(6_000 / MINUTE, 1), 'travelling']
    assert counters.report()['trade_repeat'] == [2, 'travelling']


def test_a_trade_phase_begun_again_and_again_trips_task_repeat():
    counters, policy = Invariants(1, limits={'trade_repeat': 3}), quiet()
    tripped = []
    for step in range(8):
        tripped += counters.observe(policy, read(LEAD), step * MINUTE, {'phase': ('travelling', 'storage')[step % 2]})
    assert tripped == ['task_repeat']
    # The phase under way at the first look is no start.
    assert counters.tripped['task_repeat'] == 'the trade phase storage began 4 times in one preparation, more than 3'


def test_trades_one_after_another_count_their_phases_apart():
    # A player who trades five times in an hour starts five preparations, each travelling once.
    counters, policy = Invariants(2, limits={'trade_repeat': 1}), quiet()
    counters.observe(policy, read(LEAD), 0)
    frame = 0
    for _ in range(5):
        for trade in ({'phase': 'travelling'}, {'phase': 'ready'}, None):
            frame += MINUTE
            assert counters.observe(policy, read(LEAD), frame, trade) == []
    assert counters.report()['trade_repeat'] == [1, 'travelling']


class Task:
    def __init__(self, *key):
        self._key = key

    def key(self):
        return self._key


def gen2_policy():
    return SimpleNamespace(menu=None, task_key=lambda menu: menu.key())


def test_the_same_menu_task_started_again_and_again_trips_task_repeat():
    counters, policy = Invariants(2, limits={'task_repeat': 3}), gen2_policy()
    tripped = []
    for step in range(10):
        policy.menu = Task('Storage', 'deposit', 2) if step % 2 else None
        tripped += counters.observe(policy, read(LEAD), step * MINUTE)
    assert tripped == ['task_repeat']
    assert counters.tripped['task_repeat'] == 'the Storage deposit 2 menu task started 4 times in 60 game minutes, more than 3'


def test_a_menu_task_begun_in_battle_is_the_battle_clocks_and_counts_nothing():
    # Each battle turn starts a move or ball task, and the battle timeout already judges a battle.
    counters, policy = Invariants(2, limits={'task_repeat': 3, 'task_minutes': 1}), gen2_policy()
    for step in range(10):
        policy.menu = Task('Attack', 0) if step % 2 else None
        assert counters.observe(policy, read(LEAD, in_battle=1), step * MINUTE) == []
    policy.menu = Task('Throw', 5)
    for minute in (10, 20):
        assert counters.observe(policy, read(LEAD, in_battle=1), minute * MINUTE) == []
    assert counters.report()['task_repeat'] == [0, None] and counters.report()['task_minutes'] == [0, None]


def test_a_menu_task_held_past_its_budget_trips_task_repeat_and_one_that_ends_does_not():
    counters, policy = Invariants(2, limits={'task_minutes': 10}), gen2_policy()
    policy.menu = Task('Slots',)
    assert counters.observe(policy, read(LEAD), 0) == []
    assert counters.observe(policy, read(LEAD), 9 * MINUTE) == []
    policy.menu = Task('Slots',)                               # a new task of the same kind starts its clock again
    assert counters.observe(policy, read(LEAD), 10 * MINUTE) == []
    assert counters.observe(policy, read(LEAD), 20 * MINUTE) == []
    assert counters.observe(policy, read(LEAD), 20 * MINUTE + 1) == ['task_repeat']
    assert counters.tripped['task_repeat'] == 'the Slots menu task held for more than 10 game minutes in one stretch'
    assert counters.report()['task_minutes'] == [10.0, 'Slots']


def test_a_gen1_shortcut_counts_as_a_menu_task():
    counters = Invariants(1, limits={'task_repeat': 1})
    policy = SimpleNamespace(shortcut=SimpleNamespace(machine=None, key=None))
    tripped = []
    for step in range(4):
        policy.shortcut.machine, policy.shortcut.key = (object(), 'party_box') if step % 2 else (None, None)
        tripped += counters.observe(policy, read(LEAD), step * MINUTE)
    assert tripped == ['task_repeat']


def test_a_goal_that_keeps_standing_down_trips_goal_flap():
    # Gen II keeps each goal's last stand-down frame, Gen I its director's last outcome.
    counters = Invariants(2, limits={'goal_flap': 2})
    policy = SimpleNamespace(monitor_tables={'stood_down': {'hunt_dex': 5}})
    assert counters.observe(policy, read(LEAD), 10) == []      # stood down before the run began
    found = []
    for step in range(1, 4):
        policy.monitor_tables = {'stood_down': {'hunt_dex': 10 + step}}
        found.append(counters.observe(policy, read(LEAD), step * MINUTE))
        assert counters.stood == ['hunt_dex']
    assert found == [[], [], ['goal_flap']]
    assert counters.tripped['goal_flap'] == 'hunt_dex stood down 3 times in 60 game minutes, more than 2'
    director = SimpleNamespace(outcomes=[])
    gen1 = Invariants(1, limits={'goal_flap': 1})
    policy = SimpleNamespace(collection=SimpleNamespace(director=director))
    assert gen1.observe(policy, read(LEAD), 0) == []
    director.outcomes.append({'key': 'restock', 'status': 'deferred'})
    assert gen1.observe(policy, read(LEAD), 1) == [] and gen1.stood == ['restock']
    assert gen1.observe(policy, read(LEAD), 2) == [] and gen1.stood == []
    director.outcomes.append({'key': 'restock', 'status': 'done'})
    director.outcomes.append({'key': 'restock', 'status': 'deferred'})
    assert gen1.observe(policy, read(LEAD), 3) == ['goal_flap']


def test_back_outs_of_unknown_screens_trip_unknown_screen():
    counters = Invariants(2, limits={'unknown_screen': 4})
    policy = SimpleNamespace(backouts=7)
    assert counters.observe(policy, read(LEAD), 0) == []       # the policy's count before the run began
    policy.backouts = 11
    assert counters.observe(policy, read(LEAD), MINUTE) == []
    policy.backouts = 12
    assert counters.observe(policy, read(LEAD), 2 * MINUTE) == ['unknown_screen']
    assert counters.tripped['unknown_screen'] == '5 back-outs of screens no plan knew in 60 game minutes, more than 4'
    policy.backouts = 20
    assert counters.observe(policy, read(LEAD), 3 * MINUTE) == []   # each class trips once
    assert counters.report()['unknown_screen'] == [13, None]


def test_a_reload_starts_the_reads_again_but_keeps_the_windows():
    # A reload restores the policy, so its back-out count, stand-downs and party can go back. None of that is
    # a back-out, a stand-down or a move.
    counters = Invariants(2, limits={'unknown_screen': 5, 'pc_churn': 1, 'goal_flap': 1})
    policy = SimpleNamespace(backouts=0, monitor_tables={'stood_down': {'restock': 5}})
    counters.observe(policy, read(LEAD, KAKUNA), 0)
    counters.observe(policy, read(LEAD, KAKUNA), 1)
    policy.backouts = 3
    counters.observe(policy, read(LEAD, KAKUNA), 2)
    counters.reset()
    policy.backouts, policy.monitor_tables = 1, {'stood_down': {'restock': 2}}
    for frame in (3, 4):
        assert counters.observe(policy, read(LEAD), frame) == []
    policy.backouts = 3
    assert counters.observe(policy, read(LEAD), 5) == []
    assert counters.report()['unknown_screen'] == [5, None] and counters.report()['pc_churn'] == [0, None]
    assert counters.report()['goal_flap'] == [0, None]


def test_a_counter_without_a_limit_counts_and_never_trips():
    counters, policy = Invariants(2, limits={}), SimpleNamespace(backouts=0)
    counters.observe(policy, read(LEAD), 0)
    policy.backouts = 1000
    assert counters.observe(policy, read(LEAD), 1) == [] and counters.tripped == {}
    assert counters.report()['unknown_screen'] == [1000, None]


def test_the_report_names_every_counter_and_what_tripped():
    counters = Invariants(2)
    counters.observe(quiet(), read(LEAD), 0)
    assert counters.report() == {'pc_churn': [0, None], 'goal_flap': [0, None], 'task_repeat': [0, None],
                                 'task_minutes': [0, None], 'trade_repeat': [0, None], 'trade_minutes': [0, None],
                                 'unknown_screen': [0, None], 'tripped': {}}


# The counter each class is tripped by below, with its limit at 0.
METRIC = {'pc_churn': 'pc_churn', 'goal_flap': 'goal_flap', 'task_repeat': 'trade_minutes',
          'unknown_screen': 'unknown_screen'}


def live_policy(policy):
    """Give a status fake's policy what the counters read: both generations' stand-downs and the back-outs."""
    vars(policy).update(monitor_tables={'stood_down': {}}, backouts=0,
                        collection=SimpleNamespace(director=SimpleNamespace(outcomes=[])))


def play(host, kind):
    """Two decisions of ``host`` as its worker counts them, the second doing the work of ``kind`` once."""
    policy = host.policy
    for step in range(2):
        host.play_clock.frames += 60
        if step and kind == 'goal_flap':
            policy.monitor_tables = {'stood_down': {'hunt_dex': host.play_clock.frames}}
            policy.collection.director.outcomes.append({'key': 'hunt_dex', 'status': 'deferred'})
        policy.backouts += bool(step and kind == 'unknown_screen')
        party = read(LEAD, KAKUNA) if step and kind == 'pc_churn' else read(LEAD)
        trade = {'phase': 'travelling'} if kind == 'task_repeat' else None
        # Each party read is seen twice before it counts.
        count(host, party, trade)
        count(host, party, trade)


@pytest.mark.parametrize('kind', list(METRIC))
@pytest.mark.parametrize('generation', [1, 2])
def test_a_live_worker_asks_once_for_help_named_by_the_class_that_tripped(tmp_path, generation, kind):
    store = Store(tmp_path)
    store.clock = lambda: 42
    game = (gen1_game, gen2_game)[generation - 1](store, [None])
    ask = (gen1_help, gen2_help)[generation - 1]
    try:
        game.stall.progress(game.play_clock.frames, 0)        # making progress, so no stall asks first
        live_policy(game.policy)
        game.invariants = Invariants(generation, limits={METRIC[kind]: 0})
        assert ask(game) is None
        play(game, kind)
        request = ask(game)
        assert request['kind'] == kind and request['action'] == 'exploring'
        assert request['reason'] == f'{REPEATED} {kind}: {game.invariants.tripped[kind]}.'
        game.frame = 0                                       # a reload rewinds the frame, not the PlayClock
        game.play_clock.frames += WINDOW - 1
        game.stall.progress(game.play_clock.frames, 0)
        assert ask(game) == request
        game.play_clock.frames += 1
        game.stall.progress(game.play_clock.frames, 0)
        assert ask(game) is None
        play(game, kind)                                     # each class trips once
        assert ask(game) is None
        assert [(row['request'], row['reason']) for row in truth(store, 'help')] == [(kind, request['reason'])]
    finally:
        store.close()


def test_a_loop_or_a_stall_asks_before_a_tripped_counter(tmp_path):
    store = Store(tmp_path)
    loop = [None]
    game = gen2_game(store, loop)
    try:
        live_policy(game.policy)
        game.invariants = Invariants(2, limits={'unknown_screen': 0})
        play(game, 'unknown_screen')
        assert gen2_help(game)['reason'] == 'The policy has stopped making game progress'
        loop[0] = 'It walked the same 4 tiles 30 times'
        assert gen2_help(game)['reason'] == 'The run is caught in a loop. It walked the same 4 tiles 30 times'
        loop[0] = None
        game.stall.progress(game.play_clock.frames, 0)
        assert gen2_help(game)['kind'] == 'unknown_screen'
        game.paused = True
        assert gen2_help(game) is None
    finally:
        store.close()


@pytest.mark.parametrize('generation', [1, 2])
def test_a_reload_that_brings_back_an_older_party_moves_nothing(generation):
    # A reload restores the save's party. Each worker's reload restarts its watch, and the counters' reads.
    worker = (Gen1, Gen2)[generation - 1]
    host = SimpleNamespace(frame=0, play_clock=SimpleNamespace(frames=0), policy=quiet(), explored=set(),
                           invariants=Invariants(generation, limits={'pc_churn': 0}))
    for party in (read(LEAD, KAKUNA), read(LEAD, KAKUNA)):
        count(host, party)
    worker._reset_watch(host)
    for party in (read(LEAD), read(LEAD), read(LEAD), read(LEAD, KAKUNA), read(LEAD, KAKUNA)):
        host.play_clock.frames += 60
        count(host, party)
    assert host.invariants.tripped.keys() == {'pc_churn'}
    assert host.invariants.report()['pc_churn'] == [1, 'KAKUNA']


class BackingOut:
    """A policy that backs out of a screen no plan knows on every decision, and stops the run after three."""

    def __init__(self, emu):
        self.emu, self.backouts, self.menu, self.mode = emu, 0, None, 'exploring'
        self.monitor_tables, self.backing_out = {'stood_down': {}}, False

    def step(self, context):
        self.backouts += 1
        if self.backouts == 3:
            self.emu.commands.put(('stop', None))
        return [Action(None, 0, 30)]


class Travelling:
    """A trade preparation that travels on every step. Gen I's answers its context with actions, Gen II's
    its snapshot with one action."""

    def __init__(self, generation):
        self.generation, self.state = generation, {'phase': 'travelling'}

    def step(self, seen):
        return [Action(None, 0, 30)] if self.generation == 1 else Action(None, 0, 30)


def worker(cls, monkeypatch, stop=None):
    """A worker of ``cls`` with fakes around its own run loop, which ticks the frames it is asked to on its
    frame and its PlayClock, and stops once the PlayClock reaches ``stop``."""
    emu = object.__new__(cls)
    emu.commands, emu.manual = queue.Queue(), queue.Queue()
    emu.store = Mock(get=Mock(return_value=None))
    emu.frame = emu._reward_check_frame = emu.input_epoch = 0
    emu.preparation, emu.paused, emu.manual_mode = None, False, False
    emu.fatal_error, emu.stopping = None, False
    emu.pb, emu.steps, emu.policy = MagicMock(), Mock(), BackingOut(emu)
    emu.play_clock = SimpleNamespace(frames=0)
    emu._read = Mock(return_value=read(LEAD))
    emu._check_guards, emu._autosave = Mock(), Mock()
    emu._report_missed_shiny = emu._report_marathon = emu._report_pin = Mock()
    monkeypatch.setattr('pokesim.emulator.read_snapshot', lambda memory, frame: read(LEAD))

    def tick(frames):
        emu.frame += frames
        emu.play_clock.frames += frames
        if stop is not None and emu.play_clock.frames >= stop:
            emu.commands.put(('stop', None))
    emu._tick = tick
    return emu


@pytest.mark.parametrize('cls', [Gen1, Gen2])
def test_each_worker_counts_every_decision_with_the_real_limits(cls, monkeypatch):
    # No healthy Gen II run backed out of a screen no plan knew, so its limit is 0. Gen I's is 12.
    emu = worker(cls, monkeypatch)
    generation = 1 if cls is Gen1 else 2
    emu.invariants = Invariants(generation)
    emu._run()
    assert emu.invariants.report()['unknown_screen'] == [2, None]
    assert list(emu.invariants.tripped) == ([] if generation == 1 else ['unknown_screen'])


@pytest.mark.parametrize('cls', [Gen1, Gen2])
def test_each_worker_counts_its_trade_preparation(cls, monkeypatch):
    # The ladder gate and the replays never start a trade, so only the worker judges a preparation.
    emu = worker(cls, monkeypatch, stop=90)
    generation = 1 if cls is Gen1 else 2
    emu.invariants = Invariants(generation, limits={'trade_minutes': 0})
    emu.preparation = Travelling(generation)
    emu._run()
    assert emu.invariants.tripped == {
        'task_repeat': 'the trade phase travelling held for more than 0 game minutes in one stretch'}
