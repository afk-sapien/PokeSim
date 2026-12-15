"""A run that plays on without achieving anything is reported once, then at a slow repeat."""
from types import SimpleNamespace

from pokesim.emulator import Emulator
from pokesim.runtime.supervision import STALL_RELOADS, Supervisor
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE, PROGRESS_EVENTS, StallWatch


def test_alert_needs_both_game_time_and_real_time():
    watch = StallWatch(game_minutes=120, real_minutes=15, repeat_hours=6)
    assert watch.check(0, 1000) is None
    assert watch.check(120 * MINUTE, 1000 + 60) is None          # Max pace: game time alone is not enough
    assert watch.check(10 * MINUTE, 1000 + 3600) is None         # slow pace: real time alone is not enough
    assert watch.check(125 * MINUTE, 1000 + 16 * 60) == (125, 16)


def test_alert_repeats_slowly_and_progress_starts_a_new_episode():
    watch = StallWatch(game_minutes=120, real_minutes=15, repeat_hours=6)
    watch.progress(0, 0)
    assert watch.check(200 * MINUTE, 3600)
    assert watch.check(400 * MINUTE, 2 * 3600) is None and watch.stalled(400 * MINUTE)
    assert watch.check(900 * MINUTE, 7 * 3600 + 1)
    watch.progress(900 * MINUTE, 8 * 3600)
    assert not watch.stalled(901 * MINUTE)
    assert watch.check(1100 * MINUTE, 9 * 3600)


def test_status_questions_change_nothing_and_count_only_game_time():
    watch = StallWatch(game_minutes=120, real_minutes=15, repeat_hours=6)
    watch.progress(1000 * MINUTE, 0)
    before = (watch.frame, watch.since, watch.alerted)
    # Hours of real time on a paused game are not a stall. Only game frames count.
    assert not watch.stalled(1000 * MINUTE + 10) and watch.game_minutes(1000 * MINUTE + 10) == 0
    assert watch.stalled(1125 * MINUTE) and watch.game_minutes(1125 * MINUTE) == 125
    # The play clock never goes back, so an earlier frame is only no quiet time, and asking moves no clock.
    assert not watch.stalled(500 * MINUTE) and watch.game_minutes(500 * MINUTE) == 0
    assert not watch.stalled(None) and watch.game_minutes(None) == 0
    assert (watch.frame, watch.since, watch.alerted) == before


def test_zero_game_minutes_disables_and_a_reload_does_not_restart_the_clock():
    assert StallWatch(game_minutes=0).check(10 ** 9, 10 ** 9) is None
    watch = StallWatch(game_minutes=120, real_minutes=0)
    watch.progress(500 * MINUTE, 0)
    assert watch.check(600 * MINUTE, 50000) is None
    # A reload rewinds the game but not the play clock, so the quiet stretch goes on through it.
    assert watch.check(621 * MINUTE, 50060) == (121, 834)


def test_managed_trades_do_not_count_as_progress():
    assert 'trade' not in PROGRESS_EVENTS and 'stall' not in PROGRESS_EVENTS and 'badge' in PROGRESS_EVENTS


def test_emulator_reports_a_stall_as_a_notable_event_with_the_objective():
    seen = []
    game = SimpleNamespace(
        stall=StallWatch(game_minutes=120, real_minutes=0), play_clock=SimpleNamespace(frames=130 * MINUTE),
        snapshot=SimpleNamespace(valid=True, started=True, map_name='Safari Zone Gate'),
        policy=SimpleNamespace(details=lambda: {'objective': {'title': 'Find the secret house'}, 'recoveries': 9}),
        STALL_NOTE=Emulator.STALL_NOTE, _event=lambda event, snapshot: seen.append(event))
    reloads = []
    game._reload_in_place = lambda: reloads.append(game.play_clock.frames)
    game.stall.progress(0, 0)
    Emulator._check_stall(game, 600)
    Emulator._check_stall(game, 660)
    assert len(seen) == 1 and seen[0].type == 'stall' and seen[0].notable and seen[0].priority == 4 and len(reloads) == 1
    assert 'Find the secret house' in seen[0].body and 'Safari Zone Gate' in seen[0].body and '9 recoveries' in seen[0].body


def test_a_pass_whose_hold_tried_once_more_leaves_the_in_place_reload_for_the_next_pass(monkeypatch):
    # One actor per pass: the hold's one more try and the in-place reload never run in the same guard pass.
    from pokesim.runtime import capture
    kept, reloads = [], []
    monkeypatch.setattr(capture, 'keep', lambda host, kind, why='', now=None: kept.append(kind))
    game = SimpleNamespace(
        stall=StallWatch(game_minutes=120, real_minutes=0), play_clock=SimpleNamespace(frames=130 * MINUTE),
        snapshot=SimpleNamespace(valid=True, started=True, map_name='Route 22'), supervisor=Supervisor(),
        policy=SimpleNamespace(details=lambda: {}), STALL_NOTE='', _event=lambda event, snapshot: None,
        _reload_in_place=lambda: reloads.append(1))
    game.stall.progress(0, 0)
    game.supervisor.retried = True
    Emulator._check_stall(game, 600)
    assert (kept, reloads, game.supervisor.retried) == ([], [], False)
    Emulator._check_stall(game, 660)
    assert (kept, reloads) == (['quiet'], [1])


def test_catching_a_species_the_pokedex_already_has_is_still_progress():
    from pokesim.stalls import held
    hunting = SimpleNamespace(party=(1, 2, 3), box_counts=(20, 4), boxed_pokemon=())
    caught = SimpleNamespace(party=(1, 2, 3), box_counts=(20, 5), boxed_pokemon=())
    assert held(caught) == held(hunting) + 1
    assert held(SimpleNamespace(party=(1,), box_counts=(), boxed_pokemon=((1, 5), (2, 6)))) == 3


def test_holding_more_pokemon_than_at_the_last_reading_is_a_rise():
    from test_events import snap
    from pokesim.runtime.achievement import Achievements
    from pokesim.stalls import GEN1_HELD_RISE
    achievements, reading = Achievements(), snap()
    assert GEN1_HELD_RISE and achievements.observe(reading, 1, 0, 27) == []
    assert achievements.observe(reading, 1, 0, 28) == ['held', 'rise']
    # A release and a catch back are a rise but no more than ever held, and no change is neither.
    assert achievements.observe(reading, 1, 0, 27) == [] and achievements.observe(reading, 1, 0, 28) == ['rise']
    assert achievements.observe(reading, 1, 0, 28) == []


def test_holding_more_pokemon_is_a_rise_only_between_two_valid_readings():
    """A Gen I party fails validation while a PC transfer writes it. A rise compares two valid readings at most
    120 frames apart, as the worker's previous snapshot did, so a longer invalid stretch starts the count again."""
    from pokesim.runtime.achievement import Achievements

    def reading(frame, valid=True, started=True):
        return SimpleNamespace(party=(), valid=valid, started=started, frame=frame)
    achievements = Achievements()
    assert achievements.observe(reading(0), 1, 0, 3) == [] and achievements.observe(reading(30), 1, 0, 2) == []
    # An invalid reading counts nothing, nor does one before the game starts, and a short stretch keeps the count.
    assert achievements.observe(reading(60, valid=False), 1, 0, 3) == []
    assert achievements.observe(reading(90, started=False), 1, 0, 3) == []
    assert achievements.observe(reading(120), 1, 0, 3) == ['rise']
    # Two held, then 150 frames of invalid readings: three held again is no rise.
    assert achievements.observe(reading(150), 1, 0, 2) == []
    for frame in range(180, 301, 30):
        assert achievements.observe(reading(frame, valid=False), 1, 0, 3) == []
    assert achievements.observe(reading(330), 1, 0, 3) == []
    assert achievements.observe(reading(360), 1, 0, 4) == ['held', 'rise']


def test_red_blue_and_yellow_restart_the_stall_on_a_new_best_or_more_pokemon_held_and_never_on_a_replay():
    from dataclasses import replace
    from test_events import snap
    from test_strategy import mon
    stall = StallWatch()
    stall.progress(0, 0)
    game = SimpleNamespace(stall=stall, supervisor=Supervisor(), play_clock=SimpleNamespace(frames=0),
                           mem=SimpleNamespace(seen_maps={1, 2}, championships=0))

    def note(snapshot, frame):
        game.play_clock.frames = frame
        Emulator._note_progress(game, snapshot)
        return stall.frame

    first = snap(party=(mon(experience=1000), mon(experience=500, species=0x99, dvs=(1, 2, 3, 4))))
    # The first reading only sets the bests.
    assert note(first, 10) == 0
    assert note(first, 20) == 0
    trained = replace(first, party=(mon(experience=1040), first.party[1]))
    game.supervisor.reloads = 1
    assert note(trained, 30) == 30 and game.supervisor.reloads == 0
    # A reload back to before the training replays experience that already counted.
    game.supervisor.reloads = 1
    assert note(first, 40) == 30 and note(trained, 50) == 30 and game.supervisor.reloads == 1
    # A catch of a species the Pokédex already has is not a new best, but it is more Pokémon held.
    boxed = replace(trained, box_counts=(1,))
    assert note(boxed, 60) == 60 and game.supervisor.reloads == 1
    # A new area is a new best, which also starts the ladder again.
    game.mem.seen_maps.add(3)
    assert note(boxed, 70) == 70 and game.supervisor.reloads == 0


def test_a_load_that_gives_back_a_released_pokemon_is_no_rise():
    """A Red, Blue or Yellow load restores the party and boxes the save holds. The rise in Pokémon held counts
    from the first reading after it, as main's previous snapshot did, so a load from before a release is no
    progress. Live, the gate's watch and the stage ladder each restarted their stall clock on it."""
    from dataclasses import replace
    from pokesim.events import RunMemory
    from pokesim.scenarios import Gen1Watch
    from test_events import snap
    three = snap(box_counts=(2,))
    two = replace(three, box_counts=(1,))
    stall = StallWatch()
    stall.progress(0, 0)
    game = SimpleNamespace(stall=stall, supervisor=Supervisor(), play_clock=SimpleNamespace(frames=0), frame=0,
                           mem=SimpleNamespace(seen_maps={1}, championships=0),
                           policy=SimpleNamespace(on_restore=lambda: None))

    def note(snapshot, frame):
        game.play_clock.frames = frame
        Emulator._note_progress(game, snapshot)
        return stall.frame

    assert note(three, 10) == 0 and note(two, 20) == 0
    Emulator._reset_transient(game, clear_observation=True)
    assert note(three, 30) == 0
    # A catch after it is still a rise.
    assert note(replace(three, box_counts=(3,)), 40) == 40
    watch = Gen1Watch(SimpleNamespace(memory=RunMemory(), policy=SimpleNamespace(collection={}), events=[]))
    assert not watch.observe(three)[1] and not watch.observe(two)[1]
    watch.reset()
    assert not watch.observe(three)[1]


def test_a_stalled_red_blue_or_yellow_run_asks_for_help():
    game = SimpleNamespace(stall=StallWatch(game_minutes=120, real_minutes=0), supervisor=Supervisor(),
                           play_clock=SimpleNamespace(frames=130 * MINUTE), paused=False, manual_mode=False)
    game.stall.progress(0, 0)
    request = Emulator.help_request(game, {'action': 'exploring'})
    assert request == {'reason': 'The policy has stopped making game progress', 'action': 'exploring'}
    game.paused = True
    assert Emulator.help_request(game, {}) is None
    game.paused, game.manual_mode = False, True
    assert Emulator.help_request(game, {}) is None
    game.manual_mode = False
    game.stall.progress(125 * MINUTE, 0)
    assert Emulator.help_request(game, {}) is None
    # The third reload in a row without progress asks too, as in Gold, Silver and Crystal.
    game.supervisor.reloads = STALL_RELOADS
    assert Emulator.help_request(game, {})['reason'] == 'The policy has stopped making game progress'


def quiet_game(policy, **fields):
    """A worker whose stall clock and quiet stretch started at frame 0, with the frames each sign of life
    ended the quiet stretch at in ``quiet``."""
    quiet = []
    game = SimpleNamespace(stall=StallWatch(game_minutes=120, real_minutes=0), supervisor=Supervisor(),
                           play_clock=SimpleNamespace(frames=0), paused=False, manual_mode=False, policy=policy,
                           invariants=SimpleNamespace(quiet=SimpleNamespace(progress=quiet.append),
                                                      help=lambda frames: None), quiet=quiet, **fields)
    game.stall.progress(0, 0)
    return game


def test_a_gold_silver_or_crystal_filler_that_ends_its_runs_raises_no_help_request(monkeypatch):
    """Three Battle Tower challenges played to their end at the level cap, with nothing new caught or
    learned, are signs of life. A challenge that never ends still asks for help at 120 game minutes."""
    from pokesim.gen2.emulator import Emulator as Gen2
    from pokesim.stalls import ended
    from test_gen2_quiet_collection import TEAM, gen2_look
    monkeypatch.setattr('pokesim.gen2.postgame.tail', lambda data, mon: 1.0)
    snapshot = gen2_look([TEAM])

    def play(game, minutes, ends):
        for minute in minutes:
            if minute in ends:
                ended(game.policy)
            game.play_clock.frames = minute * MINUTE
            Gen2._note_progress(game, snapshot, float(minute))
            game.previous = snapshot
        return game.supervisor.help_request(game.stall, game.play_clock.frames, invariant=None)

    def gen2_game():
        return quiet_game(SimpleNamespace(demand={}, collection={}), history={'maps': [1]}, previous=None,
                          data=None)
    cycles = gen2_game()
    assert play(cycles, range(0, 201, 10), ends={50, 100, 150}) is None
    assert cycles.stall.frame == 150 * MINUTE and cycles.quiet == [50 * MINUTE, 100 * MINUTE, 150 * MINUTE]
    # A load that gives back a save's lower count is no sign of life.
    cycles.policy.collection['runs_ended'] = 1
    assert play(cycles, [210], ends=()) is None and cycles.stall.frame == 150 * MINUTE
    never = gen2_game()
    request = play(never, range(0, 131, 10), ends=())
    assert request['reason'] == 'The policy has stopped making game progress' and never.quiet == []


def test_a_red_blue_or_yellow_repeat_filler_that_ends_its_runs_raises_no_help_request():
    """Three repeat projects the director records as completed, with nothing new caught, are signs of life. A
    repeat project that never completes still asks for help at 120 game minutes."""
    from test_events import snap
    from pokesim.policies.director import AdventureDirector
    reading = snap()
    project = {'method': 'catch', 'key': 'catch:repeat', 'repeat': True}

    def play(game, minutes, ends):
        for minute in minutes:
            if minute in ends:
                game.policy.collection.director.finish(project, minute * MINUTE, True, 'Target reached')
            game.play_clock.frames = minute * MINUTE
            Emulator._note_progress(game, reading)
        return Emulator.help_request(game, {})

    def gen1_game():
        return quiet_game(SimpleNamespace(collection=SimpleNamespace(director=AdventureDirector())),
                          mem=SimpleNamespace(seen_maps={1}, championships=0))
    cycles = gen1_game()
    assert play(cycles, range(0, 201, 10), ends={50, 100, 150}) is None
    assert cycles.stall.frame == 150 * MINUTE and cycles.quiet == [50 * MINUTE, 100 * MINUTE, 150 * MINUTE]
    # A project set aside is no end of a run.
    cycles.policy.collection.director.finish(project, 160 * MINUTE, False, 'Budget spent')
    assert play(cycles, [170], ends=()) is None and cycles.stall.frame == 150 * MINUTE
    never = gen1_game()
    request = play(never, range(0, 131, 10), ends=())
    assert request['reason'] == 'The policy has stopped making game progress' and never.quiet == []


def test_a_red_blue_or_yellow_race_checkpoint_restarts_the_quiet_stretch_once(tmp_path):
    """A Marathon checkpoint row the run writes restarts the stall watch's quiet stretch, as a Johto race's does
    (test_gen2_marathon). The same row again, as after a reload to a save taken during the race, counts
    nothing, so a race stuck between two checkpoints still reaches the alert line."""
    from pokesim import invariants, progress_events
    from pokesim.stalls import ALERT_GAME_MINUTES
    from pokesim.store import Store
    store = Store(tmp_path / 'store')
    store.clock = lambda: 0
    project = {'method': 'marathon', 'checkpoint': 3}
    rows = progress_events.checkpoints(1, 3, 'marathon:repeat', None)
    collection = SimpleNamespace(project=project, take_activity_events=lambda: [dict(row) for row in rows])
    stall = StallWatch(real_minutes=0)
    stall.progress(0, 0)
    host = SimpleNamespace(store=store, stall=stall, play_clock=SimpleNamespace(frames=30 * MINUTE))
    try:
        invariants.write_activity_rows(host, collection)
        assert stall.frame == 30 * MINUTE
        host.play_clock.frames = 50 * MINUTE
        invariants.write_activity_rows(host, collection)
        assert stall.frame == 30 * MINUTE and stall.alerting((30 + ALERT_GAME_MINUTES) * MINUTE)
    finally:
        store.close()
