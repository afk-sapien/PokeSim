"""A boss loss gives back what the attempt earned and starts the quiet window again without credit, the
same way on every caller (docs/design/achievement-credit.md section 9).

One lost League run is not a stall. A second loss with nothing achieved since the first is, and
LOSS_LIMIT losses to one boss within LOSS_GAME_MINUTES are a loss loop whatever the run achieved between
them. Each caller plays the same game minutes: live Red and Gold, the gate, a scenario replay, the stage
ladder and find_stalls.
"""
import hashlib
import json
from types import SimpleNamespace

import pytest

from pokesim import scenarios
from pokesim.emulator import Emulator
from pokesim.events import RunMemory
from pokesim.gen2.emulator import Emulator as Gen2Emulator
from pokesim.invariants import Invariants
from pokesim.replay import rung
from pokesim.runtime.supervision import Supervisor
from pokesim.scenarios import Gen2Watch, Scenario
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE, LOSS_GAME_MINUTES, LOSS_LIMIT, StallWatch
from pokesim.strategy_data import MAPS
from test_events import snap
from test_strategy import mon

# The quiet window every caller plays with, in game minutes.
QUIET = 20
QUIET_REASON = f'nothing achieved for {QUIET} game minutes'


def schedule(*legs):
    """(where, experience) for each game minute, from (minutes, where, earning) legs. ``where`` is
    'out', 'league' or 'lost', a League room where the party blacks out. Earning minutes gain experience."""
    minutes, experience = [], 100000
    for length, where, earning in legs:
        for _ in range(length):
            experience += 100 if earning else 0
            minutes.append((where, experience))
    return minutes


LOST_RUN = [(24, 'league', True), (1, 'lost', False)]
# One lost 25 minute League run: the window starts again at the loss, minute 25.
ONE_LOSS = schedule((1, 'out', False), *LOST_RUN, (34, 'out', False))
# Two lost runs with nothing earned between them: the second loss, minute 52, trips.
TWO_LOSSES = schedule((1, 'out', False), *LOST_RUN, (2, 'out', False), *LOST_RUN, (7, 'out', False))
# The same with training between them: the second loss starts the window again too.
TRAINED_BETWEEN = schedule((1, 'out', False), *LOST_RUN, (2, 'out', True), *LOST_RUN, (7, 'out', False))
# Short lost runs with training between each: the LOSS_LIMIT-th loss, minute 89, is a loss loop.
LOOP = schedule(*[(5, 'out', True), (9, 'league', True), (1, 'lost', False)] * LOSS_LIMIT, (5, 'out', True))
LOOP_REASON = f'Lost to league {LOSS_LIMIT} times in 75 game minutes.'
CASES = {'one loss': (ONE_LOSS, (45, QUIET_REASON)), 'two losses': (TWO_LOSSES, (52, QUIET_REASON)),
         'trained between': (TRAINED_BETWEEN, None), 'loss loop': (LOOP, (89, LOOP_REASON))}


def gen1(minute, plan):
    where, experience = plan[min(minute, len(plan) - 1)]
    room = 'INDIGO_PLATEAU_LOBBY' if where == 'out' else 'LORELEIS_ROOM'
    party = (mon(level=56, hp=0 if where == 'lost' else 100, max_hp=100, experience=experience),)
    return snap(frame=minute * MINUTE, map=MAPS[room], party=party, badges=255)


def gen2(minute, plan):
    """A Gen II reading. Map 9 is a League room."""
    where, experience = plan[min(minute, len(plan) - 1)]
    vaporeon = SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4), species=134, dex=134, level=60, experience=experience,
                               egg=False, friendship=0, nick='VAPOREON', name='VAPOREON', hp=0 if where == 'lost' else 100,
                               status=0)
    return SimpleNamespace(valid=True, started=True, map=1 if where == 'out' else 9, map_name='Route 1', x=5, y=5,
                           owned=frozenset({134}), badges=0x00FF, hall_of_fame_count=3, event_flags=b'\x01',
                           party=(vaporeon,), stored=(), in_battle=0, enemy_species=130, enemy_level=50,
                           all_fainted=where == 'lost')


def gen2_policy(**fields):
    return SimpleNamespace(in_league=lambda snapshot: snapshot.map == 9, goal=None, collection={}, demand={},
                           constant=lambda snapshot: 'LANCES_ROOM' if snapshot.map == 9 else 'ROUTE_1', **fields)


def live_red(plan, tmp_path, monkeypatch):
    stall = StallWatch(game_minutes=QUIET, real_minutes=0)
    emu = SimpleNamespace(stall=stall, loop_guard=None, store=None, policy=SimpleNamespace(goal=None),
                          supervisor=Supervisor(), play_clock=SimpleNamespace(frames=0),
                          mem=SimpleNamespace(seen_maps=set(), championships=0))
    stall.progress(0, 0.0)
    before = None
    for minute in range(len(plan)):
        emu.play_clock.frames = minute * MINUTE
        reading = gen1(minute, plan)
        # As Emulator._observe_snapshot does.
        Emulator._watch_boss(emu, before, reading)
        Emulator._note_progress(emu, reading)
        before = reading
        if stall.stalled(minute * MINUTE):
            return minute, stall.quiet_reason(minute * MINUTE, stall.game_frames)
    return None


def live_gold(plan, tmp_path, monkeypatch):
    stall = StallWatch(game_minutes=QUIET, real_minutes=0)
    emu = SimpleNamespace(stall=stall, loop_guard=None, store=None, policy=gen2_policy(), data=SimpleNamespace(map_ids={}),
                          history={'maps': set(), 'league': 0}, play_clock=SimpleNamespace(frames=0),
                          supervisor=Supervisor(), previous=None)
    stall.progress(0, 0.0)
    before = None
    for minute in range(len(plan)):
        emu.play_clock.frames = minute * MINUTE
        reading = gen2(minute, plan)
        Gen2Emulator._watch_boss(emu, before, reading, 0.0)
        Gen2Emulator._note_progress(emu, reading, 0.0)
        before = reading
        if stall.stalled(minute * MINUTE):
            return minute, stall.quiet_reason(minute * MINUTE, stall.game_frames)
    return None


def gold_run(plan):
    """A Gen II replay run that reads ``plan`` one game minute at a time."""
    data = SimpleNamespace(species={134: {'name': 'Vaporeon'}}, events={}, maps=None, map_ids={})
    policy = gen2_policy(monitor_tables={'stood_down': {}}, ladder_rung=None, recoveries=0,
                         details=lambda: {'reason': 'test'})
    made = SimpleNamespace(generation=2, frame=0, data=data, policy=policy, waiting=lambda snapshot: False,
                           history={'maps': [1, 9], 'owned': [134], 'badges': 0x00FF, 'league': 3},
                           invariants=Invariants(2), stop=lambda: None)
    made.read = lambda: gen2(made.frame // MINUTE, plan)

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


def scenario_replay(plan, tmp_path, monkeypatch):
    run = gold_run(plan)
    monkeypatch.setattr(scenarios, 'open_run', lambda scenario, rom=None: (run, Gen2Watch(run)))
    checkpoint = tmp_path / 'start.state'
    checkpoint.with_suffix('.json').write_text(json.dumps({'generation': 2, 'rom_sha1': hashlib.sha1(b'c').hexdigest()}),
                                               encoding='utf-8')
    result = scenarios.play(Scenario(folder=tmp_path, name='league', checkpoint=checkpoint,
                                     budget_game_minutes=len(plan), max_quiet_game_minutes=QUIET))
    return None if result['passed'] else (result['game_minutes'], result['failure'])


class RedRun:
    """A Gen I headless run that reads ``plan`` one game minute at a time."""
    generation = 1

    def __init__(self, plan):
        self.plan, self.frame, self.events, self.memory = plan, 0, [], RunMemory()
        self.policy = SimpleNamespace(details=lambda: {'reason': 'League'}, goal=SimpleNamespace(key='league', title='League'),
                                      recoveries=0, mode='walk', collection=SimpleNamespace(version='red'))
        image = SimpleNamespace(save=lambda out, format: out.write(b'png'))
        self.pb = SimpleNamespace(tick=lambda frames, render: None, memory=bytearray(0x10000),
                                  screen=SimpleNamespace(image=image))

    def read(self):
        return gen1(self.frame // MINUTE, self.plan)

    def step(self, snapshot):
        self.frame += MINUTE

    def save(self, path, compress=False):
        path.write_bytes(b'state')
        path.with_suffix('.json').write_text(json.dumps({'frame': self.frame}), encoding='utf-8')
        return path

    def reload(self, path, why):
        pass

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


def find_stalls(plan, tmp_path, monkeypatch):
    from pokesim import ram, screen
    from pokesim.replay import find_stalls as module
    from pokesim.runtime import headless

    def keep(run, folder, report, before=None, png=None):
        folder.mkdir(parents=True)
        return folder
    monkeypatch.setattr(headless, 'HeadlessRun', lambda *args, **kwargs: RedRun(plan))
    monkeypatch.setattr(module, 'keep_run', keep)
    monkeypatch.setattr(ram, 'read_snapshot', lambda memory, frame: gen1(frame // MINUTE, plan))
    monkeypatch.setattr(screen, 'Screen', lambda memory: SimpleNamespace(text=''))
    out = tmp_path / 'out'
    module.main(['--rom', 'red.gb', '--output', str(out), '--hours', str(len(plan) / 60), '--stall-minutes', str(QUIET),
                 '--give-up-minutes', '0'])
    stalls = json.loads((out / 'summary.json').read_text(encoding='utf-8'))['stalls']
    return (stalls[0]['noticed_frame'] // MINUTE, stalls[0]['stall_reason']) if stalls else None


CALLERS = {'live red': live_red, 'live gold': live_gold, 'gate': gate, 'scenario': scenario_replay,
           'stage ladder': stage_ladder, 'find_stalls': find_stalls}


@pytest.mark.parametrize('case', CASES)
@pytest.mark.parametrize('caller', CALLERS)
def test_a_boss_loss_starts_the_quiet_window_again_once_on_every_caller(caller, case, tmp_path, monkeypatch):
    plan, trips = CASES[case]
    assert CALLERS[caller](plan, tmp_path, monkeypatch) == trips


def test_the_loss_loop_counts_only_losses_inside_its_window():
    assert LOSS_LIMIT == 6 and LOSS_GAME_MINUTES == 120
    # Six losses 25 game minutes apart span 125 game minutes, so none of them is a loop. Each restart
    # needs credit since the loss before it, so the quiet window still trips if nothing is achieved.
    stall, supervisor = StallWatch(game_minutes=QUIET), Supervisor()
    stall.progress(0, 0.0)
    for loss in range(LOSS_LIMIT):
        frame = (loss + 1) * 25 * MINUTE
        stall.progress(frame - MINUTE, 0.0)
        supervisor.watch_boss('league', False, stall, frame=frame - MINUTE, now=0.0)
        supervisor.watch_boss('league', True, stall, frame=frame, now=0.0)
        assert stall.quiet_reason(frame, stall.game_frames) is None
    assert supervisor.loss_loop.reason is None
