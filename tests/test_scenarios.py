"""Stuck scenarios: checkpoint edits, and a replay of every private scenario when there are any."""
import hashlib
import json
import os
import sys
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import pytest

from pokesim.cartridges import rom_candidates
from pokesim.ram import PARTY_STRUCT, W_BAG_ITEMS, W_IS_IN_BATTLE, W_MONEY, W_NUM_BAG_ITEMS, W_PARTY_COUNT, W_PARTY_MONS, read_snapshot
from pokesim.scenarios import (MINUTE, W_BATTLE_MON_HP, W_BATTLE_MON_STATUS, W_PLAYER_MON_NUMBER, GoalChurn, Scenario,
                               WorkerDied, apply_edits, discover, find_rom, gen2_data_root, play, replay_all)
from pokesim.scenarios import cartridge as checkpoint_cartridge, gen1_variant
from pokesim.strategy_data import ITEMS
from replay_fakes import hangs
from tests.game_data import gen2_game
from tools import run_limits

ROOT = Path(__file__).resolve().parents[1]
# Private scenarios live under the data folder, which a worktree finds through DATA_DIR.
SCENARIO_ROOT = Path(os.environ.get('POKESIM_SCENARIOS') or Path(os.environ.get('DATA_DIR', ROOT / 'data')) / 'scenarios')
SCENARIOS = discover(SCENARIO_ROOT) if os.environ.get('POKESIM_SCENARIO_TESTS') == '1' else []


def cartridge(party=2, bag=((ITEMS['FULL_RESTORE'], 10), (ITEMS['REVIVE'], 5))):
    mem = bytearray(0x10000)
    mem[W_PARTY_COUNT] = party
    for slot in range(party):
        base = W_PARTY_MONS + slot * PARTY_STRUCT
        mem[base], mem[base + 2], mem[base + 0x21], mem[base + 0x23] = 0x99, 200, 50, 200    # 200/200 HP
        mem[base + 8:base + 12] = bytes((33, 45, 0, 0))                                        # two moves
        mem[base + 29:base + 33] = bytes((0x40 | 35, 40, 0, 0))                                # one PP Up on the first
    mem[W_NUM_BAG_ITEMS] = len(bag)
    for index, (item, quantity) in enumerate(bag):
        mem[W_BAG_ITEMS + index * 2:W_BAG_ITEMS + index * 2 + 2] = bytes((item, quantity))
    mem[W_BAG_ITEMS + len(bag) * 2] = 0xFF
    return mem


def test_party_edits_reach_the_snapshot_the_policy_reads():
    mem = cartridge()
    apply_edits(mem, {'party': [{'slot': 0, 'status': 'frozen', 'hp': 12}, {'slot': 1, 'hp': 0.25, 'pp': 0}]})
    lead, partner = read_snapshot(mem, 0).party
    assert (lead.status, lead.hp, lead.pp) == (32, 12, (35, 40, 0, 0))
    assert (partner.status, partner.hp, partner.pp) == (0, 50, (0, 0, 0, 0))
    assert mem[W_PARTY_MONS + PARTY_STRUCT + 29] == 0x40           # the PP Up survives an empty move
    apply_edits(mem, {'party': [{'slot': 'all', 'status': 'asleep', 'hp': 999}]})
    assert [(mon.status, mon.hp) for mon in read_snapshot(mem, 0).party] == [(3, 200), (3, 200)]
    # A partner can be given moves the save never taught it, each with its full PP.
    apply_edits(mem, {'party': [{'slot': 1, 'moves': [84, 148]}]})
    partner = read_snapshot(mem, 1).party[1]
    assert (partner.moves, partner.pp) == ((84, 148, 0, 0), (30, 20, 0, 0))
    # A partner can be a species the save never caught, with its types and owned Pokédex entry.
    apply_edits(mem, {'party': [{'slot': 1, 'species': 0x04}]})
    snapshot = read_snapshot(mem, 2)
    assert snapshot.party[1].species == 0x04 and mem[W_PARTY_COUNT + 2] == 0x04 and 35 in snapshot.owned
    assert snapshot.party[1].types == (0, 0) and snapshot.party[1].moves == (84, 148, 0, 0)


def test_an_edit_during_battle_also_changes_the_active_battler():
    mem = cartridge()
    mem[W_IS_IN_BATTLE], mem[W_PLAYER_MON_NUMBER] = 2, 1
    apply_edits(mem, {'party': [{'slot': 'all', 'status': 'frozen', 'hp': 7}]})
    assert mem[W_BATTLE_MON_STATUS] == 32 and mem[W_BATTLE_MON_HP + 1] == 7
    mem = cartridge()
    apply_edits(mem, {'party': [{'slot': 0, 'status': 'frozen'}]})
    assert mem[W_BATTLE_MON_STATUS] == 0                           # nobody is fighting, so only the party changes


def test_bag_and_money_edits():
    mem = cartridge()
    apply_edits(mem, {'items': {'FULL_RESTORE': 0, 'ICE_HEAL': 3, 'REVIVE': 120}, 'money': 1234})
    snapshot = read_snapshot(mem, 0)
    assert snapshot.items == ((ITEMS['ICE_HEAL'], 3), (ITEMS['REVIVE'], 99)) and snapshot.money == 1234
    assert mem[W_BAG_ITEMS + 4] == 0xFF and bytes(mem[W_MONEY:W_MONEY + 3]) == b'\x00\x12\x34'
    with pytest.raises(ValueError):
        apply_edits(cartridge(bag=tuple((n, 1) for n in range(101, 121))), {'items': {'ICE_HEAL': 1}})


def test_scenarios_are_found_with_their_settings(tmp_path):
    folder = tmp_path / 'league' / 'frozen'
    folder.mkdir(parents=True)
    (folder / 'scenario.json').write_text(json.dumps({'name': 'frozen', 'checkpoint': '../door.state', 'until': 'champion',
                                                      'edits': {'money': 0}, 'budget_game_minutes': 30,
                                                      'trade_partners': [13132]}), encoding='utf-8')
    scenario, = discover(tmp_path)
    assert scenario.trade_partners == [13132]
    assert scenario.checkpoint == tmp_path / 'league' / 'door.state' and scenario.until == 'champion'
    assert scenario.budget_game_minutes == 30 and scenario.max_quiet_game_minutes == 90 and discover(tmp_path / 'none') == []
    assert Scenario.load(folder).edits == {'money': 0}


def test_a_key_from_a_newer_checkout_is_ignored_with_a_warning(tmp_path):
    (tmp_path / 'scenario.json').write_text(json.dumps({'name': 'later', 'seed': 3, 'from_the_future': [1]}), encoding='utf-8')
    with pytest.warns(UserWarning, match='from_the_future'):
        scenario = Scenario.load(tmp_path)
    assert scenario.name == 'later' and scenario.seed == 3 and not hasattr(scenario, 'from_the_future')


def test_goal_changes_count_per_game_hour_and_in_any_60_game_minutes():
    # A Gold run boxed a Kakuna and took it out again about 190 times a game hour while its quiet check passed.
    policy, churn = SimpleNamespace(goal=SimpleNamespace(key='train_pc')), GoalChurn(0)
    assert churn.look(policy, 0) == 0                                  # the first goal seen is no change
    for minute in range(1, 91):
        policy.goal.key = 'peer_store' if minute % 2 else 'train_pc'
        churn.look(policy, minute * MINUTE)
    assert churn.look(policy, 90 * MINUTE) == 60                       # minutes 31 to 90
    assert churn.report(90 * MINUTE) == {'per_hour': [59, 31], 'worst_hour': 60}
    assert churn.look(policy, 200 * MINUTE) == 0                       # the same goal since is no change
    assert churn.report(200 * MINUTE) == {'per_hour': [59, 31, 0, 0], 'worst_hour': 60}


def fake_run(policy, snapshot):
    """A Gold run that reads ``snapshot`` and keeps the counters a headless run keeps."""
    from pokesim.invariants import Invariants
    return SimpleNamespace(generation=2, frame=0, policy=policy, read=lambda: snapshot, stop=lambda: None,
                           invariants=Invariants(2))


def fake_watch(run, earns=True, **kw):
    """A watch that achieves something at every look, or at none, and starts its stall clock with each. Its
    reload ladder is told of no achievement."""
    from pokesim.runtime.supervision import Supervisor
    from pokesim.stalls import StallWatch
    clock = StallWatch()

    def observe(snapshot):
        if earns:
            clock.progress(run.frame, 0)
        return [], earns
    return SimpleNamespace(**{'observe': observe, 'clock': clock, 'marks': lambda snapshot: [], 'loop': None,
                              'battle_clock': lambda snapshot, since, frame: None, 'supervisor': Supervisor(),
                              'hopeless': lambda snapshot: False, 'reset': lambda: None, **kw})


def test_a_scenario_checks_goal_churn_unless_it_turns_the_check_off(tmp_path):
    (tmp_path / 'scenario.json').write_text('{}', encoding='utf-8')
    assert Scenario.load(tmp_path).max_goal_switches_per_hour == 120
    (tmp_path / 'scenario.json').write_text('{"max_goal_switches_per_hour": null}', encoding='utf-8')
    assert Scenario.load(tmp_path).max_goal_switches_per_hour is None


@pytest.mark.parametrize('seconds, failure', [(15, '121 goal changes in 60 game minutes, more than 120'), (60, None)])
def test_a_run_that_trades_goals_back_and_forth_fails_its_replay(tmp_path, monkeypatch, seconds, failure):
    # The Gold Kakuna loop changed goals every 20 game seconds and still achieved something each minute.
    # A goal change every game minute is busy but healthy.
    import pokesim.scenarios as scenarios
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': 'f' * 40}), encoding='utf-8')
    snapshot = SimpleNamespace(in_battle=0, enemy_species=0, started=False, map_name='Route 36', party=[])
    policy = SimpleNamespace(goal=SimpleNamespace(key='train_pc'), flees={}, recoveries=0, details=lambda: {})
    run = fake_run(policy, snapshot)

    def step(snapshot):
        run.frame += seconds * MINUTE // 60
        policy.goal.key = 'peer_store' if policy.goal.key == 'train_pc' else 'train_pc'
    run.step = step
    watch = fake_watch(run)
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom: (run, watch))
    # The fake run's achievements are no durable progress, so it ends before quiet_unclimbed could count.
    scenario = Scenario(name='pc', folder=tmp_path, checkpoint=checkpoint, budget_game_minutes=120)
    assert play(scenario)['failure'] == failure


@pytest.mark.parametrize('every, failure', [(None, 'restock held for 20 game minutes in one stretch'), (10, None)])
def test_a_goal_held_past_its_limit_fails_the_replay(tmp_path, monkeypatch, every, failure):
    # A Blue restock walked toward marts past the shut Victory Road gates for 50 game minutes, and its
    # battles kept the quiet check passing. A restock that ends and comes back later starts its clock again.
    import pokesim.scenarios as scenarios
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': 'f' * 40}), encoding='utf-8')
    snapshot = SimpleNamespace(in_battle=0, enemy_species=0, started=False, map_name='Route 23', party=[])
    policy = SimpleNamespace(goal=SimpleNamespace(key='restock'), flees={}, recoveries=0, details=lambda: {})
    run = fake_run(policy, snapshot)

    def step(snapshot):
        run.frame += MINUTE
        if every and run.frame // MINUTE % every == 0:
            policy.goal.key = 'train_league' if policy.goal.key == 'restock' else 'restock'
    run.step = step
    watch = fake_watch(run)
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom: (run, watch))
    scenario = Scenario(name='walk', folder=tmp_path, checkpoint=checkpoint, budget_game_minutes=60,
                        max_goal_game_minutes={'restock': 20})
    assert play(scenario)['failure'] == failure


@pytest.mark.parametrize('swaps, failure', [(1, None), (2, 'the party order changed 2 times, more than 1')])
def test_a_scenario_can_cap_how_often_the_party_order_changes(tmp_path, monkeypatch, swaps, failure):
    # A Silver run swapped its lead back and forth for two legendary trips and started neither. Its scenario
    # passes when a trip starts with one swap at most. A member who joins or levels up is no swap, and
    # neither is a look in battle.
    import pokesim.scenarios as scenarios
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': 'f' * 40}), encoding='utf-8')
    def mon(species, level):
        return SimpleNamespace(species=species, level=level, name=str(species), hp=50, status=0)
    a, b = mon(1, 30), mon(2, 30)
    snapshot = SimpleNamespace(in_battle=0, enemy_species=0, started=True, map_name='Route 42', party=[a, b])
    policy = SimpleNamespace(goal=SimpleNamespace(key='trip'), flees={}, recoveries=0, details=lambda: {})
    run = fake_run(policy, snapshot)
    run.waiting = lambda snapshot: False
    minutes = iter(range(1, 100))

    def step(snapshot):
        run.frame += MINUTE
        minute = next(minutes)
        if minute <= swaps:
            snapshot.party = snapshot.party[::-1]
        elif minute == swaps + 1:
            snapshot.party = snapshot.party + [mon(3, 20)]
        elif minute == swaps + 2:
            snapshot.party[0].level += 1
        elif minute == swaps + 3:
            snapshot.in_battle = 1
            snapshot.party = snapshot.party[::-1]
        elif minute == swaps + 4:
            snapshot.in_battle, snapshot.party = 0, snapshot.party[::-1]
    run.step = step
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom: (run, fake_watch(run)))
    scenario = Scenario(name='lead', folder=tmp_path, checkpoint=checkpoint, budget_game_minutes=10,
                        max_party_reorders=1)
    result = play(scenario)
    assert (result['failure'], result['party_reorders']) == (failure, swaps)
    (tmp_path / 'scenario.json').write_text('{}', encoding='utf-8')
    assert Scenario.load(tmp_path).max_party_reorders is None


@pytest.mark.parametrize('seconds', [None, 120])
def test_a_replay_times_a_battle_out_on_the_live_battle_timeout(tmp_path, monkeypatch, seconds):
    # The hosted app reloads a battle that runs past config.BATTLE_TIMEOUT_SECONDS, so a replay that gave a
    # battle longer would pass on time the app does not give. It reads the same value, as late as the app.
    import pokesim.scenarios as scenarios
    from pokesim import config
    from pokesim.runtime.reload import FRAMES_PER_SECOND
    if seconds is not None:
        monkeypatch.setattr(config, 'BATTLE_TIMEOUT_SECONDS', seconds)
    limit = config.BATTLE_TIMEOUT_SECONDS * FRAMES_PER_SECOND
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': 'f' * 40}), encoding='utf-8')
    snapshot = SimpleNamespace(in_battle=1, enemy_species=0, started=False, map=1, map_name='Route 36', party=[])
    policy = SimpleNamespace(goal=SimpleNamespace(key='train_league'), flees={}, recoveries=0, details=lambda: {})
    run = fake_run(policy, snapshot)
    run.frame = begun = 1000

    def step(_):
        run.frame += 60
    run.step = step
    # The battle began at frame 1000 and never ends.
    watch = fake_watch(run, battle_clock=lambda snapshot, since, frame: begun)
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom: (run, watch))
    result = play(Scenario(name='battle', folder=tmp_path, checkpoint=checkpoint, max_reloads=0))
    assert result['failure'] == 'a battle could not end after 0 reloads'
    # As the app, a battle exactly at the limit runs on, and the first step past it times out.
    assert run.frame == begun + limit + 60


@pytest.mark.parametrize('until', [None, 'repeat'])
def test_a_replay_ends_where_a_reload_brought_the_same_battle_back(tmp_path, monkeypatch, until):
    # The application does not reload again when a battle reload brought the same battle back with no
    # progress since (Supervisor.climb). It holds with one capture, and a battle nobody can end does not
    # end on its own, so the replay ends there too. A scenario that expects it names the mark, repeat.
    import pokesim.scenarios as scenarios
    from pokesim.runtime.supervision import CANNOT_END
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': 'f' * 40}), encoding='utf-8')
    snapshot = SimpleNamespace(in_battle=2, trainer_class=27, enemy_species=0, started=True, map=0x1A01,
                               map_name='Route 32', party=[])
    policy = SimpleNamespace(goal=SimpleNamespace(key='train_league'), flees={}, recoveries=0, details=lambda: {})
    run = fake_run(policy, snapshot)
    reloads = []
    run.reload = lambda path, why: reloads.append(why)
    run.step = lambda snapshot: setattr(run, 'frame', run.frame + 60)
    run.waiting = lambda snapshot: False
    watch = fake_watch(run, battle_clock=lambda snapshot, since, frame: frame, hopeless=lambda snapshot: True)
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom: (run, watch))
    result = play(Scenario(name='battle', folder=tmp_path, checkpoint=checkpoint, until=until))
    assert reloads == [CANNOT_END]
    assert result['failure'] == (None if until else 'battle cannot end after a reload that brought the same battle back')
    # Another trainer after each reload is another battle, so the replay reloads up to its limit as before.
    reloads.clear()
    run.reload = lambda path, why: reloads.append(why) or setattr(snapshot, 'trainer_class', snapshot.trainer_class + 1)
    watch = fake_watch(run, battle_clock=lambda snapshot, since, frame: frame, hopeless=lambda snapshot: True)
    result = play(Scenario(name='battle', folder=tmp_path, checkpoint=checkpoint, until=until))
    assert reloads == [CANNOT_END] * 2 and result['failure'] == 'a battle could not end after 2 reloads'


@pytest.mark.parametrize('then, failure', [('repeat', None),
                                           ('rung', 'battle cannot end after a reload that brought the same battle back')])
def test_a_replay_follows_up_with_a_repeat_like_any_other_mark(tmp_path, monkeypatch, then, failure):
    # A scenario that waits for its until mark and then for the repeat passes when the repeat follows. A
    # repeat went only through the until match, so it failed there. Another follow-up still fails at it.
    import pokesim.scenarios as scenarios
    from pokesim.runtime.supervision import CANNOT_END
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': 'f' * 40}), encoding='utf-8')
    snapshot = SimpleNamespace(in_battle=2, trainer_class=27, enemy_species=0, started=True, map=0x1A01,
                               map_name='Route 32', party=[])
    policy = SimpleNamespace(goal=SimpleNamespace(key='train_league'), flees={}, recoveries=0, details=lambda: {})
    run = fake_run(policy, snapshot)
    reloads = []
    run.reload = lambda path, why: reloads.append(why)
    run.step = lambda snapshot: setattr(run, 'frame', run.frame + 60)
    run.waiting = lambda snapshot: False
    # The battle begins at the first look, which is also where the scenario's until mark comes.
    watch = fake_watch(run, battle_clock=lambda snapshot, since, frame: frame, hopeless=lambda snapshot: True,
                       marks=lambda snapshot: [('arrived', None, 'Route 32')] if run.frame == 0 else [])
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom: (run, watch))
    result = play(Scenario(name='battle', folder=tmp_path, checkpoint=checkpoint, until='arrived', then=then,
                           after_game_minutes=5))
    assert reloads == [CANNOT_END] and result['failure'] == failure
    assert result['reached_frame'] == 0 and (result['followed_frame'] is not None) == (failure is None)


@pytest.mark.parametrize('hopeless', [False, True])
def test_a_replay_names_a_timed_out_battle_as_the_app_does(tmp_path, monkeypatch, hopeless):
    # Both live guards ask about the timeout before they ask whether the battle can end, so a battle past
    # the limit reloads as one that never ended, even when the player has also found it cannot end.
    import pokesim.scenarios as scenarios
    from pokesim import config
    from pokesim.runtime.reload import FRAMES_PER_SECOND
    from pokesim.runtime.supervision import NEVER_ENDED
    limit = config.BATTLE_TIMEOUT_SECONDS * FRAMES_PER_SECOND
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': 'f' * 40}), encoding='utf-8')
    snapshot = SimpleNamespace(in_battle=2, trainer_class=27, enemy_species=0, started=True, map=0x1A01,
                               map_name='Route 32', party=[])
    policy = SimpleNamespace(goal=SimpleNamespace(key='train_league'), flees={}, recoveries=0, details=lambda: {})
    run = fake_run(policy, snapshot)
    run.frame = begun = 1000
    reloads = []
    run.reload = lambda path, why: reloads.append(why)
    run.step = lambda snapshot: setattr(run, 'frame', run.frame + 60)
    run.waiting = lambda snapshot: False
    # The battle began at frame 1000, and the player finds it cannot end only once it has run past the limit.
    watch = fake_watch(run, battle_clock=lambda snapshot, since, frame: begun,
                       hopeless=lambda snapshot: hopeless and run.frame - begun > limit)
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom: (run, watch))
    result = play(Scenario(name='battle', folder=tmp_path, checkpoint=checkpoint))
    assert reloads == [NEVER_ENDED]
    assert result['failure'] == 'battle never ended after a reload that brought the same battle back'


def test_a_replay_with_a_fallback_tries_each_save_once_before_it_ends_at_the_same_battle(tmp_path, monkeypatch):
    # The same reload is not repeated: the second reload goes to the fallback, as the application's goes to
    # the League entry save, and only the next one, to the same fallback, would repeat a reload.
    import pokesim.gen2.collection as collection
    import pokesim.scenarios as scenarios
    checkpoint, fallback = tmp_path / 'start.state', tmp_path / 'entry.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': 'f' * 40}), encoding='utf-8')
    snapshot = SimpleNamespace(in_battle=2, trainer_class=27, enemy_species=0, started=True, map=0x1A01,
                               map_name='Route 32', party=[])
    policy = SimpleNamespace(goal=SimpleNamespace(key='train_league'), flees={}, recoveries=0, details=lambda: {})
    run = fake_run(policy, snapshot)
    reloads = []
    run.reload = lambda path, why: reloads.append(path)
    run.step = lambda snapshot: setattr(run, 'frame', run.frame + 60)
    run.waiting = lambda snapshot: False
    watch = fake_watch(run, battle_clock=lambda snapshot, since, frame: frame, hopeless=lambda snapshot: True,
                       in_league=lambda snapshot: False)
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom: (run, watch))
    monkeypatch.setattr(collection, 'league_restarted', lambda policy, snapshot: False)
    result = play(Scenario(name='battle', folder=tmp_path, checkpoint=checkpoint, fallback=fallback, until='repeat',
                           max_reloads=5))
    assert reloads == [checkpoint, fallback] and result['failure'] is None


def test_a_replay_that_trips_an_invariant_counter_fails_and_names_it(tmp_path, monkeypatch):
    # A run that boxes a Kakuna and takes it out again every 10 game seconds still achieves something each
    # minute, so only the PC churn counter stops it.
    import pokesim.scenarios as scenarios
    from pokesim.invariants import LIMITS
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': 'f' * 40}), encoding='utf-8')
    lead = SimpleNamespace(species=157, nick='TYPHLOSION', name='Typhlosion', trainer_id=1, dvs=(15, 15, 15, 15),
                           level=50, hp=100, status=0)
    kakuna = SimpleNamespace(species=14, nick='KAKUNA', name='Kakuna', trainer_id=1, dvs=(1, 2, 3, 4), level=9, hp=20,
                             status=0)
    snapshot = SimpleNamespace(in_battle=0, enemy_species=0, started=False, map_name='Route 36', party=[lead, kakuna])
    policy = SimpleNamespace(goal=SimpleNamespace(key='train_pc'), flees={}, recoveries=0, details=lambda: {})
    run = fake_run(policy, snapshot)

    def step(_):
        # Counted after the decision, as HeadlessRun.step counts it.
        run.invariants.observe(policy, snapshot, run.frame)
        run.frame += 5 * MINUTE // 60
        if run.frame % (10 * MINUTE // 60) == 0:
            snapshot.party = [lead] if len(snapshot.party) == 2 else [lead, kakuna]
    run.step = step
    watch = fake_watch(run)
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom: (run, watch))
    result = play(Scenario(name='pc', folder=tmp_path, checkpoint=checkpoint))
    limit = LIMITS[2]['pc_churn']
    assert result['failure'] == (f'pc_churn: KAKUNA moved between the party and the PC {limit + 1} times in 60 game '
                                 f'minutes, more than {limit}')
    assert result['invariants']['pc_churn'] == [limit + 1, 'KAKUNA']


def test_a_scenario_idles_its_frames_before_the_first_decision(tmp_path, monkeypatch):
    # An idle plays the same save on another stream of in-game luck. The budget starts after it.
    import pokesim.scenarios as scenarios
    (tmp_path / 'start.json').write_text(json.dumps({'generation': 2, 'rom_sha1': 'f' * 40}), encoding='utf-8')
    (tmp_path / 'scenario.json').write_text('{"idle_frames": 5, "budget_game_minutes": 1}', encoding='utf-8')
    scenario = Scenario.load(tmp_path)
    assert scenario.idle_frames == 5 and Scenario(name='plain', folder=tmp_path, checkpoint=tmp_path).idle_frames == 0
    snapshot = SimpleNamespace(in_battle=0, enemy_species=0, started=False, map_name='Route 36', party=[])
    policy = SimpleNamespace(goal=SimpleNamespace(key='train_pc'), flees={}, recoveries=0, details=lambda: {})
    run = fake_run(policy, snapshot)
    seen = []

    def tick(frames):
        seen.append(('idle', frames))
        run.frame += frames

    def step(snapshot):
        seen.append(('step', run.frame))
        run.frame += MINUTE
    run.tick, run.step = tick, step
    watch = fake_watch(run)
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom: (run, watch))
    assert play(scenario)['passed'] and seen == [('idle', 5), ('step', 5)]


def _replay(folder):
    # A scenario that raises fails its own test. Raising here would error the shared fixture and every scenario with it.
    try:
        return play(Scenario.load(folder))
    except WorkerDied:
        raise                                       # replay_all plays it once more
    except Exception:  # noqa: BLE001
        return {'error': traceback.format_exc()}


@pytest.fixture(scope='module')
def replays():
    """Every scenario this machine can replay, played in parallel once for the whole module."""
    playable, skipped = [], {}
    for scenario in SCENARIOS:
        generation, sha1 = checkpoint_cartridge(scenario.checkpoint)
        if find_rom(sha1, rom_candidates()) is None:
            skipped[scenario.name] = f'no cartridge for {scenario.name}: set ROM_PATH, BLUE_ROM_PATH, YELLOW_ROM_PATH or GEN2_CARTRIDGE_DIR'
        elif generation == 2 and not (gen2_data_root() / 'gen2').is_dir():
            skipped[scenario.name] = 'set GEN2_DATA_DIR to generated Gen II game data'
        else:
            playable.append(scenario)
    jobs = int(os.environ.get('POKESIM_SCENARIO_JOBS') or max(1, (os.cpu_count() or 2) // 2))
    names = {scenario.folder: scenario.name for scenario in playable}
    results = {}
    def retrying(folders):
        print(f'a replay worker died during {", ".join(names[folder] for folder in folders)}, '
              f'playing them once more', file=sys.stderr, flush=True)

    for folder, result in replay_all(_replay, list(names), jobs, retrying):
        results[names[folder]] = {'error': f'{type(result).__name__}: {result}'} if isinstance(result, Exception) else result
        run_limits.progress()
    return results, skipped


@pytest.mark.skipif(os.environ.get('POKESIM_SCENARIO_TESTS') != '1', reason='set POKESIM_SCENARIO_TESTS=1 to replay private scenarios')
# The replays fixture plays every scenario at once in its own process pool, so all of them run on one test worker.
# That setup takes about 11 minutes, so these tests have no time limit of their own. The pool has its own deadline.
@pytest.mark.xdist_group('scenario-replays')
@pytest.mark.timeout(0)
@pytest.mark.parametrize('scenario', SCENARIOS, ids=[scenario.name for scenario in SCENARIOS])
def test_the_player_gets_going_again(scenario, replays):
    results, skipped = replays
    if scenario.name in skipped:
        pytest.skip(skipped[scenario.name])
    result = results[scenario.name]
    if 'error' in result:
        pytest.fail(f'{scenario.name} raised during its replay:\n{result["error"]}', pytrace=False)
    assert result['passed'], f'{result["failure"]} on {result["final_map"]}: {result["objective"]} ({result["reason"]})'


def test_a_scenario_that_raises_fails_alone(tmp_path):
    # A Yellow replay that raised in core errored the shared fixture, so all 35 scenarios errored with it.
    (tmp_path / 'scenario.json').write_text(json.dumps({'name': 'broken', 'checkpoint': 'missing.state'}), encoding='utf-8')
    result = _replay(tmp_path)
    assert set(result) == {'error'} and 'FileNotFoundError' in result['error']


def _dies_once(folder):
    marker = Path(folder).parent / 'died'
    if not marker.exists():
        marker.write_text('', encoding='utf-8')
        os._exit(9)                                 # as a segfault would, with no exception to send back
    return Path(folder).name


def _always_dies(folder):
    os._exit(9)


def _raises(folder):
    raise ValueError(f'{Path(folder).name} is broken')


def test_a_dead_replay_worker_plays_its_scenarios_once_more(tmp_path):
    # A worker that died broke the pool, and every replay still in it failed with a bare BrokenProcessPool.
    folders = [tmp_path / 'yellow-fuchsia', tmp_path / 'yellow-vermilion']
    retried = []
    results = dict(replay_all(_dies_once, folders, 1, retried.append))
    assert results == {folder: folder.name for folder in folders}
    assert len(retried) == 1 and set(retried[0]) <= set(folders) and retried[0]


def test_a_replay_that_dies_twice_is_named_and_one_that_raises_is_not_retried(tmp_path):
    retried = []
    (folder, died), = replay_all(_always_dies, [tmp_path / 'yellow-fuchsia'], 1, retried.append)
    assert isinstance(died, WorkerDied) and 'yellow-fuchsia' in str(died) and 'both tries' in str(died)
    assert len(retried) == 1
    (folder, error), = replay_all(_raises, [tmp_path / 'red'], 1, retried.append)
    assert isinstance(error, ValueError) and len(retried) == 1


# A replay in these tests gets twice this, 10 s, from hand-off. The time covers starting a fresh pool process,
# which spawn does on macOS, and on a runner with 12 test workers a start took over 1.7 s.
HANDOFF = 5


def test_a_hung_replay_fails_by_name_and_its_pool_is_ended(tmp_path, monkeypatch):
    # The pool waited for every replay with no deadline, so one hung replay held the whole replay run.
    import pokesim.scenarios as scenarios
    monkeypatch.setattr(scenarios, 'HANDOFF_SECONDS', HANDOFF)
    started = time.monotonic()
    results = dict(replay_all(hangs, [tmp_path / 'stuck', tmp_path / 'fine'], 2))
    assert results[tmp_path / 'fine'] == 'fine'
    assert isinstance(results[tmp_path / 'stuck'], TimeoutError) and 'stuck' in str(results[tmp_path / 'stuck'])
    assert time.monotonic() - started < 30, 'the hung replay held the pool'


def test_a_replay_waiting_behind_a_hung_one_still_plays(tmp_path, monkeypatch):
    # Every replay was handed to the pool at once, so one still waiting when the pool was ended failed as hung.
    import pokesim.scenarios as scenarios
    monkeypatch.setattr(scenarios, 'HANDOFF_SECONDS', HANDOFF)
    results = dict(replay_all(hangs, [tmp_path / 'stuck', tmp_path / 'fine'], 1))
    assert results[tmp_path / 'fine'] == 'fine'
    assert isinstance(results[tmp_path / 'stuck'], TimeoutError)


def test_a_hung_replay_is_ended_on_its_own_time_while_others_finish(tmp_path, monkeypatch):
    # The limit counted from the last replay to finish, so others finishing kept a hung one running.
    import pokesim.scenarios as scenarios
    monkeypatch.setattr(scenarios, 'HANDOFF_SECONDS', HANDOFF)
    folders = [tmp_path / 'stuck'] + [tmp_path / f'quick-{index}' for index in range(20)]
    started, ended = time.monotonic(), None
    for folder, outcome in replay_all(hangs, folders, 2):
        if folder.name == 'stuck':
            ended = time.monotonic() - started
            assert isinstance(outcome, TimeoutError)
        else:
            assert outcome == folder.name
    # The quick replays take 6 s on the other process, and the old limit ran 10 s past the last of them, to 16 s.
    assert ended < 14


def test_a_pool_that_breaks_while_replays_are_handed_to_it_plays_the_rest_once_more(tmp_path, monkeypatch):
    # A worker that died before every replay was handed over broke submit itself, which ended the whole replay run.
    import concurrent.futures
    from concurrent.futures.process import BrokenProcessPool
    broke = []

    class BreaksOnce(concurrent.futures.ProcessPoolExecutor):
        def submit(self, *args, **kwargs):
            if broke == [] and getattr(self, 'handed', 0):
                broke.append(True)
                raise BrokenProcessPool('A child process terminated abruptly')
            self.handed = getattr(self, 'handed', 0) + 1
            return super().submit(*args, **kwargs)

    monkeypatch.setattr(concurrent.futures, 'ProcessPoolExecutor', BreaksOnce)
    folders = [tmp_path / 'red', tmp_path / 'blue', tmp_path / 'yellow']
    retried = []
    assert dict(replay_all(hangs, folders, 1, retried.append)) == {folder: folder.name for folder in folders}
    assert retried == [folders[1:]]


def test_a_replay_interpreter_killed_by_a_signal_counts_as_a_dead_worker(tmp_path, monkeypatch):
    import subprocess
    from pokesim.scenarios import _play_elsewhere
    scenario = SimpleNamespace(folder=tmp_path, name='yellow-fuchsia')
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, -11, '', 'Fatal Python error'))
    with pytest.raises(WorkerDied, match='signal 11'):
        _play_elsewhere(scenario, None, 'yellow')
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, 1, '', 'Traceback'))
    with pytest.raises(RuntimeError) as caught:
        _play_elsewhere(scenario, None, 'yellow')
    assert not isinstance(caught.value, WorkerDied)


def test_a_replay_interpreter_that_never_ends_fails_its_scenario_by_name(tmp_path, monkeypatch):
    # One stuck replay interpreter held its pool's exit, and so the whole replay run, with no end.
    import subprocess
    from pokesim import scenarios
    started = []

    class Stuck(subprocess.Popen):
        def __init__(self, args, **kwargs):
            super().__init__([sys.executable, '-c', 'import time; time.sleep(60)'], **kwargs)
            started.append(self)

    monkeypatch.setattr(subprocess, 'Popen', Stuck)
    monkeypatch.setattr(scenarios, 'HANDOFF_SECONDS', 1, raising=False)
    scenario = SimpleNamespace(folder=tmp_path, name='yellow-fuchsia')
    with pytest.raises(RuntimeError, match='yellow-fuchsia replay ran past its 1 s limit') as caught:
        scenarios._play_elsewhere(scenario, None, 'yellow')
    # Not WorkerDied, so the run reports it as this scenario's failure instead of playing it again.
    assert not isinstance(caught.value, WorkerDied)
    assert len(started) == 1 and started[0].returncode is not None


def test_the_cartridge_comes_from_the_checkpoint_rom_hash(tmp_path):
    red, crystal = tmp_path / 'red.gb', tmp_path / 'carts' / 'crystal.gbc'
    crystal.parent.mkdir()
    red.write_bytes(b'red')
    crystal.write_bytes(b'crystal')
    (crystal.parent / 'notes.txt').write_bytes(b'crystal')
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': hashlib.sha1(b'crystal').hexdigest()}),
                                                          encoding='utf-8')
    roms = rom_candidates({'ROM_PATH': str(red), 'GEN2_CARTRIDGE_DIR': str(crystal.parent)})
    assert roms == [red, crystal]
    generation, sha1 = checkpoint_cartridge(checkpoint)
    assert generation == 2 and find_rom(sha1, roms) == crystal
    assert find_rom(hashlib.sha1(b'blue').hexdigest(), roms) is None
    checkpoint.with_suffix('.json').write_text(json.dumps({'rom_sha1': hashlib.sha1(b'red').hexdigest()}), encoding='utf-8')
    assert checkpoint_cartridge(checkpoint)[0] == 1 and find_rom(checkpoint_cartridge(checkpoint)[1], roms) == red


def gen2_snapshot(**fields):
    from types import SimpleNamespace
    mon = SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4), species=134, level=fields.pop('level', 60),
                          experience=fields.pop('experience', 1000), egg=False, nick='VAPOREON')
    values = dict(valid=True, started=True, map=1, map_name='Lance\'s Room', owned=frozenset({134}), badges=0xFFFF,
                  hall_of_fame_count=3, event_flags=b'\x01', party=(mon,), stored=(), in_battle=2, enemy_species=130,
                  enemy_level=50)
    return SimpleNamespace(**{**values, **fields})


def test_gen2_progress_counts_what_the_runtime_stall_watch_counts():
    from types import SimpleNamespace
    from pokesim.scenarios import Gen2Watch
    data = SimpleNamespace(species={134: {'name': 'Vaporeon'}, 149: {'name': 'Dragonite'}})
    run = SimpleNamespace(data=data, history={'maps': [1], 'owned': [134], 'badges': 0xFFFF, 'league': 3})
    watch = Gen2Watch(run)
    assert watch.observe(gen2_snapshot()) == ([], False)
    assert watch.observe(gen2_snapshot()) == ([], False)          # hit points and PP moving are not progress
    assert watch.observe(gen2_snapshot(experience=1500)) == ([], True)
    gained, _ = watch.observe(gen2_snapshot(experience=1600, level=61, map=2, map_name='Hall of Fame',
                                            owned=frozenset({134, 149}), hall_of_fame_count=4))
    assert [kind for kind, _ in gained] == ['map', 'catch', 'champion', 'level']
    assert watch.observe(gen2_snapshot(experience=1600, level=61, map=2, event_flags=b'\x03')) == ([], True)
    assert watch.observe(gen2_snapshot(valid=False)) == ([], False)


@pytest.mark.parametrize('generation', (1, 2))
def test_the_watch_counts_a_loss_loop_and_never_ends_the_run_on_it(generation, monkeypatch):
    from types import SimpleNamespace
    from pokesim import emulator, scenarios
    from pokesim.gen2 import emulator as gen2_emulator
    fight = {'boss': 'volcano', 'down': False}
    attempt = lambda *args: (fight['boss'], fight['down'])  # noqa: E731
    monkeypatch.setattr(emulator, 'boss_attempt', attempt)
    monkeypatch.setattr(gen2_emulator, 'boss_attempt', attempt)
    run = SimpleNamespace(data=None, history={}, frame=0, policy=SimpleNamespace(in_league=None, collection={}))
    watch = (scenarios.Gen1Watch if generation == 1 else scenarios.Gen2Watch)(run)
    for loss in range(1, 8):
        fight['down'] = False
        watch.note_loss(gen2_snapshot())
        run.frame += 36000
        fight['down'] = True
        watch.note_loss(gen2_snapshot())
        # The same blackout read again is one loss.
        watch.note_loss(gen2_snapshot())
        assert len(watch.loops) == (loss >= 6)
    assert watch.loops == ['Lost to volcano 6 times in 50 game minutes.'] and watch.loop is None
    # A reload keeps the losses, as live does.
    watch.reset()
    assert len(watch.loops) == 1 and watch.losses.losses == {'volcano': [252000]}


def test_gen2_marks_the_experience_the_training_trainee_gains():
    """A stuck training walk's scenario ends on its trainee's experience (until: experience). A partner's
    experience is no mark, and neither is any member's without a training project."""
    from types import SimpleNamespace
    from pokesim.gen2.training import identity
    from pokesim.scenarios import Gen2Watch, matches
    data = SimpleNamespace(species={134: {'name': 'Vaporeon'}})
    policy = SimpleNamespace(collection={})
    run = SimpleNamespace(data=data, history={'maps': [1], 'owned': [134], 'badges': 0xFFFF, 'league': 3},
                          policy=policy)
    watch = Gen2Watch(run)
    trainee = gen2_snapshot().party[0]
    partner = SimpleNamespace(**{**vars(trainee), 'trainer_id': 2, 'dvs': (2, 0, 0, 0), 'nick': 'PARTNER'})

    def look(trainee_experience, partner_experience):
        party = (SimpleNamespace(**{**vars(trainee), 'experience': trainee_experience}),
                 SimpleNamespace(**{**vars(partner), 'experience': partner_experience}))
        gained, _ = watch.observe(gen2_snapshot(party=party))
        return [(kind, detail) for kind, detail in gained if kind == 'experience']
    assert look(1000, 1000) == []
    assert look(1500, 1000) == []
    policy.collection['training'] = {'identity': identity(trainee)}
    assert look(1500, 1600) == []
    marks = look(1600, 1600)
    assert len(marks) == 1 and matches('experience', *marks[0])


def test_gen2_marathon_checkpoints_count_as_progress():
    # A Silver race runs longer than the scenario's quiet window and earns nothing else on its way.
    from types import SimpleNamespace
    from pokesim.scenarios import Gen2Watch
    activity = {'kind': 'marathon', 'checkpoint': 0}
    policy = SimpleNamespace(collection={'postgame': {'activity': activity}})
    run = SimpleNamespace(data=None, history={'maps': [1], 'owned': [134], 'badges': 0xFFFF, 'league': 3},
                          policy=policy)
    watch = Gen2Watch(run)
    assert watch.observe(gen2_snapshot()) == ([], False)
    activity['checkpoint'] = 1
    assert watch.observe(gen2_snapshot()) == ([], True)
    assert watch.observe(gen2_snapshot()) == ([], False)          # standing at a checkpoint is not progress
    activity['checkpoint'] = 2
    assert watch.observe(gen2_snapshot()) == ([], True)
    policy.collection['postgame']['activity'] = {'kind': 'trade', 'checkpoint': 9}
    assert watch.observe(gen2_snapshot()) == ([], False)
    policy.collection['postgame']['activity'] = {'kind': 'marathon', 'checkpoint': 1}
    assert watch.observe(gen2_snapshot()) == ([], False)          # a new race starts from no baseline


def test_gen2_battle_clock_restarts_for_each_new_opponent():
    from types import SimpleNamespace
    from pokesim.scenarios import Gen2Watch
    watch = Gen2Watch(SimpleNamespace(data=None, history={}))
    assert watch.battle_clock(gen2_snapshot(), None, 100) == 100
    assert watch.battle_clock(gen2_snapshot(), 100, 900) == 100
    assert watch.battle_clock(gen2_snapshot(enemy_species=148), 100, 1000) == 1000
    assert watch.battle_clock(gen2_snapshot(), 1000, 2000) == 1000   # a returning opponent counts once
    assert watch.battle_clock(gen2_snapshot(in_battle=0), 1000, 2100) is None
    assert watch.battle_clock(gen2_snapshot(), None, 2200) == 2200


def test_gen2_scenarios_refuse_the_gen1_bag_edit_before_booting(tmp_path):
    from pokesim.scenarios import open_run
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': hashlib.sha1(b'gold').hexdigest()}),
                                                          encoding='utf-8')
    (tmp_path / 'gold.gbc').write_bytes(b'gold')
    scenario = Scenario(folder=tmp_path, name='edited', checkpoint=checkpoint, edits={'money': 0, 'items': {'POTION': 0}})
    with pytest.raises(ValueError):
        open_run(scenario, tmp_path / 'gold.gbc')
    with pytest.raises(FileNotFoundError):
        open_run(scenario, tmp_path / 'red.gb')


def test_a_seed_varies_a_checkpoint_run_only_when_the_caller_asks(tmp_path, monkeypatch):
    # A checkpoint carries the policy's own random state, so four postgame hunts with four seeds
    # were one hunt repeated four times. Replaying a saved stall still wants the original choices.
    import random
    from types import SimpleNamespace

    from pokesim.runtime import headless
    from pokesim.runtime.headless import HeadlessRun
    saved = random.Random(99).getstate()
    monkeypatch.setattr(headless.CheckpointStore, 'checkpoint_metadata',
                        lambda self, path: {'policy_state': {}, 'run_memory': {}, 'frame': 5,
                                            'rom_sha1': 'rom', 'pyboy_version': '2.7.0'})
    checkpoint = tmp_path / 'start.state'
    checkpoint.write_bytes(b'state')

    def rolled(reseed):
        run = HeadlessRun.__new__(HeadlessRun)
        run.rom_sha1, run.seed, run.rng = 'rom', 4321, None
        run.adapter = SimpleNamespace(check=lambda metadata: None, before_load=lambda run, first: None,
                                      after_load=lambda run, metadata, first: None)
        run.policy = type('P', (), {'rng': random.Random(), 'unpin_goal': lambda self: None,
                                    'load_state_dict': lambda self, data: self.rng.setstate(saved)})()
        released = []
        run.pb = type('B', (), {'load_state': lambda self, stream: None,
                               'button_release': lambda self, button: released.append(button)})()
        assert run._load(checkpoint, reseed=reseed)['frame'] == 5
        assert released == list(headless.BUTTONS)
        return run.policy.rng.random()

    assert rolled(reseed=False) == rolled(reseed=False) == random.Random(99).random()
    assert rolled(reseed=True) == random.Random(4321).random() != rolled(reseed=False)


def test_a_yellow_scenario_replays_with_yellow_game_data(tmp_path, monkeypatch):
    # The Gen I policy reads its game data at import, and Red data on Yellow made every PC shortcut fail.
    checkpoint = tmp_path / 'start.state'
    for sha1, variant in [('cc7d03262ebfaf2f06772c1a480c7d9d5f4a38e1', 'yellow'), ('d7037c83e1ae5b39bde3c30787637ba1d4c48ce2', 'red')]:
        checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 1, 'rom_sha1': sha1}), encoding='utf-8')
        assert gen1_variant(Scenario(name='s', folder=tmp_path, checkpoint=checkpoint)) == variant
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': 'f' * 40}),
                                               encoding='utf-8')
    assert gen1_variant(Scenario(name='s', folder=tmp_path, checkpoint=checkpoint)) is None
    import pokesim.scenarios as scenarios
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 1, 'rom_sha1': 'cc7d03262ebfaf2f06772c1a480c7d9d5f4a38e1'}),
                                                          encoding='utf-8')
    calls = []
    monkeypatch.setattr(scenarios, 'current_variant', lambda: 'red')
    monkeypatch.setattr(scenarios, '_play_elsewhere', lambda scenario, rom, variant: calls.append(variant) or {'passed': True})
    assert play(Scenario(name='s', folder=tmp_path, checkpoint=checkpoint)) == {'passed': True} and calls == ['yellow']


def _hunt(tmp_path, monkeypatch, battles, flees, under_way=None, policy=None, hunt=None, generation=2, target=179):
    """Play a hunt for ``target`` (Gen II Mareep, 179, by default) through ``battles``, the wild species met
    in order by Pokédex number, with ``flees`` run attempts, and return the replay's result. Each battle is
    met under ``hunt``, or under the box goal when given as ``(species, 'box')``. ``under_way`` is the
    species of a battle the checkpoint starts in, before the run has a goal. ``policy`` is a real policy
    of ``generation``, or a stand-in."""
    import pokesim.scenarios as scenarios
    from pokesim.planning.stance import HUNT, STORY
    from pokesim.strategy_data import SPECIES
    hunt = hunt or SimpleNamespace(key='collection_hunt', kind=HUNT)
    box = SimpleNamespace(key='collection_box', kind=STORY)
    # Gen I battle memory holds the internal species index, which the replay turns into a Pokédex number.
    index = {entry.get('dex'): key for key, entry in SPECIES.items()} if generation == 1 else {}
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': generation, 'rom_sha1': 'f' * 40}),
                                               encoding='utf-8')
    steps = [SimpleNamespace(in_battle=1, enemy_species=under_way, goal=None)] if under_way else []
    steps += [SimpleNamespace(in_battle=0, enemy_species=0, goal=hunt)]
    for battle in battles:
        species, goal = battle if isinstance(battle, tuple) else (battle, 'hunt')
        steps += [SimpleNamespace(in_battle=1, enemy_species=index.get(species, species),
                                  goal=box if goal == 'box' else hunt),
                  SimpleNamespace(in_battle=0, enemy_species=0, goal=hunt)]
    for step in steps:
        step.started, step.map_name, step.party = False, 'Route 42', []
    if policy is None:
        policy = SimpleNamespace(flees={}, recoveries=0, details=lambda: {}, goal=None)
    policy.flees['attempts'] = flees
    run = fake_run(policy, None)
    run.generation = generation

    def read():
        # The policy holds the goal the battle was met under when the battle's first frame is read.
        snapshot = steps[min(run.frame, len(steps) - 1)]
        policy.goal = snapshot.goal
        return snapshot
    run.read = read

    def step(snapshot):
        run.frame += 1
    run.step = step
    caught = lambda snapshot: [('owned', str(target), 'Target')] if run.frame == len(steps) - 1 else []
    watch = fake_watch(run, earns=False, marks=caught)
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom: (run, watch))
    return play(Scenario(name='hunt', folder=tmp_path, checkpoint=checkpoint, until=f'owned:{target}', min_flees=1))


def test_a_hunt_whose_first_wild_battle_is_its_target_owes_no_run(tmp_path, monkeypatch):
    # A Gold postgame hunt for Mareep met Mareep in its first battle on Route 42 and caught it, so it had
    # nothing to run from, and min_flees failed it with 0 run attempts.
    assert _hunt(tmp_path, monkeypatch, [179], flees=0)['passed']
    assert _hunt(tmp_path, monkeypatch, [41, 179], flees=1)['passed']
    # A Zubat fought out on the way still fails the hunt.
    assert _hunt(tmp_path, monkeypatch, [41, 179], flees=0)['failure'] == (
        '0 run attempts, fewer than 1, in 1 other wild battles')


def test_a_battle_under_way_at_the_checkpoint_owes_no_run(tmp_path, monkeypatch):
    # The Gold Mareep hunt starts in a Graveler battle in the Silver Cave. With a field cure the run met
    # Mareep first on Route 42, and min_flees failed it for the Graveler battle it never chose.
    assert _hunt(tmp_path, monkeypatch, [179], flees=0, under_way=75)['passed']
    assert _hunt(tmp_path, monkeypatch, [41, 179], flees=0, under_way=75)['failure'] == (
        '0 run attempts, fewer than 1, in 1 other wild battles')


def test_a_battle_met_under_another_goal_owes_no_run(tmp_path, monkeypatch):
    # The Gold Mareep hunt's run fought a Silver Cave Ursaring under the box goal, before the hunt began,
    # then met Mareep first on Route 42, and min_flees failed it for a battle the hunt never met.
    assert _hunt(tmp_path, monkeypatch, [(217, 'box'), 179], flees=0)['passed']
    # A Zubat the hunt itself met still fails it.
    assert _hunt(tmp_path, monkeypatch, [(217, 'box'), 41, 179], flees=0)['failure'] == (
        '0 run attempts, fewer than 1, in 1 other wild battles')


@pytest.mark.parametrize('generation', [1, 2])
def test_each_generations_policy_counts_a_battle_its_hunt_met(tmp_path, monkeypatch, generation):
    # The count reads the goal the real policy holds and the kind on that generation's own Goal. A renamed
    # attribute fails here instead of counting no battle, which would pass every min_flees scenario unchecked.
    from pokesim.planning.stance import HUNT, STORY
    if generation == 1:
        from pokesim.policies.progression import Goal
        from pokesim.policies.strategic import StrategicPolicy
        policy, target = StrategicPolicy(1), 46
        hunt = Goal('catch_paras', 'Catch Paras', 'Hunt it', kind=HUNT)
    else:
        from pokesim.gen2.policy import Policy
        from pokesim.gen2.policy.state import Goal
        policy, target = Policy(gen2_game('gold'), seed=1, starter='cyndaquil'), 179
        hunt = Goal('collection_hunt', 'Hunt Mareep', 'Route 42', 0, 0, kind=HUNT)
    # A fresh policy holds no hunt yet.
    assert getattr(policy.goal, 'kind', STORY) == STORY
    result = _hunt(tmp_path, monkeypatch, [41, target], flees=0, policy=policy, hunt=hunt, generation=generation,
                   target=target)
    assert result['failure'] == '0 run attempts, fewer than 1, in 1 other wild battles'
