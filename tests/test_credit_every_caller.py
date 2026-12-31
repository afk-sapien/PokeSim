"""One run's achievements, a reload out of a battle that cannot end and the same achievements again, through
every caller of the one Achievements function, each with its own reload (docs/design/achievement-credit.md
section 5, test 5).
"""
import hashlib
import io
import json
import threading
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokecore.emulator_state import checkpoint_metadata
from pokesim import config, scenarios
from pokesim.emulator import Emulator
from pokesim.events import RunMemory
from pokesim.invariants import Invariants
from pokesim.replay import rung
from pokesim.runtime.supervision import Supervisor
from pokesim.scenarios import Gen2Watch, Scenario
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE, StallWatch, worker_watch
from pokesim.store import Store
from pokesim.strategy_data import MAPS
from test_events import snap
from test_strategy import mon

# The quiet window every caller plays with, in game minutes.
QUIET = 20
QUIET_REASON = f'nothing achieved for {QUIET} game minutes'


def legs(*parts):
    """(experience, fields) for each game minute, from (minutes, changes) legs. Each leg's changes add to the
    last leg's fields, except a ``battle``, which is its own leg's."""
    minutes, fields = [], {}
    for length, changes in parts:
        fields = {**{key: value for key, value in fields.items() if key != 'battle'}, **changes}
        minutes += [(fields['experience'], fields)] * length
    return minutes


# The game minutes a wild battle that cannot end runs before every caller reloads out of it.
HUNG = 4
# The last credit is at minute 45, so the window trips at 65. A caller that misses the badge, the flag, or the
# experience and level trips at 20, 35 or 50, and one that counts the reload's extra Pokémon held or the replay
# trips later. The gate never reloads and the stage ladder not before its own 30 minute limit, so each is still
# in the battle when it trips.
CREDIT = legs((15, {'experience': 100000, 'badges': 0x7F, 'flags': b'\x01', 'boxed': 5}),
              (15, {'badges': 0xFF}),                                     # 15 a badge
              (10, {'flags': b'\x02'}),                                   # 30 a flag set while another clears
              (5, {'boxed': 4}),                                          # 40 one Pokémon released
              (1, {'experience': 100500, 'level_up': 1}),                 # 45 experience and a level past the best
              (1, {'battle': True}),                                      # 46 a battle that cannot end
              (5, {'experience': 100000, 'level_up': 0, 'boxed': 5}),     # the reload: the save from minute 35
              (50, {'experience': 100500, 'level_up': 1, 'boxed': 4}))    # the release and the level again


class Tape:
    """What a run reads at each game minute of ``plan``. The battle leg never ends by itself: the run reads it
    until its caller reloads, and from the reload on reads the legs after it."""

    def __init__(self, plan):
        self.plan, self.reloaded = plan, None
        self.battle = next(index for index, (_, fields) in enumerate(plan) if fields.get('battle'))

    def at(self, minute):
        index = self.battle + 1 + minute - self.reloaded if self.reloaded is not None else min(minute, self.battle)
        return self.plan[min(index, len(self.plan) - 1)]

    def hung(self, minute):
        return self.reloaded is None and minute - self.battle >= HUNG

    def reload(self, minute):
        self.reloaded = minute


def gen1(minute, tape):
    experience, changes = tape.at(minute)
    party = (mon(level=56 + changes.get('level_up', 0), hp=100, max_hp=100, experience=experience),)
    battle = dict(in_battle=1, enemy_species=0x99, enemy_level=50) if changes.get('battle') else {}
    return snap(frame=minute * MINUTE, map=MAPS['INDIGO_PLATEAU_LOBBY'], party=party, badges=changes['badges'],
                event_flags=changes['flags'], box_counts=(changes['boxed'],), **battle)


def gen2(minute, tape):
    experience, changes = tape.at(minute)
    vaporeon = SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4), species=134, dex=134, level=60 + changes.get('level_up', 0),
                               experience=experience, egg=False, friendship=0, nick='VAPOREON', name='VAPOREON',
                               hp=100, status=0, pp=(10, 10, 10, 10))
    return SimpleNamespace(valid=True, started=True, map=1, map_name='Route 1', x=5, y=5,
                           owned=frozenset({134}), badges=changes['badges'] | 0x0100, hall_of_fame_count=3,
                           event_flags=changes['flags'], party=(vaporeon,), stored=(),
                           in_battle=int(changes.get('battle', False)), enemy_species=130, enemy_level=50, enemy_hp=100,
                           all_fainted=False, pockets={'balls': ()}, tiles=(), playtime_seconds=minute * 60, items=(),
                           step_count=0, breeding_compatible=False, text='')


def gen2_policy(**fields):
    return SimpleNamespace(in_league=lambda snapshot: False, goal=None, collection={}, demand={}, present_caught=None,
                           constant=lambda snapshot: 'ROUTE_1', hopeless_battle=lambda snapshot: False, **fields)


def red_worker(stall):
    emu = Emulator.__new__(Emulator)
    emu.stall, emu.loop_guard, emu.supervisor, emu.mem = stall, None, Supervisor(), RunMemory()
    emu.policy = SimpleNamespace(goal=None, on_restore=lambda: None)
    emu.pb, emu.store, emu.play_clock = Mock(), Mock(), Mock(frames=0)
    emu._enforce_options, emu._handle_events, emu._state_bytes, emu._manifest = Mock(), Mock(), Mock(), Mock()
    emu.prev_snapshot, emu.pending, emu.rom_sha1, emu.lock = None, [], 'unverified-test-rom', threading.Lock()
    emu.last_pos = emu.invalid_frame = emu.battle_frame = None
    stall.progress(0, 0.0)
    return emu


def reload_on_load(emu, tape):
    """The cartridge goes back to before the battle only when the worker's loader loads the save into it."""
    emu.pb.load_state.side_effect = lambda state: tape.reload(emu.play_clock.frames // MINUTE)


def live_red(plan, tmp_path, monkeypatch):
    stall, tape = StallWatch(game_minutes=QUIET, real_minutes=0), Tape(plan)
    emu = red_worker(stall)
    emu.store = Store(tmp_path / 'red')
    emu.store.upgrade_trade_preferences = lambda party: None
    emu.policy.load_state_dict = lambda state: None
    monkeypatch.setattr('pokesim.emulator.open_state', lambda path: io.BytesIO(b'state'))
    monkeypatch.setattr('pokesim.emulator.read_snapshot', lambda *args: gen1(emu.play_clock.frames // MINUTE, tape))
    reload_on_load(emu, tape)
    save = emu.store.write_checkpoint(b'state', {**checkpoint_metadata(), 'rom_sha1': 'unverified-test-rom',
                                                 'policy': config.POLICY, 'frame': 0, 'policy_state': {},
                                                 'run_memory': {}})
    with closing(emu.store):
        for minute in range(len(plan)):
            emu.play_clock.frames = emu.frame = minute * MINUTE
            if tape.hung(minute):
                # Emulator._unstick loads a save from before the battle.
                emu._load_state_file(save)
                assert tape.reloaded == minute
                emu.play_clock.frames = emu.frame = minute * MINUTE
            emu._observe()
            if stall.stalled(minute * MINUTE):
                return minute, QUIET_REASON
    return None


def live_gold(plan, tmp_path, monkeypatch):
    """What the observation writes to the journal and the PC is left out."""
    from pokesim.gen2 import emulator as module
    from pokesim.gen2 import npc_trades, release, steps
    from pokesim import pcvalue
    stall, tape = StallWatch(game_minutes=QUIET, real_minutes=0), Tape(plan)
    for owner, name, value in ((module, 'game_clock', lambda *args: None), (module.journal, 'events', lambda *args: ()),
                               (module.journal, 'party_events', lambda *args: ()), (steps, 'observe_mew', lambda *args: None),
                               (npc_trades, 'completed', lambda *args: ()), (pcvalue, 'full_notice', lambda *args: False),
                               (release, 'headroom', lambda snapshot: 1),
                               (module, 'open_state', lambda path: io.BytesIO(b'state'))):
        monkeypatch.setattr(owner, name, value)
    emu = module.Emulator.__new__(module.Emulator)
    emu.stall, emu.loop_guard, emu.supervisor, emu.store = stall, None, Supervisor(), Store(tmp_path / 'gold')
    emu.store.upgrade_trade_preferences = lambda party: None
    emu.policy = gen2_policy(menu=None, load_state_dict=lambda state: None)
    emu.data = SimpleNamespace(map_ids={'INDIGO_PLATEAU_POKECENTER_1F': 2}, species={134: {'name': 'Vaporeon'}})
    emu.history = {'maps': [1, 9], 'owned': [134], 'badges': 0x00FF, 'league': 3, 'npc_trades': []}
    emu.pb, emu.play_clock, emu.rom_sha1, emu.frame = Mock(), Mock(frames=0), 'rom', 0
    emu.tracker, emu.statistics, emu.audio, emu.steps = Mock(), Mock(previous=None), Mock(), SimpleNamespace(value={'total': 0})
    emu._sync_options, emu._champion_shop, emu._event, emu._sync_clock = Mock(), Mock(), Mock(), Mock()
    emu._publish_frame = Mock()
    emu.releases = SimpleNamespace(observe=lambda *args: ())
    from pokesim.planning.losses import LastBattle
    emu.last_battle = LastBattle()
    emu.previous = emu.invalid_frame = emu.screen_key = emu.battle_frame = None
    emu.preparation, emu.manual_mode, emu.explored, emu.progress_keys = True, False, set(), []
    emu._read = lambda observe=False: gen2(emu.frame // MINUTE, tape)
    save = emu.store.write_checkpoint(b'state', {**checkpoint_metadata(), 'generation': 2, 'rom_sha1': 'rom', 'frame': 0,
                                                 'policy_state': {}, 'run_memory': {}, 'gen2_history': emu.history})
    reload_on_load(emu, tape)
    stall.progress(0, 0.0)
    with closing(emu.store):
        for minute in range(len(plan)):
            emu.play_clock.frames = emu.frame = minute * MINUTE
            if tape.hung(minute):
                # Emulator._unstick loads a save from before the battle.
                emu._load_state_file(save)
                assert tape.reloaded == minute
                emu.play_clock.frames = emu.frame = minute * MINUTE
            emu._observe()
            if stall.stalled(minute * MINUTE):
                return minute, QUIET_REASON
    return None


def gold_run(plan):
    tape = Tape(plan)
    data = SimpleNamespace(species={134: {'name': 'Vaporeon'}}, events={}, maps=None, map_ids={})
    policy = gen2_policy(monitor_tables={'stood_down': {}}, ladder_rung=None, recoveries=0,
                         details=lambda: {'reason': 'test'})
    made = SimpleNamespace(generation=2, frame=0, data=data, policy=policy, waiting=lambda snapshot: False,
                           history={'maps': [1, 9], 'owned': [134], 'badges': 0x00FF, 'league': 3},
                           invariants=Invariants(2), stop=lambda: None)
    made.read = lambda: gen2(made.frame // MINUTE, tape)
    made.reload = lambda path, why: tape.reload(made.frame // MINUTE)

    def step(snapshot):
        made.frame += MINUTE
    made.step = step
    return made


def gate(plan, tmp_path, monkeypatch):
    found = []
    monkeypatch.setattr(rung, '_bundle', lambda run, snap, folder, before, reason, *args, **fields: found.append(reason))
    run, watch = gold_run(plan), rung.GateWatch(tmp_path, None, QUIET, 1000)
    for minute in range(len(plan)):
        run.frame = minute * MINUTE
        if watch(run, run.read()):
            return minute, found[0]
    return None


def play(run, watch, tmp_path, monkeypatch, length):
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom=None: (run, watch))
    # The run is a stand-in, so no other game's data has to be loaded in another process.
    monkeypatch.setattr(scenarios, 'gen1_variant', lambda scenario: None)
    monkeypatch.setattr(scenarios.config, 'BATTLE_TIMEOUT_SECONDS', (HUNG - 1) * MINUTE / scenarios.FRAMES_PER_SECOND)
    checkpoint = tmp_path / 'start.state'
    manifest = {'generation': run.generation, 'rom_sha1': hashlib.sha1(b'c').hexdigest()}
    checkpoint.with_suffix('.json').write_text(json.dumps(manifest), encoding='utf-8')
    result = scenarios.play(Scenario(folder=tmp_path, name='league', checkpoint=checkpoint,
                                     budget_game_minutes=length, max_quiet_game_minutes=QUIET))
    return None if result['passed'] else (result['game_minutes'], result['failure'])


def scenario_gold(plan, tmp_path, monkeypatch):
    run = gold_run(plan)
    return play(run, Gen2Watch(run), tmp_path, monkeypatch, len(plan))


def scenario_red(plan, tmp_path, monkeypatch):
    run = RedRun(plan)
    return play(run, scenarios.Gen1Watch(run), tmp_path, monkeypatch, len(plan))


class RedRun:
    """A Gen I headless run that reads ``plan`` one game minute at a time."""
    generation = 1

    def __init__(self, plan, tape=None):
        self.tape, self.frame, self.events, self.memory = tape or Tape(plan), 0, [], RunMemory()
        self.policy = SimpleNamespace(details=lambda: {'reason': 'League'}, goal=SimpleNamespace(key='league', title='League'),
                                      recoveries=0, mode='walk', collection=SimpleNamespace(version='red'),
                                      hopeless_battle=lambda snapshot: False)
        self.invariants = Invariants(1)
        image = SimpleNamespace(save=lambda out, format: out.write(b'png'))
        self.pb = SimpleNamespace(tick=lambda frames, render: None, memory=bytearray(0x10000),
                                  screen=SimpleNamespace(image=image))

    def read(self):
        return gen1(self.frame // MINUTE, self.tape)

    def step(self, snapshot):
        self.frame += MINUTE

    def save(self, path, compress=False):
        path.write_bytes(b'state')
        path.with_suffix('.json').write_text(json.dumps({'frame': self.frame}), encoding='utf-8')
        return path

    def reload(self, path, why):
        self.tape.reload(self.frame // MINUTE)

    def stop(self):
        pass


def ladder(run, tmp_path, monkeypatch, *options):
    from tools import stage_ladder as module
    found = []
    cartridge = SimpleNamespace(version='red', generation=1, sha1='abc')
    monkeypatch.setattr(module, 'prepare', lambda rom, code: (cartridge, ''))
    monkeypatch.setattr(module, 'open_fresh', lambda *args: (run, scenarios.Gen1Watch(run), run.read))
    monkeypatch.setattr(module, '_bundle', lambda run, snap, folder, before, reason, missing, minute, marks, **fields:
                        found.append((minute, reason)) or {'reason': reason})
    module.main(['snapshot', 'red.gb', str(tmp_path / 'red'), '--max-stalls', '1', *options])
    return found[0] if found else None


def stage_ladder(plan, tmp_path, monkeypatch):
    return ladder(RedRun(plan), tmp_path, monkeypatch, '--quiet', str(QUIET), '--game-hours', str(len(plan) / 60))


def find_stalls(plan, tmp_path, monkeypatch, every=False):
    """The first stall find_stalls notices, or with ``every`` each one."""
    from pokesim import ram, screen
    from pokesim.replay import find_stalls as module
    from pokesim.runtime import headless

    def keep(run, folder, report, before=None, png=None):
        folder.mkdir(parents=True)
        (folder / 'report.json').write_text(json.dumps(report, default=str), encoding='utf-8')
        return folder
    run = RedRun(plan)
    monkeypatch.setattr(headless, 'HeadlessRun', lambda *args, **kwargs: run)
    monkeypatch.setattr(module, 'keep_run', keep)
    monkeypatch.setattr(ram, 'read_snapshot', lambda memory, frame: gen1(frame // MINUTE, run.tape))
    monkeypatch.setattr(screen, 'Screen', lambda memory: SimpleNamespace(text=''))
    out = tmp_path / 'out'
    module.main(['--rom', 'red.gb', '--output', str(out), '--hours', str(len(plan) / 60), '--stall-minutes', str(QUIET),
                 '--give-up-minutes', '0'])
    # find_stalls has one kind of stall: a quiet stretch of --stall-minutes.
    stalls = [(stall['noticed_frame'] // MINUTE, QUIET_REASON if stall['kind'] == 'quiet' else stall['kind'])
              for stall in json.loads((out / 'summary.json').read_text(encoding='utf-8'))['stalls']]
    return stalls if every else stalls[0] if stalls else None


CALLERS = {'live red': live_red, 'live gold': live_gold, 'gate': gate, 'scenario gold': scenario_gold,
           'scenario red': scenario_red, 'stage ladder': stage_ladder, 'find_stalls': find_stalls}


@pytest.mark.parametrize('caller', CALLERS)
def test_every_caller_credits_a_run_and_its_reload_the_same(caller, tmp_path, monkeypatch):
    assert CALLERS[caller](CREDIT, tmp_path, monkeypatch) == (65, QUIET_REASON)


# The game minutes a healthy hunt spares at the start of a quiet stretch (invariants.spare), and a run that
# achieves nothing for longer than those and the quiet window together, then meets a battle (Tape).
SPARED = 10
FLAT = legs((QUIET + SPARED + 5, {'experience': 100000, 'badges': 0xFF, 'flags': b'\x01', 'boxed': 5}),
            (1, {'battle': True}))


def end_hunt(policy, finished):
    from pokesim.gen2 import postgame
    postgame.state(policy)['activity'] = {'kind': 'quality', 'species': 16, 'better': finished}
    postgame.finish(policy)


def end_race(policy, finished):
    from pokesim.gen2 import marathon
    race = {**marathon.engine.candidate(), 'kind': 'marathon', 'started_frame': 0, 'progress_frame': 0}
    marathon.finish(policy, {**race, 'checkpoint': len(marathon.course(policy.data).points) if finished else 3})


def end_training(policy, finished):
    from pokesim.gen2 import kinds, training
    from pokesim.gen2.policy import Goal
    from tests.test_gen2_full_bag import Named, mon as member, view
    trainee = member(1, level=41)
    training.begin(policy, kinds.project({'identity': training.identity(trainee), 'target': 16, 'item': None, 'species': 16,
                                          'terminal': True, 'level_goal': 41, 'start_level': 40}))
    if not finished:
        # A stall or a spent budget sets the trainee aside (standdown.carry_over).
        training.stand_down(policy, training.train_key(training.identity(trainee)))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(training, 'next_project', lambda *args: None)
        assert training.journey(policy, view(policy.data, [], party=[trainee]), Named(), Goal) is None


def end_tower(policy, finished):
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Goal
    policy.collection['tower'] = {'entered': finished, 'returning': True, 'abandoned': not finished, 'cap': 30, 'original': [],
                                  'wins': 7}
    hall = SimpleNamespace(map=policy.data.map_ids['OLIVINE_POKECENTER_1F'], x=3, y=3, party=(), stored=(), frame=100)
    assert tower.challenge(policy, hall, Goal) is None and 'tower' not in policy.collection


def end_project(policy, finished):
    policy.collection.director.finish({'method': 'catch', 'key': 'catch:repeat', 'repeat': True}, 0, finished, 'Over')


@pytest.mark.parametrize('finished', [False, True], ids=['given up', 'finished'])
@pytest.mark.parametrize('end', [end_hunt, end_race, end_training, end_tower, end_project])
def test_only_a_goal_run_that_finished_restarts_the_gates_quiet_stretch(tmp_path, monkeypatch, end, finished):
    from pokesim.gen2 import tower
    from pokesim.gen2.policy import Policy
    from pokesim.policies.director import AdventureDirector
    from tests.game_data import gen2_game
    monkeypatch.setattr(rung, '_bundle', lambda *args, **fields: None)
    monkeypatch.setattr(tower, 'Memory', lambda *args: SimpleNamespace(byte=lambda name: 3))
    red = end is end_project
    run, watch = RedRun(FLAT) if red else gold_run(FLAT), rung.GateWatch(tmp_path, None, QUIET, 1000)
    if red:
        policy = run.policy
        policy.collection = SimpleNamespace(director=AdventureDirector())
    else:
        policy = Policy(gen2_game('crystal'), seed=1, starter='cyndaquil')
        policy.memory, run.policy.collection = None, policy.collection
    for minute in range(len(FLAT)):
        run.frame = minute * MINUTE
        if minute == 7:
            end(policy, finished)
        if watch(run, run.read()):
            break
    assert minute == (QUIET + 7 if finished else QUIET)


def hunting():
    """A Red run of FLAT whose healthy hunt spares its first SPARED game minutes (PlayClock.exempt)."""
    run = RedRun(FLAT)
    run.store = SimpleNamespace(exempt=lambda: min(run.frame, SPARED * MINUTE), settled=lambda: None)
    return run


def red_gate(run, tmp_path, monkeypatch):
    found = []
    monkeypatch.setattr(rung, '_bundle', lambda run, snap, folder, before, reason, *args, **fields: found.append(reason))
    watch = rung.GateWatch(tmp_path, None, QUIET, 1000)
    for minute in range(len(FLAT)):
        run.frame = minute * MINUTE
        if watch(run, run.read()):
            return minute, found[0]
    return None


OFFLINE = {'gate': red_gate,
           'scenario red': lambda run, tmp_path, monkeypatch: play(run, scenarios.Gen1Watch(run), tmp_path, monkeypatch,
                                                                   len(FLAT)),
           'stage ladder': lambda run, tmp_path, monkeypatch: ladder(run, tmp_path, monkeypatch, '--quiet', str(QUIET),
                                                                     '--game-hours', str(len(FLAT) / 60))}


@pytest.mark.parametrize('caller', OFFLINE)
def test_every_offline_caller_counts_quiet_on_the_workers_clock(caller, tmp_path, monkeypatch):
    """The frames a healthy hunt spared are no quiet (stalls.quiet_sources), so the QUIET limit trips SPARED game
    minutes late."""
    run = hunting()
    worker = worker_watch(run.store)
    worker.progress(0, 0)
    run.frame = (QUIET + SPARED) * MINUTE
    assert worker.counted(run.frame) == QUIET * MINUTE > worker.counted(run.frame - MINUTE)
    assert OFFLINE[caller](hunting(), tmp_path, monkeypatch) == (QUIET + SPARED, QUIET_REASON)


def test_find_stalls_credits_nothing_a_reload_out_of_a_hung_battle_brings_back(tmp_path, monkeypatch):
    """find_stalls reloads only after its first stall, at 65. Counting the save's extra Pokémon held would put the
    next at 86, and the replayed level at 90."""
    assert find_stalls(CREDIT, tmp_path, monkeypatch, every=True) == [(65, QUIET_REASON), (85, QUIET_REASON)]


def test_live_red_counts_no_rise_across_a_long_invalid_stretch(monkeypatch):
    """A Gen I party fails validation while a PC transfer writes it. A last valid reading more than 120 frames
    back is no base for a rise."""
    stall = StallWatch(game_minutes=QUIET, real_minutes=0)
    emu = red_worker(stall)
    six = snap(map=MAPS['INDIGO_PLATEAU_LOBBY'], party=(mon(level=56, hp=100, max_hp=100, experience=100000),),
               badges=0x7F, event_flags=b'\x01', box_counts=(5,))
    five = replace(six, box_counts=(4,))
    # More HP than its most, as a party the PC is writing reads.
    torn = replace(six, party=(mon(level=56, hp=101, max_hp=100, experience=100000),))
    assert not torn.valid

    def read(frame, reading):
        emu.play_clock.frames = emu.frame = frame
        monkeypatch.setattr('pokesim.emulator.read_snapshot', lambda *args: replace(reading, frame=frame))
        emu._observe()
    for minute in range(QUIET - 1):
        read(minute * MINUTE, six)
    release = (QUIET - 1) * MINUTE
    read(release, five)
    for frame in range(release + 30, release + 151, 30):
        read(frame, torn)
    read(release + 180, six)
    assert stall.stalled(QUIET * MINUTE)


def test_the_gate_counts_no_trainer_win_that_earns_nothing(tmp_path, monkeypatch):
    """A trainer won again in the same League epoch writes a journal entry and earns nothing (design section 2)."""
    found = []
    monkeypatch.setattr(rung, '_bundle', lambda run, snap, folder, before, reason, *args, **fields: found.append(reason))
    plan = legs((QUIET + 5, {'experience': 100000, 'badges': 0xFF, 'flags': b'\x01', 'boxed': 5}), (1, {'battle': True}))
    run, watch = RedRun(plan), rung.GateWatch(tmp_path, None, QUIET, 1000)
    for minute in range(QUIET + 5):
        run.frame = minute * MINUTE
        run.events = [SimpleNamespace(type='trainer', title='Beat a trainer again')]
        if watch(run, run.read()):
            break
    assert (minute, found) == (QUIET, [QUIET_REASON])


class Cycle:
    """A Red run that comes back from each reload with four in the box, catches a fifth ``CATCH`` game minutes later
    and meets a battle that cannot end ``FIGHT`` game minutes later, counted from the start or the last reload."""
    CATCH, FIGHT = 3, 5

    def __init__(self):
        self.reloaded = 0

    def at(self, minute):
        since = minute - self.reloaded
        fields = {'experience': 100000, 'badges': 0xFF, 'flags': b'\x01', 'boxed': 4 + (since >= self.CATCH),
                  'battle': since >= self.FIGHT}
        return fields['experience'], fields

    def reload(self, minute):
        self.reloaded = minute


def test_the_stage_ladder_keeps_its_battle_reloads_through_a_rise_in_pokemon_held(tmp_path, monkeypatch):
    """Live's reload ladder climbs through a rise in Pokémon held too (KEEPS_LADDER)."""
    found = ladder(RedRun(None, Cycle()), tmp_path, monkeypatch, '--quiet', '60', '--battle-minutes', '2',
                   '--max-battle-reloads', '1', '--game-hours', '1')
    assert found == (14, 'a battle could not end after 1 reloads')
