"""A boss loss gives back what the attempt earned and starts the quiet window again without credit, the
same way on every caller (docs/design/achievement-credit.md section 9).

One lost League run is not a stall. A second loss with nothing achieved since the first is. The loss loop
check (stalls.LossLoop) stays in shadow, so LOSS_LIMIT short losses with training between them change no
window. Each caller plays the same game minutes: live Red and Gold, the gate, a scenario replay, the stage
ladder and find_stalls.
"""
import hashlib
import io
import json
import threading
import time
from contextlib import closing, nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokecore.emulator_state import checkpoint_metadata
from pokesim import scenarios
from pokesim.emulator import Emulator
from pokesim.events import RunMemory
from pokesim.gen2.emulator import Emulator as Gen2Emulator
from pokesim.invariants import Invariants
from pokesim.replay import rung
from pokesim.runtime.supervision import Supervisor
from pokesim.scenarios import Gen2Watch, Scenario
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE, LOSS_GAME_MINUTES, LOSS_LIMIT, LossLoop, StallWatch
from pokesim.store import Store
from pokesim.strategy_data import MAPS
from test_events import snap
from test_strategy import mon

# The quiet window every caller plays with, in game minutes.
QUIET = 20
QUIET_REASON = f'nothing achieved for {QUIET} game minutes'


def schedule(*legs):
    """(where, experience, fields) for each game minute, from (minutes, where, earning) legs, an optional
    count of levels the leg's first minute gains and optional fields each of its minutes reads, such as the
    Pokémon ``boxed`` or a ``battle`` that cannot end (Tape). ``where`` is 'out', 'league' or 'lost', a League
    room where the party blacks out. Earning minutes gain experience."""
    minutes, experience, level = [], 100000, 0
    for length, where, earning, *extra in legs:
        level += extra[0] if extra else 0
        changes = extra[1] if len(extra) > 1 else {}
        for _ in range(length):
            experience += 100 if earning else 0
            minutes.append((where, experience, {'level_up': level, **changes}))
    return minutes


LOST_RUN = [(24, 'league', True), (1, 'lost', False)]
# One lost 25 minute League run: the window starts again at the loss, minute 25.
ONE_LOSS = schedule((1, 'out', False), *LOST_RUN, (34, 'out', False))
# Two lost runs with nothing earned between them: the second loss, minute 52, trips.
TWO_LOSSES = schedule((1, 'out', False), *LOST_RUN, (2, 'out', False), *LOST_RUN, (7, 'out', False))
# The same with experience between them, which is activity and no durable credit: the second loss still
# trips, as the window runs on from the last experience before the second run, minute 27.
TRAINED_BETWEEN = schedule((1, 'out', False), *LOST_RUN, (2, 'out', True), *LOST_RUN, (7, 'out', False))
# The same with a level past the best between them, which is durable: the second loss starts the window again.
LEVEL_BETWEEN = schedule((1, 'out', False), *LOST_RUN, (2, 'out', True, 1), *LOST_RUN, (7, 'out', False))
# Two lost runs with nothing earned between them, where the reading that opens the second run's attempt
# also gains a level past the best. The level is the attempt's, so its loss gives it back and the second
# loss, minute 52, trips. Crediting the level before the attempt opens makes it durable credit between
# the losses, so the second loss starts the window again and nothing trips.
LEVEL_AT_ENTRY = schedule((1, 'out', False), *LOST_RUN, (2, 'out', False), (24, 'league', True, 1), (1, 'lost', False),
                          (7, 'out', False))
# A lost League run, a release of a Pokémon a linked adventure asks for (WANTED) and a second run whose first
# battle cannot end. A caller that reloads out of it, at minute 34, loses that attempt with nothing durable
# earned since the first loss, and the save it loads holds the Pokémon again, which is no catch. So the window
# runs on from the first loss and trips at 45, as on a caller still in the battle. A Gen II load that kept the
# reading from before it counts the Pokémon as a catch for that adventure and trips at 54.
BOX5, BOX4 = {'boxed': 5}, {'boxed': 4}
HUNG_IN_LEAGUE = schedule((1, 'out', False, 0, BOX5), (24, 'league', True, 0, BOX5), (1, 'lost', False, 0, BOX5),
                          (2, 'out', False, 0, BOX4), (2, 'league', False, 0, BOX4),
                          (1, 'league', False, 0, {**BOX4, 'battle': True}), (30, 'out', False, 0, BOX5))
# Short lost runs with training between each. The LOSS_LIMIT-th loss, minute 89, is a loss loop, which the
# shadow check only logs, and each run is shorter than the window, so nothing trips.
LOOP = schedule(*[(5, 'out', True), (9, 'league', True), (1, 'lost', False)] * LOSS_LIMIT, (5, 'out', True))


def legs(*parts):
    """(where, experience, fields) for each game minute out of the League, from (minutes, changes) legs. Each
    leg's changes add to the last leg's fields, except a ``battle``, which is its own leg's."""
    minutes, fields = [], {}
    for length, changes in parts:
        fields = {**{key: value for key, value in fields.items() if key != 'battle'}, **changes}
        minutes += [('out', fields['experience'], fields)] * length
    return minutes


# The game minutes a wild battle that cannot end runs before every caller reloads out of it.
HUNG = 4
# One run's achievements and a release, then a battle that cannot end, which a caller reloads out of as its
# own code does, to the save from before the release, and plays the release and the level again. The last
# credit is at minute 45, so the window trips at 65. A caller that misses the badge, the flag, or the
# experience and level trips at 20, 35 or 50, and one that counts the reload's extra Pokémon held or the
# replay trips later (docs/design/achievement-credit.md section 5, test 5). The gate never reloads and the
# stage ladder not before its own 30 minute limit, so each is still in the battle when it trips.
CREDIT = legs((15, {'experience': 100000, 'badges': 0x7F, 'flags': b'\x01', 'boxed': 5}),
              (15, {'badges': 0xFF}),                                     # 15 a badge
              (10, {'flags': b'\x02'}),                                   # 30 a flag set while another clears
              (5, {'boxed': 4}),                                          # 40 one Pokémon released
              (1, {'experience': 100500, 'level_up': 1}),                 # 45 experience and a level past the best
              (1, {'battle': True}),                                      # 46 a battle that cannot end
              (5, {'experience': 100000, 'level_up': 0, 'boxed': 5}),     # the reload: the save from minute 35
              (50, {'experience': 100500, 'level_up': 1, 'boxed': 4}))    # the release and the level again
CASES = {'one loss': (ONE_LOSS, (45, QUIET_REASON)), 'two losses': (TWO_LOSSES, (52, QUIET_REASON)),
         'trained between': (TRAINED_BETWEEN, (52, QUIET_REASON)), 'level between': (LEVEL_BETWEEN, None),
         'level at entry': (LEVEL_AT_ENTRY, (52, QUIET_REASON)), 'hung in league': (HUNG_IN_LEAGUE, (45, QUIET_REASON)),
         'loss loop in shadow': (LOOP, None), 'credit': (CREDIT, (65, QUIET_REASON))}
# A Red run that loses a League run every 25 game minutes, 30 times, and releases a Pokémon and catches one
# again halfway between losses. Each catch is a rise in Pokémon held, which restarts the stall clock but is
# no durable credit, so the second loss, minute 49, keeps the window from the catch at 37, and it trips at 57.
# When the catch let the next loss start the window again, the run never tripped in 750 game minutes.
def boxed(length, where, count):
    return [(where, 100000, {'boxed': count})] * length


RECATCH = (boxed(6, 'out', 5) + boxed(6, 'out', 4) + boxed(1, 'out', 5) + boxed(11, 'league', 5) + boxed(1, 'lost', 5)) * 30


class Tape:
    """What a run reads at each game minute of ``plan``. A battle leg never ends by itself: the run reads it
    until its caller reloads, and from the reload on reads the legs after it."""

    def __init__(self, plan):
        self.plan, self.reloaded = plan, None
        self.battle = next((index for index, minute in enumerate(plan) if minute[2:] and minute[2].get('battle')), None)

    def at(self, minute):
        if self.reloaded is not None:
            index = self.battle + 1 + minute - self.reloaded
        else:
            index = minute if self.battle is None else min(minute, self.battle)
        where, experience, *rest = self.plan[min(index, len(self.plan) - 1)]
        return where, experience, rest[0] if rest else {}

    def hung(self, minute):
        """Whether a battle has run long enough that the application reloads out of it."""
        return self.reloaded is None and self.battle is not None and minute - self.battle >= HUNG

    def reload(self, minute):
        self.reloaded = minute


def gen1(minute, tape):
    where, experience, changes = tape.at(minute)
    room = 'INDIGO_PLATEAU_LOBBY' if where == 'out' else 'LORELEIS_ROOM'
    party = (mon(level=56 + changes.get('level_up', 0), hp=0 if where == 'lost' else 100, max_hp=100,
                 experience=experience),)
    battle = dict(in_battle=1, enemy_species=0x99, enemy_level=50) if changes.get('battle') else {}
    return snap(frame=minute * MINUTE, map=MAPS[room], party=party, badges=changes.get('badges', 255),
                event_flags=changes.get('flags', b''), box_counts=(changes['boxed'],) if 'boxed' in changes else (),
                **battle)


# The species a Gen II box holds when a plan says how many are ``boxed``, one Pokémon each. The last is one a
# linked adventure asks for (gen2_policy), so it is boxed only at 5.
BOXED = (16, 19, 21, 23, 147)
WANTED = BOXED[-1]


def gen2(minute, tape):
    """A Gen II reading. Map 9 is a League room."""
    where, experience, changes = tape.at(minute)
    stored = tuple(SimpleNamespace(trainer_id=1, dvs=(slot, 0, 0, 0), species=species, dex=species, level=5, experience=135,
                                   egg=False, friendship=0, nick='BOXED', name='BOXED', hp=20, status=0)
                   for slot, species in enumerate(BOXED[:changes.get('boxed', 0)]))
    vaporeon = SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4), species=134, dex=134, level=60 + changes.get('level_up', 0),
                               experience=experience, egg=False, friendship=0, nick='VAPOREON', name='VAPOREON',
                               hp=0 if where == 'lost' else 100, status=0)
    return SimpleNamespace(valid=True, started=True, map=1 if where == 'out' else 9, map_name='Route 1', x=5, y=5,
                           owned=frozenset({134}), badges=changes.get('badges', 0x00FF), hall_of_fame_count=3,
                           event_flags=changes.get('flags', b'\x01'), party=(vaporeon,), stored=stored,
                           in_battle=int(changes.get('battle', False)), enemy_species=130, enemy_level=50,
                           all_fainted=where == 'lost', pockets={'balls': ()}, tiles=(), playtime_seconds=minute * 60, items=(), step_count=0,
                           breeding_compatible=False)


def gen2_policy(**fields):
    return SimpleNamespace(in_league=lambda snapshot: snapshot.map == 9, goal=None, collection={}, demand={WANTED: 1},
                           constant=lambda snapshot: 'LANCES_ROOM' if snapshot.map == 9 else 'ROUTE_1',
                           hopeless_battle=lambda snapshot: False, **fields)


def live_red(plan, tmp_path, monkeypatch):
    """Red's worker: each reading goes through Emulator._observe, and a reload resets what a load resets."""
    stall, tape = StallWatch(game_minutes=QUIET, real_minutes=0), Tape(plan)
    emu = Emulator.__new__(Emulator)
    emu.stall, emu.loop_guard, emu.supervisor, emu.mem = stall, None, Supervisor(), RunMemory()
    emu.policy = SimpleNamespace(goal=None, on_restore=lambda: None)
    emu.pb, emu.store, emu.play_clock = Mock(), Mock(), Mock(frames=0)
    emu.store.observation_reads.return_value = nullcontext()
    emu._enforce_options, emu._handle_events, emu._state_bytes, emu._manifest = Mock(), Mock(), Mock(), Mock()
    emu.prev_snapshot, emu.pending, emu.rom_sha1, emu.lock = None, [], 'unverified-test-rom', threading.Lock()
    emu.last_pos = emu.invalid_frame = emu.battle_frame = None
    stall.progress(0, 0.0)
    for minute in range(len(plan)):
        emu.play_clock.frames = emu.frame = minute * MINUTE
        if tape.hung(minute):
            # Emulator._unstick loses a boss attempt under way and loads a save from before the battle, and the
            # load resets the run's reads this way.
            tape.reload(minute)
            emu.supervisor.lost(stall, None, emu.play_clock.frames, time.time())
            Emulator._reset_transient(emu, clear_observation=True)
        reading = gen1(minute, tape)
        monkeypatch.setattr('pokesim.emulator.read_snapshot', lambda *args: reading)
        emu._observe()
        if stall.stalled(minute * MINUTE):
            return minute, stall.quiet_reason(minute * MINUTE, stall.game_frames)
    return None


def live_gold(plan, tmp_path, monkeypatch):
    """Gold's worker: each reading goes through Gen2Emulator._observe, and a reload through its
    _load_state_file. What the observation writes to the journal and the PC is left out."""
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
    emu.previous = emu.invalid_frame = emu.screen_key = emu.battle_frame = None
    emu.preparation, emu.manual_mode, emu.explored, emu.progress_key = True, False, set(), None
    emu._read = lambda observe=False: gen2(emu.frame // MINUTE, tape)
    save = emu.store.write_checkpoint(b'state', {**checkpoint_metadata(), 'generation': 2, 'rom_sha1': 'rom', 'frame': 0,
                                                 'policy_state': {}, 'run_memory': {}, 'gen2_history': emu.history})
    stall.progress(0, 0.0)
    with closing(emu.store):
        for minute in range(len(plan)):
            emu.play_clock.frames = emu.frame = minute * MINUTE
            if tape.hung(minute):
                # Emulator._unstick loses a boss attempt under way and loads a save from before the battle.
                tape.reload(minute)
                emu.supervisor.lost(stall, None, emu.play_clock.frames, time.time())
                emu._load_state_file(save)
                emu.play_clock.frames = emu.frame = minute * MINUTE
            emu._observe()
            if stall.stalled(minute * MINUTE):
                return minute, stall.quiet_reason(minute * MINUTE, stall.game_frames)
    return None


def gold_run(plan):
    """A Gen II replay run that reads ``plan`` one game minute at a time."""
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
    """Play a scenario on ``run``. Its battles time out at HUNG game minutes, so it reloads as the live callers do."""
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


def scenario_replay(plan, tmp_path, monkeypatch):
    run = gold_run(plan)
    return play(run, Gen2Watch(run), tmp_path, monkeypatch, len(plan))


def scenario_red(plan, tmp_path, monkeypatch):
    run = RedRun(plan)
    return play(run, scenarios.Gen1Watch(run), tmp_path, monkeypatch, len(plan))


class RedRun:
    """A Gen I headless run that reads ``plan`` one game minute at a time."""
    generation = 1

    def __init__(self, plan):
        self.tape, self.frame, self.events, self.memory = Tape(plan), 0, [], RunMemory()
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


def stage_ladder(plan, tmp_path, monkeypatch):
    from tools import stage_ladder as ladder
    found = []
    run = RedRun(plan)
    cartridge = SimpleNamespace(version='red', generation=1, sha1='abc')
    monkeypatch.setattr(ladder, 'prepare', lambda rom, code: (cartridge, ''))
    monkeypatch.setattr(ladder, 'open_fresh', lambda *args: (run, scenarios.Gen1Watch(run), run.read))
    monkeypatch.setattr(ladder, '_bundle', lambda run, snap, folder, before, reason, missing, minute, marks, **fields:
                        found.append((minute, reason)) or {'reason': reason})
    ladder.main(['snapshot', 'red.gb', str(tmp_path / 'red'), '--quiet', str(QUIET), '--max-stalls', '1',
                 '--game-hours', str(len(plan) / 60)])
    return found[0] if found else None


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
    stalls = [(stall['noticed_frame'] // MINUTE, stall['stall_reason'])
              for stall in json.loads((out / 'summary.json').read_text(encoding='utf-8'))['stalls']]
    return stalls if every else stalls[0] if stalls else None


CALLERS = {'live red': live_red, 'live gold': live_gold, 'gate': gate, 'scenario': scenario_replay,
           'scenario red': scenario_red, 'stage ladder': stage_ladder, 'find_stalls': find_stalls}


@pytest.mark.parametrize('case', CASES)
@pytest.mark.parametrize('caller', CALLERS)
def test_a_boss_loss_starts_the_quiet_window_again_once_on_every_caller(caller, case, tmp_path, monkeypatch):
    plan, trips = CASES[case]
    assert CALLERS[caller](plan, tmp_path, monkeypatch) == trips


@pytest.mark.parametrize('caller', ['live red', 'scenario red', 'stage ladder', 'find_stalls'])
def test_a_release_and_catch_between_losses_does_not_start_the_window_again(caller, tmp_path, monkeypatch):
    assert CALLERS[caller](RECATCH, tmp_path, monkeypatch) == (57, QUIET_REASON)


def test_find_stalls_credits_nothing_a_reload_out_of_a_hung_battle_brings_back(tmp_path, monkeypatch):
    """find_stalls reloads only out of a battle a stall it noticed is in, so the credit case's reload comes
    after its first stall, at 65. The window starts again there, and nothing the save holds earns credit,
    so the next stall is 20 game minutes later. Counting the save's extra Pokémon held would put it at 86,
    and the replayed level at 90."""
    assert find_stalls(CREDIT, tmp_path, monkeypatch, every=True) == [(65, QUIET_REASON), (85, QUIET_REASON)]


# A stall noticed at minute 20, then a League run from minute 26 whose first minute gains a level, lost at 31 or won.
STALL_THEN_RUN = [(1, 'out', False), (25, 'out', False), (5, 'league', True, 1)]


@pytest.mark.parametrize('won, stalls, ended', [(False, [20], [None]), (True, [20, 50], [6, None])])
def test_find_stalls_ends_a_stall_on_an_attempts_progress_only_once_the_attempt_is_won(won, stalls, ended, tmp_path,
                                                                                        monkeypatch):
    """The level ends the stall only if the run is won, 6 minutes after the stall at 20, and the window then runs
    from the run's last experience at 30. A lost run gives the level back, so the stall it took back stays open
    and no second stall is opened for the same quiet stretch."""
    plan = schedule(*STALL_THEN_RUN, *([] if won else [(1, 'lost', False)]), (25, 'out', False))
    assert find_stalls(plan, tmp_path, monkeypatch, every=True) == [(minute, QUIET_REASON) for minute in stalls]
    kept = json.loads((tmp_path / 'out' / 'summary.json').read_text(encoding='utf-8'))['stalls']
    assert [stall.get('ended_after_minutes') for stall in kept] == ended


@pytest.mark.parametrize('apart, loop', [(24, 'Lost to league 6 times in 120 game minutes.'), (25, None)])
def test_the_loss_loop_counts_only_losses_inside_its_window(apart, loop):
    assert LOSS_LIMIT == 6 and LOSS_GAME_MINUTES == 120
    # Six losses have five gaps between them. Losses 24 game minutes apart span 120 game minutes and make
    # the shadow loop, 25 apart span 125 and do not.
    losses = LossLoop()
    found = [losses.note('league', (loss + 1) * apart * MINUTE) for loss in range(LOSS_LIMIT)]
    assert found == [None] * (LOSS_LIMIT - 1) + [loop]


def test_each_loss_with_durable_credit_before_it_starts_the_window_again():
    stall, supervisor = StallWatch(game_minutes=QUIET), Supervisor()
    stall.progress(0, 0.0)
    for loss in range(LOSS_LIMIT):
        frame = (loss + 1) * 25 * MINUTE
        stall.progress(frame - MINUTE, 0.0, durable=True)
        supervisor.watch_boss('league', False, stall, frame=frame - MINUTE, now=0.0)
        supervisor.watch_boss('league', True, stall, frame=frame, now=0.0)
        assert stall.quiet_reason(frame, stall.game_frames) is None
