"""Step 2 of docs/design/progress-and-recovery.md: the progress ledger in shadow (pokesim/runtime/ledger.py).

It changes nothing. Each rung it would climb writes one ``ledger`` row to stall_truth.
"""
from contextlib import closing
from types import SimpleNamespace

import pytest

from pokesim import invariants, progress_events, stall_truth
from pokesim.emulator import Emulator as Gen1
from pokesim.gen2.emulator import Emulator as Gen2
from pokesim.invariants import QUIET_LIMIT, RUNG_INTERVAL, STAND_DOWN, Invariants
from pokesim.runtime.ledger import INTERVAL, KEY, LAST_RUNG, LIMIT
from pokesim.runtime.supervision import HOLD, NO_PROGRESS, RELOAD, Supervisor
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE
from pokesim.store import Store
from test_supervision import Kv, never


@pytest.fixture
def clock():
    return SimpleNamespace(frames=0)


@pytest.fixture
def store(tmp_path, clock):
    with closing(Store(tmp_path)) as store:
        store.clock = lambda: clock.frames
        yield store


def mon(level=50, egg=False, experience=0, trainer_id=100, dvs=(1, 2, 3, 4), species=14, friendship=0):
    return SimpleNamespace(species=species, trainer_id=trainer_id, dvs=dvs, level=level, egg=egg,
                           experience=experience, friendship=friendship)


def read(*party, badges=1, flags=b'\x01', owned=(14,), map=1, x=5, y=5, in_battle=0):
    return SimpleNamespace(badges=badges, event_flags=flags, owned=set(owned), map=map, x=x, y=y,
                           in_battle=in_battle, party=party or (mon(),))


def rows(store):
    with store.reading() as db:
        return stall_truth.rows(db, 'ledger')


def play(supervisor, clock, minute, snapshot=None, areas=1, wins=0, held=None):
    """One decision at ``minute`` game minutes, read as both workers read it. Returns the stretch's start
    in game minutes."""
    clock.frames = int(minute * MINUTE)
    supervisor.progressed(snapshot or read(), areas, wins, held=held)
    return supervisor.ledger.since // MINUTE


def test_the_quiet_counter_uses_the_ledgers_limit_interval_and_last_rung():
    assert (QUIET_LIMIT, RUNG_INTERVAL, invariants.LAST_RUNG) == (LIMIT, INTERVAL, LAST_RUNG)
    assert (LIMIT, INTERVAL, LAST_RUNG) == (120 * MINUTE, 84 * MINUTE, 5)


@pytest.mark.parametrize('kind', ['none', 'kv', 'store'])
def test_without_a_store_or_a_playclock_the_ledger_keeps_nothing(kind, tmp_path):
    kept = {'none': None, 'kv': Kv(), 'store': Store(tmp_path)}[kind]
    supervisor = Supervisor(kept)
    assert not supervisor.ledger.live
    supervisor.progressed(read(), 1, 0)
    supervisor.climb('stuck', never)
    supervisor.ledger.hidden('idle')
    supervisor.ledger.acted(10 * LIMIT, RELOAD)
    supervisor.ledger.durable('collected')
    assert supervisor.ledger.since is None and supervisor.ledger.rung == 0
    if isinstance(kept, Kv):
        assert KEY not in kept.saved
    if isinstance(kept, Store):
        assert kept.get(KEY) is None
        kept.close()


def test_a_kept_state_the_ledger_cannot_read_starts_a_new_stretch(store, clock):
    store.set(KEY, {'since': 0, 'rung': 'two', 'last': 7, 'levels': {'a': 'b'}})
    supervisor = Supervisor(store)
    clock.frames = 3 * MINUTE
    assert play(supervisor, clock, 3) == 3 and supervisor.ledger.began == 'start'


def test_only_durable_progress_ends_a_stretch_and_a_replayed_level_moves_nothing(store, clock):
    supervisor = Supervisor(store)
    assert play(supervisor, clock, 0) == 0                                        # the first read only sets each best
    assert play(supervisor, clock, 10, read(mon(experience=900), x=9)) == 0      # experience and position are activity
    assert play(supervisor, clock, 20, read(mon(level=51))) == 20                # a Pokémon past its own best level
    assert play(supervisor, clock, 30, read(mon(level=50))) == 20                # a reload to the save before it
    assert play(supervisor, clock, 40, read(mon(level=51))) == 20                # and the same level-up again
    assert play(supervisor, clock, 45, read(mon(level=51, species=15))) == 20    # an evolution keeps its best
    assert play(supervisor, clock, 48, read(mon(level=51), mon(level=70, trainer_id=7))) == 20  # a new Pokémon only sets
    news = ({'badges': 3}, {'flags': b'\x03'}, {'owned': (14, 15)})
    for step, new in enumerate(news, 5):
        assert play(supervisor, clock, step * 10, read(mon(level=51), **new)) == step * 10
        assert play(supervisor, clock, step * 10 + 5, read(mon(level=51))) == step * 10
    assert play(supervisor, clock, 80, read(mon(level=51)), areas=2) == 80
    assert play(supervisor, clock, 90, read(mon(level=51)), areas=2, wins=1) == 90
    assert play(supervisor, clock, 95, read(mon(level=51)), areas=2, wins=1, held=40) == 90
    assert play(supervisor, clock, 97, read(mon(level=51)), areas=2, wins=1, held=39) == 90
    assert play(supervisor, clock, 99, read(mon(level=51)), areas=2, wins=1, held=41) == 99
    assert supervisor.ledger.began == 'held'


def test_a_hatch_ends_a_stretch_once(store, clock):
    supervisor = Supervisor(store)
    egg = dict(trainer_id=8, dvs=(9, 9, 9, 9))
    assert play(supervisor, clock, 0, read(mon(), mon(egg=True, friendship=20, **egg))) == 0
    assert play(supervisor, clock, 10, read(mon(), mon(egg=True, friendship=5, **egg))) == 0
    assert play(supervisor, clock, 20, read(mon(), mon(level=5, **egg))) == 20
    assert supervisor.ledger.began == 'hatch'
    assert play(supervisor, clock, 30, read(mon(), mon(egg=True, friendship=5, **egg))) == 20
    assert play(supervisor, clock, 40, read(mon(), mon(level=5, **egg))) == 20


def test_a_quiet_stretch_climbs_its_first_rung_at_the_limit_and_each_later_one_interval_after_the_last(store, clock):
    supervisor = Supervisor(store)
    for minute in range(0, (LIMIT + 6 * INTERVAL) // MINUTE):
        play(supervisor, clock, minute)
    climbed = [(row['rung'], row['frame'], row['trigger'], row['guard']) for row in rows(store)]
    assert climbed == [(rung, LIMIT + (rung - 1) * INTERVAL, 'quiet', '') for rung in range(1, LAST_RUNG + 1)]
    assert supervisor.ledger.rung == LAST_RUNG
    first = rows(store)[0]
    assert (first['source'], first['since'], first['began'], first['limit'], first['quiet_game_minutes']) == (
        'ledger', 0, 'start', LIMIT, 120.0)


def test_a_guard_trip_climbs_the_next_rung_at_once_and_a_loop_climbs_to_the_last(store, clock):
    supervisor = Supervisor(store)
    play(supervisor, clock, 0)
    clock.frames = 10 * MINUTE
    assert supervisor.climb('stuck', never).kind == RELOAD
    assert supervisor.ledger.rung == 1 and supervisor.ledger.due == 10 * MINUTE + INTERVAL
    # Gen II's no-progress guard watches activity, so its trip is no trigger.
    clock.frames = 11 * MINUTE
    supervisor.climb(NO_PROGRESS, never)
    assert supervisor.ledger.rung == 1
    clock.frames = 12 * MINUTE
    assert supervisor.climb('stuck', never, looping=lambda: 'the same goal again').kind == HOLD
    assert supervisor.ledger.rung == LAST_RUNG
    clock.frames = 13 * MINUTE
    supervisor.climb('battle never ended', never)
    for minute in range(14, 1000, 10):
        play(supervisor, clock, minute)
    climbed = [(row['rung'], row['frame'], row['trigger'], row['guard'], row['loop']) for row in rows(store)]
    assert climbed == [(1, 10 * MINUTE, 'stuck', RELOAD, False), (LAST_RUNG, 12 * MINUTE, 'stuck', HOLD, True)]
    # Durable progress starts a new stretch at the bottom.
    play(supervisor, clock, 1000, read(badges=3))
    assert supervisor.ledger.rung == 0 and supervisor.ledger.since == 1000 * MINUTE


def test_a_stretch_with_activity_since_its_last_climb_is_circling_and_one_without_is_frozen(store, clock):
    supervisor = Supervisor(store)
    for minute in range(0, LIMIT // MINUTE + 1):
        play(supervisor, clock, minute, read(mon(experience=minute)))
    for minute in range(LIMIT // MINUTE + 1, (LIMIT + INTERVAL) // MINUTE + 1):
        play(supervisor, clock, minute, read(mon(experience=LIMIT // MINUTE)))
    assert [(row['rung'], row['tier']) for row in rows(store)] == [(1, 'circling'), (2, 'frozen')]


def test_a_reload_and_a_worker_restart_keep_the_stretch_and_its_rung_and_a_new_game_does_not(store, clock):
    supervisor = Supervisor(store)
    for minute in range(0, LIMIT // MINUTE + 2):
        play(supervisor, clock, minute, read(mon(level=60)))
    assert supervisor.ledger.rung == 1
    restarted = Supervisor(store)
    assert (restarted.ledger.since, restarted.ledger.rung, restarted.ledger.due) == (0, 1, LIMIT + INTERVAL)
    # The best level is kept, so the replay of a level the run already reached ends nothing.
    assert play(restarted, clock, LIMIT // MINUTE + 5, read(mon(level=60))) == 0
    store.restart(1, {})
    fresh = Supervisor(store)
    play(fresh, clock, 400, read(mon(level=5)))
    assert (fresh.ledger.since, fresh.ledger.rung, fresh.ledger.began) == (400 * MINUTE, 0, 'start')


def test_each_row_says_what_todays_guards_did_in_the_stretch(store, clock):
    supervisor = Supervisor(store)
    counters = Invariants(2, acted=supervisor.ledger.acted)
    play(supervisor, clock, 0)
    stall_truth.write(store, 'help', request='stall', reason='before the stretch', action='')
    play(supervisor, clock, 5, read(badges=3))
    clock.frames = 20 * MINUTE
    counters.quiet.climbed(clock.frames, STAND_DOWN)
    counters.quiet.climbed(clock.frames, invariants.RELOAD_IN_PLACE)
    stall_truth.write(store, 'bundle', folder='f', reason='quiet', stall='quiet', goal='g', quiet_game_minutes=15, map='')
    stall_truth.write(store, 'help', request='stall', reason='', action='')
    stall_truth.write(store, 'help', request='quiet_unclimbed', reason='', action='')
    clock.frames = 30 * MINUTE
    supervisor.climb('stuck', never)
    row, = rows(store)
    assert row['acted'] == {STAND_DOWN: 1, invariants.RELOAD_IN_PLACE: 1}
    assert row['guards'] == {'bundle': {'quiet': 1}, 'help': {'stall': 1, 'quiet_unclimbed': 1}}
    assert (row['since'], row['began'], row['quiet_game_minutes']) == (5 * MINUTE, 'badges', 25.0)


def test_a_lost_boss_attempt_gives_back_the_stretch_its_progress_ended_and_a_won_one_keeps_the_end(store, clock):
    supervisor = Supervisor(store)
    ledger = supervisor.ledger
    play(supervisor, clock, 0)
    ledger.acted(5 * MINUTE, STAND_DOWN)
    supervisor.watch_boss('league', False)
    assert play(supervisor, clock, 12, read(mon(level=51))) == 12      # a level in the attempt ends the stretch for now
    ledger.acted(14 * MINUTE, invariants.RELOAD_IN_PLACE)
    clock.frames = 15 * MINUTE
    supervisor.watch_boss('league', True)                               # then the party blacks out
    assert (ledger.since, ledger.began, ledger.rung, ledger.due) == (0, 'start', 0, LIMIT)
    assert ledger.actions == {STAND_DOWN: 1, invariants.RELOAD_IN_PLACE: 1}
    assert Supervisor(store).ledger.since == 0
    for minute in range(16, LIMIT // MINUTE + 1):
        play(supervisor, clock, minute, read(mon(level=51)))
    assert [(row['rung'], row['since']) for row in rows(store)] == [(1, 0)]
    # A rung the attempt's own stretch climbed stays climbed, on top of the stretch that comes back.
    supervisor.watch_boss('league', False)
    assert play(supervisor, clock, 130, read(mon(level=52))) == 130
    clock.frames = 131 * MINUTE
    supervisor.climb('stuck', never)
    supervisor.watch_boss('league', True)
    assert (ledger.since, ledger.rung, ledger.due) == (0, 2, 131 * MINUTE + INTERVAL)
    # A won attempt keeps the end.
    supervisor.watch_boss('league', False)
    assert play(supervisor, clock, 140, read(mon(level=53))) == 140
    supervisor.watch_boss(False, False)
    assert play(supervisor, clock, 141, read(mon(level=53))) == 140
    assert (ledger.attempting, ledger.ended) == (False, None)


def test_gen2_idle_and_waiting_resets_are_recorded_as_episodes_not_obeyed(store, clock):
    supervisor = Supervisor(store)
    for minute in range(0, LIMIT // MINUTE + 1):
        clock.frames = minute * MINUTE
        if 10 <= minute <= 40 or 60 <= minute <= 70:
            supervisor.ledger.hidden('idle')
        if minute == 80:
            supervisor.ledger.hidden('waiting')
        play(supervisor, clock, minute)
    row, = rows(store)
    assert (row['rung'], row['frame']) == (1, LIMIT)
    assert row['hidden'] == {'idle': {'episodes': 2, 'first': 10 * MINUTE, 'last': 70 * MINUTE, 'game_minutes': 40.0},
                             'waiting': {'episodes': 1, 'first': 80 * MINUTE, 'last': 80 * MINUTE, 'game_minutes': 0.0}}


def test_net_rows_the_snapshot_cannot_see_end_a_stretch_once_and_older_rows_are_read_no_more(store, clock):
    copy = progress_events.identity(100, b'\x44\x44', 25)
    progress_events.write(store, 'improve', goal='hunt', species=25, identity=copy)
    supervisor = Supervisor(store)
    assert play(supervisor, clock, 0) == 0
    assert play(supervisor, clock, 3) == 0                                        # the row from before it began
    clock.frames = 4 * MINUTE
    better = progress_events.identity(100, b'\x55\x55', 25)
    progress_events.write(store, 'improve', goal='hunt', species=25, identity=better)
    assert play(supervisor, clock, 5) == 4                                        # a better copy kept, at its own frame
    assert supervisor.ledger.began == 'improve'
    clock.frames = 10 * MINUTE
    progress_events.write(store, 'improve', goal='hunt', species=25, identity=better)
    progress_events.write(store, 'improve', goal='train', species=14, identity='100:0102:14', score=60)
    progress_events.write(store, 'event', goal='story', identity='flag')
    assert play(supervisor, clock, 12) == 4                                       # the same copy again, a level, a flag
    clock.frames = 20 * MINUTE
    progress_events.write(store, 'checkpoint', goal='marathon', tier='RACE', score=1)
    assert play(supervisor, clock, 22) == 20


def test_a_better_copy_kept_in_gold_ends_the_ledgers_stretch(store, monkeypatch):
    from test_gen2_quiet_collection import COMMON, PIKACHU, RARE, TEAM, emulator, gen2_look, rarity
    from test_gen2_quiet_collection import mon as gen2_mon
    monkeypatch.setattr('pokesim.gen2.postgame.tail', lambda data, caught: rarity(caught))
    emu, _ = emulator({})
    store.clock = lambda: emu.play_clock.frames
    emu.supervisor = Supervisor(store)
    held = [gen2_mon(PIKACHU, COMMON)]
    looks = [gen2_look([TEAM], held), gen2_look([TEAM], held),
             gen2_look([TEAM], [*held, gen2_mon(PIKACHU, RARE, trainer=2)])]
    for step, snapshot in enumerate(looks):
        emu.play_clock.frames = 1000 + step * MINUTE
        Gen2._note_progress(emu, snapshot, float(step))
        emu.previous = snapshot
    assert (emu.supervisor.ledger.since, emu.supervisor.ledger.began) == (1000 + 2 * MINUTE, 'collected')


def test_a_held_rise_in_red_ends_the_ledgers_stretch_only_past_the_most_held(store, clock):
    game = SimpleNamespace(supervisor=Supervisor(store), mem=SimpleNamespace(seen_maps={1}, championships=0),
                           play_clock=clock, stall=None)
    for minute, boxed in enumerate((3, 3, 2, 3, 4)):
        clock.frames = minute * MINUTE
        snapshot = SimpleNamespace(**vars(read()), valid=True, box_counts=(boxed,))
        Gen1._note_progress(game, snapshot)
    # A release and a catch back to the count held before end nothing, and a new most does.
    assert (game.supervisor.ledger.since, game.supervisor.ledger.began) == (4 * MINUTE, 'held')


def test_a_gen2_progress_key_change_is_activity(store, clock):
    supervisor = Supervisor(store)
    gen2_read = dict(items=(), step_count=0, breeding_compatible=False)
    emu = SimpleNamespace(supervisor=supervisor, frame=0, explored=set(), history={'maps': [1]}, progress_key=None)
    play(supervisor, clock, 0)
    clock.frames = 7 * MINUTE
    Gen2._watch_progress(emu, SimpleNamespace(**vars(read()), **gen2_read))
    assert supervisor.ledger.activity == 7 * MINUTE
    clock.frames = 9 * MINUTE
    Gen2._watch_progress(emu, SimpleNamespace(**vars(read()), **gen2_read))
    assert supervisor.ledger.activity == 7 * MINUTE


def test_gen2_idle_and_waiting_guards_reach_the_ledger(store, clock):
    supervisor = Supervisor(store)
    play(supervisor, clock, 0)
    game = SimpleNamespace(paused=False, manual_mode=False, preparation=None, store=SimpleNamespace(get=lambda key: None),
                           snapshot=read(), frame=10 ** 6, last_reload_frame=0, supervisor=supervisor,
                           stall=SimpleNamespace(frame=1), policy=SimpleNamespace(idle=lambda snapshot: True))
    clock.frames = 9 * MINUTE
    Gen2._check_guards(game)
    game.policy = SimpleNamespace(idle=lambda snapshot: False, waiting=lambda snapshot: True, take_failure=lambda: None)
    game.invalid_frame = game.battle_frame = None
    game.failure_streak, game._check_stall = 0, lambda: None
    clock.frames = 12 * MINUTE
    Gen2._check_guards(game)
    assert {kind: kept[0] for kind, kept in supervisor.ledger.hiding.items()} == {'idle': 1, 'waiting': 1}


def test_a_stand_down_and_a_back_out_reach_the_ledger_through_the_quiet_counter():
    noted = []
    counters = Invariants(2, acted=lambda frame, kind: noted.append((frame, kind)))
    counters.quiet.climbed(MINUTE, STAND_DOWN)
    counters.quiet.climbed(2 * MINUTE, invariants.BACK_OUT)
    assert noted == [(MINUTE, STAND_DOWN), (2 * MINUTE, invariants.BACK_OUT)]
