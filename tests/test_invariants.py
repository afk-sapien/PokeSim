"""The invariant counters in pokesim/invariants.py, on fake policies and snapshots, and in both workers."""
import queue
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from pokesim import config, invariants, stall_truth
from pokesim.emulator import Emulator as Gen1
from pokesim.events import RunMemory
from pokesim.gen2.emulator import Emulator as Gen2
from pokesim.gen2.policy import Goal
from pokesim.invariants import (BACK_OUT, LAST_RUNG, LIMITS, MINUTE, QUIET_LIMIT, REPEATED, RUNG_INTERVAL,
                                STAND_DOWN, WINDOW, Invariants, Quiet, count, help_request)
from pokesim.runtime.policy import Action
from pokesim.runtime.supervision import GIVE_UP, HOLD, PARK, RELOAD, Supervisor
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
    # is no move. The 4 game hours hold no durable progress and no rung, so quiet_unclimbed trips later.
    counters, policy = Invariants(2), quiet()
    frame, tripped, gap = 0, [], 4 * 60 * MINUTE // 519
    for move in range(519):
        party = read(LEAD, KAKUNA) if move % 2 else read(LEAD)
        frame += gap
        tripped += counters.observe(policy, party, frame) + counters.observe(policy, party, frame + 60)
    assert tripped == ['pc_churn', 'quiet_unclimbed']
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
    """A fake Gold, Silver or Crystal menu task. A Use task holds its item, as gen2/menus.py Use does."""

    def __init__(self, *key):
        self._key = key
        self.item = key[1] if key[0] == 'Use' else None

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


def hunting(goal, species):
    """A policy whose goal ``goal`` searches for ``species``, or for nothing when None."""
    policy = gen2_policy()
    policy.goal = Goal(goal, 'Search', 'ROUTE_12', 0, 0, species=species)
    return policy


def cast(counters, policy, casts, frame, task=('Use', 61)):
    """Start ``task``, the Super Rod's cast unless given, ``casts`` times, one every half game minute from
    ``frame``. Returns what tripped and the frame after the last."""
    tripped = []
    for _ in range(casts):
        policy.menu = None
        tripped += counters.observe(policy, read(LEAD), frame)
        policy.menu = Task(*task) if isinstance(task, tuple) else task
        tripped += counters.observe(policy, read(LEAD), frame + MINUTE // 4)
        frame += MINUTE // 2
    return tripped, frame


HEADBUTT = ('FieldMove', 0, 'HEADBUTT')


def test_a_field_hunts_moves_for_different_targets_count_apart():
    # Each hunt target ends on its own budget (gen2/collection.py observe_search). A Crystal replay cast 65
    # times in one game hour across three targets, three healthy hunts, and tripped at 64. A move task that is
    # no running hunt's own cast (here a fake task) still counts apart by target.
    counters, policy = Invariants(2), hunting('collection_field', 129)
    tripped, frame = cast(counters, policy, 22, 0, HEADBUTT)
    for species in (118, 147):
        policy.goal = replace(policy.goal, species=species)
        more, frame = cast(counters, policy, 22, frame, HEADBUTT)
        tripped += more
    assert frame < 60 * MINUTE and tripped == []
    assert counters.report()['task_repeat'] == [22, 'FieldMove 0 HEADBUTT hunt:129']


def gold_hunt(goal, species, method, row_species=None):
    """A Gold policy whose goal ``goal`` searches for ``species`` while the hunt's encounter row walks ``method``
    for ``row_species`` (``species`` unless given). Its hunt_casts is the Gen II policy's own."""
    from pokesim.gen2.policy.menus import MenuPart
    policy = hunting(goal, species)
    policy.collection = {'target': {'method': method, 'species': species if row_species is None else row_species}}
    policy.data = SimpleNamespace(items={'OLD_ROD': 58, 'GOOD_ROD': 59, 'SUPER_ROD': 61})
    policy.hunt_casts = lambda menu: MenuPart.hunt_casts(policy, menu)
    return policy


def test_headbutts_inside_a_running_headbutt_hunt_are_left_to_its_budget():
    # A Gold headbutt hunt for one target on Route 30 started Headbutt 65 times in a game hour, about one foe
    # for each 1.4 headbutts, and tripped task_repeat at 64 while it caught. Like a rod's, a field hunt's cast is
    # its budget's to judge (gen2/collection.py observe_search).
    from pokesim.gen2.menus import FieldMove
    for method, label in (('headbutt', 'HEADBUTT'), ('rock smash', 'ROCK SMASH')):
        counters, policy = Invariants(2), gold_hunt('collection_field', 190, method)
        tripped, frame = cast(counters, policy, 65, 0, FieldMove(0, label))
        assert frame < 60 * MINUTE and tripped == []
        assert counters.report()['task_repeat'] == [0, None]


def test_headbutts_outside_a_running_headbutt_hunt_still_count():
    from pokesim.gen2.menus import FieldMove
    # No hunt goal runs, though the hunt's row is kept.
    counters, policy = Invariants(2), gold_hunt('collection_wait', None, 'headbutt', row_species=190)
    tripped, _ = cast(counters, policy, 65, 0, FieldMove(0, 'HEADBUTT'))
    assert tripped == ['task_repeat']
    assert counters.tripped['task_repeat'] == 'the FieldMove 0 HEADBUTT menu task started 65 times in 60 game minutes, more than 64'
    # The goal searches for another target than the hunt's row, so the headbutts are another hunt's key.
    counters, policy = Invariants(2), gold_hunt('collection_field', 74, 'headbutt', row_species=190)
    tripped, _ = cast(counters, policy, 65, 0, FieldMove(0, 'HEADBUTT'))
    assert tripped == ['task_repeat']
    assert counters.tripped['task_repeat'] == ('the FieldMove 0 HEADBUTT hunt:74 menu task started 65 times in 60 game minutes, '
                                               'more than 64')


def test_a_cast_of_another_method_inside_a_hunt_still_counts():
    from pokesim.gen2.menus import FieldMove, Use
    for method, task in (('headbutt', Use(61)), ('headbutt', FieldMove(0, 'ROCK SMASH')), ('rock smash', FieldMove(0, 'HEADBUTT')),
                         ('super rod', FieldMove(0, 'HEADBUTT')), ('super rod', Use(59)), ('grass', FieldMove(0, 'HEADBUTT'))):
        goal = 'collection_fish' if method.endswith('rod') else 'collection_hunt' if method == 'grass' else 'collection_field'
        counters, policy = Invariants(2), gold_hunt(goal, 190, method)
        tripped, _ = cast(counters, policy, 65, 0, task)
        assert tripped == ['task_repeat'], (method, task)


def test_each_gold_hunt_method_names_the_cast_it_starts_encounters_with():
    from pokesim.gen2.collection import HUNT_METHODS, method_cast
    from pokesim.gen2.menus import FieldMove, Use
    policy = SimpleNamespace(data=SimpleNamespace(items={'OLD_ROD': 58, 'GOOD_ROD': 59, 'SUPER_ROD': 61}))
    assert {method: method_cast(policy, method) for method in HUNT_METHODS} == {
        'grass': None, 'surf': None, 'old rod': (Use, 58), 'good rod': (Use, 59), 'super rod': (Use, 61),
        'headbutt': (FieldMove, 'HEADBUTT'), 'rock smash': (FieldMove, 'ROCK SMASH')}


def gen1_casts(counters, rod, casts, hunt_rod):
    """Cast ``rod`` ``casts`` times in a Red policy whose fish hunt casts ``hunt_rod``, None with no hunt
    running, 20 frames apart. Returns what tripped."""
    policy = SimpleNamespace(shortcut=SimpleNamespace(machine=None, key=None),
                             hunt_casts=lambda menu: hunt_rod is not None and menu.item == hunt_rod)
    tripped = []
    for step in range(casts):
        policy.shortcut.machine, policy.shortcut.key = None, None
        tripped += counters.observe(policy, read(LEAD), step * 20)
        policy.shortcut.machine, policy.shortcut.key = SimpleNamespace(item=rod), ('item', rod, None)
        tripped += counters.observe(policy, read(LEAD), step * 20 + 10)
    return tripped


def test_casts_inside_a_running_fish_hunt_are_left_to_its_budget_in_both_games():
    # A Red hunt cast its Super Rod 169 times in one game hour, inside its own budget, and tripped task_repeat
    # at 168. A cast inside a fish hunt is the hunt's budget's to judge, as a battle turn is the battle
    # timeout's.
    counters = Invariants(1)
    assert gen1_casts(counters, 78, 200, hunt_rod=78) == []
    assert counters.report()['task_repeat'] == [0, None]
    from pokesim.gen2.menus import Use
    counters, policy = Invariants(2), gold_hunt('collection_fish', 148, 'super rod')
    tripped, _ = cast(counters, policy, 65, 0, Use(61))
    assert tripped == [] and counters.report()['task_repeat'] == [0, None]


def test_red_names_only_its_running_fish_hunts_rod_as_a_hunt_cast():
    # Red, Blue and Yellow walk into their grass and Surf encounters, so a rod is their only hunt cast.
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.strategy_data import ITEMS
    red = StrategicPolicy(1)
    red.collection.project = {'method': 'fish', 'species': 129, 'map': 0, 'rod': 'SUPER_ROD', 'key': 'k'}
    red.goal = SimpleNamespace(key='collect_hunt')
    assert red.hunt_casts(SimpleNamespace(item=ITEMS['SUPER_ROD'])) is True
    assert red.hunt_casts(SimpleNamespace(item=ITEMS['GOOD_ROD'])) is False
    red.goal = SimpleNamespace(key='collect_train')
    assert red.hunt_casts(SimpleNamespace(item=ITEMS['SUPER_ROD'])) is False


def test_a_cast_with_no_fish_hunt_running_still_counts_in_both_games():
    counters = Invariants(1)
    assert gen1_casts(counters, 78, 200, hunt_rod=None) == ['task_repeat']
    assert counters.tripped['task_repeat'] == 'the item 78 None menu task started 169 times in 60 game minutes, more than 168'
    # Another item used inside the hunt is no cast of its rod.
    counters = Invariants(1)
    assert gen1_casts(counters, 20, 200, hunt_rod=78) == ['task_repeat']
    # A Gold party that fishes for a Pokémon to teach Surf (goal fish_surf) runs no hunt.
    from pokesim.gen2.menus import Use
    counters, policy = Invariants(2), gold_hunt('fish_surf', None, 'super rod', row_species=148)
    tripped, _ = cast(counters, policy, 65, 0, Use(61))
    assert tripped == ['task_repeat']
    assert counters.tripped['task_repeat'] == 'the Use 61 menu task started 65 times in 60 game minutes, more than 64'


def test_a_menu_task_outside_a_hunt_goal_keeps_its_bare_key():
    # A hunt's target stays kept while training or another errand runs first, and those tasks are no hunt's.
    counters, policy = Invariants(2, limits={'task_repeat': 1}), hunting('collection_train', None)
    policy.collection = {'target': {'species': 148}}
    tripped, _ = cast(counters, policy, 2, 0)
    assert tripped == ['task_repeat']
    assert counters.tripped['task_repeat'] == 'the Use 61 menu task started 2 times in 60 game minutes, more than 1'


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


def test_each_task_counter_trips_on_its_own():
    # One false trip must not blind the rest. A task_repeat trip left task_minutes, trade_repeat and
    # trade_minutes unable to trip for the worker's life, since all four trip the task_repeat class.
    counters, policy = Invariants(2, limits={'task_repeat': 1, 'task_minutes': 10}), gen2_policy()
    tripped, frame = cast(counters, policy, 2, 0, ('Slots',))
    assert tripped == ['task_repeat']
    policy.menu = Task('Radio',)
    assert counters.observe(policy, read(LEAD), frame) == []
    assert counters.observe(policy, read(LEAD), frame + 11 * MINUTE) == ['task_repeat']
    assert counters.tripped['task_repeat'] == 'the Radio menu task held for more than 10 game minutes in one stretch'


def test_a_task_counter_trips_again_once_its_help_window_passes_with_one_help_row_a_trip(tmp_path):
    # The held task never ends, so no poll between the two trips sees the request end.
    store = Store(tmp_path)
    store.clock = lambda: 42
    counters, policy, watch = Invariants(2, limits={'task_minutes': 10}), gen2_policy(), stall_truth.HelpWatch()
    try:
        policy.menu = Task('Slots',)
        found = []
        for minute in (0, 11, 12, 70, 71, 72):
            found.append(counters.observe(policy, read(LEAD), minute * MINUTE))
            watch.observe(store, counters.help(minute * MINUTE))
        assert found == [[], ['task_repeat'], [], [], ['task_repeat'], []]
        assert [row['request'] for row in truth(store, 'help')] == ['task_repeat', 'task_repeat']
    finally:
        store.close()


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


def at(where):
    """A party read on the map named ``where``."""
    return SimpleNamespace(**vars(read(LEAD)), map_name=where)


FOSSIL = '(action failed, goal collect_pickup, at Mt. Moon B2F)'
RELEASE = '(screen unchanged, goal party_release, at Cinnabar Pokémon Center)'


def test_back_outs_trip_back_outs_and_name_the_classes_in_their_window():
    # Yellow tripped at 13 back-outs in 60 game minutes: 12 on one blank dialogue box at the Mt. Moon B2F
    # fossil spot and 1 on Bill's PC, both screens the bot named. Every back-out counts, whatever its class,
    # and the trip names each class by its screen, cause, goal and map, so it needs no replay.
    counters = Invariants(1, limits={'back_outs': 4})
    policy = SimpleNamespace(backouts=7, backed_out=None)
    assert counters.observe(policy, at('Mt. Moon B2F'), 0) == []       # the policy's count before the run began
    for minute in range(1, 5):
        policy.backouts, policy.backed_out = 7 + minute, ('dialogue', 'action failed', 'collect_pickup')
        assert counters.observe(policy, at('Mt. Moon B2F'), minute * MINUTE) == []
    policy.backouts, policy.backed_out = 12, ('pc', 'screen unchanged', 'party_release')
    assert counters.observe(policy, at('Cinnabar Pokémon Center'), 5 * MINUTE) == ['back_outs']
    assert counters.tripped['back_outs'] == ('5 back-outs in 60 game minutes, more than 4: 4 on the dialogue screen '
                                             f'{FOSSIL}, 1 on the pc screen {RELEASE}')
    policy.backouts = 20
    assert counters.observe(policy, at('Cinnabar Pokémon Center'), 6 * MINUTE) == []   # each class trips once
    assert counters.report()['back_outs'] == [13, f'9 on the pc screen {RELEASE}, 4 on the dialogue screen {FOSSIL}']


def test_a_trip_names_the_three_commonest_classes_and_counts_the_rest():
    counters = Invariants(2, limits={'back_outs': 4})
    policy = SimpleNamespace(backouts=0, backed_out=None)
    counters.observe(policy, at('Route 29'), 0)
    for backouts, screen in enumerate(('start_menu', 'start_menu', 'pc', 'mart', 'yes_no'), 1):
        policy.backouts, policy.backed_out = backouts, (screen, 'screen unchanged', None)
        found = counters.observe(policy, at('Route 29'), backouts * MINUTE)
    assert found == ['back_outs']
    assert counters.tripped['back_outs'] == (
        '5 back-outs in 60 game minutes, more than 4: 2 on the start_menu screen (screen unchanged, no goal, at '
        'Route 29), 1 on the pc screen (screen unchanged, no goal, at Route 29), 1 on the mart screen (screen '
        'unchanged, no goal, at Route 29), and 1 more')


def test_each_gen1_back_out_notes_its_screen_cause_and_goal():
    from pokesim.policies.strategic import StrategicPolicy
    policy = StrategicPolicy(7)
    assert [action.button for action in policy._back_out('dialogue', 'action failed')] == ['b']
    assert (policy.backouts, policy.backed_out) == (1, ('dialogue', 'action failed', 'boot'))


def test_a_reload_starts_the_reads_again_but_keeps_the_windows():
    # A reload restores the policy, so its back-out count, stand-downs and party can go back. None of that is
    # a back-out, a stand-down or a move.
    counters = Invariants(2, limits={'back_outs': 5, 'pc_churn': 1, 'goal_flap': 1})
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
    assert counters.report()['back_outs'] == [5, None] and counters.report()['pc_churn'] == [0, None]
    assert counters.report()['goal_flap'] == [0, None]


def test_a_counter_without_a_limit_counts_and_never_trips():
    counters, policy = Invariants(2, limits={}), SimpleNamespace(backouts=0)
    counters.observe(policy, read(LEAD), 0)
    policy.backouts = 1000
    assert counters.observe(policy, read(LEAD), 1) == [] and counters.tripped == {}
    assert counters.report()['back_outs'] == [1000, None]


def test_the_report_names_every_counter_and_what_tripped():
    counters = Invariants(2)
    counters.observe(quiet(), read(LEAD), 0)
    assert counters.report() == {'pc_churn': [0, None], 'goal_flap': [0, None], 'task_repeat': [0, None],
                                 'task_minutes': [0, None], 'trade_repeat': [0, None], 'trade_minutes': [0, None],
                                 'back_outs': [0, None], 'quiet_unclimbed': [0, None],
                                 'climb_minutes': [0, None], 'quiet_minutes': [0, None], 'pick_repeat': [0, None],
                                 'egg_behind': [0, None], 'idle_minutes': [0, None], 'heals_in_row': [0, None],
                                 'tripped': {}}


def goals(counters, *keys):
    """What tripped while the run took the goals ``keys`` in turn, two reads and one game minute each."""
    tripped = []
    for key in keys:
        policy = SimpleNamespace(goal=key and SimpleNamespace(key=key))
        frame = getattr(counters, 'frame', 0) + MINUTE
        tripped += counters.observe(policy, read(LEAD), frame - 60) + counters.observe(policy, read(LEAD), frame)
    return tripped


@pytest.mark.parametrize('generation', [1, 2])
def test_heal_trips_in_a_row_from_one_goal_are_counted_until_another_goal_runs(generation):
    # A live Crystal game turned back from one gift about 590 times.
    counters = Invariants(generation)
    assert goals(counters, *['gift', 'heal'] * 5) == []
    assert counters.report()['heals_in_row'] == [5, 'gift at game minute 9']
    # A step without a goal, as in a dialogue, neither ends the row nor starts the trip again.
    goals(counters, None, 'heal', 'gift', None, 'heal')
    assert counters.report()['heals_in_row'][0] == 6
    # A reload is no progress, and a trip under way is still the same trip.
    counters.reset()
    goals(counters, 'heal', 'gift', 'heal')
    assert counters.report()['heals_in_row'][0] == 7
    # Another goal starts a new row, and the longest one stays in the report.
    goals(counters, 'shop', 'gift', 'heal', 'gift', 'heal')
    assert counters.heals == 2 and counters.report()['heals_in_row'][0] == 7


def test_heal_trips_in_a_row_trip_once_past_a_limit():
    counters = Invariants(2, limits={'heals_in_row': 3})
    assert goals(counters, *['gift', 'heal'] * 6) == ['heals_in_row']
    assert counters.tripped['heals_in_row'] == '4 heal trips in a row turned back from gift, more than 3'
    assert not any('heals_in_row' in limits for limits in LIMITS.values())


def idle_game(generation, **changes):
    """A finished adventure's policy with nothing drawn, and its snapshot."""
    if generation == 1:
        collection = SimpleNamespace(**{'finished': True, 'project': None, 'walk': None, **changes})
        return SimpleNamespace(collection=collection, goal=SimpleNamespace(key='collect_plan')), read(LEAD)
    owned = changes.pop('owned', range(1, 252))
    snapshot = SimpleNamespace(**vars(read(LEAD)), owned=frozenset(owned))
    return SimpleNamespace(collection={'phase': 'waiting', **changes}, goal=SimpleNamespace(key='collection_idle')), snapshot


@pytest.mark.parametrize('generation', [1, 2])
def test_a_finished_game_that_stands_idle_trips_idle_finished(generation):
    # A finished Red adventure drew nothing 208 of 220 times and stood idle for hours.
    counters = Invariants(generation)
    policy, snapshot = idle_game(generation)
    limit = LIMITS[generation]['idle_minutes'] * MINUTE
    assert counters.observe(policy, snapshot, 0) == [] == counters.observe(policy, snapshot, limit)
    assert counters.observe(policy, snapshot, limit + 60) == ['idle_finished']
    assert 'nothing to do' in counters.tripped['idle_finished']
    assert counters.report()['idle_minutes'][0] == LIMITS[generation]['idle_minutes']


@pytest.mark.parametrize('generation, changes', [
    (1, {'finished': False}), (1, {'project': {'method': 'grass'}}), (1, {'walk': {'steps': 5}}),
    (2, {'phase': 'hatching'}), (2, {'owned': range(1, 251)})])
def test_work_a_wanted_walk_and_an_unfinished_wait_are_no_idle_stretch(generation, changes):
    counters = Invariants(generation)
    policy, snapshot = idle_game(generation, **changes)
    for minute in range(0, 60, 5):
        assert counters.observe(policy, snapshot, minute * MINUTE) == []


def test_work_between_two_waits_starts_the_idle_stretch_again():
    counters = Invariants(1)
    policy, snapshot = idle_game(1)
    for minute in range(0, 60, 5):
        policy.collection.project = {'method': 'grass'} if minute % 10 else None
        assert counters.observe(policy, snapshot, minute * MINUTE) == []


# The counter each class is tripped by below, with its limit at 0.
METRIC = {'pc_churn': 'pc_churn', 'goal_flap': 'goal_flap', 'task_repeat': 'trade_minutes',
          'back_outs': 'back_outs'}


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
        policy.backouts += bool(step and kind == 'back_outs')
        party = read(LEAD, KAKUNA) if step and kind == 'pc_churn' else read(LEAD)
        trade = {'phase': 'travelling'} if kind == 'task_repeat' else None
        # Each party read is seen twice before it counts.
        count(host, party, trade)
        count(host, party, trade)


@pytest.mark.parametrize('kind', list(METRIC))
@pytest.mark.parametrize('generation', [1, 2])
def test_a_live_worker_asks_for_help_named_by_the_class_that_tripped(tmp_path, generation, kind):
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
        play(game, kind)
        again = ask(game)
        rows = [(row['request'], row['reason']) for row in truth(store, 'help')]
        if kind == 'task_repeat':
            # Its four counters each trip again once the help window has passed, one help row a trip.
            assert again['kind'] == kind and rows == [(kind, request['reason'])] * 2
        else:
            assert again is None                             # every other class trips once a run
            assert rows == [(kind, request['reason'])]
    finally:
        store.close()


def test_a_loop_or_a_stall_asks_before_a_tripped_counter(tmp_path):
    store = Store(tmp_path)
    loop = [None]
    game = gen2_game(store, loop)
    try:
        live_policy(game.policy)
        game.invariants = Invariants(2, limits={'back_outs': 0})
        play(game, 'back_outs')
        assert gen2_help(game)['reason'] == 'The policy has stopped making game progress'
        loop[0] = 'It walked the same 4 tiles 30 times'
        assert gen2_help(game)['reason'] == 'The run is caught in a loop. It walked the same 4 tiles 30 times'
        loop[0] = None
        game.stall.progress(game.play_clock.frames, 0)
        assert gen2_help(game)['kind'] == 'back_outs'
        game.paused = True
        assert gen2_help(game) is None
    finally:
        store.close()


@pytest.mark.parametrize('generation', [1, 2])
def test_a_reload_that_brings_back_an_older_party_moves_nothing(generation):
    # A reload restores the save's party. Each worker's reload restarts its watch, and the counters' reads.
    worker = (Gen1, Gen2)[generation - 1]
    host = SimpleNamespace(frame=0, play_clock=SimpleNamespace(frames=0, exempt=0), policy=quiet(), explored=set(),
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
    """A policy that backs out of a screen on every decision, and stops the run after three."""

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
    emu.play_clock, emu.mem = SimpleNamespace(frames=0), RunMemory()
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
    # No healthy Gen II run backed out of a screen, so its limit is 0. Gen I's is 12.
    emu = worker(cls, monkeypatch)
    generation = 1 if cls is Gen1 else 2
    emu.invariants = Invariants(generation)
    emu._run()
    assert emu.invariants.report()['back_outs'] == [2, None]
    assert list(emu.invariants.tripped) == ([] if generation == 1 else ['back_outs'])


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


def durable(level=50, egg=False, experience=0, **fields):
    """A read of one Pokémon at ``level`` and the run's durable bests, which ``fields`` change."""
    values = dict(valid=True, started=True, in_battle=0, badges=1, event_flags=b'\x01', owned={14},
                  hall_of_fame_count=0, map=1)
    mon = SimpleNamespace(**vars(KAKUNA), level=level, egg=egg, experience=experience, friendship=0)
    return SimpleNamespace(**{**values, **fields, 'party': (mon,)})


@pytest.mark.parametrize('saveable', [True, False])
def test_a_stall_reload_that_cannot_save_climbs_nothing_so_its_stretch_trips_quiet_unclimbed(
        tmp_path, monkeypatch, saveable):
    # A quiet stretch reloads in place once. While a trade holds the game it cannot be saved, so it is not
    # reloaded, and the stall watch never tries again in that stretch. No rung is climbed at all.
    from test_stall_bundles import game
    monkeypatch.setattr(config, 'KEEP_STALL_BUNDLES', 0)
    playing = game(tmp_path, STALL_NOTE='', _event=lambda event, snapshot: None, invariants=Invariants(1))
    playing.snapshot.party = (SimpleNamespace(**vars(KAKUNA), level=40, hp=0, status=0),)
    if not saveable:
        playing.store.get = lambda key: {'id': 'trade'} if key == 'trade_hold' else None
    playing.stall.progress(0, 0)

    def at(frame):
        playing.play_clock.frames = frame
        Gen1._check_stall(playing, 600)
        count(playing, playing.snapshot)
        return help_request(playing)

    assert at(0) is None
    assert at(QUIET_LIMIT + MINUTE) is None
    assert len(playing.loads) == saveable
    request = at(QUIET_LIMIT + RUNG_INTERVAL + MINUTE)
    if saveable:
        # The reload in place was the first rung. Today nothing climbs the next, which comes due one
        # interval after it, so the stretch counts one interval later.
        assert request is None
        request = at(QUIET_LIMIT + MINUTE + 2 * RUNG_INTERVAL + MINUTE)
        assert len(playing.loads) == 1
    rung = 2 if saveable else 1
    tripped = playing.invariants.tripped['quiet_unclimbed']
    assert request == {'reason': f'{REPEATED} quiet_unclimbed: {tripped}.', 'kind': 'quiet_unclimbed',
                       'trip': playing.invariants.when['quiet_unclimbed']}
    assert tripped.endswith(f'rung {rung} was not climbed within {RUNG_INTERVAL // MINUTE} game minutes of coming due')


@pytest.mark.parametrize('generation', [1, 2])
def test_a_party_circling_under_level_100_trips_quiet_unclimbed_though_its_experience_rises(generation):
    # Each battle won on a route already cleared earns experience, which the stall watch and the ladder
    # take as progress, so the run is never stalled and never climbs. Its best level stands, so the quiet
    # stretch goes on, and its first rung is overdue one interval after the limit.
    counters, supervisor, tripped = Invariants(generation), Supervisor(), []
    end = QUIET_LIMIT + RUNG_INTERVAL + MINUTE
    for frame in range(0, end + 1, MINUTE):
        snapshot = durable(level=60, experience=100_000 + frame // MINUTE)
        # Every look but the first, which only sets the bests.
        assert bool(supervisor.progressed(snapshot, 1, 0)) == (frame > 0)
        tripped += counters.observe(quiet(), snapshot, frame)
    assert tripped == ['quiet_unclimbed'] and counters.when['quiet_unclimbed'] == end
    assert counters.tripped['quiet_unclimbed'] == (
        f'no durable progress for {end // MINUTE} game minutes, and rung 1 was not climbed within '
        f'{RUNG_INTERVAL // MINUTE} game minutes of coming due')
    assert counters.report()['quiet_unclimbed'] == [1, None]


@pytest.mark.parametrize('generation', [1, 2])
def test_a_level_up_every_100_game_minutes_counts_nothing(generation):
    counters = Invariants(generation)
    for step, frame in enumerate(range(0, 1000 * MINUTE + 1, 10 * MINUTE)):
        assert counters.observe(quiet(), durable(level=50 + step // 10), frame) == []
    assert counters.report()['quiet_unclimbed'] == [0, None]
    assert counters.report()['quiet_minutes'] == [100.0, None]


def test_only_a_new_best_ends_a_stretch_so_a_reload_that_replays_progress_moves_nothing():
    stretch = Quiet(2)

    def since(snapshot, minute):
        stretch.look(snapshot, True, minute * MINUTE)
        return stretch.since // MINUTE

    assert since(durable(), 0) == 0                    # the first read only sets each best
    assert since(durable(level=51), 10) == 10          # a Pokémon past its own best level
    assert since(durable(level=50), 20) == 10          # a reload to the save before it
    assert since(durable(level=51), 30) == 10          # and the same level-up again
    assert since(durable(map=2), 40) == 40             # a map seen for the first time
    assert since(durable(map=1), 50) == 40
    news = ({'badges': 3}, {'event_flags': b'\x03'}, {'owned': {14, 15}}, {'hall_of_fame_count': 1})
    for minute, new in enumerate(news, 6):
        assert since(durable(**new), minute * 10) == minute * 10
        assert since(durable(), minute * 10 + 5) == minute * 10


def test_a_hatch_ends_a_stretch_once_and_an_untrusted_read_sets_no_best():
    stretch = Quiet(2)
    for minute, egg in enumerate((True, False, True, False)):
        stretch.look(durable(egg=egg), True, minute * MINUTE)
    assert stretch.since == MINUTE
    stretch.look(durable(badges=3), False, 5 * MINUTE)
    assert stretch.since == MINUTE
    stretch.look(durable(badges=3), True, 6 * MINUTE)
    assert stretch.since == 6 * MINUTE


def test_each_rung_overdue_by_one_interval_counts_once_up_to_the_last():
    stretch = Quiet(1)
    stretch.look(durable(), True, 0)
    assert stretch.look(durable(), True, QUIET_LIMIT + RUNG_INTERVAL) == 0
    assert stretch.look(durable(), True, QUIET_LIMIT + RUNG_INTERVAL + 1) == 1
    assert stretch.look(durable(), True, QUIET_LIMIT + 2 * RUNG_INTERVAL + 1) == 1
    assert stretch.look(durable(), True, 100 * QUIET_LIMIT) == LAST_RUNG - 2
    assert stretch.look(durable(), True, 200 * QUIET_LIMIT) == 0 and stretch.count == LAST_RUNG


def test_a_climb_past_the_limit_takes_the_next_rung_and_one_before_it_is_only_measured():
    stretch = Quiet(2)
    stretch.look(durable(), True, 0)
    stretch.climbed(60 * MINUTE, PARK)
    assert stretch.rung == 0
    climb = QUIET_LIMIT + 10 * MINUTE
    stretch.climbed(climb, RELOAD)
    assert stretch.rung == 1
    assert stretch.look(durable(), True, climb + 2 * RUNG_INTERVAL) == 0
    assert stretch.look(durable(), True, climb + 2 * RUNG_INTERVAL + 1) == 1
    stretch.look(durable(level=51), True, climb + 3 * RUNG_INTERVAL)
    assert stretch.climbs == [3 * RUNG_INTERVAL, RELOAD] and stretch.since == climb + 3 * RUNG_INTERVAL
    held = Quiet(1)
    held.look(durable(), True, 0)
    held.climbed(MINUTE, HOLD)
    assert held.look(durable(), True, 100 * QUIET_LIMIT) == 0 and held.rung == LAST_RUNG


@pytest.mark.parametrize('generation', [1, 2])
def test_a_stand_down_climbs_and_only_a_gen2_back_out_does(generation):
    # A Red, Blue or Yellow back-out is a B press, a Gold, Silver or Crystal one leaves a screen.
    counters = Invariants(generation)
    policy = SimpleNamespace(backouts=0, monitor_tables={'stood_down': {}},
                             collection=SimpleNamespace(director=SimpleNamespace(outcomes=[])))
    counters.observe(policy, durable(), 0)
    if generation == 2:
        policy.monitor_tables = {'stood_down': {'restock': 1}}
    else:
        policy.collection.director.outcomes.append({'key': 'restock', 'status': 'deferred'})
    counters.observe(policy, durable(), 1)
    assert counters.quiet.last == (1, STAND_DOWN)
    policy.backouts = 1
    counters.observe(policy, durable(), 2)
    assert counters.quiet.last == ((2, BACK_OUT) if generation == 2 else (1, STAND_DOWN))


@pytest.mark.parametrize('generation', [1, 2])
def test_each_rung_the_stall_ladder_climbs_is_a_climb(monkeypatch, generation):
    from test_behavior_parity import gen1_ladder, gen2_ladder
    noted = []
    monkeypatch.setattr(invariants, 'note_climb', lambda host, kind: noted.append(kind))
    steps = (gen1_ladder, gen2_ladder)[generation - 1]()
    assert noted == [RELOAD] * steps.count('reload') + [GIVE_UP] and steps.count('reload') == 12


def test_a_gen1_park_without_a_reload_is_a_climb(monkeypatch):
    from pokesim.runtime.reload import FRAMES_PER_SECOND
    noted = []
    monkeypatch.setattr(invariants, 'note_climb', lambda host, kind: noted.append(kind))
    start = 10 ** 6
    game = SimpleNamespace(frame=start, last_reload_frame=0, invalid_frame=None, battle_frame=None, parked=None,
                           stuck_frame=start - config.STUCK_RELOAD_SECONDS * FRAMES_PER_SECOND - 1, input_epoch=0,
                           snapshot=SimpleNamespace(valid=True, started=True, in_battle=0, map=12),
                           supervisor=Supervisor(), policy=SimpleNamespace(recover_stall=noted.append),
                           _drop_pin=lambda why: None, _unstick=Mock(), _check_stall=Mock())
    Gen1._check_guards(game)
    assert noted == [game.snapshot, PARK] and not game._unstick.called


def test_a_better_copy_caught_in_gold_ends_the_quiet_stretch(monkeypatch):
    # Only the worker judges a better copy or a catch for a linked adventure (stalls.collected).
    from test_gen2_quiet_collection import COMMON, PIKACHU, RARE, TEAM, emulator, gen2_look, mon, rarity
    monkeypatch.setattr('pokesim.gen2.postgame.tail', lambda data, caught: rarity(caught))
    emu, _ = emulator({})
    emu.invariants = Invariants(2)
    held = [mon(PIKACHU, COMMON)]
    looks = [gen2_look([TEAM], held), gen2_look([TEAM], held), gen2_look([TEAM], [*held, mon(PIKACHU, RARE, trainer=2)])]
    for step, snapshot in enumerate(looks):
        emu.play_clock.frames = 1000 + step * MINUTE
        Gen2._note_progress(emu, snapshot, float(step))
        emu.previous = snapshot
        assert emu.invariants.quiet.since == (None if step < 2 else emu.play_clock.frames)
