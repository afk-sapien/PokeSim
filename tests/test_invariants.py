"""The invariant counters in pokesim/invariants.py, on fake policies and snapshots."""
from types import SimpleNamespace

from pokesim.invariants import LIMITS, MINUTE, Invariants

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
